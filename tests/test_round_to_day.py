from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from LevityDash.lib.utils.shared import roundToPeriod

DAY = timedelta(days=1)
NY = ZoneInfo('America/New_York')


def test_floor_to_day_is_local_midnight_all_day():
	# UTC flooring switched to tomorrow at 7 pm Eastern, so the daily high/low showed the next day's.
	for hour in (0, 4, 12, 19, 23):
		value = datetime(2026, 12, 9, hour, 22, tzinfo=NY)
		assert roundToPeriod(value, DAY, method=int) == datetime(2026, 12, 9, tzinfo=NY)


def test_round_to_day_flips_at_local_noon():
	assert roundToPeriod(datetime(2026, 12, 9, 11, 59, tzinfo=NY), DAY) == datetime(2026, 12, 9, tzinfo=NY)
	assert roundToPeriod(datetime(2026, 12, 9, 12, 0, tzinfo=NY), DAY) == datetime(2026, 12, 10, tzinfo=NY)
