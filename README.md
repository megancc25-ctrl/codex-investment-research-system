# NQ-Sentinel Pro Hybrid

Market-only research system for US Nasdaq-100 and semiconductor risk. The GitHub runner processes **public market data only**; private holdings stay in a local Obsidian vault.

**Status:** research prototype. Not live trading, not an independently verified market data feed, and not validated for investment execution. See `nq_sentinel_pro/README.md` for installation and limitations.

Never upload brokerage statements, account values, private portfolio configurations or an Obsidian vault to this public repository.


## Active Core100 strategy override

The current 513390 execution rule is documented in [V7.2-Core100-CHANGELOG.md](V7.2-Core100-CHANGELOG.md): premium / IOPV premium filters, including the former 2.5% gate, are removed. Strategy eligibility depends only on V7.2-Core100 Scheme B rules and triggered conditions. No other strategy parameter or execution permission is changed.
