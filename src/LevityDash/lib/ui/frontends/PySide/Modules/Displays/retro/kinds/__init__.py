"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from .dekatron import DEKATRON
from .dots import DOTS
from .edge_lit import EDGE_LIT
from .eye import EYE
from .nixie import NIXIE
from .segments import SEGMENTS
from .wordclock import WORDCLOCK
from ..registry import register

register(BLOCKS)
register(DEKATRON)
register(DOTS)
register(EDGE_LIT)
register(EYE)
register(NIXIE)
register(SEGMENTS)
register(WORDCLOCK)

__all__ = ['BLOCKS', 'DEKATRON', 'DOTS', 'EDGE_LIT', 'EYE', 'NIXIE', 'SEGMENTS', 'WORDCLOCK']
