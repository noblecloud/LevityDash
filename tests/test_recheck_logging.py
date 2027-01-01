"""A source re-check logs one WARNING per key, not one per delay (and listener detail is DEBUG)."""
import logging
from types import SimpleNamespace

from LevityDash.lib.plugins.dispatcher import MultiSourceContainer


def test_one_warning_per_key_and_the_later_checks_are_debug(caplog):
	fake = SimpleNamespace(
		describe=lambda: 'key: Fixture -> timeseries=Fixture',
		_callListener=lambda ref, reason=None: None,
	)
	ref = lambda: (lambda reason=None: None)
	with caplog.at_level(logging.DEBUG, logger='Levity.Plugins.Dispatcher'):
		for seconds in (3, 10, 30):
			MultiSourceContainer._timedCheck(fake, ref, seconds)
	warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
	debugs = [r for r in caplog.records if r.levelno == logging.DEBUG]
	assert len(warnings) == 1, [r.getMessage() for r in warnings]
	assert 'source re-check after 3s' in warnings[0].getMessage()
	assert 'at DEBUG' in warnings[0].getMessage()
	assert [r.getMessage().split(':')[0] for r in debugs] == ['source re-check after 10s', 'source re-check after 30s']
