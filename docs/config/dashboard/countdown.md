# Countdown

`preset: countdown` shows the time until a thing and gets louder as it comes closer: `5 days` turns into `3 h 20 min`, then `42:10`, then `0:09`, with the colour, size and effects changing at set times. Examples: a delivery window, a seedling's germination date, the next bus, a deadline, sunset.

![Countdown cards: five days, amber under three hours, amber minutes:seconds, coral with a beam under ten minutes, the done state, a room-size card, a fixed date and a recurring rule](../../design-references/countdown.png)

```yaml
- preset: countdown
  geometry: {x: 4%, y: 20%, width: 30%, height: 30%}
  props:
    title: Parcel arrives
    target: parcel.eta                 # a timestamp key; or '2027-01-09T12:00'; or next(Fri 18:00)
    escalate:
      - {under: 2d,  color: $text}
      - {under: 3h,  color: $warn}
      - {under: 10m, color: $bad, beam: true, sticky: true}
    done: {text: Now, hold: 5m}        # then hides
```

A full board is `docs/design-references/countdown.levity` (scenario `countdown`).

## Target

`target` is one of:

- a **timestamp key**: a key whose value is a date and time, such as `parcel.eta` or `environment.light.sunset`. The schema type must be `datetime` (`type: datetime`, `unit: epoch` or `ISO8601`).
- a **fixed ISO time** in quotes: `'2027-01-09T12:00'`. A clock-less time is local wall-clock time; an offset or `Z` is respected. A YAML timestamp value (an unquoted datetime) works too.
- a **recurring rule**: `next(Fri 18:00)`, or a daily `next(18:00)`. See **Recurrence**.

The preset writes the value as `until(<target>)`, which counts down at one update a second while shown. A target key that has no value hides the card.

## Escalation steps

`escalate` is a list of `{under, color, size, weight, beam, sticky}` steps. A step applies while the remaining time is **strictly under** its `under` and at or above the next smaller threshold; the base item (`color`, `weight`, `valueHeight`) applies at or above the largest `under`. The list may be in any order; thresholds must differ. A time exactly on a threshold belongs to the slower step, so `under: 3h` starts at 2:59:59.

| Step property | Meaning |
| --- | --- |
| `under` | The time left when this step starts: a duration such as `2d`, `3h`, `10m`, `90s`. |
| `color` | Colour of the value during this step; unset keeps the preset's `color`. |
| `size` | Text height of the value during this step, such as `92%`; unset keeps `valueHeight`. |
| `weight` | Weight of the value; unset keeps the preset's `weight`. |
| `beam` | `true` turns on a beam around the card while this step applies, or a `beam:` mapping such as `{size: pulse-inner, variant: sunset}`. |
| `sticky` | `true` makes the card sticky in a `band` while this step applies. |

`beam` and `sticky` are set on the card itself, following the union of the steps that ask for them, so an urgent card pins itself and gets a travelling outline without a second item. A board render can pass `beam: {phase: 0.4}` on the instance to freeze the beam at a known point.

The default ladder is `{under: 2d, color: $text}`, `{under: 3h, color: $warn}`, `{under: 10m, color: $bad, size: 92%, beam: true, sticky: true}`. In a `band`, the sticky card pins at `sticky-slot` (default `first`) while its step applies and releases when the target passes or the next step no longer asks for it:

```yaml
- type: band
  visible: 2
  sticky-slot: first
  items:
    - preset: countdown
      props: {title: Next bus, target: transit.bus.next}
```

## States

- **Counting**: the value and the escalation step for the time left. The clock line under it (close size) shows the target's time, such as `at 4:30 pm`.
- **Passed**: shows `done.text` (default `Now`, muted) for `done.hold` (default `5m`), then the whole card hides. It never shows a negative count. Set `done: null` to hide as soon as it passes.
- **No target**: the card hides. A target key with no value yet, or cleared with `None`, has nothing to count; there is no placeholder.
- **Stale**: when a target key has not been published for `stale-after` (default `15m`, `null` turns the note off), the card **keeps counting to the last known target** and adds a muted `(unconfirmed)` note: a target is a fact that may have moved. The note uses `reading_age(target) >= stale-after`. A fixed time or recurring rule has no source, so it is never marked stale.
- **Unknown**: not applicable: a missing target is hidden, not shown as zero.

## Two sizes

| Size | What it shows | Value format |
| --- | --- | --- |
| `close` (default) | The title, the two-unit value, and the target's clock time below (`3 h 20 min`, `at 4:30 pm`), plus the stale note. | `escalate` |
| `room` | One unit, big, colour carries urgency; the last hour switches to `mm:ss`; no clock line, and the stale note is a small line under the value. | `escalate-short` |

Sizes are shares of the card and theme tokens, never pixels. The value text can use `change-animation: roll` (the default) or `flip` so changing digits roll rather than jump.

## Recurrence and daylight saving

`next(Fri 18:00)` is an expression function returning the next occurrence of a weekday at a clock time; `next(18:00)` is the next occurrence of that time every day. The next occurrence is strictly later: exactly at 18:00 on Friday, `next(Fri 18:00)` is the following Friday.

Rules work in **wall-clock time** in the system time zone, with these daylight-saving rules:

- Across a change, the clock time stays the same: `next(Sun 18:00)` on the Saturday before spring forward is 18:00 daylight time, 29 real hours later, not 30.
- A time skipped in spring (`02:30` on the Sunday clocks jump from 02:00 to 03:00) moves forward by the gap to `03:30`.
- A time that happens twice in autumn is its first occurrence.

`until()`/`since()` count in real elapsed seconds, so a countdown across a change is not an hour off.

## Expressions

`until()` and `since()` return a duration (a time measurement) that compares with duration spans:

| Expression | Meaning |
| --- | --- |
| `until(parcel.eta)` | How long until the key's time; negative once passed. |
| `since(parcel.eta)` | How long since the key's time; positive once passed. |
| `until('2027-01-09T12:00')` | Until a fixed ISO time. |
| `until(next(Fri 18:00))` | Until the next recurring time. |
| `reading_age(parcel.eta)` | How long ago the key was published, like `event_age` (hours from an hour up, minutes under it). |

A missing input gives no value, never `0`. `format: escalate` writes a duration stepped from days to `3 h 20 min` to `42:10` to `0:09`; `format: escalate-short` keeps one unit until the last hour (`5 days`, `3 h`, then `42:10`). Both show floor seconds and clamp a passed or negative duration to `0:00`. See [expressions](expressions.md).

## Properties

| Property | Default | Meaning |
| --- | --- | --- |
| `target` | `environment.light.sunset` | A timestamp key, a fixed ISO time, or `next(Fri 18:00)`. |
| `title` | unset | Header line; unset (or null) draws no header. |
| `escalate` | the three-step ladder above | Steps of `{under, color, size, weight, beam, sticky}`. |
| `done` | `{text: Now, hold: 5m}` | What shows when passed, and for how long; `null` hides at once. |
| `stale-after` | `15m` | How long without a publish of the target key marks it unconfirmed; `null` leaves the note out. |
| `stale-text` | `(unconfirmed)` | The muted note beside a stale target. |
| `size` | `close` | `close` or `room`. |
| `padding` | `$space_3` | Padding between the card edge and its content. |
| `spacing` | `$space_1` | Space between the title and the value. |
| `titleHeight` | `0.55cm` | Height of the header line. |
| `titleColor`, `titleFont` | `$muted`, `$display` | Header colour and font. |
| `color`, `font`, `weight` | `$text`, `$display`, `Bold` | The value before a step changes it. |
| `valueHeight` | unset | Text height of the value; unset is `80%` close and `86%` room. |
| `change-animation` | `roll` | Change animation of the digits, or `null` for none. |
| `clockColor`, `clockFont` | `$muted`, `$body` | The clock line and stale note. |
| `clockFormat` | `%-I:%M %p` | strftime format of the clock line, written lower case: `4:30 pm`. |
| `clockSize` | `64%` | Text height of the clock line. |
| `doneColor`, `doneFont` | `$muted`, `$display` | The done text. |
| `doneHeight` | `64%` | Text height of the done text. |

## Writing the source

A plugin publishes a timestamp key with `type: datetime` in its schema (`unit: epoch` for seconds, or `ISO8601`), and clears it with `None` when it does not know the target. The tests cover the escalation boundaries, states and daylight-saving rules in `tests/test_countdown.py`, `tests/plugins/test_expressions.py` and `tests/ui/test_escalate_format.py`.
