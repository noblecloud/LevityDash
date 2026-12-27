---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-27T16:00:00Z"
---

# Sentence

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
One line of plain language built from data and chosen by rules: "Dry until 4, then rain", "Back to normal in 20 minutes", "Warmer than yesterday", "Door left open for 12 minutes". It reads across a room because it is words, not numbers.

## Is it new?
Not as an item. Two pieces:
1. **Interpolation in text.** A `text` item shows fixed words; nothing in the dashboard reference lets text carry a live value, a time or a duration written naturally. Add `{key}` and `{expression}` fields with formats: `{rain.next_start:time}` ("4 pm"), `{x:ago}`, `{x:in}` ("in 20 min"), `{x:rounded}`, `{x:unit}`, `{list:and}`, and a plural helper (`{n:plural(one, many)}`).
2. **Rules.** A first-match list of clauses, each with a `when:` (`when:` already exists on every item, and `switch` picks the first true child). So `preset: sentence` is a `switch` of text items, not a new display.

No generated language and no model in the loop: every sentence is a template the board author wrote, so it is predictable, fast and translatable (keep templates in the board file; no text hard-coded in code).

## Board file
```yaml
- preset: sentence
  geometry: {x: 4%, y: 4%, width: 92%, height: 10%}
  props:
    rules:
      - when: 'rain.now > 0'
        text: 'Raining, easing {rain.stops:in}'
      - when: 'rain.next_start and rain.next_start < 6h'
        text: 'Dry until {rain.next_start:time}, then rain'
      - when: 'true'
        text: '{percentile(environment.temperature.temperature, season):words} for the time of year'
    change-animation: blur
```

## Data it needs
Whatever the clauses read. `{x:time}` and `{x:in}` need keys that hold timestamps: confirm with the plugin thread that a timestamp key is a first-class type (`data-model-spec.md` lists `epoch` / `ISO8601` as intended). Task 56 supplies "warmer than usual" words.

## What it reuses
`switch` and `when:`, the expression language, `text-scale-type: fill` so the line fits its box, `change-animation` (the typewriter and blur styles read well on text that changes), unit formatting from the key.

## Two sizes
- **Across the room:** keep to about six words: the author's rules should have a short form. Add a `short:` per rule that is used when the item is under a height threshold.
- **Up close:** the full clause plus a muted second line (`detail:`) with the numbers behind it.
Long clauses shrink to a floor, then wrap to two lines, then elide.

## Empty and stale
- A clause whose field has no value is **skipped** and the next rule is tried; never print "None" or "...".
- No rule matches: the item hides.
- Stale source: append a muted "(as of 3:10)" to the clause that uses it, and never state a stale fact as current.

## Done when
Interpolation formats are unit-tested (time zones, 12/24 hour from locale, plural); the first-true rule wins; a missing field skips; docs page `docs/config/dashboard/sentence.md`; one example board in the design guide.

## How to check
Render each rule's output as a still with scenarios that make each rule true in turn, at both sizes; test that no rendered text contains `None`, `nan` or braces.
