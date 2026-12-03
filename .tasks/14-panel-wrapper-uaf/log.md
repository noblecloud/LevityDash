## 2026-12-03T21:26:35Z noblecloud
claim: TODO → IN_PROGRESS

## 2026-12-03T22:50:25Z noblecloud
done: IN_PROGRESS → DONE
Merged (#411, 370f7b2d). Root cause: QGraphicsItem has no deleteLater; teardown paths deleted items synchronously during paints. itemLifetime.dispose() removes at once, frees next event-loop turn. Timer flood was separate: Worker.run str(fn) -> Plot.__rich_repr__ built QTimers on a worker thread. 10/10 reproducer, 0 warnings; tests/ui 1021 passed.
