"""Тести теми — перевіряють перемикання та QSS.

Пропускаються, якщо PyQt6/GUI недоступні.
"""
import pytest

try:
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    PYQT_AVAILABLE = True
except Exception:
    PYQT_AVAILABLE = False

pytestmark = pytest.mark.skipif(
    not PYQT_AVAILABLE,
    reason="PyQt6 або графічні бібліотеки недоступні"
)


def test_theme_default():
    """За замовчуванням світла тема."""
    from core.ui_theme import DEFAULT_THEME
    assert DEFAULT_THEME == "light"


def test_theme_palettes_exist():
    """Палітри для обох тем існують."""
    from core.ui_theme import PALETTES
    assert "light" in PALETTES
    assert "dark" in PALETTES
    assert "BG" in PALETTES["light"]
    assert "BG" in PALETTES["dark"]


def test_theme_colors_different():
    """Кольори світлої і темної теми різні."""
    from core.ui_theme import PALETTES
    assert PALETTES["light"]["BG"] != PALETTES["dark"]["BG"]
    assert PALETTES["light"]["TEXT"] != PALETTES["dark"]["TEXT"]


def test_qss_tokens_replaced():
    """QSS токени замінюються на кольори."""
    from core.ui_theme import _render_qss
    qss = _render_qss("#00a9e0", "light")
    assert "@BG@" not in qss
    assert "@TEXT@" not in qss
    assert "@SURFACE@" not in qss


def test_qss_light_has_light_colors():
    """Світла тема має світлі кольори."""
    from core.ui_theme import _render_qss, PALETTES
    qss = _render_qss("#00a9e0", "light")
    assert PALETTES["light"]["BG"] in qss


def test_qss_dark_has_dark_colors():
    """Темна тема має темні кольори."""
    from core.ui_theme import _render_qss, PALETTES
    qss = _render_qss("#00a9e0", "dark")
    assert PALETTES["dark"]["BG"] in qss
