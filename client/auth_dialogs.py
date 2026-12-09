"""Діалоги авторизації — окремі вікна як в адмінці."""
from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core.otp import OtpInvalid, OtpSendLimit
from core.mailer import MailerError, send_email
from core.ui_kit import align_center, brand_row, field
from core.theme_switch import ThemePillSwitch
from core import ui_theme


class BaseAuthDialog(QDialog):
    """Базовий діалог авторизації з перемикачем теми."""
    
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setMaximumWidth(500)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(28, 24, 28, 20)
        self.root.setSpacing(16)
        
        # Перемикач теми
        theme_row = QHBoxLayout()
        theme_row.addStretch()
        is_dark = ui_theme.current_theme() == "dark"
        switch = ThemePillSwitch(width=56, height=28, is_dark=is_dark)
        switch.toggled.connect(lambda dark: ui_theme.set_theme("dark" if dark else "light"))
        theme_row.addWidget(switch)
        self.root.addLayout(theme_row)
        
        # Оновлювати фон при зміні теми
        ui_theme.bus.changed.connect(self._on_theme_changed)
        self._on_theme_changed(ui_theme.current_theme())
    
    def _on_theme_changed(self, theme: str) -> None:
        bg = "#131A26" if theme == "dark" else "#FFFFFF"
        self.setStyleSheet(f"QDialog {{ background-color: {bg}; }}")


class EmailDialog(BaseAuthDialog):
    """Діалог введення email."""
    
    def __init__(self, otp, config, parent=None):
        super().__init__("QuizForge — Вхід", parent)
        self.otp = otp
        self.config = config
        self.email = ""
        self.student = None
        
        self.root.addWidget(brand_row("logo-client.png", 72))
        
        title = align_center(QLabel("Вхід до тесту"))
        title.setObjectName("titleLabel")
        self.root.addWidget(title)
        
        hint = align_center(QLabel("Введіть корпоративну пошту"))
        hint.setObjectName("subtitleLabel")
        self.root.addWidget(hint)
        
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("name@company.com")
        self.email_edit.setMinimumHeight(48)
        self.email_edit.returnPressed.connect(self._submit)
        self.root.addWidget(field("Корпоративна пошта", self.email_edit))
        
        self.btn = QPushButton("Отримати код")
        self.btn.setObjectName("primaryButton")
        self.btn.setMinimumHeight(48)
        self.btn.clicked.connect(self._submit)
        self.root.addWidget(self.btn)
        
        btn_close = QPushButton("Закрити")
        btn_close.setMinimumHeight(36)
        btn_close.clicked.connect(self.reject)
        self.root.addWidget(btn_close)
        
        self.status = align_center(QLabel(""))
        self.status.setObjectName("subtitleLabel")
        self.root.addWidget(self.status)
        self.email_edit.setFocus()
    
    def _submit(self) -> None:
        email = self.email_edit.text().strip()
        if not email:
            self.status.setText("Введіть адресу.")
            self.status.setStyleSheet("color: #EF4444;")
            return
        if "@" not in email:
            self.status.setText("Невірний формат пошти.")
            self.status.setStyleSheet("color: #EF4444;")
            return
        self.btn.setEnabled(False)
        self.status.setText("Надсилаємо код…")
        self.status.setStyleSheet("")
        try:
            code, student = self.otp.request_code(email)
        except OtpSendLimit as exc:
            self.status.setText(str(exc))
            self.status.setStyleSheet("color: #F59E0B;")
            self.btn.setEnabled(True)
            return
        except Exception as exc:
            self.status.setText(f"Помилка: {exc}")
            self.status.setStyleSheet("color: #EF4444;")
            self.btn.setEnabled(True)
            return
        
        # Відправляємо email
        try:
            self._send_otp_email(email, code)
        except MailerError as exc:
            self.status.setText(f"Не вдалося надіслати: {exc}")
            self.status.setStyleSheet("color: #EF4444;")
            self.btn.setEnabled(True)
            return
        except Exception as exc:
            self.status.setText(f"Помилка відправки: {exc}")
            self.status.setStyleSheet("color: #EF4444;")
            self.btn.setEnabled(True)
            return
        
        self.email = email
        self.student = student
        self.accept()
    
    def _send_otp_email(self, email: str, code: str) -> None:
        org = (self.config.get("organization") or {}).get("name") or "QuizForge"
        ttl = self.otp.ttl_minutes
        subject = f"[{org}] Код для входу до тесту"
        body = f"Ваш код: {code}\n\nКод дійсний {ttl} хв.\n\n— {org}"
        send_email(self.config, email, subject, body)
        # Дублюємо адміну
        smtp_cfg = self.config.get("smtp") or {}
        admin_email = smtp_cfg.get("from_address") or ""
        if admin_email and admin_email.lower() != email.lower():
            send_email(self.config, admin_email, f"[{org}] Код для {email}", f"Код для {email}: {code}")


class CodeDialog(BaseAuthDialog):
    """Діалог введення коду."""
    
    def __init__(self, otp, config, email, student, parent=None):
        super().__init__("QuizForge — Код", parent)
        self.otp = otp
        self.config = config
        self.email = email
        self.student = student
        
        self.root.addWidget(brand_row("logo-client.png", 72))
        
        title = align_center(QLabel("Код із листа"))
        title.setObjectName("titleLabel")
        self.root.addWidget(title)
        
        hint = align_center(QLabel(f"Код надіслано на\n{email}"))
        hint.setObjectName("subtitleLabel")
        self.root.addWidget(hint)
        
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("000000")
        self.code_edit.setMaxLength(6)
        self.code_edit.setMinimumHeight(56)
        self.code_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_edit.returnPressed.connect(self._submit)
        self.root.addWidget(self.code_edit)
        
        self.btn = QPushButton("Увійти")
        self.btn.setObjectName("primaryButton")
        self.btn.setMinimumHeight(48)
        self.btn.clicked.connect(self._submit)
        self.root.addWidget(self.btn)
        
        sec = QHBoxLayout()
        btn_back = QPushButton("← Назад")
        btn_back.setMinimumHeight(42)
        btn_back.clicked.connect(self.reject)
        btn_resend = QPushButton("Надіслати повторно")
        btn_resend.setMinimumHeight(42)
        btn_resend.clicked.connect(self._resend)
        sec.addWidget(btn_back)
        sec.addWidget(btn_resend)
        self.root.addLayout(sec)
        
        btn_close = QPushButton("Закрити")
        btn_close.setMinimumHeight(36)
        btn_close.clicked.connect(lambda: self.done(2))
        self.root.addWidget(btn_close)
        
        self.status = align_center(QLabel(""))
        self.status.setObjectName("subtitleLabel")
        self.root.addWidget(self.status)
        self.code_edit.setFocus()
    
    def _submit(self) -> None:
        code = self.code_edit.text().strip()
        try:
            self.student = self.otp.verify_code(self.email, code)
            self.accept()
        except OtpInvalid as exc:
            self.status.setText(str(exc))
    
    def _resend(self) -> None:
        try:
            code, _ = self.otp.request_code(self.email)
            # Відправляємо email
            org = (self.config.get("organization") or {}).get("name") or "QuizForge"
            ttl = self.otp.ttl_minutes
            subject = f"[{org}] Код для входу до тесту"
            body = f"Ваш код: {code}\n\nКод дійсний {ttl} хв.\n\n— {org}"
            send_email(self.config, self.email, subject, body)
            self.status.setText("Код надіслано повторно.")
            self.status.setStyleSheet("color: #10B981;")
        except Exception as exc:
            self.status.setText(f"Помилка: {exc}")
            self.status.setStyleSheet("color: #EF4444;")


class ConsentDialog(BaseAuthDialog):
    """Діалог згоди."""
    
    def __init__(self, student, test_title, parent=None):
        super().__init__("QuizForge — Згода", parent)
        self.setMinimumWidth(500)
        
        self.root.addWidget(brand_row("logo-client.png", 64))
        
        title = align_center(QLabel("Перед початком"))
        title.setObjectName("titleLabel")
        self.root.addWidget(title)
        
        info = QLabel(f"Учасник: {student.get('name', '')}\nТест: {test_title}")
        info.setObjectName("subtitleLabel")
        self.root.addWidget(info)
        
        rules = QLabel(
            "Під час тесту ведеться запис екрана.\n\n"
            "Заборонено:\n"
            "• перемикатися на інші вікна\n"
            "• використовувати засоби віддаленого доступу\n"
            "• фотографувати завдання"
        )
        rules.setWordWrap(True)
        self.root.addWidget(rules)
        
        btns = QHBoxLayout()
        btn_cancel = QPushButton("Скасувати")
        btn_cancel.setMinimumHeight(42)
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Погоджуюсь і почати")
        btn_ok.setObjectName("primaryButton")
        btn_ok.setMinimumHeight(42)
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        self.root.addLayout(btns)


class FinishedDialog(BaseAuthDialog):
    """Діалог завершення тесту."""
    
    def __init__(self, config, score_info=None, parent=None):
        super().__init__("QuizForge — Завершено", parent)
        
        self.root.addWidget(brand_row("logo-client.png", 64))
        
        check = align_center(QLabel("✓"))
        check.setStyleSheet("font-size: 32px; color: #10B981;")
        self.root.addWidget(check)
        
        title = align_center(QLabel("Тест завершено"))
        title.setObjectName("titleLabel")
        self.root.addWidget(title)
        
        thanks = align_center(QLabel("Дякуємо за участь!"))
        thanks.setObjectName("subtitleLabel")
        self.root.addWidget(thanks)
        
        sent = align_center(QLabel("Звіт надіслано адміністратору."))
        sent.setObjectName("subtitleLabel")
        self.root.addWidget(sent)
        
        btn = QPushButton("Закрити")
        btn.setObjectName("primaryButton")
        btn.setMinimumHeight(48)
        btn.clicked.connect(self.accept)
        self.root.addWidget(btn)
