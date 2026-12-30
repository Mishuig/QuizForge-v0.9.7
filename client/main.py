"""
SecureTest Client — вхід, згода, проходження тесту.
"""

from __future__ import annotations

import logging
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import Qt, QObject, pyqtSignal, QEvent, QTimer
from PyQt6.QtGui import QIcon, QFontDatabase, QFont, QShortcut, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QStackedWidget,
)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.build_info import BUILD
from core.config_loader import load_config
from core.dialogs import Msg
from core.ui_theme import ASSETS, apply_theme
from core.db import get_db
from core.otp import OtpService
from client.auth_dialogs import CodeDialog, ConsentDialog, EmailDialog, FinishedDialog
from client.quiz_ui import FinishedScreen, QuizScreen
from client.lockdown import Lockdown, restore_after_crash

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(ROOT / "client.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("client")


FOCUS_CHECK_MS = 150


def _log_unhandled(exc_type, exc, tb) -> None:
    """Без власного excepthook PyQt6 аварійно завершує процес на будь-якій помилці в обробнику."""
    logger.critical("Необроблена помилка", exc_info=(exc_type, exc, tb))


class ViolationBridge(QObject):
    """Місток для порушень з потоку keyboard hook у GUI-потік."""
    violated = pyqtSignal(str, str)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ClientWindow(QMainWindow):
    def __init__(self, db, config: dict, org_name: str) -> None:
        super().__init__()
        self.db = db
        self.config = config
        self.org_name = org_name
        self.otp = OtpService(db, config)

        self.setWindowTitle("QuizForge — Тестування" + (f", збірка {BUILD}" if BUILD else ""))
        self.setWindowIcon(QIcon(str(ASSETS / "logo-client.png")))
        self.setMinimumSize(720, 520)
        self.resize(960, 720)

        self._dev_shortcut = QShortcut(QKeySequence("Ctrl+Shift+D"), self)
        self._dev_shortcut.activated.connect(self._toggle_dev)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self._email: str = ""
        self._student: dict | None = None
        self._attempt_id: int | None = None
        self._lockdown: Lockdown | None = None
        self._quiz: QuizScreen | None = None

        self._show_email_screen()

    def _clear_stack(self) -> None:
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.deleteLater()

    def _set_card_mode(self, card_mode: bool) -> None:
        """Картка = вікно під розмір. Тест = fullscreen."""
        from core import ui_theme
        is_dark = ui_theme.current_theme() == "dark"
        bg = "#0B0F17" if is_dark else "#F4F6FA"
        
        if card_mode:
            self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
            self.setFixedSize(480, 640)  # Точно під картку
            self.setStyleSheet(f"QMainWindow {{ background-color: {bg}; }}")
            screen = self.screen().geometry()
            self.move((screen.width() - 480) // 2, (screen.height() - 640) // 2)
        else:
            self.setWindowFlags(Qt.WindowType.Window)
            self.setMinimumSize(720, 520)
            self.setMaximumSize(16777215, 16777215)
            self.setStyleSheet("")
            self.showFullScreen()
        self.show()

    def _show_email_screen(self) -> None:
        self.hide()
        dlg = EmailDialog(self.otp, self.config)
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._on_code_sent(dlg.email, dlg.student)
        else:
            self.close()

    def _on_code_sent(self, email: str, student: dict) -> None:
        self._email = email
        self._student = student
        dlg = CodeDialog(self.otp, self.config, email, student)
        result = dlg.exec()
        if result == dlg.DialogCode.Accepted:
            self._on_login_success(dlg.student)
        elif result == 2:
            self.close()
        else:
            self._show_email_screen()

    def _on_login_success(self, student: dict) -> None:
        self._student = student
        test = self.db.fetchone("SELECT * FROM tests WHERE id = ?", (student["test_id"],))
        if not test:
            Msg.critical(self, "Помилка", "Тест не знайдено. Зверніться до адміністратора.")
            self._show_email_screen()
            return
        test = dict(test)
        dlg = ConsentDialog(student, test["title"])
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._start_test(student, test)
        else:
            self._show_email_screen()

    def _start_test(self, student: dict, test: dict) -> None:
        self.showFullScreen()
        attempt_id = self.db.insert(
            "attempts",
            {
                "student_id": student["id"],
                "test_id": test["id"],
                "status": "in_progress",
                "score": 0,
                "max_score": 0,
                "percent": 0,
                "passed": None,
                "start_time": _utc_now_iso(),
                "end_time": None,
                "report_sent": 0,
                "report_path": "",
            },
        )
        self._attempt_id = attempt_id
        self.db.log_audit(
            "attempt_started",
            student["email"],
            f"attempt_id={attempt_id}, test_id={test['id']}",
        )

        questions = [
            dict(r)
            for r in self.db.fetchall(
                "SELECT * FROM questions WHERE test_id = ? ORDER BY order_index, id",
                (test["id"],),
            )
        ]
        if not questions:
            Msg.critical(self, "Помилка", "У тесті немає питань.")
            self.db.update("attempts", {"status": "blocked"}, "id = ?", (attempt_id,))
            self._show_email_screen()
            return

        if test.get("shuffle_questions"):
            random.shuffle(questions)

        self._clear_stack()
        try:
            quiz = QuizScreen(
                db=self.db,
                config=self.config,
                student=student,
                attempt_id=attempt_id,
                test=test,
                questions=questions,
                on_finished=self._on_quiz_finished,
            )
        except Exception as exc:
            logger.exception("Помилка старту тесту")
            Msg.critical(self, "Помилка", f"Не вдалося відкрити тест:\n{exc}")
            self.db.update("attempts", {"status": "blocked"}, "id = ?", (attempt_id,))
            self._show_email_screen()
            return
        self._quiz = quiz
        self.stack.addWidget(quiz)
        self.stack.setCurrentWidget(quiz)

        self._violation_bridge = ViolationBridge()
        def _route_violation(vtype: str, details: str) -> None:
            if vtype == "blocked_key":
                quiz.handle_blocked_key(details or "невідома")
            else:
                quiz.record_violation(vtype, details)
        self._violation_bridge.violated.connect(_route_violation, Qt.ConnectionType.QueuedConnection)
        self._lockdown = Lockdown(
            window=self,
            on_violation=lambda vtype, details: self._violation_bridge.violated.emit(vtype, details),
        )
        try:
            self._lockdown.activate()
        except Exception:
            logger.exception("Не вдалося активувати lockdown")

    def _on_quiz_finished(self) -> None:
        if self._lockdown:
            try:
                self._lockdown.deactivate()
            except Exception:
                logger.exception("Deactivate lockdown")
            self._lockdown = None
        self._quiz = None

        score_info = None
        if self._attempt_id:
            row = self.db.fetchone(
                "SELECT score, max_score, percent, passed FROM attempts WHERE id = ?",
                (self._attempt_id,),
            )
            if row:
                score_info = dict(row)
            self.db.log_audit(
                "attempt_completed",
                (self._student or {}).get("email", ""),
                f"attempt_id={self._attempt_id}",
            )

        self.hide()
        dlg = FinishedDialog(self.config, score_info=score_info)
        dlg.exec()
        self.close()
        return
        # Old code below (unused)
        self._clear_stack()
        screen = FinishedScreen(self.config, score_info=score_info)
        self.stack.addWidget(screen)
        self.stack.setCurrentWidget(screen)

    def _toggle_dev(self) -> None:
        if self._quiz and hasattr(self._quiz, "toggle_dev_mode"):
            self._quiz.toggle_dev_mode()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self._lockdown and self._quiz:
            if self.isMinimized() or not self.isFullScreen():
                QTimer.singleShot(0, self._lockdown.enforce)
            return
        if event.type() == QEvent.Type.ActivationChange:
            if self._lockdown and self._quiz and not self.isActiveWindow():
                # Фокус на мить зникає і тоді, коли він переходить між власними вікнами
                QTimer.singleShot(FOCUS_CHECK_MS, self._check_focus)

    def _check_focus(self) -> None:
        """Порушення лише тоді, коли фокус забрала інша програма."""
        if not self._lockdown or not self._quiz or self._quiz._ignore_focus:
            return
        if QApplication.activeWindow() is not None:
            return
        self._lockdown.regain_focus()
        self._quiz.record_violation("focus_lost", "Втрата фокуса вікна")

    def closeEvent(self, event) -> None:
        if self._lockdown:
            try:
                self._lockdown.deactivate()
            except Exception:
                logger.exception("Deactivate lockdown on close")
            self._lockdown = None

        if self._attempt_id:
            row = self.db.fetchone(
                "SELECT status FROM attempts WHERE id = ?", (self._attempt_id,)
            )
            if row and row["status"] == "in_progress":
                self.db.update(
                    "attempts",
                    {"status": "blocked", "end_time": _utc_now_iso()},
                    "id = ?",
                    (self._attempt_id,),
                )
                self.db.insert(
                    "violations",
                    {
                        "attempt_id": self._attempt_id,
                        "student_id": (self._student or {}).get("id") or 0,
                        "vtype": "emergency_close",
                        "occurred_at": _utc_now_iso(),
                        "question_number": None,
                        "details": "Аварійне закриття програми під час тесту",
                        "screenshot_id": None,
                    },
                )
                self.db.log_audit(
                    "emergency_close",
                    (self._student or {}).get("email", ""),
                    f"attempt_id={self._attempt_id}",
                )
                logger.warning("Аварійне закриття attempt_id=%s", self._attempt_id)
                try:
                    from core.scoring import score_attempt
                    from core.report_builder import build_report, send_report
                    score_attempt(
                        self.db,
                        self._attempt_id,
                        partial_credit=bool(self.config.get("partial_credit")),
                    )
                    rp = build_report(self.db, self._attempt_id)
                    send_report(self.db, self.config, self._attempt_id, rp)
                except Exception:
                    logger.exception("Звіт після аварійного закриття")
        event.accept()


def main() -> int:
    sys.excepthook = _log_unhandled
    restore_after_crash()
    app = QApplication(sys.argv)
    app.setApplicationName("SecureTest Client")
    app.setOrganizationName("SecureTest")
    app.setWindowIcon(QIcon(str(ASSETS / "logo-client.png")))

    try:
        config = load_config()
    except Exception as exc:
        logger.error("Конфіг: %s", exc)
        Msg.critical(None, "Помилка", f"Не вдалося завантажити config.json:\n{exc}")
        return 1

    org = config.get("organization", {})
    org_name = org.get("name", "SecureTest")
    accent = org.get("accent_color", "#3b82f6")
    apply_theme(app, accent, org.get("theme", "light"))

    try:
        db = get_db()
        logger.info("БД: %s", db.db_path)
    except Exception as exc:
        logger.exception("БД")
        Msg.critical(None, "Помилка БД", str(exc))
        return 1

    try:
        from core.report_builder import retry_unsent_reports, process_scheduled_retries
        n = retry_unsent_reports(db, config)
        n2 = process_scheduled_retries(db, config)
        if n2:
            logger.info("Заплановані повтори: %d успішних", n2)
        if n:
            logger.info("Повторно надіслано звітів: %s", n)
    except Exception:
        logger.exception("retry_unsent_reports")

    window = ClientWindow(db, config, org_name)
    # Вікно показується тільки при старті тесту
    # window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
