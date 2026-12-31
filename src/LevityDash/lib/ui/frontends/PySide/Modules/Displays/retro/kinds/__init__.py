"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from .crt import CRT
from .dots import DOTS
from .nixie import NIXIE
from .segments import SEGMENTS
from .wordclock import WORDCLOCK
from ..registry import register

register(BLOCKS)
register(CRT)
register(DOTS)
register(NIXIE)
register(SEGMENTS)
register(WORDCLOCK)

__all__ = ['BLOCKS', 'CRT', 'DOTS', 'NIXIE', 'SEGMENTS', 'WORDCLOCK']
