#!/usr/bin/env python
"""Dev-only: the live home board drawn by the old board and by Quick, side by side, in each state it shows.

    python src/LevityDash/devtools/compare_live.py OUT_DIR [--timeout 900] [--restore-cmd CMD] [--front-cmd CMD] [--only live-rain]

It runs `conformance.py --frontends qpainter,quick` over `docs/design-references/conformance/live-manifest.yaml` (the board file
`devtools/design-seed/saves/dashboards/default.levity` and the `live-week` scenario, each state at its frozen time) and writes
`<state>-qpainter.png`, `<state>-quick.png`, `<state>-quick-side.png`, `<state>-quick-diff.png` and `report.md` into OUT_DIR.

Made for a machine whose live board must not stay down: the whole run has a time limit (`--timeout`, the children are killed at it), and
whatever happens (a failed step, the limit, Ctrl+C) it ends by checking the live board's supervisor (`--health-url`, default
http://127.0.0.1:8668/health); when that is not 200 it runs `--restore-cmd` (the command that starts the board the way the display
normally starts it; there is no default, it is the display's own), waits for the health check, and then runs `--front-cmd` (whatever
brings the board's window to the front). Exit status 1 when the live board is not healthy at the end.

⚠️ Each frontend opens a real window while it draws (on macOS that is on the screen; the Linux container uses xvfb). Run it when
nobody is looking at the board, or on a machine that is not the display.
"""
import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE.parent.parent.parent / 'docs' / 'design-references' / 'conformance' / 'live-manifest.yaml'


def healthy(url: str) -> bool:
	try:
		with urllib.request.urlopen(url, timeout=3) as response:
			return response.status == 200
	except Exception:  # noqa: BLE001 - anything but a 200 is not healthy
		return False


def main() -> int:
	ap = argparse.ArgumentParser()
	ap.add_argument('out')
	ap.add_argument('--timeout', type=int, default=900, help='seconds for the whole run')
	ap.add_argument('--only', help='state names separated by commas, e.g. live-rain')
	ap.add_argument('--scale', default='1')
	ap.add_argument('--restore-cmd', dest='restore')
	ap.add_argument('--front-cmd', dest='front')
	ap.add_argument('--health-url', dest='health', default='http://127.0.0.1:8668/health')
	ap.add_argument('--no-check', action='store_true', help='skip the live-board check (a machine that is not the display)')
	a = ap.parse_args()
	cmd = [sys.executable, str(HERE / 'conformance.py'), a.out, '--frontends', 'qpainter,quick', '--manifest', str(MANIFEST), '--jobs', '1',
		'--scale', a.scale, '--max-mean', '1000', '--timeout', str(min(a.timeout, 300))]
	if a.only:
		cmd += ['--only', a.only]
	code = 1
	child = None
	try:
		child = subprocess.Popen(cmd)
		code = child.wait(timeout=a.timeout)
	except subprocess.TimeoutExpired:
		print(f'compare_live: time limit {a.timeout} s reached, stopping', flush=True)
	except KeyboardInterrupt:
		print('compare_live: interrupted', flush=True)
	finally:
		if child is not None and child.poll() is None:
			child.terminate()
			try:
				child.wait(timeout=10)
			except subprocess.TimeoutExpired:
				child.kill()
		if not a.no_check:
			if not healthy(a.health):
				print('compare_live: the live board is not healthy, restoring it', flush=True)
				if a.restore:
					subprocess.Popen(a.restore, shell=True)
					for _ in range(60):
						if healthy(a.health):
							break
						time.sleep(2)
			if healthy(a.health):
				if a.front:
					subprocess.run(a.front, shell=True, timeout=30)
				print('compare_live: the live board is up', flush=True)
			else:
				print('compare_live: THE LIVE BOARD IS NOT UP', flush=True)
				code = 1
	return code


if __name__ == '__main__':
	sys.exit(main())
