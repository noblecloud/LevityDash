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

Tasks 28-40 (28 = make drop-in plugins actually load from the config folder, do first; then plugin sources: 39 generic REST/JSON, 40 email and messages, MQTT, Home Assistant, calendar, RSS, network services, markets, now playing, printer, webhook-in, plugin authoring + registry) added 12-27 by the "Find new plugin sources" thread. Suggested order: 28, 38, 39, 29, 30, 31, 32, 40, 37, 33, 34, 35, 36. Facts in them are from a quick web check; verify against official docs before coding.
