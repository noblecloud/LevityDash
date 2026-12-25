"""Dev-only: set the environment before the first `LevityDash` import. Studio.

`import LevityDash` builds the `QApplication` and the config object. With no
override the config object reads, and creates files in, the real config
directory. `LEVITYDASH_CONFIG_DEBUG=1` makes every `LevityDash` directory a
throwaway temp directory. The studio sets it here and nothing else from the
dashboard flows: no seed, no scenario, no dashboard. The builder (the default) is the exception.

Import this module without importing the `LevityDash` package, and call
`prepare()` first.
"""
import os
import sys

from _seed import DEFAULT_SEED, parseFlag

DEFAULT_SCENARIO = 'hot-clear-day'


def _runsBuilder(argv) -> bool:
	"""True when `studio.py` was started as a program and not for the one-gauge or polar editor."""
	return os.path.basename(argv[0]) == 'studio.py'


def prepare(argv=None) -> None:
	"""Point every LevityDash directory at a temp dir. The Studio (the builder) also stages its dashboard.

	The builder draws on a real dashboard, so it seeds that temp dir from `devtools/design-seed` and turns on the
	Fixture plugin for `--scenario` (default `hot-clear-day`). The one-gauge editor (`--gauge`) and the polar
	panel (`--polar`) need neither.
	"""
	argv = sys.argv if argv is None else argv
	os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
	os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
	if _runsBuilder(argv):
		# The preview is a still: goo letters are made before the picture is taken, text changes at once, and no colon starts to orbit.
		os.environ.setdefault('LEVITY_ASYNC_GOO', '0')
		os.environ.setdefault('LEVITY_CHANGE_ANIMATION', '0')
		os.environ.setdefault('LEVITY_ORBIT_START_AFTER', '1e9')
		os.environ['LEVITYDASH_FIXTURE'] = parseFlag(argv, '--scenario') or ('live-week' if '--home' in argv else DEFAULT_SCENARIO)
		# Values arrive after the first (blank) dashboard settles, so every preview's displays find them already published.
		os.environ.setdefault('LEVITYDASH_FIXTURE_DELAY_MS', 'end')
		os.environ['LEVITYDASH_CONFIG_SEED'] = parseFlag(argv, '--seed') or str(DEFAULT_SEED)
