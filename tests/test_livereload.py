"""The Qt-free half of live reload: the item table, the diff, the checkpoint sidecar and the stable read."""
import yaml

from LevityDash.lib import livereload

DASH = yaml.safe_load("""
items:
  - type: group
    name: header
    geometry: {x: 0%, y: 0%, width: 100%, height: 20%}
    items:
      - {key: environment.temperature.temperature, geometry: {x: 0%, y: 0%, width: 50%, height: 100%}}
      - {key: environment.temperature.temperature, geometry: {x: 50%, y: 0%, width: 50%, height: 100%}}
  - type: clock
    format: "%H:%M"
""")


def test_index_names_every_item_and_numbers_repeats():
	rows = {r['id']: r for r in livereload.index(DASH)}
	assert 'header' in rows and rows['header']['named']
	kids = [i for i in rows if 'environment.temperature.temperature' in i]
	assert len(kids) == 2 and kids[1].endswith('#2')
	assert rows['clock:%H:%M']['path'] == '1'


def test_diff_follows_names_not_positions():
	new = yaml.safe_load(yaml.dump(DASH))
	new['items'].reverse()                       # reordered: moved, not changed
	change = livereload.diff(livereload.index(DASH), livereload.index(new))
	assert 'header' in change.moved and not change.changed and not change.removed
	new['items'][1]['geometry']['height'] = '30%'  # edited
	new['items'].append({'type': 'moon'})
	change = livereload.diff(livereload.index(DASH), livereload.index(new))
	assert change.changed == ['header'] and change.added == ['moon']
	assert 'changed' in livereload.describe(change)


def test_a_root_list_is_a_dashboard_too():
	assert [r['id'] for r in livereload.index([{'type': 'moon'}])] == ['moon']


def test_checkpoint_round_trip_and_bad_file(tmp_path):
	store = livereload.CheckpointStore(tmp_path / 'compiled')
	source = tmp_path / 'default.levity'
	assert store.load(source) is None
	store.save(source, 'items: []\n', {'items': []})
	got = store.load(source)
	assert got.text == 'items: []\n' and got.digest == livereload.textHash('items: []\n')
	store._file(source).write_text('{not json')
	assert store.load(source) is None
	store.save(source, 'a', [])
	store.forget(source)
	assert store.load(source) is None


def test_readStable_reads_a_settled_file_and_none_for_a_missing_one(tmp_path):
	file = tmp_path / 'a.levity'
	file.write_text('items: []\n')
	assert livereload.readStable(file, settle=0.01) == 'items: []\n'
	assert livereload.readStable(tmp_path / 'nope', settle=0.01) is None
