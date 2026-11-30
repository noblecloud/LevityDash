"""A figure's margins written as shares are shares of the graph, even while the figure's own rect is still 0 high."""
import pytest


def _figure(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import Figure

	figure = next((i for i in dashboard.scene.items() if isinstance(i, Figure) and i.graph.height() > 0), None)
	if figure is None:
		pytest.skip('no graph in the fixture dashboard')
	return figure


def _same(a, b):
	return all(x == pytest.approx(y, abs=0.01) for x, y in zip((a.dx(), a.dy(), a.m11(), a.m22()), (b.dx(), b.dy(), b.m11(), b.m22())))


def test_the_margin_transform_matches_the_old_one_when_the_rect_is_whole(dashboard):
	figure = _figure(dashboard)
	old = (figure.margins + figure.graph.margins).asTransform()
	assert figure.rect().height() == pytest.approx(figure.graph.height())
	assert _same(figure._marginTransform(), old)


def test_a_figure_rect_of_no_height_does_not_move_the_plots(dashboard):
	figure = _figure(dashboard)
	whole = figure.figureTransform
	rect = figure.rect()
	rect.setHeight(0)
	figure.setRect(rect)
	assert figure.rect().height() == 0, 'the test needs a figure rect with no height'
	assert _same(figure.figureTransform, whole)
