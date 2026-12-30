"""Тести блокування: клавіші, екрани, відновлення Windows."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from client import lockdown
from client.lockdown import VK_LWIN, VK_TAB, KeyFilter, blocked_combo

ROOT = Path(__file__).resolve().parent.parent
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="лише Windows")


def test_blocked_combos():
    assert blocked_combo(VK_TAB, alt=True) == "Alt+Tab"
    assert blocked_combo(0x1B, ctrl=True) == "Ctrl+Esc"
    assert blocked_combo(0x1B, ctrl=True, shift=True) == "Ctrl+Shift+Esc"
    assert blocked_combo(0x74) == "F5"
    assert blocked_combo(VK_TAB) is None
    assert blocked_combo(ord("A"), shift=True) is None


def test_holding_key_is_one_violation():
    keys = KeyFilter()
    press = dict(down=True, alt=False, ctrl=False, shift=False)
    assert keys.handle(VK_LWIN, **press) == (True, "Win")
    assert keys.handle(VK_LWIN, **press) == (True, None)
    assert keys.handle(ord("D"), **press) == (True, None)  # Win+D
    assert keys.handle(VK_LWIN, **{**press, "down": False}) == (True, None)
    assert keys.handle(ord("D"), **press) == (False, None)
    assert keys.handle(VK_LWIN, **press) == (True, "Win")


TWO_SCREENS = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from PyQt6.QtCore import QEvent, QTimer
from PyQt6.QtWidgets import QApplication, QMainWindow
from client import lockdown
lockdown.IS_WINDOWS = False  # система на час тесту не змінюється

class Window(QMainWindow):
    lost = 0
    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and watching and not self.isActiveWindow():
            self.lost += 1

watching = False
app = QApplication([])
window = Window()
window.show()
lock = lockdown.Lockdown(window, lambda *a: None)
lock.activate()
app.processEvents()
watching, first = True, list(lock._covers)
def finish():
    print(json.dumps({"covers": [list(c.geometry().getRect()) for c in lock._covers],
                      "same": first == lock._covers, "lost": window.lost,
                      "window": list(window.geometry().getRect())}))
    lock.deactivate()
    print(json.dumps(len(lock._covers)))
    app.quit()
QTimer.singleShot(1500, finish)
app.exec()
'''


def test_two_screens_keep_focus(tmp_path):
    """Раніше заглушки створювалися кожні 400 мс і щоразу забирали фокус."""
    screens = [
        {"name": n, "x": x, "y": 0, "width": 1280, "height": 800,
         "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}
        for n, x in (("A", 0), ("B", 1280))
    ]
    (tmp_path / "screens.json").write_text(json.dumps({"screens": screens}))
    script = tmp_path / "run.py"
    script.write_text(TWO_SCREENS, encoding="utf-8")
    # Відносний шлях: двокрапка в "C:\\..." ламає розбір параметрів платформи
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen:configfile=screens.json"}
    out = subprocess.run([sys.executable, str(script), str(ROOT)], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    state, left = [json.loads(line) for line in out.stdout.splitlines()]
    assert state == {"covers": [[1280, 0, 1280, 800]], "same": True, "lost": 0, "window": [0, 0, 1280, 800]}
    assert left == 0


@pytest.fixture
def scratch_registry(tmp_path, monkeypatch):
    """Окремий розділ реєстру замість справжніх політик."""
    import winreg
    key = "Software\\QuizForgeTests"
    for name in ("TASKMGR", "START_MENU", "OLD_WIN_KEY"):
        monkeypatch.setattr(lockdown, name, (key, name))
    monkeypatch.setattr(lockdown, "_state_path", lambda: tmp_path / "state.json")
    yield tmp_path / "state.json"
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


@windows_only
def test_restore_after_crash(scratch_registry):
    lockdown._reg_write(lockdown.TASKMGR, 0)
    lockdown._apply_policies()
    assert lockdown._reg_read(lockdown.TASKMGR) == 1
    assert lockdown._reg_read(lockdown.START_MENU) == 1

    assert not lockdown.restore_after_crash()  # тест ще йде
    state = json.loads(scratch_registry.read_text())
    scratch_registry.write_text(json.dumps({**state, "started": 0}))  # процесу вже немає

    assert lockdown.restore_after_crash()
    assert lockdown._reg_read(lockdown.TASKMGR) == 0
    assert lockdown._reg_read(lockdown.START_MENU) is None
    assert not scratch_registry.exists()
    assert not lockdown.restore_after_crash()


@windows_only
def test_restore_after_old_version_crash(scratch_registry):
    """Старі версії не зберігали стан, але лишали Scancode Map."""
    for entry in (lockdown.TASKMGR, lockdown.START_MENU, lockdown.OLD_WIN_KEY):
        lockdown._reg_write(entry, 1)
    assert lockdown.restore_after_crash()
    for entry in (lockdown.TASKMGR, lockdown.START_MENU, lockdown.OLD_WIN_KEY):
        assert lockdown._reg_read(entry) is None


@windows_only
def test_keyboard_hook_catches_key():
    caught = []
    hook = lockdown.KeyboardHook(caught.append)
    try:
        assert hook.start()
        for _ in range(2):
            lockdown.user32.keybd_event(0x74, 0, 0, 0)
            lockdown.user32.keybd_event(0x74, 0, 2, 0)
        deadline = time.time() + 5
        while len(caught) < 2 and time.time() < deadline:
            time.sleep(0.05)
    finally:
        hook.stop()
    assert caught == ["F5", "F5"]
    assert not hook.installed
