---
status: DONE
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Countdown

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
Time until a thing, and it gets louder as it gets close: "11 days" turns into "3 hours" into "12:30" into "0:09", with colour, size and, for the last minutes, a beam around the card. Examples (made up): a delivery window, a seedling's expected germination date, the next bus, a deadline, sunset.

## Is it new?
**No: a preset plus two small pieces.** Most of it exists: a duration format on text (the `alert-strip` preset passes `format: duration`), `color: {scale:, of:}` (colour following a value), `beam` (a travelling outline), `sticky:` in `band` (pin an urgent card), `when:`, and the expression language with `event_age`. Missing: a way to say "time until a timestamp" and a stepped format.

Add:
- an expression `until(x)` / `since(x)` where `x` is a timestamp key, an ISO time, or a recurring rule (`next(Fri 18:00)`), returning a duration that counts down;
- a stepped duration format `escalate`: more than 2 days "5 days"; over an hour "3 h 20 min"; under an hour "42:10"; under a minute "0:09";
- `preset: countdown` with `escalate:` steps that change colour, size and effects at set times.

## Board file
```yaml
- preset: countdown
  geometry: {x: 4%, y: 20%, width: 30%, height: 30%}
  props:
    title: Parcel arrives
    target: parcel.eta                 # a timestamp key; or '2027-01-09T12:00'
    escalate:
      - {under: 2d,  color: $text}
      - {under: 3h,  color: $warn}
      - {under: 10m, color: $bad, beam: true, sticky: true}
    done: {text: Now, hold: 5m}        # then hides
```

## Data it needs
A timestamp. Timestamp keys must be a real type in the schema (see task 57's note); a fixed date written in the board file also works. Recurrence needs the system time zone and a clear rule on DST.

## What it reuses
Duration format, scale colours, `beam`, `sticky`, `when:`, `change-animation: flip` or `roll` for the digits.

## Two sizes
- **Across the room:** one unit only ("3 h"), big, colour carries urgency; the last minutes switch to `mm:ss` at a bigger size.
- **Up close:** two units and the target's clock time ("3 h 20 min, at 4:30 pm") under the title.

## Empty and stale
- **No target:** hide the card.
- **Passed:** show the `done` text for `hold`, then hide. Never show a negative count.
- **Source stale:** keep counting to the last known target but add "(unconfirmed)", muted; a target is a fact that may have moved.

## Done when
Escalation steps fire at exact times in a frozen-clock test (`render_dashboard.py --freeze-time`); DST day handled; the sticky band card appears at the right time; docs page and design-guide row.

## How to check
Render the same board at five frozen times from 5 days to 9 seconds before the target; no negative or "0 days 0 h" text.
