"""One shared Qt Multimedia player for retro cues (`flap`, `board`, ...), off until a kind asks.

A kind ships small WAV samples under `resources/retro/sounds/` with a licence note. The player
loads each sample once, plays at most a few voices at once, varies the volume a little so a run of
flaps does not machine-gun, and stays silent (logging once) when audio is unavailable. Sound is
always an option and never delays a visual change.
"""
from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Optional

from .glyphs import RESOURCES

__all__ = ['playCue', 'stopAll', 'available']

log = logging.getLogger('LevityDash.retro.player')

#: The samples shipped with the tree: cue name -> file.
SAMPLES = {
	'flap': 'flap.wav',
	'board': 'board.wav',
}

_MAX_VOICES = 4
_failed = False
_effects: dict = {}
_busy: list = []


def _soundPath(name: str) -> Optional[Path]:
	filename = SAMPLES.get(str(name).strip().lower())
	if filename is None:
		return None
	path = Path(RESOURCES) / 'sounds' / filename
	return path if path.is_file() else None


def _effect(name: str):
	"""A cached QSoundEffect for `name`, or None when audio is unavailable (logged once)."""
	global _failed
	if _failed:
		return None
	effect = _effects.get(name)
	if effect is not None:
		return effect
	path = _soundPath(name)
	if path is None:
		return None
	try:
		from PySide6.QtCore import QUrl
		from PySide6.QtMultimedia import QSoundEffect
		effect = QSoundEffect()
		effect.setSource(QUrl.fromLocalFile(str(path)))
		effect.setLoopCount(1)
		_effects[name] = effect
		return effect
	except Exception as error:  # noqa: BLE001 - no audio device or no Qt Multimedia
		_failed = True
		log.info(f'retro sounds unavailable ({error!r}); staying silent')
		return None


def available() -> bool:
	"""Whether the player could load Qt Multimedia (`True` when not yet tried)."""
	return not _failed


def playCue(name: str, volume: float = 0.4, cell: Optional[int] = None) -> bool:
	"""Play one cue at `volume` (0..1). Returns True when a voice was started."""
	if _failed:
		return False
	key = str(name or '').strip().lower()
	if key not in SAMPLES:
		return False
	volume = max(0.0, min(1.0, float(volume)))
	if volume <= 0:
		return False
	effect = _effect(key)
	if effect is None:
		return False
	# Voice cap: drop a stale playing voice rather than pile them up.
	_busy[:] = [e for e in _busy if _isPlaying(e)]
	if len(_busy) >= _MAX_VOICES:
		return False
	try:
		# A little level variation per card so the clatter sounds hand-made, seeded by the cell.
		rng = random.Random(int(cell) if cell is not None else 0)
		gain = volume * (0.88 + 0.24 * rng.random())
		effect.setVolume(max(0.0, min(1.0, gain)))
		effect.play()
		_busy.append(effect)
		return True
	except Exception as error:  # noqa: BLE001
		log.info(f'retro cue {key!r} could not play ({error!r})')
		return False


def _isPlaying(effect) -> bool:
	try:
		return bool(effect.isPlaying())
	except Exception:  # noqa: BLE001
		return False


def stopAll() -> None:
	for effect in list(_effects.values()):
		try:
			effect.stop()
		except Exception:  # noqa: BLE001
			pass
	_busy.clear()
