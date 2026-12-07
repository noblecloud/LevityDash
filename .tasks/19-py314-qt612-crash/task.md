---
status: DONE
priority: low
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-07T00:50:00Z"
updated: "2026-12-07T02:10:00Z"
---

# Isolate why the display's upgraded venv (.venv314) segfaults, and fix or pin

Not urgent. Neal wants this tinkered with, cheaply. Work in side venvs only. Merge any code fix into `dev` yourself
(no PRs). The working `.venv` (Python 3.13.18 + PySide6 6.11.1) **must stay untouched** and is what runs afterwards.

## Facts so far (from the display thread, 12-06)

- Display: `~/Code/LevityDash/.venv314` = pyenv Python 3.14.10 (compiled from source, ~20 min, `lzma` not built) +
  PySide6 6.12.1. Built to see if the upgrade is faster.
- Under `LevityDash-run` the home frontend **segfaults about every 30 s** (exit -11).
- Crash: `EXC_BAD_ACCESS` inside `QImage::copy`, reached via `detach` / `convertTo` / `smoothScaled` / `transformed` /
  `scaled`, from Python `QImage.scaled` (`Sbk_QImageFunc_scaled`).
- Reports on the display: `~/Library/Logs/DiagnosticReports/python3.14-2026-12-06-1932*.ips`.
- Two things changed at once (Python 3.13 to 3.14, Qt 6.11.1 to 6.12.1), so the culprit is unknown.

## Related

`.tasks/14-panel-wrapper-uaf/` (DONE) was an earlier use-after-free segfault (Python wrapper died before Qt used it). Read how it was found and fixed; this crash may be the same class of bug that 3.14/6.12 exposes differently.

## Do

1. **Bisect the upgrade.** Build two more side venvs next to `.venv314` (never touch `.venv`):
   - `.venv314-qt611`: Python 3.14.10 + PySide6 6.11.1
   - `.venv313-qt612`: Python 3.13.18 + PySide6 6.12.1
   Use the same install steps as `.venv314` (editable `LevityDash`, `../unitcorn`). Keep PySide6 pinned exactly (see
   CLAUDE.md: loose upgrades pulled broken Qt builds before). Run each under the same launch and note which crash.
   Expected: only one of the four combos with 6.12.1 or 3.14 crashes; that names the culprit (Qt 6.12 vs Python 3.14 /
   PySide binding).
2. **Find the call site.** Read the `.ips` frames (and run with `PYTHONFAULTHANDLER=1`, `faulthandler.dump_traceback_later`
   or `python -X dev`) to get the Python stack at the fault. Then `grep -rn "\.scaled(\|smoothScaled\|transformed(" src/`
   and match: likely a worker-thread or cached-pixmap path (graph blur, glass, `progressiveblur.py`, snapshot, icons).
   Suspects: a `QImage` built from a numpy buffer (`QImage(data, w, h, ...)` does not own `data`; if the array is
   freed or mutated, `scaled`/`copy` reads freed memory, and 3.14/6.12 changes in refcount or buffer lifetime expose
   it), or a QImage shared across threads (CLAUDE.md: workers may paint QImage only). Name the exact file and line.
3. **Fix or pin.** If it is our bug (buffer ownership): fix at the call site, e.g. `QImage(...).copy()` immediately or
   keep the array alive, with a small test; this is a real bug on the working venv too, so say so if it is. If it is a Qt
   or PySide regression: pin the working versions in `pyproject.toml` (exact PySide6) and write what was found in the
   task log, with the smallest reproducer you can make.
4. Then re-run the crashing combo for 10 minutes without a segfault before saying it is fixed.

## Launching on the display

- Bluetooth needs a GUI terminal that has `NSBluetoothAlwaysUsageDescription`; **iTerm is gone**, use Terminal.app,
  driven with `osascript` (`tell application "Terminal" to do script "..."`). End each command with `; exit` and close the
  Terminal windows afterwards. Do not run it over plain SSH.
- Run side venvs via the venv's own python/`LevityDash` entry point, on a different `[Debug] screenshot-port` and a
  different supervisor port than the live one if the live one is running (`LevityDash-run` is on 8668); stop the
  live stack first if you need the display, and **restart it on `.venv` when you are done** and say so.
- Deploys to the display go over Tailscale; the display thread may deploy `dev`. LAN SSH is refused.
- The display is the wall display: keep outages short, run the live stack on `.venv` again at the end.

## Constraints

- Neal is conserving tokens: no screenshots or before/after sets, minimal verification beyond the 10-minute run and the
  test you add. `poetry run pytest` green for anything committed.
- Never change the default look. Do not start the Canvas rebuild, Qt Quick spike (task 18) or other backlog work.

## Acceptance criteria

- [ ] Table of the four combos (3.13/3.14 x Qt 6.11.1/6.12.1) crashed or not, with how long each ran.
- [ ] Call site named (file:line) and the cause stated.
- [ ] A fix (with test) or a pin, plus a short note in this folder's `log.md`.
- [ ] Live display left running on `.venv` (3.13.18 + 6.11.1), Terminal windows closed.

## Notes

- 2026-12-07, Neal: "write up something for Blask to tinker with it".
