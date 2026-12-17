"""One SIGTERM ends a real frontend (the supervisor sends exactly one). Until 12-12 SIGTERM went through the Ctrl+C handler, whose
first call only printed "Press Ctrl+C again", so `kill -TERM` did nothing and the process needed -KILL (found on lev with the cloud
sky on). Runs `python -m LevityDash` on a throwaway config under whatever window system the tests have (skips without one)."""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _seed(dest: Path) -> Path:
	shutil.copytree(ROOT / 'src/LevityDash/devtools/soak/seed', dest)
	for plugin in (dest / 'plugins').glob('*.toml'):
		plugin.write_text('[plugin]\nenabled = false\n')
	text = (dest / 'config.toml').read_text().replace('mode = "remote"', 'mode = "live"').replace('width = "8.56in"\nheight = "5.35in"', 'width = "800"\nheight = "480"')
	(dest / 'config.toml').write_text(text + '\n[Sky]\nclouds = true\ncloud-gpu = true\ncloud-gpu-delay = 0\nclouds-fps = 1\n')
	(dest / 'saves' / 'dashboards').mkdir(parents=True)
	shutil.copy(ROOT / 'src/LevityDash/resources/example-config/templates/dashboards/Empty.levity', dest / 'saves' / 'dashboards' / 'default.levity')
	return dest


@pytest.mark.skipif(not os.environ.get('DISPLAY'), reason='needs a window system (xvfb)')
@pytest.mark.parametrize('clouds', [True, False])
def test_one_sigterm_ends_the_frontend(tmp_path, clouds):
	seed = _seed(tmp_path / 'seed')
	service = tmp_path / 'sky'
	env = dict(os.environ, QT_QPA_PLATFORM='xcb', PYTHONPATH=str(ROOT / 'src'), LEVITYDASH_CONFIG_DEBUG='1', LEVITYDASH_CONFIG_SEED=str(seed),
	           LEVITYDASH_BACKEND_MODE='live', LEVITY_SKY_SERVICE_DIR=str(service), LEVITY_SKY_SERVICE_IDLE='15', PYTHONUNBUFFERED='1',
	           LEVITY_CLOUDS='1' if clouds else '0', LEVITY_CLOUD_GPU='1' if clouds else '0', LEVITY_LOG_PLAIN='1')
	log = tmp_path / 'frontend.log'
	with open(log, 'wb') as out:
		process = subprocess.Popen([sys.executable, '-m', 'LevityDash'], env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=tmp_path)
		try:
			deadline = time.monotonic() + 90
			marker = 'cloud sky first frame' if clouds else 'Starting LevityDash'
			while time.monotonic() < deadline and process.poll() is None and marker not in log.read_text(errors='replace'):
				time.sleep(0.5)
			if process.poll() is not None:
				pytest.skip('the frontend did not start here:\n' + log.read_text(errors='replace')[-800:])
			time.sleep(2.0)
			sent = time.monotonic()
			process.send_signal(signal.SIGTERM)
			try:
				process.wait(8)
			except subprocess.TimeoutExpired:
				pytest.fail('one SIGTERM did not end the frontend\n' + log.read_text(errors='replace')[-1500:])
			assert time.monotonic() - sent < 6.0
		finally:
			if process.poll() is None:
				process.kill()
			# the sky service the frontend started leaves by itself after LEVITY_SKY_SERVICE_IDLE seconds
