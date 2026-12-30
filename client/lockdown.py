"""
Lockdown-режим для Windows під час тесту:
- повноекранний режим поверх усіх вікон
- блокування небезпечних комбінацій клавіш (low-level hook)
- заглушки на додаткових екранах
- ClipCursor у межах вікна
- DisableTaskMgr (HKCU) на час тесту; після збою його відновлює наступний запуск
- відстеження втрати фокуса

ОБМЕЖЕННЯ (чесно):
- Ctrl+Alt+Del програмно не блокується
- телефон і другий пристрій програмно не відстежуються
"""

from __future__ import annotations

import atexit
import ctypes
import json
import logging
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable

import psutil

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

# Virtual-Key codes
VK_TAB = 0x09
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_SNAPSHOT = 0x2C  # PrintScreen
VK_DELETE = 0x2E
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_F1 = 0x70
VK_F4 = 0x73
VK_F12 = 0x7B

WH_KEYBOARD_LL = 13
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
HC_ACTION = 0
LLKHF_ALTDOWN = 0x20

SW_HIDE = 0
SW_SHOW = 5

if IS_WINDOWS:
    # Власні екземпляри бібліотек: типи нижче не впливають на інший код.
    # Без явних типів 64-бітні дескриптори обрізаються до 32 біт.
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    LowLevelKeyboardProc = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    def _declare(func, restype, *argtypes) -> None:
        func.restype = restype
        func.argtypes = argtypes

    _declare(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
    _declare(kernel32.GetCurrentThreadId, wintypes.DWORD)
    _declare(user32.SetWindowsHookExW, wintypes.HHOOK, ctypes.c_int, LowLevelKeyboardProc,
             wintypes.HINSTANCE, wintypes.DWORD)
    _declare(user32.UnhookWindowsHookEx, wintypes.BOOL, wintypes.HHOOK)
    _declare(user32.CallNextHookEx, LRESULT, wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    _declare(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
    _declare(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
             wintypes.UINT, wintypes.UINT)
    _declare(user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
             wintypes.UINT, wintypes.UINT, wintypes.UINT)
    _declare(user32.PostThreadMessageW, wintypes.BOOL, wintypes.DWORD, wintypes.UINT,
             wintypes.WPARAM, wintypes.LPARAM)
    _declare(user32.FindWindowExW, wintypes.HWND, wintypes.HWND, wintypes.HWND,
             wintypes.LPCWSTR, wintypes.LPCWSTR)
    _declare(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _declare(user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND, ctypes.c_int,
             ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _declare(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
    _declare(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _declare(user32.ClipCursor, wintypes.BOOL, ctypes.POINTER(wintypes.RECT))


# ------------------------------------------------------------------ реєстр
_POLICIES = "Software\\Microsoft\\Windows\\CurrentVersion\\Policies\\"
TASKMGR = (_POLICIES + "System", "DisableTaskMgr")
START_MENU = (_POLICIES + "Explorer", "NoStartMenu")
# Це значення записували лише старі версії QuizForge
OLD_WIN_KEY = (_POLICIES + "Explorer", "Scancode Map")


def _reg_read(entry: tuple[str, str]):
    """Значення з HKCU або None, якщо його немає."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, entry[0]) as key:
            return winreg.QueryValueEx(key, entry[1])[0]
    except FileNotFoundError:
        return None


def _reg_write(entry: tuple[str, str], value: int | None) -> None:
    """Записує DWORD у HKCU. None видаляє значення."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, entry[0], 0, winreg.KEY_SET_VALUE) as key:
        if value is not None:
            winreg.SetValueEx(key, entry[1], 0, winreg.REG_DWORD, value)
            return
        try:
            winreg.DeleteValue(key, entry[1])
        except FileNotFoundError:
            pass


# ------------------------------------------------------------------ початковий стан системи
def _state_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "QuizForge" / "lockdown_state.json"


def _load_state() -> dict | None:
    path = _state_path()
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("Пошкоджений файл стану %s", path)
        return {}


def _owner_is_running(state: dict) -> bool:
    """Чи працює ще процес, який увімкнув блокування."""
    try:
        return psutil.Process(int(state["pid"])).create_time() == state["started"]
    except (KeyError, TypeError, ValueError, psutil.Error):
        return False


def _apply_policies() -> None:
    """Запамʼятовує початкові значення у файл і лише потім змінює реєстр."""
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "pid": os.getpid(),
        "started": psutil.Process().create_time(),
        "taskmgr": _reg_read(TASKMGR),
        "start_menu": _reg_read(START_MENU),
    }
    # Файл уже є — початкові значення в ньому, а в реєстрі наші
    state.update({k: v for k, v in (_load_state() or {}).items() if k in ("taskmgr", "start_menu")})
    path.write_text(json.dumps(state), encoding="utf-8")
    _reg_write(TASKMGR, 1)
    _reg_write(START_MENU, 1)


def _restore_policies(state: dict) -> None:
    _reg_write(TASKMGR, state.get("taskmgr"))
    _reg_write(START_MENU, state.get("start_menu"))
    _state_path().unlink(missing_ok=True)


def restore_after_crash() -> bool:
    """Повертає налаштування Windows, якщо попередній тест обірвався. Викликати на старті клієнта."""
    if not IS_WINDOWS:
        return False
    try:
        state = _load_state()
        old_version_crashed = _reg_read(OLD_WIN_KEY) is not None
        if state is None and not old_version_crashed:
            return False
        if state and _owner_is_running(state):
            return False  # тест іде в іншому вікні
        _restore_policies(state or {})
        _reg_write(OLD_WIN_KEY, None)
        _show_taskbars()
        logger.warning("Відновлено налаштування Windows після аварійного завершення")
        return True
    except Exception:
        logger.exception("Відновлення після збою")
        return False


# ------------------------------------------------------------------ панель задач
def _taskbars() -> list[int]:
    """Панелі задач на всіх екранах."""
    found = []
    for class_name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        hwnd = user32.FindWindowExW(None, None, class_name, None)
        while hwnd:
            found.append(hwnd)
            hwnd = user32.FindWindowExW(None, hwnd, class_name, None)
    return found


def _show_taskbars() -> None:
    for hwnd in _taskbars():
        user32.ShowWindow(hwnd, SW_SHOW)


# ------------------------------------------------------------------ клавіші
def blocked_combo(vk: int, alt: bool = False, ctrl: bool = False, shift: bool = False) -> str | None:
    """Назва забороненої комбінації або None."""
    if vk in (VK_LWIN, VK_RWIN):
        return "Win"
    if alt and vk == VK_TAB:
        return "Alt+Tab"
    if alt and vk == VK_F4:
        return "Alt+F4"
    if alt and vk == VK_ESCAPE:
        return "Alt+Esc"
    if alt and vk == VK_SPACE:
        return "Alt+Space"
    if ctrl and shift and vk == VK_ESCAPE:
        return "Ctrl+Shift+Esc"
    if ctrl and vk == VK_ESCAPE:
        return "Ctrl+Esc"
    if ctrl and alt and vk == VK_DELETE:
        return "Ctrl+Alt+Del"
    if vk == VK_SNAPSHOT:
        return "PrintScreen"
    if VK_F1 <= vk <= VK_F12:
        return f"F{vk - VK_F1 + 1}"
    return None


class KeyFilter:
    """Вирішує, що робити з кожною подією клавіатури. Утримання клавіші — одне порушення."""

    def __init__(self) -> None:
        self._held: set[int] = set()

    def handle(self, vk: int, down: bool, alt: bool, ctrl: bool, shift: bool) -> tuple[bool, str | None]:
        """Повертає (заблокувати, назва нового порушення)."""
        is_win = vk in (VK_LWIN, VK_RWIN)
        if not down:
            self._held.discard(vk)
            return is_win, None
        repeat = vk in self._held
        self._held.add(vk)
        combo = blocked_combo(vk, alt, ctrl, shift)
        if combo:
            return True, None if repeat else combo
        # Win+D, Win+R тощо: про саму Win уже повідомлено
        return bool(self._held & {VK_LWIN, VK_RWIN}), None


class KeyboardHook:
    """Low-level hook у власному потоці.

    Windows тихо знімає hook, якщо обробник не відповів приблизно за секунду, тому тут
    лише рішення й передача події далі: on_blocked не повинен нічого чекати.
    """

    def __init__(self, on_blocked: Callable[[str], None]) -> None:
        self._on_blocked = on_blocked
        self._filter = KeyFilter()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self.installed = False

    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, daemon=True, name="kb-hook")
        self._thread.start()
        self._ready.wait(5)
        return self.installed

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(2)
        self._thread = None

    def _run(self) -> None:
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # створює чергу повідомлень потоку
        self._thread_id = kernel32.GetCurrentThreadId()
        proc = LowLevelKeyboardProc(self._proc)
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, kernel32.GetModuleHandleW(None), 0)
        error = ctypes.get_last_error()
        self.installed = bool(hook)
        self._ready.set()
        if not hook:
            logger.error("SetWindowsHookEx не вдався, код %s", error)
            return
        logger.info("Keyboard hook встановлено")
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)
        self.installed = False
        logger.info("Keyboard hook знято")

    def _proc(self, code, wparam, lparam):
        try:
            if code == HC_ACTION:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                block, combo = self._filter.handle(
                    kb.vkCode,
                    down=wparam in (WM_KEYDOWN, WM_SYSKEYDOWN),
                    alt=bool(kb.flags & LLKHF_ALTDOWN),
                    ctrl=bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000),
                    shift=bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000),
                )
                if combo:
                    self._on_blocked(combo)
                if block:
                    return 1
        except Exception:
            logger.exception("Keyboard hook")
        return user32.CallNextHookEx(None, code, wparam, lparam)


class Lockdown:
    """
    Керує lockdown-режимом на час однієї спроби тесту.
    """

    def __init__(
        self,
        window,  # QMainWindow / QWidget
        on_violation: Callable[[str, str], None],
        # on_violation(vtype, details) — може викликатися з потоку клавіатури
    ) -> None:
        self.window = window
        self.on_violation = on_violation
        self._active = False
        self._keyboard: KeyboardHook | None = None
        self._policies_applied = False
        self._taskbar_hidden = False
        self._original_flags = None
        self._watchdog = None
        self._covers: list = []
        self._covered_layout: list | None = None

    # ------------------------------------------------------------------ public
    def activate(self) -> None:
        if self._active:
            return
        self._active = True
        logger.info("Lockdown: активація")
        # Відновлення при звичайному виході процесу. Після збою — restore_after_crash()
        atexit.register(self._restore_system)

        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication

        self._step("Fullscreen", self._enter_fullscreen)
        self._step("Covers", self._cover_other_screens)
        if IS_WINDOWS:
            self._step("Topmost", lambda: self._set_topmost(True))
            self._step("Taskbar", self._hide_taskbar)
            self._step("Policies", self._lock_policies)
            self._step("Keyboard hook", self._start_keyboard)
            self._step("ClipCursor", self._clip_cursor)

        QApplication.instance().screenAdded.connect(self._on_screen_added)

        # Сторожовий таймер: повертає вікно, якщо його згорнули чи перемістили
        self._watchdog = QTimer(self.window)
        self._watchdog.setInterval(400)
        self._watchdog.timeout.connect(self.enforce)
        self._watchdog.start()
        self.regain_focus()

    def deactivate(self) -> None:
        if not self._active:
            return
        self._active = False
        logger.info("Lockdown: деактивація")

        from PyQt6.QtWidgets import QApplication

        if self._watchdog is not None:
            self._watchdog.stop()
            self._watchdog = None
        self._step("Screens", lambda: QApplication.instance().screenAdded.disconnect(self._on_screen_added))
        self._restore_system()
        self._step("Uncover", self._uncover_screens)
        if IS_WINDOWS:
            self._step("Topmost", lambda: self._set_topmost(False))
        self._step("Exit fullscreen", self._exit_fullscreen)
        atexit.unregister(self._restore_system)

    @staticmethod
    def _step(name: str, action: Callable[[], None]) -> None:
        """Помилка одного кроку не повинна зупиняти решту."""
        try:
            action()
        except Exception:
            logger.exception("Lockdown: %s", name)

    def _restore_system(self) -> None:
        """Повертає все, що змінено за межами програми."""
        if not IS_WINDOWS:
            return
        if self._keyboard:
            self._step("Unhook", self._keyboard.stop)
            self._keyboard = None
        self._step("UnclipCursor", lambda: user32.ClipCursor(None))
        if self._policies_applied:
            self._step("Policies", lambda: _restore_policies(_load_state() or {}))
            self._policies_applied = False
        if self._taskbar_hidden:
            self._step("Taskbar", _show_taskbars)
            self._taskbar_hidden = False

    # ------------------------------------------------------------------ вікно й екрани
    def _screens(self) -> tuple:
        """(головний екран, решта)."""
        from PyQt6.QtWidgets import QApplication
        primary = QApplication.primaryScreen()
        return primary, [s for s in QApplication.screens() if s is not primary]

    def _enter_fullscreen(self) -> None:
        from PyQt6.QtCore import Qt

        self._original_flags = self.window.windowFlags()
        self.window.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint      # без кнопок згорнути/розгорнути/закрити
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self._fill_primary_screen()

    def _fill_primary_screen(self) -> None:
        primary, _ = self._screens()
        if primary is None:
            return
        # Геометрія визначає, на якому екрані відкриється повноекранне вікно
        self.window.setGeometry(primary.geometry())
        self.window.showFullScreen()

    def _exit_fullscreen(self) -> None:
        if self._original_flags is not None:
            self.window.setWindowFlags(self._original_flags)
        self.window.showNormal()

    def _cover_other_screens(self) -> None:
        """Закриває інші екрани. Вікна перестворюються лише коли змінився набір екранів."""
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QWidget

        from core import ui_theme

        _, others = self._screens()
        layout = [s.geometry().getRect() for s in others]
        if layout == self._covered_layout:
            return
        self._uncover_screens()
        for rect in layout:
            cover = QWidget()
            cover.setObjectName("screenCover")  # колір — у styles.qss
            ui_theme.attach(cover)
            cover.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            # Заглушка не повинна забирати фокус у тесту
            cover.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            cover.setGeometry(*rect)
            cover.show()
            self._covers.append(cover)
            logger.info("Закрито екран: %s", rect)
        self._covered_layout = layout

    def _uncover_screens(self) -> None:
        for cover in self._covers:
            cover.close()
            cover.deleteLater()
        self._covers = []
        self._covered_layout = None

    def _on_screen_added(self, screen) -> None:
        if not self._active:
            return
        self._cover_other_screens()
        self.on_violation("display_added", screen.name())

    def enforce(self) -> None:
        """Повертає вікно на головний екран, якщо його згорнули, зменшили чи сховали."""
        if not self._active:
            return
        self._step("Covers", self._cover_other_screens)
        w = self.window
        primary, _ = self._screens()
        misplaced = primary is not None and w.screen() is not primary
        if w.isMinimized() or not w.isFullScreen() or not w.isVisible() or misplaced:
            self._step("Fullscreen", self._fill_primary_screen)
        self.regain_focus()
        if IS_WINDOWS:
            self._step("Topmost", lambda: self._set_topmost(True))
            # Windows скидає обмеження курсора щоразу, коли змінюється активне вікно
            self._step("ClipCursor", self._clip_cursor)

    def regain_focus(self) -> None:
        """Повертає фокус, якщо він в іншої програми. Власні діалоги не чіпає."""
        from PyQt6.QtWidgets import QApplication

        if not self._active or QApplication.activeWindow() is not None:
            return
        target = QApplication.activeModalWidget() or self.window
        target.raise_()
        target.activateWindow()
        if IS_WINDOWS:
            user32.SetForegroundWindow(int(target.winId()))

    # ------------------------------------------------------------------ Windows
    def _set_topmost(self, topmost: bool) -> None:
        """Робить вікно topmost через Windows API (не чіпає Qt flags і фокус)."""
        HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
        SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
        user32.SetWindowPos(
            int(self.window.winId()), HWND_TOPMOST if topmost else HWND_NOTOPMOST,
            0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )

    def _hide_taskbar(self) -> None:
        self._taskbar_hidden = True
        for hwnd in _taskbars():
            user32.ShowWindow(hwnd, SW_HIDE)

    def _lock_policies(self) -> None:
        self._policies_applied = True
        _apply_policies()

    def _start_keyboard(self) -> None:
        self._keyboard = KeyboardHook(lambda combo: self.on_violation("blocked_key", combo))
        self._keyboard.start()

    def _clip_cursor(self) -> None:
        rect = wintypes.RECT()
        if user32.GetWindowRect(int(self.window.winId()), ctypes.byref(rect)):
            user32.ClipCursor(ctypes.byref(rect))
