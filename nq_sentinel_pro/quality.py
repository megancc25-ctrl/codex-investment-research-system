"""NQ shared-data gate. Provider grants are code-reviewed, never self-declared."""
import hashlib
import json
import math
from datetime import date, timedelta
from decimal import Decimal

SCHEMA = "pios-public-research-2"
REVISION = 2  # increment explicitly for a corrective release
CORE = "NDX SOX SPX VIX BC_2YEAR BC_10YEAR BC_30YEAR TC_10YEAR BAMLH0A0HYM2 SOFR".split()
NQ = "NDX SOX QQQ SMH SOXX SPX VIX VXN BC_10YEAR BC_30YEAR TC_10YEAR DXY USDJPY GOLD WTI BAMLH0A0HYM2".split()
DUAL = {"NDX", "SOX", "SPX", "VIX"}
RATES = {"BC_10YEAR", "BC_30YEAR", "TC_10YEAR"}
REQUIRED = DUAL | RATES | {"BAMLH0A0HYM2"}  # core intersect NQ
GRANTS = {}  # (symbol, provider) -> approved terms for automated public distribution


def identity(s):
    body = {k: v for k, v in s.items() if k != "snapshot_id"}
    return s["market_date"] + "-" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]


def pair(r, day):
    return (r["observed"] == day and date.fromisoformat(r["previous_date"]) < date.fromisoformat(day)
            and all(type(r[k]) in (float, int) and math.isfinite(r[k]) for k in ("value", "previous")))


def matches(a, b, day):
    return (a["provider"] != b["provider"] and a["previous_date"] == b["previous_date"]
            and all(x["basis"] == "final_close" and pair(x, day) for x in (a, b))
            and all(Decimal(str(a[k])).quantize(Decimal(".01")) == Decimal(str(b[k])).quantize(Decimal(".01"))
                    for k in ("value", "previous")))


def prior_rate_day(d):
    from pandas.tseries.holiday import USFederalHolidayCalendar
    holidays = {x.date() for x in USFederalHolidayCalendar().holidays(d-timedelta(days=12), d)}
    prior = d - timedelta(days=1)
    while prior.weekday() >= 5 or prior in holidays:
        prior -= timedelta(days=1)
    return prior


def valid(k, r, day):
    try:
        if not r or not all(r[x] for x in ("source", "received_utc", "terms", "license")):
            return False
        if k == "SOFR":
            return (pair(r, str(prior_rate_day(date.fromisoformat(day))))
                    and r["quality"] == "checked_source_date" and r["license"] == "with_notice"
                    and r["unit"] == "percent" and all(u.startswith("https://markets.newyorkfed.org/") for u in r["source"]))
        if not pair(r, day):
            return False
        if k in RATES or k == "BC_2YEAR":
            return (r["quality"] == "checked_source_date" and r["license"] == "US_government_fact"
                    and r["unit"] == "percent" and all(u.startswith("https://home.treasury.gov/") for u in r["source"]))
        def approved(x):
            return bool(x["terms"]) and GRANTS.get((k, x["provider"])) == x["terms"]
        return (r["quality"] == "verified" and approved(r) and
                (k not in DUAL or (approved(r["second"]) and matches(r, r["second"], day))))
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return False


def coverage(records, day, members=NQ):
    missing = [k for k in members if not valid(k, records.get(k), day)]
    return dict(shared=len(members)-len(missing), total=len(members), missing=missing)


def passes(c):
    return c["shared"] >= 13 and not REQUIRED.intersection(c["missing"])


def accepted(s, day):
    try:
        c = coverage(s["records"], day)
        return (s["market_date"] == day and s["schema_version"] == SCHEMA and s["revision"] == REVISION
                and s["verified"] is True and s["data_quality"] == "SHARED_DATA_PASS"
                and s["production"] is False and s["trading"] is False
                and s["coverage"]["core"] == coverage(s["records"], day, CORE)
                and passes(c) and c == s["coverage"]["NQ"] and identity(s) == s["snapshot_id"])
    except (KeyError, TypeError, AttributeError):
        return False

# Consumer-only projection. Never merge diagnostic values into strategy inputs.
def read_research(raw, consumer, expected_day=None):
    from datetime import datetime, timezone

    s = json.loads(raw)
    day, rows, cov = s["market_date"], s["records"], s["coverage"]
    date.fromisoformat(day)
    if (s["schema_version"] != SCHEMA or s["revision"] != REVISION
            or s["snapshot_id"] != identity(s)):
        raise ValueError("invalid public snapshot identity or revision")
    nq = coverage(rows, day)
    if nq != cov["NQ"] or coverage(rows, day, CORE) != cov["core"]:
        raise ValueError("inconsistent core/NQ coverage")
    reasons = []
    if expected_day is not None and expected_day != day:
        reasons.append(f"market_date={day}, expected={expected_day}")
    if not accepted(s, day):
        reasons.append(f'{s["data_quality"]}, verified={s["verified"]}')
    if nq["shared"] < 13:
        reasons.append(f'NQ {nq["shared"]}/16 < 13/16')
    missing = sorted(REQUIRED.intersection(nq["missing"]))
    if missing:
        reasons.append("missing critical: " + ", ".join(missing))
    if consumer in ("CRS", "FRIE"):
        status = (s.get("gatekeeper") or {}).get("status")
        if status != "PASSED":
            reasons.append(f"gatekeeper.status={status}, require PASSED")
        if not s.get("bundle"):
            reasons.append("missing signed cockpit bundle")

    fields = {k: r for k, r in rows.items() if k in NQ and valid(k, r, day)}
    if consumer == "FRIE":
        for k in ("BC_30YEAR", "VXN", "GOLD", "WTI", "DXY", "USDJPY"):
            fields.pop(k, None)
    if consumer == "CRS":
        for k in ("QQQ", "SMH", "SOXX", "WTI"):
            fields.pop(k, None)
    if consumer != "NQ" and s.get("notice"):
        for k in ("SOFR", "TGCR", "BGCR") if consumer == "CRS" else ("SOFR",):
            r = rows.get(k)
            if valid("SOFR", r, day) and r["previous_date"] == str(prior_rate_day(date.fromisoformat(r["observed"]))):
                fields[k] = r
        board = rows.get("IORB", {})
        if (board.get("source") == ["https://www.federalreserve.gov/monetarypolicy/prates/PRATES.json"]
                and board.get("license") == "US_government_fact" and board.get("quality") == "checked_source_date"
                and board.get("unit") == "percent" and board.get("received_utc") and board.get("terms")
                and pair(board, str(date.fromisoformat(day)+timedelta(days=1)))
                and board["previous_date"] == day and board["effective_from"] <= day
                and board["value"] == board["previous"]):
            if consumer == "CRS":
                fields["IORB"] = board
            sofr, spread = fields.get("SOFR"), rows.get("SOFR_IORB_SPREAD")
            if (consumer == "FRIE" and sofr and spread and board["effective_from"] <= sofr["previous_date"]
                    and spread.get("quality") == "derived_by_PIOS_same_effective_interval"
                    and spread.get("unit") == "bp" and pair(spread, sofr["observed"])
                    and spread["previous_date"] == sofr["previous_date"]
                    and all(spread[k] == round(100*(sofr[k]-board["value"]), 6) for k in ("value", "previous"))):
                fields["SOFR_IORB_SPREAD"] = spread
    if len(fields) != cov[consumer]["shared"] or set(fields).intersection(cov[consumer]["missing"]):
        reasons.append("consumer coverage differs from validated fields")
    return dict(consumer=consumer, parsed=True, snapshot_id=s["snapshot_id"], schema_version=SCHEMA,
                revision=s["revision"], market_date=day, data_quality=s["data_quality"], coverage=cov[consumer],
                sha256=hashlib.sha256(raw).hexdigest(), read_utc=datetime.now(timezone.utc).isoformat(),
                research=fields, notice=s.get("notice"), reasons=reasons, adopted=[], report_generated_at=None)
