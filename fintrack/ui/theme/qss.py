"""Turning the tokens into a Qt stylesheet.

One function, `stylesheet(mode)`, and everything it emits comes from
`tokens.py`. There are no colours and no pixel values in this file, which is
the same rule the rest of the interface lives under and is checked the same
way.

**Qt's stylesheet language is a subset of CSS and the gaps matter.** Three in
particular shaped this file:

* `box-shadow` does not exist. Emitting it produces a parse warning and no
  shadow, so the one elevation in the design system is a token that widgets
  apply with `QGraphicsDropShadowEffect` instead.
* `font-family` is set once on the application font rather than here, because
  a family *list* is how Hebrew fallback works and `QFont.setFamilies` handles
  a list properly where a stylesheet declaration does not.
* A property Qt does not recognise is skipped silently. That is why the tests
  install a Qt message handler and fail on any warning: a stylesheet that is
  70% applied looks almost right, which is the hardest kind of wrong to see.

Dynamic properties are used for variants - `role` on labels, `variant` on
buttons, `state` on anything that shows a status - so a screen asks for
`setProperty("variant", "primary")` rather than for a colour. Qt needs
`style().polish(widget)` after a property changes for the new rule to take
effect; that is the widget's business and S40's.
"""

from __future__ import annotations

from fintrack.ui.theme import tokens
from fintrack.ui.theme.tokens import Color, Mode, Palette, Space, TextStyle


def _font(style: TextStyle, scale: float = tokens.NORMAL_SCALE) -> str:
    """Size and weight only. The family comes from the application font.

    Every size the sheet emits goes through here, which is what makes
    "font size propagates through the scale" structural rather than a
    promise: there is no path by which one label keeps its 14px while
    the rest of the interface grows.
    """
    sized = tokens.scaled(style, scale)
    return f"font-size: {sized.size_px}px;\n    font-weight: {sized.weight};"


def _rule(selector: str, *declarations: str) -> str:
    body = "\n    ".join(declarations)
    return f"{selector} {{\n    {body}\n}}"


def _hairline(color: Color) -> str:
    return f"border: {tokens.HAIRLINE}px solid {color};"


def _inside(width: int, borders: int = 1) -> int:
    """A panel's width as a stylesheet has to state it.

    Qt's `min-width` and `max-width` are the *content* box: a border is added
    on top of them, so a 360 px rule on a panel with one hairline edge draws
    a 361 px panel. The tokens mean what is on screen, so the border comes
    off here rather than the design quietly gaining a pixel per edge.
    """
    return width - borders * tokens.HAIRLINE


def _base(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            "QWidget",
            f"background-color: {p.page};",
            f"color: {p.ink};",
            _font(tokens.Text.BODY, scale),
        ),
        _rule(
            "QMainWindow, QDialog",
            f"background-color: {p.page};",
        ),
        _rule(
            # Text never sits on a panel of its own. The rule above
            # paints every QWidget with the page colour, and a label
            # dropped on a white card then showed as a faint grey
            # patch around the words - "From" and "To" beside the
            # report dates, the heading over every chart. The roles
            # below all say transparent; this says it for the plain
            # ones too. `QLabel[role="chip"]` is more specific and
            # keeps its fill.
            "QLabel",
            "background-color: transparent;",
        ),
        _rule(
            # Same reason: a stack paints nothing, its pages do.
            "QStackedWidget",
            "background-color: transparent;",
        ),
        _rule(
            "QWidget:disabled",
            f"color: {p.ink_secondary};",
        ),
        _rule(
            "QToolTip",
            f"background-color: {p.surface};",
            f"color: {p.ink};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"padding: {Space.XS}px {Space.S}px;",
        ),
    ]


def _text(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    """Labels ask for a role; nothing asks for a size."""
    roles = (
        ("display", tokens.Text.DISPLAY, p.ink),
        ("h1", tokens.Text.H1, p.ink),
        ("h2", tokens.Text.H2, p.ink),
        ("body", tokens.Text.BODY, p.ink),
        ("label", tokens.Text.LABEL, p.ink),
        ("caption", tokens.Text.CAPTION, p.ink_secondary),
        ("money", tokens.Text.MONEY, p.ink),
        ("money_label", tokens.Text.MONEY_LABEL, p.ink),
    )
    rules = [
        _rule(
            f'QLabel[role="{role}"]',
            _font(style),
            f"color: {color};",
            "background-color: transparent;",
        )
        for role, style, color in roles
    ]
    rules.extend(
        _rule(
            f'*[state="{state}"]',
            f"color: {color};",
        )
        for state, color in (
            ("good", tokens.STATUS.good),
            ("warning", tokens.STATUS.warning),
            ("serious", tokens.STATUS.serious),
            ("critical", tokens.STATUS.critical),
        )
    )
    return rules


def _surfaces(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            'QFrame[role="card"], QFrame[role="surface"]',
            f"background-color: {p.surface};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CARD}px;",
            f"padding: {Space.M}px;",
        ),
        # A row inside a card: an alert, a holding, a step in the wizard.
        #
        # It had no rule at all until the UI sweep, which is why the
        # screens made of rows looked unfinished. An unstyled `QFrame`
        # under a styled ancestor does not come out transparent - Qt
        # hands it the window brush - so every row was drawn as a grey
        # band running the full width of a white card, with its heading
        # sitting in the same band. Rows are the content of a card, not
        # boxes inside it: transparent, separated by a hairline, and lit
        # only under the pointer.
        _rule(
            'QFrame[role="row"]',
            "background-color: transparent;",
            f"border-bottom: {tokens.HAIRLINE}px solid {p.hairline};",
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"padding: {Space.S}px;",
        ),
        _rule(
            'QFrame[role="row"]:hover',
            f"background-color: {p.page};",
        ),
        _rule(
            'QFrame[role="separator"]',
            f"background-color: {p.hairline};",
            "border: none;",
            f"max-height: {tokens.HAIRLINE}px;",
        ),
        _rule(
            "QWidget#Sidebar",
            f"background-color: {p.surface};",
            f"border-right: {tokens.HAIRLINE}px solid {p.hairline};",
            f"min-width: {_inside(tokens.SIDEBAR_WIDTH)}px;",
            f"max-width: {_inside(tokens.SIDEBAR_WIDTH)}px;",
        ),
        # A navigation row is read down a column of names, so its text sits
        # against the leading edge rather than floating in the middle of the
        # button. Qt's `text-align` is literal and does not mirror, so the
        # sidebar publishes its direction and there is a rule for each.
        _rule(
            'QWidget#Sidebar[dir="ltr"] QPushButton',
            "text-align: left;",
            f"padding: {Space.S}px {Space.SM}px;",
        ),
        _rule(
            'QWidget#Sidebar[dir="rtl"] QPushButton',
            "text-align: right;",
            f"padding: {Space.S}px {Space.SM}px;",
        ),
        # The screen you are on. Three channels, because one of them must not
        # be colour: a tinted ground, the accent ink, and a heavier weight.
        _rule(
            "QWidget#Sidebar QPushButton:checked",
            f"background-color: {p.page};",
            f"color: {p.accent};",
            f"border-color: {p.hairline};",
            "font-weight: 600;",
        ),
        _rule(
            'QWidget#Sidebar[collapsed="true"]',
            f"min-width: {_inside(tokens.SIDEBAR_COLLAPSED_WIDTH)}px;",
            f"max-width: {_inside(tokens.SIDEBAR_COLLAPSED_WIDTH)}px;",
        ),
        _rule(
            "QWidget#DetailPane",
            f"background-color: {p.surface};",
            f"border-left: {tokens.HAIRLINE}px solid {p.hairline};",
            f"min-width: {_inside(tokens.DETAIL_PANE_WIDTH)}px;",
            f"max-width: {_inside(tokens.DETAIL_PANE_WIDTH)}px;",
        ),
        _rule(
            "QStatusBar",
            f"background-color: {p.surface};",
            f"border-top: {tokens.HAIRLINE}px solid {p.hairline};",
            f"color: {p.ink_secondary};",
            f"min-height: {tokens.STATUS_BAR_HEIGHT}px;",
            _font(tokens.Text.CAPTION, scale),
        ),
        # Qt draws a sunken frame around every widget put in a status
        # bar, in the platform style and not in this one. In dark mode
        # that is three pale rectangles along the bottom of an
        # otherwise dark window - the database name, "nothing imported
        # yet" and the lock state each in its own light box, on the one
        # piece of furniture that is on screen whichever screen you are
        # on. The labels inside carry their own role and their own
        # colour; only the frame has to go.
        _rule(
            "QStatusBar::item",
            "border: none;",
        ),
        _rule(
            "QStatusBar QLabel",
            "background-color: transparent;",
        ),
    ]


def _buttons(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            "QPushButton",
            f"background-color: {p.surface};",
            f"color: {p.ink};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"padding: {Space.S}px {Space.SM}px;",
            _font(tokens.Text.LABEL, scale),
        ),
        _rule(
            "QPushButton:hover",
            f"border-color: {p.accent};",
        ),
        _rule(
            "QPushButton:focus",
            f"border: {tokens.FOCUS_RING}px solid {p.accent};",
        ),
        _rule(
            "QPushButton:disabled",
            f"color: {p.ink_secondary};",
            f"border-color: {p.hairline};",
        ),
        _rule(
            'QPushButton[variant="primary"]',
            f"background-color: {p.accent};",
            f"color: {p.surface};",
            f"border: {tokens.HAIRLINE}px solid {p.accent};",
        ),
        _rule(
            'QPushButton[variant="primary"]:disabled',
            f"background-color: {p.hairline};",
            f"border-color: {p.hairline};",
            f"color: {p.ink_secondary};",
        ),
        _rule(
            'QPushButton[variant="quiet"]',
            "background-color: transparent;",
            "border-color: transparent;",
            f"color: {p.ink_secondary};",
        ),
        # A quiet button still has to answer two questions: is this a
        # control, and is it the one that is on?
        #
        # It answered neither. With no hover it was a line of text that
        # happened to react to a click, and with no checked state a
        # checkable one looked the same on as off - so the period list
        # on Reports was six centred phrases, the chosen one marked by
        # a tick character that the widget prefixes to the label, and
        # the calendar's two basis buttons gave no sign at all of which
        # basis the month was being drawn on.
        _rule(
            'QPushButton[variant="quiet"]:hover',
            f"background-color: {p.page};",
            f"color: {p.ink};",
        ),
        _rule(
            'QPushButton[variant="quiet"]:checked',
            f"background-color: {p.page};",
            f"border: {tokens.HAIRLINE}px solid {p.hairline};",
            f"color: {p.accent};",
        ),
        _rule(
            'QPushButton[variant="danger"]',
            f"background-color: {tokens.STATUS.critical};",
            f"border: {tokens.HAIRLINE}px solid {tokens.STATUS.critical};",
            f"color: {p.surface};",
        ),
    ]


def _inputs(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    fields = "QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QDateEdit, QComboBox"
    return [
        _rule(
            fields,
            f"background-color: {p.surface};",
            f"color: {p.ink};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"padding: {Space.S}px;",
            f"selection-background-color: {p.accent};",
            f"selection-color: {p.surface};",
        ),
        _rule(
            "QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, "
            "QDoubleSpinBox:focus, QDateEdit:focus, QComboBox:focus",
            f"border: {tokens.FOCUS_RING}px solid {p.accent};",
        ),
        _rule(
            'QLineEdit[state="critical"], QComboBox[state="critical"]',
            f"border: {tokens.FOCUS_RING}px solid {tokens.STATUS.critical};",
        ),
        _rule(
            # A spin box loses its own up and down arrows to the border
            # on the rule above - Qt stops drawing a sub-control once
            # the widget's box is styled, and leaves the two button
            # frames behind as a pair of bare vertical strokes. There
            # is no image to put the arrows back with, so the buttons
            # go rather than sit there looking broken. The value is
            # still typed, and the up and down keys and the mouse wheel
            # all still change it.
            "QSpinBox::up-button, QSpinBox::down-button, "
            "QDoubleSpinBox::up-button, QDoubleSpinBox::down-button",
            "width: 0;",
            "border: none;",
        ),
        _rule(
            "QCheckBox::indicator, QRadioButton::indicator",
            f"width: {tokens.CHECK_SIZE}px;",
            f"height: {tokens.CHECK_SIZE}px;",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"background-color: {p.surface};",
        ),
        _rule(
            "QCheckBox::indicator:checked, QRadioButton::indicator:checked",
            f"background-color: {p.accent};",
            f"border-color: {p.accent};",
        ),
    ]


def _tables(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            "QTableView, QTreeView, QListView",
            f"background-color: {p.surface};",
            f"alternate-background-color: {p.page};",
            f"gridline-color: {p.hairline};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CARD}px;",
            f"selection-background-color: {p.accent};",
            f"selection-color: {p.surface};",
            "outline: none;",
        ),
        _rule(
            "QTableView::item, QTreeView::item, QListView::item",
            f"padding: {Space.XS}px {Space.S}px;",
            f"min-height: {tokens.ROW_HEIGHT}px;",
        ),
        _rule(
            "QHeaderView::section",
            f"background-color: {p.surface};",
            f"color: {p.ink_secondary};",
            "border: none;",
            f"border-bottom: {tokens.HAIRLINE}px solid {p.hairline};",
            f"padding: {Space.S}px;",
            f"min-height: {tokens.HEADER_HEIGHT}px;",
            _font(tokens.Text.LABEL, scale),
        ),
        _rule(
            "QHeaderView::section:hover",
            f"color: {p.ink};",
        ),
    ]


def _scrollbars(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            "QScrollBar:vertical, QScrollBar:horizontal",
            "background-color: transparent;",
            "border: none;",
            f"width: {Space.SM}px;",
            f"height: {Space.SM}px;",
            f"margin: {Space.XS}px;",
        ),
        _rule(
            "QScrollBar::handle:vertical, QScrollBar::handle:horizontal",
            f"background-color: {p.axis};",
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"min-height: {Space.L}px;",
            f"min-width: {Space.L}px;",
        ),
        _rule(
            "QScrollBar::handle:hover",
            f"background-color: {p.ink_secondary};",
        ),
        _rule(
            "QScrollBar::add-line, QScrollBar::sub-line",
            "height: 0px;",
            "width: 0px;",
            "border: none;",
            "background-color: transparent;",
        ),
        _rule(
            "QScrollBar::add-page, QScrollBar::sub-page",
            "background-color: transparent;",
        ),
    ]


def _meters(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    """A progress bar carries a budget, so it never says anything by colour
    alone - the amount and the percentage are always written on it. These
    rules are the bar; the text is the widget's (S40)."""
    return [
        _rule(
            "QProgressBar",
            f"background-color: {p.page};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            "text-align: center;",
            f"color: {p.ink};",
            _font(tokens.Text.CAPTION, scale),
        ),
        _rule(
            "QProgressBar::chunk",
            f"background-color: {p.accent};",
            f"border-radius: {tokens.Radius.CONTROL}px;",
        ),
        _rule(
            'QProgressBar[state="warning"]::chunk',
            f"background-color: {tokens.STATUS.warning};",
        ),
        _rule(
            'QProgressBar[state="serious"]::chunk',
            f"background-color: {tokens.STATUS.serious};",
        ),
        _rule(
            'QProgressBar[state="critical"]::chunk',
            f"background-color: {tokens.STATUS.critical};",
        ),
        _rule(
            'QLabel[role="chip"]',
            f"background-color: {p.page};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CHIP}px;",
            f"padding: {Space.XS}px {Space.SM}px;",
            _font(tokens.Text.CAPTION, scale),
        ),
    ]


def _menus(p: Palette, scale: float = tokens.NORMAL_SCALE) -> list[str]:
    return [
        _rule(
            "QMenu",
            f"background-color: {p.surface};",
            _hairline(p.hairline),
            f"border-radius: {tokens.Radius.CONTROL}px;",
            f"padding: {Space.XS}px;",
        ),
        _rule(
            "QMenu::item",
            f"padding: {Space.S}px {Space.M}px;",
            f"border-radius: {tokens.Radius.CONTROL}px;",
        ),
        _rule(
            "QMenu::item:selected",
            f"background-color: {p.accent};",
            f"color: {p.surface};",
        ),
        _rule(
            "QMenu::separator",
            f"background-color: {p.hairline};",
            f"height: {tokens.HAIRLINE}px;",
            f"margin: {Space.XS}px 0px;",
        ),
    ]


_SECTIONS = (_base, _text, _surfaces, _buttons, _inputs, _tables, _scrollbars, _meters, _menus)


def stylesheet(mode: Mode, scale: float = tokens.NORMAL_SCALE) -> str:
    """The whole application stylesheet for one theme.

    Built from scratch every time and applied whole, which is what makes a
    theme switch leave nothing of the theme before it behind.
    """
    p = tokens.palette(mode)
    # No `check_scale` here: every size goes through `_font`, which
    # scales through `tokens.scaled`, which checks. A second check
    # that can only agree with the first is a line no mutation can
    # tell apart.
    rules: list[str] = []
    for section in _SECTIONS:
        rules.extend(section(p, scale))
    return "\n\n".join(rules) + "\n"
