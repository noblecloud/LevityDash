"""The `band` container: a ring of items that scrolls, a page at a time or continuously."""
import pytest
from PySide6.QtCore import QRectF

from tests.conftest import pump
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band, scrolls, slots


@pytest.fixture
def slot(dashboard):
	box = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '10%'})
	yield box
	if box.scene() is not None:
		box.scene().removeItem(box)


def make(slot, count=5, **settings) -> Band:
	state = {'type': 'band', 'name': 'band', 'visible': 3, 'dwell': 3600, 'transition': 0, **settings}
	state['items'] = [{'type': 'group', 'name': f'c{i}'} for i in range(count)]
	slot.state = {'items': [state]}
	return next(c for c in slot.childItems() if isinstance(c, Band))


def child(band, name):
	return next(c for c in band.choices if c.stateName == name)


def test_ring_slots():
	assert slots(5, 0, 1) == [0, 1, 2, 3, -1]  # the last waits just off the start, ready to come in
	assert slots(5, 1, 1) == [-1, 0, 1, 2, 3]
	assert slots(5, 5, 1) == slots(5, 0, 1)
	assert slots(5, 1, -1) == [1, 2, 3, -1, 0]
	assert all(-1 <= v < 4 for p in range(0, 50) for v in slots(5, p / 10, 1))


def test_scrolls_needs_one_more_than_visible():
	assert scrolls(5, 3) and scrolls(4, 3)
	assert not scrolls(3, 3) and not scrolls(4, 3.5) and not scrolls(1, 1)


def test_items_share_the_band(dashboard, slot):
	band = make(slot, gap='0%')
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	for c in band.choices:
		assert c.rect().width() == pytest.approx(third, rel=0.01)
	assert child(band, 'c1').pos().x() == pytest.approx(third, rel=0.01)


def test_step_moves_a_stride(dashboard, slot):
	band = make(slot, mode='step')
	pump(dashboard.app, 0.3)
	stride = band.rect().width() / 3
	band._advance()
	assert band.position == pytest.approx(1)
	x = lambda c: c.pos().x() + c.transform().dx()
	assert x(child(band, 'c1')) == pytest.approx(0, abs=1)
	assert x(child(band, 'c0')) == pytest.approx(-stride, rel=0.01)  # left the start, waiting off screen


def test_wraps_to_start(dashboard, slot):
	band = make(slot, mode='step')
	pump(dashboard.app, 0.3)
	for _ in range(5):
		band._advance()
	assert band.position == pytest.approx(0)
	assert child(band, 'c0').transform().dx() == pytest.approx(0) and child(band, 'c2').transform().dx() == pytest.approx(0)


def test_continuous_ticks_and_stops_when_it_fits(dashboard, slot):
	band = make(slot, count=3, mode='continuous')
	pump(dashboard.app, 0.3)
	assert not band.running and not band._frameTimer.isActive()
	band = make(slot, count=5, mode='continuous', speed=2)
	pump(dashboard.app, 0.3)
	assert band.running
	band.dwell
	dashboard.wait_until(lambda: band._frameTimer.isActive(), message='the marquee runs')


def test_right_reverses(dashboard, slot):
	band = make(slot, mode='step', direction='right')
	pump(dashboard.app, 0.3)
	band._advance()
	third = band.rect().width() / 3
	assert [round(x(child(band, f'c{i}')) / third) for i in (4, 0, 1)] == [0, 1, 2]  # everything moved right, the last came in


def test_vertical_uses_y(dashboard, slot):
	band = make(slot, direction='up')
	pump(dashboard.app, 0.3)
	assert band.vertical
	assert child(band, 'c1').pos().y() == pytest.approx(band.rect().height() / 3, rel=0.01)


def test_bad_settings_are_named(dashboard, slot):
	band = make(slot)
	for name, value in (('mode', 'sideways'), ('direction', 'north'), ('visible', 0), ('gap', '80%')):
		with pytest.raises(ValueError):
			getattr(Band, name).decodeValue(value, band)


def test_when_takes_an_item_out_of_the_ring(dashboard, slot):
	"""An item whose `when:` fails is hidden and the others close up; when it holds again the item comes back in place."""
	state = {'type': 'band', 'name': 'band', 'visible': 3, 'dwell': 3600, 'transition': 0, 'gap': '0%'}
	state['items'] = [{'type': 'group', 'name': f'c{i}'} for i in range(5)]
	state['items'][1]['when'] = False
	slot.state = {'items': [state]}
	band = next(c for c in slot.childItems() if isinstance(c, Band))
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	at = lambda c: c.pos().x() + c.transform().dx()
	assert [c.stateName for c in band.shown] == ['c0', 'c2', 'c3', 'c4']
	assert not child(band, 'c1').isVisible()
	assert at(child(band, 'c2')) == pytest.approx(third, rel=0.01)  # moved up into c1's slot
	child(band, 'c1').when = True
	pump(dashboard.app, 0.3)
	assert child(band, 'c1').isVisible() and len(band.shown) == 5
	assert at(child(band, 'c2')) == pytest.approx(2 * third, rel=0.01)
	assert at(child(band, 'c1')) == pytest.approx(third, rel=0.01)


def test_step_slides_pictures_and_puts_items_back(dashboard, slot):
	"""During a move each item is a picture (the real one is transparent and stays put); after it, the real items
	are back, opaque, at the new place, and the pictures are gone from the scene."""
	from LevityDash.lib.ui.frontends.PySide.snapshot import Snapshot
	band = make(slot, mode='step', transition='300ms')
	pump(dashboard.app, 0.3)
	stride = band.rect().width() / 3
	band._dwellTimer.stop()
	band._advance()
	assert band._animation is not None
	assert set(band._snapshots) == set(band.shown)
	c1 = child(band, 'c1')
	assert c1.opacity() == 0.0
	before = band._snapshots[c1].transform().dx()
	pump(dashboard.app, 0.15)
	assert band._snapshots[c1].transform().dx() < before  # the picture moves left
	assert c1.transform().dx() == pytest.approx(0)  # the real item waits
	pump(dashboard.app, 0.4)
	assert band._animation is None and not band._snapshots
	assert c1.opacity() == 1.0
	assert c1.pos().x() + c1.transform().dx() == pytest.approx(0, abs=1)
	assert child(band, 'c0').transform().dx() == pytest.approx(-stride, rel=0.01)
	assert not [i for i in dashboard.scene.items() if isinstance(i, Snapshot)]


def test_stopping_mid_step_restores_items(dashboard, slot):
	band = make(slot, mode='step', transition='2s')
	pump(dashboard.app, 0.3)
	band._dwellTimer.stop()
	band._advance()
	pump(dashboard.app, 0.1)
	band._stopClock()
	assert not band._snapshots
	assert all(c.opacity() == 1.0 for c in band.choices)


def test_a_move_cut_short_lands_on_a_slot(dashboard, slot):
	"""An item's `when:` changing mid-move stops the clock. The ring must land on a whole slot: a fractional
	position leaves every card off-grid for the rest of the lap."""
	band = make(slot, mode='step', transition='2s')
	pump(dashboard.app, 0.3)
	stride = band.rect().width() / 3
	band._dwellTimer.stop()
	band._advance()
	pump(dashboard.app, 0.4)
	assert band.position != round(band.position)  # mid-move, between two slots
	band._stopClock()
	assert band.position == pytest.approx(round(band.position))
	for card in band.shown:
		slot_index = (card.pos().x() + card.transform().dx()) / stride
		assert slot_index == pytest.approx(round(slot_index), abs=0.02)


def test_a_picture_is_drawn_for_a_card_outside_the_scene(dashboard, slot):
	"""A step band slides a picture of each card, and the picture must not depend on the scene's item index:
	that index only covers the scene rectangle, so a card parked outside it - one waiting its turn, or the
	card about to come in - used to come back as an empty pixmap. Its slot was then blank for the whole move
	and the card popped into view when the move ended."""
	from PySide6.QtGui import QTransform
	from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree
	band = make(slot, mode='step')
	pump(dashboard.app, 0.3)
	card = child(band, 'c0')
	card.setTransform(QTransform.fromTranslate(4000.0, 0.0))
	assert card.sceneBoundingRect().left() > dashboard.scene.sceneRect().right()
	drawn = renderSubtree(card, 1.0)
	assert drawn is not None
	pixmap, _ = drawn
	image = pixmap.toImage().convertToFormat(pixmap.toImage().Format.Format_ARGB32)
	bits = image.constBits()
	assert any(bits[i] for i in range(3, len(bits), 4)), 'the picture of a card outside the scene came out blank'


def test_no_pictures_with_cache_off(dashboard, slot):
	band = make(slot, mode='step', transition='300ms', cache=False)
	pump(dashboard.app, 0.3)
	band._dwellTimer.stop()
	band._advance()
	assert band._animation is not None and not band._snapshots


def test_saving_mid_step_keeps_the_cards_opaque(dashboard, slot):
	"""A step hides each card behind a picture by setting its opacity to 0. `opacity` is a saved property, so a
	dashboard saved during a move used to write 0 for every shown card and they came back invisible on the next
	load - a whole row of the board that never draws again."""
	band = make(slot, mode='step', transition='2s')
	pump(dashboard.app, 0.3)
	band._dwellTimer.stop()
	band._advance()
	shown = band.shown
	assert shown and all(c.opacity() == 0.0 for c in shown)  # drawn from their pictures now
	assert all(c.itemOpacity == 1.0 for c in shown), 'a save during a move would write the hidden value'
	assert all('opacity' not in c.state for c in shown)  # 1.0 is the default, so nothing is written at all
	band._stopClock()
	assert all(c.opacity() == 1.0 for c in shown)


class _Wheel:
	def __init__(self, delta):
		self._delta, self.accepted = delta, False

	def delta(self):
		return self._delta

	def accept(self):
		self.accepted = True

	def ignore(self):
		self.accepted = False


def test_swipe_moves_the_cards_and_settles_on_one(dashboard, slot):
	band = make(slot, mode='step', gap='0%')
	pump(dashboard.app, 0.3)
	stride = band._stride() * band._length() * band._deviceScale()
	event = _Wheel(-stride * 0.6)  # fingers drag the content left by 0.6 of a card
	band.wheelEvent(event)
	assert event.accepted
	assert band.position == pytest.approx(0.6, abs=0.01)  # follows the gesture, not a whole page
	pump(dashboard.app, 0.8)
	assert band.position == pytest.approx(1.0)  # settled on the next card
	assert not band._swiping


def test_small_swipe_falls_back_and_hidden_cards_reachable(dashboard, slot):
	band = make(slot, count=6, mode='step', gap='0%')
	pump(dashboard.app, 0.3)
	stride = band._stride() * band._length() * band._deviceScale()
	band.wheelEvent(_Wheel(-stride * 0.1))
	pump(dashboard.app, 0.8)
	assert band.position == pytest.approx(0.0, abs=0.01)
	for _ in range(3):
		band.wheelEvent(_Wheel(-stride * 1.0))
	pump(dashboard.app, 0.8)
	assert band.position == pytest.approx(3.0)


def test_a_step_uses_the_pictures_drawn_ahead_and_redraws_a_changed_card(dashboard, slot):
	"""The wall stuttered right before each slide: `_freeze` drew every card then. They are drawn 0.7 s ahead now,
	while the band is still (`_preRender`); a card that repaints in between is drawn again at the step."""
	band = make(slot, mode='step', transition=0.3)
	pump(dashboard.app, 0.3)
	band._stopClock()
	band._preRender()
	assert band._ready and band._readyKey is not None
	drawn = dict(band._ready)
	changed = next(iter(drawn))
	changed.update()
	pump(dashboard.app, 0.1)
	assert changed not in band._ready and band._ready  # it, and only what its repaint touched, is dropped
	kept = next(iter(band._ready))
	band._advance()
	assert band._snapshots[kept].pixmap().cacheKey() == drawn[kept][0].cacheKey()
	assert band._snapshots[changed].pixmap().cacheKey() != drawn[changed][0].cacheKey()
	band._stopClock()


def x(c):
	return c.pos().x() + c.transform().dx()


def test_a_sticky_item_slides_in_then_stays_at_the_first_slot(dashboard, slot):
	band = make(slot, gap='0%')
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	c3 = child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	assert band.pinned == []  # still on its way: queued as the next in
	assert x(c3) == pytest.approx(3 * third, rel=0.01)
	for _ in range(3):
		band._advance()
	assert band.pinned == [c3]
	assert x(c3) == pytest.approx(0, abs=1)
	for _ in range(4):  # the others cycle through the two slots left
		band._advance()
		assert x(c3) == pytest.approx(0, abs=1)
		assert sorted(round(x(c) / third) for c in band.shown if c.isVisible() and -0.5 < x(c) / third < 2.5) == [1, 2]  # one waits behind the pinned card, out of sight


def test_a_sticky_item_at_the_last_slot_pins_as_it_comes_in(dashboard, slot):
	band = make(slot, gap='0%', **{'sticky-slot': 'last'})
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	c3 = child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	band._advance()
	assert band.pinned == [c3]
	assert x(c3) == pytest.approx(2 * third, rel=0.01)
	band._advance()
	assert x(c3) == pytest.approx(2 * third, rel=0.01)


def test_a_sticky_item_that_stops_being_sticky_slides_off_with_the_rest(dashboard, slot):
	band = make(slot, gap='0%', **{'sticky-slot': 'last', 'sticky-hold': 0})
	pump(dashboard.app, 0.3)
	c3 = child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	band._advance()
	assert band.pinned == [c3]
	c3.sticky = False
	pump(dashboard.app, 0.1)
	assert band.pinned == [] and len(band.shown) == 5
	before = x(c3)
	band._advance()
	assert x(c3) < before


def test_sticky_shows_an_item_whose_when_fails(dashboard, slot):
	band = make(slot, gap='0%', **{'sticky-slot': 'last'})
	c4 = child(band, 'c4')
	c4.when = False
	pump(dashboard.app, 0.2)
	assert not c4.isVisible()
	c4.sticky = True
	pump(dashboard.app, 0.2)
	assert c4.isVisible() and band.pinned == []  # queued
	band._advance()
	assert band.pinned == [c4]


def test_sticky_slot_is_checked(dashboard, slot):
	band = make(slot, **{'sticky-slot': -1})
	assert band.stickySlot == -1
	band.state = {'sticky-slot': 'last'}
	assert band.stickySlot == 'last'


def test_cards_slide_behind_a_pinned_block_at_the_exit_edge_and_park(dashboard, slot):
	band = make(slot, gap='0%')
	pump(dashboard.app, 0.3)
	c3 = child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	for _ in range(3):
		band._advance()
	assert band.pinned == [c3]
	band.place(band.position + 0.5)
	assert c3.zValue() > 0
	assert all(not c.isVisible() for c in band._parkedItems)
	assert all(x(c) == pytest.approx(0, abs=1) for c in band._parkedItems)
	for c in band.shown:  # nothing slides left of the pinned card's slot
		assert x(c) >= -1


def test_a_sticky_item_stays_pinned_for_the_hold_after_it_stops_holding(dashboard, slot):
	band = make(slot, gap='0%', **{'sticky-hold': 600})
	pump(dashboard.app, 0.3)
	c3 = child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	for _ in range(3):
		band._advance()
	assert band.pinned == [c3]
	c3.sticky = False
	pump(dashboard.app, 0.1)
	assert band.pinned == [c3]  # a flicker of the reading does not release it


@pytest.mark.parametrize('first', ['c1', 'c3'])
def test_pinned_cards_stand_in_file_order_whichever_locks_first(dashboard, slot, first):
	band = make(slot, count=6, gap='0%', **{'sticky-hold': 0})
	pump(dashboard.app, 0.3)
	second = 'c3' if first == 'c1' else 'c1'
	child(band, first).sticky = True
	pump(dashboard.app, 0.1)
	for _ in range(8):
		band._advance()
	assert [c.stateName for c in band.pinned] == [first]
	child(band, second).sticky = True
	pump(dashboard.app, 0.1)
	for _ in range(8):
		band._advance()
	assert [c.stateName for c in band.pinned] == ['c1', 'c3']
	third = band.rect().width() / 3
	assert x(child(band, 'c1')) == pytest.approx(0, abs=1)
	assert x(child(band, 'c3')) == pytest.approx(third, abs=1)


def test_a_pinned_card_slides_over_when_another_locks_before_it(dashboard, slot):
	band = make(slot, count=6, gap='0%', transition=0.5, dwell=3600, **{'sticky-hold': 0})
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	child(band, 'c3').sticky = True
	pump(dashboard.app, 0.2)
	for _ in range(8):
		band._advance()
		pump(dashboard.app, 0.7)
	assert band.pinned == [child(band, 'c3')]
	assert x(child(band, 'c3')) == pytest.approx(0, abs=1)
	child(band, 'c1').sticky = True  # earlier in the file, so it stands first and c3 moves over
	pump(dashboard.app, 0.2)
	for _ in range(8):
		band._advance()
		pump(dashboard.app, 0.7)
		if [c.stateName for c in band.pinned] == ['c1', 'c3']:
			break
	assert [c.stateName for c in band.pinned] == ['c1', 'c3']
	pump(dashboard.app, 0.1)
	moving = x(child(band, 'c3'))
	assert 0 < moving < third  # part way along, not already there and not still at the old place
	pump(dashboard.app, 0.8)
	assert x(child(band, 'c3')) == pytest.approx(third, abs=1)
	assert x(child(band, 'c1')) == pytest.approx(0, abs=1)


def test_a_card_crossing_the_band_edge_fades_there_and_has_no_mask_at_rest(dashboard, slot):
	band = make(slot, gap='0%', dwell=3600)
	pump(dashboard.app, 0.3)
	band._stopClock()
	assert all(c.graphicsEffect() is None for c in band.choices)
	base = band.position
	band.place(base + 0.5)
	crossing = [c for c in band.choices if c.graphicsEffect() is not None]
	assert crossing, 'the card half off the start of the band is cut with a ramp'
	band.place(base)
	assert all(c.graphicsEffect() is None for c in band.choices)


def test_focused_panel_bounding_rect_does_not_recurse(dashboard):
	"""A focused panel's rect includes its handles; asking `clipPath()` for it asks `boundingRect()` again (endless recursion before)."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
	panel = next(p for p in dashboard.scene.items() if type(p) is Panel and p.isVisible())
	panel.resizeHandles.setEnabled(True)
	panel.setFocus()
	panel.__dict__.pop('_focusedBoundingRect', None)
	assert panel.boundingRect().width() > 0


def test_going_right_a_sticky_item_reaches_the_first_slot_in_one_step(dashboard, slot):
	band = make(slot, gap='0%', direction='right')
	pump(dashboard.app, 0.3)
	third = band.rect().width() / 3
	c1, c3 = child(band, 'c1'), child(band, 'c3')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	band._advance()
	assert band.pinned == [c3]
	assert x(c3) == pytest.approx(0, abs=1)
	band._advance()
	assert x(c3) == pytest.approx(0, abs=1)
	c1.sticky = True  # a second one comes in the same way; pinned cards stand in the order of the file
	pump(dashboard.app, 0.1)
	band._advance()
	assert band.pinned == [c1, c3]
	assert (x(c1), x(c3)) == (pytest.approx(0, abs=1), pytest.approx(third, rel=0.01))


def test_a_card_slides_under_the_pinned_one(dashboard, slot):
	band = make(slot, count=6, gap='0%', direction='right', transition=0.8)
	pump(dashboard.app, 0.3)
	c3, c5 = child(band, 'c3'), child(band, 'c5')
	c3.sticky = True
	pump(dashboard.app, 0.1)
	band._advance()
	pump(dashboard.app, 1.2)
	assert band.pinned == [c3]
	band._advance()
	pump(dashboard.app, 0.3)
	for other in (c for c in band.choices if c is not c3):  # c5 is later in the file, so it was drawn over it
		assert c3.zValue() > other.zValue()
	assert all(picture.zValue() < c3.zValue() for picture in band._snapshots.values())
	assert band.choices == [child(band, f'c{i}') for i in range(6)]


def test_cards_that_all_fit_follow_a_resize(dashboard, slot):
	"""Hidden cards leave a gap that a translation closes; with nothing to scroll the old one was kept."""
	band = make(slot, gap='0%')
	for name in ('c0', 'c1', 'c2'):
		child(band, name).when = False
	pump(dashboard.app, 0.3)
	assert not band.running and x(child(band, 'c3')) == pytest.approx(0, abs=1)
	width = band.rect().width()
	slot.setRect(QRectF(0, 0, slot.rect().width() * 2, slot.rect().height()))
	pump(dashboard.app, 0.2)
	assert band.rect().width() == pytest.approx(width * 2, rel=0.01)
	assert x(child(band, 'c3')) == pytest.approx(0, abs=1)
