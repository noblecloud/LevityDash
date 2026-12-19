"""Tests for the deployed launcher (devtools/supervisor.py).

Never spawns the real backend or frontend - both are slow and one wants a GUI
session. Uses tiny throwaway subprocesses, driven the way the rest of the suite
drives async scenarios: plain `asyncio.run(scenario())`, no pytest-asyncio.
"""
import asyncio
import sys

from aiohttp.test_utils import TestClient, TestServer

from LevityDash.devtools.supervisor import (
	BACKOFF_S, Child, SupervisorState, _make_status_app, readBackendConfig, waitForPort,
)

_TALKER = (
	"import sys, time, signal\n"
	"signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
	"print('hello from the child'); sys.stdout.flush()\n"
	"print('Traceback (most recent call last):'); sys.stdout.flush()\n"
	"time.sleep(600)\n"
)

_SLEEPER = (
	"import time, signal, sys\n"
	"signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
	"time.sleep(600)\n"
)


def _child(tmp_path, name='child'):
	script = tmp_path / 'sleeper.py'
	script.write_text(_SLEEPER)
	return Child(name, [sys.executable, str(script)], tmp_path)


def test_child_start_and_stop(tmp_path):
	child = _child(tmp_path)

	async def scenario():
		await child.start()
		assert child.is_alive
		assert child.pid is not None
		await child.stop(timeout=10)
		assert not child.is_alive
		assert child.pid is None

	asyncio.run(scenario())


def test_a_short_lived_child_backs_off_but_a_long_lived_one_does_not(tmp_path):
	# The crash-loop guard: a child that dies immediately must not be
	# restarted in a tight loop, but one that ran fine for a while and then
	# died should come back at once.
	child = _child(tmp_path)
	child.started_at = 0.0  # pretend it has been up a long time
	assert child.noteExit() == 0.0
	assert child.failures == 0

	import time as _time
	child.started_at = _time.monotonic()  # died immediately
	first = child.noteExit()
	second = child.noteExit()
	assert first == BACKOFF_S[0]
	assert second == BACKOFF_S[1]
	assert second > first


def test_wait_for_port_gives_up_on_a_closed_port():
	# Picking the frontend's start time off a port that never opens must not
	# hang the launcher forever.
	async def scenario():
		return await waitForPort('127.0.0.1', 9, timeout=0.5)

	assert asyncio.run(scenario()) is False


def test_wait_for_port_sees_a_listener():
	async def scenario():
		server = await asyncio.start_server(lambda r, w: None, '127.0.0.1', 0)
		port = server.sockets[0].getsockname()[1]
		try:
			return await waitForPort('127.0.0.1', port, timeout=5)
		finally:
			server.close()
			await server.wait_closed()

	assert asyncio.run(scenario()) is True


def test_health_is_down_until_every_child_is_up(tmp_path):
	# A dead frontend is a blank display, so /health must fail even though the
	# backend is fine - unlike backend_watch, where only the backend counts.
	state = SupervisorState()
	backend = _child(tmp_path, 'backend')
	frontend = _child(tmp_path, 'frontend')

	async def scenario():
		await backend.start()
		client = TestClient(TestServer(_make_status_app(state, [backend, frontend])))
		await client.start_server()
		try:
			resp = await client.get('/health')
			assert resp.status == 503
			assert (await resp.json())['down'] == ['frontend']

			await frontend.start()
			resp = await client.get('/health')
			assert resp.status == 200

			resp = await client.get('/status')
			payload = await resp.json()
			assert payload['children']['backend']['alive'] is True
			assert payload['children']['frontend']['alive'] is True
		finally:
			await client.close()
			await backend.stop()
			await frontend.stop()

	asyncio.run(scenario())


def test_backend_mode_env_overrides_the_config_file(monkeypatch):
	monkeypatch.setenv('LEVITYDASH_BACKEND_MODE', 'live')
	assert readBackendConfig()['mode'] == 'live'


def test_child_output_is_captured_to_a_file(tmp_path):
	"""A child's stdout must survive somewhere other than the terminal.

	Without this a dashboard that fails to build is invisible: the app's own
	log records a clean startup while the traceback goes only to whatever
	terminal the supervisor was launched from. That is the reason
	docs/tasks/dashboard-wont-load.md sat open - "the traceback never reached
	a log file".
	"""
	script = tmp_path / 'talker.py'
	script.write_text(_TALKER)
	logs = tmp_path / 'logs'
	child = Child('frontend', [sys.executable, str(script)], tmp_path, logDir=logs)

	async def scenario():
		await child.start()
		for _ in range(100):                      # let the pump drain
			await asyncio.sleep(0.05)
			if child.logPath.exists() and 'hello from the child' in child.logPath.read_text():
				break
		await child.stop()

	asyncio.run(scenario())
	assert child.logPath == logs / 'frontend.out'
	text = child.logPath.read_text()
	assert 'hello from the child' in text
	assert 'Traceback (most recent call last):' in text, (
		'a traceback on the child\'s stdout must reach the file'
	)


def test_capture_can_be_turned_off(tmp_path):
	child = Child('frontend', [sys.executable, '-c', 'pass'], tmp_path)
	assert child.logPath is None


def test_a_log_rolls_over_at_its_size_and_keeps_a_few(tmp_path):
	from LevityDash.devtools.supervisor import RotatingLog
	path = tmp_path / 'backend.out'
	log = RotatingLog(path, maxBytes=100, backups=2)
	log.open()
	for n in range(40):
		log.write(f'line {n:02d} {"x" * 10}\n')
	log.close()
	names = sorted(p.name for p in tmp_path.iterdir())
	assert names == ['backend.out', 'backend.out.1', 'backend.out.2'], 'the oldest is dropped, not kept'
	assert path.stat().st_size < 200
	assert 'line 39' in path.read_text(), 'the newest lines are in the live file'


def test_a_file_left_over_the_limit_by_an_older_supervisor_is_rolled_on_open(tmp_path):
	from LevityDash.devtools.supervisor import RotatingLog
	path = tmp_path / 'backend.out'
	path.write_text('old\n' * 100)
	log = RotatingLog(path, maxBytes=100, backups=3)
	log.open()
	log.write('fresh\n')
	log.close()
	assert path.read_text() == 'fresh\n'
	assert (tmp_path / 'backend.out.1').read_text().startswith('old')


def test_a_limit_of_zero_never_rolls(tmp_path):
	from LevityDash.devtools.supervisor import RotatingLog
	log = RotatingLog(tmp_path / 'x.out', maxBytes=0)
	log.open()
	for _ in range(50):
		log.write('y' * 100 + '\n')
	log.close()
	assert [p.name for p in tmp_path.iterdir()] == ['x.out']


def test_start_reaps_a_group_left_behind_by_a_dead_parent(tmp_path):
	"""A crashed main window can leave its second window running: a restart must not open a duplicate."""
	import os
	import signal
	import time

	if not hasattr(os, 'killpg'):
		return
	pidfile = tmp_path / 'orphan.pid'
	script = tmp_path / 'parent.py'
	script.write_text(
		"import os, subprocess, sys\n"
		f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
		f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
		"os._exit(1)\n"
	)
	child = Child('child', [sys.executable, str(script)], tmp_path)

	async def scenario():
		await child.start()
		for _ in range(100):
			if pidfile.exists() and pidfile.read_text():
				break
			await asyncio.sleep(0.05)
		orphan = int(pidfile.read_text())
		os.kill(orphan, 0)  # the grandchild outlived its parent
		await child.start()  # the restart
		for _ in range(100):
			try:
				os.kill(orphan, 0)
			except ProcessLookupError:
				break
			await asyncio.sleep(0.05)
		else:
			os.kill(orphan, signal.SIGKILL)
			raise AssertionError('the orphaned window was not reaped')
		await child.stop(timeout=10)

	asyncio.run(scenario())


# -- the sky service ------------------------------------------------------------------------------------------------------


def _runner(monkeypatch, tmp_path, **env):
	from LevityDash.devtools.supervisor import Runner, _build_arg_parser
	for name in ('LEVITY_CLOUDS', 'LEVITY_CLOUD_GPU', 'LEVITY_CLOUD_GPU_HOST', 'LEVITY_CLOUD_GPU_BACKEND', 'LEVITY_CLOUD_DRAW'):
		monkeypatch.delenv(name, raising=False)
	for name, value in env.items():
		monkeypatch.setenv(name, value)
	monkeypatch.setattr('LevityDash.devtools.supervisor.readSkyConfig', lambda configDir=None, _real=__import__('LevityDash.devtools.supervisor', fromlist=['x']).readSkyConfig: _real(tmp_path))
	args = _build_arg_parser().parse_args(['--no-history', '--log-dir', str(tmp_path / 'logs')])

	async def make():
		return Runner(args, {'mode': 'live', 'host': '127.0.0.1', 'port': '1'})

	return asyncio.run(make())


def test_the_sky_service_is_a_child_only_with_clouds_cloud_gpu_and_the_service_host(monkeypatch, tmp_path):
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	runner = _runner(monkeypatch, tmp_path)
	assert runner.skyChild is not None and runner.skyChild in runner.children
	assert runner.skyChild.argv[1] == '-P' and runner.skyChild.argv[2].endswith('skyservice.py') and runner.skyChild.argv[-1] == 'rhi'
	assert runner.frontendChild.env['LEVITY_SKY_SERVICE_SUPERVISED'] == '1', 'the frontend waits for it instead of starting one'
	assert runner.skyChild.logPath.name == 'sky.out'
	for text in ('[Sky]\nclouds = true\n', '[Sky]\ncloud-gpu = true\n', '[Sky]\nclouds = true\ncloud-gpu = true\ncloud-gpu-host = "thread"\n',
	             '[Sky]\nclouds = true\ncloud-gpu = true\ncloud-draw = false\n', ''):
		(tmp_path / 'config.toml').write_text(text)
		runner = _runner(monkeypatch, tmp_path)
		assert runner.skyChild is None, text
		assert 'LEVITY_SKY_SERVICE_SUPERVISED' not in runner.frontendChild.env


def test_the_environment_outranks_the_config_for_the_sky_service(monkeypatch, tmp_path):
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	assert _runner(monkeypatch, tmp_path, LEVITY_CLOUD_GPU_HOST='thread').skyChild is None
	(tmp_path / 'config.toml').write_text('')
	runner = _runner(monkeypatch, tmp_path, LEVITY_CLOUDS='1', LEVITY_CLOUD_GPU='1', LEVITY_CLOUD_GPU_BACKEND='gl')
	assert runner.skyChild is not None and runner.skyChild.argv[-1] == 'gl'


def test_only_the_services_own_file_leaves_the_frontend_alone(monkeypatch, tmp_path):
	from LevityDash.devtools.supervisor import SKY_DIR, SKY_SERVICE_ONLY
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	runner = _runner(monkeypatch, tmp_path)
	change = lambda *paths: {(2, str(p)) for p in paths}
	assert runner.skyChange(change(SKY_SERVICE_ONLY[0])) == 'only'
	assert runner.skyChange(change(SKY_DIR / 'canvas' / 'skythread.py')) == 'shared', 'the frontend runs it too: both restart'
	assert runner.skyChange(change(SKY_DIR / 'canvas' / 'shaders' / 'clouds.frag')) == 'shared'
	assert runner.skyChange(change(SKY_DIR / 'app.py')) == 'none', 'an app change does not touch the service'
	assert runner.skyChange(change(SKY_SERVICE_ONLY[0], SKY_DIR / 'app.py')) == 'only'  # the watch loop then also sees a non-service file and restarts the rest


def test_the_sky_service_shows_in_status_and_is_stopped_last(monkeypatch, tmp_path):
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	runner = _runner(monkeypatch, tmp_path)
	runner.skyChild.argv = [sys.executable, '-c', 'import time; time.sleep(60)']
	order = []

	async def scenario():
		await runner.skyChild.start()
		for child in (runner.frontendChild,):
			async def stop(timeout=10.0, name=child.name):
				order.append(name)
			child.stop = stop
		original = runner.skyChild.stop

		async def skyStop(timeout=10.0):
			order.append('sky')
			await original(timeout)
		runner.skyChild.stop = skyStop
		async with TestClient(TestServer(_make_status_app(SupervisorState(), runner.children))) as client:
			payload = await (await client.get('/status')).json()
		assert payload['children']['sky']['alive'] and payload['children']['sky']['pid']
		await runner.stopAll()

	asyncio.run(scenario())
	assert order[-1] == 'sky' and order[0] == 'frontend'


def _fake(runner):
	runner.skyChild.argv = [sys.executable, '-c', 'import time; time.sleep(60)']  # a service that never listens
	runner.frontendChild.argv = [sys.executable, '-c', 'import time; time.sleep(60)']
	runner.frontendChild.logPath = runner.skyChild.logPath = None


def test_the_frontend_starts_although_the_sky_service_never_listens(monkeypatch, tmp_path):
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	runner = _runner(monkeypatch, tmp_path)
	_fake(runner)

	async def scenario():
		try:
			await runner.startAll()
			assert runner.skyChild.is_alive and runner.frontendChild.is_alive, 'both are up; nothing waited for the sky socket'
		finally:
			await runner.stopAll()

	asyncio.run(scenario())


def test_the_frontend_starts_although_the_sky_service_start_hangs_or_fails(monkeypatch, tmp_path):
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	for how in ('hang', 'raise'):
		runner = _runner(monkeypatch, tmp_path)
		_fake(runner)
		runner.SKY_START_TIMEOUT = 0.3

		async def broken():
			if how == 'hang':
				await asyncio.sleep(3600)
			raise OSError('no such python')

		runner.skyChild.start = broken

		async def scenario():
			try:
				await asyncio.wait_for(runner.startAll(), timeout=15)
				assert runner.frontendChild.is_alive, how
			finally:
				await runner.stopAll()

		asyncio.run(scenario())


def test_the_sky_child_is_the_rust_service_only_when_asked_and_present(monkeypatch, tmp_path):
	from LevityDash.devtools import supervisor
	monkeypatch.delenv('LEVITY_SKY_BACKEND', raising=False)
	assert supervisor.skyServiceCommand('rhi')[1:3] == ['-P', str(supervisor.SKY_SERVICE_ONLY[0])]
	binary = tmp_path / 'skyserve'
	monkeypatch.setenv('LEVITY_SKY_BACKEND', 'wgpu')
	monkeypatch.setenv('LEVITY_SKYRENDER_BIN', str(binary))
	assert supervisor.skyServiceCommand('rhi')[1] == '-P'  # no binary: the Python service, not a sky-less board
	binary.write_text('')
	assert supervisor.skyServiceCommand('rhi') == [str(binary)]


def test_read_sky_config_carries_the_engine_settings(tmp_path, monkeypatch):
	from LevityDash.devtools import supervisor
	for name in ('LEVITY_SKY_ENGINE', 'LEVITY_SKY_BACKEND', 'LEVITY_SKYRENDER_REPROJECT', 'LEVITY_SKYRENDER_NICE', 'LEVITY_SKYRENDER_CHUNKS', 'LEVITY_SKYRENDER_YIELD_RATIO', 'LEVITY_SKYRENDER_YIELD_MS', 'LEVITY_CLOUD_QUALITY', 'LEVITY_CLOUDS', 'LEVITY_CLOUD_GPU'):
		monkeypatch.delenv(name, raising=False)
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\nsky-engine = "wgpu"\nengine-reproject = 4\nengine-nice = 8\nengine-chunks = 8\nengine-yield-ratio = 1.0\nengine-yield-ms = 1\nengine-log = true\ncloud-quality = "medium"\n')
	sky = supervisor.readSkyConfig(tmp_path)
	assert sky['wanted'] and sky['engine'] == 'wgpu'
	assert sky['env'] == {'LEVITY_SKYRENDER_REPROJECT': '4', 'LEVITY_SKYRENDER_NICE': '8', 'LEVITY_SKYRENDER_CHUNKS': '8', 'LEVITY_SKYRENDER_YIELD_RATIO': '1.0', 'LEVITY_SKYRENDER_YIELD_MS': '1.0', 'LEVITY_SKYRENDER_LOG': '1', 'LEVITY_CLOUD_QUALITY': 'medium'}
	# the environment outranks the file, and a variable that is set is not written over
	monkeypatch.setenv('LEVITY_SKYRENDER_NICE', '0')
	monkeypatch.setenv('LEVITY_SKY_ENGINE', 'python')
	sky = supervisor.readSkyConfig(tmp_path)
	assert sky['engine'] == 'python' and 'LEVITY_SKYRENDER_NICE' not in sky['env'] and sky['options']['engine-nice'] == 0


def test_read_sky_config_without_engine_settings_changes_nothing(tmp_path, monkeypatch):
	from LevityDash.devtools import supervisor
	for name in ('LEVITY_SKY_ENGINE', 'LEVITY_SKY_BACKEND'):
		monkeypatch.delenv(name, raising=False)
	(tmp_path / 'config.toml').write_text('[Sky]\nclouds = true\ncloud-gpu = true\n')
	sky = supervisor.readSkyConfig(tmp_path)
	assert sky['engine'] == 'python' and sky['env'] == {}
	assert supervisor.skyServiceCommand('rhi', sky['engine'])[1] == '-P'


def test_sky_child_command_follows_the_configured_engine(tmp_path, monkeypatch):
	from LevityDash.devtools import supervisor
	binary = tmp_path / 'skyserve'
	binary.write_text('')
	monkeypatch.setenv('LEVITY_SKYRENDER_BIN', str(binary))
	monkeypatch.delenv('LEVITY_SKY_BACKEND', raising=False)
	assert supervisor.skyServiceCommand('rhi', 'wgpu') == [str(binary)]
	assert supervisor.skyServiceCommand('rhi', 'python')[1] == '-P'
	binary.unlink()
	assert supervisor.skyServiceCommand('rhi', 'wgpu')[1] == '-P', 'no binary: the Python service, never a board without a sky'
