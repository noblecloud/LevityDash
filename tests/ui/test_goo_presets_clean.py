"""The lab's goo presets carry their own lighting: no stacked bevel/shadow/emboss/deboss/extrude beside a goo."""
import pytest

from LevityDash.devtools.text_effect_lab import PRESETS, _default_row, _effect
from LevityDash.lib.ui import text_effect

LIGHTING = {'bevel', 'shadow', 'emboss', 'deboss', 'extrude'}


@pytest.mark.parametrize('name', sorted(PRESETS))
def test_goo_presets_have_no_stacked_lighting(name):
	styles = [row['style'] for row in PRESETS[name]['effects']]
	if 'goo' in styles:
		assert not LIGHTING & set(styles), f'{name}: a goo owns its lighting (tone, shade, dome, cast...)'


@pytest.mark.parametrize('name', sorted(PRESETS))
def test_preset_effects_parse(name):
	effects = [_effect({**_default_row(row['style']), **row}) for row in PRESETS[name]['effects']]
	parsed = text_effect.parseAll([effect.encode() for effect in effects]) if effects else ()
	assert len(parsed) == len(effects)
