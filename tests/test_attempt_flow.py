"""Завершення спроби, міграція БД і відкриті питання."""
import sqlite3

import pytest

pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtWidgets import QApplication

from admin import tests_tab
from client import quiz_ui
from core.db import SCHEMA_VERSION, Database
from core.otp import OtpDenied, OtpService
from core.scoring import score_attempt

app = QApplication.instance() or QApplication([])
NOW = "2026-01-01T00:00:00+00:00"


def _fill(db, qtype="open"):
    test_id = db.insert("tests", {"title": "T", "created_at": NOW})
    student_id = db.insert("students", {"full_name": "Іван", "email": "i@x.com", "test_id": test_id})
    question_id = db.insert("questions", {"test_id": test_id, "text": "Столиця?", "qtype": qtype})
    attempt_id = db.insert("attempts", {"student_id": student_id, "test_id": test_id, "status": "in_progress"})
    return test_id, student_id, question_id, attempt_id


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


@pytest.fixture
def quiz(db, monkeypatch):
    monkeypatch.setattr(quiz_ui, "capture_screenshot", lambda *a, **k: None)
    test_id, student_id, _, attempt_id = _fill(db)
    db.insert("questions", {"test_id": test_id, "text": "Друге", "qtype": "open", "order_index": 1})
    finished = []
    screen = quiz_ui.QuizScreen(
        db, {}, dict(db.fetchone("SELECT * FROM students")), attempt_id,
        dict(db.fetchone("SELECT * FROM tests")),
        [dict(r) for r in db.fetchall("SELECT * FROM questions ORDER BY id")],
        lambda: finished.append(1),
    )
    screen.finished_calls = finished
    yield screen
    screen._tick_timer.stop()
    screen._stop_monitors()
    screen.deleteLater()


def test_abort_after_violation(db, quiz, monkeypatch):
    """Раніше тут падав CHECK constraint і програма аварійно закривалася."""
    monkeypatch.setattr(quiz_ui.Msg, "question", staticmethod(lambda *a, **k: quiz_ui.Msg.StandardButton.Yes))
    quiz.handle_blocked_key("Alt+F4")
    assert quiz.finished_calls == [1]
    assert db.fetchone("SELECT status FROM attempts")["status"] == "aborted"
    assert db.fetchone("SELECT COUNT(*) FROM reports")[0] == 1
    with pytest.raises(OtpDenied):  # спробу витрачено
        OtpService(db, {}).check_access("i@x.com")


def test_lockdown_is_released_when_db_fails(quiz, monkeypatch):
    def broken(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(quiz.db, "update", broken)
    with pytest.raises(sqlite3.OperationalError):
        quiz._finish()
    assert quiz.finished_calls == [1]


def test_violations_do_not_stack_dialogs(db, quiz, monkeypatch):
    shown = []

    def question(*_a, **_k):
        shown.append(1)
        quiz.handle_blocked_key("Alt+Tab")
        quiz.record_violation("focus_lost")
        return quiz_ui.Msg.StandardButton.No

    monkeypatch.setattr(quiz_ui.Msg, "question", staticmethod(question))
    monkeypatch.setattr(quiz_ui.Msg, "warning", staticmethod(lambda *a, **k: shown.append(1)))
    quiz.handle_blocked_key("Alt+F4")
    assert shown == [1]
    assert db.fetchone("SELECT COUNT(*) FROM violations")[0] == 3


def test_font_size_survives_next_question(quiz):
    quiz._font_increase()
    quiz._next()
    assert "25px" in quiz.question_label.styleSheet()


def test_migration_keeps_data(tmp_path):
    path = tmp_path / "old.db"
    db = Database(path)
    _, student_id, question_id, attempt_id = _fill(db)
    db.insert("answers", {"attempt_id": attempt_id, "question_id": question_id, "selected": "Київ"})
    db.insert("violations", {"attempt_id": attempt_id, "student_id": student_id, "vtype": "x", "occurred_at": NOW})
    # Повертаємо БД до схеми v1
    conn = sqlite3.connect(path)
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'attempts'").fetchone()[0]
    conn.executescript(
        "PRAGMA foreign_keys=OFF;"
        + sql.replace("attempts", "attempts_old", 1).replace(", 'aborted'", "") + ";"
        "INSERT INTO attempts_old SELECT * FROM attempts; DROP TABLE attempts;"
        "ALTER TABLE attempts_old RENAME TO attempts; UPDATE schema_version SET version = 1;"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE attempts SET status = 'aborted'")
    conn.close()

    db = Database(path)
    db.update("attempts", {"status": "aborted"}, "id = ?", (attempt_id,))
    assert db.fetchone("SELECT version FROM schema_version")[0] == SCHEMA_VERSION
    assert db.fetchone("SELECT selected FROM answers")[0] == "Київ"
    assert db.fetchone("SELECT COUNT(*) FROM violations")[0] == 1
    assert db.fetchall("PRAGMA foreign_key_check") == []
    db.execute("DELETE FROM attempts")  # каскад працює й після міграції
    assert db.fetchone("SELECT COUNT(*) FROM answers")[0] == 0
    assert (tmp_path / "old.db.v1.bak").is_file()


def test_open_question_editor(db, monkeypatch):
    _, _, question_id, attempt_id = _fill(db)
    warnings = []
    monkeypatch.setattr(tests_tab.Msg, "information", staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(tests_tab.Msg, "warning", staticmethod(lambda *a, **k: warnings.append(a[-1])))
    tab = tests_tab.TestsTab(db)
    tab.tests_list.setCurrentRow(0)
    tab.questions_list.setCurrentRow(0)
    tab._save_all()
    assert len(warnings) == 1  # без допустимої відповіді не зберігається

    tab.open_answers_edit.setText("Київ; Kyiv")
    tab._save_all()
    tab.questions_list.setCurrentRow(0)
    assert tab.open_answers_edit.text() == "Київ; Kyiv"
    db.insert("answers", {"attempt_id": attempt_id, "question_id": question_id, "selected": "київ"})
    assert score_attempt(db, attempt_id)["percent"] == 100
