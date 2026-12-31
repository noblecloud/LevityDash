# Sentence

One line of plain language built from data and chosen by rules: "Raining, easing in 20 min", "Dry until 4 pm, then rain", "Warmer than usual for the time of year", "Door closed for now". Words read across the room, so the same sentence can be big and short there and show its numbers up close.

![The sentence preset at two sizes for a raining, dry-until, warmer, usual and missing-field clause](../../design-references/sentence.png)

Made-up example: `docs/design-references/sentence.levity` with scenario `sentence`, rendered by `docs/design-references/starter/render.sh docs/design-references/sentence.levity sentence.png sentence`.

Every sentence is a template the board author wrote. No language model is in the loop: the same readings always make the same words, the rules are fast, and a translation only has to replace the strings in the board file.

## How a sentence is chosen

`preset: sentence` is a `switch` of `text` items, one per rule. The first rule whose `when:` holds is the one shown; a rule with no `when:` (or `when: true`) is the default and catches everything else. A rule's `when:` is any [value-source expression](expressions.md) that gives true or false, or a truthy key; compare a timestamp to a duration with `until(key) < 6h`, not with `key < 6h`.

```yaml
- preset: sentence
  geometry: {x: 4%, y: 4%, width: 92%, height: 10%}
  props:
    rules:
      - when: 'rain.now > 0'
        text: 'Raining, easing {rain.stops:in}'
      - when: 'until(rain.next_start) < 6h'
        text: 'Dry until {rain.next_start:time}, then rain'
      - when: 'true'
        text: '{percentile(environment.temperature.temperature, season):words} for the time of year'
    change-animation: blur
```

When a rule changes, the switch follows the same `hold` and `fade` as any other switch: the new clause must hold for `hold` before the switch flips, then the old words fade out and the new ones in. The `text` items also carry `change-animation: blur` (or `typewriter`, `roll`, `none`) when a value inside the clause changes without the rule changing.

## Fields inside text

Any `text` item — not only the preset's — can carry live fields. Write `{source}` or `{source:format}`, where `source` is a key or a value-source expression (the same syntax `when:` takes), and `format` is one of:

| Field | Shows |
|---|---|
| `{rain.next_start:time}` | A timestamp as a clock time in the configured timezone: `4 pm`, `4:30 pm` or `16:00`, twelve or twenty-four hour from the locale |
| `{rain.stops:in}` | Time until a timestamp or a duration: `in 20 min`; a past time reads `now` |
| `{rain.stops:ago}` | Time since a timestamp or a duration: `20 min ago`; a future time reads `in 20 min` |
| `{x:rounded}` | The number rounded to a whole number (`61.5` → `62`), with the unit symbol for a reading (`62°`) |
| `{x:unit}` | The reading as its unit formats it (`61.5°`, `45%`) |
| `{parts:and}` | A list joined as words: `a and b`, `a, b and c` |
| `{n:plural(day, days)}` | `day` when the number is 1, `days` otherwise; add a third word for zero: `{n:plural(day, days, no days)}` |
| `{percentile(key, season):words}` | A percentile as usual-range words: `much warmer than usual`, `warmer than usual`, `usual`, `cooler than usual`, `much cooler than usual` |
| `{x}` | The reading in its own format: a datetime as a clock time, a duration as `20 min`, a reading with its unit, a number as written |

A span is written in seconds, minutes, hours or days: `now` under a second, then `12 sec`, `20 min`, `4 hr`, `1 day` or `2 days`. `{{` and `}}` write literal braces. A field whose source has no value — a cleared key, an expression over missing inputs, history below `min_samples`, or a value that cannot take the format — makes the whole template unresolved: the item hides instead of printing `None`, `nan` or a brace. In a `sentence` that hides the clause and the switch tries its next rule.

## The preset

| Property | Default | What it does |
|---|---|---|
| `rules` | `[]` | The clauses, each `{when, text, short, detail}`; the first whose `when` holds shows; no `when` (or `when: true`) is the default |
| `short_below` | `140` | Box height in pixels under which a rule's `short` words are used, when it has them |
| `stale_after` | `1h` | A reading older than this marks the shown clause stale; `null` turns the check off |
| `stale_note` | `(as of {time})` | Muted words added to a stale clause; `{time}` is the reading's clock time |
| `font` | `$display` | Font of the sentence |
| `weight` | `Medium` | Weight of the sentence |
| `color` | `$text` | Colour of the sentence |
| `alignment` | `CenterLeft` | Where the sentence sits in its box |
| `hold` | `5s` | Seconds a chosen clause must stay true before the switch flips |
| `fade` | `0.15s` | Seconds the old clause fades out and the new one in |
| `wrap` | `2` | Long clauses shrink to a floor, then wrap to this many lines, then elide the last line; `null` keeps one line |
| `change-animation` | `blur` | Change animation of the words when a field changes without the rule changing; `null` for none |

The preset's labels always use `text-scale-type: fill`, so the words fill the box height instead of the font's full line box. A rule may also be `when: false` to leave it out while its words stay in the file.

## Two sizes

- **Across the room.** Give each rule a `short:` of about six words; it is used while the box is shorter than `short_below` pixels. The rule's `when:` still decides whether the rule holds, and the short form still checks the long form's fields (it carries them as `requires`), so a missing field skips the short clause as well. A rule without `short:` shows its main words at both sizes.
- **Up close.** A rule's `detail:` is a muted second line under the main clause, for the numbers behind the words: `{gauge.level:unit} now, typical {typical(gauge.level, season):unit}`. It can be plain words or its own template with fields; while any of its fields has no value, only the detail line hides and the main clause stays. With a detail line the main clause takes the top two-thirds of the box and the detail the bottom third.

A long main clause shrinks as its box asks, down to a floor of about 55% of the size its height allows; if it still does not fit, `wrap: 2` breaks it at the word boundary that balances two lines, down to about 40%, and if that is still too wide it trims the last line and adds `…`. Nothing is cut from the stored words: the board keeps the full template.

## Empty and stale

- **A field has no value.** The clause that uses it is skipped and the next rule is tried. The detail line of a shown clause hides on its own, leaving the main clause.
- **No rule matches.** Nothing shows: the switch has no active child and the sentence hides. Give the last rule no `when:` to always have words.
- **A reading is stale.** When the oldest reading the shown clause uses is older than `stale_after` (default `1h`, `null` off), a muted `(as of 3:10)` note is appended to the detail line — or stands alone when there is no detail. The stale value is never presented as current. `stale_note` replaces the wording, with `{time}` for the reading's clock time.

## The example

`docs/design-references/sentence.levity` shows the same rule list at both sizes for five states, each made true by `docs/design-references/scenarios/sentence.yaml`:

- **Raining now:** `rain.chance > 0`, easing in 20 minutes.
- **Dry until a time:** no rain now, next start four hours away.
- **Warmer than usual** and **usual:** no rain, dry for another day, and a reading compared with its usual range through `percentile(...)` and `typical(...)` from [Is this normal?](normal.md). Both thermal readings share one synthetic autumn history.
- **Missing field:** the first clause reads a key with no value and is skipped; the second clause, "Door closed for now", shows.

The scenario makes each rule true in turn by giving every column its own namespaced readings; `sentence.rain`, `sentence.dry`, `sentence.warm`, `sentence.usual` and `sentence.skip` hold no real place or person.
