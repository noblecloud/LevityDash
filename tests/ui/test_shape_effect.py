"""The text effects on shapes (`effect:` on a bar or gauge fill, a graph fill, a card; `frontends/PySide/shapeeffect.py`).

One real look (`neon`) and the plain styles are used; what is tested is the sharing: one layer for text and shapes, and that a moving value only
moves a clip. A look is counted by its renders, not by its pixels."""
import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView

from LevityDash.lib.ui import text_effect
from LevityDash.lib.ui.frontends.PySide import lookpicture, shapeeffect
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime
from tests.ui.test_bar import _bar


@pytest.fixture
def renders(monkeypatch):
	"""Counts the pictures made (not the ones taken from the cache)."""
	lookpicture._cache.clear()
	lookpicture._cacheSize = 0
	made = []
	real = lookpicture._render

	def counted(job):
		made.append(job.name)
		return real(job)

	monkeypatch.setattr(lookpicture, '_render', counted)
	return made


def _scene(dashboard):
	scene = QGraphicsScene(0, 0, 400, 200)
	view = QGraphicsView(scene)
	view.resize(400, 200)
	return scene, view


def _bar_path(width=300, height=24):
	path = QPainterPath()
	path.moveTo(20, 40)
	path.lineTo(20 + width, 40)
	return shapeeffect.stroked(path, height, shapeeffect.Qt.PenCapStyle.RoundCap)


def test_a_shape_is_dressed_by_the_same_layer_as_text(dashboard, renders):
	scene, _ = _scene(dashboard)
	host = shapeeffect.ShapeEffect(None)
	scene.addItem(host.clip)
	host.set(text_effect.parseAll('neon'), _bar_path(), QColor('#ff5e7e'), 24)
	assert type(host.layers[0]).__name__ == 'TextEffectLayer'
	assert host.item.brush().style() != shapeeffect.Qt.BrushStyle.NoBrush   # the plain shape shows until the picture lands
	assert lookpicture.wait(dashboard.app, 30)
	assert renders == ['neon'] and host.item._lookInk
	assert host.item.brush().style() == shapeeffect.Qt.BrushStyle.NoBrush
	picture = host.layers[0]._lookItem
	assert picture.mapRectToParent(picture.boundingRect()).contains(host.item.path().boundingRect())
	host.dispose()


def test_a_reveal_moves_a_clip_and_makes_nothing(dashboard, renders):
	scene, _ = _scene(dashboard)
	host = shapeeffect.ShapeEffect(None)
	scene.addItem(host.clip)
	host.set(text_effect.parseAll('neon'), _bar_path(), QColor('#ff5e7e'), 24)
	lookpicture.wait(dashboard.app, 30)
	before = len(renders)
	for share in (0.2, 0.5, 0.9):
		upTo = QPainterPath()
		upTo.moveTo(20, 40)
		upTo.lineTo(20 + 300 * share, 40)
		host.setReveal(shapeeffect.revealRegion(upTo, 24, 10))
		assert host.clip.path().boundingRect().right() == pytest.approx(20 + 300 * share, abs=1)
	host.set(text_effect.parseAll('neon'), _bar_path(), QColor('#ff5e7e'), 24)   # the same again
	lookpicture.wait(dashboard.app, 30)
	assert len(renders) == before
	host.set(text_effect.parseAll('neon'), _bar_path(), QColor('#19e3ff'), 24)    # another colour is another picture
	lookpicture.wait(dashboard.app, 30)
	assert len(renders) == before + 1
	host.dispose()


@pytest.mark.parametrize('style', ['shadow', 'emboss', 'deboss', 'bevel', 'extrude', 'goo', 'readable'])
def test_the_plain_styles_dress_any_outline(dashboard, style):
	scene, _ = _scene(dashboard)
	host = shapeeffect.ShapeEffect(None)
	scene.addItem(host.clip)
	host.set(text_effect.parseAll(style), _bar_path(), QColor('#ff5e7e'), 24)
	dashboard.app.processEvents()
	assert host.layers[0].children or style == 'readable'
	host.dispose()


def test_a_bar_without_an_effect_has_one_canvas(dashboard):
	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff8a3d'}})
	bar.value = 40.0
	dashboard.app.processEvents()
	assert bar._overCanvas is None and bar._shapeEffect is None and bar._canvas.part == 'all'
	sandbox.scene().removeItem(sandbox)


def test_a_bar_fill_effect_is_revealed_not_remade(dashboard, renders):
	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff8a3d', 'effect': 'neon'}})
	bar.value = 30.0
	dashboard.app.processEvents()
	from tests.conftest import pump
	pump(dashboard.app, 0.2)
	assert lookpicture.wait(dashboard.app, 30)
	assert bar._shapeEffect is not None and bar._overCanvas is not None and bar._canvas.part == 'under'
	made = len(renders)
	assert made >= 1
	widths = []
	for value in (30.0, 60.0, 90.0):
		bar.value = value
		pump(dashboard.app, 0.1)
		widths.append(bar._shapeEffect.clip.path().boundingRect().right())
	assert widths == sorted(widths) and widths[0] < widths[-1]
	lookpicture.wait(dashboard.app, 30)
	assert len(renders) == made, 'the value only moves the reveal'
	bar.fill = {'color': '#ff8a3d'}   # the effect taken away: the bar paints its own fill again
	pump(dashboard.app, 0.2)
	assert bar._shapeEffect is None and bar._overCanvas is None and bar._canvas.part == 'all'
	sandbox.scene().removeItem(sandbox)


def test_a_bad_effect_is_a_warning_and_the_fill_is_skipped(dashboard):
	sandbox, panel, bar = _bar(dashboard, {'fill': {'color': '#ff8a3d', 'effect': 'fog'}})
	assert bar._fill is None
	sandbox.scene().removeItem(sandbox)


def test_a_card_effect_dresses_its_shape(dashboard, renders):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	box.state = {'border': {'enabled': True, 'radius': '14%', 'fill': '#3a7d44', 'weight': 0, 'effect': 'neon'}}
	dashboard.app.processEvents()
	border = box.borderProp
	assert border._shapeEffect is not None and border.brush().style() == shapeeffect.Qt.BrushStyle.NoBrush
	assert lookpicture.wait(dashboard.app, 30) and renders
	assert border.effect and border.effect[0].style == 'neon'
	box.scene().removeItem(box)


def _request(bar, value):
	"""What a bar's paint asks the effect for at `value` (the paint pass on a blank image, nothing scene-side)."""
	from tests.ui.test_bar import _paint
	bar.value = value
	_paint(bar)
	return bar._effectRequest


def _fat(dashboard, **fill):
	return _bar(dashboard, {'orientation': 'vertical', 'track': {'weight': '60%'},
		'fill': {'color': '#ffffff', 'weight': '60%', 'effect': 'neon', **fill}}, width='10%', height='60%')


def test_a_grown_bar_effect_is_made_for_the_value(dashboard):
	sandbox, panel, bar = _fat(dashboard, grow=True)
	tops = [_request(bar, v)[1].boundingRect().height() for v in (20.0, 55.0, 90.0)]
	assert tops == sorted(tops) and tops[0] < tops[-1] - 10 and _request(bar, 90.0)[4] is None
	sandbox.scene().removeItem(sandbox)


def test_a_revealed_fat_bar_stops_at_its_value(dashboard):
	sandbox, panel, bar = _fat(dashboard)
	tops = [_request(bar, v)[4].boundingRect().top() for v in (20.0, 55.0, 90.0)]
	assert tops == sorted(tops, reverse=True) and tops[0] > tops[-1] + 10, 'the higher the value the higher the cut, whatever the cap'
	sandbox.scene().removeItem(sandbox)


def _near(owner, shape: QRectF, limit: float = 3.0):
	"""The owner's children never report bounds far outside the shape they dress: a Quick board captures a card at the size of its
	children's bounds, and a clip 20 000 units square was a 6 GB picture."""
	kids = owner.childrenBoundingRect()
	assert kids.width() <= shape.width() * limit + 50 and kids.height() <= shape.height() * limit + 50, (kids, shape)


def test_showing_everything_does_not_make_a_huge_clip(dashboard):
	scene, _ = _scene(dashboard)
	host = shapeeffect.ShapeEffect(None)
	scene.addItem(host.clip)
	host.set(text_effect.parseAll('shadow'), _bar_path(), QColor('#ff5e7e'), 24)
	host.setReveal(None)
	shape = host.item.path().boundingRect()
	assert host.clip.boundingRect().width() < shape.width() * 3 and host.clip.boundingRect().height() < shape.height() * 6
	assert not host.clip.flags() & host.clip.GraphicsItemFlag.ItemClipsChildrenToShape, 'nothing to clip when everything shows'
	host.setReveal(_bar_path(100))
	assert host.clip.flags() & host.clip.GraphicsItemFlag.ItemClipsChildrenToShape
	host.dispose()


@pytest.mark.parametrize('effect', ['shadow', 'wood'])
def test_a_bar_fill_effect_stays_near_its_card(dashboard, effect):
	from tests.conftest import pump
	sandbox, panel, bar = _bar(dashboard, {'orientation': 'vertical', 'track': {'weight': '60%'},
		'fill': {'color': '#ffffff', 'weight': '60%', 'effect': effect}}, width='10%', height='60%')
	for value in (20.0, 90.0):
		bar.value = value
		pump(dashboard.app, 0.3)
		_near(panel, panel.rect())
	assert bar._shapeEffect is not None
	if effect == 'wood':
		assert lookpicture.wait(dashboard.app, 30)
		layer = bar._shapeEffect.layers[0]
		assert layer.__dict__.get('_lookItem') is not None, 'the wood picture never landed on the bar'
		shape = bar._shapeEffect.item.path().boundingRect()
		assert bar._shapeEffect.clip.boundingRect().width() < shape.width() * 3
	sandbox.scene().removeItem(sandbox)


def test_a_grown_bar_effect_stays_near_its_card(dashboard):
	from tests.conftest import pump
	sandbox, panel, bar = _bar(dashboard, {'orientation': 'vertical', 'track': {'weight': '60%'},
		'fill': {'color': '#ffffff', 'weight': '60%', 'effect': 'shadow', 'grow': True}}, width='10%', height='60%')
	for value in (20.0, 90.0):
		bar.value = value
		pump(dashboard.app, 0.3)
		_near(panel, panel.rect())
	assert bar._shapeEffect is not None
	sandbox.scene().removeItem(sandbox)


def test_a_card_effect_stays_near_its_card(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	box.state = {'border': {'enabled': True, 'radius': '14%', 'fill': '#3a7d44', 'weight': 0, 'effect': 'shadow'}}
	dashboard.app.processEvents()
	assert box.borderProp._shapeEffect is not None
	_near(box.borderProp, box.rect())
	box.scene().removeItem(box)


def test_a_gauge_fill_effect_stays_near_its_card(dashboard):
	from tests.conftest import pump
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	sandbox.state = {'items': [{
		'type': 'realtime.gauge', 'name': 'g', 'key': 'environment.temperature.temperature',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': {'range': {'min': -20, 'max': 20}, 'fill': {'color': '#ffffff', 'effect': 'shadow'}},
	}]}
	pump(dashboard.app, 0.3)
	gauge = next(c for c in sandbox.childPanels if isinstance(c, Realtime)).display
	item = gauge._fillItem
	assert item is not None
	_near(item, gauge.boundingRect() if hasattr(gauge, 'boundingRect') else sandbox.rect(), 4.0)
	sandbox.scene().removeItem(sandbox)


def test_a_wood_text_label_stays_near_its_card(dashboard):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	lookpicture._cache.clear()
	lookpicture._cacheSize = 0
	lookpicture._failed.clear()
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '30%', 'height': '30%'})
	box.state = {'items': [{'type': 'text', 'text': '72°', 'text-effect': 'wood', 'margins': '0px', 'alignment': 'Center',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}}]}
	label = next(item for item in box.childItems() if isinstance(item, Label))
	text = label.textBox
	Text.updateTransform.__wrapped__(text, updatePath=True, reason='test')
	assert lookpicture.wait(dashboard.app, 30)
	assert text._lookInk, 'the wood picture never landed on the label'
	_near(box, box.rect())
	box.scene().removeItem(box)
