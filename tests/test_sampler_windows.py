from LevityDash.lib.ui.frontends.PySide import sampler


def test_the_primary_window_samples_to_the_path_given():
	assert sampler.pathFor('/p/lev', child=False, windowId=None, children=False) == '/p/lev'
	assert sampler.pathFor('/p/lev', child=False, windowId='x', children=True) == '/p/lev'


def test_a_child_window_does_not_sample_unless_asked():
	assert sampler.pathFor('/p/lev', child=True, windowId='map', children=False) is None


def test_a_child_window_with_the_switch_writes_its_own_files():
	assert sampler.pathFor('/p/lev', child=True, windowId='map', children=True) == '/p/lev-map'
	assert sampler.pathFor('/p/lev', child=True, windowId=None, children=True) == '/p/lev-child'


def test_install_follows_the_process_arguments(monkeypatch, tmp_path):
	from LevityDash.lib.ui.frontends import PySide
	from LevityDash.lib.ui.frontends.PySide import control
	monkeypatch.setenv('LEVITY_SAMPLE', str(tmp_path / 'lev'))
	monkeypatch.setenv('LEVITY_SAMPLE_DELAY', '3600')
	monkeypatch.delenv('LEVITY_SAMPLE_CHILDREN', raising=False)
	monkeypatch.setattr(PySide, 'isNewInstance', lambda: True)
	monkeypatch.setattr(control, 'socketId', lambda: 'map')
	assert sampler.install() is None   # a child: no sampler
	monkeypatch.setenv('LEVITY_SAMPLE_CHILDREN', '1')
	child = sampler.install()
	assert child is not None and str(child.basePath).endswith('lev-map')
	monkeypatch.setattr(PySide, 'isNewInstance', lambda: False)
	monkeypatch.delenv('LEVITY_SAMPLE_CHILDREN')
	primary = sampler.install()
	assert primary is not None and str(primary.basePath).endswith('/lev')
