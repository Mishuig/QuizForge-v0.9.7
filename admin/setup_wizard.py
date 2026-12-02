"""
First-run setup wizard for QuizForge Security Mod.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QLineEdit, QPushButton,
    QMessageBox, QTextEdit, QHBoxLayout,
)

from core.secure_auth import SecureAuth

logger = logging.getLogger(__name__)


class SetupWizard(QDialog):
    """First-run setup: master password → admin password → recovery codes."""

    def __init__(self, db_path: Path, parent=None):
        super().__init__(parent)
        self.auth = SecureAuth(db_path)
        self.recovery_codes: list[str] = []
        self.setWindowTitle("QuizForge — Початкове налаштування")
        self.setMinimumWidth(400)
        self._step = 0
        self._build_ui()

    def _build_ui(self):
        self.layout = QVBoxLayout(self)
        self.layout.setSpacing(12)

        self.title = QLabel("Створення майстер-пароля")
        self.title.setStyleSheet("font-size: 16px; font-weight: bold;")
        self.layout.addWidget(self.title)

        self.desc = QLabel("Майстер-пароль використовується для відновлення доступу.")
        self.desc.setWordWrap(True)
        self.layout.addWidget(self.desc)

        self.input1 = QLineEdit()
        self.input1.setPlaceholderText("Майстер-пароль")
        self.input1.setEchoMode(QLineEdit.EchoMode.Password)
        self.layout.addWidget(self.input1)

        self.input2 = QLineEdit()
        self.input2.setPlaceholderText("Підтвердіть майстер-пароль")
        self.input2.setEchoMode(QLineEdit.EchoMode.Password)
        self.layout.addWidget(self.input2)

        self.btn = QPushButton("Далі")
        self.btn.clicked.connect(self._next)
        self.layout.addWidget(self.btn)

        self.codes_view = QTextEdit()
        self.codes_view.setReadOnly(True)
        self.codes_view.hide()
        self.layout.addWidget(self.codes_view)

    def _next(self):
        if self._step == 0:
            self._setup_master()
        elif self._step == 1:
            self._setup_password()
        else:
            self.accept()

    def _setup_master(self):
        p1, p2 = self.input1.text(), self.input2.text()
        if len(p1) < 8:
            QMessageBox.warning(self, "Помилка", "Мінімум 8 символів")
            return
        if p1 != p2:
            QMessageBox.warning(self, "Помилка", "Паролі не співпадають")
            return
        self._master = p1
        self._step = 1
        self.title.setText("Створення пароля адміна")
        self.desc.setText("Цей пароль використовується для входу.")
        self.input1.clear()
        self.input1.setPlaceholderText("Пароль адміна")
        self.input2.clear()
        self.input2.setPlaceholderText("Підтвердіть пароль")

    def _setup_password(self):
        p1, p2 = self.input1.text(), self.input2.text()
        if len(p1) < 6:
            QMessageBox.warning(self, "Помилка", "Мінімум 6 символів")
            return
        if p1 != p2:
            QMessageBox.warning(self, "Помилка", "Паролі не співпадають")
            return
        try:
            self.recovery_codes = self.auth.initialize(p1, self._master)
        except Exception as e:
            QMessageBox.critical(self, "Помилка", str(e))
            return
        self._show_codes()

    def _show_codes(self):
        self._step = 2
        self.title.setText("Коди відновлення")
        self.desc.setText("Збережіть ці коди! Вони показуються один раз.")
        self.input1.hide()
        self.input2.hide()
        self.codes_view.setText("\n".join(self.recovery_codes))
        self.codes_view.show()
        self.btn.setText("Завершити")


class LoginDialog(QDialog):
    """Login dialog with recovery option."""

    def __init__(self, db_path: Path, parent=None):
        super().__init__(parent)
        self.auth = SecureAuth(db_path)
        self.setWindowTitle("QuizForge — Вхід")
        self.setMinimumWidth(350)
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(QLabel("Вхід адміністратора"))

        self.password = QLineEdit()
        self.password.setPlaceholderText("Пароль")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.password)

        btn_row = QHBoxLayout()
        self.btn_login = QPushButton("Увійти")
        self.btn_login.clicked.connect(self._login)
        btn_row.addWidget(self.btn_login)

        self.btn_recovery = QPushButton("Відновлення")
        self.btn_recovery.clicked.connect(self._recovery)
        btn_row.addWidget(self.btn_recovery)
        layout.addLayout(btn_row)

    def _login(self):
        if self.auth.verify_password(self.password.text()):
            self.accept()
        else:
            QMessageBox.warning(self, "Помилка", "Невірний пароль")

    def _recovery(self):
        from PyQt6.QtWidgets import QInputDialog
        code, ok = QInputDialog.getText(self, "Відновлення", "Введіть код відновлення або майстер-пароль:")
        if not ok or not code:
            return
        if self.auth.use_recovery_code(code) or self.auth.verify_master(code):
            new_pwd, ok2 = QInputDialog.getText(self, "Новий пароль", "Введіть новий пароль:", QLineEdit.EchoMode.Password)
            if ok2 and len(new_pwd) >= 6:
                self.auth.reset_password(new_pwd)
                QMessageBox.information(self, "Успіх", "Пароль змінено. Увійдіть з новим паролем.")
            else:
                QMessageBox.warning(self, "Помилка", "Пароль занадто короткий")
        else:
            QMessageBox.warning(self, "Помилка", "Невірний код")
