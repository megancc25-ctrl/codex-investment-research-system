"""Only publish allowlisted public research data. Never serialize private input."""
import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import exchange_calendars as xc
import requests

import quality

TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_{}yield_curve&field_tdr_date_value_month={}"
NY = "https://markets.newyorkfed.org/api/rates/secured/all/search.json?"
BOARD = "https://www.federalreserve.gov/monetarypolicy/prates/PRATES.json"
TERMS = {
    "treasury": "https://www.law.cornell.edu/uscode/text/17/105",
    "nyfed": "https://www.newyorkfed.org/privacy/termsofuse",
    "board": "https://www.federalreserve.gov/disclaimer.htm",
    "yahoo": "https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html",
    "cboe": "https://www.cboe.com/terms/",
    "nasdaq": "https://assets.ctfassets.net/mx0rke14e5yt/6HcbUEVbkBsdmwwe4ekxgV/67a77206836f5005e609ecec4e05103f/Nasdaq_Global_Index_Data_Policies_08032026_Updates.pdf",
}
NOTICE = ("Source: Federal Reserve Bank of New York. The SOFR, TGCR and BGCR data are subject to the Terms of Use posted at newyorkfed.org. "
          "The New York Fed is not responsible for publication of the rates by PIOS, does not sanction or endorse any particular republication, and has no liability for your use. "
          "PIOS is not affiliated with the New York Fed. The New York Fed does not sanction, endorse, or recommend any products or services offered by PIOS. "
          "Redistribute with the same terms and notices. Changes in basis points calculated by PIOS.")
GROUPS = {
    "core": " ".join(quality.CORE),
    "CRS": "NDX SOX SPX TLT GOLD DXY USDJPY VIX VXN MOVE BC_10YEAR BC_30YEAR TC_10YEAR BAMLH0A0HYM2 BAMLC0A0CM SOFR TGCR BGCR IORB NFCI ANFCI",
    "NQ": " ".join(quality.NQ),
    "FRIE": "NDX SOX SPX QQQ SMH SOXX SOX_NDX_EXCESS VIX VXN VIX_TERM_RATIO BC_10YEAR TC_10YEAR BAMLH0A0HYM2 BAMLC0A0CM BAMLH0A3HYC SOFR SOFR_IORB_SPREAD FX_CARRY_TRIPLE FINRA_MARGIN_DEBT HYPERSCALER_CAPEX_OCF",
}


def utc():
    return datetime.now(timezone.utc)


def read(url):
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return r.content, utc().isoformat()


def collect():
    now = utc()
    cal = xc.get_calendar("XNYS")
    session = cal.date_to_session(now.date(), direction="previous")
    if cal.session_close(session) > now:
        session = cal.previous_session(session)
    d = session.date()
    # The latest closed session must equal the immutable event target even on weekends.
    if str(d) != os.environ["TARGET_DATE"]:
        raise ValueError("target date drift")
    records = {}
    errors = {}

    def add(key, provider, rows, urls, received, expected):
        dates = sorted(rows)
        a, b = dates[-2:]
        v, p = float(rows[b]), float(rows[a])
        if b != expected or not all(map(math.isfinite, (v, p))):
            raise ValueError("unexpected date or nonfinite rate")
        records[key] = dict(value=v, previous=p, observed=str(b), previous_date=str(a),
                            delta=round(v-p, 8), delta_bp=round((v-p)*100, 6), unit="percent",
                            source=urls, received_utc=received, terms=TERMS[provider],
                            license="with_notice" if provider == "nyfed" else "US_government_fact",
                            publication_time="unknown", quality="checked_source_date")

    for prefix, keys in [("", ["BC_2YEAR", "BC_10YEAR", "BC_30YEAR"]), ("real_", ["TC_10YEAR"])]:
        try:
            rows, urls, times = {}, [], []
            for month in [d, d.replace(day=1)-timedelta(days=1)]:
                url = TREASURY.format(prefix, month.strftime("%Y%m"))
                data, stamp = read(url)
                urls.append(url)
                times.append(stamp)
                for element in ElementTree.fromstring(data).findall(".//{*}properties"):
                    fields = {n.tag.split("}")[-1]: n.text for n in element}
                    day = date.fromisoformat(fields["NEW_DATE"][:10])
                    if day <= d:
                        rows[day] = fields
                if len(rows) >= 2:
                    break
            for key in keys:
                add(key, "treasury", {t: row[key] for t, row in rows.items()}, urls, times, d)
        except Exception as exc:
            errors[prefix+"curve"] = str(exc)[:180]

    try:
        url = NY + f"startDate={d-timedelta(days=12)}&endDate={d}"
        data, stamp = read(url)
        rates = json.loads(data)["refRates"]
        expected = quality.prior_rate_day(d)
        for key in ["SOFR", "TGCR", "BGCR"]:
            rows = {date.fromisoformat(r["effectiveDate"]): r["percentRate"] for r in rates
                    if r["type"] == key and r["effectiveDate"] < str(d)}
            add(key, "nyfed", rows, [url], [stamp], expected)
    except Exception as exc:
        errors["nyfed"] = str(exc)[:180]

    try:
        data, stamp = read(BOARD)
        item = json.loads(data)
        day, effective = [datetime.strptime(item[k], "%m/%d/%Y").date() for k in ("ForDate", "EffectiveDate")]
        prior = day-timedelta(days=1)
        if not effective <= prior or day != now.astimezone(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("need separate prior or updated Board release")
        add("IORB", "board", {day:item["Value"], prior:item["Value"]}, [BOARD], [stamp], day)
        records["IORB"].update(effective_from=str(effective), previous_basis="same Board effective interval")
    except Exception as exc:
        errors["IORB"] = str(exc)[:180]

    blocked = {}
    for k, sym in zip("NDX SOX SPX QQQ SMH SOXX TLT GOLD DXY USDJPY WTI MOVE".split(),
                      "%5ENDX %5ESOX %5EGSPC QQQ SMH SOXX TLT GC%3DF DX-Y.NYB JPY%3DX CL%3DF %5EMOVE".split()):
        blocked[k] = dict(url=f"https://finance.yahoo.com/quote/{sym}/history/", terms=[TERMS["yahoo"]],
                          require="dated unadjusted close and prior; confirm original contract, fixing and timezone")
        if k in ("NDX", "SOX"):
            blocked[k].update(second=f"https://indexes.nasdaqomx.com/Index/History/{k}",
                              require="two final closes match at 2dp; verify prior independently")
            blocked[k]["terms"].append(TERMS["nasdaq"])
    for k in ["VIX", "VXN"]:
        blocked[k] = dict(url=f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{k}_History.csv",
                          terms=[TERMS["cboe"]], require="final dated close and prior")
    for k in ["BAMLH0A0HYM2", "BAMLC0A0CM", "NFCI", "ANFCI", "BAMLH0A3HYC"]:
        u = "https://fred.stlouisfed.org/series/"+k
        blocked[k] = dict(url=u, terms=[u], require="latest published weekly vintage" if "NFCI" in k else "latest published daily OAS, convert percent to bp")
    for k, entry in blocked.items():
        entry.update(license="no_external_grant_confirmed", quality="direct_check_required",
                     observation_target=str(d) if "latest published" not in entry["require"] else "latest released by generated_utc")
    # Derived spread only if the Board effective interval includes BOTH rate dates.
    if "SOFR" in records and "IORB" in records:
        sofr, iorb = records["SOFR"], records["IORB"]
        if iorb["effective_from"] <= sofr["previous_date"] < sofr["observed"] <= iorb["observed"]:
            records["SOFR_IORB_SPREAD"] = dict(
                sofr, unit="bp", value=round(100*(sofr["value"]-iorb["value"]), 6),
                previous=round(100*(sofr["previous"]-iorb["value"]), 6),
                delta=sofr["delta_bp"], source=sofr["source"]+iorb["source"],
                received_utc=sofr["received_utc"]+iorb["received_utc"],
                quality="derived_by_PIOS_same_effective_interval", terms=[TERMS["nyfed"], TERMS["board"]])
    blocked["WTI"].update(require="NYMEX CL same named front contract, daily settlement 14:30 ET, not delayed last",
                          second="https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude.settlements.html")
    blocked["GOLD"].update(require="COMEX GC identified active contract official 13:30 ET settlement and prior",
                           second="https://www.cmegroup.com/markets/metals/precious/gold.settlements.html")
    blocked["DXY"]["require"] = "ICE US Dollar Index cash final print with timestamp, never DX futures"
    blocked["USDJPY"]["require"] = "JPY=X vendor day boundary must be documented, no substitution with a different fixing"
    extra = {
        "SOX_NDX_EXCESS": ("https://indexes.nasdaq.com/Index/Overview/SOX", "SOX minus NDX one day returns in percentage points"),
        "VIX_TERM_RATIO": ("https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX3M_History.csv", "same date VIX divided by VIX3M"),
        "SOFR_IORB_SPREAD": (BOARD, "require IORB effective for each SOFR observation"),
        "FX_CARRY_TRIPLE": (blocked["USDJPY"]["url"], "verify original FX, stock, bond and gold inputs"),
        "FINRA_MARGIN_DEBT": ("https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics", "latest released monthly debit balance and prior"),
        "HYPERSCALER_CAPEX_OCF": ("https://www.sec.gov/edgar/search/", "latest released matched quarter MSFT GOOGL META AMZN cash flows")
    }
    for key, (url, rule) in extra.items():
        if key not in records:
            blocked[key] = dict(url=url, require=rule, license="check_before_use",
                                quality="direct_check_required", observation_target="latest released by generated_utc")
    for key, url in (("SPX", "https://cdn.cboe.com/api/global/us_indices/daily_prices/SPX_History.csv"),
                     ("VIX", "https://finance.yahoo.com/quote/%5EVIX/history/")):
        blocked[key].update(second=url, require="two final closes match at 2dp; verify prior independently")

    checks = {}
    if os.environ["SOURCE"] != "local":
        import closes
        prior = str(cal.previous_session(session).date())
        checks = closes.public_checks(closes.collect(prior, str(d)), str(d))
        print("Dated market checks", checks)
    coverage = {}
    for name, members in GROUPS.items():
        missing = [k for k in members.split() if k not in records]
        coverage[name] = dict(shared=len(members.split())-len(missing), total=len(members.split()), missing=missing)
    coverage["NQ"] = quality.coverage(records, str(d))
    coverage["core"] = quality.coverage(records, str(d), quality.CORE)
    ok = quality.passes(coverage["NQ"])
    result = dict(schema_version=quality.SCHEMA, revision=quality.REVISION, source=os.environ["SOURCE"], market_date=str(d), generated_utc=utc().isoformat(),
                  strategy="NQ-Sentinel V7.2-Core100", records=records, close_checks=checks, direct_read=blocked, coverage=coverage,
                  data_quality="SHARED_DATA_PASS" if ok else "PARTIAL_RESEARCH_ONLY", verified=ok, production=False, trading=False,
                  core100=dict(status="withheld_pending_NDX_derived_distribution_rights",
                               local_fields="MA5 MA20 MA50 MA100 MA200 MA300 DVOL20 target buffer_line bias drawdown"),
                  errors=errors, notice=NOTICE, commit=os.getenv("GITHUB_SHA"), run_id=os.getenv("GITHUB_RUN_ID"))
    result["snapshot_id"] = quality.identity(result)
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        label = "market-report" if quality.accepted(result, str(d)) else "diagnostic"
        print("artifact=nq-sentinel-" + label, file=stream)
    print(result["snapshot_id"], list(records), errors)
    if not records:
        raise ValueError("no publishable records")
    out = Path("public")
    out.mkdir(exist_ok=True)
    (out/"verified_cockpit_snapshot.json").write_text(json.dumps(result, indent=2), encoding="utf8")


if __name__ == "__main__":
    collect()
