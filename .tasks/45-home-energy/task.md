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

# Home energy plugin: solar, battery, whole-home power

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal asked for "home power generation status". Neal has not said which hardware he has (or plans to have), so this task is a menu: build the backend for the gear he actually owns first, and the generic routes cover the rest.

## Cheapest coverage first
- **Generic routes:** many inverters and meters already work through the generic JSON plugin (39), MQTT (29) or Home Assistant (30): Home Assistant has integrations for most inverters and its energy dashboard entities (solar power, grid import/export, battery charge) map straight to keys. Victron Venus OS publishes MQTT. Shelly EM/Pro EM meters have a local HTTP JSON API and MQTT. Write docs with ready-made mappings for these before writing dedicated code.
- Only write a dedicated backend when the generic route is bad (token dance, odd auth, awkward JSON).

## Dedicated backends worth considering (verify each against vendor docs)
1. **Fronius** (local, no key): JSON at `/solar_api/v1/GetPowerFlowRealtimeData.fcgi` on the inverter's IP gives PV, load, grid and battery power in one call, and it is the fast one. Values are `null` in standby (publish `None`). Official Solar API V1 PDF is the reference; a `PyFronius` library exists.
2. **Enphase IQ Gateway** (local, token): newer firmware needs a JWT token fetched from Enphase's cloud with the account login (valid about a year), then local calls such as `/api/v1/production` (non-metered) or `/ivp/pdm/energy`. Community projects (pyenphase, used by Home Assistant) track firmware changes; depend on one rather than reimplementing. The token renewal is the awkward bit: store the token only, never the account password.
3. **Tesla Powerwall** (local API on the gateway; newer firmware needs the gateway password) and **SolarEdge** (cloud monitoring API with an API key and a daily request cap) and **SMA/Huawei/Growatt/Victron**: not researched yet; research only when Neal says he has one.
4. **Whole-home consumption:** Shelly EM, IotaWatt, Emporia Vue (cloud) and the utility's own smart-meter feed (Green Button / utility API, or a local reader on the meter's port) give "how much am I using now".

## What
- Plugin `HomeEnergy` with backends enabled per device in its toml (host, token via env or config).
- Keys: `energy.solar.power`, `energy.solar.today`, `energy.home.power`, `energy.grid.power` (positive = importing, negative = exporting; document the sign), `energy.battery.charge` (fraction), `energy.battery.power`, `energy.today.import/export/self-consumed`. A day-long power series for a graph.
- Derived keys via the existing computed-key support (`lib/plugins/computed.py`): self-sufficiency share, solar vs forecast cloud cover (ties to the sky data).
- A dead inverter at night is not an error: solar power is 0 at night, `None` when the device is unreachable.

## Done when
Recorded local responses for the chosen device in tests, a documented generic mapping for at least one inverter via task 39 or 30, and a scenario with made-up values. Ask Neal what hardware he has before picking the dedicated backend.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
