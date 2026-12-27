---
status: TODO
priority: normal
depends_on: [41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:30:00Z"
updated: "2026-12-27T16:30:00Z"
---

# Pictures from plugins (bytes that travel)

Written 12-27 by the thread "Write tasks for new display types", after the plugin thread said a plugin-side cache path cannot work when the backend runs on another machine. Supports task 53 (image item). Examples are made up.

## Problem
A plugin may only have a picture as bytes: album art embedded in a track, a camera frame, a generated chart. If it writes a file and publishes the path, the display (a different machine in remote mode) has no such file. Today a plain `https://` URL in a text key works; bytes do not.

## What to build
- A way for a plugin to publish a picture: `self.asset(name, bytes, mime)` on the base class (task 41), returning a small key value such as `asset:<id>` that is stable while the picture is unchanged (a content hash).
- The backend keeps assets in a bounded cache (size cap, LRU, expiry) and serves them over the existing wire or a small HTTP route; the display fetches by id on first use and caches on disk. Local mode uses the same path so there is one code path.
- Size and type limits (default 8 MB, PNG/JPEG/WebP/SVG), no secrets in ids, assets never logged.
- The image item (task 53) accepts `asset:` values as a source.

## Done when
A toy plugin publishes a generated picture and an image item on a display in remote mode shows it; a changed picture swaps; an unchanged one is not sent again; the cache honours its cap; tests need no network.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
