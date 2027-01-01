"""Design system: tokens (colors, type, spacing on a 4 px grid, radii), light and dark palettes,
one stylesheet built from the tokens, and theme-aware icons (QtAwesome Phosphor, MIT).

Widgets choose a look with dynamic properties instead of ad-hoc styles, e.g.
``button.setProperty("variant", "primary")`` or ``label.setProperty("role", "h1")``, so the
whole app stays consistent and a theme switch restyles everything at once.

The theme follows Windows (light/dark) unless the user picks one in Settings.
"""

import weakref
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

SPACE = 4  # grid unit (px)
RADIUS = 8
RADIUS_SMALL = 6
FONT_FAMILY = "Segoe UI Variable Text, Segoe UI, Inter, Helvetica Neue, Arial"


@dataclass(frozen=True)
class Palette:
    name: str
    window: str  # page background
    surface: str  # cards, inputs
    sidebar: str
    raised: str  # hover on surfaces, table headers
    border: str
    border_strong: str
    text: str
    text2: str  # secondary text
    muted: str  # placeholders, disabled
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str  # selected background
    on_accent: str
    danger: str
    danger_hover: str
    danger_soft: str
    success: str
    success_soft: str
    warn_bg: str
    warn_text: str
    warn_border: str


LIGHT = Palette(
    "light", window="#F4F5F7", surface="#FFFFFF", sidebar="#ECEEF2", raised="#F7F8FA",
    border="#E1E4E9", border_strong="#C9CED6", text="#1D2127", text2="#59616C",
    muted="#8D949E", accent="#2F6BE8", accent_hover="#295FD0", accent_pressed="#2353B8",
    accent_soft="#E5EDFC", on_accent="#FFFFFF", danger="#C8372D", danger_hover="#B12F26",
    danger_soft="#FCEBE9", success="#1D7F3B", success_soft="#E4F3E8", warn_bg="#FFF5D9",
    warn_text="#6A4D00", warn_border="#F1D78E",
)  # fmt: skip
DARK = Palette(
    "dark", window="#15171B", surface="#1D2026", sidebar="#191B20", raised="#242830",
    border="#2C3038", border_strong="#3B414C", text="#E7E9EC", text2="#A5ACB6",
    muted="#737B86", accent="#5C8DFF", accent_hover="#7299FF", accent_pressed="#4B7BEE",
    accent_soft="#223355", on_accent="#FFFFFF", danger="#F0675C", danger_hover="#F47F75",
    danger_soft="#3B2222", success="#4CC46F", success_soft="#1D3325", warn_bg="#342C14",
    warn_text="#F1D58A", warn_border="#5A4A1C",
)  # fmt: skip


SVG = {
    "check": "<path d='M3.5 8.5l3 3 6-7' fill='none' stroke='{c}' stroke-width='2' "
             "stroke-linecap='round' stroke-linejoin='round'/>",
    "dot": "<circle cx='8' cy='8' r='3.5' fill='{c}'/>",
    "down": "<path d='M4 6l4 4 4-4' fill='none' stroke='{c}' stroke-width='1.6' "
            "stroke-linecap='round' stroke-linejoin='round'/>",
    "up": "<path d='M4 10l4-4 4 4' fill='none' stroke='{c}' stroke-width='1.6' "
          "stroke-linecap='round' stroke-linejoin='round'/>",
}  # fmt: skip


def asset(name: str, color: str) -> str:
    """Path (forward slashes, for QSS ``url()``) of a small SVG in ``color``, made on demand
    in the project cache: QSS can only draw check marks and arrows from image files. In
    quotes there: a user folder like "José" or "O'Brien" made Qt drop the whole style sheet
    (2026-12-24)."""
    from steno_dictation._paths import CACHE_DIR

    path = CACHE_DIR / "gui" / "assets" / f"{name}-{color.lstrip('#').lower()}.svg"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
            + SVG[name].format(c=color)
            + "</svg>",
            encoding="utf-8",
        )
    return path.as_posix()


def stylesheet(p: Palette) -> str:
    s, r, rs = SPACE, RADIUS, RADIUS_SMALL
    check, dot = asset("check", p.on_accent), asset("dot", p.accent)
    down, up, down_muted = asset("down", p.text2), asset("up", p.text2), asset("down", p.muted)
    return f"""
* {{ outline: 0; }}
QWidget {{ color: {p.text}; font-size: 10pt; }}
QMainWindow, QWidget#page, QScrollArea, QScrollArea > QWidget > QWidget#pageBody,
QStackedWidget {{ background: {p.window}; }}
QToolTip {{ background: {p.surface}; color: {p.text}; border: 1px solid {p.border_strong};
           padding: {s}px {2 * s}px; border-radius: {rs}px; }}

/* --- type --------------------------------------------------------------------------------- */
QLabel[role="h1"] {{ font-size: 17pt; font-weight: 600; }}
QLabel[role="h2"] {{ font-size: 12pt; font-weight: 600; }}
QLabel[role="subtitle"] {{ color: {p.text2}; font-size: 10.5pt; }}
QLabel[role="caption"], QCheckBox[role="caption"] {{ color: {p.text2}; font-size: 9pt; }}
QLabel[role="muted"] {{ color: {p.muted}; }}
QLabel[role="label"] {{ color: {p.text2}; font-size: 9pt; font-weight: 600; }}
QLabel[role="brand"] {{ font-size: 12.5pt; font-weight: 700; }}
QLabel[role="metric"] {{ font-size: 15pt; font-weight: 600; }}
QLabel[tone="success"] {{ color: {p.success}; }}
QLabel[tone="danger"] {{ color: {p.danger}; }}
QLabel[tone="warn"] {{ color: {p.warn_text}; }}

/* --- sidebar ------------------------------------------------------------------------------ */
QFrame#sidebar {{ background: {p.sidebar}; border-right: 1px solid {p.border}; }}
QScrollArea#sidescroll, QWidget#sideBody {{ background: transparent; }}
QPushButton#nav {{ text-align: left; padding: {2 * s}px {3 * s}px; border: none;
                  border-radius: {rs}px; background: transparent; color: {p.text2};
                  font-size: 10.5pt; }}
QPushButton#nav:hover {{ background: {p.raised}; color: {p.text}; }}
QPushButton#nav:checked {{ background: {p.accent_soft}; color: {p.accent}; font-weight: 600; }}
QPushButton#nav:disabled {{ color: {p.muted}; }}

/* --- cards and banners -------------------------------------------------------------------- */
QFrame#card {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {r}px; }}
QFrame#card QLabel, QFrame#card QCheckBox, QFrame#card QRadioButton {{ background: transparent; }}
QFrame#row {{ background: {p.raised}; border: 1px solid {p.border}; border-radius: {rs}px; }}
QFrame#row QLabel, QFrame#row QCheckBox {{ background: transparent; }}
QFrame#banner[tone="warn"] {{ background: {p.warn_bg}; border: 1px solid {p.warn_border};
                             border-radius: {rs}px; }}
QFrame#banner[tone="warn"] QLabel {{ color: {p.warn_text}; background: transparent; }}
QFrame#banner[tone="info"] {{ background: {p.accent_soft}; border: none; border-radius: {rs}px; }}
QFrame#banner[tone="info"] QLabel {{ color: {p.text}; background: transparent; }}
QFrame#banner[tone="danger"] {{ background: {p.danger_soft}; border: none;
                               border-radius: {rs}px; }}
QFrame#banner[tone="danger"] QLabel {{ color: {p.danger}; background: transparent; }}
QFrame#divider {{ background: {p.border}; max-height: 1px; min-height: 1px; border: none; }}

/* --- buttons ------------------------------------------------------------------------------ */
QPushButton, QToolButton {{ background: {p.surface}; border: 1px solid {p.border_strong};
    border-radius: {rs}px; padding: {int(1.5 * s)}px {3 * s}px; min-height: {5 * s}px; }}
QPushButton:hover, QToolButton:hover {{ background: {p.raised}; border-color: {p.muted}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {p.border}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {p.muted}; border-color: {p.border}; }}
QPushButton[variant="primary"] {{ background: {p.accent}; border: 1px solid {p.accent};
    color: {p.on_accent}; font-weight: 600; padding: {2 * s}px {4 * s}px; }}
QPushButton[variant="primary"]:hover {{ background: {p.accent_hover}; }}
QPushButton[variant="primary"]:pressed {{ background: {p.accent_pressed}; }}
QPushButton[variant="primary"]:disabled {{ background: {p.border}; border-color: {p.border};
    color: {p.muted}; }}
QPushButton[variant="hero"] {{ background: {p.accent}; border: 1px solid {p.accent};
    color: {p.on_accent}; font-weight: 600; font-size: 11.5pt; border-radius: {r}px;
    padding: {3 * s}px {6 * s}px; min-height: {8 * s}px; }}
QPushButton[variant="hero"]:hover {{ background: {p.accent_hover}; }}
QPushButton[variant="hero"]:pressed {{ background: {p.accent_pressed}; }}
QPushButton[variant="hero"]:disabled {{ background: {p.border}; border-color: {p.border};
    color: {p.muted}; }}
QPushButton[variant="danger"] {{ background: {p.danger}; border: 1px solid {p.danger};
    color: {p.on_accent}; font-weight: 600; }}
QPushButton[variant="danger"]:hover {{ background: {p.danger_hover}; }}
QPushButton[variant="ghost"], QToolButton[variant="ghost"] {{ background: transparent;
    border: 1px solid transparent; color: {p.text2}; }}
QPushButton[variant="ghost"]:hover, QToolButton[variant="ghost"]:hover {{
    background: {p.raised}; color: {p.text}; }}
QPushButton[variant="toggle"] {{ background: transparent; color: {p.text2};
    border: 1px solid {p.border_strong}; border-radius: {3 * s}px; padding: 2px 12px; }}
QPushButton[variant="toggle"]:hover {{ background: {p.raised}; color: {p.text}; }}
QPushButton[variant="toggle"]:checked {{ background: {p.accent_soft}; color: {p.accent};
    border-color: {p.accent}; font-weight: 600; }}
QPushButton[variant="tile"] {{ background: {p.surface}; border: 1px solid {p.border_strong};
    border-radius: {r}px; padding: 0; text-align: left; }}
QPushButton[variant="tile"]:hover {{ background: {p.raised}; }}
QPushButton[variant="tile"]:checked {{ background: {p.accent_soft};
    border: 2px solid {p.accent}; }}
QPushButton[variant="tile"]:focus {{ border-color: {p.accent}; }}
QPushButton[variant="tile"] QLabel {{ background: transparent; }}
QPushButton[variant="link"] {{ background: transparent; border: none; color: {p.accent};
    padding: 0; min-height: 0; text-align: left; }}
QPushButton[variant="link"]:hover {{ text-decoration: underline; }}
QPushButton[variant="update"] {{ background: {p.accent_soft}; border: none; color: {p.accent};
    font-weight: 600; padding: 2px {3 * s}px; min-height: 0; margin-right: {2 * s}px; }}
QPushButton[variant="update"]:hover {{ background: {p.raised}; }}
QPushButton#chip, QFrame#chip {{ background: {p.accent_soft}; border: none;
    border-radius: {3 * s}px; }}
QFrame#chip[tone="danger"] {{ background: {p.danger_soft}; }}
QFrame#chip[tone="warn"] {{ background: {p.warn_bg}; border: 1px solid {p.warn_border}; }}
QFrame#chip QLabel {{ background: transparent; }}
QFrame#chip QToolButton {{ background: transparent; border: none; padding: 0; min-height: 0; }}
QFrame#chip QLineEdit {{ background: {p.surface}; border: none; border-radius: {s}px;
    padding: 0; min-height: 0; font-size: 9pt; }}

/* --- inputs ------------------------------------------------------------------------------- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {p.surface}; border: 1px solid {p.border_strong}; border-radius: {rs}px;
    padding: {int(1.5 * s)}px {2 * s}px; selection-background-color: {p.accent};
    selection-color: {p.on_accent}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ min-height: {5 * s}px; }}
QAbstractSpinBox QLineEdit {{ border: none; padding: 0; min-height: 0; background: transparent; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {p.accent}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled {{ color: {p.muted}; background: {p.raised}; border-color: {p.border}; }}
QPlainTextEdit[readOnly="true"] {{ background: {p.raised}; }}
QPlainTextEdit#script {{ font-family: Cascadia Mono, Consolas, monospace; font-size: 10.5pt;
    padding: {3 * s}px; line-height: 150%; }}
QComboBox::drop-down {{ border: none; width: {6 * s}px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.border_strong};
    selection-background-color: {p.accent_soft}; selection-color: {p.text}; padding: {s}px; }}
QCheckBox, QRadioButton {{ spacing: {2 * s}px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {p.border_strong};
    border-radius: 4px; background: {p.surface}; }}
QCheckBox::indicator:hover {{ border-color: {p.accent}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent};
    image: url("{check}"); }}
QCheckBox::indicator:disabled {{ background: {p.raised}; border-color: {p.border}; }}
QCheckBox::indicator:checked:disabled {{ background: {p.muted}; border-color: {p.muted}; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {p.border_strong};
    border-radius: 8px; background: {p.surface}; }}
QRadioButton::indicator:hover {{ border-color: {p.accent}; }}
QRadioButton::indicator:checked {{ border-color: {p.accent}; image: url("{dot}"); }}
QComboBox::down-arrow {{ image: url("{down}"); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url("{down_muted}"); }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{up}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{down}"); width: 10px;
    height: 10px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border;
    subcontrol-position: top right; width: 18px; border: none; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border;
    subcontrol-position: bottom right; width: 18px; border: none; }}

/* --- lists, tables, splitters, progress, scrollbars --------------------------------------- */
QListWidget {{ background: transparent; border: none; }}
QListWidget::item {{ border-radius: {rs}px; padding: {2 * s}px; margin: 1px 0; }}
QListWidget::item:hover {{ background: {p.raised}; }}
QListWidget::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
QTableWidget {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {rs}px;
    gridline-color: {p.border}; selection-background-color: {p.accent_soft};
    selection-color: {p.text}; }}
QHeaderView::section {{ background: {p.raised}; color: {p.text2}; border: none;
    border-bottom: 1px solid {p.border}; padding: {2 * s}px; font-weight: 600; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {p.border}; }}
QProgressBar {{ background: {p.border}; border: none; border-radius: 3px; max-height: 6px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 3px; }}
QSlider::groove:horizontal {{ height: 4px; background: {p.border}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p.accent}; width: 14px; height: 14px;
    margin: -5px 0; border-radius: 7px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.border_strong}; border-radius: 3px;
    min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {p.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.border_strong}; border-radius: 3px;
    min-width: 32px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* --- status bar, docks, menus ------------------------------------------------------------- */
QFrame#runbar {{ background: {p.surface}; border-top: 1px solid {p.border}; }}
QFrame#runpanel {{ background: {p.accent_soft}; border-top: 1px solid {p.border}; }}
QFrame#runpanel QLabel {{ background: transparent; }}
QFrame#runpanel QProgressBar {{ max-height: 10px; min-height: 10px; border-radius: 5px;
    background: {p.surface}; }}
QFrame#runpanel QProgressBar::chunk {{ border-radius: 5px; }}
QLabel[role="step"] {{ color: {p.muted}; padding: 2px {2 * s}px; border-radius: {rs}px; }}
QLabel[role="step"][state="done"] {{ color: {p.success}; }}
QFrame#runpanel QLabel[role="step"][state="current"] {{ color: {p.on_accent};
    background: {p.accent}; font-weight: 600; }}
QFrame#runbar QLabel {{ background: transparent; }}
QDockWidget {{ titlebar-close-icon: none; font-weight: 600; }}
QDockWidget::title {{ background: {p.sidebar}; padding: {2 * s}px {3 * s}px;
    border-bottom: 1px solid {p.border}; text-align: left; }}
QDockWidget > QWidget {{ background: {p.surface}; }}
QMenuBar {{ background: {p.window}; }}
QMenuBar::item {{ padding: {s}px {3 * s}px; border-radius: {rs}px; }}
QMenuBar::item:selected {{ background: {p.raised}; }}
QMenu {{ background: {p.surface}; border: 1px solid {p.border_strong}; padding: {s}px; }}
QMenu::item {{ padding: {int(1.5 * s)}px {6 * s}px {int(1.5 * s)}px {3 * s}px;
    border-radius: {rs}px; }}
QMenu::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: {s}px {2 * s}px; }}
QTextBrowser {{ background: {p.surface}; border: none; }}
"""


def qpalette(p: Palette) -> QPalette:
    pal = QPalette()
    c = QColor
    for role, value in (
        (QPalette.ColorRole.Window, p.window), (QPalette.ColorRole.WindowText, p.text),
        (QPalette.ColorRole.Base, p.surface), (QPalette.ColorRole.AlternateBase, p.raised),
        (QPalette.ColorRole.Text, p.text), (QPalette.ColorRole.Button, p.surface),
        (QPalette.ColorRole.ButtonText, p.text), (QPalette.ColorRole.Highlight, p.accent),
        (QPalette.ColorRole.HighlightedText, p.on_accent), (QPalette.ColorRole.Link, p.accent),
        (QPalette.ColorRole.ToolTipBase, p.surface), (QPalette.ColorRole.ToolTipText, p.text),
        (QPalette.ColorRole.PlaceholderText, p.muted), (QPalette.ColorRole.Mid, p.border),
    ):  # fmt: skip
        pal.setColor(role, c(value))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText,
                 QPalette.ColorRole.ButtonText):  # fmt: skip
        pal.setColor(QPalette.ColorGroup.Disabled, role, c(p.muted))
    return pal


class Theme(QObject):
    """The app's current theme. ``changed`` fires after a switch (icons re-render)."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.mode = "system"  # system / light / dark
        self.palette = LIGHT
        self._icons: list[tuple[weakref.ref, str, str, str]] = []
        self._shown: Palette | None = None  # what the app's stylesheet was made from
        self._soon: QTimer | None = None

    def resolve(self) -> Palette:
        if self.mode in ("light", "dark"):
            return LIGHT if self.mode == "light" else DARK
        app = QApplication.instance()
        scheme = app.styleHints().colorScheme() if app else Qt.ColorScheme.Unknown
        return DARK if scheme == Qt.ColorScheme.Dark else LIGHT

    def apply(self, mode: str | None = None) -> None:
        app = QApplication.instance()
        if mode:
            self.mode = mode
        self.palette = self.resolve()
        if self.palette is self._shown and app.styleSheet():
            return  # it looks like this already; restyling every widget takes about a second
        if self._shown is None:
            app.setStyle("Fusion")  # draws consistently with a stylesheet on every platform
        self._shown = self.palette
        font = QFont()
        font.setFamilies([f.strip() for f in FONT_FAMILY.split(",")])
        font.setPointSizeF(10)
        app.setFont(font)
        app.setPalette(qpalette(self.palette))
        app.setStyleSheet(stylesheet(self.palette))
        self._refresh_icons()
        self.changed.emit()

    def apply_soon(self, mode: str) -> None:
        """``apply`` after a moment, for a click: of several quick ones, only the last counts
        (each would freeze the window for about a second)."""
        self.mode = mode
        if self._soon is None:
            self._soon = QTimer(self, singleShot=True, interval=100)
            self._soon.timeout.connect(self.apply)
        self._soon.start()

    # --- icons --------------------------------------------------------------------------------
    def color(self, role: str) -> str:
        return getattr(self.palette, role)

    def icon(self, name: str, role: str = "text2", active: str | None = None):
        """``active``: color when the (checkable) widget is on, e.g. the selected page."""
        import qtawesome as qta

        kw = {"color": self.color(role), "color_active": self.color(role)}
        if active:
            kw.update(color_on=self.color(active), color_on_active=self.color(active))
        return qta.icon(name, **kw)

    def bind_icon(self, widget, name: str, role: str = "text2", active: str | None = None):
        """Set ``widget``'s icon now and again after every theme change."""
        widget.setIcon(self.icon(name, role, active))
        if len(self._icons) > 400:  # rows are rebuilt often: drop entries for dead widgets
            self._icons = [e for e in self._icons if e[0]() is not None]
        self._icons.append((weakref.ref(widget), name, role, active or ""))

    def _refresh_icons(self) -> None:
        alive = []
        for ref, name, role, active in self._icons:
            w = ref()
            if w is None:
                continue
            try:
                w.setIcon(self.icon(name, role, active or None))
            except RuntimeError:  # deleted on the C++ side
                continue
            alive.append((ref, name, role, active))
        self._icons = alive


THEME = Theme()


def polish(widget, **props) -> None:
    """Set dynamic style properties and re-apply the stylesheet to the widget."""
    for k, v in props.items():
        widget.setProperty(k, v)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
