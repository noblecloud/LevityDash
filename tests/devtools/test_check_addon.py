"""`devtools/check_addon.py` on the template people copy, and on an add-on with mistakes in it."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
TEMPLATE = ROOT / 'templates/plugin/folder-watch'


def check(*args):
	proc = subprocess.run([sys.executable, str(ROOT / 'src/LevityDash/devtools/check_addon.py'), *map(str, args)], capture_output=True, text=True, timeout=90)
	return proc.returncode, proc.stdout + proc.stderr


def test_the_template_works_as_it_is(tmp_path):
	(tmp_path / 'one.txt').write_text('x')
	before = sorted(TEMPLATE.rglob('*'))
	code, said = check(TEMPLATE, '--seconds', 3, '--set', f'folder={tmp_path}')
	assert code == 0, said
	assert 'preset folder-watch/card' in said and 'one.txt' in said and 'Nothing to fix' in said
	assert [p for p in sorted(TEMPLATE.rglob('*')) if '__pycache__' not in p.parts] == [p for p in before if '__pycache__' not in p.parts], 'it works on a copy'


def test_mistakes_are_named(tmp_path):
	folder = tmp_path / 'power'
	folder.mkdir()
	(folder / 'plugin.toml').write_text('id = "power"\napi = 1\nentry = "p.py"\nkeys = ["power.*"]\n')
	(folder / 'p.py').write_text('from LevityDash.lib.plugins.api import Key, PollingPlugin\n'
		'class P(PollingPlugin):\n\tkeys = {"watts.now": Key("W")}\n\tdef fetch(self): return {"watts.now": "unavailable"}\n__plugin__ = P\n')
	code, said = check(folder, '--seconds', 1)
	assert code == 1 and 'watts.now is not in the manifest' in said and 'no key had a value' in said and "'unavailable' does not fit 'W'" in said
	(folder / 'plugin.toml').write_text('id = "other"\napi = 1\nentry = "p.py"\n')
	code, said = check(folder)
	assert code == 1 and 'rename the folder' in said or 'is called' in said, said
