"""Картка варіанта відповіді: екран тесту й перегляд питання в редакторі."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QRadioButton, QWidget

from core.ui_theme import repolish


class OptionCard(QWidget):
    """Картка варіанта: клік у будь-якому місці вибирає відповідь."""

    def __init__(self, text: str, option_id: int, number: int, is_radio: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("optionCard")
        # Без цього Qt не малює фон і рамку з QSS для підкласу QWidget
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 14, 18, 14)
        row.setSpacing(14)
        self.button: QRadioButton | QCheckBox = QRadioButton() if is_radio else QCheckBox()
        self.button.setProperty("option_id", option_id)
        self.button.toggled.connect(self._mark_selected)
        row.addWidget(self.button)

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        # Текст варіанта може містити «<b>» — показуємо його як є
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        row.addWidget(self.label, 1)

        if number <= 9:
            key = QLabel(str(number))
            key.setObjectName("keyHint")
            key.setAlignment(Qt.AlignmentFlag.AlignCenter)
            key.setToolTip(f"Клавіша {number}")
            row.addWidget(key)

    def _mark_selected(self, checked: bool) -> None:
        self.setProperty("selected", checked)
        repolish(self)

    def mousePressEvent(self, event) -> None:
        # Прийнята подія гарантує, що відпускання кнопки теж прийде сюди
        event.setAccepted(event.button() == Qt.MouseButton.LeftButton)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.button.click()
