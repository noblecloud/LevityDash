"""Merging nearby liquid glass panes in the GPU playground: CPU grouping and the smooth-min group shader.

The pure helpers are tested without a GL context; the shader checks read the source text (the real GL compile and
render is the playground's `--shot` check).
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip('PySide6')
sys.path.insert(0, str(Path(__file__).parent.parent / 'src' / 'LevityDash' / 'devtools'))
import glass_gpu  # noqa: E402

from LevityDash.lib.ui import glass  # noqa: E402


class Rect:
	def __init__(self, x, y, w, h):
		self._x, self._y, self._w, self._h = x, y, w, h

	def x(self):
		return self._x

	def y(self):
		return self._y

	def width(self):
		return self._w

	def height(self):
		return self._h


class Card:
	"""What the planner reads on a GPU card: geometry, style, radius/squircle, and a `gl` marker (CPU cards have `face`)."""

	def __init__(self, rect, style=None, squircle=True, radius=40.0, gpu=True, face=None):
		self._rect = Rect(*rect)
		self.style = style if style is not None else glass.decode({'style': 'liquid', 'look': 'apple'})
		self.squircle = squircle
		self.radius = radius
		if gpu:
			self.gl = object()
		if face is not None:
			self.face = face

	def geometry(self):
		return self._rect


def test_merge_k_follows_the_measured_spacing_curve():
	# k = min(M, M^2 / (2 (M - g))): M/2 at contact, M at the bridge threshold g = M/2, 0 at M.
	M = 100.0
	assert glass_gpu.mergeK(M, 0.0) == pytest.approx(50.0)
	assert glass_gpu.mergeK(M, 20.0) == pytest.approx(62.5)
	assert glass_gpu.mergeK(M, 40.0) == pytest.approx(83.333, rel=1e-3)
	assert glass_gpu.mergeK(M, 50.0) == pytest.approx(100.0)
	assert glass_gpu.mergeK(M, 80.0) == pytest.approx(100.0)  # capped through M/2 .. M
	assert glass_gpu.mergeK(M, 99.9) == pytest.approx(100.0)
	assert glass_gpu.mergeK(M, 100.0) == 0.0
	assert glass_gpu.mergeK(0.0, 0.0) == 0.0


def test_grouping_is_a_chebyshev_window_and_connected_components():
	M = 100.0
	# Both axis gaps under M link, even when the Euclidean rect gap is over M (90, 90 -> 127).
	rects = [(0, 0, 100, 100), (190, 190, 100, 100)]
	assert glass_gpu.mergeGroups(rects, M) == [[0, 1]]
	# One axis over M does not link, even with the other axis at zero.
	assert glass_gpu.mergeGroups([(0, 0, 100, 100), (0, 210, 100, 100)], M) == [[0], [1]]
	# Connected components: A-B is 20 apart, B-C 120 apart -> AB together, C alone.
	three = [(0, 0, 100, 100), (120, 0, 100, 100), (340, 0, 100, 100)]
	assert glass_gpu.mergeGroups(three, M) == [[0, 1], [2]]
	# Panes that overlap or touch have a gap of 0.
	assert glass_gpu.mergeGroups([(0, 0, 100, 100), (50, 20, 100, 100)], 80.0) == [[0, 1]]
	# 0 merge distance turns merging off in effect.
	assert glass_gpu.mergeGroups([(0, 0, 100, 100), (100, 0, 100, 100)], 0.0) == [[0], [1]]


def test_merge_links_hysteresis_and_k_across_the_leave_band():
	M = 80.0
	near = [(0, 0, 100, 80), (179, 0, 100, 80)]      # gap 79: joins
	leaving = [(0, 0, 100, 80), (181, 0, 100, 80)]   # gap 81: inside the 5% leave band
	apart = [(0, 0, 100, 80), (186, 0, 100, 80)]     # gap 86: leaves
	groups, links = glass_gpu.mergeLinks(near, M, keys=['a', 'b'])
	assert groups == [[0, 1]] and links == {('a', 'b')}
	groups, links = glass_gpu.mergeLinks(leaving, M, keys=['a', 'b'], previous=links)
	assert groups == [[0, 1]] and links == {('a', 'b')}
	assert glass_gpu.mergePairs(leaving, [0, 1], M, sticky=links, keys=['a', 'b']) == {(0, 1): pytest.approx(M)}
	assert glass_gpu.mergePairs(leaving, [0, 1], M, keys=['a', 'b']) == {}
	apart_groups, apart_links = glass_gpu.mergeLinks(apart, M, keys=['a', 'b'], previous=links)
	assert apart_groups == [[0], [1]] and apart_links == set()
	# after leaving, a pair in the band does not rejoin until it is back under M
	again, held = glass_gpu.mergeLinks(leaving, M, keys=['a', 'b'], previous=set())
	assert again == [[0], [1]] and held == set()


def test_only_liquid_gpu_cards_of_one_style_merge():
	liquid = glass.decode({'style': 'liquid', 'look': 'apple'})
	frost = glass.decode('frost')
	teal = glass.decode({'style': 'liquid', 'look': 'apple', 'tint': (.18, .55, .66), 'tint-amount': .3})
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), liquid)) == liquid.key()
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), frost)) is None
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), liquid, gpu=False)) is None       # no `gl`: a CPU card
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), liquid, face=object())) is None   # a face-drawn card
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), liquid), merge=False) is None
	assert glass_gpu.mergeKey(Card((0, 0, 260, 200), teal)) != liquid.key()


def test_plan_groups_consecutive_matching_cards_and_keeps_stacking_order():
	liquid = glass.decode({'style': 'liquid', 'look': 'apple'})
	frost = glass.decode('frost')
	a = Card((10, 10, 100, 80), liquid)
	b = Card((119, 10, 100, 80), liquid, squircle=False, radius=10)   # radius/squircle may differ
	c = Card((228, 10, 100, 80), liquid)
	ops, links = glass_gpu.planOps([a, b, c], dpr=1.0, merge=True, mergeDistance=80.0)
	assert len(ops) == 1 and ops[0][0] is not None and ops[0][1] is None
	entry = ops[0][0]
	assert entry['members'] == [a, b, c]
	assert entry['rects'][1] == (119, 10, 100, 80)
	assert entry['k'] == pytest.approx(glass_gpu.mergeK(80.0, 9.0))
	# A-C is 118 apart (over M) -> only the neighbouring pairs carry a kernel.
	assert set(entry['pairs']) == {(0, 1), (1, 2)}
	# merge off: every card is its own pass, unchanged
	ops, links = glass_gpu.planOps([a, b, c], dpr=1.0, merge=False, mergeDistance=80.0)
	assert ops == [(None, a), (None, b), (None, c)] and links == set()
	# an intervening frost card breaks the run (stacking order kept)
	ops, _ = glass_gpu.planOps([a, b, Card((228, 10, 100, 80), frost), c], dpr=1.0, merge=True, mergeDistance=80.0)
	assert ops[0][0]['members'] == [a, b] and len(ops) == 3 and ops[1][0] is None and isinstance(ops[1][1], Card) and ops[2] == (None, c)
	# a different style breaks the run too
	other = glass.decode({'style': 'liquid', 'look': 'apple', 'tint': (.18, .55, .66), 'tint-amount': .3})
	ops, _ = glass_gpu.planOps([a, Card((119, 10, 100, 80), other), c], dpr=1.0, merge=True, mergeDistance=80.0)
	assert [o[0] is None for o in ops] == [True, True, True]


def test_plan_keeps_a_pair_joined_through_the_leave_band():
	M = 80.0
	liquid = glass.decode({'style': 'liquid', 'look': 'apple'})
	a = Card((20, 20, 100, 80), liquid)
	b = Card((199, 20, 100, 80), liquid)   # gap 79
	ops, links = glass_gpu.planOps([a, b], dpr=1.0, merge=True, mergeDistance=M)
	assert len(ops) == 1 and ops[0][0] is not None and ops[0][0]['k'] == pytest.approx(M)
	b._rect = Rect(201, 20, 100, 80)   # gap 81: leave band
	ops, links = glass_gpu.planOps([a, b], dpr=1.0, merge=True, mergeDistance=M, previous=links)
	assert len(ops) == 1 and ops[0][0] is not None and ops[0][0]['k'] == pytest.approx(M)
	b._rect = Rect(207, 20, 100, 80)   # gap 87: leaves
	ops, links = glass_gpu.planOps([a, b], dpr=1.0, merge=True, mergeDistance=M, previous=links)
	assert len(ops) == 2 and all(o[0] is None for o in ops) and links == set()
	b._rect = Rect(201, 20, 100, 80)   # back in the band: must come under M first
	ops, links = glass_gpu.planOps([a, b], dpr=1.0, merge=True, mergeDistance=M, previous=links)
	assert len(ops) == 2 and all(o[0] is None for o in ops)
	b._rect = Rect(199, 20, 100, 80)   # gap 79: joins again
	ops, links = glass_gpu.planOps([a, b], dpr=1.0, merge=True, mergeDistance=M, previous=links)
	assert len(ops) == 1 and ops[0][0] is not None


def test_merge_distance_scales_with_the_device_pixel_ratio():
	liquid = glass.decode({'style': 'liquid', 'look': 'apple'})
	a = Card((0, 0, 100, 80), liquid)
	b = Card((179, 0, 100, 80), liquid)   # 79 logical px
	assert len(glass_gpu.planOps([a, b], dpr=2.0, merge=True, mergeDistance=80.0)[0]) == 1
	b._rect = Rect(180, 0, 100, 80)       # 80 logical px: gap 160 device px, not under 160
	assert len(glass_gpu.planOps([a, b], dpr=2.0, merge=True, mergeDistance=80.0)[0]) == 2


def test_a_group_larger_than_eight_is_chunked_with_a_warning():
	liquid = glass.decode({'style': 'liquid', 'look': 'apple'})
	cards = [Card((i * 101, 0, 100, 80), liquid) for i in range(10)]   # gap 1, one connected group
	with pytest.warns(RuntimeWarning, match='chunked'):
		ops, _ = glass_gpu.planOps(cards, dpr=1.0, merge=True, mergeDistance=80.0)
	groups = [entry['members'] for entry, _ in ops if entry is not None]
	assert [len(g) for g in groups] == [8, 2]


def test_group_shader_is_a_pairwise_smooth_min_with_per_member_bevel():
	src = glass_gpu.GLASS_GROUP
	assert 'float smin(float a, float b, float k)' in src
	assert 'uK[i * 8 + j]' in src
	assert 'min(v, smin(d[i], d[j], uK[i * 8 + j]))' in src
	assert 'uniform vec4 uRects[8]' in src and 'uniform vec4 uRadii[8]' in src
	assert 'depthSum += w * min(uRects[i].z, uRects[i].w)' in src
	depth_line = next(line for line in src.splitlines() if 'float depth = max(2.0' in line)
	assert 'depthSum' in depth_line
	assert 'float tau = max(1.0, 0.05 * shortSide)' in src
	# the per-card shader keeps its own single-card path untouched
	assert glass_gpu.GLASS.count('float smin(') == 0 and 'depthSum' not in glass_gpu.GLASS
