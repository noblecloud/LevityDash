"""The Lightning plugin's pure parts: file names, GLM files (made-up flashes in a made-up NetCDF), the bucket listing."""
import io

import numpy as np
import pytest

from LevityDash.lib.plugins.builtin import Lightning as L

h5py = pytest.importorskip('h5py')

HOME = (40.0, -100.0)   # made up


def glm(flashes):
	"""A tiny GLM-shaped HDF5 file in memory: `flashes` is [(lat, lon, offset s, energy J, area m2, quality)]."""
	buffer = io.BytesIO()
	with h5py.File(buffer, 'w') as f:
		f['product_time'] = np.float64(851667100.0)
		lat = f.create_dataset('flash_lat', data=np.array([x[0] for x in flashes], dtype='f4'))
		f.create_dataset('flash_lon', data=np.array([x[1] for x in flashes], dtype='f4'))
		t = f.create_dataset('flash_time_offset_of_first_event', data=np.array([round((x[2] + 5)/0.00038148) for x in flashes], dtype='i2'))
		t.attrs['scale_factor'], t.attrs['add_offset'] = np.array([0.00038148], 'f4'), np.array([-5.0], 'f4')
		e = f.create_dataset('flash_energy', data=np.array([round(x[3]/9.99996e-16) for x in flashes], dtype='i2'))
		e.attrs['scale_factor'], e.attrs['add_offset'], e.attrs['_FillValue'] = np.array([9.99996e-16], 'f4'), np.array([0.0], 'f4'), np.array([-1], 'i2')
		a = f.create_dataset('flash_area', data=np.array([round(x[4]/152601.86) for x in flashes], dtype='i2'))
		a.attrs['scale_factor'], a.attrs['add_offset'], a.attrs['_FillValue'] = np.array([152601.86], 'f4'), np.array([0.0], 'f4'), np.array([-1], 'i2')
		f.create_dataset('flash_quality_flag', data=np.array([x[5] for x in flashes], dtype='i2'))
	return buffer.getvalue()


def test_file_names_give_their_times():
	start, end = L.fileTimes('GLM-L2-LCFA/2026/361/18/OR_GLM-L2-LCFA_G19_s20263611811400_e20263611812000_c20263611812015.nc')
	assert end - start == pytest.approx(20, abs=0.1)
	assert L.fileTimes('something.txt') is None


def test_only_flashes_inside_the_radius_and_good_ones_come_back():
	data = glm([(40.1, -100.0, 0.0, 1e-13, 2e8, 0), (45.0, -100.0, 1.0, 1e-13, 2e8, 0), (40.2, -100.1, 2.0, 5e-14, 1e8, 3)])
	points = L.parseGlm(data, *HOME, radius=100)
	assert len(points) == 1 and points[0]['lat'] == pytest.approx(40.1, abs=1e-3)
	assert points[0]['time'] == pytest.approx(851667100.0 + L._J2000, abs=0.05)
	assert points[0]['extra']['area'] == pytest.approx(200.0, rel=0.05)
	assert len(L.parseGlm(data, *HOME, radius=100, good=False)) == 2


def test_a_file_with_no_flashes_gives_nothing():
	assert L.parseGlm(glm([(10.0, 10.0, 0, 1e-13, 1e8, 0)]), *HOME, radius=50) == []


def test_the_bucket_listing_is_read_with_pages():
	pages = iter([
		b'<R><Key>GLM-L2-LCFA/2026/361/18/a.nc</Key><NextContinuationToken>tok</NextContinuationToken></R>',
		b'<R><Key>GLM-L2-LCFA/2026/361/18/b.nc</Key></R>',
	])
	asked = []
	keys = L.listKeys('noaa-goes19', 'GLM-L2-LCFA/2026/361/18/', lambda url: asked.append(url) or next(pages))
	assert keys == ['GLM-L2-LCFA/2026/361/18/a.nc', 'GLM-L2-LCFA/2026/361/18/b.nc'] and 'continuation-token=tok' in asked[1]


def test_the_summary_keys():
	assert L.summary([], 100.0)['lightning.nearest.distance'] is None
	out = L.summary([(99.0, 12.34), (10.0, 40.0)], 100.0)
	assert out['lightning.count'] == 2 and out['lightning.nearest.distance'] == 12.3 and out['lightning.rate'] == 0.4
