---
status: DONE
priority: normal
depends_on: [66]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Is this normal?

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
Today's value placed among what it usually is, in words and in a small picture: "warmer than 90% of late Decembers", "using twice the usual power for 3 pm", "quietest Tuesday this month". It makes nearly any number meaningful.

## Is it new?
**Not a new item.** It is a few new expression functions plus presets, and it unlocks tasks 57 (sentence), 52 (status) and 64 (ambient). Expressions today have `min`, `max`, `avg`, `at`, `sum` and `event*` over windows (`docs/config/dashboard/expressions.md`); there is no percentile or typical value.

New functions (names are suggestions):
- `percentile(key, scope)`: where the key's current value falls (0 to 100) among its values in the same scope. Scopes: `season` (same time of year, 15 days either side, in every year stored), `hour` (same hour of day, last N days), `weekday-hour` (same weekday and hour, last N weeks).
- `typical(key, scope)`: the median for that scope. `spread(key, scope)`: the 10th and 90th percentile.
- `anomaly(key, scope)`: value minus typical, in the key's unit.
All return nothing (not 0) below `min-samples`, and say so: a `typical_basis` key (or a returned count) lets a sentence say "based on 41 days".

## Where the history comes from
1. **The user's own history** in the time-series store (InfluxDB, QuestDB or SQLite, whichever is configured). Honest but short: a new install has weeks, not years.
2. **A climate baseline** plugin for outdoor weather keys: daily normals from an open archive (Open-Meteo's historical API, 30 years, no key), published as `<key>.normal` and `.p10`/`.p90` per day of year. Publish it so a later forecast-vs-reality comparison can reuse the same file. Keep it a plugin task (`.tasks/NN` follow-up) and make `percentile(..., season)` prefer it when present.

## Presets
- `normal-badge`: one line of words, such as "Warmer than usual" with a small arrow, colour from `anomaly` mapped to the theme's scale.
- `normal-bar`: a thin distribution strip (10th to 90th as a soft band, median tick) with a dot for now, built on the `band`/`violin` plot code.
```yaml
- preset: normal-badge
  props: {key: environment.temperature.temperature, scope: season, words: true}
```

## Two sizes
- **Across the room:** one word and an arrow ("Usual", "Warm", "Very warm"), colour only for the unusual end. A normal day shows nothing coloured.
- **Up close:** the percentile in words, the typical value, the basis ("41 days"), and the strip.

## Empty and stale
- **Too little history:** the badge hides and the strip shows "learning, 9 of 14 days". It never shows a made-up percentile.
- **Key stale:** the comparison dims; it never compares an old value to now.
- **Units:** results are unit-aware (a Celsius key and a Fahrenheit display agree).

## Done when
A synthetic three-year series with a known 90th percentile returns 90 +/- 1; scopes behave across a year boundary; below `min-samples` returns nothing; expression docs and the design guide list the functions.

## How to check
Unit tests on generated series; render the badge and strip at both sizes for low, usual and high; confirm in a board that a `when:` can use `percentile(...) > 90`.
