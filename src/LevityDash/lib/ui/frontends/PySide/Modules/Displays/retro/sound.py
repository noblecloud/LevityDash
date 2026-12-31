"""The `sound:` option on a retro item: off by default, and only a hook in the shared task.

```yaml
sound: {on: false, volume: 0.4, quiet-hours: night, cue: auto}
```

`volume` is 0 to 1 and the global master volume (`[Display] sound-volume`, default 1) scales every
item. `quiet-hours` is `night` (follow the dashboard's night mode), an explicit `22:00-07:00`, or
`never`. A kind ships its cues (`flap`, `click`, `relay`, `hum`, `tick`) in its own task; the shared
item only parses the property and offers `emitSound`, which kinds call after a visual change, never
before it. Nothing here loads or plays audio.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

from .glyphs import RetroError

__all__ = ['SoundSpec', 'SoundError', 'parseSound', 'masterVolume', 'quietMinutes', 'inQuietHours']

log = logging.getLogger('LevityDash.retro.sound')

CUES = ('auto', 'none', 'flap', 'click', 'relay', 'hum', 'tick', 'board')
KEYS = ('on', 'volume', 'quiet-hours', 'cue')
_CLOCK = re.compile(r'^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$')


class SoundError(RetroError):
	pass


@dataclass(frozen=True)
class SoundSpec:
	on: bool = False
	volume: float = 0.4
	quietHours: str = 'night'          # 'night' | 'never' | 'HH:MM-HH:MM'
	cue: str = 'auto'

	@property
	def quiet(self) -> Optional[tuple]:
		"""`(start, end)` minutes when an explicit clock range, else None."""
		return quietMinutes(self.quietHours)


def parseSound(value: Any) -> dict:
	"""Validate `sound:` and return the mapping with only what was written ({} means the defaults)."""
	if value is None or value == {}:
		return {}
	if value is False:
		return {'on': False}
	if value is True:
		return {'on': True}
	if not isinstance(value, dict):
		raise SoundError(f'sound is a mapping {{on, volume, quiet-hours, cue}}, not {value!r}')
	unknown = set(map(str, value)) - set(KEYS)
	if unknown:
		raise SoundError(f'sound has no setting {", ".join(sorted(unknown))}; it has: {", ".join(KEYS)}')
	out = {}
	for key, raw in value.items():
		key = str(key)
		if key == 'on':
			if not isinstance(raw, bool):
				raise SoundError(f'sound: on is true or false, not {raw!r}')
			out['on'] = raw
		elif key == 'volume':
			if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 <= float(raw) <= 1:
				raise SoundError(f'sound: volume is a number from 0 to 1, not {raw!r}')
			out['volume'] = float(raw)
		elif key == 'cue':
			cue = str(raw).strip().lower()
			if cue not in CUES:
				raise SoundError(f'sound: cue is one of {", ".join(CUES)}, not {raw!r}')
			out['cue'] = cue
		elif key == 'quiet-hours':
			out['quiet-hours'] = _quiet(raw)
	return out


def _quiet(raw) -> str:
	if raw is None:
		return 'never'
	text = str(raw).strip().lower()
	if text in ('night', 'never'):
		return text
	if text in ('', 'none', 'off', 'false'):
		return 'never'
	if _CLOCK.match(text):
		quietMinutes(text)
		return text
	raise SoundError(f'sound: quiet-hours is night, never, or a range like 22:00-07:00, not {raw!r}')


def quietMinutes(value: str) -> Optional[tuple]:
	"""`(start, end)` minutes after midnight for a `HH:MM-HH:MM` range, else None."""
	match = _CLOCK.match(str(value).strip())
	if not match:
		return None
	h1, m1, h2, m2 = (int(v) for v in match.groups())
	if not (0 <= h1 < 24 and 0 <= m1 < 60 and 0 <= h2 < 24 and 0 <= m2 < 60):
		raise SoundError(f'sound: quiet-hours range {value!r} is not a time of day')
	return (h1 * 60 + m1, h2 * 60 + m2)


def inQuietHours(spec: SoundSpec, minutes: float, night: bool = False) -> bool:
	"""Whether `minutes` (local minutes after midnight) is in the spec's quiet hours.

	`night=True` when the dashboard's night mode is on, for `quiet-hours: night`.
	"""
	if spec.quietHours == 'never':
		return False
	if spec.quietHours == 'night':
		return bool(night)
	span = spec.quiet
	if span is None:
		return False
	start, end = span
	minutes = float(minutes) % 1440
	if start == end:
		return False
	if start < end:
		return start <= minutes < end
	return minutes >= start or minutes < end


def masterVolume() -> float:
	"""`[Display] sound-volume` from the config, 0 to 1 (default 1); never raises."""
	try:
		from LevityDash.lib.config import userConfig
		raw = userConfig.get('Display', 'sound-volume', fallback=1.0)
		value = float(str(raw).strip().rstrip('%'))
		if str(raw).strip().endswith('%'):
			value /= 100
		return max(0.0, min(1.0, value))
	except Exception:  # noqa: BLE001 - a bad config value must not stop a display
		return 1.0
