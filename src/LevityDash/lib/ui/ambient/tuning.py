"""Shared numbers for ambient styles, with no imports so the Qt-free model and the styles can both read them."""
#: The mood a style rests at with no data, or at the end of a stale fade: neither bad nor good, and still.
RESTING_MOOD = 0.45
#: Frames a second a style runs at unless it declares its own (and the board does not override it).
DEFAULT_FPS = 10.0
#: A style with no data is dimmed by this much of the night factor (`View.brightness`).
REST_DIM = 0.58
#: At night the light is this share of the day's brightness (`light.py` level 0 to 1).
NIGHT_FLOOR = 0.42
