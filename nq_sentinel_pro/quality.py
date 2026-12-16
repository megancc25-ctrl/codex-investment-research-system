"""NQ shared-data gate. Provider grants are code-reviewed, never self-declared."""
import hashlib
import json
import math
from datetime import date
from decimal import Decimal

SCHEMA = "pios-public-research-2"
REVISION = 1  # increment explicitly for a corrective release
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


def valid(k, r, day):
    try:
        if not pair(r, day) or not all(r[x] for x in ("source", "received_utc", "terms", "license")):
            return False
        if k in RATES:
            return (r["quality"] == "checked_source_date" and r["license"] == "US_government_fact"
                    and r["unit"] == "percent" and all(u.startswith("https://home.treasury.gov/") for u in r["source"]))
        def approved(x):
            return bool(x["terms"]) and GRANTS.get((k, x["provider"])) == x["terms"]
        return (r["quality"] == "verified" and approved(r) and
                (k not in DUAL or (approved(r["second"]) and matches(r, r["second"], day))))
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return False


def coverage(records, day):
    missing = [k for k in NQ if not valid(k, records.get(k), day)]
    return dict(shared=len(NQ)-len(missing), total=len(NQ), missing=missing)


def passes(c):
    return c["shared"] >= 13 and not REQUIRED.intersection(c["missing"])


def accepted(s, day):
    try:
        c = coverage(s["records"], day)
        return (s["market_date"] == day and s["schema_version"] == SCHEMA and s["revision"] == REVISION
                and s["verified"] is True and s["data_quality"] == "SHARED_DATA_PASS"
                and s["production"] is False and s["trading"] is False
                and passes(c) and c == s["coverage"]["NQ"] and identity(s) == s["snapshot_id"])
    except (KeyError, TypeError, AttributeError):
        return False
