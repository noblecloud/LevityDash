# Sky job dumps (Qt reference for the wgpu renderer)

Regenerate (from the lev repo, venv with PySide6 6.11 + lev + unitcorn installed):

    QT_QPA_PLATFORM=xcb QSG_RHI_BACKEND=opengl xvfb-run -a python src/LevityDash/devtools/sky_job_dump.py OUT_DIR [--size 640x400] [--only name,name]

Tool: `src/LevityDash/devtools/sky_job_dump.py`. Writes `<name>.json`, `<name>.png`, `index.json` (name, Qt render ms, note).

## Job fields
- `name`, `pixels` [w,h]: sky render size (640x400).
- `data`: 16 floats = data1..data4 (4 vec4, in order) of `SkySource._skyData(w,h,0)`: frame mode 0 (full sky; `data4.x // 100 % 10 == 0`).
  Flags are exactly as the app sets them: with the cache, `data1.w = view + 100000 * (1 + 4*round(realism*10))` (realism 0.6 -> flags 25); without, flags 0.
  The job holds `_skyData` as the app makes it. The render thread then applies `skydraw.frameData(data, flip, age)` before the cloud pass: bit 1 of the flags (+200000) when the engine's picture is stored bottom up, and `data1.z += 4*round(age*1000)` where age = data4.w - the bake's clock. Qt rendered each job in a fresh session, so the bake is made in the same frame: age 0, `data1.z` unchanged.
  The light bake (`bakeData`, `bakeData2`, `noiseData`) is derived from `data` by `skydraw`; see CLAUDE.md "Light cache".
- `light`: the cache is on (cache jobs also have realism 0.6). Cache off: realism 0.
- `flip`: false. On the Qt side the engine here (OpenGL via Mesa, `y-up True`) set `RhiWorker.flip = True`, i.e. the light/noise atlas is stored bottom-up and the shader got `flip` bit 1 (`CFLIP`) in `frameData`; the read-back picture is flipped upright by Qt (`_image`) before it is saved. So references are top-down, upright. The Rust side stores the atlas its own way: set the flip bit to match its storage and ignore ours.
- `contrails`: `SkySource._trailSegments` tuples (d1,d2,d3,d4, lineWidth, a, b) flattened, draw order (aircraft first-seen first, each oldest segment first), butt caps, stroked over the sky one after another with source-over (the shader outputs premultiplied). `a`,`b` are in window px, y down.
- `reference`: the Qt PNG, opaque RGB.

## Scenarios
Weather (facing 180, sun az 180 = ahead, clock 1234.5, wind 270 deg 8 m/s, clouds-clear 0.15, defaults of `[Sky]`): `cumulus` (low .4 mid .1 high .1, sun 60), `golden` (low .45, sun 12), `broken` (.7/.3/.2, sun 35), `storm` (.95/.9/.8, code 95, sun 20); each `-off` and `-cache` (cache on, realism 0.6).
Contrails `contrails-t00|t20|t40` (cache on, realism 0.6, facing 0 = north up, sun az 0 el 40, low .25 high .1, shader clock 1234.5+t): three fixed aircraft (SJ101 A320 36000 ft heading 90 450 kt; SJ202 B738 38000 ft heading 38 480 kt; SJ303 A359 34000 ft heading 285 420 kt) flown from t=-200 s, a path published every 5 s (`encodePath`) and segments built every second by the real `TrailTrack`/`_trailGroups` (clock warped, `contrail-humidity` 0.98, no upper-air data, `contrail-drift` 1). Segments are those at t=0/20/40 s. The trails' noise clock `data4.w` is therefore 200+t.
Contrail references = Qt sky frame + `RhiWorker.renderTrails` picture (scale 1, whole window) composited source-over.

## Surprising
- Only SJ303 (upper right) is a clear white line; SJ101/SJ202 trails are thin and faint (fresh, small), SJ101's is the faint streak left of centre. This is the shader's output, not a missing trail.
- Mode 0 renders its own sky; the ground image Qt draws under it (blue gradient) is covered.
- `index.json` times: first job includes shader compile; others are warm llvmpipe renders (software GL, no GPU).
- Cache job timing includes the light bake (same frame).
