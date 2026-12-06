# Display performance and glass, 2026-12-06

Handoff for Claude. It covers the clock animation bug, the performance work in task 17, the
machine and config changes made while the display owner was watching, and the open items that
were still moving when this session ended.

## Where the numbers stand

Wall display (Intel, i7-4850HQ, raster viewport, home window), same measurement command each run:

| run | paint mean | paint p95 | fps | lag p95 | CPU |
|---|---|---|---|---|---|
| before (`a06119e7`) | 122.2 ms | 197.7 ms | 6.7 | 293 ms | 59.4% |
| after the text-effect cache | **10.0–16.1 ms** | 9–23 ms | 18.9–21.1 | **13.4–26.2 ms** | 13.4–36.1% |

Pass bar in `.tasks/17-display-performance/task.md` (paint mean < 25 ms, lag p95 < 50 ms, CPU <
50%) is met. The chain of measurement and rejection for the plan's items 3–6 is in the task's
`state.md`; do not redo it.

## Root causes found (three, in order of discovery)

1. **Clock change animations were dead**, every style, not just goo (`05b75213`). The `format`
   state property's setter already connects `setTime`, and `ClockComponent.__init__` then called
   `connectTimer()` again. Each minute ran `updateText` twice: the first built the text and
   started the animator, the second called `_changeBefore`, stopped the animator and dropped the
   change because the text had not changed. Animation died at frame 0. `tests/ui/test_clock_change.py`
   asserts one update per tick.
2. **Paint cost was text re-rasterisation**, not the clock alone. Text items use
   `DeviceCoordinateCache`, so the cost was rebuilding the cached picture, and a card repaint
   re-rasterised its text-effect layers (shadow, bevel, goo). `6473eec1` caches the look itself,
   so a repaint blits it. `a06119e7` bakes `corner` into the glyph path instead of restroking it.
3. **The wall's choppy animation is a ~2.5 s GUI-thread block at every band step**, not a paint
   cap: at rest the view paints 25/s at 40 ms gaps (the clock arc's timer), and change animations
   reach 47/s at 17 ms. The block is the ground snapshot at full device size:

   ```
   [ground] framebuffer grab 2866x1791: 2219 ms
   [ground] framebuffer grab 2880x1800: 171 ms   (once warm)
   ```

   Orca does the same step in 11–20 place frames; the wall manages 2–5. `place`, `_freeze` and
   `_thaw` are all cheap (1–9 ms) on both machines.

   Work on `perf/display-17` (not yet merged): `6c98aec6` a card carries its face through a band
   step, `c58da04e` a step warms the faces it will carry while the board loads, `af5ccc77` the
   glass layer repaints the cards that changed rather than the window, `5f5e8e3b` and `7b3f7dce`
   the step trace and read-back probes. With those, a steady step is ~13–14 `place` frames in
   ~970 ms with 1–30 ms gaps and a worst of 108–136 ms — close to the target, not inside it. The
   first step after a load is still 1–2.5 s (cold faces), and one run showed an unexplained ~2 s
   interval mid-step, which is why the branch was left unmerged. The probes
   (`LEVITY_PACING`, `LEVITY_PACING_STEPS`, `LEVITY_DIRTY_PROBE`, `LEVITY_GLASS_DEBUG`,
   `LEVITY_CLOUDS`, `LEVITY_GPU_GLASS`) are env-gated and off by default.

## Other behaviour changes

- **Glass survives a slide** (`063eb463`): a card keeps its last face while it moves instead of
  falling to the plain stand-in and popping back. This is the change suspected in the open
  issue below.
- **`[Sky] contrail-drift`** (`fedba25f`): a multiplier on the hard-coded 0.03 trail drift, in
  both the CPU painter and the shader. Default 1.0. Orca is set to 0.3.
- **Raster is the default on macOS** (`052e5409`): the OpenGL viewport with 8× MSAA measured
  worse on both Macs tried. An explicit `[QtOptions] openGL` still wins; other platforms keep
  the old default.
- The border beam is off the shipped boards (`beam: null` on `home.levity` and
  `home-orca.levity` — the rain card's precipitation beam and the aircraft group's glow). The
  feature stays in the code; it was a proof of concept.

## Machine state

- **Wall** (`levitydash`): config has `openGL = "false"`, `antialiasing = "false"`,
  `antialiasingSamples = 0`, `gpu-glass = 0`, `screenshot-port = 8671`. Both windows (8671 home,
  8672 radar) should be left at HTTP 200 on the normal supervisor (`nohup .venv/bin/LevityDash-run`),
  no probe env.
- **Orca** (this machine, M2 Pro): settings were synced key-by-key from the wall. Important
  detail: `gpu-glass = 1`, which the sync copied, takes the shader glass path — and under the
  raster viewport that paints nothing, so cards lose their pane. Orca must keep `gpu-glass = 0`
  until the shader path works without an OpenGL viewport. Orca also gained `[Sky]` (it had no
  section at all), `Aircraft` enabled (contrails), the house coordinates (its own were ~40 miles
  away, so the astronomy items were wrong), `Mock` disabled, `[Icons] prefer = "kl"`. Backups:
  `config.toml.2026-12-06.bak` and `plugins/{Aircraft,Govee,Mock}.toml.2026-12-06.bak`.
  Orca's default dashboard is now `home-orca.levity`; the wall board is copied there.
- Deployment-only settings were deliberately not copied (fullscreen, kiosk lock, per-host
  dashboard/workspace, ports, log level, the QuestDB binary path — Orca has no QuestDB and falls
  back to SQLite).

## Open items

1. **Wall only, new, unexplained**: the card glass effect disappears right after a slide
   finishes, and the cards get darker just before a slide starts. Orca does not show it, and the
   owner says the liquid animation was smooth on the wall before these appeared. First suspect is
   `063eb463`: it draws the last face whenever any part of the face key differs, so a card can
   keep a face built under different light (darker) and, on the slow wall, hold it for seconds
   after the step. The narrower rule would be to reuse the face only when the key differs in
   origin alone, and use the stand-in otherwise.
2. The band-step stall itself: the framebuffer grab is named, the fix was in flight on
   `perf/display-17` (`c58da04e`, `af5ccc77`). Verify on the wall with
   `/tmp/measure17.sh` + `~/.hermes/cache/scratch/summarise17.py`: a step should produce ≥12
   place frames and a worst gap <100 ms.
3. Goo change animations are capped at 16 pictures (`valuechange.py:1130`,
   `frames = max(8, min(16, duration * 24))`) on both machines. Orca looks smooth; the wall loses
   frames to the stall, so reassess after item 2.
4. The wall's `home.levity` and Orca's `home-orca.levity` were edited by parser scripts; both
   parse and load clean. The display's config folder is still a git repo with auto commits, which
   is the restore path if a board edit misbehaves.

## Verification recipes

- Wall measurements: `/tmp/measure17.sh` on `levitydash`, summariser at
  `~/.hermes/cache/scratch/summarise17.py` on Orca.
- Pacing: `LEVITY_PACING=1` (one line a second: paints, gaps, animation frames, band `place`,
  `_freeze`/`_thaw`), `LEVITY_PACING_STACKS=1` to arm faulthandler at a stall.
- Repaints: `LEVITY_DIRTY_PROBE=1` (per-item paint costs, repaint callers, dirty rects).
- The wall's app log is `~/Library/Logs/LevityDash/LevityDash.log` on `levitydash`; the board is
  `~/Library/Application Support/LevityDash/saves/dashboards/home.levity`.
- Never edit YAML with sed. Use a Python script that edits the text, `yaml.safe_load`s the
  result, and only then writes.
