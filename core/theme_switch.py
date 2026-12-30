"""Анімований перемикач світлої/темної теми."""
import math
from PyQt6.QtCore import Qt, QTimer, QPointF, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QPainterPath
from PyQt6.QtWidgets import QWidget

from core import ui_theme


class ThemePillSwitch(QWidget):
    """Анімований перемикач з жовтим сонцем та місяцем."""
    toggled = pyqtSignal(bool)

    def __init__(self, parent=None, width: int = 64, height: int = 32, is_dark: bool = False):
        super().__init__(parent)
        self.setFixedSize(width, height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._is_dark = is_dark
        self._radius = height / 2
        self._knob_x = float(width - self._radius) if is_dark else float(self._radius)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._animate)
        # Тему могли змінити іншим перемикачем
        ui_theme.bus.changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, theme: str) -> None:
        self.setDark(theme == "dark")

    def isDark(self) -> bool:
        return self._is_dark

    def setDark(self, state: bool):
        if self._is_dark != state:
            self._is_dark = state
            self._timer.start(12)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Спершу показуємо новий стан, потім перефарбовуємо програму: інакше клік здається непоміченим
            self._is_dark = not self._is_dark
            self._knob_x = self._target()
            self.repaint()
            self.toggled.emit(self._is_dark)

    def _target(self) -> float:
        return float(self.width() - self._radius) if self._is_dark else float(self._radius)

    def _animate(self):
        target = self._target()
        diff = target - self._knob_x
        if abs(diff) < 0.5:
            self._knob_x = target
            self._timer.stop()
        else:
            self._knob_x += diff * 0.25
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        cy = h / 2
        knob_r = h * 0.39
        scale = h / 54.0

        if not self._is_dark:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#2B2B2B"))
            p.drawRoundedRect(1, 1, w - 2, h - 2, (h - 2) / 2, (h - 2) / 2)

            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(QPointF(self._knob_x, cy), knob_r, knob_r)

            sun_color = QColor("#FDB813")
            p.setPen(QPen(QColor("#E5A000"), 1.5 * scale))  # Контур
            p.setBrush(sun_color)
            p.drawEllipse(QPointF(self._knob_x, cy), 6 * scale, 6 * scale)
            p.setPen(Qt.PenStyle.NoPen)

            pen = QPen(sun_color, 2.2 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            for i in range(8):
                angle = math.radians(i * 45)
                p1 = QPointF(self._knob_x + math.cos(angle) * 9 * scale, cy + math.sin(angle) * 9 * scale)
                p2 = QPointF(self._knob_x + math.cos(angle) * 13 * scale, cy + math.sin(angle) * 13 * scale)
                p.drawLine(p1, p2)
        else:
            p.setPen(QPen(QColor("#CCCCCC"), 1.2))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(1, 1, w - 2, h - 2, (h - 2) / 2, (h - 2) / 2)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#141414"))
            p.drawEllipse(QPointF(self._knob_x, cy), knob_r, knob_r)

            moon = QPainterPath()
            moon.addEllipse(QPointF(self._knob_x, cy), 10 * scale, 10 * scale)
            cutout = QPainterPath()
            cutout.addEllipse(QPointF(self._knob_x + 4.5 * scale, cy - 4.5 * scale), 8.5 * scale, 8.5 * scale)
            p.setBrush(QColor("#FFFFFF"))
            p.drawPath(moon.subtracted(cutout))
