---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Markets plugin: stocks, crypto, FX

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
Tickers are on every "standard" dashboard. Keep it keyless or free-key.

## Source facts
- CoinGecko Demo: 100 calls/min per the official rate-limit docs (a 2025 third-party guide said 30/min; trust the official page), roughly 10k calls/month on the free plan per a 2026 comparison (verify on the dashboard). Keyless use is IP rate-limited. Batch many coins into one `simple/price` call to save credits.
- Finnhub free: 60 calls/min, one call per symbol for quotes, US stocks/ETFs/forex/crypto; free historical candles are limited (third-party sources; verify).
- FX: an ECB-based free API such as Frankfurter (verify terms and current URL).
- Stocks are also possible from Stooq CSV or Yahoo's unofficial endpoints; those can break or breach terms, so list them only as fallbacks.

## What
- Config: symbols per provider, interval (market hours aware: slow down when closed), currency.
- Publish `market.<symbol>.price/change/changePercent` with a short time series for sparklines. Cache last values across restarts (history layer).
- Respect rate limits with a shared token bucket; never exceed free tiers.

## Done when
Mocked provider tests, rate-limit tests, docs list free-tier limits and key setup.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

