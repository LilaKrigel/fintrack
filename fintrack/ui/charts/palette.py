"""Which colour belongs to which entity, decided once and kept.

docs/DESIGN.md section 7: "Slots are assigned in fixed order and never
cycled... Colour follows the category, so changing a filter never repaints
the survivors."

Both halves of that are this module. The slots come from `series_color`,
which already refuses a ninth; what is added here is the memory. An
assignment is made from the entities a screen knows about, and every chart
on that screen asks the same object, so filtering a category out and back
in gets the same colour both times - and two charts side by side agree.

Nothing here imports Qt: a slot is a decision about data, and the only
thing a chart does with it is look up a token.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from fintrack.ui.theme.tokens import (
    MAX_SERIES,
    SCATTER_SERIES_LIMIT,
    Color,
    Mode,
    TokenError,
    series_color,
)

TOO_MANY: Final = (
    "there are {limit} colours and this is entity number {count} ({key}). "
    "Fold the smallest into Other with `fold_other`, or show small multiples"
)
"""docs/DESIGN.md section 7 gives both ways out, so the refusal names both."""


class PaletteError(ValueError):
    """More entities than there are colours to tell them apart with."""


class SlotAssignment:
    """Entity key to series slot, in the order the keys were first seen.

    Deliberately mutable and deliberately remembering: a chart that assigned
    colours from the series it was handed would give the first visible
    category slot 1, so hiding one category would repaint every other.
    """

    def __init__(self, keys: Iterable[str] = (), *, limit: int = MAX_SERIES) -> None:
        if not 1 <= limit <= MAX_SERIES:
            raise PaletteError(f"a palette has {MAX_SERIES} slots, not {limit}")
        self._limit = limit
        self._slots: dict[str, int] = {}
        for key in keys:
            self.slot_of(key)

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def keys(self) -> tuple[str, ...]:
        """The entities, in slot order."""
        return tuple(sorted(self._slots, key=self._slots.__getitem__))

    def knows(self, key: str) -> bool:
        return key in self._slots

    def slot_of(self, key: str) -> int:
        """This entity's slot, assigning the next one if it is new."""
        found = self._slots.get(key)
        if found is not None:
            return found
        if len(self._slots) >= self._limit:
            raise PaletteError(
                TOO_MANY.format(limit=self._limit, count=len(self._slots) + 1, key=key)
            )
        slot = len(self._slots) + 1
        self._slots[key] = slot
        return slot

    def color_of(self, key: str, mode: Mode) -> Color:
        """The token for this entity in this theme.

        The slot is the same in both themes; only the hex behind it moves,
        which is what makes a chart recognisable after a theme switch.
        """
        return series_color(mode, self.slot_of(key))

    def fits(self, keys: Iterable[str]) -> bool:
        """Whether these entities can be drawn without folding anything."""
        wanted = {key for key in keys if key not in self._slots}
        return len(self._slots) + len(wanted) <= self._limit


def for_scatter(keys: Iterable[str] = ()) -> SlotAssignment:
    """The three-slot assignment the adjacent forms are capped at.

    docs/DESIGN.md section 7: past three series the palette cannot clear the
    all-pairs separation floor in a form where any two marks can sit next to
    each other, so scatter and bubble facet instead of adding a fourth.
    """
    return SlotAssignment(keys, limit=SCATTER_SERIES_LIMIT)


__all__ = [
    "MAX_SERIES",
    "SCATTER_SERIES_LIMIT",
    "PaletteError",
    "SlotAssignment",
    "TokenError",
    "for_scatter",
]
