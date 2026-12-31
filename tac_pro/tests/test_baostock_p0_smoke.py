from __future__ import annotations

import pytest

from tac_pro.baostock_p0_smoke import _summarize_day


def row(code: str, volume: str, amount: str, close: str, preclose: str, pct: str) -> dict[str, str]:
    return {
        "date": "2026-12-31",
        "code": code,
        "volume": volume,
        "amount": amount,
        "close": close,
        "preclose": preclose,
        "pctChg": pct,
        "tradestatus": "1",
    }


def test_market_volume_and_amount_are_summed_independently() -> None:
    rows = [
        row("sh.600000", "100000000", "1000000000", "11", "10", "10"),
        row("sz.000001", "200000000", "2200000000", "11", "10", "10"),
    ]
    result = _summarize_day("2026-12-31", rows)
    assert result["volume_shares"] == 300000000
    assert result["volume_100m_shares"] == 3.0
    assert result["amount_cny"] == 3200000000
    assert result["amount_100m_cny"] == 32.0
    assert result["exchange_counts"] == {"sh": 1, "sz": 1}


def test_duplicate_codes_are_rejected() -> None:
    rows = [
        row("sh.600000", "100", "1000", "11", "10", "10"),
        row("sh.600000", "100", "1000", "11", "10", "10"),
    ]
    with pytest.raises(RuntimeError, match="Duplicate"):
        _summarize_day("2026-12-31", rows)


def test_mixed_observation_dates_are_rejected() -> None:
    rows = [row("sh.600000", "100", "1000", "11", "10", "10")]
    rows[0]["date"] = "2026-12-30"
    with pytest.raises(RuntimeError, match="Mixed observation dates"):
        _summarize_day("2026-12-31", rows)


def test_return_is_recalculated_from_close_and_preclose() -> None:
    rows = [row("sh.600000", "100", "1000", "10.5", "10", "5")]
    result = _summarize_day("2026-12-31", rows)
    assert result["pct_recalc_mismatch_rows"] == 0
