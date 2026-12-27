---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Now Playing: Plex, Jellyfin, Sonos (local first), Spotify last

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Album art and "what's playing" is the classic ambient-display feature, and Neal's board already does rich visuals around it.

## Source facts
- Spotify: since February 2026 Development Mode needs the app owner to have Premium, allows one Client ID and up to 5 authorized users, and limits access to a smaller endpoint set (existing apps' migration was postponed per Spotify's community post; read the official changelog before building). That is fine for one person's wall display, but it makes Spotify the least attractive first target.
- Plex (`/status/sessions` with `X-Plex-Token`), Jellyfin/Emby (`/Sessions` with an API key) and Sonos (local control API / UPnP) are local, free and need no developer-program approval (verify details at implementation).

## What
- Plugin `NowPlaying` with pluggable backends; ship Jellyfin + Plex first, then Sonos, then Spotify as optional.
- Publish `media.state` (playing/paused/idle), `media.title/artist/album/duration/position`, and `media.art` as a cached local image path or URL the card can load (check how other items load images; cap size).
- Position is interpolated between polls (poll 2-5 s only while playing, 30 s idle).
- Palette from album art as a key (dominant colour) so the sky/glass can react to it later; optional.

## Done when
Backend interface, two backends with mocked tests, docs, and a card or complication example kept optional.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

