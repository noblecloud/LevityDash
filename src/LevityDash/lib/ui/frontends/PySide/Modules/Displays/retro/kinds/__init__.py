"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from .dots import DOTS
from .drum import DRUM
from .flap import FLAP
from .nixie import NIXIE
from .segments import SEGMENTS
from .wordclock import WORDCLOCK
from ..registry import register

register(BLOCKS)
register(DOTS)
register(DRUM)
register(FLAP)
register(NIXIE)
register(SEGMENTS)
register(WORDCLOCK)

__all__ = ['BLOCKS', 'DOTS', 'DRUM', 'FLAP', 'NIXIE', 'SEGMENTS', 'WORDCLOCK']
