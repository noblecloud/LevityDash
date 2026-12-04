"""Label size and placement on the polar plots: every size is a share of the radius, never a pixel.

These are the arithmetic tests behind "readable across the room": at any card size the compass letters
and ring values keep their proportion, the letters sit on one circle outside the rim without touching
each other or the rim, and the ring values stay between their ring and the compass. The paint tests then
check that each plot actually draws at three card sizes, and that the vivid look is opt-in.
"""
import math
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import labels
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.draw import Look, drawClock, drawRose, drawTrail
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import roseBins

SIZES = (180, 360, 720)
RADII = (40, 80, 160, 320)


def _look() -> Look:
	return Look(
		text=QColor('#ffffff'), muted=QColor('#eeeeee'), faint=QColor('#8d8d96'), rule=QColor('#3a3a42'),
		accent=QColor('#ff8a3d'), display='Helvetica', mono='Menlo', background=QColor('#000000'),
	)


def _width(text: str, size: float) -> float:
	"""A generous estimate of a label's ink width: no font metrics needed, and never an underestimate."""
	return 0.62 * size * len(text)


# -- sizes ----------------------------------------------------------------------------------


def test_every_label_size_is_a_fixed_share_of_the_radius():
	small, big = labels.labelSizes(100), labels.labelSizes(300)
	for field in ('cardinal', 'point', 'ring', 'detail', 'value', 'direction'):
		assert getattr(big, field) == pytest.approx(getattr(small, field) * 3), field
	assert labels.labelSizes(0).cardinal == 0


def test_the_type_keeps_its_hierarchy_at_every_size():
	for radius in RADII:
		sizes = labels.labelSizes(radius)
		assert sizes.cardinal == max(sizes.cardinal, sizes.point, sizes.ring, sizes.detail)
		assert sizes.point > sizes.ring > sizes.detail
		assert sizes.value > sizes.cardinal, 'the centre reading is the largest number on the plot'
		assert sizes.cardinal >= sizes.detail * 1.5, 'the compass is the room tier, the stamps the near tier'


def test_a_bigger_plot_draws_bigger_letters_by_the_same_ratio():
	small, big = labels.labelSizes(120), labels.labelSizes(240)
	assert big.cardinal / small.cardinal == pytest.approx(2)
	assert big.direction / small.direction == pytest.approx(2)


# -- the compass ----------------------------------------------------------------------------


def test_compass_letters_hang_on_one_circle_clear_of_the_rim():
	for radius in RADII:
		sizes = labels.labelSizes(radius)
		marks = labels.compassLabels(100, 100, radius, 16)
		assert len(marks) == 16
		orbit = labels.compassRadius(radius)
		assert orbit > radius
		for mark in marks:
			assert math.hypot(mark.x - 100, mark.y - 100) == pytest.approx(orbit)
			assert mark.size == pytest.approx(sizes.compass(mark.cardinal))
		cardinal = next(m for m in marks if m.cardinal)
		assert orbit - radius > cardinal.size * 0.5, 'a cardinal\'s cap height must not cross the rim'


def test_no_two_compass_letters_touch_at_any_size_or_facing():
	for radius in RADII:
		for facing in (0.0, 33.0, 180.0):
			marks = sorted(labels.compassLabels(100, 100, radius, 16, facing), key=lambda m: m.degrees)
			for left, right in zip(marks, marks[1:] + marks[:1]):
				gap = math.hypot(left.x - right.x, left.y - right.y)
				need = (_width(left.text, left.size) + _width(right.text, right.size)) / 2
				assert gap > need, f'{left.text}/{right.text} touch at radius {radius}, facing {facing}'


def test_compass_letter_rotates_with_the_facing_but_keeps_its_name():
	north_up = {m.text: m for m in labels.compassLabels(100, 100, 80, 8)}
	facing_south = {m.text: m for m in labels.compassLabels(100, 100, 80, 8, facing=180)}
	orbit = labels.compassRadius(80)
	assert north_up['N'].y == pytest.approx(100 - orbit)
	assert facing_south['S'].y == pytest.approx(100 - orbit), 'facing south puts S at the top'
	assert facing_south['S'].text == 'S'
	assert facing_south['N'].y == pytest.approx(100 + orbit)


def test_a_compass_needs_a_supported_number_of_points():
	with pytest.raises(ValueError):
		labels.compassLabels(0, 0, 100, 12)


# -- the ring values ------------------------------------------------------------------------


def test_ring_values_sit_between_spokes():
	for spokes in (8, 12, 16, 24):
		angle = labels.ringLabelAngle(spokes)
		assert angle == pytest.approx(180 / spokes)
		# a rose's petal gap is the sector width less the petal width, so halfway between the centres is in it
		assert angle % (360 / spokes) == pytest.approx(angle)


def test_the_outer_ring_value_is_pulled_inside_the_rim():
	for radius in (60, 200, 500):
		size = labels.labelSizes(radius).ring
		assert labels.ringLabelRadius(radius, radius * 0.5, size) == pytest.approx(radius * 0.5)
		outer = labels.ringLabelRadius(radius, radius, size)
		assert outer <= radius - size * 0.6
		compass_floor = labels.compassRadius(radius) - labels.labelSizes(radius).cardinal * 0.5
		assert outer < compass_floor, 'the ring values never reach the compass letters'


def test_a_ring_label_needs_a_positive_spoke_count():
	with pytest.raises(ValueError):
		labels.ringLabelAngle(0)


# -- painting -------------------------------------------------------------------------------


def _rose(size: int, style: str = 'plain') -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(QColor('black'))
	rose = roseBins(
		[0, 0, 45, 90, 90, 135, 180, 180, 225, 270, 315],
		[3, 12, 7, 20, 25, 5, 18, 9, 2, 22, 14],
		16,
	)
	colors = [QColor(c) for c in ('#1a8cff', '#14e3c0', '#ffd400', '#ff9124', '#ff3048')]
	painter = QPainter(image)
	try:
		drawRose(painter, _look(), QRectF(0, 0, size, size), rose, colors, 'mph', None, 4, 16, 188.0, False, currentSpeed=17.4, style=style)
	finally:
		painter.end()
	return image


def _trail(size: int) -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(QColor('black'))
	start = datetime(2026, 12, 2, tzinfo=timezone.utc)
	times = [start + timedelta(minutes=15 * i) for i in range(48)]
	directions = [(200 + 40 * math.sin(i / 6)) % 360 for i in range(48)]
	speeds = [6 + 6 * abs(math.cos(i / 8)) for i in range(48)]
	painter = QPainter(image)
	try:
		drawTrail(
			painter, _look(), QRectF(0, 0, size, size), times, directions, speeds, 'mph',
			lambda speed: QColor('#14e3c0'), None, 4, 16, 6, currentSpeed=speeds[-1],
		)
	finally:
		painter.end()
	return image


def _clock(size: int) -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(QColor('black'))
	start = datetime(2026, 12, 2, tzinfo=timezone.utc)
	times = [start + timedelta(hours=i) for i in range(24)]
	values = [45 + 20 * math.sin((i - 9) / 24 * 2 * math.pi) for i in range(24)]
	painter = QPainter(image)
	try:
		drawClock(
			painter, _look(), QRectF(0, 0, size, size), times, values, 'f', 24, 'noon',
			40.0, 70.0, 4, None, times[15], values[15], True, True,
		)
	finally:
		painter.end()
	return image


def _lit(image: QImage) -> int:
	"""Pixels with any colour in them: the image is filled opaque black, so alpha says nothing."""
	return sum((image.pixel(x, y) & 0x00FFFFFF) != 0 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2))


@pytest.mark.parametrize('size', SIZES)
def test_each_plot_draws_at_every_card_size(size):
	for image in (_rose(size), _trail(size), _clock(size)):
		assert _lit(image) > (size * size) // 100, f'a {size} px plot drew almost nothing'


def test_a_plot_with_no_samples_still_draws_its_face():
	image = QImage(300, 300, QImage.Format.Format_ARGB32)
	image.fill(QColor('black'))
	painter = QPainter(image)
	try:
		drawRose(painter, _look(), QRectF(0, 0, 300, 300), roseBins([], []), [], 'mph', None, 4, 8, None, False)
	finally:
		painter.end()
	assert _lit(image) > 0


def test_the_clock_ring_values_move_off_a_busy_line():
	"""A clock's line runs anywhere; its ring values get the quietest gap between two hour spokes."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.draw import _quietSpoke
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.geometry import polarPoint

	radius = 200
	busy = [polarPoint(0, 0, radius * f, 22.5) for f in (0.5, 0.65, 0.8, 0.95)]
	quiet = _quietSpoke(busy, 0, 0, radius, 8)
	assert quiet != pytest.approx(22.5), 'the labels left the gap the line runs through'
	assert quiet == pytest.approx(202.5), 'the opposite gap is the emptiest'
	assert _quietSpoke([], 0, 0, radius, 8) == pytest.approx(22.5), 'no data keeps the familiar top-right gap'
	# The case that started this: a high label just left of the top-right gap. Its writing must not be
	# landed on by a ring value, even though the contour itself passes near every spoke.
	high = [polarPoint(0, 0, radius * 0.85, 15.0)]
	assert _quietSpoke(high, 0, 0, radius, 8) != pytest.approx(22.5)


def test_the_glow_is_opt_in_and_plain_stays_the_default():
	plain, vivid = _rose(360), _rose(360, 'vivid')
	assert plain != vivid
	assert _lit(vivid) > _lit(plain), 'the vivid look adds light under the petals; the plain one does not'


def test_the_rose_reads_the_items_facing_and_not_a_plugin_one(monkeypatch):
	"""`facing` is one setting for every direction-dependent plot; only the radar has a plugin level."""
	from LevityDash.lib import facing
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.item import Polar

	polar = Polar.__new__(Polar)
	polar._facing = None
	polar._facingDeg = None
	polar._facingWarned = False
	polar._plot = 'rose'
	polar.stateName = 'rose'
	monkeypatch.setattr(facing, 'configuredFacing', lambda config=None: 'W')
	monkeypatch.setattr(polar, '_pluginFacing', lambda: 'S', raising=False)
	assert polar.facingDegrees() == 270.0, 'a rose follows [Display] facing-direction, not the Aircraft plugin'
	polar._facing = facing.parseFacing('NE')
	polar._facingDeg = None
	assert polar.facingDegrees() == 45.0, 'the item wins over the global'
