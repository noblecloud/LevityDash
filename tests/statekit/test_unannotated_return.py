"""A state property whose getter has no return annotation can still be saved: its return type is unknown, not `Literal`."""
from statekit.core import Stateful, StateProperty


class Holder(Stateful, tag=...):
	def __init__(self):
		self._value = None

	@StateProperty(key='bare', default=None, allowNone=True)
	def bare(self):
		return self._value

	@bare.setter
	def bare(self, value):
		self._value = value


def test_an_unannotated_property_does_not_break_the_save():
	holder = Holder()
	assert 'bare' not in holder.getItemState()
	holder.bare = 4
	assert holder.getItemState()['bare'] == 4
	assert holder.getItemState(encode=False)['bare'] == 4
