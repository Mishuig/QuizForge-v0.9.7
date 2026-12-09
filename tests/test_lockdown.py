"""Тести lockdown функцій."""
import pytest

def test_lockdown_import():
    """Перевіряє що модуль імпортується."""
    from client.lockdown import Lockdown
    assert Lockdown is not None

def test_lockdown_methods_exist():
    """Перевіряє наявність нових методів."""
    from client.lockdown import Lockdown
    assert hasattr(Lockdown, "_disable_start_menu")
    assert hasattr(Lockdown, "_restore_start_menu")
    assert hasattr(Lockdown, "_set_topmost")
    assert hasattr(Lockdown, "_hide_taskbar")
    assert hasattr(Lockdown, "_show_taskbar")

def test_force_fullscreen_exists():
    """Перевіряє наявність методу fullscreen."""
    from client.lockdown import Lockdown
    assert hasattr(Lockdown, "_force_fullscreen")

def test_vk_constants():
    """Перевіряє константи клавіш."""
    from client.lockdown import VK_LWIN, VK_RWIN, VK_TAB, VK_ESCAPE
    assert VK_LWIN == 0x5B
    assert VK_RWIN == 0x5C
    assert VK_TAB == 0x09
    assert VK_ESCAPE == 0x1B
