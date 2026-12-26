# Handoff: moving the board to Qt Quick (QuickBoard)

Branch: `claude/project-thread-breoio` (pushed, head 7999126e, last dev merge c9bbbfaa). Opt-in with `LEVITY_QUICK_BOARD=1`; the old board stays default. No PRs: merge branches straight into dev.

## Neal's direction
Port everything first (appearance 1:1 and every function), optimise for Quick afterwards. **No speed or efficacy testing now.** Screen tests on lev are stopped until Neal agrees to one supervised run; nothing that takes the screen or the board down on lev without his OK. Studio and design mode stay on the old board. Native vector text stays off by default. Never put Neal's real location in the repo or pictures.

## How it works
`canvas/quickboard.py` (`QuickBoard`, subclass of `QuickGlassLayer` in `canvas/glassquick.py`) plus `devtools/glass_quick/layer.qml`. A hidden QMainWindow keeps layout, data and items; 384 px retained tiles are repainted from `scene.changed`; cards are captured as faces (`_FaceCapture`, one graphics effect per item); band slides are animated in QML; `_HostView` forwards mouse/wheel/key to the hidden view's viewport. Band alpha ramp: `Band.cutWindow` -> `setBandCut` -> `cutFields` -> MultiEffect mask in QML (mask must be a sibling of the masked item).

## Run
- Container: `/tmp/v` venv, `xvfb-run -a -s "-screen 0 2400x1400x24"`, `QSG_RHI_BACKEND=opengl`. Boot takes 60-120 s; run in the background and poll.
- `devtools/quick_board.py` (harness, `--app` input self-test), `devtools/conformance.py OUT --frontends qpainter,quick` (88 boards; mean about 1 except glass cards, which differ by design), `devtools/compare_live.py`, `LEVITY_NO_FRONT=1` keeps test windows off the front.
- Tests: `tests/ui/test_quick_board.py`, `tests/ui/test_band.py`.

## Ported and checked
Cards, glass faces, text/goo clock, tiles, slide animation, edit-mode handles and drag resize, context menu (event filter), touch/drawer/tooltip/swipe (input self-test), band alpha ramp (only while a card crosses a cut), parked cards hidden, quit without paint crash (`itemLifetime.beginQuit`).

## Left
Popovers (radar popover etc.), live reload on file change, second window, menus/shortcuts (QShortcut on the hidden window), wallpaper grain (sky-wallpaper-* mean 2-4), checking the band slide behind pinned cards on lev (needs Neal's OK), functions table `/mnt/project-files/levitydash/quick-board/functions-old-vs-quick.md` not yet updated.

## Known bugs
1. **Band cards overlap at fractional positions on Quick**: in `/tmp/band_frames3.py`-style runs (set `band._position`, `_applied.clear()`, `place()`), two cards share one place, and the pinned rain/radar cards sit at dx -836 where the old board has -279. Geometry (length, stride, scene size) is identical on both boards, so it is the band's ring state (ring rotation / pinned set after the 6 `_advance` calls) differing, not layout. Unconfirmed whether it is a harness artefact; compare the `place()` outputs of both boards at the same state.
2. `QuickBoard._markMoved` segfaults in `scene.items(rect)` during boot-settle in some runs (gone with `LEVITY_QUICK_BOARD_NOTRACK=1`); likely an item whose C++ object is gone. Guard or drop stale ids.
3. NEVER override `event()` on `_HostView` (hangs start-up); use event filters.
4. Boot sometimes hangs or takes minutes in the container (variance).

## Next step
Settle bug 1 (print `band.pinned`, `_ring`, `position` on both boards before `place()`), fix bug 2, then popovers, live reload, second window, wallpaper grain, update the functions table.
