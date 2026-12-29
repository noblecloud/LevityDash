# 81: moving pictures on Quick's GPU sprites (look bulge, fireflies)

Neal, 12-29: "anything graphical needs to use the GRAPHIC processing unit" — and the Quick board already has the
GPU way to draw a looping picture: `QuickBoard.setSprite`.

## Where things stand (dev @ d302cd8e, 12-29)

- `QuickBoard.setSprite(key, atlas, cols, rows, frames, fps, rect, opacity, shown, cell=(1,1), offsets=())`
  (`canvas/quickboard.py` ~1853-1880): one atlas of frames (`cols`×`rows` grid, cell size, offsets inside `rect`),
  uploaded to the faces provider; QML plays `floor(now*fps) % frames` itself — no scene item paints, nothing is
  captured. `dropSprite(key)` removes it. Enabled when `board.sprites` (env `LEVITY_QUICK_SPRITES`, default on).
- The goo orbit already does this: `texteffect.py` ~1654 (`sprite = board is not None and getattr(board, 'sprites', False)`),
  ~1747 drop, ~1759-1785 the atlas build (`setSprite(sp.key, atlas, sp.cols, sp.rows, p.frames, p.fps, rect, ...)`)
  and a `Text._orbitHolders` holder for the non-sprite Quick fallback. Its frames: normal maps lit per light,
  `goo-orbit` workers. Copy its shape; do not disturb it.
- NOT on sprites, still scene `QGraphicsPixmapItem`s on QTimers:
  - the cloud look's colon orbit bulge — `lookpicture.py` `_showOrbit` / `_orbitTick` / `_dropOrbit` and the baked
    frames `_orbitFrames` (150+180 frames, ~0.3 s on a worker; 20 Hz tick swaps `setPixmap`);
  - fireflies — `frontends/PySide/fireflies.py` `FireflyField`: one small pixmap item per dot (+3 trail items for
    fairies) moved with `setPos` / `setOpacity` / `setVisible` at 12 fps on one shared QTimer.
  On the Quick board every tick of either dirties a tile and forces the tile's re-capture (the goo's sprite path
  exists to avoid exactly this — see the comment in `texteffect._orbitHolder` about "lev run 36").

## The task

1. **The look orbit bulge on Quick sprites.** On a board with `board.sprites`, put the baked bulge loop into one
   atlas and `board.setSprite(...)` (frames = the loop, fps = its rate, cell = the frame size, offsets as the goo's
   atlas does); tick only to keep the still picture and the sprite in step if needed — no `setPixmap` per frame.
   Drop the sprite when the look picture/look goes (`_dropOrbit`/`_unshow`/`_rebuildLook` paths) and on
   `lookpicture.drop`. Non-Quick boards (QPainter, tests, render tools) keep today's item path unchanged.
2. **Fireflies on the GPU.** On a board with `board.sprites`, draw the field as a baked looping atlas (a few seconds
   at ~12 fps, cells = one field frame) and `board.setSprite`; or another Quick-drawn scheme if it is cheaper —
   the dots drift and blink so the loop has to cover the field's period; keep loops short (memory: 1 field, 12 fps
   × few s × cell size) and report bytes. Non-Quick boards keep `FireflyField` as is. Consider a shared timer/atlas
   cap; keep `LEVITY_QUICK_SPRITES=0` falling back to the scene items.
3. Tests: with a fake board (a `setSprite`/`dropSprite` recorder, `sprites=True`) assert the bulge atlas has the
   loop's frame count/fps and the right cell; dropped when the look goes; fireflies' atlas likewise; non-Quick path
   unchanged (existing tests). Docs: a line in `docs/config/dashboard/text-effects.md` (the orbit and fireflies cost
   notes) — on the Quick board both are one Quick-drawn sprite atlas, not scene items.
4. Report: measured atlas bytes and frame counts, what Quick pays per frame now vs before (measure or reason from
   the tile re-capture path; lev numbers from the parent after deploy).

## Rules

- Branch `feat/quick-sprites` off `dev`; commit, push the branch; no merge, no PR, do not touch lev or other
  checkouts (`/Users/noblecloud/.worktrees/LevityDash/*` are other tasks).
- Python tabs; sizes shares of the text height; no visual change to either picture; goo orbit untouched.
- Known failures on clean dev (ignore): `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer`
  conical gradient, `test_goo_lut::test_a_flat_colon_orbits_too` (flaky), `test_memwatch` (hangs).
