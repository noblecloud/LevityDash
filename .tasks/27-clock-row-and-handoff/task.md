---
status: IN_PROGRESS
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: blackfish
claimed_at: "2026-12-25T16:37:48Z"
claimed_session: hermes-20261225-clock-row
created: "2026-12-25T02:15:00Z"
updated: "2026-12-25T16:37:48Z"
---

# Widen the moon and am/pm column in the clock row (part 1), and catch up on everything else (part 2)

Written 12-24, 9:15 PM ET, for Blask. Part 1 is the work. Part 2 is background. Start from `dev` at 3f6168cf or later.

# Part 1: the clock row

**What Neal asked (12-24):** "the stacks don't behave how I coded them original and use some sort of CSS type layout. I need to manually make the moon and am/pm stack wider, it should be like 25% width." Before that: "the am/pm is too small and so is the moon".

## Why it is hard to adjust

Confirmed in the code and git history. File: `src/LevityDash/lib/ui/frontends/PySide/Modules/Containers/Stacks.py`.

**There are two layouts inside `Stack`.**

| | Neal's original | CSS flex |
|---|---|---|
| Code | `Stack.setGeometries` | `Stack.setCssGeometries`, maths in `lib/layout/flex.py` |
| Item width | `size: 25%` is exactly 25% of the stack | `flex: {basis: 25%, grow, shrink}` is a start value that can grow or shrink |
| Items with no size | share what is left equally | `grow: 1` from 0 |
| Added | 2022, reworked by Neal in 42771906 (2026-07-08) | ccda9a03 (2026-10-10, Claude), by default off |

The original still exists and still runs. `Stack.usesCssLayout` switches **the whole stack** to CSS as soon as the stack **or any one item in it** has a `flex:` key (or the stack has `overflow:`). That is the trap: `size: 25%` on one item no longer means exactly 25% if a sibling still has `flex:`. In a flex stack `size:` becomes a basis with `shrink: 1`.

Later additions: `basis: auto` measures a text's or moon's own shape (d5a6d30b, f01eb555, 12-07). `align-to` can then move an item after either layout has placed it (2fdfba96, 12-07).

One small change to the original path: `geometry: {width: ...}` on a stack's item is read as `size:` since e4155ad5 (10-06). Before that it was ignored.

## What sets the width today

Two copies of the board matter. They are **not** the same:

1. **Repo test board**: `src/LevityDash/devtools/design-seed/saves/dashboards/default.levity`, item `name: clock`, then the horizontal `stack`. This is what Studio's `--home` copies.
   - Row: `width: 98.9%, height: 70.5%`, `spacing: 7%`, `flex: {justify: end, align-items: stretch}`
   - Time: `flex: {basis: auto, grow: 0, shrink: 1}`
   - **Column width: `flex: {basis: 14.2%, grow: 0, shrink: 0, ...}` on the inner vertical stack. This is the number Neal means.**
   - Moon: `flex: {basis: 52%, grow: 0}`; am/pm: `flex: {basis: 37%, grow: 0}` (shares of the column's **height**)
2. **The live board on lev**: `~/Library/Application Support/LevityDash/saves/dashboards/home.levity`. It still has the older row: `justify: center`, `spacing: 12%`, column `basis: auto` (as wide as its contents), moon 58%, am/pm 34%, one `format-hint: '10:00'`, no weather icon. Read the real file first; this is from a copy taken on 12-24.

## What happens at 25%

Measured in Studio at 1440x900, 2:47 pm, on the repo board (sizes of the drawn ink, in px):

| Change | Digit height | Moon | am/pm |
|---|---|---|---|
| now (14.2%) | 138 | 73 | 75 x 40 |
| column `basis: 25%` | 130 | 73 | 76 x 41 |
| 25%, moon 62%, am/pm 38% | 130 | 84 | 77 x 41 |
| **original layout**: no `flex:` anywhere in the row, column `size: 25%`, moon `size: 60%`, am/pm `size: 40%` | 130 | 84 | 81 x 44 |

So **width alone does not make them bigger**. At 14.2% width and height allow about the same size; past that, the moon is limited by its share of the column's height. The am/pm did not grow at 38% either, so something else limits it. I did not find out what. Guess: its alignment to the time's baseline, or how text is fitted to its `pm` hint. Check that first.

The time also shrinks a little and the row grows to the left, which pushes the weather icon further off screen (Neal accepts that the icon is mostly off screen).

So Neal's original layout still works for this row and gives the biggest am/pm of the four. In that version the moon and am/pm also sit further right in the column (I changed only the lines named in the table).

## Suggested steps

1. Neal decides the sizes. Do not tune them by eye for him. Give him the 25% first, in Studio.
2. Simplest way to get his original behaviour back in this row: remove **every** `flex:` from the row, the time, the column, the moon and the am/pm, and write `size: 25%` on the column and `size:` on the moon and the am/pm. No code change needed. Keep `align-to`, or drop it too if it fights him.
3. If he wants to stay on flex, change `14.2%` to `25%`, keep `shrink: 0`, and raise the moon's and am/pm's height shares.
4. Ask Neal before changing `Stack` itself: many boards and presets now rely on `flex:`. Worth offering: `size:` as an exact size (no shrink) in flex stacks too. `tests/ui/test_css_layout.py` and `tests/ui/test_stack_child_geometry.py` cover this.
5. Check at 1:00, 2:47, 10:00 and 12:58. The moon and am/pm must never overlap, and the time should fill the space under the date.
6. Put the result in the repo board **and** in lev's `home.levity` (back it up first).

lev's file needs these too if Neal wants the icon and the new moon there: `icon: true` in the time's `text-effect`, `format-hint: ['0:00', '10:00']` on the time, `look: realistic` and `glow: false` on the moon.

## Studio, the tool for this

```bash
cd ~/Code/LevityDash && git pull origin dev
poetry run python src/LevityDash/devtools/studio.py --home          # keeps your copy between runs
poetry run python src/LevityDash/devtools/studio.py --home --fresh  # a new copy after the repo board changed
```

- It opens a **copy** of the repo board with test data. It never touches lev.
- Select the column's stack in the tree: Item tab, **Layout** has its `flex` values. `size` is not a control I checked; if there is none, use "More properties".
- **Move freely** turns the row into free pieces in % and removes `flex`, `align-to` and spacing. Dragging a piece does this by itself. For keeping a stack with 25% width, don't drag; edit the numbers.
- Time buttons, moon sliders, weather icon sliders, **Copy changes**. Docs: `docs/config/dashboard/studio.md`.

State: works on Linux, tests pass. **On a Mac it crashed at start** (the Dock icon, SIGTRAP in `QImage::toCGImage`). 3f6168cf should fix that but I could not test on a Mac.

Unfinished or unverified:
- Studio on a Mac after 3f6168cf.
- The main app's icon now goes through `plainIcon`. Check that lev's Dock icon still looks right after the next deploy.
- The weather icon draws outside the clock's box. Not tried on the Qt Quick board.
- The cost of the bigger digits and icon in the minute melt was not measured on lev.
- Failing on dev before this work too: three tests in `tests/devtools/test_text_effect_lab.py`, plus about 20 across the full suite, some depending on test order. `test_studio_suite.py` takes minutes but passes.

# Part 2: everything else

"Memory" means Claude's project notes, which Blask can't open. Ask Neal to have one pasted if needed.

- **Realistic clock moon.** The phase fix is on dev (e7896a33). The new look is now on dev too (f1e60a1d, merged with Studio): opt-in with `look: realistic`, on in the repo board, **not on lev**. It waits for Neal's tweaks. Docs `docs/config/dashboard/moon.md`, code `lib/moonrealistic.py`. Memory: moon-realistic.
- **Weather icon beside the clock.** On dev (ab724bb7), opt-in, not on lev. `PySide/gooicon.py`. Memory: goo-condition-icon.
- **Sliding cards behind locked rain cards**, with soft band ends: live on lev. The band-end fade (bd3df818) was only checked in a test render. Docs `docs/config/dashboard/band.md`. Memory: sticky-band-cards.
- **Lev, the display machine.** The dashboard runs inside a Terminal window; closing that window takes it down. A restart that makes it survive was offered and Neal has not answered. Screen tests there are **stopped** until they can run without taking the screen. Any test must put the live board back from its own script. "Health ok" does not prove the board is visible.
- **Quit crashes on lev.** Fixed on dev (10075a64, e74ac2cf, 9db3605a). Still to confirm: no new Python crash reports after normal restarts.
- **Qt Quick port.** See `.tasks/HANDOFF-qt-quick.md` (that thread is writing it on dev; it may land after this file). Neal wants everything ported first and optimized afterwards.
- **Website.** levitydash.app is published from the `docs` branch. **Never delete that branch.** Pages are edited on dev, then dev is merged into `docs`. The home pictures should be made again once the new clock row lands. Memory: docs-site.
- **Snow, rain and frost.** On the Qt Quick branch, off by default. Neal: "good enough for now", so don't tune the look. Memory: glass-frost-precip.
- **Drop shadows** are stacks of soft layers now (merge d1415740). Open: whether the clock digits get one. Memory: stacked-shadows.
- **Lava and ice temperatures.** For temperature values, never the clock. Memory: ice-look.
- **Clouds and contrails on the GPU.** Contrails wait for Neal's input. Memory: cloud-gpu, side-on-cumulus.
- **Borosilicate.** `.tasks/26-finish-borosilicate`.
- **Test board and data.** The repo board copies lev's; scenario `live-week` is a real week without private data. See CLAUDE.md, "Test board and real-week mock data".

# Neal's standing rules

- **No pull requests.** Work on a branch, merge into `dev` when tests are green, without asking.
- New looks are **opt-in** and never replace the default. Sizes are relative, never pixels.
- When Neal changes direction, stop the old work at once.
- Never commit coordinates, real aircraft rows, or real sunrise and sunset times. The repo is public.
- Back up lev's files before editing. After any deploy or test, confirm the board is **on screen**. Reuse one Terminal window and close it when done.
- The sky/cloud process runs at low OS priority, with every quality setting adjustable.
- Two text sizes: readable across the room, and up close. Dense, aligned, no hairline fonts for key numbers. No empty areas. Cards with no data hide.
- Everything reacts to the sun a little. Drop shadows are stacks of layers. Inner radius = outer radius minus padding.
- Shared pictures are full-colour PNGs.
- Never delete the `docs` branch, `feat/levity-web`, or anything in `session-copies`. Tasks go in `.tasks/`.
- Containers: Apple's `container`, never Docker.
- Call the machine "lev". It is only a machine; don't say it does the work.
