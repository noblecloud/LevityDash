"""Every built-in retro kind imports its module, which registers it."""
from __future__ import annotations

from .blocks import BLOCKS
from ..registry import register

register(BLOCKS)

__all__ = ['BLOCKS']
