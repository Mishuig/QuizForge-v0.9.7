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


@pytest.fixture
def theme(monkeypatch):
    from core import ui_theme
    monkeypatch.setattr(ui_theme, "_load_pref", lambda: None)
    monkeypatch.setattr(ui_theme, "_save_pref", lambda t: None)
    ui_theme.apply_theme(app, None, "light")
    yield ui_theme
    ui_theme.apply_theme(app, None, "light")


def test_config_theme_is_used(theme):
    theme.apply_theme(app, None, "dark")
    assert theme.current_theme() == "dark"
    theme.apply_theme(app, None, "невідома")
    assert theme.current_theme() == "light"


def test_switches_stay_in_sync(theme):
    """Перемикач у діалозі змінює й перемикач на екрані тесту."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from core.theme_switch import ThemePillSwitch
    first, second = ThemePillSwitch(), ThemePillSwitch()
    for switch in (first, second):
        switch.toggled.connect(lambda dark: theme.set_theme("dark" if dark else "light"))
    QTest.mouseClick(first, Qt.MouseButton.LeftButton)
    assert second.isDark()
    QTest.mouseClick(second, Qt.MouseButton.LeftButton)
    assert theme.current_theme() == "light"
    assert not first.isDark()


def test_icon_button_follows_theme_until_deleted(theme, monkeypatch):
    from PyQt6.QtTest import QTest
    from core import ui_kit
    calls = []
    original = ui_kit.IconButton._refresh_icon
    monkeypatch.setattr(ui_kit.IconButton, "_refresh_icon",
                        lambda self, *a: (calls.append(self._icon_name), original(self, *a)))
    button = ui_kit.icon_button("trash", "x")
    theme.set_theme("dark")
    assert calls == ["trash"] * 2  # створення і зміна теми
    button.deleteLater()
    QTest.qWait(50)
    theme.set_theme("light")
    assert len(calls) == 2


def test_attached_window_and_its_dialogs_follow_theme(theme):
    from PyQt6.QtWidgets import QMainWindow
    from core.dialogs import ThemedDialog

    window = QMainWindow()
    theme.attach(window)
    window.show()
    dialog = ThemedDialog(window, "Дочірній")
    dialog.show()
    for name in ("dark", "light"):
        theme.set_theme(name)
        app.processEvents()
        for widget in (window, dialog):
            assert widget.grab().toImage().pixelColor(3, 3).name().upper() == theme.PALETTES[name]["BG"]
    dialog.close()
    window.close()


def test_every_used_icon_exists():
    """Назва іконки в коді має відповідати файлу, інакше кнопка буде порожня."""
    import re
    from core.icons import ICON_DIR
    from core.ui_theme import ROOT

    names = set()
    for folder in ("admin", "core", "client"):
        for path in (ROOT / folder).glob("*.py"):
            names |= set(re.findall(r'icon_button\(\s*"([\w-]+)"', path.read_text(encoding="utf-8")))
    assert len(names) > 10
    assert not [n for n in names | {"eye", "eye-slash"} if not (ICON_DIR / f"{n}.svg").is_file()]


def test_password_eye():
    from PyQt6.QtWidgets import QLineEdit
    from core.ui_kit import PasswordEye

    edit = QLineEdit()
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    eye = PasswordEye(edit)
    eye.action.trigger()
    assert edit.echoMode() == QLineEdit.EchoMode.Normal and eye.action.toolTip() == "Сховати пароль"
    eye.action.trigger()
    assert edit.echoMode() == QLineEdit.EchoMode.Password
