## 2026-12-25T16:37:48Z blackfish s:hermes-20261225-clock-row
claim: TODO → IN_PROGRESS

## 2026-12-25T18:18:24Z blackfish s:hermes-20261225-clock-row
handoff noblecloud: IN_PROGRESS → PAUSED
Clock row changed on dev (b095ee52): repo test board now uses the original stack layout (no flex in the row), column size 25%, moon 58%, am/pm 42%, row spacing 2mm, moon align-to dropped. No overlap at 13 times; at 2:47 moon 48.6 px dia (was 41.6), pm 49.6x25.5 (was 39.3x20.2). Open: (1) Neal's pick of moon/am-pm sizes (58/42 is the nearest that passes; 60/40 overlaps by 0.2 px at 10:00/12:58), (2) whether lev's home.levity gets the same row now - with its old single format-hint '10:00' the digits shrink 64.6 -> 58.1 at 14:47; adding format-hint ['0:00','10:00'] (and icon? realistic moon?) changes the look, so it waits on Neal. Also found: in the original layout a % spacing is computed from height for the cell but added as width share for the position (column sat 7% too far right, 14.7 px past the row end) - worked around with 2mm, no Stack change.
