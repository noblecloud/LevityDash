"""`type: retro` — the shared model for old-school displays (task 67).

- `item.py` — the `Retro` item: settings, data, states, painting.
- `model.py` — Qt-free rules: formatting, cells, overflow, layout, flaws.
- `glyphs.py` — glyph tables and the fallback chain, resources in `resources/retro/`.
- `atlas.py` — glyph pictures baked on the worker and cached by bytes.
- `flipbook.py` — change frames for a pair of glyphs, baked and cached by bytes.
- `ticker.py` — the one slow timer shared by moving retro items.
- `sound.py` — the `sound:` option (off by default; only the hook here).
- `kinds/` — the kinds; `blocks` is the reference kind, tasks 68-75 add the rest.

`item` is imported directly by the item loader (`retro.item import Retro`), not here, so importing
the model or a table does not build a Qt item.
"""
from __future__ import annotations

from .glyphs import GlyphTable, GlyphUse, RetroError, loadTable, resolveText

__all__ = ['GlyphTable', 'GlyphUse', 'RetroError', 'loadTable', 'resolveText']
