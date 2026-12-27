---
status: TODO
priority: normal
depends_on: [28]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Email and messages status plugin (unread counts, newest sender)

Neal asked for this on 12-27 ("i don't see email or message status on the list"). A glanceable "3 unread, newest from X" is a standard dashboard item, but it touches private data, so scope it carefully.

## Options by effort (pick with Neal)
- **Email by IMAP** (any provider with an app password): `STATUS INBOX (UNSEEN)` for the count and a header-only fetch for newest sender and subject. IMAP IDLE gives push. Works with iCloud, Fastmail, Gmail (app password) and self-hosted mail. Publish `mail.<account>.unread`, `mail.<account>.latest.from/subject/time`. Never fetch bodies; keep subjects off the display unless the user opts in (a wall display is visible to guests).
- **Gmail / Microsoft Graph by OAuth:** richer (labels, threads) but needs an OAuth app, token refresh and a consent screen. Later.
- **Messages:** there is no open API for iMessage; iMessage counts would need a Mac-local reader of the Messages database (needs Full Disk Access, fragile; lev is a Mac, so it is technically possible but sits on private data). Easier, supported routes: Slack (bot or user token, `conversations.list` unread counts), Discord (bot, mentions only), Matrix (open API), Telegram bot, and ntfy/Pushover feeds. Start with Matrix and Slack, treat iMessage as a research spike with Neal's explicit OK.
- **Notifications generally:** an ntfy topic subscriber is tiny and covers anything that can send a push (scripts, apps, servers); pairs with the webhook task (37).

## What
- Plugin `Mail` (IMAP first) and `Messages` (Matrix/Slack/ntfy backends), each off by default, secrets from config or env, never logged.
- Privacy switch per account: `show-sender`, `show-subject` (default off), so a screenshot or a guest never leaks them.
- Keys declare freshness so a dropped connection shows stale rather than "0 unread".

## Done when
IMAP mocked-server tests (count, new mail, reconnect, auth failure), docs with the privacy defaults, and one backend of `Messages`.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

