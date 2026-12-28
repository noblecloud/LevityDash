import importlib
import json
import threading


def _load(monkeypatch, tmp_path, every='1000'):
	monkeypatch.setenv('LEVITY_QUICK_SYNC_LOG', str(tmp_path / 's.jsonl'))
	monkeypatch.setenv('LEVITY_QUICK_SYNC_EVERY', every)
	import LevityDash.lib.ui.frontends.PySide.canvas.syncstats as m
	return importlib.reload(m)


def test_lines_carry_the_process_id(monkeypatch, tmp_path):
	import os
	m = _load(monkeypatch, tmp_path)
	m.note('a', 'x', 5)
	m.flush()
	line = json.loads((tmp_path / 's.jsonl').read_text().splitlines()[0])
	assert line['pid'] == os.getpid() and 'who' in line and line['a']['total'] == 1 and line['a']['weight'] == 5


def test_threads_can_note_while_another_flushes(monkeypatch, tmp_path):
	m = _load(monkeypatch, tmp_path, every='0')   # every note flushes
	errors = []

	def work(n):
		try:
			for i in range(3000):
				m.note(f'k{n}', f'key{i % 50}', 1)
		except Exception as e:   # noqa: BLE001
			errors.append(e)
	threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
	[t.start() for t in threads]
	[t.join() for t in threads]
	assert not errors


def test_an_unwritable_log_never_raises(monkeypatch, tmp_path):
	m = _load(monkeypatch, tmp_path, every='0')
	monkeypatch.setattr(m, 'PATH', str(tmp_path / 'no' / 'such' / 'dir' / 'f'))
	m.note('a', 'b')
	m.flush()


def test_off_without_the_variable(monkeypatch):
	monkeypatch.delenv('LEVITY_QUICK_SYNC_LOG', raising=False)
	import LevityDash.lib.ui.frontends.PySide.canvas.syncstats as m
	m = importlib.reload(m)
	assert m.ON is False
	m.note('a', 'b')
