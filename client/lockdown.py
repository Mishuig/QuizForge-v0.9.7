"""
Lockdown-режим для Windows під час тесту:
- повноекранний режим поверх усіх вікон
- блокування небезпечних комбінацій клавіш (low-level hook)
- ClipCursor у межах вікна
- DisableTaskMgr (HKCU) на час тесту з обов'язковим відновленням
- відстеження втрати фокуса

ОБМЕЖЕННЯ (чесно):
- Ctrl+Alt+Del програмно не блокується
- телефон і другий пристрій програмно не відстежуються
"""

from __future__ import annotations

import atexit
import ctypes
import logging
import sys
import threading
from ctypes import wintypes
from typing import Callable

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

# Virtual-Key codes
VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_SNAPSHOT = 0x2C  # PrintScreen
VK_F4 = 0x73
VK_L = 0x4C
VK_D = 0x44
VK_S = 0x53
VK_M = 0x4D
VK_R = 0x52
VK_E = 0x45
VK_DOWN = 0x28
VK_Q = 0x51

# Modifiers
MOD_ALT = 0x0001
MOD_CTRL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
HC_ACTION = 0

if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    LowLevelKeyboardProc = ctypes.WINFUNCTYPE(
        ctypes.c_long,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )


class Lockdown:
    """
    Керує lockdown-режимом на час однієї спроби тесту.
    """

    def __init__(
        self,
        window,  # QMainWindow / QWidget
        on_violation: Callable[[str, str], None],
        # on_violation(vtype, details)
    ) -> None:
        self.window = window
        self.on_violation = on_violation
        self._active = False
        self._hook = None
        self._hook_proc = None
        self._hook_thread: threading.Thread | None = None
        self._taskmgr_was_disabled = False
        self._original_flags = None
        self._cursor_clipped = False
        self._watchdog = None

    # ------------------------------------------------------------------ public
    def activate(self) -> None:
        if self._active:
            return
        self._active = True
        logger.info("Lockdown: активація")

        try:
            self._enter_fullscreen()
        except Exception:
            logger.exception("Fullscreen")

        try:
            self._set_topmost(True)
        except Exception:
            logger.exception("SetTopmost")

        try:
            self._hide_taskbar()
        except Exception:
            logger.exception("HideTaskbar")

        try:
            self._disable_taskmgr()
        except Exception:
            logger.exception("DisableTaskMgr")

        try:
            self._disable_start_menu()
        except Exception:
            logger.exception("DisableStartMenu")

        try:
            self._disable_win_key()
        except Exception:
            logger.exception("DisableWinKey")

        try:
            self._install_keyboard_hook()
        except Exception:
            logger.exception("Keyboard hook")

        try:
            self._clip_cursor()
        except Exception:
            logger.exception("ClipCursor")

        # Відновлення при аварійному виході процесу
        atexit.register(self._atexit_restore)

        # Сторожовий таймер: вікно завжди розгорнуте на весь екран і поверх усіх
        try:
            from PyQt6.QtCore import QTimer
            self._watchdog = QTimer(self.window)
            self._watchdog.setInterval(400)
            self._watchdog.timeout.connect(self.enforce)
            self._watchdog.start()
            # Геометрія після showFullScreen встановлюється асинхронно — перерахувати обмеження курсора
            QTimer.singleShot(400, self._reclip)
        except Exception:
            logger.exception("Watchdog")

        # Фокус
        try:
            self.window.activateWindow()
            self.window.raise_()
        except Exception:
            pass

    def deactivate(self) -> None:
        if not self._active:
            return
        self._active = False
        logger.info("Lockdown: деактивація")
        if self._watchdog is not None:
            try:
                self._watchdog.stop()
            except Exception:
                pass
            self._watchdog = None

        try:
            self._uninstall_keyboard_hook()
        except Exception:
            logger.exception("Unhook")

        try:
            self._unclip_cursor()
        except Exception:
            logger.exception("UnclipCursor")

        try:
            self._restore_taskmgr()
        except Exception:
            logger.exception("Restore TaskMgr")

        try:
            self._restore_start_menu()
        except Exception:
            logger.exception("RestoreStartMenu")

        try:
            self._restore_win_key()
        except Exception:
            logger.exception("RestoreWinKey")

        try:
            self._uncover_screens()
        except Exception:
            logger.exception("UncoverScreens")

        try:
            self._show_taskbar()
        except Exception:
            logger.exception("ShowTaskbar")

        try:
            self._set_topmost(False)
        except Exception:
            logger.exception("ClearTopmost")

        try:
            self._exit_fullscreen()
        except Exception:
            logger.exception("Exit fullscreen")

        try:
            atexit.unregister(self._atexit_restore)
        except Exception:
            pass

    def _hide_taskbar(self) -> None:
        """Ховає панель задач."""
        if not IS_WINDOWS:
            return
        try:
            hwnd = user32.FindWindowW("Shell_TrayWnd", None)
            if hwnd:
                user32.ShowWindow(hwnd, 0)  # SW_HIDE
                self._taskbar_hidden = True
                logger.info("Taskbar сховано")
        except Exception:
            logger.exception("Hide Taskbar")

    def _show_taskbar(self) -> None:
        """Показує панель задач."""
        if not IS_WINDOWS or not getattr(self, "_taskbar_hidden", False):
            return
        try:
            hwnd = user32.FindWindowW("Shell_TrayWnd", None)
            if hwnd:
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                self._taskbar_hidden = False
                logger.info("Taskbar показано")
        except Exception:
            logger.exception("Show Taskbar")

    def _set_topmost(self, topmost: bool) -> None:
        """Робить вікно topmost через Windows API (не чіпає Qt flags)."""
        if not IS_WINDOWS:
            return
        try:
            hwnd = int(self.window.winId())
            HWND_TOPMOST = -1
            HWND_NOTOPMOST = -2
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            flag = HWND_TOPMOST if topmost else HWND_NOTOPMOST
            user32.SetWindowPos(hwnd, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
            if topmost:
                user32.SetForegroundWindow(hwnd)
        except Exception:
            logger.exception("SetTopmost")

    def _force_fullscreen(self) -> None:
        """Тест на головному екрані, інші закриті фоном."""
        try:
            from PyQt6.QtWidgets import QApplication, QWidget
            from PyQt6.QtCore import Qt
            screens = QApplication.screens()
            if not screens:
                return
            # Головний екран — перший
            primary = screens[0]
            geo = primary.geometry()
            self.window.showFullScreen()
            self.window.setGeometry(geo)
            logger.info("Primary screen: %dx%d", geo.width(), geo.height())
            # Закрити інші екрани чорним фоном
            self._cover_other_screens(screens[1:])
        except Exception:
            logger.exception("Force fullscreen")

    def _cover_other_screens(self, screens) -> None:
        """Закриває інші екрани чорним фоном."""
        from PyQt6.QtWidgets import QWidget
        from PyQt6.QtCore import Qt
        if not hasattr(self, "_cover_windows"):
            self._cover_windows = []
        # Закрити старі
        for w in self._cover_windows:
            try:
                w.close()
            except Exception:
                pass
        self._cover_windows = []
        # Створити нові
        for screen in screens:
            cover = QWidget()
            cover.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
            from core import ui_theme
            bg = "#0B0F17" if ui_theme.current_theme() == "dark" else "#F4F6FA"
            cover.setStyleSheet(f"background-color: {bg};")
            cover.setGeometry(screen.geometry())
            cover.showFullScreen()
            self._cover_windows.append(cover)
            logger.info("Covered screen: %dx%d", screen.geometry().width(), screen.geometry().height())

    def _uncover_screens(self) -> None:
        """Прибирає покриття з інших екранів."""
        if hasattr(self, "_cover_windows"):
            for w in self._cover_windows:
                try:
                    w.close()
                except Exception:
                    pass
            self._cover_windows = []

    def enforce(self) -> None:
        """Повертає вікно на весь екран, якщо його згорнули/зменшили/сховали."""
        if not self._active:
            return
        self._set_topmost(True)  # Перевиставити topmost
        self._force_fullscreen()  # Розтягнути на весь екран
        w = self.window
        try:
            if w.isMinimized() or not w.isFullScreen() or not w.isVisible():
                w.showFullScreen()
                w.raise_()
                w.activateWindow()
                self._reclip()
        except Exception:
            logger.exception("Enforce fullscreen")

    def _reclip(self) -> None:
        if not self._active:
            return
        self._unclip_cursor()
        self._clip_cursor()

    def handle_focus_out(self) -> None:
        """Викликати з eventFilter / changeEvent при втраті фокуса."""
        if not self._active:
            return
        self.on_violation("focus_lost", "Втрата фокуса вікна")
        try:
            self.window.activateWindow()
            self.window.raise_()
            if IS_WINDOWS:
                hwnd = int(self.window.winId())
                user32.SetForegroundWindow(hwnd)
        except Exception:
            logger.exception("Повернення фокуса")

    # ------------------------------------------------------------------ fullscreen
    def _enter_fullscreen(self) -> None:
        from PyQt6.QtCore import Qt

        self._original_flags = self.window.windowFlags()
        self.window.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint      # без кнопок згорнути/розгорнути/закрити
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.window.showFullScreen()
        self.window.activateWindow()
        self.window.raise_()

    def _exit_fullscreen(self) -> None:
        if self._original_flags is not None:
            self.window.setWindowFlags(self._original_flags)
        self.window.showNormal()

    # ------------------------------------------------------------------ Task Manager
    def _disable_taskmgr(self) -> None:
        if not IS_WINDOWS:
            return
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Policies\System"
        try:
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            try:
                try:
                    current, _ = winreg.QueryValueEx(key, "DisableTaskMgr")
                    self._taskmgr_was_disabled = bool(current)
                except FileNotFoundError:
                    self._taskmgr_was_disabled = False
                winreg.SetValueEx(key, "DisableTaskMgr", 0, winreg.REG_DWORD, 1)
                logger.info("DisableTaskMgr=1 встановлено")
            finally:
                winreg.CloseKey(key)
        except PermissionError:
            logger.warning("Немає прав для DisableTaskMgr (не критично)")
        except Exception:
            logger.exception("DisableTaskMgr")

    def _disable_win_key(self) -> None:
        """Вимикає Win key через реєстр (додатковий захист)."""
        if not IS_WINDOWS:
            return
        try:
            import winreg
            key = winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
                0, winreg.KEY_SET_VALUE
            )
            # Scancode Map для блокування Win key
            # Це блокує обидві Win клавіші
            scancode_map = bytes([
                0x00, 0x00, 0x00, 0x00,  # Header
                0x00, 0x00, 0x00, 0x00,  # Header
                0x03, 0x00, 0x00, 0x00,  # 3 entries
                0x00, 0x00, 0x5B, 0xE0,  # Left Win -> Null
                0x00, 0x00, 0x5C, 0xE0,  # Right Win -> Null
                0x00, 0x00, 0x00, 0x00,  # Terminator
            ])
            winreg.SetValueEx(key, "Scancode Map", 0, winreg.REG_BINARY, scancode_map)
            winreg.CloseKey(key)
            self._win_key_disabled = True
            logger.info("Win key вимкнено через реєстр")
        except Exception:
            logger.exception("Disable Win key")

    def _restore_win_key(self) -> None:
        """Відновлює Win key."""
        if not IS_WINDOWS or not getattr(self, "_win_key_disabled", False):
            return
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
                0, winreg.KEY_SET_VALUE
            )
            winreg.DeleteValue(key, "Scancode Map")
            winreg.CloseKey(key)
            self._win_key_disabled = False
            logger.info("Win key відновлено")
        except Exception:
            logger.exception("Restore Win key")

    def _disable_start_menu(self) -> None:
        """Вимикає Start Menu через реєстр."""
        if not IS_WINDOWS:
            return
        try:
            import winreg
            key = winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
                0, winreg.KEY_SET_VALUE
            )
            winreg.SetValueEx(key, "NoStartMenu", 0, winreg.REG_DWORD, 1)
            winreg.CloseKey(key)
            self._start_menu_disabled = True
            logger.info("Start Menu вимкнено")
        except Exception:
            logger.exception("Disable Start Menu")

    def _restore_start_menu(self) -> None:
        """Відновлює Start Menu."""
        if not IS_WINDOWS or not getattr(self, "_start_menu_disabled", False):
            return
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
                0, winreg.KEY_SET_VALUE
            )
            winreg.DeleteValue(key, "NoStartMenu")
            winreg.CloseKey(key)
            self._start_menu_disabled = False
            logger.info("Start Menu відновлено")
        except Exception:
            logger.exception("Restore Start Menu")

    def _restore_taskmgr(self) -> None:
        if not IS_WINDOWS:
            return
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Policies\System"
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            try:
                if self._taskmgr_was_disabled:
                    winreg.SetValueEx(key, "DisableTaskMgr", 0, winreg.REG_DWORD, 1)
                else:
                    try:
                        winreg.DeleteValue(key, "DisableTaskMgr")
                    except FileNotFoundError:
                        winreg.SetValueEx(key, "DisableTaskMgr", 0, winreg.REG_DWORD, 0)
                logger.info("DisableTaskMgr відновлено")
            finally:
                winreg.CloseKey(key)
        except Exception:
            logger.exception("Відновлення DisableTaskMgr")

    def _atexit_restore(self) -> None:
        """Відновлює все при будь-якому виході."""
        try:
            self._restore_start_menu()
        except Exception:
            pass
        try:
            self._restore_win_key()
        except Exception:
            pass
        try:
            self._show_taskbar()
        except Exception:
            pass
        # Примусово показати taskbar через Windows API
        try:
            if IS_WINDOWS:
                hwnd = user32.FindWindowW("Shell_TrayWnd", None)
                if hwnd:
                    user32.ShowWindow(hwnd, 5)  # SW_SHOW
        except Exception:
            pass
        """Гарантоване відновлення при виході процесу."""
        try:
            self._restore_taskmgr()
        except Exception:
            pass
        try:
            self._unclip_cursor()
        except Exception:
            pass

    # ------------------------------------------------------------------ ClipCursor
    def _clip_cursor(self) -> None:
        if not IS_WINDOWS:
            return
        try:
            hwnd = int(self.window.winId())
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                user32.ClipCursor(ctypes.byref(rect))
                self._cursor_clipped = True
        except Exception:
            logger.exception("ClipCursor")

    def _unclip_cursor(self) -> None:
        if not IS_WINDOWS or not self._cursor_clipped:
            return
        try:
            user32.ClipCursor(None)
            self._cursor_clipped = False
        except Exception:
            pass

    # ------------------------------------------------------------------ Keyboard hook
    def _install_keyboard_hook(self) -> None:
        if not IS_WINDOWS:
            logger.info("Keyboard hook доступний лише на Windows")
            return

        # Зберігаємо self для callback
        lockdown_ref = self

        def _is_blocked(vk: int, flags: int) -> str | None:
            """Повертає назву комбінації якщо заблокована, інакше None."""
            # Alt held?
            alt = bool(user32.GetAsyncKeyState(0x12) & 0x8000)  # VK_MENU
            ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)  # VK_CONTROL
            shift = bool(user32.GetAsyncKeyState(0x10) & 0x8000)
            win = bool(
                (user32.GetAsyncKeyState(VK_LWIN) & 0x8000)
                or (user32.GetAsyncKeyState(VK_RWIN) & 0x8000)
            )

            # Alt+Tab
            if alt and vk == VK_TAB:
                return "Alt+Tab"
            # Alt+F4
            if alt and vk == VK_F4:
                return "Alt+F4"
            # Alt+Esc
            if alt and vk == VK_ESCAPE:
                return "Alt+Esc"
            # Ctrl+Esc
            if ctrl and vk == VK_ESCAPE:
                return "Ctrl+Esc"
            # Ctrl+Shift+Esc
            if ctrl and shift and vk == VK_ESCAPE:
                return "Ctrl+Shift+Esc"
            # Win key alone or Win+…
            if vk in (VK_LWIN, VK_RWIN):
                return "Win"
            if win and vk == VK_D:
                return "Win+D"
            if win and vk == VK_M:
                return "Win+M"
            if win and vk == VK_R:
                return "Win+R"
            if win and vk == VK_E:
                return "Win+E"
            if win and vk == VK_L:
                return "Win+L"
            if win and vk == VK_TAB:
                return "Win+Tab"
            if win and (vk == ord('S') or vk == ord('Q')):
                return "Win+S"
            if win and shift and vk == VK_S:
                return "Win+Shift+S"
            if win and vk == VK_DOWN:
                return "Win+Down"
            # PrintScreen
            if vk == VK_SNAPSHOT:
                return "PrintScreen"
            # F1-F12 (системні функції)
            if 0x70 <= vk <= 0x7B:
                return f"F{vk - 0x6F}"
            # Ctrl+Alt+Delete (спроба, хоча SAS не блокується)
            if ctrl and alt and vk == 0x2E:  # VK_DELETE
                return "Ctrl+Alt+Del"
            # Alt+Space (системне меню)
            if alt and vk == 0x20:  # VK_SPACE
                return "Alt+Space"
            return None

        @LowLevelKeyboardProc
        def hook_proc(nCode, wParam, lParam):
            if nCode == HC_ACTION:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = kb.vkCode
                # Блокувати Win key на KEYDOWN і KEYUP
                if vk in (VK_LWIN, VK_RWIN):
                    if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                        try:
                            lockdown_ref.on_violation("blocked_key", "Win")
                        except Exception:
                            pass
                    return 1  # Блокувати завжди
                # Інші клавіші
                if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    blocked = _is_blocked(vk, kb.flags)
                    if blocked:
                        try:
                            lockdown_ref.on_violation("blocked_key", blocked)
                        except Exception:
                            pass
                        return 1
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._hook_proc = hook_proc  # запобігти GC
        self._hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            self._hook_proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not self._hook:
            logger.error("SetWindowsHookEx не вдався")
            return

        # Message loop у окремому потоці для LL-hook
        def _msg_loop():
            msg = wintypes.MSG()
            while self._active:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0 or ret == -1:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

        self._hook_thread = threading.Thread(target=_msg_loop, daemon=True, name="kb-hook")
        self._hook_thread.start()
        logger.info("Keyboard hook встановлено")

    def _uninstall_keyboard_hook(self) -> None:
        if not IS_WINDOWS or not self._hook:
            return
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None
        # Розбудити GetMessage
        if self._hook_thread and self._hook_thread.is_alive():
            user32.PostThreadMessageW(
                self._hook_thread.ident or 0,
                0x0012,  # WM_QUIT
                0,
                0,
            )
        logger.info("Keyboard hook знято")
