---
status: TODO
priority: normal
depends_on: [28, 41]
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

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

