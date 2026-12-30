"""Вкладка «Налаштування»: те, що раніше правили вручну в config.json."""

from __future__ import annotations

import copy
import logging
import re
import threading

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from core import ui_theme
from core.config_loader import save_config
from core.dialogs import Msg
from core.mailer import send_test_message
from core.ui_kit import AdaptiveLabel, field

logger = logging.getLogger(__name__)

SECURITY = (("STARTTLS (порт 587)", "starttls"), ("SSL (порт 465)", "ssl"), ("Без шифрування", "none"))
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class _MailTest(QObject):
    done = pyqtSignal(str)  # порожній рядок — успіх

    def send(self, config: dict, to_address: str) -> None:
        def run() -> None:
            error = ""
            try:
                send_test_message(config, to_address)
            except Exception as exc:
                error = str(exc)
            try:
                self.done.emit(error)
            except RuntimeError:
                pass  # вікно вже закрили

        threading.Thread(target=run, daemon=True).start()


def _lines(edit: QPlainTextEdit) -> list[str]:
    return [line.strip() for line in edit.toPlainText().splitlines() if line.strip()]


class SettingsTab(QWidget):
    def __init__(self, config: dict, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self._build_ui()
        self._load()
        self._mail = _MailTest()
        self._mail.done.connect(self._on_test_done)

    # ---------- інтерфейс

    @staticmethod
    def _card(title: str, hint: str = "") -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 18)
        lay.setSpacing(12)
        head = QLabel(title)
        head.setObjectName("sectionLabel")
        lay.addWidget(head)
        if hint:
            lay.addWidget(SettingsTab._hint(hint))
        return card, lay

    @staticmethod
    def _hint(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("hintLabel")
        lbl.setWordWrap(True)
        return lbl

    @staticmethod
    def _row(*items) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        for widget, stretch in items:
            row.addWidget(widget, stretch)
        return row

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        top = QHBoxLayout()
        title = AdaptiveLabel("Налаштування", max_font=22, min_font=14)
        title.setObjectName("titleLabel")
        top.addWidget(title, 1)
        self.saved_label = QLabel()
        self.saved_label.setObjectName("hintLabel")
        top.addWidget(self.saved_label)
        self.btn_save = QPushButton("Зберегти")
        self.btn_save.setObjectName("primaryButton")
        self.btn_save.clicked.connect(lambda: self.save())
        top.addWidget(self.btn_save)
        root.addLayout(top)
        root.addWidget(self._hint(
            "Зберігаються у файлі config.json поруч із програмою. Якщо програма для студентів стоїть "
            "на іншому комп'ютері, скопіюйте туди оновлений файл."))

        content = QWidget()
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(12)
        for build in (self._mail_card, self._test_card, self._security_card, self._look_card):
            card = build()
            card.setMaximumWidth(860)
            col.addWidget(card)
        col.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(content)
        root.addWidget(area, 1)

    def _mail_card(self) -> QFrame:
        card, lay = self._card("Пошта", "З цієї скриньки надходять коди для входу та звіти.")
        self.host = QLineEdit()
        self.host.setPlaceholderText("smtp.gmail.com")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.security = QComboBox()
        for text, value in SECURITY:
            self.security.addItem(text, value)
        lay.addLayout(self._row((field("Сервер", self.host), 3), (field("Порт", self.port), 1),
                                (field("Шифрування", self.security), 2)))
        self.username = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        lay.addLayout(self._row((field("Логін", self.username), 1), (field("Пароль", self.password), 1)))
        lay.addWidget(self._hint("Для Gmail потрібен пароль застосунку, а не звичайний пароль від пошти."))
        self.from_address = QLineEdit()
        self.from_name = QLineEdit()
        lay.addLayout(self._row((field("Адреса відправника", self.from_address), 1),
                                (field("Ім'я відправника", self.from_name), 1)))
        self.recipients = QPlainTextEdit()
        self.recipients.setPlaceholderText("Кожна адреса з нового рядка")
        self.recipients.setFixedHeight(84)
        lay.addWidget(field("Кому надсилати звіти", self.recipients))
        self.copy_to_student = QCheckBox("Надсилати копію звіту студенту")
        lay.addWidget(self.copy_to_student)

        self.test_to = QLineEdit()
        self.test_to.setPlaceholderText("Куди надіслати пробний лист")
        self.btn_test = QPushButton("Надіслати пробний лист")
        self.btn_test.clicked.connect(lambda: self._send_test())
        lay.addLayout(self._row((self.test_to, 1), (self.btn_test, 0)))
        self.test_result = self._hint("")
        self.test_result.hide()
        lay.addWidget(self.test_result)
        return card

    def _test_card(self) -> QFrame:
        card, lay = self._card("Проходження тесту")
        self.show_score = QCheckBox("Показувати студенту результат після тесту")
        self.partial_credit = QCheckBox("Нараховувати частину балів за неповну відповідь")
        lay.addWidget(self.show_score)
        lay.addWidget(self.partial_credit)
        return card

    def _security_card(self) -> QFrame:
        card, lay = self._card("Контроль під час тесту")
        self.interval = QSpinBox()
        self.interval.setRange(10, 3600)
        self.interval.setSuffix(" с")
        lay.addLayout(self._row((field("Знімок екрана кожні", self.interval), 1), (QWidget(), 2)))
        self.blacklist = QPlainTextEdit()
        self.blacklist.setPlaceholderText("AnyDesk.exe")
        self.blacklist.setFixedHeight(150)
        lay.addWidget(field("Заборонені програми, кожна з нового рядка", self.blacklist))
        return card

    def _look_card(self) -> QFrame:
        card, lay = self._card("Організація та вигляд")
        self.org_name = QLineEdit()
        lay.addWidget(field("Назва в листах і звітах", self.org_name))
        self.accent = QLineEdit()
        self.accent.setMaxLength(7)
        pick = QPushButton("Вибрати колір")
        pick.clicked.connect(lambda: self._pick_accent())
        lay.addWidget(field("Основний колір", self.accent))
        lay.addLayout(self._row((pick, 0), (QWidget(), 1)))
        return card

    # ---------- дані

    def _load(self) -> None:
        cfg = self.config
        smtp, org = cfg.get("smtp") or {}, cfg.get("organization") or {}
        self.host.setText(smtp.get("host", ""))
        self.port.setValue(int(smtp.get("port") or 587))
        self.security.setCurrentIndex(max(0, self.security.findData((smtp.get("security") or "starttls").lower())))
        self.username.setText(smtp.get("username", ""))
        self.password.setText(smtp.get("password", ""))
        self.from_address.setText(smtp.get("from_address", ""))
        self.from_name.setText(smtp.get("from_name", ""))
        self.recipients.setPlainText("\n".join(cfg.get("report_recipients") or []))
        self.copy_to_student.setChecked(bool(cfg.get("send_copy_to_student")))
        self.show_score.setChecked(bool(cfg.get("show_score_to_student")))
        self.partial_credit.setChecked(bool(cfg.get("partial_credit")))
        self.interval.setValue(int(cfg.get("screenshot_interval_sec") or 45))
        self.blacklist.setPlainText("\n".join(cfg.get("process_blacklist") or []))
        self.org_name.setText(org.get("name", ""))
        self.accent.setText(org.get("accent_color", "#3b82f6"))
        self._saved = self._state()

    def _state(self) -> dict:
        """Нова конфігурація: поля форми поверх того, чого у формі немає."""
        cfg = copy.deepcopy(self.config)
        cfg["smtp"] = {
            **(cfg.get("smtp") or {}),
            "host": self.host.text().strip(),
            "port": self.port.value(),
            "security": self.security.currentData(),
            "username": self.username.text().strip(),
            "password": self.password.text(),
            "from_address": self.from_address.text().strip(),
            "from_name": self.from_name.text().strip(),
        }
        cfg["organization"] = {**(cfg.get("organization") or {}), "name": self.org_name.text().strip(),
                               "accent_color": self.accent.text().strip()}
        cfg["report_recipients"] = _lines(self.recipients)
        cfg["send_copy_to_student"] = self.copy_to_student.isChecked()
        cfg["show_score_to_student"] = self.show_score.isChecked()
        cfg["partial_credit"] = self.partial_credit.isChecked()
        cfg["screenshot_interval_sec"] = self.interval.value()
        cfg["process_blacklist"] = _lines(self.blacklist)
        return cfg

    def _error(self, cfg: dict) -> str:
        if not cfg["organization"]["name"]:
            return "Введіть назву організації."
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", cfg["organization"]["accent_color"]):
            return "Колір має бути у форматі #00a9e0."
        wrong = [a for a in cfg["report_recipients"] + [cfg["smtp"]["from_address"]] if a and not EMAIL.fullmatch(a)]
        if wrong:
            return f"Неправильна адреса пошти: {', '.join(wrong)}"
        return ""

    def is_dirty(self) -> bool:
        return self._state() != self._saved

    def save(self) -> bool:
        cfg = self._state()
        error = self._error(cfg)
        if error:
            Msg.warning(self, "Налаштування не збережено", error)
            return False
        try:
            save_config(cfg)
        except Exception as exc:
            logger.exception("Не вдалося зберегти config.json")
            Msg.critical(self, "Налаштування не збережено", f"Не вдалося записати config.json:\n{exc}")
            return False
        # Той самий словник використовують інші вкладки
        self.config.clear()
        self.config.update(cfg)
        self._saved = self._state()
        ui_theme.apply_theme(QApplication.instance(), cfg["organization"]["accent_color"], ui_theme.current_theme())
        self.saved_label.setText("Збережено")
        QTimer.singleShot(3000, self.saved_label.clear)
        return True

    def confirm_leave(self) -> bool:
        if not self.is_dirty():
            return True
        choice = Msg.choice(self, "Незбережені зміни", "У налаштуваннях є незбережені зміни.",
                            ["Зберегти", "Не зберігати"])
        if choice == 0:
            return self.save()
        if choice == 1:
            self._load()
            return True
        return False

    # ---------- дії

    def _pick_accent(self) -> None:
        color = QColorDialog.getColor(QColor(self.accent.text()), self, "Основний колір")
        if color.isValid():
            self.accent.setText(color.name())

    def _send_test(self) -> None:
        to = self.test_to.text().strip()
        if not EMAIL.fullmatch(to):
            self._show_result("Введіть адресу, на яку надіслати пробний лист.")
            return
        self.btn_test.setEnabled(False)
        self._show_result("Надсилаємо…")
        self._mail.send(self._state(), to)

    def _on_test_done(self, error: str) -> None:
        self.btn_test.setEnabled(True)
        self._show_result(f"Лист не надіслано. {error}" if error
                          else "Лист надіслано. Перевірте скриньку. Якщо все гаразд, збережіть налаштування.")

    def _show_result(self, text: str) -> None:
        self.test_result.setTextFormat(Qt.TextFormat.PlainText)
        self.test_result.setText(text)
        self.test_result.show()
