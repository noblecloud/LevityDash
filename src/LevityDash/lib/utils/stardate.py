"""Star Trek style stardates for clock formats.

There is no canonical formula, so several conventions are offered. Pick one per token:
`%{stardate}`, `%{stardate:2}` (decimals), `%{stardate:canon}`, `%{stardate:canon:2}`.

``tng`` (default)  ``(year - 1946) * 1000`` + year fraction * 1000. TNG premiered in 1987 on 41xxx.
                   Late Nov 2026 is about ``80911.0``. Decimals default to 1.
``canon``          ``(year - 2323) * 1000`` + year fraction * 1000, the in-universe anchor (2364 = 41000).
                   Negative until 2323. Decimals default to 1.
``kelvin``         ``YYYY.DDD``: year and zero-padded day of year, like the 2009 films (``2026.333``).
``iso``            compact ``YYMM.DD`` of the date (``2611.29``), the
                   Kirk-era look. Purely cosmetic.

Everything else, including `%V` (ISO week) and `%j` (day of year), is plain strftime.
"""
import re
from datetime import datetime

__all__ = ['stardate', 'formatTime', 'STARDATE_EPOCH_YEAR', 'STARDATE_STYLES']

STARDATE_EPOCH_YEAR = 1946
STARDATE_STYLES = ('tng', 'canon', 'kelvin', 'iso')

_token = re.compile(r'(%%)|%\{stardate((?::[A-Za-z0-9]+)*)\}')


def _yearFraction(when: datetime) -> float:
	start = when.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
	end = start.replace(year=when.year + 1)
	return (when - start) / (end - start)


def stardate(when: datetime, precision: int = 1, style: str = 'tng') -> str:
	match style:
		case 'tng':
			return f'{(when.year - STARDATE_EPOCH_YEAR) * 1000 + _yearFraction(when) * 1000:.{precision}f}'
		case 'canon':
			return f'{(when.year - 2323) * 1000 + _yearFraction(when) * 1000:.{precision}f}'
		case 'kelvin':
			return f'{when.year}.{when.timetuple().tm_yday:03d}'
		case 'iso':
			return f'{when.year % 100:02d}{when.month:02d}.{when.day:02d}'
	raise ValueError(f'Unknown stardate style {style!r}, expected one of {STARDATE_STYLES}')



def formatTime(fmt: str, when: datetime) -> str:
	"""strftime plus the `%{stardate[:style][:N]}` token."""
	if '%{' in fmt:
		def sub(m):
			if m.group(1):
				return m.group(1)
			style, precision = 'tng', 1
			for part in filter(None, m.group(2).split(':')):
				if part.isdigit():
					precision = int(part)
				else:
					style = part.lower()
			return stardate(when, precision, style)

		fmt = _token.sub(sub, fmt)
	return when.strftime(fmt)
