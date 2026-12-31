# Blask backlog, 2026-12-02

AgentTasks v2 tree (https://agenttasks.dev/docs/spec). Drop this `.tasks/` directory into the root of noblecloud/LevityDash on a branch off `dev` (or use `tasks` from @speekl/tasks with `-C`).

Task 15 (finish the brighter sky: white cores, solid moon, no giant Venus) added 12-03, urgent: do it first.

Task 07 (global facing-direction) added 12-02 later in the day.

Tasks 08-11 (bands-card mini graph feedback) added 12-02: 08 layered cascade (cloud cover, soil temp), 09 sun/moon altitude instead of light level, 10 flat wind graph, 11 round-the-clock card (depends on 04). Pressure mini graph stays as is. Task 12 (wind polar restyle and readable labels; shares the engine with the clock card) added too. Task 13 (aircraft basemap: coast/borders/roads, vector, cached, offline-safe) also added. Task 14 (aircraft owner on label, optional ignore list) added later, after 13.

Task 16 (text effect lab applet) added 12-04: planned, not started, low priority.

Suggested order: 04 (backfill bug), 11, 10, 01, 02 then 03 (depends on 02), 08, 09, 12, 06, 05, 07, 13 (13 after 07, since both touch the radar). 02/03 and 05/06 touch the same presets; do them sequentially. File pointers come from a skim of `dev` at 866ee5e; verify line numbers.
Note: the repo also has its own `docs/tasks/` brief convention (AGENTS.md); these follow AgentTasks v2 as Neal asked.

Task 17 (display performance fix plan, measure-then-fix, from the 12-06 display profile) added 12-06: high priority.

Task 26 (finish and release Borosilicate, the standalone glass library; takes over what is left of 23) added 12-19.

Task 24 (clouds + contrails on an own-context GPU pass, like the graph blur) added 12-11.

Task 27 (widen the moon and am/pm column in the clock row, plus a catch-up on everything open as of 12-24) added 12-24: do it first.

Tasks 28-41 (plugins) added 12-27; 28 and 38 rewritten and 41 added the same day by the "Rethink how LevityDash handles plugins" thread. Shared rules are in `PLUGIN-CONVENTIONS.md`. Neal approved the names (plugin, extension, pack, add-on) and said go for 41, 28, 39 and 38 on 12-27; ask him before starting the sources after them. Order: 41 (base class and two value bugs), 28 (manifest and drop-in loader), 39 (generic REST/JSON, the first real test of both), 38 (guide, template, registry design), then 29 MQTT, 30 Home Assistant, 31 calendar, 32 RSS, 40 email and messages, 37 webhook-in, 33 network services, 34 markets, 35 now playing, 36 printer. Facts in them are from a quick web check; verify against official docs before coding.

Task 42 (health data: Apple Health via Health Auto Export, Withings, Oura, Garmin last; privacy first) added 12-27 by the "Find new plugin sources" thread.

Task 43 (tides and water: NOAA CO-OPS, NDBC buoys, USGS gauges) added 12-27 by the "Find new plugin sources" thread.

Tasks 44 (power grid: EIA, PJM, carbon intensity, tariff) and 45 (home energy: solar, battery, whole-home meters) added 12-27 by the "Find new plugin sources" thread.

Task 46 (space weather and sky events: Kp/aurora, ISS passes, planets, meteors, eclipses; NASA feeds last) added 12-27 by the "Find new plugin sources" thread.

Tasks 47 (ship activity: AIS), 48 (lightning with positions), 49 (UFO sightings layer), 50 (hazard point feeds: quakes, fires, natural events) added 12-27 for Neal's multi-source map, by the "Find new plugin sources" thread. The map item is designed in the "Build a map item with pins" thread; agree the point contract with it first.

Tasks 65 (pictures from plugins) and 66 (daily totals from history) added the same day as supports for 53, 56 and 62.

Tasks 51 (list or feed), 52 (status lights), 53 (image), 54 (picture with live pins), 55 (target zone), 56 (is this normal), 57 (sentence), 58 (timeline), 59 (countdown), 60 (ranking), 61 (shares), 62 (heatmap), 63 (flow), 64 (ambient) added 12-27 by the "Write tasks for new display types" thread. Overview, order and shared rules in `DISPLAY-TYPES.md`; start with 51, 52, 53. Some are presets or options on existing items, not new types.

Tasks 67 to 75 (old-school displays: shared model, segments, segment materials, nixie, tube gauges, dots, flap and drums, needle meters and chart recorder, CRT) added 12-28 by the "Write tasks for new display types" thread. Neal asked for split flap, segments, nixie and dot matrix; the rest are suggestions. Sound is an option, off by default. See `DISPLAY-TYPES.md`.

Task 79 (the cloud clock: cloud digits, the same orbiting nubs on the colon) added 12-29 by Blask at Neal's ask.

Task 80 (graphics on the GPU — the look renderers, cloud first; wgpu substrate) and task 81 (look bulge + fireflies on Quick's GPU sprite atlas) added 12-29 at Neal's ask: anything graphical uses the GPU.

Task 82 (graphics on the GPU, stage 2 — the remaining looks: wood, moss/snow/wool/wind, water/neon/mercury) added 12-29.

Task 83 (morning dew and frost, driven by the conditions that make them: surface cooling, dew/frost point, cloud, wind, sun) added 12-31 at Neal's ask.

Task 84 (stone between lava and ice: one material for the mild range of `lava-ice` temperature values, with textures, transitions and animation) added 12-31 at Neal's ask by the "Write Blask's lava-to-ice stone task" thread.
