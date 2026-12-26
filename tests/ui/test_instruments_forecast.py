"""The forecast instruments: outlook, week-range, rain-wave, wind-lines and forecast-phrase."""
import math
from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments import itemClass
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.instruments.base import Instrument
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series

NAMES = ('outlook', 'week-range', 'rain-wave', 'wind-lines', 'forecast-phrase')
START = datetime(2026, 12, 22).astimezone()


def made(key: str, hours: int = 10 * 24, holes=()) -> Series:
	times = [START + timedelta(hours=i) for i in range(hours) if i not in holes]
	hour = [int((t - START).total_seconds() // 3600) for t in times]
	if 'precipitation' in key:
		values, unit = [4.0 if 45 <= i < 55 else 0.0 for i in hour], 'mm/h'
	elif 'temperature' in key:
		values, unit = [50 + 12 * math.sin((i % 24 - 9) / 24 * math.tau) + i % 5 for i in hour], 'f'
	elif 'cover' in key:
		values, unit = [20.0] * len(hour), '%'
	elif 'direction' in key:
		values, unit = [135.0] * len(hour), ''
	else:
		values, unit = [22.0] * len(hour), 'mph'
	return Series(times, values, unit)


class Feed:
	def __init__(self, series):
		self.series = series

	def close(self):
		pass


@pytest.fixture
def box(dashboard, request):
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '40%', 'height': '40%'})
	yield panel
	clear(panel)
	if panel.scene() is not None:
		panel.scene().removeItem(panel)


def supply(**kwargs):
	feed.installStandIn(lambda key, onChange: Feed(made(key, **kwargs)))


def clock(monkeypatch, when: datetime):
	monkeypatch.setattr(Instrument, 'now', staticmethod(lambda: when))


def clear(box):
	for child in list(box.childItems()):
		if isinstance(child, Instrument):
			child.delete()


def make(box, name: str, **settings):
	clear(box)
	box.state = {'items': [{'type': name, 'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}, **settings}]}
	return next(c for c in box.childItems() if isinstance(c, itemClass(name)))


def paint(item, width=547, height=350) -> QImage:
	image = QImage(width * 2, height * 2, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(0)
	painter = QPainter(image)
	painter.scale(2, 2)
	rect = QRectF(0, 0, width, height)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	for part in (item.paintLight, item.paintInk):
		painter.save()
		part(painter, rect)
		painter.restore()
	painter.end()
	return image


def inked(image: QImage) -> bool:
	return any(image.pixelColor(x, y).alpha() for x in range(0, image.width(), 3) for y in range(0, image.height(), 3))


@pytest.mark.parametrize('name', NAMES)
def test_it_draws(box, monkeypatch, name):
	supply()
	clock(monkeypatch, START + timedelta(hours=30))
	assert inked(paint(make(box, name)))


@pytest.mark.parametrize('name', NAMES)
@pytest.mark.parametrize('data', [
	dict(hours=0), dict(hours=1), dict(hours=40), dict(holes=range(20, 60)), dict(hours=240, holes=range(0, 240, 3)),
])
def test_poor_data_never_raises(box, monkeypatch, name, data):
	supply(**data)
	clock(monkeypatch, START + timedelta(hours=30, minutes=20))
	item = make(box, name)
	for size in ((547, 350), (60, 30)):
		paint(item, *size)


def test_outlook_labels_never_collide_or_leave_the_slab(box, monkeypatch):
	supply()
	item = make(box, 'outlook')
	rect = QRectF(0, 0, 547, 350)
	for quarter in range(0, 4 * 24 * 3):
		clock(monkeypatch, START + timedelta(hours=24, minutes=15 * quarter))
		item.changed()
		labels = item.model(rect).labels
		for i, label in enumerate(labels):
			assert rect.contains(label.box), (quarter, label.words)
			assert not any(label.box.intersects(other.box) for other in labels[i + 1:]), (quarter, label.words)
		assert any(label.words == 'Today' for label in labels), quarter


def test_outlook_breaks_its_line_at_a_hole(box, monkeypatch):
	supply(holes=range(40, 46))
	clock(monkeypatch, START + timedelta(hours=30))
	assert len(make(box, 'outlook').model(QRectF(0, 0, 547, 350)).stretches) == 2


def test_outlook_keeps_its_model_until_the_time_step(box, monkeypatch):
	supply()
	clock(monkeypatch, START + timedelta(hours=30, minutes=1))
	item, rect = make(box, 'outlook'), QRectF(0, 0, 547, 350)
	first = item.model(rect)
	clock(monkeypatch, START + timedelta(hours=30, minutes=4))
	assert item.model(rect) is first
	item._tick.timeout.emit()
	assert item.model(rect) is first
	clock(monkeypatch, START + timedelta(hours=30, minutes=6))
	assert item.model(rect) is not first


def test_week_rows_keep_their_places_when_data_runs_out(box, monkeypatch):
	rect = QRectF(0, 0, 202, 350)
	clock(monkeypatch, START + timedelta(hours=30))
	supply()
	full = make(box, 'week-range').layout(rect)
	supply(hours=3 * 24)
	short = make(box, 'week-range').layout(rect)
	assert [r['name'] for r in full] == ['Today', 'Thu', 'Fri', 'Sat', 'Sun', 'Mon']
	assert len(full) == 6 and len(short) == 2
	assert [r['y'] for r in short] == [r['y'] for r in full[:2]]


def test_week_low_stays_clear_of_name_and_high(box, monkeypatch):
	supply()
	clock(monkeypatch, START + timedelta(hours=30))
	item = make(box, 'week-range')
	for row in item.layout(QRectF(0, 0, 202, 350)):
		assert row['lowX'] > row['nameX'] + item.textWidth(row['name'], row['size'], 500)
		assert row['lowX'] + item.textWidth(row['low'], row['small']) < row['highRight'] - item.textWidth(row['high'], row['size'], 500)


def test_rain_total_counts_every_hour_it_reaches(box, monkeypatch):
	supply()
	clock(monkeypatch, START + timedelta(hours=16, minutes=30))
	# hours 45 to 52 are inside 36 hours of 16:30, 4 mm each
	assert make(box, 'rain-wave').total() in (f'{32 / 25.4:.1f} in', '32 mm')


@pytest.mark.parametrize('line, expected', [
	('headline', 'Rain by 9 tonight'), ('detail', 'Heaviest around 9 pm'), ('gusts', 'Gusts 22, southeast'), ('sky', 'Clear'),
])
def test_phrase_lines(box, monkeypatch, line, expected):
	supply()
	clock(monkeypatch, START + timedelta(hours=42, minutes=10))
	assert make(box, 'forecast-phrase', line=line).words() == expected


def test_a_long_phrase_shrinks_to_fit(box, monkeypatch):
	supply()
	clock(monkeypatch, START + timedelta(hours=42))
	item = make(box, 'forecast-phrase', size=32)
	words, size, *_ = item.layout(QRectF(0, 0, 80, 38))
	assert size < 32 and item.textWidth(words, size, 450, -.3 * size / 32) <= 80.5


def test_settings_survive_a_save(box):
	supply()
	item = make(box, 'forecast-phrase', line='detail', size=20, align='right', color='muted')
	state = item.state
	assert state['line'] == 'detail' and state['align'] == 'right' and state['color'] == 'muted' and state['size'] == 20
