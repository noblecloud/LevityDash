---
status: DONE
priority: high
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# Image

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
A picture: album art, a camera snapshot, NASA's picture of the day, a floor plan, a logo, a photo of a plant. It can follow a source (the picture changes) or be fixed.

## Is it new?
Yes. There is no image item in the display list; the only image code under the frontend is the canvas shim. This is also the base that task 54 (picture with live pins) builds on, so get its box model right (fit modes, a stable inner rectangle).

## Board file
```yaml
- type: image
  source: media.now.art        # a key holding a URL or a file path; or a literal URL/path
  fit: cover                   # cover | contain | fill
  radius: 6%                   # like the map's `radius`
  align: center
  refresh: 10m                 # for a URL source that changes without the key changing
  tint: none                   # none | mono | duotone (for the Ink theme and e-paper, task-level later)
  credit: true                 # small source line, when the plugin publishes `<key>.credit`
  when: media.now.art
```
SVG sources scale crisp (floor plans, diagrams). A fixed file is found next to the board file first, then in the pack folder.

## Data it needs
- **First version: a string key holding an `https://` URL** (`Key('text', ...)`), or a fixed file in the board's folder. Do not write the item against a plugin-side cache path: with the backend on another machine, that path points at a file the display does not have.
- Pictures that only exist as bytes (embedded album art, a camera frame) need the bytes to travel to the display or be fetched from the backend. That is task 65; the image item gains a second source form when it lands.
- Sources with a URL today: NASA's picture of the day, many camera snapshot URLs, album art from services that give a link.

## Behaviour that matters
- Fetch and decode on a worker thread, downscale to the item's size times the device pixel ratio, keep the result; never block the board (the weather map already does this: reuse its disk cache and loader, `weathermap/loader.py`).
- Honour `ETag` / `Last-Modified`; cap download size (default 8 MB) and pixel count; accept only `http(s)` and local files; never log a URL's query string or credentials (camera URLs carry tokens).
- Cross-fade on change; `change-animation` styles apply.
- Colour: convert once to sRGB after applying EXIF rotation; do not quantise (render-sharing rule).
- A theme `tint: mono` maps to the theme's two or three colours so a photo still sits on an Ink board.

## Two sizes
Pictures are the same at both sizes, so the item only decides what text rides on it: `credit` and a caption hide under the up-close size, and with `fit: cover` the crop keeps `focus: [x, y]` (a point to keep in frame, default centre; faces and subjects in album art are rarely centred).

## Empty and stale
- **No value / failed load:** the theme's loading placeholder glyph (`[Icons] placeholder`), or nothing with `when:`.
- **Stale:** keep the last picture and dim it slightly after `stale-after`; never go blank on a failed fetch.
- **Undecodable file:** error tile naming the path (not the URL).

## Done when
Local PNG, JPEG, SVG and a URL served from a test server all draw; a key that changes cross-fades; a 40 MP file is refused; a bad URL logs once without the token; docs page and a design-guide row.

## How to check
Tests with a local HTTP server and generated gradient images (no real photos in the repo); render stills for each fit mode and for a portrait picture in a landscape box with and without `focus`.
