from __future__ import annotations

import argparse
import json
import sys
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import baostock as bs

INDEX_CODES = {
    "SSE_COMPOSITE": "sh.000001",
    "SZSE_COMPONENT": "sz.399001",
    "CHINEXT": "sz.399006",
}
DAILY_FIELDS = (
    "date,code,open,high,low,close,preclose,volume,amount,"
    "adjustflag,turn,tradestatus,pctChg,peTTM,pbMRQ,psTTM,pcfNcfTTM,isST"
)


def _collect(rs: Any) -> tuple[list[list[str]], list[str]]:
    if getattr(rs, "error_code", None) != "0":
        raise RuntimeError(
            f"BaoStock query failed: code={getattr(rs, 'error_code', None)} "
            f"message={getattr(rs, 'error_msg', None)}"
        )
    fields = list(rs.fields)
    rows: list[list[str]] = []
    while rs.next():
        rows.append(list(rs.get_row_data()))
    return rows, fields


def _as_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def _get(row: dict[str, str], key: str) -> float | None:
    return _as_float(row.get(key))


def _query_all_stock_day(day: str) -> tuple[list[dict[str, str]], list[str]]:
    rs = bs.query_daily_history_k_AStock(date=day)
    rows, fields = _collect(rs)
    return [dict(zip(fields, row)) for row in rows], fields


def _query_index(code: str, day: str) -> dict[str, Any]:
    rs = bs.query_history_k_data_plus(
        code,
        "date,code,close,preclose,pctChg,volume,amount",
        start_date=day,
        end_date=day,
        frequency="d",
        adjustflag="3",
    )
    rows, fields = _collect(rs)
    if not rows:
        return {"code": code, "observation_date": day, "status": "NO_DATA"}
    row = dict(zip(fields, rows[-1]))
    close, preclose = _get(row, "close"), _get(row, "preclose")
    pct_reported = _get(row, "pctChg")
    pct_recalc = ((close / preclose) - 1) * 100 if close and preclose else None
    return {
        "code": code,
        "observation_date": row.get("date"),
        "close": close,
        "preclose": preclose,
        "pct_reported": pct_reported,
        "pct_recalculated": pct_recalc,
        "pct_diff_pp": (
            round(pct_reported - pct_recalc, 6)
            if pct_reported is not None and pct_recalc is not None
            else None
        ),
        "status": (
            "PASS"
            if pct_reported is not None
            and pct_recalc is not None
            and abs(pct_reported - pct_recalc) <= 0.02
            else "REVIEW"
        ),
    }


def _summarize_day(day: str, rows: list[dict[str, str]]) -> dict[str, Any]:
    if not rows:
        raise RuntimeError(f"No A-share daily rows for {day}")
    dates = {row.get("date") for row in rows}
    if dates != {day}:
        raise RuntimeError(f"Mixed observation dates for {day}: {sorted(str(x) for x in dates)}")

    codes = [row.get("code", "") for row in rows]
    if len(codes) != len(set(codes)):
        raise RuntimeError(f"Duplicate security codes for {day}")

    volume_shares = 0.0
    amount_cny = 0.0
    invalid_volume = 0
    invalid_amount = 0
    pct_mismatch = 0
    exchange_counts: dict[str, int] = {}
    tradable_rows = 0

    for row in rows:
        code = row.get("code", "")
        prefix = code.split(".", 1)[0] if "." in code else "UNKNOWN"
        exchange_counts[prefix] = exchange_counts.get(prefix, 0) + 1
        volume = _get(row, "volume")
        amount = _get(row, "amount")
        if volume is None or volume < 0:
            invalid_volume += 1
        else:
            volume_shares += volume
        if amount is None or amount < 0:
            invalid_amount += 1
        else:
            amount_cny += amount

        if row.get("tradestatus") == "1":
            tradable_rows += 1
            close, preclose = _get(row, "close"), _get(row, "preclose")
            reported = _get(row, "pctChg")
            if close and preclose and reported is not None:
                recalculated = (close / preclose - 1) * 100
                if abs(reported - recalculated) > 0.02:
                    pct_mismatch += 1

    return {
        "observation_date": day,
        "row_count": len(rows),
        "unique_code_count": len(set(codes)),
        "exchange_counts": exchange_counts,
        "tradable_rows": tradable_rows,
        "volume_shares": round(volume_shares),
        "volume_100m_shares": round(volume_shares / 100_000_000, 4),
        "amount_cny": round(amount_cny, 2),
        "amount_100m_cny": round(amount_cny / 100_000_000, 4),
        "invalid_volume_rows": invalid_volume,
        "invalid_amount_rows": invalid_amount,
        "pct_recalc_mismatch_rows": pct_mismatch,
        "source": "BaoStock query_daily_history_k_AStock",
        "source_url": "https://www.baostock.com/mainContent?file=pythonAPI.md",
        "volume_unit": "share",
        "amount_unit": "CNY",
        "scope_warning": (
            "BaoStock documents query_all_stock as Shanghai/Shenzhen coverage. "
            "Beijing Stock Exchange coverage is not assumed; inspect exchange_counts "
            "and independently reconcile against BSE official universe before calling this all-market."
        ),
    }


def _trade_days(start: str, end: str) -> list[str]:
    rs = bs.query_trade_dates(start_date=start, end_date=end)
    rows, fields = _collect(rs)
    result = []
    for values in rows:
        row = dict(zip(fields, values))
        if row.get("is_trading_day") == "1":
            result.append(row["calendar_date"])
    return sorted(set(result), reverse=True)


def run(output: Path, lookback_calendar_days: int = 30) -> dict[str, Any]:
    retrieved_at = datetime.now(timezone.utc).isoformat()
    # Bound every SDK socket operation; a stalled upstream must not consume the full job timeout.
    socket.setdefaulttimeout(20)
    login = bs.login()
    if getattr(login, "error_code", None) != "0":
        raise RuntimeError(
            f"BaoStock login failed: code={getattr(login, 'error_code', None)} "
            f"message={getattr(login, 'error_msg', None)}"
        )
    try:
        today = datetime.now().date()
        days = _trade_days(
            (today - timedelta(days=lookback_calendar_days)).isoformat(),
            today.isoformat(),
        )
        if len(days) < 2:
            raise RuntimeError(f"Insufficient trading calendar rows: {days}")

        available: list[tuple[str, list[dict[str, str]]]] = []
        attempted: list[dict[str, Any]] = []
        for day in days[:10]:
            try:
                rows, _ = _query_all_stock_day(day)
                attempted.append({"date": day, "rows": len(rows), "status": "DATA" if rows else "EMPTY"})
                if rows:
                    available.append((day, rows))
                if len(available) == 2:
                    break
            except Exception as exc:
                attempted.append({"date": day, "status": "ERROR", "error": str(exc)[:300]})

        if len(available) < 2:
            raise RuntimeError(f"Fewer than two complete daily datasets: {attempted}")

        latest_day, latest_rows = available[0]
        previous_day, previous_rows = available[1]
        latest = _summarize_day(latest_day, latest_rows)
        previous = _summarize_day(previous_day, previous_rows)

        latest["volume_change_100m_shares"] = round(
            latest["volume_100m_shares"] - previous["volume_100m_shares"], 4
        )
        latest["volume_change_pct"] = round(
            (latest["volume_shares"] / previous["volume_shares"] - 1) * 100, 4
        ) if previous["volume_shares"] else None
        latest["amount_change_100m_cny"] = round(
            latest["amount_100m_cny"] - previous["amount_100m_cny"], 4
        )
        latest["amount_change_pct"] = round(
            (latest["amount_cny"] / previous["amount_cny"] - 1) * 100, 4
        ) if previous["amount_cny"] else None

        indexes = {
            name: _query_index(code, latest_day)
            for name, code in INDEX_CODES.items()
        }
        payload = {
            "schema_version": "tac-pro-p0-0.1",
            "retrieved_at_utc": retrieved_at,
            "latest_available_trade_date": latest_day,
            "previous_available_trade_date": previous_day,
            "attempted_dates": attempted,
            "latest_market": latest,
            "previous_market": previous,
            "indexes": indexes,
            "quality": {
                "two_dates_available": True,
                "latest_date_matches_system_date": latest_day == today.isoformat(),
                "volume_and_amount_units_explicit": True,
                "full_sh_sz_bj_coverage_verified": False,
                "index_recalculation_all_pass": all(
                    item["status"] == "PASS" for item in indexes.values()
                ),
                "scope": "PARTIAL_PENDING_BSE_RECONCILIATION",
            },
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload
    finally:
        bs.logout()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="artifacts/tac_p0_smoke.json")
    args = parser.parse_args()
    try:
        payload = run(Path(args.output))
        print(json.dumps({
            "latest_date": payload["latest_available_trade_date"],
            "previous_date": payload["previous_available_trade_date"],
            "latest_rows": payload["latest_market"]["row_count"],
            "exchange_counts": payload["latest_market"]["exchange_counts"],
            "volume_100m_shares": payload["latest_market"]["volume_100m_shares"],
            "amount_100m_cny": payload["latest_market"]["amount_100m_cny"],
            "indexes": payload["indexes"],
            "quality": payload["quality"],
            "artifact": args.output,
        }, ensure_ascii=False, indent=2))
        # This P0 probe only fails on acquisition/recalculation errors.
        # It never labels partial SH/SZ data as complete SH/SZ/BJ market coverage.
        if not payload["quality"]["index_recalculation_all_pass"]:
            return 2
        return 0
    except Exception as exc:
        print(f"TAC_P0_SMOKE_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
