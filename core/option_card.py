"""Картка варіанта відповіді: екран тесту й перегляд питання в редакторі."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QRect, Qt
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QRadioButton, QWidget

from core.ui_theme import repolish


class WrapLabel(QLabel):
    """Текст із переносами, який завжди займає всю потрібну висоту.

    У вкладених компонуваннях Qt дає QLabel висоту, розраховану для іншої ширини,
    і в довгих відповідях зникають крайні рядки.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)
        # Текст може містити «<b>» — показуємо його як є
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def heightForWidth(self, width: int) -> int:
        # QLabel повертає не менше за minimumHeight, тож висота ніколи не зменшилася б
        self.ensurePolished()
        area = QRect(0, 0, max(1, width), 1 << 20)
        return self.fontMetrics().boundingRect(area, Qt.TextFlag.TextWordWrap, self.text()).height()

    def fit_height(self, width: int = 0) -> None:
        """width задають, коли майбутня ширина вже відома: тоді розміри не перескакують після показу."""
        height = self.heightForWidth(width or self.width())
        if height != self.minimumHeight():
            self.setMinimumHeight(height)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.fit_height()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_height()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.fit_height()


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

        self.label = WrapLabel(text)
        row.addWidget(self.label, 1)

        if number <= 9:
            key = QLabel(str(number))
            key.setObjectName("keyHint")
            key.setAlignment(Qt.AlignmentFlag.AlignCenter)
            key.setToolTip(f"Клавіша {number}")
            row.addWidget(key)

    def text_width(self, width: int) -> int:
        """Скільки місця лишається тексту в картці такої ширини."""
        row = self.layout()
        side = row.contentsMargins()
        taken = side.left() + side.right() + self.button.sizeHint().width() + row.spacing()
        if row.count() > 2:
            taken += row.itemAt(2).widget().sizeHint().width() + row.spacing()
        return width - taken

    def height_for(self, width: int, pad: int) -> int:
        """Висота картки такої ширини з вертикальним полем pad."""
        return max(self.label.heightForWidth(self.text_width(width)), 28) + 2 * pad

    def _mark_selected(self, checked: bool) -> None:
        self.setProperty("selected", checked)
        repolish(self)

    def mousePressEvent(self, event) -> None:
        # Прийнята подія гарантує, що відпускання кнопки теж прийде сюди
        event.setAccepted(event.button() == Qt.MouseButton.LeftButton)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.button.click()
