"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from .crt import CRT
from .dekatron import DEKATRON
from .dots import DOTS
from .drum import DRUM
from .edge_lit import EDGE_LIT
from .eye import EYE
from .flap import FLAP
from .nixie import NIXIE
from .segments import SEGMENTS
from .wordclock import WORDCLOCK
from ..registry import register

register(BLOCKS)
register(CRT)
register(DEKATRON)
register(DOTS)
register(DRUM)
register(EDGE_LIT)
register(EYE)
register(FLAP)
register(NIXIE)
register(SEGMENTS)
register(WORDCLOCK)

__all__ = ['BLOCKS', 'CRT', 'DEKATRON', 'DOTS', 'DRUM', 'EDGE_LIT', 'EYE', 'FLAP', 'NIXIE', 'SEGMENTS', 'WORDCLOCK']
