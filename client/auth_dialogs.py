"""Вхід одним вікном (пошта, код, перевірка комп'ютера, правила) і вікно завершення."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from PyQt6.QtCore import QObject, QRegularExpression, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QRegularExpressionValidator
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget,
    QVBoxLayout, QWidget,
)

from client.monitor import find_blacklisted
from core import ui_theme
from core.mailer import send_email
from core.otp import OtpDenied, OtpInvalid, OtpSendLimit
from core.theme_switch import ThemePillSwitch
from core.ui_kit import align_center, brand_row, field
from core.ui_theme import repolish

logger = logging.getLogger(__name__)

STEPS = ("Пошта", "Код", "Перевірка", "Правила")
REPORT_POLL_MS = 1000
REPORT_WAIT_SEC = 40


class _Mail(QObject):
    """Надсилає лист у фоні, щоб вікно не зависало, поки відповідає поштовий сервер."""

    done = pyqtSignal(str)  # порожній рядок — успіх

    def send(self, config: dict[str, Any], email: str, code: str, ttl: int) -> None:
        threading.Thread(target=self._run, args=(config, email, code, ttl), daemon=True).start()

    def _run(self, config, email, code, ttl) -> None:
        org = (config.get("organization") or {}).get("name") or "QuizForge"
        error = ""
        try:
            send_email(config, email, f"[{org}] Код для входу до тесту",
                       f"Ваш код: {code}\n\nКод дійсний {ttl} хв.\nНікому його не повідомляйте.\n\n— {org}")
        except Exception as exc:
            logger.error("Не вдалося надіслати код: %s", exc)
            error = "Не вдалося надіслати лист із кодом. Перевірте інтернет або зверніться до адміністратора."
        try:
            self.done.emit(error)
        except RuntimeError:
            return  # вікно вже закрили
        if error:
            return
        # Копія адміністратору. Її збій студента не стосується
        admin = (config.get("smtp") or {}).get("from_address") or ""
        if admin and admin.lower() != email.lower():
            try:
                send_email(config, admin, f"[{org}] Код для {email}", f"Код для {email}: {code}")
            except Exception as exc:
                logger.error("Копію коду адміністратору не надіслано: %s", exc)


def _text(text: str, name: str = "bodyLabel") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName(name)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    return lbl


def _button(text: str, handler: Callable[[], None], primary: bool = False) -> QPushButton:
    btn = QPushButton(text)
    btn.setMinimumHeight(46)
    btn.setAutoDefault(False)
    if primary:
        btn.setObjectName("primaryButton")
    btn.clicked.connect(lambda: handler())
    return btn


class LoginWindow(QDialog):
    """Кроки входу. Після accept() у student і test лежать дані для старту тесту."""

    def __init__(self, db, otp, config: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        ui_theme.attach(self)
        self.db, self.otp, self.config = db, otp, config
        self.email = ""
        self.student: dict | None = None
        self.test: dict | None = None
        self.setWindowTitle("QuizForge — Вхід до тесту")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setFixedSize(560, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 22, 36, 26)
        root.setSpacing(18)
        head = QHBoxLayout()
        head.addWidget(brand_row("logo-client-wide.png", 44, centered=False), 1)
        switch = ThemePillSwitch(width=56, height=28, is_dark=ui_theme.current_theme() == "dark")
        switch.toggled.connect(lambda dark: ui_theme.set_theme("dark" if dark else "light"))
        head.addWidget(switch)
        root.addLayout(head)

        steps = QHBoxLayout()
        steps.setSpacing(8)
        self._step_labels = []
        for i, name in enumerate(STEPS, 1):
            lbl = align_center(QLabel(f"{i}. {name}"))
            lbl.setObjectName("stepLabel")
            steps.addWidget(lbl, 1)
            self._step_labels.append(lbl)
        root.addLayout(steps)

        self.pages = QStackedWidget()
        for build in (self._email_page, self._code_page, self._check_page, self._rules_page):
            self.pages.addWidget(build())
        root.addWidget(self.pages, 1)
        self.status = _text("", "errorLabel")
        self.status.hide()
        root.addWidget(self.status)

        self._mail = _Mail()
        self._mail.done.connect(self._on_mail_done)
        self._cooldown = QTimer(self)
        self._cooldown.timeout.connect(self._tick_cooldown)
        self._go(0)

    # ---------- сторінки

    @staticmethod
    def _page(title: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(14)
        lay.addWidget(_text(title, "titleLabel"))
        return page, lay

    def _email_page(self) -> QWidget:
        page, lay = self._page("Вхід до тесту")
        lay.addWidget(_text("Надішлемо на пошту одноразовий код. Паролі не потрібні."))
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("name@company.com")
        self.email_edit.setMinimumHeight(48)
        self.email_edit.returnPressed.connect(self._send_code)
        lay.addWidget(field("Корпоративна пошта", self.email_edit))
        lay.addStretch(1)
        self.btn_send = _button("Отримати код", self._send_code, primary=True)
        lay.addWidget(self.btn_send)
        lay.addWidget(_button("Закрити", self.reject))
        return page

    def _code_page(self) -> QWidget:
        page, lay = self._page("Введіть код із листа")
        self.code_hint = _text("")
        lay.addWidget(self.code_hint)
        self.code_edit = QLineEdit()
        self.code_edit.setObjectName("codeInput")
        self.code_edit.setMaxLength(6)
        self.code_edit.setMinimumHeight(64)
        self.code_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}"), self))
        self.code_edit.setAccessibleName("Код із листа, 6 цифр")
        self.code_edit.textEdited.connect(lambda t: self._check_code() if len(t) == 6 else None)
        lay.addWidget(self.code_edit)
        self.btn_resend = _button("Надіслати код ще раз", self._send_code)
        lay.addWidget(self.btn_resend)
        lay.addStretch(1)
        lay.addWidget(_button("Увійти", self._check_code, primary=True))
        lay.addWidget(_button("← Інша пошта", lambda: self._go(0)))
        return page

    def _check_page(self) -> QWidget:
        page, lay = self._page("Перевірка комп'ютера")
        lay.addWidget(_text("Усуньте зауваження зараз, щоб під час тесту вони не стали порушеннями."))
        self.checks = QVBoxLayout()
        self.checks.setSpacing(10)
        lay.addLayout(self.checks)
        lay.addStretch(1)
        self.btn_check_next = _button("Далі", lambda: self._go(3), primary=True)
        lay.addWidget(self.btn_check_next)
        lay.addWidget(_button("Перевірити ще раз", self._run_checks))
        return page

    def _rules_page(self) -> QWidget:
        page, lay = self._page("Перед початком")
        self.rules_who = _text("")
        lay.addWidget(self.rules_who)
        self.facts = QGridLayout()
        self.facts.setSpacing(10)
        lay.addLayout(self.facts)
        self.rules_text = _text("")
        lay.addWidget(self.rules_text)
        lay.addStretch(1)
        lay.addWidget(_button("Погоджуюсь і починаю тест", self.accept, primary=True))
        lay.addWidget(_button("Скасувати", self.reject))
        return page

    # ---------- переходи

    def _go(self, step: int) -> None:
        self._say("")
        self.pages.setCurrentIndex(step)
        for i, lbl in enumerate(self._step_labels):
            lbl.setProperty("state", "done" if i < step else "current" if i == step else "")
            repolish(lbl)
        if step == 0:
            self.email_edit.setFocus()
        elif step == 1:
            self.code_edit.clear()
            self.code_edit.setFocus()
            self.code_hint.setText(f"Код надіслано на {self.email}. Він діє {self.otp.ttl_minutes} хв. "
                                   "Якщо листа немає, перевірте папку «Спам».")
            self._tick_cooldown()
        elif step == 2:
            self._run_checks()
        elif step == 3:
            self._fill_rules()

    def _say(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _send_code(self) -> None:
        if self.pages.currentIndex() == 0:
            self.email = self.email_edit.text().strip()
        if "@" not in self.email:
            self._say("Введіть адресу пошти повністю, наприклад name@company.com.")
            return
        if not self.btn_send.isEnabled():
            return
        try:
            code, self.student = self.otp.request_code(self.email)
        except OtpDenied as exc:
            self._say(str(exc) if "використано" in str(exc)
                      else "Для цієї пошти немає доступного тесту. Перевірте адресу або зверніться до адміністратора.")
            return
        except OtpSendLimit as exc:
            self._say(str(exc))
            return
        except Exception:
            logger.exception("Помилка запиту коду")
            self._say("Не вдалося звернутися до бази тестів. Спробуйте ще раз або зверніться до адміністратора.")
            return
        self._say("")
        self._cooldown.stop()
        for btn, text in ((self.btn_send, "Надсилаємо код…"), (self.btn_resend, "Надсилаємо код…")):
            btn.setEnabled(False)
            btn.setText(text)
        self._mail.send(self.config, self.email, code, self.otp.ttl_minutes)

    def _on_mail_done(self, error: str) -> None:
        self.btn_send.setEnabled(True)
        self.btn_send.setText("Отримати код")
        self._tick_cooldown()
        if error:
            self._say(error)
        elif self.pages.currentIndex() <= 1:
            self._go(1)

    def _tick_cooldown(self) -> None:
        if not self.btn_send.isEnabled():
            return  # лист ще надсилається
        left = self.otp.seconds_until_resend_allowed(self.email)
        self.btn_resend.setEnabled(left <= 0)
        self.btn_resend.setText(f"Надіслати ще раз через {left} с" if left > 0 else "Надіслати код ще раз")
        if left > 0:
            self._cooldown.start(1000)
        else:
            self._cooldown.stop()

    def _check_code(self) -> None:
        try:
            self.student = self.otp.verify_code(self.email, self.code_edit.text())
        except (OtpInvalid, OtpDenied) as exc:
            self._say(str(exc))
            self.code_edit.selectAll()
            return
        except Exception:
            logger.exception("Помилка перевірки коду")
            self._say("Не вдалося перевірити код. Спробуйте ще раз.")
            return
        self._cooldown.stop()
        row = self.db.fetchone(
            "SELECT t.*, (SELECT COUNT(*) FROM questions q WHERE q.test_id = t.id) AS question_count "
            "FROM tests t WHERE t.id = ?", (self.student["test_id"],))
        if not row or not row["question_count"]:
            # Спробу ще не створено, тож вона не витрачається
            self._go(0)
            self._say("У призначеному тесті немає питань. Зверніться до адміністратора.")
            return
        self.test = dict(row)
        self._go(2)

    # ---------- перевірка комп'ютера

    def _run_checks(self) -> None:
        while self.checks.count():
            self.checks.takeAt(0).widget().deleteLater()
        found = find_blacklisted(self.config.get("process_blacklist") or [])
        if found:
            self._add_check(False, "Запущено заборонені програми",
                            f"Закрийте: {', '.join(found)}. Інакше програма запише порушення.")
        else:
            self._add_check(True, "Заборонених програм не знайдено", "")
        screens = len(QApplication.screens())
        if screens > 1:
            self._add_check(True, f"Екранів: {screens}",
                            "Тест буде на одному, решту програма закриє. Не підключайте нові екрани під час тесту.")
        else:
            self._add_check(True, "Один екран", "Не підключайте інші екрани під час тесту.")
        self.btn_check_next.setText("Продовжити попри зауваження" if found else "Далі")

    def _add_check(self, ok: bool, title: str, text: str) -> None:
        card = QFrame()
        card.setObjectName("statCard")
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(14)
        icon = QLabel("✓" if ok else "!")
        icon.setObjectName("dialogIcon")
        icon.setProperty("kind", "ok" if ok else "warn")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(icon, alignment=Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.addWidget(_text(title, "sectionLabel"))
        if text:
            texts.addWidget(_text(text))
        row.addLayout(texts, 1)
        self.checks.addWidget(card)

    # ---------- правила

    def _fill_rules(self) -> None:
        student, test = self.student, self.test
        self.rules_who.setText(f"{student.get('full_name', '')}\n{test['title']}")
        used = self.db.fetchone("SELECT COUNT(*) AS c FROM attempts WHERE student_id = ? AND status != 'waiting'",
                                (student["id"],))["c"]
        minutes = int(test["time_limit_minutes"] or 0)
        while self.facts.count():
            self.facts.takeAt(0).widget().deleteLater()
        for i, (caption, value) in enumerate((
            ("Питань", str(test["question_count"])),
            ("Час", f"{minutes} хв" if minutes else "без ліміту"),
            ("Прохідний бал", f"{test['pass_percent']:g}%" if test["pass_percent"] else "немає"),
            ("Спроба", f"{used + 1} з {student.get('attempts_allowed') or 1}"),
        )):
            card = QFrame()
            card.setObjectName("statCard")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.addWidget(_text(caption, "fieldLabel"))
            lay.addWidget(_text(value, "sectionLabel"))
            self.facts.addWidget(card, 0, i)
        rules = [
            "Не перемикайтеся на інші вікна та програми.",
            "Не користуйтеся віддаленим доступом.",
            "Не фотографуйте й не копіюйте завдання.",
        ]
        if test.get("no_return"):
            rules.insert(0, "Повернутися до попереднього питання не можна.")
        self.rules_text.setText(
            "\n".join(f"•  {r}" for r in rules)
            + "\n\nПрограма робить знімки екрана й записує порушення у звіт. "
              "Якщо закрити її під час тесту, спроба буде використана.")


class FinishedDialog(QDialog):
    """Підсумок спроби. Про звіт каже лише те, що справді сталося."""

    def __init__(self, db, config: dict[str, Any], attempt_id: int, timed_out: bool = False, parent=None) -> None:
        super().__init__(parent)
        ui_theme.attach(self)
        self.db, self.attempt_id = db, attempt_id
        self.setWindowTitle("QuizForge — Тест завершено")
        attempt = db.fetchone("SELECT * FROM attempts WHERE id = ?", (attempt_id,))
        aborted = attempt["status"] == "aborted"

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 26)
        root.setSpacing(16)
        root.addWidget(brand_row("logo-client-wide.png", 44))
        title = "Час вийшов, тест завершено" if timed_out else "Тест завершено без результату" if aborted else "Тест завершено"
        root.addWidget(align_center(_text(title, "titleLabel")))
        if aborted:
            root.addWidget(align_center(_text("Ви завершили тест після порушення. Спробу використано.")))
        elif config.get("show_score_to_student"):
            score = align_center(_text(f"{attempt['percent']:g}%", "scoreLabel"))
            root.addWidget(score)
            text = f"Балів: {attempt['score']:g} з {attempt['max_score']:g}"
            if attempt["passed"] is not None:
                text = ("Тест складено. " if attempt["passed"] else "Тест не складено. ") + text
            root.addWidget(align_center(_text(text)))
        else:
            root.addWidget(align_center(_text("Відповіді збережено. Результат повідомить адміністратор.")))
        self.report = align_center(_text("Надсилаємо звіт адміністратору…", "subtitleLabel"))
        root.addWidget(self.report)
        root.addWidget(_button("Закрити", self.accept, primary=True))

        self.resize(480, self.sizeHint().height())
        self._waited = 0
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._check_report)
        self._poll.start(REPORT_POLL_MS)

    def _check_report(self) -> None:
        self._waited += 1
        row = self.db.fetchone("SELECT report_sent FROM attempts WHERE id = ?", (self.attempt_id,))
        if row and row["report_sent"]:
            self.report.setText("Звіт надіслано адміністратору.")
            self._poll.stop()
        elif self._waited >= REPORT_WAIT_SEC:
            self.report.setText("Звіт поки не надіслано. Програма спробує ще раз під час наступного запуску.")
            self._poll.stop()
