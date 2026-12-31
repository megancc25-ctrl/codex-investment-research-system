# TAC Pro data foundation — P0 (isolated, research-only)

This directory adds a first, isolated probe for a no-paid-provider A-share EOD data path. It does not modify NQ/FRIE logic, the TAC score weights, A/B/C eligibility rules, account policy, production authorization, or any existing schedule.

## P0 source choice

- BaoStock `query_daily_history_k_AStock(date=...)` is used for a batch daily A-share snapshot. The documented fields include date/code/OHLC/preclose/volume/amount/turn/tradestatus/pctChg/isST. BaoStock documents volume in shares and amount in CNY.
- BaoStock is a secondary research data provider, not an exchange-origin feed. It must not be labelled as direct SSE/SZSE data.
- BaoStock's `query_all_stock` documentation explicitly describes Shanghai/Shenzhen coverage. This probe therefore does **not** assert Beijing Stock Exchange coverage. A `bj.` prefix is counted if returned, but absence of it keeps the full-market gate closed.
- Official exchange pages and CNINFO remain the verification layer for official closes, exchange totals and disclosures.
- AKShare is not included in this P0 runtime. Its upstream source varies by interface; Eastmoney market-data endpoints can be rate-limited. It may be added later only as a source-labelled adapter with per-interface alternatives and rate-limit handling.

## What the probe does

1. Queries BaoStock's trading calendar and searches the latest available completed daily snapshots.
2. Requires two distinct trading dates before calculating day-over-day changes.
3. Validates one observation date per batch, duplicate-free codes, separate volume/amount units, and recalculates each index return from close/preclose.
4. Writes a JSON evidence artifact with retrieval timestamp, observation dates, source, row counts, exchange prefixes, raw aggregate values, previous-day comparison and explicit scope warnings.
5. Never converts turnover value into volume and never treats an empty current-day response as a non-trading day.

## Current limits — intentionally not papered over

- P0 is a data-connectivity and schema probe, not a full TAC data lake.
- Full SH/SZ/BJ universe reconciliation is not yet implemented. Do not label this result “沪深京全A”.
- No validated daily main-force flow, LHB seat-level flow, margin balance, institution research, weighted ROE, unlock/insider-reduction or reliable major-holder cost source is included.
- The artifact retention in this probe is 30 days; it is not a shared persistent database.
- A green smoke test proves only that the endpoint returned parseable data and the listed checks passed on that run. It does not confer production approval or data redistribution rights.

## Run locally

```bash
python -m pip install baostock
python -m tac_pro.baostock_p0_smoke --output artifacts/tac_p0_smoke.json
```

The GitHub workflow is pull-request/manual only and has no cron schedule. It leaves all existing schedules untouched.
