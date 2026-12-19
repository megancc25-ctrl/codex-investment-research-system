"""Dated, unadjusted quotes. Public artifacts only contain check results."""
import csv
import json
import io
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
import quality

SYMBOLS = dict(NDX="^NDX", SOX="^SOX", SPX="^GSPC", VIX="^VIX",
               VXN="^VXN", QQQ="QQQ", SOXX="SOXX", SMH="SMH", TLT="TLT")
HEADERS = {"User-Agent": "Mozilla/5.0"}


def get(url):
    r = requests.get(url, headers=HEADERS, timeout=(5, 12))
    r.raise_for_status()
    return r


def quote(rows, provider, prior, day):
    values = {}
    for date, price in rows:
        if date not in (prior, day):
            continue
        number = float(str(price).replace(",", ""))
        if not math.isfinite(number) or number <= 0 or date in values:
            raise ValueError("invalid or duplicate close")
        values[date] = number
    if prior >= day:
        raise ValueError("invalid dates")
    return dict(provider=provider, observed=day, previous_date=prior,
                value=values[day], previous=values[prior], basis="final_close",
                received_utc=datetime.now(timezone.utc).isoformat())


def date_us(s):
    return datetime.strptime(s.strip(), "%m/%d/%Y").date().isoformat()


def read(k, provider, prior, day):
    if provider == "Yahoo":
        sym = SYMBOLS[k]
        r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1mo&interval=1d")
        body = r.json()["chart"]["result"][0]
        if body["meta"]["symbol"] != sym:
            raise ValueError("symbol mismatch")
        rows = ((datetime.fromtimestamp(t, ZoneInfo("America/New_York")).date().isoformat(), x)
                for t, x in zip(body["timestamp"], body["indicators"]["quote"][0]["close"], strict=True))
    elif provider == "Nasdaq":
        r = get(f"https://api.nasdaq.com/api/quote/{k}/historical?assetclass=index&fromdate={prior}")
        body = r.json()["data"]
        if body["symbol"] != k:
            raise ValueError("symbol mismatch")
        rows = ((date_us(x["date"]), x["close"]) for x in body["tradesTable"]["rows"])
    elif provider == "Sina" and k in ("NDX", "SOX"):
        url = ("https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var_data=/"
               f"US_MinKService.getDailyK?symbol=.{k.lower()}&type=day")
        body = get(url).text.split("var_data=", 1)[-1].strip()
        if not body.startswith("([") or not body.endswith("]);"):
            raise ValueError("unexpected daily history format")
        rows = ((v["d"], v["c"]) for v in json.loads(body[1:-2]))
        return dict(quote(rows, provider, prior, day), url=url)
    elif provider == "Cboe":
        r = get(f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{k}_History.csv")
        table = csv.reader(io.StringIO(r.content.decode("utf-8-sig")))
        header = [v.strip().upper() for v in next(table)]
        col = header.index("CLOSE" if "CLOSE" in header else k)
        rows = ((date_us(x[0]), x[col]) for x in table if x)
    else:
        raise ValueError("unknown provider")
    return quote(rows, provider, prior, day)


def collect(prior, day):
    pairs = [(k, "Yahoo") for k in SYMBOLS]
    pairs += [(k, "Nasdaq") for k in ("NDX", "SOX")]
    pairs += [(k, "Cboe") for k in ("SPX", "VIX", "VXN")]
    def run(pair):
        try:
            return read(*pair, prior, day)
        except Exception as exc:
            return {"error": type(exc).__name__}
    result = {k: {} for k in SYMBOLS}
    with ThreadPoolExecutor(4) as pool:
        for (k, provider), row in zip(pairs, pool.map(run, pairs)):
            result[k][provider] = row
    for key in ("NDX", "SOX"):
        if any("error" in r for r in result[key].values()):
            result[key]["Sina"] = run((key, "Sina"))
    return result


def public_checks(result, day):
    out = {}
    for k, providers in result.items():
        valid = [r for r in providers.values() if "error" not in r]
        status = {p: r.get("error", "dated_pair") for p, r in providers.items()}
        out[k] = dict(sources=status, count=len(valid), published_prices=False)
        if k in quality.DUAL:
            out[k]["matched"] = len(valid) == 2 and quality.matches(*valid, day)
    return out
