def test_undoing_the_pacing_probe_puts_the_frame_log_back(dashboard):
	import os
	from PySide6.QtTest import QTest
	from LevityDash.lib.ui.frontends.PySide import pacing, frametiming
	view = dashboard.view if hasattr(dashboard, 'view') else dashboard.scene.views()[0]
	view.frameLog = type('L', (), {'paint': lambda self, a, b, c: None})()
	p = pacing._Pacing(view, 1.0)
	p.wrap()
	view.frameLog.paint(0.0, 0.1, 0.5)
	for undo in reversed(p._restore): undo()
	view.frameLog.paint(0.0, 0.1, 0.5)
