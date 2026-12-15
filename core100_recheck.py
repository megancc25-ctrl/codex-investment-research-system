"""Offline NQ-Sentinel V7.2-Core100 market arithmetic. Python 3.10+, stdlib.
python core100_recheck.py YYYY-MM-DD sessions.txt < authorized.csv
UTF-8 CSV header exactly date,symbol,close. Ascending consecutive ISO dates,
symbol NDX only, official unadjusted Nasdaq-100 price index closes in points.
Provide >=400 sessions, ending on the specified latest completed session.
sessions.txt: independent US equity calendar for exactly this window, one
YYYY-MM-DD per line, including early closes. Caller must verify finality,
calendar, feed identity, usage rights and independent last close before use.
Output JSON to private stdout. DVOL and budget in percent; weights, bias,
drawdown are ratios. No network, persistence, ledger decisions or orders.
"""
import csv
import json
import math
import sys
from datetime import date, datetime, timezone


def calculate(rows, sessions, asof):
    days = [date.fromisoformat(d) for d in sessions]
    if (len(days) < 400 or days != sorted(set(days)) or sessions[-1] != asof
            or days[-1] > datetime.now(timezone.utc).date()
            or any(d.weekday() > 4 or d.isoformat() != s for d, s in zip(days, sessions))
            or [r[0] for r in rows] != sessions
            or any(len(r) != 3 or r[1] != "NDX" for r in rows)):
        raise ValueError("Invalid NDX history, session calendar or cutoff")
    c = [float(r[2]) for r in rows]
    if not all(math.isfinite(v) and v > 0 for v in c):
        raise ValueError("Invalid close")
    ma = {n: sum(c[-n:])/n for n in (5, 20, 50, 100, 200, 300)}
    r = [min(0., math.log(b/a))**2 for a, b in zip(c, c[1:])]
    vols = [math.sqrt(sum(r[i-20:i])/20*2)*math.sqrt(252)*100
            for i in range(len(r)-251, len(r)+1)]
    dv, prev, q = (round(x, 4) for x in (vols[-1], vols[-6], sorted(vols)[200]))
    if not math.isfinite(dv) or dv <= 0:
        return dict(status="FREEZE_NEW_BUYS", cap=None, buffer_line=None)
    budget = min(26., max(22., q)) if q > 0 else 25.
    cap = min(1., budget/max(1., dv))
    p, bias, peak = c[-1], ma[5]/ma[300], max(c[-252:])
    cross = p < ma[200] and ma[50] < ma[200]
    reclaim = (p >= ma[200] and ma[50] >= ma[200]) or p >= 1.03*ma[200]
    tier = next((name, units) for match, name, units in [
        (p < ma[300], "A1", 3.5), (p < ma[200], "A2", 2.5),
        (p < ma[100], "A3", 1.5),
        (bias <= 1.15 and ma[100] > ma[200] and cap >= .95, "A4a_ACCEL", 2.5),
        (bias <= 1.15, "A4a", 1.2), (True, "A4b", .5)] if match)
    return dict({f"MA{n}": v for n, v in ma.items()}, date=asof, n_bars=len(c),
                price=p, peak_252=peak, dd_252=p/peak-1, bias=bias,
                dvol20=dv, dvol_prev5=prev, dvol_q80=q, target_pct=budget,
                cap=cap, buffer_line=cap+.20, tier_if_eligible=tier,
                double_cross=cross, reclaim_if_bear=reclaim,
                probe_market_only=p/peak-1 <= -.30 and dv < prev,
                cooldown=None, circuit=None, status="RESEARCH_ONLY")


if __name__ == "__main__":
    with open(sys.argv[2], encoding="utf-8-sig") as f:
        calendar = f.read().splitlines()
    sys.stdin.reconfigure(encoding="utf-8-sig")
    reader = csv.reader(sys.stdin)
    if next(reader) != ["date", "symbol", "close"]:
        raise ValueError("Expected date,symbol,close")
    print(json.dumps(calculate(list(reader), calendar, sys.argv[1]), allow_nan=False))
