"""Star Trek style stardates for clock formats.

There is no canonical formula, so this uses the common TNG air-date convention: 1000 units per
year, anchored so 1987 (TNG's premiere) lands on 41000, i.e. ``(year - 1946) * 1000`` plus the
elapsed fraction of the year times 1000. 2026-11-29 is roughly ``80911``.

Formats get two extra tokens on top of strftime, `%{stardate}` and `%{stardate:N}` (N decimals,
default 1). Everything else, including `%V` (ISO week) and `%j` (day of year), is plain strftime.
"""
import re
from datetime import datetime

__all__ = ['stardate', 'formatTime', 'STARDATE_EPOCH_YEAR']

STARDATE_EPOCH_YEAR = 1946

_token = re.compile(r'(%%)|%\{stardate(?::(\d))?\}')


def stardate(when: datetime, precision: int = 1) -> str:
	start = when.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
	end = start.replace(year=when.year + 1)
	fraction = (when - start) / (end - start)
	value = (when.year - STARDATE_EPOCH_YEAR) * 1000 + fraction * 1000
	return f'{value:.{precision}f}'


def formatTime(fmt: str, when: datetime) -> str:
	"""strftime plus the `%{stardate[:N]}` token."""
	if '%{' in fmt:
		def sub(m):
			if m.group(1):
				return m.group(1)
			return stardate(when, int(m.group(2) or 1))

		fmt = _token.sub(sub, fmt)
	return when.strftime(fmt)
