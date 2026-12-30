"""Local-only input contract for licensed Core100 NDX history.
Raw licensed observations and license documents must remain outside this repo.
This validator emits hashes and provenance metadata only, never raw prices.
"""
import csv
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation

import exchange_calendars as xc


SCHEMA = "core100-ndx-input-v1"
REQUIRED_RIGHTS = ("internal_research", "local_storage", "derived_metrics",
                   "asset_allocation_research", "internal_module_sharing")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def validate_authorization(manifest, environment="local"):
    if manifest.get("schema_version") != SCHEMA:
        raise ValueError("Missing or unsupported license manifest schema")
    for key in ("provider", "product_code", "vendor_ticker", "official_close_field",
                "service_order_ref", "confirmation_ref", "confirmed_by",
                "effective_from", "history_start", "history_end", "confirmation_date", "symbol"):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            raise ValueError("Missing license evidence field: " + key)
    date.fromisoformat(manifest["effective_from"])
    date.fromisoformat(manifest["confirmation_date"])
    if manifest.get("effective_to"):
        date.fromisoformat(manifest["effective_to"])
    if manifest.get("official_final_close_confirmed") is not True:
        raise ValueError("Nasdaq has not confirmed official final-close semantics")
    rights = manifest.get("rights") or {}
    for right in REQUIRED_RIGHTS:
        if rights.get(right) is not True:
            raise ValueError("License does not explicitly permit: " + right)
    if environment not in ("local", "cloud"):
        raise ValueError("environment must be local or cloud")
    if environment == "cloud":
        for right in ("cloud_processing", "cloud_sharing"):
            if rights.get(right) is not True:
                raise ValueError("Cloud use is not explicitly licensed: " + right)
    return True


def build_input_manifest(csv_bytes, calendar_bytes, license_manifest, asof,
                          calendar_source, secondary_close_record, environment="local"):
    validate_authorization(license_manifest, environment)
    date.fromisoformat(asof)
    if not isinstance(calendar_source, str) or not calendar_source.strip():
        raise ValueError("Independent exchange-calendar source is required")
    try:
        text = csv_bytes.decode("utf-8-sig")
        calendar_text = calendar_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Input files must be UTF-8") from exc
    rows = list(csv.DictReader(text.splitlines()))
    if not rows or list(rows[0].keys()) != ["date", "symbol", "close"]:
        raise ValueError("CSV header must be exactly date,symbol,close in that order")
    sessions = [line.strip() for line in calendar_text.splitlines() if line.strip()]
    if len(rows) < 400 or len(rows) != len(sessions):
        raise ValueError("Need >=400 one-to-one NDX closes and calendar sessions")
    if license_manifest.get("symbol") != "NDX":
        raise ValueError("License manifest symbol must identify NDX")
    prices = []
    for row, session in zip(rows, sessions):
        try:
            day = date.fromisoformat(row["date"])
            price = Decimal(row["close"])
        except (ValueError, InvalidOperation) as exc:
            raise ValueError("Invalid date or decimal close") from exc
        if (row["date"] != session or row["symbol"] != "NDX"
                or day.weekday() > 4 or not price.is_finite() or price <= 0):
            raise ValueError("Date, symbol, calendar or close validation failed")
        prices.append(price)
    if sessions != sorted(set(sessions)) or sessions[-1] != asof:
        raise ValueError("Calendar must be unique, ascending and end on asof")
    calendar = xc.get_calendar("XNYS")
    official_sessions = [str(item.date()) for item in calendar.sessions_in_range(sessions[0], sessions[-1])]
    if sessions != official_sessions:
        raise ValueError("Session list does not match the official XNYS exchange calendar")
    secondary = secondary_close_record or {}
    if not isinstance(secondary, dict):
        raise ValueError("Independent final-close evidence must be an object")
    for key in ("provider", "observed", "basis", "value", "source_ref", "terms_ref"):
        if key not in secondary or secondary[key] in (None, ""):
            raise ValueError("Missing independent final-close evidence: " + key)
    if secondary["provider"] == license_manifest["provider"]:
        raise ValueError("Final-close check must use an independent provider")
    if secondary["observed"] != asof or secondary["basis"] != "official_final_close":
        raise ValueError("Independent source must confirm the same-date official final close")
    if secondary.get("usage_rights_confirmed") is not True:
        raise ValueError("Independent source usage rights are not confirmed")
    try:
        secondary_value = Decimal(str(secondary["value"]))
    except InvalidOperation as exc:
        raise ValueError("Invalid independent final close") from exc
    if not secondary_value.is_finite() or secondary_value <= 0:
        raise ValueError("Invalid independent final close")
    if prices[-1].quantize(Decimal("0.01")) != secondary_value.quantize(Decimal("0.01")):
        raise ValueError("Independent final close does not match to 0.01")
    if date.fromisoformat(sessions[0]) < date.fromisoformat(license_manifest["history_start"]):
        raise ValueError("Historical data begins before the licensed coverage window")
    if date.fromisoformat(sessions[-1]) > date.fromisoformat(license_manifest["history_end"]):
        raise ValueError("Historical data ends after the licensed coverage window")
    today = date.today()
    if today < date.fromisoformat(license_manifest["effective_from"]):
        raise ValueError("License is not yet effective")
    if license_manifest.get("effective_to") and today > date.fromisoformat(license_manifest["effective_to"]):
        raise ValueError("License term has expired")
    csv_hash = sha256(csv_bytes)
    calendar_hash = sha256(calendar_bytes)
    authorization_hash = sha256(json.dumps(license_manifest, sort_keys=True).encode("utf-8"))
    secondary_hash = sha256(json.dumps(secondary, sort_keys=True).encode("utf-8"))
    identity = sha256((SCHEMA + "|" + asof + "|" + csv_hash + "|" + calendar_hash
                       + "|" + authorization_hash + "|" + secondary_hash + "|" + environment).encode("utf-8"))
    return {
        "schema_version": SCHEMA,
        "input_id": identity,
        "asof": asof,
        "symbol": "NDX",
        "vendor_ticker": license_manifest["vendor_ticker"],
        "product_code": license_manifest["product_code"],
        "official_close_field": license_manifest["official_close_field"],
        "row_count": len(rows),
        "first_session": sessions[0],
        "last_session": sessions[-1],
        "calendar_source": calendar_source,
        "csv_sha256": csv_hash,
        "calendar_sha256": calendar_hash,
        "authorization_sha256": authorization_hash,
        "secondary_close_check": {
            "provider": secondary["provider"], "observed": secondary["observed"],
            "basis": secondary["basis"], "value": format(secondary_value, "f"),
            "source_ref": secondary["source_ref"], "terms_ref": secondary["terms_ref"],
            "matched_to_0_01": True,
        },
        "environment": environment,
        "raw_data_embedded": False,
        "authorization_status": "EXPLICITLY_CONFIRMED",
    }


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    parser.add_argument("--calendar", required=True)
    parser.add_argument("--license-manifest", required=True)
    parser.add_argument("--asof", required=True)
    parser.add_argument("--calendar-source", required=True)
    parser.add_argument("--secondary-close-json", required=True)
    parser.add_argument("--environment", choices=("local", "cloud"), default="local")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    with open(args.csv, "rb") as f:
        csv_bytes = f.read()
    with open(args.calendar, "rb") as f:
        calendar_bytes = f.read()
    with open(args.license_manifest, encoding="utf-8") as f:
        license_manifest = json.load(f)
    with open(args.secondary_close_json, encoding="utf-8") as f:
        secondary_close_record = json.load(f)
    result = build_input_manifest(csv_bytes, calendar_bytes, license_manifest, args.asof,
                                  args.calendar_source, secondary_close_record, args.environment)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
