## Resume point — 2026-12-03

Orchestrated by Hermes. Evidence: nine `~/Library/Logs/DiagnosticReports/Retired/Python-2026-12-03-*.ips`,
identical stack (paint → QGraphicsRectItemWrapper::boundingRect → shiboken getOverride → dealloc).
Reproducer in the brief. Worker: one delegated subagent on `fix/qt-panel-wrapper-uaf`; push branch, no PR.
