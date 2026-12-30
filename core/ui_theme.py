"""
Спільна тема QuizForge (адмін-панель і клієнт): темна та світла.

Один QSS-шаблон `client/ui/styles.qss` з токенами @TOKEN@. Палітра обирається за темою,
акцент береться з config.json -> organization.accent_color. Вибір теми зберігається
у ui_prefs.json поруч із програмою (портативно, без реєстру).
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QFontDatabase, QPalette, QPixmap
from PyQt6.QtWidgets import QApplication, QTableWidgetItem, QWidget

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
QSS_PATH = ROOT / "client" / "ui" / "styles.qss"
DEFAULT_ACCENT = "#3b82f6"
DEFAULT_THEME = "light"
BASE_FONT_PX = 14
ATTACHED = "quizforgeTheme"  # позначка вікон, які оновлює set_theme()
THEMES = ("dark", "light")

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "BG": "#0B0F17", "INPUT": "#0F1520", "SURFACE": "#131A26", "BTN": "#1A2332", "BTN_HOVER": "#222E42",
        "BORDER": "#243044", "BORDER2": "#2F3D55", "BORDER3": "#3B4A63", "ROW_LINE": "#1C2636",
        "ROW_HOVER": "#1A2536", "SELECT": "#1B2D4D", "TEXT": "#E6EDF7", "STRONG": "#FFFFFF",
        "MUTED": "#9AA8BD", "DISABLED": "#6B7A93", "RING": "#5B6B85", "TEXT2": "#D5DEEC",
        "HINT_TEXT": "#DBEAFE", "INFO_BG": "#12305E", "INFO_FG": "#93C5FD", "WARN_BG": "#4A3A0C",
        "WARN_FG": "#FDE68A", "ERR_BG": "#4A1D22", "ERR_FG": "#FCA5A5", "ERR_HOVER": "#3A1D22",
        "ERR_BORDER": "#7F2A33", "ERR_ACCENT": "#F87171", "OK_BG": "#0F3D2E", "OK_FG": "#6EE7B7",
        "OK_DOT": "#34D399",
    },
    "light": {
        "BG": "#F4F6FA", "INPUT": "#FFFFFF", "SURFACE": "#FFFFFF", "BTN": "#FFFFFF", "BTN_HOVER": "#F1F5F9",
        "BORDER": "#E2E8F0", "BORDER2": "#CBD5E1", "BORDER3": "#94A3B8", "ROW_LINE": "#EEF2F7",
        "ROW_HOVER": "#F1F5F9", "SELECT": "#DBEAFE", "TEXT": "#0F172A", "STRONG": "#0B1220",
        "MUTED": "#64748B", "DISABLED": "#94A3B8", "RING": "#94A3B8", "TEXT2": "#334155",
        "HINT_TEXT": "#1E3A8A", "INFO_BG": "#DBEAFE", "INFO_FG": "#1D4ED8", "WARN_BG": "#FEF3C7",
        "WARN_FG": "#92400E", "ERR_BG": "#FEE2E2", "ERR_FG": "#B91C1C", "ERR_HOVER": "#FEE2E2",
        "ERR_BORDER": "#FCA5A5", "ERR_ACCENT": "#DC2626", "OK_BG": "#D1FAE5", "OK_FG": "#047857",
        "OK_DOT": "#059669",
    },
}

STATUS_COLORS: dict[str, dict[str, str]] = {
    "dark": {"ok": "#6EE7B7", "info": "#93C5FD", "warn": "#FDE68A", "bad": "#FCA5A5", "muted": "#B4C0D4"},
    "light": {"ok": "#047857", "info": "#1D4ED8", "warn": "#B45309", "bad": "#B91C1C", "muted": "#475569"},
}


class _Bus(QObject):
    changed = pyqtSignal(str)


bus = _Bus()
_state: dict = {"app": None, "accent": DEFAULT_ACCENT, "theme": DEFAULT_THEME}


def _prefs_path() -> Path:
    base = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
    return base / "ui_prefs.json"


def _load_pref() -> str | None:
    try:
        data = json.loads(_prefs_path().read_text(encoding="utf-8"))
        theme = data.get("theme")
        return theme if theme in THEMES else None
    except (OSError, ValueError):
        return None


def _save_pref(theme: str) -> None:
    try:
        _prefs_path().write_text(json.dumps({"theme": theme}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        logger.warning("Не вдалося зберегти налаштування теми")


def current_theme() -> str:
    return _state["theme"]


def _shade(hex_color: str, factor: float) -> str:
    c = QColor(hex_color)
    if not c.isValid():
        c = QColor(DEFAULT_ACCENT)
    return c.lighter(int(factor * 100)).name() if factor >= 1 else c.darker(int(100 / max(factor, 0.01))).name()


def _luminance(color: QColor) -> float:
    def linear(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * linear(color.redF()) + 0.7152 * linear(color.greenF()) + 0.0722 * linear(color.blueF())


def button_accent(accent: str) -> str:
    """Акцент, затемнений настільки, щоб білий текст на кнопці читався (контраст від 4.5)."""
    color = QColor(accent)
    while 1.05 / (_luminance(color) + 0.05) < 4.5:
        color = QColor(color.darker(104).name())  # округлення до hex може зменшити контраст
    return color.name()


def _load_fonts(app: QApplication) -> None:
    family = None
    for path in sorted((ROOT / "fonts").glob("Inter*.[ot]tf")):
        fid = QFontDatabase.addApplicationFont(str(path))
        if fid != -1 and not family:
            fams = QFontDatabase.applicationFontFamilies(fid)
            family = fams[0] if fams else None
    font = QFont(family or "Segoe UI")
    font.setPixelSize(BASE_FONT_PX)
    app.setFont(font)


def _write_icons(accent: str, theme: str) -> str:
    pal = PALETTES[theme]
    acc = QColor(accent).name()
    btn = button_accent(accent)
    ring, bg, chevron = pal["RING"], pal["INPUT"], pal["MUTED"]
    icons = {
        "radio-off": f'<circle cx="10" cy="10" r="8" fill="{bg}" stroke="{ring}" stroke-width="2"/>',
        "radio-off-hover": f'<circle cx="10" cy="10" r="8" fill="{bg}" stroke="{acc}" stroke-width="2"/>',
        "radio-on": f'<circle cx="10" cy="10" r="8" fill="{bg}" stroke="{acc}" stroke-width="2"/><circle cx="10" cy="10" r="4.5" fill="{acc}"/>',
        "check-off": f'<rect x="1" y="1" width="18" height="18" rx="5" fill="{bg}" stroke="{ring}" stroke-width="2"/>',
        "check-off-hover": f'<rect x="1" y="1" width="18" height="18" rx="5" fill="{bg}" stroke="{acc}" stroke-width="2"/>',
        "check-on": f'<rect x="1" y="1" width="18" height="18" rx="5" fill="{btn}" stroke="{btn}" stroke-width="2"/>'
                    '<path d="M5.5 10.5l3 3 6-6.5" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    }
    folder = Path(tempfile.gettempdir()) / f"quizforge-ui-{theme}-{acc.lstrip('#')}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, body in icons.items():
            (folder / f"{name}.svg").write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" width="20" height="20">{body}</svg>',
                encoding="utf-8",
            )
        for name, d in (("chevron-down", "M2 4l4 4 4-4"), ("chevron-up", "M2 8l4-4 4 4")):
            (folder / f"{name}.svg").write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12" width="12" height="12">'
                f'<path d="{d}" fill="none" stroke="{chevron}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
                encoding="utf-8",
            )
    except OSError:
        logger.exception("Не вдалося створити іконки теми")
    return folder.as_posix()


def _palette(accent: str, theme: str) -> QPalette:
    """Кольори за замовчуванням для всього, що не описано в QSS."""
    pal, result = PALETTES[theme], QPalette()
    role = QPalette.ColorRole
    for name, key in ((role.Window, "BG"), (role.WindowText, "TEXT"), (role.Base, "INPUT"), (role.AlternateBase, "SURFACE"),
                      (role.Text, "TEXT"), (role.Button, "BTN"), (role.ButtonText, "TEXT"), (role.BrightText, "STRONG"),
                      (role.ToolTipBase, "BTN"), (role.ToolTipText, "TEXT"), (role.PlaceholderText, "MUTED")):
        result.setColor(name, QColor(pal[key]))
    result.setColor(role.Highlight, QColor(button_accent(accent)))
    result.setColor(role.HighlightedText, QColor("#FFFFFF"))
    for name in (role.WindowText, role.Text, role.ButtonText):
        result.setColor(QPalette.ColorGroup.Disabled, name, QColor(pal["DISABLED"]))
    return result


@lru_cache(maxsize=4)
def _render_qss(accent: str, theme: str) -> str:
    """Готовий QSS. Кеш потрібен, щоб перемикання теми не читало й не писало файлів."""
    qss = QSS_PATH.read_text(encoding="utf-8")
    soft = QColor(accent)
    tokens = {f"@{k}@": v for k, v in PALETTES[theme].items()}
    tokens.update({
        "@ACCENT@": accent,
        "@ACCENT_BTN@": button_accent(accent),
        "@ACCENT_HOVER@": _shade(accent, 1.12),
        "@ACCENT_PRESSED@": _shade(accent, 0.85),
        "@ACCENT_SOFT@": f"rgba({soft.red()},{soft.green()},{soft.blue()},{0x2E if theme == 'dark' else 0x1F})",
        "@ICONS@": _write_icons(accent, theme),
    })
    for key in sorted(tokens, key=len, reverse=True):
        qss = qss.replace(key, tokens[key])
    return qss


def apply_theme(app: QApplication, accent: str | None = None, default_theme: str = DEFAULT_THEME) -> None:
    """Застосовує тему. Збережений вибір користувача має пріоритет над default_theme (config.json)."""
    accent = accent if accent and QColor(accent).isValid() else DEFAULT_ACCENT
    if default_theme not in THEMES:
        default_theme = DEFAULT_THEME
    theme = _load_pref() or default_theme
    _state.update(app=app, accent=accent, theme=theme)
    _load_fonts(app)
    if not QSS_PATH.is_file():
        logger.warning("Файл стилів не знайдено: %s", QSS_PATH)
        return
    if app.style().name().lower() not in ("", "fusion"):
        app.setStyle("Fusion")  # однаковий вигляд скрізь; рідний стиль Windows довше оновлює віджети
    _apply(app, accent, theme)


def attach(window: QWidget) -> None:
    """Підключає вікно без батьківського віджета до теми. Дочірні вікна успадковують стиль самі.

    QSS ставимо на вікна, а не на QApplication: інакше Qt повторює оновлення для кожного рівня
    вкладеності й тема змінюється в кілька разів довше.
    """
    window.setProperty(ATTACHED, True)
    if _state["app"] is not None and QSS_PATH.is_file():
        window.setStyleSheet(_render_qss(_state["accent"], _state["theme"]))


def _apply(app: QApplication, accent: str, theme: str) -> None:
    app.setPalette(_palette(accent, theme))
    qss = _render_qss(accent, theme)
    for window in app.topLevelWidgets():
        if window.property(ATTACHED):
            window.setStyleSheet(qss)


def color(name: str) -> str:
    """Колір поточної палітри за назвою токена."""
    return _state["accent"] if name == "ACCENT" else PALETTES[_state["theme"]][name]


def set_theme(theme: str, persist: bool = True) -> None:
    if theme not in THEMES or theme == _state["theme"]:
        return
    app = _state["app"]
    if app is None or not QSS_PATH.is_file():
        return
    focused = app.focusWidget()
    _state["theme"] = theme
    _apply(app, _state["accent"], theme)
    if focused is not None:
        focused.setFocus()
    if persist:
        _save_pref(theme)
    bus.changed.emit(theme)


def toggle_theme() -> None:
    set_theme("light" if _state["theme"] == "dark" else "dark")


def logo_pixmap(name: str, size: int) -> QPixmap:
    """Логотип заввишки size; ширина за пропорціями файла."""
    path = ASSETS / name
    if _state["theme"] == "light":
        alt = ASSETS / f"{path.stem}-light{path.suffix}"
        if alt.is_file():
            path = alt
    pm = QPixmap(str(path))
    if pm.isNull():
        return pm
    # З урахуванням масштабу екрана Windows, інакше тонкі лінії логотипа розмиті
    ratio = _state["app"].devicePixelRatio() if _state["app"] else 1.0
    pm = pm.scaledToHeight(round(size * ratio), Qt.TransformationMode.SmoothTransformation)
    pm.setDevicePixelRatio(ratio)
    return pm


def repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _status_color(kind: str) -> QColor:
    pal = STATUS_COLORS[_state["theme"]]
    return QColor(pal.get(kind, pal["muted"]))


class SortItem(QTableWidgetItem):
    """Клітинка, що сортується за числом чи датою, а не за текстом."""

    def __init__(self, text: str = "", key=None) -> None:
        super().__init__(text)
        self.key = text.casefold() if key is None else key

    def __lt__(self, other) -> bool:
        try:
            return self.key < other.key
        except (AttributeError, TypeError):
            return super().__lt__(other)


def status_item(text: str, kind: str = "muted") -> SortItem:
    return colored_item(f"● {text}", kind)


def colored_item(text: str, kind: str, bold: bool = True, key=None) -> SortItem:
    item = SortItem(text, key)
    item.setForeground(QBrush(_status_color(kind)))
    if bold:
        font = item.font()
        font.setWeight(QFont.Weight.DemiBold)
        item.setFont(font)
    return item
