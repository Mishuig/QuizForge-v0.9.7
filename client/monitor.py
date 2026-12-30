"""
Моніторинг процесів з чорного списку та періодичні скріншоти.
"""

from __future__ import annotations

import logging
from typing import Callable

from PyQt6.QtCore import QObject, QTimer

logger = logging.getLogger(__name__)


def find_blacklisted(blacklist: list[str]) -> list[str]:
    """Запущені процеси, у назві яких є щось із чорного списку."""
    wanted = [b.lower() for b in blacklist if b]
    if not wanted:
        return []
    try:
        import psutil
    except ImportError:
        logger.warning("psutil не встановлено — перевірка процесів недоступна")
        return []
    found = set()
    for proc in psutil.process_iter(["name"]):
        name = (proc.info.get("name") or "").lower()
        # «AnyDesk.exe» у списку має знаходити і «anydesk»
        if name and any(b in name or b.removesuffix(".exe") == name for b in wanted):
            found.add(name)
    return sorted(found)


class ProcessMonitor(QObject):
    """
    Кожні interval_sec перевіряє чорний список процесів.
    При виявленні викликає on_violation(process_name).
    """

    def __init__(
        self,
        blacklist: list[str],
        on_violation: Callable[[str], None],
        interval_sec: int = 5,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.blacklist = [b.lower() for b in blacklist if b]
        self.on_violation = on_violation
        self._seen: set[str] = set()  # щоб не спамити одним і тим же процесом
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._check)
        self._interval_ms = max(2000, interval_sec * 1000)

    def start(self) -> None:
        if not self.blacklist:
            logger.info("Чорний список процесів порожній — моніторинг вимкнено")
            return
        self._timer.start(self._interval_ms)
        self._check()

    def stop(self) -> None:
        self._timer.stop()

    def _check(self) -> None:
        try:
            for name in find_blacklisted(self.blacklist):
                if name not in self._seen:
                    self._seen.add(name)
                    logger.warning("Виявлено процес з чорного списку: %s", name)
                    self.on_violation(name)
        except Exception:
            logger.exception("Помилка перевірки процесів")


class PeriodicScreenshot(QObject):
    """Періодичний скріншот кожні interval_sec."""

    def __init__(
        self,
        interval_sec: int,
        on_capture: Callable[[], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.on_capture = on_capture
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._interval_ms = max(10000, interval_sec * 1000)

    def start(self) -> None:
        self._timer.start(self._interval_ms)

    def stop(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        try:
            self.on_capture()
        except Exception:
            logger.exception("Помилка періодичного скріншота")
