---
status: TODO
priority: high
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Calendar plugin: ICS/CalDAV feeds to upcoming events

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
Next event, today's agenda, countdowns and birthdays are on every ambient dashboard. ICS URLs (Google, iCloud, Outlook, Nextcloud all give one) need no OAuth.

## What
- Config: list of calendars (`url`, `name`, `color`, optional basic auth), refresh interval (15 min default), horizon (days).
- Parse with `icalendar` plus `recurring-ical-events` (RRULE expansion and timezones are the hard part; do not hand-roll). Handle all-day events, floating times and DST.
- Publish: `calendar.next.title/start/end/location`, `calendar.today.count`, `calendar.today.N.title/time` for N=1..K slots (slot pattern as in Host top-N), and per-calendar variants. A time series of upcoming events so a timeline/graph item can plot them.
- Optional CalDAV later.

## Done when
Tests with fixture .ics files covering recurrence, all-day, timezone and exceptions; docs list tested providers.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

