---
status: IN_PROGRESS
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T21:26:35Z"
claimed_session: null
created: "2026-12-03T21:30:00Z"
updated: "2026-12-03T21:26:35Z"
---

# SIGSEGV while painting: a Panel's Python wrapper dies before Qt calls its boundingRect

## What happens

Rendering a full showcase dashboard segfaults (exit 139), reproducibly:

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python src/LevityDash/devtools/render_dashboard.py /tmp/out.png \
  --levity docs/design-references/showcase/home.levity \
  --scenario docs/design-references/showcase/scenarios/home.yaml \
  --size 2880x1800 --settle 8
```

Nine macOS crash reports on 2026-12-03 (15:53–16:18), all identical:

```
EXC_BAD_ACCESS (SIGSEGV), KERN_INVALID_ADDRESS at 0x0, com.apple.main-thread
Python:func_dealloc
  Python:_Py_Dealloc
    Python:method_dealloc
      Python:_Py_Dealloc
        libshiboken6: Shiboken::BindingManager::getOverride(SbkObject*, _object*)
          libshiboken6: Sbk_GetPyOverride(...)
            QtWidgets.abi3.so: QGraphicsRectItemWrapper::boundingRect() const
              QtWidgets: QGraphicsItemPrivate::effectiveBoundingRect(QGraphicsItem*) const
                ...
                  QGraphicsView::paintEvent(QPaintEvent*)
```

So during a paint, Qt asks a `QGraphicsRectItem` subclass for its Python `boundingRect`
override; shiboken's override lookup runs the *deallocator* of a Python method object,
and that dealloc chain dereferences null. This is a **Python-wrapper/ownership**
problem, not the `--scenario` CLI path (the earlier brief `docs/tasks/render-scenario-crash.md`
stopped at "SIGSEGV in a thread-pool runnable" and blamed the scenario flag).

Every `Panel` is this shape: `Panel(_Panel, Stateful)` → `_Panel(QGraphicsRectItem, shared.py:108)`,
with Python `boundingRect` overrides in `Panel.py:158` and `Panel.py:1861`.

The same run also floods teardown with:

```
QObject::killTimer: Timers cannot be stopped from another thread
QObject::~QObject: Timers cannot be stopped from another thread
```

(32 occurrences) — QObject/QTimer destruction from a thread that does not own them.
Establish whether the two share a cause (items destroyed off the GUI thread while the
scene still paints them) or are separate.

## What to do

1. Reproduce deterministically with the command above; confirm the crash stack with
   `PYTHONFAULTHANDLER=1` or by matching the next `~/Library/Logs/DiagnosticReports/Retired/Python-*.ips`.
2. Find who owns the dying wrapper: which code path drops the last Python reference to a
   `Panel` while its C++ item is still in the scene, or deletes the C++ item without the
   Python side knowing. Suspects: dashboard teardown/reload, `_Panel.delete`, item
   replacement in `Graph.py` (`setParentItem(None)` + `scene.removeItem`), thread-pool
   work that touches items, timers constructed in a worker.
3. Fix the ownership/lifetime at the source. Do not paper over it with a `gc.disable()`
   or a try/except in `boundingRect`.
4. Prove it: the reproducer must survive at least 10 consecutive runs, and the timer
   warnings must be gone (or explained as unrelated).
5. Add a regression test if the existing harness can express it; otherwise document the
   reproducer and the fix in the commit body.

## Constraints

- Tabs (2-wide), 240 columns, `pytest` green for the directories touched.
- Do not change the render CLI's `--scenario` semantics; this is an item lifetime bug.
- Do not touch `.tasks/` (the orchestrator owns the tree) and do not edit the owner's config.
- Work in a worktree off `origin/dev`; branch `fix/qt-panel-wrapper-uaf`; push the branch and stop.
  No PR.

## Acceptance

- [ ] Root cause named in the commit body, with the code path that loses the reference.
- [ ] Reproducer: 10/10 runs, no SIGSEGV, PNG written each time.
- [ ] Timer-cross-thread warnings gone or shown unrelated.
- [ ] `pytest tests/ui` green.
