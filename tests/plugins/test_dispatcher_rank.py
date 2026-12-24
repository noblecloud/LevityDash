"""Sources that tie on priority and `defaultFor` are ranked by name, never by arrival order."""
from types import SimpleNamespace

from LevityDash.lib.plugins.dispatcher import _rank


def _source(name, priority=10, claims=()):
	return SimpleNamespace(name=name, config=SimpleNamespace(priority=priority, defaultFor=set(claims)))


def test_tied_sources_rank_the_same_whichever_arrives_first():
	a, b = _source('OpenMeteo'), _source('PirateWeather')
	assert sorted([a, b], key=_rank, reverse=True) == sorted([b, a], key=_rank, reverse=True)
	assert sorted([b, a], key=_rank, reverse=True)[0] is a


def test_priority_and_claims_still_come_first():
	assert _rank(_source('Z', priority=20)) > _rank(_source('A'))
	assert _rank(_source('Z', claims='ab')) > _rank(_source('A'))
