"""Тести поведінки інтерфейсу: вибір відповіді, порядок варіантів, незбережені правки, таблиці."""

import pytest

pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from core import ui_theme
from core.db import Database
from core.dialogs import Msg, ThemedDialog

app = QApplication.instance() or QApplication([])

NOW = "2026-01-01T10:00:00+00:00"


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


@pytest.fixture
def themed(monkeypatch):
    monkeypatch.setattr(ui_theme, "_load_pref", lambda: None)
    ui_theme.apply_theme(app, "#00a9e0", "light")
    yield
    app.setStyleSheet("")


def _seed(db, option="Варіант"):
    tid = db.insert("tests", {"title": "Тест А", "shuffle_options": 1, "created_at": NOW})
    for n in range(2):
        qid = db.insert("questions", {"test_id": tid, "text": f"Питання {n + 1}", "qtype": "single", "order_index": n})
        for i in range(8):
            db.insert("options", {"question_id": qid, "text": f"{option} {i}", "is_correct": int(i == 0), "order_index": i})
    sid = db.insert("students", {"full_name": "Коваленко Олена", "email": "a@b.c", "test_id": tid})
    return tid, sid


@pytest.fixture
def make_quiz(db, monkeypatch):
    import client.quiz_ui as quiz_ui

    monkeypatch.setattr(quiz_ui.QuizScreen, "_start_monitors", lambda self: None)
    monkeypatch.setattr(quiz_ui, "capture_screenshot", lambda *a, **k: None)
    screens = []

    def make(option="Варіант"):
        tid, sid = _seed(db, option)
        aid = db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "in_progress", "start_time": NOW})
        screen = quiz_ui.QuizScreen(
            db, {}, dict(db.fetchone("SELECT * FROM students")), aid, dict(db.fetchone("SELECT * FROM tests")),
            [dict(r) for r in db.fetchall("SELECT * FROM questions ORDER BY order_index")], lambda: None,
        )
        screen.resize(1000, 800)
        screen.show()
        app.processEvents()
        screens.append(screen)
        return screen

    yield make
    for s in screens:
        s._finished = True
        s._tick_timer.stop()
        s.close()


# ---------- Екран тесту

@pytest.mark.parametrize("option", ["Варіант", "Довгий текст " * 100])
def test_click_on_answer_text_selects_it(make_quiz, option):
    quiz = make_quiz(option)
    label = quiz.answers_layout.itemAt(2).widget().findChild(QLabel)
    QTest.mouseClick(label.window().windowHandle(), Qt.MouseButton.LeftButton,
                     pos=label.mapTo(quiz, QPoint(30, 10)))
    assert [b.isChecked() for b in quiz._option_widgets].index(True) == 2
    saved = quiz.db.fetchone("SELECT selected FROM answers")["selected"]
    assert saved == f"[{quiz._option_widgets[2].property('option_id')}]"


def test_option_order_is_stable_within_attempt(make_quiz):
    quiz = make_quiz()

    def order():
        return [b.property("option_id") for b in quiz._option_widgets]

    first = order()
    for _ in range(5):
        quiz._show_question(1)
        quiz._show_question(0)
        assert order() == first


def test_violation_dialog_highlights_continue(make_quiz, monkeypatch):
    seen = {}

    def fake_exec(self):
        for b in self.findChildren(QPushButton):
            seen[b.text()] = (b.objectName(), b.isDefault())
        return 0

    monkeypatch.setattr(ThemedDialog, "exec", fake_exec)
    make_quiz().handle_blocked_key("Alt+Tab")
    assert seen["Продовжити"] == ("primaryButton", True)
    assert seen["Завершити"] == ("dangerButton", False)


def test_consent_shows_student_name():
    from client.auth_dialogs import ConsentDialog

    dlg = ConsentDialog({"full_name": "Коваленко Олена"}, "Тест А")
    assert any("Коваленко Олена" in label.text() for label in dlg.findChildren(QLabel))


# ---------- Стилі

def test_disabled_primary_button_looks_disabled(themed):
    btn = QPushButton("Далі")
    btn.setObjectName("primaryButton")
    btn.resize(140, 46)
    active = btn.grab().toImage()
    btn.setEnabled(False)
    assert btn.grab().toImage() != active


def test_selected_list_item_uses_theme_text_color(themed):
    qss = app.styleSheet()
    rule = qss.split("QListWidget::item:selected {")[1].split("}")[0]
    assert f"color: {ui_theme.PALETTES['light']['TEXT']}" in rule


# ---------- Редактор тестів

@pytest.fixture
def tab(db):
    from admin.tests_tab import TestsTab

    _seed(db)
    db.insert("tests", {"title": "Тест Б", "created_at": NOW})
    tab = TestsTab(db)
    tab.tests_list.setCurrentRow(0)
    tab.questions_list.setCurrentRow(0)
    return tab


def _answer(monkeypatch, value):
    calls = []
    monkeypatch.setattr(Msg, "choice", staticmethod(lambda *a, **k: calls.append(a) or value))
    return calls


CANCEL, SAVE, DISCARD = -1, 0, 1


def test_no_prompt_without_changes(tab, monkeypatch):
    calls = _answer(monkeypatch, CANCEL)
    tab.questions_list.setCurrentRow(1)
    tab.tests_list.setCurrentRow(1)
    QTest.qWait(10)
    assert not calls and tab.title_edit.text() == "Тест Б"


@pytest.mark.parametrize("choice, row, editor, stored", [
    (CANCEL, 0, "Змінено", "Питання 1"),
    (DISCARD, 1, "Питання 2", "Питання 1"),
    (SAVE, 1, "Питання 2", "Змінено"),
])
def test_switching_question_with_changes(tab, db, monkeypatch, choice, row, editor, stored):
    calls = _answer(monkeypatch, choice)
    tab.q_text.setPlainText("Змінено")
    tab.questions_list.setCurrentRow(1)
    QTest.qWait(10)
    assert len(calls) == 1
    assert tab.questions_list.currentRow() == row
    assert tab.q_text.toPlainText() == editor
    assert db.fetchone("SELECT text FROM questions ORDER BY id")["text"] == stored


def test_invalid_question_keeps_editor_open(tab, monkeypatch):
    _answer(monkeypatch, SAVE)
    monkeypatch.setattr(Msg, "warning", staticmethod(lambda *a, **k: None))
    tab.q_text.clear()
    tab.questions_list.setCurrentRow(1)
    QTest.qWait(10)
    assert tab.questions_list.currentRow() == 0


@pytest.mark.parametrize("choice, title, stored", [
    (CANCEL, "Нова назва", "Тест А"),
    (DISCARD, "Тест Б", "Тест А"),
    (SAVE, "Тест Б", "Нова назва"),
])
def test_switching_test_with_changed_properties(tab, db, monkeypatch, choice, title, stored):
    _answer(monkeypatch, choice)
    tab.title_edit.setText("Нова назва")
    tab.tests_list.setCurrentRow(1)
    QTest.qWait(10)
    assert tab.title_edit.text() == title
    assert db.fetchone("SELECT title FROM tests ORDER BY id")["title"] == stored


def test_save_and_move_keep_question_open(tab, db, monkeypatch):
    monkeypatch.setattr(Msg, "information", staticmethod(lambda *a, **k: None))
    qid = tab._current_question_id
    tab.q_text.setPlainText("Змінено")
    tab._move_question(1)
    assert tab.q_text.toPlainText() == "Змінено"  # переміщення не стирає правок
    tab._save_question()
    assert tab._current_question_id == qid and tab.questions_list.currentRow() == 1
    assert tab.questions_list.currentItem().text() == "2. Змінено"
    assert not tab._question_dirty()


def test_delete_test_clears_editor(tab, monkeypatch):
    monkeypatch.setattr(Msg, "question", staticmethod(lambda *a, **k: Msg.StandardButton.Yes))
    tab.q_text.setPlainText("Змінено")
    tab._delete_test()
    assert tab._current_test_id is None and tab._current_question_id is None
    assert tab.questions_list.count() == 0 and tab.confirm_leave()


# ---------- Таблиці

def test_status_and_time_are_visible(db, themed):
    from admin.results_tab import ResultsTab
    from admin.students_tab import StudentsTab

    tid, sid = _seed(db)
    db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "aborted", "start_time": NOW,
                           "end_time": "2026-01-01T10:17:05+00:00"})
    db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "aborted", "start_time": NOW})
    results, students = ResultsTab(db, {}), StudentsTab(db, {})
    for widget, column in ((results, 7), (students, 4)):
        widget.resize(1100, 600)
        widget.show()
        app.processEvents()
        table = widget.table
        assert "Завершено користувачем" in table.item(0, column).text()
        assert table.columnWidth(column) >= table.sizeHintForColumn(column)
    assert [results.table.item(i, 5).text() for i in range(2)] == ["—", "17:05"]
