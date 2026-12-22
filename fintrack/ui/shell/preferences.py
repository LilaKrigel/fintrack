"""Preferences that outlive a run, kept outside the encrypted database.

The same reasoning as the window geometry in `main_window.py`, and for the
same reason: the theme, the language and the text size have to be applied
before anything is unlocked, so they cannot live in a file that is not
open yet. A dark-mode user whose window flashed white until they typed
their passphrase would be told, every morning, that the setting had not
been saved.

**Nothing about anybody's money is allowed in here.** This file sits in the
registry on Windows and in a plain text file elsewhere, outside everything
the passphrase protects. `Settings` decides what a setting is; this only
stores what it is handed, and what it is handed is a theme name and a
number.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

from PySide6.QtCore import QSettings

PREFIX: Final = "preferences/"
"""Every key written through here is grouped under one heading.

So that this cannot collide with `window/geometry` or with the remembered
database path, which live in the same file and are not preferences.
"""


class QtSettings:
    """A `SettingsStore` over `QSettings`.

    The round trip is the whole of it, and the round trip is where this
    sort of adapter goes wrong: `QSettings` returns strings for
    everything on some platforms, so a `True` written here comes back as
    the string `"true"` and a font scale comes back as `"1.25"`. The
    reads below put the type back, guided by the type of the default the
    caller asked with - which is the only thing at this level that knows
    what the value was meant to be.
    """

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    def get(self, key: str, default: Any = None) -> Any:
        found = self._settings.value(PREFIX + key, None)
        if found is None:
            return default
        return _like(found, default)

    def set(self, key: str, value: Any) -> None:
        self._settings.setValue(PREFIX + key, value)
        self._settings.sync()

    def keys(self) -> Iterable[str]:
        return tuple(
            key[len(PREFIX) :] for key in self._settings.allKeys() if key.startswith(PREFIX)
        )


def _like(found: Any, default: Any) -> Any:
    """`found` as the same type as `default`, where that is possible.

    A value whose default is `None` is handed back untouched: there is
    nothing to guide the conversion, and guessing would turn the string
    "3" into a number for one setting and leave it a string for the next.
    """
    if default is None or isinstance(found, type(default)):
        return found
    if isinstance(default, bool):
        return found in (True, "true", "True", 1, "1")
    for cast in (int, float):
        if isinstance(default, cast):
            try:
                return cast(found)
            except (TypeError, ValueError):
                return default
    if isinstance(default, str):
        return str(found)
    return found


__all__ = ["PREFIX", "QtSettings"]
