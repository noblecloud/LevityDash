"""`thermal_state`: one smooth temperature-to-state function for the stone look."""
import pytest

from LevityDash.lib.ui.thermal_state import State, stateAt, iceEnd, spanFahrenheit


def F(f):
	return (f - 32) / 1.8


def test_ends_match_the_lava_and_ice_looks():
	hot = stateAt(F(98))
	assert hot.molten == 1 and hot.core == 1 and hot.skin == 0 and hot.beads == 0 and hot.damp == 0 and hot.rime == 0
	cold = stateAt(F(12))
	assert cold.molten == 0 and cold.skin == 1 and cold.core == 0 and cold.clarity == 1 and cold.thaw == 0 and cold.rime == 1


def test_anchors():
	assert stateAt(F(68)).molten == pytest.approx(0, abs=1e-4)
	assert stateAt(F(64)).molten == 0
	assert stateAt(F(35)).skin == 0
	assert stateAt(F(34)).skin == pytest.approx(0, abs=1e-3)
	assert stateAt(F(28)).core == pytest.approx(1, abs=1e-3)
	assert stateAt(F(12)).core == 0
	assert stateAt(F(40)).damp > 0.99 and stateAt(F(62)).damp == 0
	assert stateAt(F(40)).matte == 0 and stateAt(F(62)).matte == 1
	assert stateAt(F(50)).beads > 0.1 and stateAt(F(62)).beads == 0
	assert stateAt(F(44)).drip > 0.1 and stateAt(F(28)).drip == pytest.approx(0, abs=0.01)
	assert iceEnd() == pytest.approx(14, abs=1)


def test_sweep_is_continuous_in_both_directions():
	previous = stateAt(F(-10))
	largest = 0.0
	temps = [-10 + 0.1 * i for i in range(1201)]
	for f in temps[1:]:
		now = stateAt(F(f))
		for before, after in zip(previous.values(), now.values()):
			assert 0.0 <= after <= 1.0
			largest = max(largest, abs(after - before))
		previous = now
	assert largest < 0.03
	# and back down
	for f in reversed(temps):
		now = stateAt(F(f))
		for before, after in zip(previous.values(), now.values()):
			assert abs(after - before) < 0.03
		previous = now


def test_each_channel_moves_one_way_over_its_range():
	# monotone where the table says one thing happens (no wobble)
	def series(name):
		return [getattr(stateAt(F(-10 + 0.25 * i)), name) for i in range(481)]
	for name in ('beads', 'rime', 'crackWiden', 'skin'):
		values = series(name)
		assert all(b <= a + 1e-9 for a, b in zip(values, values[1:])), name
	warm = [getattr(stateAt(F(44 + 0.25 * i)), 'damp') for i in range(209)]
	assert all(b <= a + 1e-9 for a, b in zip(warm, warm[1:]))
	for name in ('molten', 'matte', 'core'):
		values = series(name)
		assert all(b >= a - 1e-9 for a, b in zip(values, values[1:])), name
	for name in ('clarity', 'crust'):
		values = series(name)
		assert all(b <= a + 1e-9 for a, b in zip(values, values[1:])), name


def test_the_table_stretches_between_configured_anchors():
	span = (F(28), F(90))
	assert spanFahrenheit(span) == pytest.approx((28, 90), abs=1e-6)
	assert stateAt(F(90), span).molten == 1
	assert stateAt(F(28), span).skin == 0 and stateAt(F(28), span).molten == 0
	assert stateAt(F(60), span).skin == 0 and stateAt(F(60), span).molten == 0
	assert stateAt(F(20), span).skin > 0      # still between the stretched anchors
	assert iceEnd(span) > 0                   # the ice end moved down with the span
	assert stateAt(F(0), span).core == 0


def test_defaults_and_types():
	state = stateAt(0)
	assert isinstance(state, State)
	assert len(list(state)) == 12
	assert state.values() == tuple(getattr(state, f) for f in ('molten', 'crust', 'matte', 'damp', 'beads', 'drip', 'rime', 'crackWiden', 'skin', 'core', 'clarity', 'thaw'))
	assert stateAt(F(62)) == State(0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0)
