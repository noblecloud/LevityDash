"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from .nixie import NIXIE
from .segments import SEGMENTS
from ..registry import register

register(BLOCKS)
register(NIXIE)
register(SEGMENTS)

__all__ = ['BLOCKS', 'NIXIE', 'SEGMENTS']
