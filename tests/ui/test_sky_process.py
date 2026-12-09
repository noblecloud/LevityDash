"""The sky process's wire format: a request goes in, a picture of the asked size comes back (offscreen GL needed)."""
import io
import os
import pathlib
import sys

import pytest

SKYPROC = pathlib.Path(__file__).parents[2] / 'src/LevityDash/lib/ui/frontends/PySide/canvas/skyproc.py'


def _load():
	import importlib.util
	spec = importlib.util.spec_from_file_location('skyproc_under_test', SKYPROC)
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


def test_frames_round_trip():
	skyproc = _load()
	buffer = io.BytesIO()
	skyproc._send(buffer, {'w': 4, 'h': 2}, b'\x01' * 32)
	skyproc._send(buffer, {'ok': True})
	buffer.seek(0)
	header, payload = skyproc._recv(buffer)
	assert (header['w'], header['h'], header['n'], payload) == (4, 2, 32, b'\x01' * 32)
	header, payload = skyproc._recv(buffer)
	assert header['ok'] and payload == b''
	with pytest.raises(EOFError):
		skyproc._recv(buffer)


def test_the_child_imports_nothing_from_levitydash():
	text = SKYPROC.read_text()
	assert 'from LevityDash' not in text and 'import LevityDash' not in text
