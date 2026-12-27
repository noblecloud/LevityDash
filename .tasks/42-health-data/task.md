---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: [37]
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:10:00Z"
updated: "2026-12-27T15:10:00Z"
---

# Health data plugin: Apple Health, Withings, Oura (Garmin last)

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal asked for health data ("oh! health data!"). Sleep, steps, resting heart rate, weight and readiness are standard ambient-dashboard items.

## Privacy first (decide before building)
This is the most sensitive data in any plugin so far, and the display is visible to guests.
- Off by default; a per-key `show` switch and a per-board "hide health" toggle so a guest or a screenshot never leaks it. No health value in logs.
- The history layer (`lib/plugins/history.py`) stores everything plugins pull, including raw REST responses (`history.recordRaw`). Decide with Neal whether health data goes into the TSDB at all. Default recommendation: store only the published numeric keys, never raw responses, and keep them out of any shared export.
- Tokens are secrets: config or env only, never in a logged URL.

## Routes, easiest first (verify all against official docs; facts from a 12-27 web check)
1. **Apple Health via Health Auto Export (iPhone app).** Apple exposes no server API for Health, so an iPhone app must push it. Health Auto Export can POST JSON to a REST endpoint on a schedule ("since last export", yesterday, previous 7 days), also to MQTT and Home Assistant. REST/MQTT automation is a paid feature (sources disagree on the tier; check the app). Limits: Health is readable only while the phone is unlocked, so data arrives in bursts, not live; automations need the app's widget to run. Needs the webhook receiver (task 37, token auth) or MQTT (task 29). Parse its JSON (metrics list with units and dates) in a small adapter and publish daily and latest values. An iOS Shortcuts automation POSTing a few values to the webhook is a free fallback for a handful of numbers.
2. **Withings (scale, BP, sleep, watch).** Public API, no contract; OAuth 2.0 (client id and secret from the developer dashboard), base URL `wbsapi.withings.net`, scope `user.metrics`, `Measure - Getmeas` for weight, fat, blood pressure. Token refresh needed; do the one-time consent with a small CLI helper that stores the refresh token in config. Python `withings-api` exists and has a demo mode for tests.
3. **Oura (ring).** Library docs say personal access tokens are deprecated and OAuth2 is now required (the date was end of 2025; confirm at cloud.ouraring.com/docs). Endpoints for sleep, readiness and activity; the API has a sandbox with sample data for tests.
4. **Garmin, last.** The official Connect Developer Program is business-use only, starter access is push-only with no history, and new access requests have been reported paused or rejected without notice. The unofficial `python-garminconnect` logs in through Garmin's web login: fragile and outside Garmin's terms, so only as an opt-in, clearly labelled, expect it to break.
5. **Also worth a look later:** Fitbit/Google, WHOOP, Strava (OAuth2 each), and Home Assistant's own health sensors via task 30.

## Keys (names to settle with Neal)
`health.steps`, `health.activeEnergy`, `health.heartRate.resting`, `health.heartRate.latest`, `health.sleep.duration`, `health.sleep.score`, `health.readiness`, `health.weight`, `health.bloodPressure.sys/dia`, `health.workout.latest.type/duration`. Daily series for graphs. "No reading yet today" is `None`, never 0.

## Done when
Apple Health adapter working through the webhook with a recorded sample payload in tests, Withings backend with mocked OAuth/refresh, docs with the privacy switches and a "what is stored where" table. Oura and Garmin as follow-up tasks if Neal wants them.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

## Medication reminders (Neal 12-27)
Goal: a reminder card that disappears when the dose is marked done in the person's normal tracker, with no extra interaction on the display or phone.

What exists (12-27 web check; verify):
- **Apple Health Medications** (built into iOS Health and the Watch Medications app) is the best fit: the user already logs doses there. Health Auto Export's App Store listing says it can export Medications data, so a logged dose can ride the same REST push as route 1. Not confirmed: which fields it outputs (taken/skipped/scheduled time, medication name) and whether that works on the newest iOS. Test with a real export before designing around it. Apple's HealthKit Medications API (WWDC25) is what such apps read.
- Third-party trackers (On Dose, Cadence, Remindose, Pill Reminder) offer CSV/PDF export or Apple Health sync, but none showed a webhook or REST API for dose events. Medisafe syncs to HealthKit and has a community Home Assistant integration (`ha-medisafe`, sensors for upcoming/taken/skipped/missed doses and pills left) that has not been updated since Feb 2023, so it may be broken. Prefer anything that writes to Apple Health, since one route then covers all of them.

Design:
- LevityDash needs to know when a dose is DUE, which an export of past logs does not say. Two ways: (a) read the schedule and the dose log from the export if it contains them; (b) the user lists dose windows in config (`morning 08:00 +/- 2h`), and a logged dose inside the window clears it. (b) works with any tracker and is the fallback.
- Keys: `meds.due.count`, `meds.due.N.label`, `meds.due.N.since`, `meds.nextDose.time`, `meds.takenToday.count`, `meds.missed.count`. Clear a slot the moment a matching dose log arrives; expire stale ones.
- Privacy: show a generic label ("Morning meds") by default, never a drug name, unless the user opts in. Medication data stays out of logs and the TSDB raw store. Hidden by the board-level privacy toggle.
- Latency caveat: Health Auto Export only syncs when the phone is unlocked, so "marked done" can lag. Say this in the docs and show a "last synced" age.
