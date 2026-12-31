import re
from datetime import datetime
from functools import cached_property
from typing import List, Optional, Type, ClassVar, Callable

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QBrush
from PySide6.QtWidgets import QGraphicsItem, QLineEdit

from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stateful import DefaultFalse, DefaultTrue, StateProperty
from LevityDash.lib.stateful_mixins import ColorMixin
from LevityDash.lib.text_template import Template, format_time
from LevityDash.lib.ui import numberalign
from LevityDash.lib.ui.Groups import SizeGroup, MatchAllSizeGroup
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.fonts import fontDict as fonts, FontWeight, getFontFamily
from LevityDash.lib.ui.frontends.PySide import qtLogger as guiLog
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Text
from LevityDash.lib.ui.live_text import LiveTemplate
from LevityDash.lib.utils import shared as sharedUtils
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import ScaleType, TextFilter
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.curvetext import WarpSpec
from LevityDash.lib.ui.frontends.PySide.Modules.Handles.MarginHandles import MarginHandles
from LevityDash.lib.ui.frontends.PySide.Modules.Menus import EditableLabelContextMenu, LabelContextMenu
from LevityDash.lib.ui.frontends.PySide.utils import addRect, DebugPaint
from LevityDash.lib.ui.Geometry import Alignment, AlignmentFlag, Geometry, parseSize, Position, Size, Margins
from LevityDash.lib.ui.fill_gradient import decodeFillGradient, FillGradient
from LevityDash.lib.ui.lava_ice import decode as decodeLavaIce, LavaIce
from LevityDash.lib.ui.font_axes import decodeFontAxes, FontAxes
from LevityDash.lib.ui.text_effect import TextEffect
from LevityDash.lib.ui.value_change import ChangeSpec, parse as parseChange
from LevityDash.lib.ui.icons import getIcon, Icon
from LevityDash.lib.utils import clearCacheAttr
from unitcorn.length import Length

log = guiLog.getChild(__name__)

__all__ = ['Label', 'EditableLabel', 'TitleLabel']

defaultFont = fonts['default']
compactFont = fonts['compact']
titleFont = fonts['title']


@DebugPaint
class Label(Panel, ColorMixin, tag='label'):
	_acceptsChildren = False
	_fontWeight = FontWeight.Normal
	TextBox: ClassVar[Type[Text]] = Text

	__ratioFontSize = 100
	_lineBreaking: bool
	marginHandles: MarginHandles

	__exclude__ = {..., 'items'}

	_defaultText: str | None = None
	_defaultIcon: Icon | None = None

	#: Live `{key}`/`{expression}` text (`lib/text_template.py`): the source written in the file and its bindings.
	_templateSource: str | None = None
	_template: Optional[LiveTemplate] = None
	_requiresSource: str | None = None
	_requiresTemplate: Optional[LiveTemplate] = None
	_detailSource: str | None = None
	_detailTemplate: Optional[LiveTemplate] = None
	_detailStatic: str | None = None
	_detailBox: Optional[Text] = None
	_staleAfterSpec = None
	_staleNoteSpec: str | None = None
	_wrapSpec = None
	_templateTimer: Optional[QTimer] = None

	def __init_subclass__(cls, **kwargs):
		super().__init_subclass__(**kwargs)

		try:
			super_text_box_class = cls.mro()[1].TextBox

			text_box_class = cls.TextBox
			if text_box_class is not super_text_box_class:
				text_box_class.__name__ = f'{cls.__name__}TextBox'
		except AttributeError:
			pass
		cls._defaultIcon = kwargs.get('defaultIcon', None)
		cls._defaultText = kwargs.get('defaultText', None)

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._templateTimer = None
		self.marginHandles: MarginHandles = MarginHandles(self)
		self.marginHandles.signals.action.connect(self.textBox.updateText)
		self.marginHandles.setEnabled(True)
		self.setAcceptDrops(False)
		self.geometry.updateSurface()

	def __rich_repr__(self):
		yield 'textBox', self.textBox
		yield from super().__rich_repr__()

	@cached_property
	def textBox(self) -> Text:
		box = self.TextBox(self)
		box.setParentItem(self)
		return box

	@StateProperty(default=[], allowNone=False, dependencies={'geometry', 'text', 'margins'})
	def filters(self) -> List[TextFilter]:
		return self.textBox.enabledFilters

	@filters.setter
	def filters(self, value: List[TextFilter]):
		self.textBox.enabledFilters = value

	@filters.decode
	def filters(self, value: List[str]) -> List[TextFilter]:
		return [TextFilter[f] for f in value]

	@filters.encode
	def filters(value: List[TextFilter]) -> List[str]:
		return [f.name for f in value]

	@StateProperty(key='warp', default=None, allowNone=True, dependencies={'geometry', 'text', 'margins'}, repr=True)
	def warp(self) -> Optional[WarpSpec]:
		"""Pin the text's middle to a circle and bend it along it: ``warp: true``, or
		``{center, radius, angle, mode, flip}`` (see `WarpSpec`)."""
		return self.textBox.warp

	@warp.setter
	def warp(self, value: Optional[WarpSpec]):
		self.textBox.setWarp(value)

	@warp.decode
	def warp(self, value) -> Optional[WarpSpec]:
		return WarpSpec.decode(value)

	@warp.encode
	def warp(value: Optional[WarpSpec]):
		return None if value is None else value.encode()

	def editMargins(self, toggle: bool = True):
		if toggle:
			self.parent.clearFocus()
			self.parent.parent.clearFocus()
			self.marginHandles.scene().clearFocus()
			self.marginHandles.setEnabled(True)
			self.marginHandles.setVisible(True)
			self.marginHandles.forceDisplay = True
			self.marginHandles.updatePosition(self.marginRect)
			self.marginHandles.setFocus()
		else:
			self.marginHandles.forceDisplay = False
			self.marginHandles.setEnabled(False)
			self.marginHandles.setVisible(False)

	@StateProperty
	def margins(self) -> Margins:
		pass

	@margins.after
	def margins(self):
		clearCacheAttr(self, 'marginRect')
		if not self.textBox.path().isEmpty() and hasattr(self, 'marginHandles'):
			self.textBox.updateTransform(updatePath=False, reason='margins-changed')
		if (box := self._detailBox) is not None:
			box.updateTransform(updatePath=True, updateShared=False, reason='margins-changed')

	def dragEnterEvent(self, event):
		if event.mimeData().hasFormat('text/plain'):
			event.accept()

	@cached_property
	def contextMenu(self):
		return LabelContextMenu(self)

	@StateProperty(default=Alignment.default(), dependencies={'geometry', 'text', 'margins'}, allowNone=False, repr=True)
	def alignment(self) -> Alignment:
		return self.textBox.alignment

	@alignment.setter
	def alignment(self, value):
		self.textBox.setAlignment(value)
		if (box := self._detailBox) is not None:
			box.setAlignment(self._detailAlignment())

	def setAlignment(self, alignment: AlignmentFlag):
		self.textBox.setAlignment(alignment)

	def setFilter(self, filter: str, enabled: bool = True):
		self.textBox.setFilter(filter, enabled)

	@StateProperty(default=..., sortOrder=0, dependencies={'geometry', 'margins', 'format-hint'}, repr=True, singleVal=True)
	def text(self) -> str:
		if self._templateSource is not None:
			return self._templateSource
		return self.textBox.text if not self.hasIcon else ...

	@text.setter
	def text(self, value: str | list[str]):
		self._setText(value)

	@text.encode
	def text(self, value):
		"""A list of texts is saved as the list, not as the one the box shows now."""
		if self._templateSource is not None:
			return self._templateSource
		return list(self.textBox.alternates) or value

	@text.after
	def text(self) -> Callable:
		return self.textBox.updateText

	# -- live text (`{key}` and `{expression}` fields, `lib/text_template.py`) --

	@staticmethod
	def _liveTemplate(text: str) -> Optional[Template]:
		"""The parsed template when every field names a key or expression; None for plain words."""
		if not isinstance(text, str) or '{' not in text:
			return None
		template = Template.parse(text)
		if not template.has_fields:
			return None
		for field in template.fields:
			try:
				Expression.parse(field.source)
			except ExpressionError:
				return None
			except Exception:
				return None
		return template

	def _setText(self, value):
		self._clearTemplate()
		template = self._liveTemplate(value) if isinstance(value, str) else None
		if template is not None:
			self._templateSource = value
			self._template = LiveTemplate(template, self._templatesChanged)
			if self.scene() is not None:
				self._openTemplates()
			self._refreshTemplates()
		else:
			self._templateSource = None
			self.textBox.value = value

	def _clearTemplate(self):
		if self._template is not None:
			self._template.close()
			self._template = None
		self._templateSource = None
		if self.__dict__.get('_whenCondition') is not None:
			self.condition.block(self, False)

	def _openTemplates(self):
		if self._template is not None:
			self._template.open()
		if self._requiresTemplate is not None:
			self._requiresTemplate.open()
		if self._detailTemplate is not None:
			self._detailTemplate.open()
		self._startTemplateTimer()

	def _closeTemplates(self):
		if self._template is not None:
			self._template.close()
		if self._requiresTemplate is not None:
			self._requiresTemplate.close()
		if self._detailTemplate is not None:
			self._detailTemplate.close()
		self._stopTemplateTimer()

	def _startTemplateTimer(self):
		if self._template is None and self._requiresTemplate is None and self._detailTemplate is None:
			return
		if self._templateTimer is None:
			timer = QTimer()
			timer.setInterval(15000)
			timer.timeout.connect(self._refreshTemplates)
			self._templateTimer = timer
		if not self._templateTimer.isActive():
			self._templateTimer.start()

	def _stopTemplateTimer(self):
		if (timer := self._templateTimer) is not None:
			timer.stop()

	def _templatesChanged(self, *_):
		self._refreshTemplates()

	def _ensureDetailBox(self) -> Text:
		if (box := self._detailBox) is None:
			box = Text(self)
			box.setParentItem(self)
			font = QFont(self.textBox.font(noIconFont=True))
			font.setWeight(QFont.Weight.Normal)
			box.setFont(font)
			box.setFillBrush(QBrush(Color.role('muted').QColor))
			box.updateTransform(updatePath=True, updateShared=False, reason='detail')
			self._detailBox = box
		return box

	def _detailAlignment(self) -> Alignment:
		return Alignment(self.textBox.alignment.horizontal, AlignmentFlag.Top)

	def _staleSeconds(self) -> Optional[float]:
		spec = self._staleAfterSpec
		if spec in (None, False, '', 0):
			return None
		seconds = parseSeconds(spec, 0.0)
		return seconds if seconds and seconds > 0 else None

	def _staleNote(self, stamp: datetime, zone=None) -> str:
		note = self._staleNoteSpec if self._staleNoteSpec is not None else '(as of {time})'
		text = format_time(stamp, now=sharedUtils.now(), zone=zone)
		return note.replace('{time}', text)

	def _templateZone(self):
		try:
			from LevityDash.lib.config import userConfig
			if 'Location' in userConfig and userConfig['Location'].get('timezone'):
				return userConfig.tz
		except Exception:
			pass
		return None

	def _refreshTemplates(self, *_):
		if self._template is None and self._requiresTemplate is None and self._detailTemplate is None and self._detailSource is None:
			return
		now = sharedUtils.now()
		zone = self._templateZone()
		main = self._template.render(now, zone) if self._template is not None else None
		missing = self._template is not None and main is None
		if not missing and self._requiresTemplate is not None:
			missing = self._requiresTemplate.render(now, zone) is None
		if self._template is not None or self._requiresTemplate is not None:
			self.condition.block(self, missing)
			if missing:
				main = ''
			if self._template is not None and self.textBox.text != main:
				self.textBox.value = main

		detail = ''
		if self._detailTemplate is not None:
			detail = self._detailTemplate.render(now, zone) or ''
		elif self._detailStatic is not None:
			detail = self._detailStatic

		seconds = self._staleSeconds()
		stale = None
		if seconds is not None:
			if self._template is not None:
				stale = self._template.stale(seconds, now)
			if stale is None and self._requiresTemplate is not None:
				stale = self._requiresTemplate.stale(seconds, now)
			if stale is None and self._detailTemplate is not None:
				stale = self._detailTemplate.stale(seconds, now)
		if stale is not None:
			note = self._staleNote(stale, zone)
			detail = f'{detail} · {note}' if detail else note

		has_slot = bool(self._detailSource) or bool(detail)
		if has_slot:
			box = self._ensureDetailBox()
			if box.alignment != self._detailAlignment():
				box.setAlignment(self._detailAlignment())
			if box.text != detail:
				box.value = detail
			box.setBoxFractions((0.0, 0.70, 1.0, 1.0))
			self.textBox.setBoxFractions((0.0, 0.0, 1.0, 0.66))
			box.setVisible(bool(detail))
		else:
			self.textBox.setBoxFractions(None)
			if (box := self._detailBox) is not None:
				box.setVisible(False)

	def _setDetail(self, value):
		if (old := self._detailTemplate) is not None:
			old.close()
		self._detailTemplate = None
		self._detailStatic = None
		self._detailSource = None
		if isinstance(value, str) and value:
			self._detailSource = value
			template = self._liveTemplate(value)
			if template is not None:
				self._detailTemplate = LiveTemplate(template, self._templatesChanged)
				if self.scene() is not None:
					self._detailTemplate.open()
			else:
				self._detailStatic = value
		self._refreshTemplates()

	@StateProperty(key='detail', default=None, allowNone=True, sortOrder=1)
	def detail(self) -> Optional[str]:
		"""A muted second line under the text: words with `{key}`/`{expression}` fields like `text:`, or plain text.
		Up close it carries the numbers behind a sentence; a template's missing field hides only this line."""
		return self._detailSource

	@detail.setter
	def detail(self, value):
		self._setDetail(value)

	@detail.encode
	def detail(self, value):
		return self._detailSource

	@StateProperty(key='stale-after', default=None, allowNone=True, sortOrder=2)
	def staleAfter(self) -> str | float | None:
		"""A reading older than this duration marks the text stale: the muted `stale-note` is appended to the
		detail line (or stands alone), so an old reading is never stated as current. `null` turns it off."""
		return self._staleAfterSpec

	@staleAfter.setter
	def staleAfter(self, value):
		self._staleAfterSpec = value
		self._refreshTemplates()

	@StateProperty(key='stale-note', default=None, allowNone=True, sortOrder=3)
	def staleNote(self) -> Optional[str]:
		"""The muted words appended when the text is stale; `{time}` is the reading's clock time."""
		return self._staleNoteSpec

	@staleNote.setter
	def staleNote(self, value):
		self._staleNoteSpec = value
		self._refreshTemplates()

	def _setRequires(self, value):
		if (old := self._requiresTemplate) is not None:
			old.close()
		self._requiresSource = None
		self._requiresTemplate = None
		if isinstance(value, str) and value:
			self._requiresSource = value
			template = self._liveTemplate(value)
			if template is not None:
				self._requiresTemplate = LiveTemplate(template, self._templatesChanged)
				if self.scene() is not None:
					self._requiresTemplate.open()
		self._refreshTemplates()

	@StateProperty(key='requires', default=None, allowNone=True, sortOrder=5)
	def requires(self) -> Optional[str]:
		"""A template whose fields must all have values before the text shows, without printing its words:
		a `short:` clause that drops the fields of its long form carries that form here, so a missing field
		skips the short clause too."""
		return self._requiresSource

	@requires.setter
	def requires(self, value):
		self._setRequires(value)

	@requires.encode
	def requires(self, value):
		return self._requiresSource

	@StateProperty(key='wrap', default=None, allowNone=True, sortOrder=4)
	def wrap(self) -> Optional[int]:
		"""Long text shrinks to a floor, then wraps to this many lines, then elides the last line with an ellipsis:
		`wrap: 2`. `null` or `0` keeps one line. The floor is a share of the box height (see `Text._wrapPath`)."""
		return self._wrapSpec

	@wrap.setter
	def wrap(self, value):
		self._wrapSpec = value
		self.textBox.setWrapLines(value)
		# The words and the box are laid out in the same load; fit again once that turn is done.
		QTimer.singleShot(0, self._relayoutText)

	def _relayoutText(self):
		try:
			box = self.__dict__.get('textBox')
			if box is not None and box.scene() is not None and box._wrapLines >= 2:
				box.updateTransform.__wrapped__(box, updatePath=True, updateShared=False, reason='wrap-relayout')
		except RuntimeError:
			pass

	@wrap.decode
	def wrap(self, value) -> Optional[int]:
		if value in (None, False, '', 0, 'none', 'off'):
			return None
		if value is True:
			return 2
		try:
			return max(1, int(value))
		except (TypeError, ValueError):
			raise ValueError(f'wrap is {value!r}; write a number of lines such as 2, or null') from None

	@StateProperty(default=0.85, allowNone=False)
	def condense(self) -> float:
		"""With `text:` a list (longest first), how much a text may shrink before a shorter one is used.

		`text: [Temperature, Temp, T]` shows `Temperature` while fitting its width asks for at least
		0.85 of the size the box's height allows, then `Temp`, then `T`. Use a higher number to
		switch sooner and 0 to always show the first. It looks at the box and the font only, so a
		size group's shared size does not change which text shows.
		"""
		return self.textBox._condense

	@condense.setter
	def condense(self, value: float):
		self.textBox._condense = float(value)
		self.textBox.updateText()

	@condense.decode
	def condense(value) -> float:
		value = float(value)
		if not 0 <= value <= 1:
			raise ValueError(f'condense is a share from 0 to 1, not {value!r}')
		return value

	@text.condition
	def text(value):
		return bool(value) and value is not ...

	@property
	def defaultText(self) -> str | None:
		return self._defaultText

	@StateProperty(default=None, sortOrder=1, dependencies={'geometry', 'margins'}, repr=True)
	def icon(self) -> Icon | None:
		return self.textBox.icon

	@icon.setter
	def icon(self, value: Icon):
		self.textBox.value = value

	@icon.encode
	def icon(self, value: Icon) -> str:
		return f'{value.iconPack.prefix}:{value.name}' if value is not None else None

	@icon.decode
	def icon(self, value: str) -> Icon:
		return getIcon(value)

	@icon.condition
	def icon(self):
		return not self.textBox.hasDynamicValue

	@StateProperty(key='glyph-color', default='themed', repr=True)
	def glyphColor(self) -> str:
		"""How a vector glyph gets its colours: `themed` (the pack and the theme), `mono` (one colour),
		or `native` (the pack's own palette, once a pack carries one). Font glyphs ignore it."""
		return self.textBox.glyphColorMode

	@glyphColor.setter
	def glyphColor(self, value: str):
		self.textBox.setGlyphColorMode(value)

	@glyphColor.decode
	def glyphColor(self, value) -> str:
		return str(value or 'themed').strip().lower()

	@property
	def defaultIcon(self) -> Icon | None:
		return self._defaultIcon

	@property
	def hasIcon(self) -> bool:
		return isinstance(self.textBox.value, Icon)

	def _set_fill_brush(self, brush: QBrush):
		self.textBox.fill_brush = brush

	def delete(self):
		self._clearTemplate()
		if self._requiresTemplate is not None:
			self._requiresTemplate.close()
			self._requiresTemplate = None
		if self._detailTemplate is not None:
			self._detailTemplate.close()
			self._detailTemplate = None
		self._stopTemplateTimer()
		self._detailBox = None
		self._releaseColor()
		super().delete()

	def itemChange(self, change, value):
		if change == QGraphicsItem.ItemSceneChange and value is None:
			self._closeTemplates()
		elif change == QGraphicsItem.ItemSceneHasChanged and value is not None:
			self._openTemplates()
		return super().itemChange(change, value)

	@StateProperty(key='font', default=defaultFont.family(), repr=True, allowNone=False)
	def fontFamily(self) -> str:
		return self.textBox.font().family()

	@fontFamily.setter
	def fontFamily(self, value: str):
		# A theme token (`$display`) is resolved by the text box; the name is kept so a save writes the token back.
		self._fontToken = value if isinstance(value, str) and theme.is_token(value) else None
		self.textBox.setFontFamily(value)
		if (box := self._detailBox) is not None:
			box.setFontFamily(self.textBox.font(noIconFont=True).family())

	@fontFamily.decode
	def fontFamily(self, value: str) -> str:
		return getFontFamily(value)

	@fontFamily.encode
	def fontFamily(self, value: str) -> str:
		token = getattr(self, '_fontToken', None)
		return token if token is not None and getFontFamily(token) == value else value

	@fontFamily.condition
	def fontFamily(self) -> bool:
		# Either a plain text font, or an icon label whose family is not the icon's own. These were two separate
		# conditions, and a property needs all of its conditions to pass, so no text font was ever saved.
		box = self.textBox
		if box.isIcon:
			return box.icon is not None and box.font().family() != box.icon.font.family()
		return not box.hasDynamicFontFamily

	@StateProperty(key='weight', default=FontWeight.Normal, repr=True, allowNone=False)
	def fontWeight(self) -> FontWeight:
		return FontWeight.fromQt(self.textBox.font().weight())

	@fontWeight.setter
	def fontWeight(self, value: FontWeight):
		self.textBox.setFont(
			FontWeight.macOSWeight(
				self.textBox.font(noIconFont=True).family(),
				value
			)
		)

	@fontWeight.decode
	def fontWeight(self, value: str | int | float) -> FontWeight:
		if isinstance(value, float):
			value = int(value)
		return FontWeight[value]

	@fontWeight.encode
	def fontWeight(value: FontWeight) -> str:
		return value.name

	@fontWeight.condition
	def fontWeight(self) -> bool:
		return not self.textBox.isIcon

	def allowDynamicUpdate(self) -> bool:
		return not self.textBox.isIcon

	def setText(self, text: str):
		self.text = text

	def height(self):
		return self.rect().height()

	def width(self):
		return self.rect().width()

	@property
	def isEmpty(self):
		return False

	@property
	def dynamicFont(self) -> QFont:
		if self.font is None:
			height = self.height()
			if height > 120:
				return QFont(defaultFont)
			return QFont(compactFont)
		return self.font

	def setRect(self, rect: QRectF):
		currentRect = self.rect()
		if currentRect != rect:
			# with self.action_pool:
			super(Label, self).setRect(rect)
				# self.textBox.updateText()

	@StateProperty(key='text-scale-type', default=ScaleType.auto)
	def textScaleType(self) -> ScaleType:
		return self.textBox.textScaleType

	@textScaleType.setter
	def textScaleType(self, value: ScaleType):
		self.textBox.textScaleType = value

	@textScaleType.encode
	def textScaleType(self, value: ScaleType) -> str:
		return value.name

	@textScaleType.decode
	def textScaleType(self, value: str) -> ScaleType:
		return ScaleType[value]

	@StateProperty(default={}, dependencies={'geometry', 'text', 'alignment'})
	def modifiers(self) -> dict:
		return self.textBox.modifiers

	@modifiers.setter
	def modifiers(self, value: dict):
		self.textBox.modifiers = value

	@StateProperty(key='format-hint', default=None)
	def formatHint(self) -> str:
		return getattr(self.textBox, '_formatHint', None)

	@formatHint.setter
	def formatHint(self, value: str):
		self.textBox._formatHint = value

	@StateProperty(key='number-align', default=None, allowNone=True, dependencies={'geometry', 'text', 'alignment'})
	def numberAlign(self) -> str | None:
		"""Line values up on an anchor and not on the whole string: `end` right-aligns the digits, `decimal`
		puts the decimal point on one line (a value with no point acts as if it ended in one). `char:X` anchors on
		a character, `nth:N` on the Nth character and `special:N` on the Nth special one (not a digit, letter or
		space); `match:REGEX[@N]` on the start of the Nth regular-expression match. A negative N counts from the end. The unit and any other text after the cut hang to its right. Members of one size group (and one tier) share the line.
		The text is not changed: nothing is padded."""
		return self.textBox._numberAlign

	@numberAlign.setter
	def numberAlign(self, value: str | None):
		self.textBox.setNumberAlign(value)

	@numberAlign.decode
	def numberAlign(self, value) -> str | None:
		if value in (None, False, 'none', 'off'):
			return None
		if value is True:
			return 'decimal'
		return numberalign.parse(value)

	@StateProperty(key='decimal-scale', default=None, allowNone=True, dependencies={'geometry', 'text', 'alignment'})
	def decimalScale(self) -> float | tuple[str, float] | None:
		"""Draw the fractional digits (the `.7` of `67.7`, with their point) smaller than the integer part. A share of
		the text size (`0.6`, or `60%`) or an absolute size for the small digits (`12px`, `9pt`, `3mm`, `0.2cm`, `0.1in`:
		the em size they end up at on screen, so they keep it while the main number grows). The integer digits keep their
		size, so with `tabular` or `number-align` they still line up; a unit or degree sign after the fraction keeps the
		full size. Off (`null`, `1`) by default. Where the fraction sits is `decimal-align`."""
		return self.textBox._decimalScale

	@decimalScale.setter
	def decimalScale(self, value):
		self.textBox.setDecimalScale(value)

	@decimalScale.decode
	def decimalScale(self, value):
		if value in (None, False, 'none', 'off'):
			return None
		if isinstance(value, str):
			text = value.strip().casefold()
			match = re.fullmatch(r'([\d.]+)\s*([a-z%]*)', text)
			if match is None:
				raise ValueError(f'decimal-scale is a share (0.6, 60%) or a size (12px, 9pt, 3mm, 0.2cm, 0.1in), not {value!r}')
			number, unit = float(match[1]), match[2]
			if unit == 'px':
				return ('px', number)
			if unit == 'pt':
				return ('in', number / 72)
			if unit in ('mm', 'cm', 'in'):
				# the shared size parser, so the units are the ones every other size takes
				length = parseSize(text, None)
				return ('in', float(length.inch))
			if unit == '%':
				number /= 100
			elif unit:
				raise ValueError(f'decimal-scale does not take the unit {unit!r}; use %, px, pt, mm, cm or in')
			value = number
		value = float(value)
		if not 0 < value <= 1:
			raise ValueError(f'decimal-scale is a share of the text size above 0 and up to 1 (or 1% to 100%), or a size like 12px, not {value!r}')
		return None if value == 1 else value

	@decimalScale.encode
	def decimalScale(self, value):
		if isinstance(value, tuple):
			unit, amount = value
			return f'{round(amount, 4)}{unit}'
		return value

	@StateProperty(key='decimal-align', default='baseline', dependencies={'geometry', 'text', 'alignment'})
	def decimalAlign(self) -> str:
		"""Where the small decimals sit: `baseline` (on the line, as in a price), `top` (their tops level with the
		integer digits' tops, as a superscript) or `center`."""
		return self.textBox._decimalAlign

	@decimalAlign.setter
	def decimalAlign(self, value: str):
		self.textBox.setDecimalAlign(value)

	@decimalAlign.decode
	def decimalAlign(self, value) -> str:
		value = str(value or 'baseline').lower()
		aliases = {'bottom': 'baseline', 'super': 'top', 'superscript': 'top', 'middle': 'center'}
		value = aliases.get(value, value)
		if value not in ('baseline', 'top', 'center'):
			raise ValueError(f'decimal-align must be baseline, top or center, not {value!r}')
		return value

	@StateProperty(key='tabular', default=False, dependencies={'geometry', 'text'})
	def tabular(self) -> bool:
		"""`font-variant-numeric: tabular-nums`: digits of one width. On whenever `number-align` is set."""
		return self.textBox._tabular

	@tabular.setter
	def tabular(self, value: bool):
		self.textBox.setTabular(value)

	@StateProperty(key='change-animation', default=None, allowNone=True)
	def changeAnimation(self) -> ChangeSpec | None:
		"""How the text moves when the value it shows changes: `fade` (the old text fades out as the new one fades in),
		`slide` (the old text leaves and the new one arrives along the vertical, upward when the number rose and
		downward when it fell; with the theme's `motion: spring` it settles with a small overshoot), `flash` (the new
		text glows in the theme's `accent` for a moment), `tint` (the same in `good` when the number rose and `bad` when
		it fell), `roll` (an odometer: only the characters that changed roll, each in its own column), `slot` (a slot machine: a
		changed digit spins through the digits between), `count` (the number counts from the old value to the new), `pop` (the new
		text springs in from a little smaller), `flip` (a split-flap board: the old text folds away, the new one folds
		in), `glow` (a soft halo in the theme's `accent` swells around the new text and fades), `shake` (the new text
		shakes sideways a little, for an alert), `delta` (a small badge with the difference, `+3` or `−0.4`, floats up from
		the text's top right, in `good` or `bad`; text with no number tints instead), `blur` (a numeric-text swap: the old
		text fades out stretching, the new one settles in from a stretch and a little below), `wipe` (an edge sweeps left
		to right, revealing the new text and wiping the old), `typewriter` (the new characters appear one at a time),
		`scramble` (changed digits and letters decode through random ones), `drum` (`roll` on a 3D drum: the digits tilt as they turn and land with a small overshoot), `crossfade` (only the changed digits fade, in place) or `none` (the default). `stagger` after `fade`, `slide` or `blur` runs it character by character. A time may follow,
		`slide 500ms`, or write `{style: fade, duration: 0.6s}`; the default is 350ms (roll 600ms, slot 800ms, count 700ms, flip 500ms, pop 450ms,
		tint 800ms, glow 900ms, shake 450ms, delta 1.2s, blur 400ms, wipe 500ms, typewriter 600ms, scramble 700ms, drum 700ms, crossfade 400ms) and the
		most 2s. The first value after loading
		never animates. Cascades through `shared:` like any label property, so
		`shared.display.valueLabel.change-animation: slide` sets it for every reading below a container.
		`LEVITY_CHANGE_ANIMATION=0` in the environment turns every change animation off."""
		return self.textBox._changeSpec

	@changeAnimation.setter
	def changeAnimation(self, value: ChangeSpec | None):
		self.textBox.setChangeAnimation(value)

	@changeAnimation.decode
	def changeAnimation(self, value) -> ChangeSpec | None:
		return parseChange(value)

	@changeAnimation.encode
	def changeAnimation(self, value):
		return value.encode() if isinstance(value, ChangeSpec) else value

	@StateProperty(key='text-effect', default=None, allowNone=True)
	def textEffect(self) -> tuple[TextEffect, ...] | None:
		"""A lit look for the letters, drawn from their outline (opt-in; plain text is the default): `shadow` (a soft drop
		shadow thrown by the real sun above the `[Location]`: long and sideways at sunrise and sunset, short and straight
		down at noon, a faint one from the moon at night, none in the dark; `[Display] facing-direction` says which way
		the screen looks), `emboss`, `deboss`, `bevel`, `extrude` (solid 3D letters) or `goo` (gaps between letters fill in
		with rounded blobs). A depth may follow, `shadow 0.08`, or write `{style: extrude, depth: 0.12, light: top-left,
		color: "#334", softness: 0.05, strength: 1}`. Every size is a share of the text's height. `light` is `sun`,
		`top`, `top-left`, `top-right` or `{azimuth, altitude}`: a shadow follows the sun unless told otherwise, the other
		looks are lit from the top left unless `light: sun`. A list stacks several, `[goo, bevel, shadow]`; with a `goo` in it the others follow the blob. Cascades through `shared:` like any label property."""
		return self.textBox._textEffect

	@textEffect.setter
	def textEffect(self, value: tuple[TextEffect, ...] | None):
		self.textBox.setTextEffect(value)

	@textEffect.decode
	def textEffect(self, value) -> tuple[TextEffect, ...] | None:
		from LevityDash.lib.ui import text_effect
		return text_effect.parseAll(value) or None

	@textEffect.encode
	def textEffect(self, value):
		if isinstance(value, tuple):
			encoded = [e.encode() for e in value]
			return encoded[0] if len(encoded) == 1 else encoded
		return value

	@StateProperty(key='italic', default=False, dependencies={'geometry', 'text'})
	def italic(self) -> bool:
		"""The font's italic, or a slanted regular where the family has none."""
		return self.textBox._italic

	@italic.setter
	def italic(self, value: bool):
		self.textBox.setItalic(value)

	@StateProperty(key='font-axes', default=None, allowNone=True, dependencies={'geometry', 'text'})
	def fontAxes(self) -> FontAxes | None:
		"""Variable-font axes that follow the value shown: `font-axes: {range: [20°F, 95°F], wght: [500, 800], ROND: [0, 100]}`
		makes a hot number heavy and round and a cold one lean and sharp (see `lib/ui/font_axes.py`)."""
		return self.textBox._fontAxes

	@fontAxes.setter
	def fontAxes(self, value: FontAxes | None):
		self.textBox.setFontAxes(value)

	@fontAxes.decode
	def fontAxes(self, value) -> FontAxes | None:
		return decodeFontAxes(value)

	@fontAxes.encode
	def fontAxes(value: FontAxes | None):
		return None if value is None else dict(value.spec)

	@StateProperty(key='fill-gradient', default=None, allowNone=True, dependencies={'text'})
	def fillGradient(self) -> FillGradient | None:
		"""Fill the letters with a scale's colours around a followed value: `fill-gradient: {scale: $temperature, of: <key>,
		spread: 8°F, angle: 180}` runs from the scale at value+spread (top) to value-spread (foot), so a reading is
		its own colour in the middle and a little warmer above and cooler below. `fill-gradient: {fade: 0.6}` follows no value: the
		text keeps its own colour and goes from full strength at the top to 0.6 of it at the foot, `angle` turns it (see
		`lib/ui/fill_gradient.py`)."""
		return self.textBox._fillGradient

	@fillGradient.setter
	def fillGradient(self, value: FillGradient | None):
		self.textBox.setFillGradient(value)

	@fillGradient.decode
	def fillGradient(self, value) -> FillGradient | None:
		return decodeFillGradient(value)

	@fillGradient.encode
	def fillGradient(value: FillGradient | None):
		return None if value is None else dict(value.spec)

	@StateProperty(key='lava-ice', default=None, allowNone=True)
	def lavaIce(self) -> LavaIce | None:
		"""Opt-in, for a temperature: glowing lava when it is hot and clear ice when it freezes, `lava-ice: true` or
		`{lava-from: 90°F, ice-until: 28°F}`. Needs the `wgpu` package; without it, and between the two, the
		label looks as it always does (see `lib/ui/lava_ice.py`)."""
		return self.textBox._lavaIce

	@lavaIce.setter
	def lavaIce(self, value: LavaIce | None):
		self.textBox._lavaIce = value
		if value is not None:
			self.textBox._lavaIceLabels.add(self.textBox)
			self.textBox.updateTransform(updatePath=False, updateShared=False, reason='lava-ice')

	@lavaIce.decode
	def lavaIce(self, value) -> LavaIce | None:
		return decodeLavaIce(value)

	@lavaIce.encode
	def lavaIce(value: LavaIce | None):
		return None if value is None else value.encode()

	@StateProperty(key='tracking', default=0.0, dependencies={'geometry', 'text'})
	def tracking(self) -> float:
		"""Space added between letters, in em, as CSS `letter-spacing`: `tracking: 0.12` opens all caps
		up, a negative number tightens a big number. `12%` is the same as `0.12`."""
		return self.textBox._tracking

	@tracking.setter
	def tracking(self, value: float):
		self.textBox.setTracking(value)

	@tracking.decode
	def tracking(self, value) -> float:
		if isinstance(value, str):
			value = value.strip()
			return float(value[:-1]) / 100 if value.endswith('%') else float(value.removesuffix('em'))
		return float(value or 0)

	@StateProperty(key='outline', default=None, allowNone=True, dependencies={'geometry', 'text'})
	def outline(self) -> dict | None:
		"""Draw the letters as a line round their shape: `outline: true`, a weight in pixels (`outline: 2`),
		or `{weight, color, fill}`. The inside is empty unless `fill: true`; the line takes the text's
		colour unless `color` names another."""
		return self._outlineSpec

	_outlineSpec = None

	@outline.setter
	def outline(self, value: dict | None):
		self._outlineSpec = value
		spec = None
		if value:
			spec = dict(value)
			if spec.get('color') is not None:
				from LevityDash.lib.ui import Color
				spec['color'] = Color(spec['color'])
		self.textBox.setOutline(spec)

	@outline.decode
	def outline(self, value) -> dict | None:
		if value in (None, False):
			return None
		if value is True:
			return {'weight': 1.5}
		if isinstance(value, (int, float)):
			return {'weight': float(value)}
		if isinstance(value, str):
			return {'weight': float(value.removesuffix('px'))}
		unknown = set(value) - {'weight', 'color', 'fill'}
		if unknown:
			raise ValueError(f'outline takes weight, color and fill, not {", ".join(sorted(unknown))}')
		return dict(value)

	@StateProperty(key='text-height', default=None, dependencies={'geometry', 'text', 'alignment'})
	def textHeight(self) -> Size.Height | Length | None:
		return self.textBox.height

	@textHeight.setter
	def textHeight(self, value: Size.Height | Length | None):
		if isinstance(value, Size.Height) and value.relative:
			self.textBox.setRelativeHeight(value, self.localGroup.geometry)
		else:
			self.textBox.setAbsoluteHeight(value)

	@textHeight.decode
	def textHeight(self, value: str | int | float) -> Size.Height | Length | None:
		return parseSize(value, None)

	@textHeight.encode
	def textHeight(self, value: Size.Height) -> str:
		if value is not None:
			return str(value)

	@StateProperty(default=None, dependencies={'geometry', 'text', 'alignment'})
	def matchingGroup(self) -> SizeGroup:
		"""
		Group to match the height of the label to.


		Returns
		-------

		"""
		return getattr(self, '_matchingGroup', None)

	@matchingGroup.setter
	def matchingGroup(self, value: SizeGroup):
		if (g := getattr(self, '_matchingGroup', None)) is not None and g is not value:
			g.removeItem(self.textBox)
		self._matchingGroup = value
		value.addItem(self.textBox)

	@matchingGroup.decode
	def matchingGroup(self, value: str | dict) -> SizeGroup:
		if isinstance(value, str):
			value = {'group': value}
		return self.getAttrGroup(**value)

	@matchingGroup.encode
	def matchingGroup(self, value: SizeGroup) -> str | dict | None:
		if value is None:
			return None
		if (g := (getattr(self, '_rawItemState', None) or {}).get('matchingGroup')) is not None:
			return g
		parent = value.parent
		if parent is self.localGroup:
			prefix = 'local'
		elif parent is self.scene().base:
			prefix = 'global'
		elif parent is self.parentLocalGroup:
			prefix = 'parent'
		elif parent is self.get_tagged_ancestor('group').getAttrGroup(value.key, True if isinstance(value, MatchAllSizeGroup) else False):
			prefix = 'group'
		# elif parent in self.get_tagged_ancestor(value):
		# 	prefix = parent.name
		# elif parent in self.get_named_ancestor(value):
		# 	prefix = f'{parent.name}@{parent.parent.name}'
		else:
			raise ValueError(f'invalid group {value}')
		return {'group': f'{prefix}.{value.key}', 'matchAll': isinstance(value, MatchAllSizeGroup)}

	# Section .paint
	def _debug_paint(self, painter: QPainter, option, widget):
		# addCrosshair(painter, pos=QPoint(0, 0), color=self._debug_paint_color)
		# c = QColor(self._debug_paint_color)
		# c.setAlphaF(0.1)
		# addRect(painter, self.rect(), fill=c, offset=2)
		# addRect(painter, self.marginRect)
		self._normal_paint(painter, option, widget)


class NonInteractiveLabel(Label, tag=...):
	deletable = False
	_movable = False
	_resizable = False
	_locked = True

	__exclude__ = {..., 'geometry', 'locked', 'frozen', 'movable', 'resizable', 'text'}

	__defaults__ = {
		'margins':   ('11%', '11%', '11%', '11%'),
		'movable':   False,
		'resizable': False,
		'locked':    True
	}

	def __init__(self, *args, **kwargs):
		Label.__init__(self, *args, **kwargs)
		self.locked = DefaultTrue
		self.movable = DefaultFalse
		self.resizable = DefaultFalse
		self.setFlag(QGraphicsItem.ItemIsSelectable, False)
		self.setFlag(QGraphicsItem.ItemIsFocusable, False)
		self.setAcceptedMouseButtons(Qt.NoButton)

	def contextMenuEvent(self, event):
		event.ignore()
		return

	def unlock(self):
		self.setFlag(QGraphicsItem.ItemIsMovable, True)
		self.setFlag(QGraphicsItem.ItemIsSelectable, True)
		self.setFlag(QGraphicsItem.ItemIsFocusable, True)
		self.resizeHandles.setEnabled(True)
		self.resizeHandles.updatePosition(self.rect())

	def lock(self):
		self.setFlag(QGraphicsItem.ItemIsMovable, False)
		self.setFlag(QGraphicsItem.ItemIsSelectable, False)
		self.setFlag(QGraphicsItem.ItemIsFocusable, False)
		self.resizeHandles.setEnabled(False)


class HiddenLineEdit(QLineEdit):
	parent: 'EditableLabel'

	def __init__(self, parent, *args, **kwargs):
		self.parent = parent
		super(HiddenLineEdit, self).__init__(*args, **kwargs)
		self.setVisible(False)

	def paintEvent(self, event) -> None:
		pass

	def focusOutEvent(self, event):
		self.parent.setFocus()
		self.parent.doneEditing()
		super(HiddenLineEdit, self).focusOutEvent(event)

	def focusInEvent(self, event):
		super(HiddenLineEdit, self).focusInEvent(event)


class EditableLabel(Label, tag='text'):


	def __init__(self, *args, **kwargs):
		self._manualValue = None
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.ItemIsSelectable, True)

		self.setAcceptDrops(True)
		self.setAcceptHoverEvents(not True)

	@classmethod
	def validate(cls, item: dict, context=None) -> bool:
		panelValidation = super(EditableLabel, cls).validate(item)
		return panelValidation and 'text' in item

	def focusInEvent(self, event):
		super(EditableLabel, self).focusInEvent(event)

	def focusOutEvent(self, event):
		super(EditableLabel, self).focusOutEvent(event)

	def dragEnterEvent(self, event):
		if event.mimeData().hasText():
			event.accept()
			self.__text = self.text
			self.text = event.mimeData().text()
		else:
			event.ignore()

	def dragLeaveEvent(self, event):
		self.text = self.__text
		event.accept()

	def dropEvent(self, event):
		self.text = event.mimeData().text()
		event.accept()

	def cursorPositionChanged(self):
		self.textBox.refresh()

	def textChanged(self, text: str):
		self.textBox.value = text

	def mouseDoubleClickEvent(self, event):
		self.edit()

	def doneEditing(self):
		self.clearFocus()
		self.text = self.text.strip()
		if len(self.text) == 0:
			self._manualValue = False
		else:
			self._manualValue = True

	@property
	def text(self):
		return self.textBox.text

	@text.setter
	def text(self, value):
		self.textBox.value = value

	@cached_property
	def contextMenu(self):
		return EditableLabelContextMenu(self)

	def edit(self):
		self.update()
		self.setFocus(Qt.MouseFocusReason)

	def delete(self):
		super(EditableLabel, self).delete()


class TitleLabel(NonInteractiveLabel, defaultText='-'):
	deletable = False

	__exclude__ = {'geometry', 'locked', 'frozen', 'movable', 'resizable'}

	__defaults__ = {
		'weight': FontWeight.Light,
		'color': '$muted',
		'font': '$display',
	}

	def __init__(self, *args, **kwargs):
		kwargs['geometry'] = Geometry(surface=self, size=(1, 0.2), position=Position(0, 0), absolute=False, snapping=False)
		super().__init__(*args, **kwargs)
		self.textBox._scaleType = ScaleType.auto

	@StateProperty(default=..., sortOrder=0, dependencies={'geometry', 'margins'}, repr=True)
	def text(self) -> str:
		...

	@text.setter
	def text(self, value: str):
		self.textBox.setTextAccessor(None)
		Label.text.__set__(self, value)

	@text.encode
	def text(self, value):
		return list(self.textBox.alternates) or value

	@text.condition
	def text(self):
		return not self.allowDynamicUpdate()

	@StateProperty(default=None, sortOrder=1, dependencies={'geometry', 'margins'}, repr=True)
	def icon(self) -> Icon | None:
		...

	@icon.setter
	def icon(self, value: Icon | None):
		self.textBox.setTextAccessor(None)
		Label.icon.fset(self, value)

	def allowDynamicUpdate(self) -> bool:
		return super().allowDynamicUpdate() and self.textBox.allow_dynamic_value

	@property
	def isEmpty(self) -> bool:
		return False
