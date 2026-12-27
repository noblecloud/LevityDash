"""`GraphItemData.waitForLoadComplete` runs the actions queued while loading. An action that queues itself again (`setContainer` while the view is not Ready) must
not make the walk endless: on lev the GUI thread sat in it for eight minutes."""
from functools import partial
from types import SimpleNamespace

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphItemData


def test_an_action_that_queues_itself_again_does_not_loop():
	calls = []
	graph = SimpleNamespace(_GraphItemData__pendingActions=[], figure=SimpleNamespace(scene=lambda: None))

	def again():
		calls.append(1)
		graph._GraphItemData__pendingActions.append(partial(again))
	graph._GraphItemData__pendingActions.append(again)
	GraphItemData.waitForLoadComplete(graph)
	assert calls == [1]
	assert len(graph._GraphItemData__pendingActions) == 1   # waits for the next `loadingFinished`
