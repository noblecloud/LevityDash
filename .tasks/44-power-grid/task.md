---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:30:00Z"
updated: "2026-12-27T15:30:00Z"
---

# Power grid plugin: demand, generation mix, carbon intensity, prices

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal asked for "energy grid info": how stressed the grid is, what it is burning, how dirty or expensive power is right now. Good ambient data, and it pairs with the home energy task (45) and Home Assistant (30).

## Sources (facts from a 12-27 web check; verify against official docs)
1. **EIA Open Data API v2** (api.eia.gov/v2, free key from eia.gov/opendata). Hourly electricity by balancing authority. `electricity/rto/fuel-type-data/data/` returns generation by fuel type per respondent (period, respondent, fueltype, value in megawatthours); there is also a demand/forecast-demand dataset under `electricity/rto/` (exact path and facets not confirmed: read the EIA docs). Covers every US balancing authority with one scheme; data lags about an hour or more, so "right now" is "latest hour". Best default for the US because it is free, stable and uniform.
2. **PJM Data Miner 2** (apiportal.pjm.com, needs a free PJM account for an API key). Real-time five-minute LMP (price) feeds, instantaneous load (`api.pjm.com/syndication/v1/inst_load`), forecast load. Non-members are limited to 6 requests a minute and 50K rows per fetch; PJM says its data is for internal use only and redistribution needs a licence, so keep it as private display use and never republish raw data. Whether a free key covers every feed is not confirmed. Only relevant if the user is inside PJM; other grids have equivalents (ERCOT, CAISO, NYISO, ISO-NE, MISO), listed by the `gridstatus` Python project, which wraps many of them and is worth reading before writing parsers (check its licence).
3. **Carbon intensity.** Electricity Maps free tier: non-commercial, one zone, real-time plus the last 24 hours, no forecasts (paid trial adds them). WattTime: free marginal-emissions access is limited (relative real-time value for the past month; absolute data free for one region only). UK National Grid's carbon intensity API exists for Great Britain but terms were not confirmed. Offer Electricity Maps as an optional backend; EIA's fuel mix lets the plugin compute an approximate carbon intensity itself with published emission factors, which needs no key and no third party.
4. **Prices to the home:** retail time-of-use rates and dynamic tariffs are utility-specific (Octopus Agile in the UK has a public API; US utilities mostly do not). Support a manual rate schedule in config (peak/off-peak windows and prices) so "is power cheap now" works anywhere. Real-time wholesale price (LMP) is a different thing from the home's rate; label it clearly.

## What
- Plugin `Grid` with backends `eia`, `pjm` (optional), `electricitymaps` (optional) and a `tariff` schedule. Config: balancing authority code, API keys (env or config), refresh (EIA hourly, PJM 5 min).
- Keys: `grid.demand`, `grid.demand.forecast`, `grid.generation.<fuel>` (share as fraction), `grid.renewables.share`, `grid.carbon.intensity` (gCO2/kWh, with `grid.carbon.level` low/medium/high), `grid.price.wholesale`, `grid.tariff.now` and `grid.tariff.next.change`. A 24 h series of demand and mix for a graph.
- Alerts as plain keys, not UI: `grid.alert.active` (e.g. a conservation request or emergency) only if a backend gives a reliable signal; do not guess.
- Freshness: EIA lags, so publish the period it describes (`grid.asOf`) so a card can show the age.

## Done when
Recorded responses in tests, mix-to-carbon computation tested with a known mix, docs listing keys and how to get each API key, and a scenario with made-up values.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
