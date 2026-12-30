"""Спільні будівельні блоки адаптивної верстки."""

from __future__ import annotations

from PyQt6.QtCore import QObject, Qt, QSize, QTimer, QPoint, QRect
from PyQt6.QtGui import QFontMetrics, QFont, QIcon
from PyQt6.QtWidgets import (
    QFrame, QLineEdit, QPushButton, QGridLayout, QHBoxLayout, QLabel, QSizePolicy,
    QVBoxLayout, QWidget, QToolTip, QLayout,
)

from core import ui_theme
from core.theme_switch import ThemePillSwitch
from core.icons import icon
from core.ui_theme import logo_pixmap, ASSETS

TOOLTIP_DELAY_MS = 300


class AdaptiveLabel(QLabel):
    """Лейбл що зменшує шрифт і скорочує текст при нестачі місця."""

    def __init__(self, text: str = "", parent=None, min_font: int = 8, max_font: int = 14):
        super().__init__(parent)
        self._full_text = text
        self._min_font = min_font
        self._max_font = max_font
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._update_text()

    def setFullText(self, text: str):
        self._full_text = text
        self._update_text()

    def fullText(self) -> str:
        return self._full_text

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self):
        if not self._full_text:
            super().setText("")
            return
        available = self.width() - 4
        if available <= 0:
            return
        font = self.font()
        for size in range(self._max_font, self._min_font - 1, -1):
            font.setPointSize(size)
            fm = QFontMetrics(font)
            if fm.horizontalAdvance(self._full_text) <= available:
                self.setFont(font)
                super().setText(self._full_text)
                return
        font.setPointSize(self._min_font)
        self.setFont(font)
        fm = QFontMetrics(font)
        elided = fm.elidedText(self._full_text, Qt.TextElideMode.ElideRight, available)
        super().setText(elided)
        if elided != self._full_text:
            self.setToolTip(self._full_text)


class FlowLayout(QLayout):
    """Layout що переносить елементи на наступний рядок при нестачі місця."""

    def __init__(self, parent=None, margin=0, spacing=8):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        """Усе в один рядок. Від ширини найвужчої кнопки Qt рахував би висоту, як у стовпчика."""
        size = self.minimumSize()
        widths = [i.sizeHint().width() for i in self._items if i.widget() and not i.widget().isHidden()]
        m = self.contentsMargins()
        size.setWidth(sum(widths) + self._spacing * max(0, len(widths) - 1) + m.left() + m.right())
        return size

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect, test_only):
        x = rect.x()
        y = rect.y()
        line_height = 0
        m = self.contentsMargins()
        effective_rect = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective_rect.x()
        y = effective_rect.y()

        for item in self._items:
            wid = item.widget()
            if not wid or wid.isHidden():  # isVisible() хибне, доки не показано саму вкладку
                continue
            space_x = self._spacing
            space_y = self._spacing
            next_x = x + item.sizeHint().width() + space_x
            if next_x - space_x > effective_rect.right() and line_height > 0:
                x = effective_rect.x()
                y = y + line_height + space_y
                next_x = x + item.sizeHint().width() + space_x
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = next_x
            line_height = max(line_height, item.sizeHint().height())

        return y + line_height - rect.y() + m.bottom()


def button_row(*buttons, spacing=8) -> QWidget:
    """Гнучкий рядок кнопок що переноситься на наступний рядок."""
    container = QWidget()
    flow = FlowLayout(container, margin=0, spacing=spacing)
    for btn in buttons:
        flow.addWidget(btn)
    container.setLayout(flow)
    container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    return container


class ThemedLogo(QLabel):
    def __init__(self, name: str, size: int, parent=None):
        super().__init__(parent)
        self._name, self._size = name, size
        self.setAccessibleName("QuizForge")
        self._refresh()
        ui_theme.bus.changed.connect(self._refresh)

    def set_logo(self, name: str, size: int) -> None:
        if (name, size) != (self._name, self._size):
            self._name, self._size = name, size
            self._refresh()

    def _refresh(self, *_args):
        pm = logo_pixmap(self._name, self._size)
        if not pm.isNull():
            self.setPixmap(pm)


class ThemeToggle(QPushButton):
    """Кругла кнопка перемикання теми з маскою."""
    def __init__(self, parent=None):
        super().__init__(parent)
        from PyQt6.QtGui import QRegion, QPainterPath
        from PyQt6.QtCore import QRectF
        
        self.setObjectName("themeToggle")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Перемкнути тему")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(36, 36)
        
        # Маска для справжнього кола
        path = QPainterPath()
        path.addEllipse(QRectF(0, 0, 36, 36))
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        
        icon_path = ASSETS / "theme-toggle.png"
        if icon_path.exists():
            self.setIcon(QIcon(str(icon_path)))
            self.setIconSize(QSize(40, 40))  # Більше за кнопку — заповнює коло
        
        self.clicked.connect(lambda: ui_theme.toggle_theme())
        ui_theme.bus.changed.connect(self._sync)
        self._sync()

    def _sync(self, *_args):
        is_dark = ui_theme.current_theme() == "dark"
        bg = "#FFFFFF" if is_dark else "#1E293B"
        self.setStyleSheet(f"""
            QPushButton#themeToggle {{
                background: {bg};
                border: none;
                border-radius: 18px;
            }}
        """)


def brand_row(logo: str = "logo-client-wide.png", size: int = 40, centered: bool = True) -> QWidget:
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    if centered:
        row.addStretch(1)
    row.addWidget(ThemedLogo(logo, size))
    row.addStretch(1)
    return w


def centered_card(screen: QWidget, max_width: int = 520, min_width: int = 300):
    grid = QGridLayout(screen)
    grid.setContentsMargins(24, 24, 24, 24)
    grid.setRowStretch(0, 1)
    grid.setRowStretch(2, 1)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1000)
    grid.setColumnStretch(2, 1)
    card = QFrame()
    card.setObjectName("card")
    card.setMinimumWidth(min_width)
    card.setMaximumWidth(max_width)
    card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(36, 32, 36, 32)
    lay.setSpacing(16)
    # Кнопка теми всередині картки (правий верхній кут)
    theme_row = QHBoxLayout()
    theme_row.setContentsMargins(0, 0, 0, 8)
    theme_row.addStretch()
    is_dark = ui_theme.current_theme() == "dark"
    switch = ThemePillSwitch(width=56, height=28, is_dark=is_dark)
    switch.toggled.connect(lambda dark: ui_theme.set_theme("dark" if dark else "light"))
    theme_row.addWidget(switch)
    lay.insertLayout(0, theme_row)
    grid.addWidget(card, 1, 1)
    return card, lay


def field(label: str, widget: QWidget) -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(6)
    cap = QLabel(label)
    cap.setObjectName("fieldLabel")
    lay.addWidget(cap)
    lay.addWidget(widget)
    return box


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFrameShape(QFrame.Shape.HLine)
    return line


def align_center(label: QLabel) -> QLabel:
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setWordWrap(True)
    return label


class IconButton(QPushButton):
    """Кнопка-іконка з підказкою, що з'являється під кнопкою і не блимає."""

    COLORS = {"": "TEXT2", "primary": None, "danger": "ERR_FG"}

    def __init__(self, icon_name: str, tooltip: str, kind: str = "", size: int = 22, parent=None):
        super().__init__(parent)
        self._tooltip_text = tooltip
        self._icon_name, self._kind, self._size = icon_name, kind, size
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show_tooltip)
        self._showing = False
        self.setObjectName("iconBtn")
        self.setProperty("kind", kind)
        self.setAccessibleName(tooltip)
        self.setIconSize(QSize(size, size))
        self.setProperty("small", size < 20)  # розмір кнопки задано в styles.qss
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_icon()
        # Метод віджета, а не функція: Qt сам відʼєднає його після видалення кнопки
        ui_theme.bus.changed.connect(self._refresh_icon)

    def _refresh_icon(self, *_args) -> None:
        token = self.COLORS[self._kind]
        self.setIcon(icon(self._icon_name, ui_theme.color(token) if token else "#FFFFFF",
                          ui_theme.color("DISABLED"), self._size))

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self._showing:
            self._timer.start(TOOLTIP_DELAY_MS)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._timer.stop()
        if self._showing:
            QToolTip.hideText()
            self._showing = False

    def mousePressEvent(self, event):
        self._timer.stop()
        if self._showing:
            QToolTip.hideText()
            self._showing = False
        super().mousePressEvent(event)

    def _show_tooltip(self):
        if self.underMouse() and not self._showing:
            pos = self.mapToGlobal(QPoint(self.width() // 2, self.height() + 6))
            QToolTip.showText(pos, self._tooltip_text, self, self.rect(), 3000)
            self._showing = True


def icon_button(icon_name: str, tooltip: str, handler=None, kind: str = "", size: int = 22) -> IconButton:
    """kind: "" звичайна, "primary" головна дія, "danger" видалення."""
    btn = IconButton(icon_name, tooltip, kind, size)
    if handler:
        btn.clicked.connect(lambda: handler())
    return btn


class PasswordEye(QObject):
    """Око в полі пароля: показує й ховає введене."""

    def __init__(self, edit: QLineEdit):
        super().__init__(edit)
        self._edit = edit
        self.action = edit.addAction(QIcon(), QLineEdit.ActionPosition.TrailingPosition)
        self.action.triggered.connect(self._toggle)
        ui_theme.bus.changed.connect(self._refresh)
        self._refresh()

    def _toggle(self) -> None:
        hidden = self._edit.echoMode() == QLineEdit.EchoMode.Password
        self._edit.setEchoMode(QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
        self._refresh()

    def _refresh(self, *_args) -> None:
        hidden = self._edit.echoMode() == QLineEdit.EchoMode.Password
        self.action.setIcon(icon("eye" if hidden else "eye-slash", ui_theme.color("MUTED"), ui_theme.color("DISABLED")))
        self.action.setToolTip("Показати пароль" if hidden else "Сховати пароль")
