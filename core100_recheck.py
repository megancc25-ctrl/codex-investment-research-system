"""Offline NQ-Sentinel V7.2-Core100 Scheme B arithmetic. Python 3.11+, exchange-calendars>=4.8,<5.
python core100_recheck.py YYYY-MM-DD sessions.txt license.json "calendar source" secondary-close.json < authorized.csv
UTF-8 CSV header exactly date,symbol,close. Ascending consecutive XNYS
sessions, symbol NDX only, official unadjusted Nasdaq-100 price index closes.
Provide >=400 sessions, ending on the specified latest completed session.
sessions.txt must be an independently sourced XNYS calendar for this exact
window, including early closes. Caller must verify feed identity, finality,
calendar, usage rights and independent final close before use.
Output JSON to private stdout. DVOL/T/k are percent values; weights are ratios.
No network, persistence, ledger decisions or orders.
"""
import csv
import io
import json
import math
import sys
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from core100_data_contract import build_input_manifest

PRECISION = 50
Q80_N = 252
Q80_ORDER_STATISTIC = 200  # ascending 201st item, zero-based index 200
Q80_FALLBACK_PCT = Decimal("25")
OUTPUT_QUANTUM = Decimal("0.00000001")


def _dvol_series(closes):
    """Return one Scheme-B DVOL20 for each close after the first 20 returns."""
    if len(closes) < 21:
        return []
    out = []
    with localcontext() as ctx:
        ctx.prec = PRECISION
        returns = [(b / a).ln() for a, b in zip(closes, closes[1:])]
        for end in range(20, len(returns) + 1):
            downside_squares = [min(x, Decimal(0)) ** 2 for x in returns[end-20:end]]
            out.append((Decimal(504) * sum(downside_squares, Decimal(0)) / Decimal(20)).sqrt() * Decimal(100))
    return out


def _regime_stats(vols):
    """Q80 uses exactly the latest 252 valid D observations, 201st ascending."""
    valid = [v for v in vols if isinstance(v, Decimal) and v.is_finite() and v >= 0]
    if len(valid) >= Q80_N:
        window = valid[-Q80_N:]
        q80 = sorted(window)[Q80_ORDER_STATISTIC]
        return q80, "VALID_252", True, len(window)
    # Whitepaper fallback is explicitly degraded and can never authorize a new buy.
    return Q80_FALLBACK_PCT, "DEGRADED_FALLBACK_25_BLOCK_BUYS", False, len(valid)


def _out(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return float(value.quantize(OUTPUT_QUANTUM))


def _out_exact(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return format(value.quantize(OUTPUT_QUANTUM), "f")


def calculate(rows, sessions, asof):
    if not isinstance(asof, str):
        raise ValueError("asof must be YYYY-MM-DD")
    date.fromisoformat(asof)
    if len(rows) != len(sessions) or len(sessions) < 400:
        raise ValueError("Need >=400 one-to-one NDX closes and XNYS sessions")
    if any(not isinstance(r, (list, tuple)) or len(r) != 3 for r in rows):
        raise ValueError("Each row must contain date,symbol,close")
    if any(not isinstance(s, str) for s in sessions):
        raise ValueError("Invalid session calendar")
    days = [date.fromisoformat(s) for s in sessions]
    if (days != sorted(set(days)) or sessions[-1] != asof
            or days[-1] > datetime.now(timezone.utc).date()
            or any(d.weekday() > 4 or d.isoformat() != s for d, s in zip(days, sessions))
            or [r[0] for r in rows] != sessions
            or any(r[1] != "NDX" for r in rows)):
        raise ValueError("Invalid NDX history, session calendar or cutoff")

    try:
        c = [Decimal(str(r[2]).strip()) for r in rows]
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid decimal close") from exc
    if not all(v.is_finite() and v > 0 for v in c):
        raise ValueError("Invalid close")

    with localcontext() as ctx:
        ctx.prec = PRECISION
        ma = {n: sum(c[-n:], Decimal(0)) / Decimal(n) for n in (5, 20, 50, 100, 200, 300)}
        vols = _dvol_series(c)
        if len(vols) < 6:
            raise ValueError("Insufficient valid Scheme-B volatility observations")
        dv = vols[-1]
        prev = vols[-6]
        q80, q80_status, q80_valid, q80_count = _regime_stats(vols[-Q80_N:])
        target = min(Decimal(26), max(Decimal(22), q80))
        if not dv.is_finite() or dv <= 0:
            return dict(date=asof, n_bars=len(c), dvol_formula_version="v72_plan_b_sqrt2",
                        dvol20_date=asof, dvol_prev5_date=sessions[-6],
                        q80_window_start=sessions[-Q80_N], q80_window_end=asof,
                        status="FREEZE_NEW_BUYS", buy_gate="BLOCK_INVALID_DVOL",
                        dvol20=None, dvol_prev5=_out(prev), dvol_q80=_out(q80),
                        q80_status=q80_status, target_pct=_out(target), k=None, cap=None,
                        sell_signal_evaluation="NOT_PERFORMED_BY_OFFLINE_CALCULATOR")
        k = min(Decimal(1), target / max(dv, Decimal(1)))
        p = c[-1]
        bias = ma[5] / ma[300]
        peak = max(c[-252:])
        cross = p < ma[200] and ma[50] < ma[200]
        reclaim = (p >= ma[200] and ma[50] >= ma[200]) or p >= Decimal("1.03") * ma[200]
        tier = next((name, units) for match, name, units in [
            (p < ma[300], "A1", 3.5), (p < ma[200], "A2", 2.5),
            (p < ma[100], "A3", 1.5),
            (bias <= Decimal("1.15") and ma[100] > ma[200] and k >= Decimal(".95"), "A4a_ACCEL", 2.5),
            (bias <= Decimal("1.15"), "A4a", 1.2), (True, "A4b", .5)] if match)

        gate = "ALLOW_RESEARCH_CALC_ONLY" if q80_valid else "BLOCK_Q80_DEGRADED"
        status = "RESEARCH_ONLY" if q80_valid else "RESEARCH_ONLY_Q80_DEGRADED"
        result = dict({f"MA{n}": _out(v) for n, v in ma.items()},
                      date=asof, n_bars=len(c), price=_out(p), peak_252=_out(peak),
                      dvol20_date=asof, dvol_prev5_date=sessions[-6],
                      q80_window_start=sessions[-Q80_N], q80_window_end=asof,
                      dd_252=_out(p/peak-1), bias=_out(bias),
                      dvol_formula_version="v72_plan_b_sqrt2",
                      dvol20=_out(dv), dvol20_exact=_out_exact(dv),
                      dvol_prev5=_out(prev), dvol_prev5_exact=_out_exact(prev),
                      dvol_q80=_out(q80), dvol_q80_exact=_out_exact(q80),
                      q80_sample_count=q80_count, q80_order_statistic_1based=201,
                      q80_status=q80_status, target_pct=_out(target), target_pct_exact=_out_exact(target),
                      k=_out(k), k_exact=_out_exact(k), cap=_out(k),
                      buffer_line=_out(k+Decimal(".20")), tier_if_eligible=tier,
                      double_cross=cross, reclaim_if_bear=reclaim,
                      probe_market_only=p/peak-1 <= Decimal("-.30") and dv < prev,
                      cooldown=None, circuit=None, status=status, buy_gate=gate,
                      sell_signal_evaluation="NOT_PERFORMED_BY_OFFLINE_CALCULATOR")
        return result


if __name__ == "__main__":
    if len(sys.argv) != 6:
        raise SystemExit("Usage: core100_recheck.py YYYY-MM-DD sessions.txt license.json \"calendar source\" secondary-close.json < authorized.csv")
    asof, calendar_path, license_path, calendar_source, secondary_path = sys.argv[1:]
    with open(calendar_path, "rb") as f:
        calendar_bytes = f.read()
    with open(license_path, encoding="utf-8") as f:
        license_manifest = json.load(f)
    with open(secondary_path, encoding="utf-8") as f:
        secondary_close_record = json.load(f)
    csv_bytes = sys.stdin.buffer.read()
    input_manifest = build_input_manifest(csv_bytes, calendar_bytes, license_manifest,
                                          asof, calendar_source, secondary_close_record, environment="local")
    calendar = calendar_bytes.decode("utf-8-sig").splitlines()
    reader = csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig")))
    if next(reader) != ["date", "symbol", "close"]:
        raise ValueError("Expected date,symbol,close")
    result = calculate(list(reader), calendar, asof)
    result["input_manifest"] = input_manifest
    print(json.dumps(result, allow_nan=False))
