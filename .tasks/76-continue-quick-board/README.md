# Pick up where Claude left off (12-28, 2:30 PM ET)

For Blask. Claude's usage is nearly out until Saturday 1-2, so all Claude work on LevityDash has stopped. This page says what is live, what to do next, in order, and what to leave alone.

## Rules from Neal

- **Don't reboot, shut down or log out of lev.** Restarting LevityDash itself is fine.
- Work goes straight to `dev` once tests are green. No PRs.
- Home Assistant on lev is stopped and disabled on purpose. Leave it off and keep its files.
- The timelapse on lev (`~/LevityDash-timelapse/timelapse.py`) stays running.
- Never leave lev's board down. After any test, look at the screen itself: the health check only proves that the app runs. Close Terminal windows you opened, except the one the supervisor runs in.
- Never put coordinates in the repo, and don't share map pictures that show the location.
- Never delete the `feat/levity-web` branch or anything in `session-copies`.
- Cloud code: learn techniques from other projects, but write our own code and credit them as inspiration. No copying, even where the licence allows it.
- New looks are opt-in. They never replace a default.

## What is live on lev

- The Qt Quick board, "run 19": local branch `lev-quick`, commit `8b9906e8`, started by `~/quicklive19.sh`.
- `lev-quick` is **not** `dev`. It is an older base plus hand-picked patches. **Don't switch lev to `dev`**: the plugin rebuild on `dev` hasn't been cleared for lev. Move single commits across instead.
- Board file: `home.levity`, cloud bars off. Falling rain and glass drops are on and follow the weather.
- Health: `http://localhost:8668/health`. Screenshot: `http://localhost:8671/screenshot`.

Measured over 10 minutes on 12-28 (the "before" is run 18):

| | Run 18 | Run 19 |
|---|---|---|
| Board CPU, median | 68.9% | 62.2% |
| Map window CPU, median | 1.9% | 2.5% |
| Board memory | 1.17-1.28 GB | 1.12-1.27 GB |
| Backend memory | not compared | 265 MB |

These are short samples in changing weather, so treat the CPU drop as likely, not proven. No restarts or oversized-picture warnings.

### Going back

Run 18, same board file:

```
ssh levitydashdisplay 'cd ~/Code/LevityDash && git reset --hard 69c8fe0d && nohup ~/quicklive18.sh >/dev/null 2>&1 &'
```

`reset --hard` throws away uncommitted changes, so run `git status` first. Run 17 is `1ab968af` with `~/quicklive17.sh`.

To turn off one part of run 19, add it to the env line in `~/quicklive19.sh` and run the script again:

- `LEVITY_QUICK_SKIP_BARE=0`: skipping repaints of the big container that paints nothing
- `LEVITY_MAP_UNDERLAY=0`: keeping the radar card's base map and place names as pictures

## Do next, in this order

### 1. Check the radar card on lev

It never came round during the 10-minute check, so run 19's map change hasn't been seen on lev. When the card shows, check that the base map, radar and place names line up, with nothing doubled or shifted. If they don't, set `LEVITY_MAP_UNDERLAY=0`. Also watch cards slide and hide for stale leftovers. A wrong skip should heal within 60 seconds; if you see one, set `LEVITY_QUICK_SKIP_BARE=0`.

### 2. Put the oversized-card fix on lev

Already on `dev`, two commits, **both needed, in this order**: `1877b239` "a card with one silly-bounds item is pictured from its own rectangle", then `8817f2a8` "the clipped capture follows drawSource's own view-pixel coordinates". The first alone puts the card at the wrong place in its picture (`drawSource` ignores the painter's transform); the second fixes that and adds the pixel-ratio-2 test. They follow the run 19 guard (`3087c276`, already in `8b9906e8`). Today an oversized card is left blank; with these only the oversized item is cut off. Tested at pixel ratio 2 off lev, not on lev. Cherry-pick both onto `lev-quick` on top of `8b9906e8`. (`claude/project-thread-38fzch-quick-run20` is the effects thread's cloud-bars fix, not this one.)

### 3. Keep cutting the board's CPU

Turn on the sync log with `LEVITY_QUICK_SYNC_LOG=<file>`. In it, `total` is a count and `weight` is milliseconds or pixels. Run 19 still spends about 12 s of every minute in sync. Where the repainting comes from now:

- About 475 of 1,850 repaint requests a minute cover nothing visible. They are small, so skipping them saves calls, not many pixels.
- The largest areas are the graph strip's sky (8.4M px a minute), its temperature line (6.7M), the wind/temperature polar card (4.5M), and a second full strip repaint (3.7M).
- Freshly pictured cards add about 15M px a minute. The clock is the most frequent, 9 times a minute.

First question to answer: why do the graph strip's sky and temperature line repaint about 265 and 155 times a minute when their data changes far less often? Change one thing at a time and compare 10 minutes on lev before and after.

## Paused by Neal: don't start without his go

- **Cloud bars on the cloud cover card.** Neal wants them, then paused the work on 12-28. They blanked lev's board once: "show everything" in `ShapeEffect.setReveal(None)` made a clip about 20,000 units wide, and the Quick board tried to picture a 1.6-billion-pixel card (8.7 GB). A fix is on branch `claude/project-thread-38fzch-quick-run20`, not on `dev`. **Not proven**: the test bench never painted the bars, so the failure was never reproduced, and the 10-minute run wasn't done. Before they return to lev they need the fix, the fix in step 2, and 10 clean minutes on a live Quick board with memory watched. The edited board is on lev at `~/home.levity.cloudbars-edited`.
- **New sunlight colours and torn cloud edges** (`[Sky] cloud-atmosphere`, `cloud-fluid`). On `dev`, off by default. Neal has seen pictures but hasn't said yes to lev. Their cost on lev is unknown.
- **Plugin rebuild.** Mostly on `dev`; the rest is on `claude/project-thread-r0p2ko`, with notes in `.tasks/41-plugin-base-class/paused-2026-12-27.md` there. An unfinished item is a crash at start in live mode, so check whether `dev` already has that fix.
- **Ceramic (plateau) board.** On `dev`. Neal's last word: the tiles "aren't the mesa look, that's the most important", meaning a hard top edge with a foot that sweeps out into the board. The unfinished lens work on `claude/project-thread-v1ih1b` is not for `dev`.
- **Frosted glass playground page.** Paused, nothing urgent.

## Waiting on Neal

- Should the new sunlight colours go on lev, and should dark low overcast be softer?
- Which of the paused work comes back first?
- Cold temperatures: stop thinning the digits at 32 °F, or keep every cold reading distinct? Three `test_font_axes` tests fail until this is settled.
- Should the pyobjc memory leak report be posted upstream? It is written, not posted. Don't post it without his yes.

## Traps

- Run UI tests one file at a time. All of `tests/ui` in one run crashes.
- These failed on a clean `dev` on 12-27, so they aren't new: `test_graph_backfill` (2, depends on time of day), `test_goo_wgpu`, `test_font_axes`, `test_thermal`, `test_log_defaults`, `test_graph_flat_and_labels`, `test_icons`.
- lev's screen has pixel ratio 2. Test pictures and offsets at ratio 2; ratio 1 hid two bugs on 12-28.
- A still render doesn't prove that a board is safe on lev. The cloud bars looked right in one.
- The supervisor restarts the app when files change. Prepare patches in a separate worktree, then fast-forward `lev-quick`.
- The memory log's deep walk crashed the backend twice. Leave `LEVITY_MEMLOG_DEEP` unset.
- A macOS capture taken over ssh can show only wallpaper while the board is fine. Take it from a Terminal window on lev.

## Qt Quick board: code notes

All in `src/LevityDash/lib/ui/frontends/PySide/`; branch `claude/project-thread-breoio` is merged into `dev` (last `8817f2a8`), so use `dev`. Opt-in with `LEVITY_QUICK_BOARD=1`; the old board stays the default.

- `canvas/quickboard.py`: `QuickBoard` (384 px retained tiles, card "faces" captured by `_FaceCapture`, "layers" for items with `quickLayer`, pause of hidden windows, timer skip, bare-container skip, `sync()`).
- `canvas/glassquick.py`: `QuickGlassLayer`, `_Capture`, `captureTooBig`/`clippedCapture`. `canvas/syncstats.py`: the sync log.
- `Modules/Displays/weathermap/item.py`: radar card (`_keptPicture` underlay and labels). `lib/plugins/ble.py` and `PySide/memlog.py`: Bluetooth pool and memory log.
- `devtools/quick_board.py`: the bench. Tests: `tests/ui/test_quick_*.py`, `tests/ui/test_map_underlay.py`, `tests/test_syncstats.py`.

**Run and test off lev** (Python 3.13 venv, PySide6 6.12; the container has no GPU, so numbers are not lev's):

```
xvfb-run -a -s "-screen 0 2400x1400x24" env QSG_RHI_BACKEND=opengl PYTHONPATH=src python src/LevityDash/devtools/quick_board.py OUT --mode quick --seconds 25 --size 1440x900 --out-json F.json --levity BOARD.levity --seed src/LevityDash/devtools/design-seed --scenario live-week
```

`--mode qpainter` is the old board. `LEVITY_BENCH_PICTURE=x.png` saves a picture. A command over about two minutes may time out in some shells: run in the background and poll. On lev, `LEVITY_QUICK_SYNC_LOG=<file>.jsonl` writes the minute-by-minute counts above (`big-update-caller` names Python callers of `update()` on window-sized items).

**Where the time goes (lev, run 17)**: `renderTiles` 7.2 s/min, about 3 s of it comparing and copying tiles that come out identical (1,082 identical vs 313 uploaded); map painting 3.4 s/min (base 1.0, radar 0.3, overlays 2.0; run 19 keeps base and place names as pictures); Qt raises about 52 full-window repaints a minute that run 19 skips.

**Next** (after steps 1 to 3): if `renderTiles` still leads, avoid the compare and copy (hash tiles, or skip by dirty rect); keep the map's legend, stamp, picker and credit as a picture too (the stamp can change per frame); radar frames as pictures cost about 29 MB at pixel ratio 1.

**Traps**: `drawSource` ignores the painter's transform; never paint `CentralPanel` alone (segfault); never delete a scene item inside its own mouse event; never override `event()` on `QQuickView` (hangs start-up); native vector text (`LEVITY_QUICK_BOARD_TEXT`) is slower on lev, keep it off; container (llvmpipe) numbers don't carry over to lev.
