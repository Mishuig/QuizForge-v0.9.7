"""Тести поведінки інтерфейсу: вибір відповіді, порядок варіантів, незбережені правки, таблиці."""

import sqlite3

import pytest

pytest.importorskip("PyQt6.QtWidgets", exc_type=ImportError)

from PyQt6.QtCore import QPoint, Qt, QTimer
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

    def make(option="Варіант", **props):
        tid, sid = _seed(db, option)
        if props:
            db.update("tests", props, "id = ?", (tid,))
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
    label = quiz.answers_layout.itemAt(2).widget().label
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
    make_quiz().handle_blocked_key("Alt+F4")
    assert seen["Продовжити тест"] == ("primaryButton", True)
    assert seen["Завершити без результату"] == ("dangerButton", False)


def test_blocked_key_shows_banner_not_dialog(make_quiz, monkeypatch):
    monkeypatch.setattr(ThemedDialog, "exec", lambda self: pytest.fail("вікно закриває питання"))
    quiz = make_quiz()
    quiz.handle_blocked_key("Alt+Tab")
    assert quiz.notice.isVisible() and "Alt+Tab" in quiz.notice_label.text()
    assert "Порушень: 1" in quiz.rec_label.text()


def test_question_map_and_flags(make_quiz):
    quiz = make_quiz()
    QTest.keyClick(quiz.window().windowHandle(), Qt.Key.Key_2)
    assert quiz._option_widgets[1].isChecked()
    quiz.btn_flag.click()
    quiz.question_map.cells[1].click()
    assert quiz._index == 1
    first = quiz.question_map.cells[0]
    assert first.property("answered") and first.property("flagged") and not first.property("current")
    assert quiz.question_map.title.text() == "Відповіді: 1 з 2" and quiz._unanswered() == [1]
    QTest.keyClick(quiz.window().windowHandle(), Qt.Key.Key_Left)
    assert quiz._index == 0


def test_no_return_mode(db, make_quiz, monkeypatch):
    answers = [Msg.StandardButton.No, Msg.StandardButton.Yes]
    monkeypatch.setattr(Msg, "question", staticmethod(lambda *a, **k: answers.pop(0)))
    quiz = make_quiz(no_return=1)
    quiz._next()
    assert quiz._index == 0  # пропускати передумав
    quiz._next()
    quiz._prev()
    quiz.question_map.cells[0].click()
    assert quiz._index == 1


def test_time_warning_and_timeout_close_open_dialog(make_quiz):
    quiz = make_quiz(time_limit_minutes=6)
    quiz._seconds_left = 301
    quiz._on_tick()
    assert quiz.notice.isVisible() and "5 хвилин" in quiz.notice_label.text()
    quiz._seconds_left = 1
    QTimer.singleShot(50, quiz._on_tick)
    quiz._confirm_finish()  # вікно відкрите, коли час виходить
    assert quiz._finished and quiz.timed_out
    assert quiz.db.fetchone("SELECT status FROM attempts")["status"] == "completed"


def test_question_text_is_not_treated_as_html(make_quiz):
    quiz = make_quiz("Тег <b>")
    assert quiz._cards[0].label.textFormat() == Qt.TextFormat.PlainText


def test_failed_save_is_visible(make_quiz, monkeypatch):
    quiz = make_quiz()

    def broken(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(quiz, "_store_answer", broken)
    quiz._option_widgets[0].click()
    assert quiz.save_label.text() == "Не збережено"


@pytest.mark.parametrize("points, text", [(1, "1 бал"), (2, "2 бали"), (5, "5 балів"), (11, "11 балів"), (21, "21 бал"), (1.5, "1,5 бала")])
def test_points_text(points, text):
    from client.quiz_ui import _points_text

    assert _points_text(points) == text


# ---------- Вхід

@pytest.fixture
def login(db, monkeypatch):
    import client.auth_dialogs as auth
    from core.otp import OtpService

    _seed(db)
    sent = []
    monkeypatch.setattr(auth, "send_email", lambda _cfg, to, _subject, body: sent.append((to, body)))
    monkeypatch.setattr(auth, "find_blacklisted", lambda _b: [])
    window = auth.LoginWindow(db, OtpService(db, {}), {})
    window.sent = sent
    yield window
    window.close()


def _wait(condition):
    for _ in range(100):
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("не дочекались")


def test_login_goes_through_all_steps(login):
    login.email_edit.setText("a@b.c")
    login.btn_send.click()
    assert not login.btn_send.isEnabled()  # лист іде у фоні
    _wait(lambda: login.pages.currentIndex() == 1)
    assert not login.btn_resend.isEnabled() and "через" in login.btn_resend.text()
    code = login.sent[0][1].split("Ваш код: ")[1][:6]
    QTest.keyClicks(login.code_edit, code)  # кнопка не потрібна
    assert login.pages.currentIndex() == 2
    login.btn_check_next.click()
    assert login.pages.currentIndex() == 3
    assert "Коваленко Олена" in login.rules_who.text() and login.test["title"] == "Тест А"
    assert "1 з 1" in [w.text() for w in login.findChildren(QLabel)]


def test_login_wrong_code_and_mail_failure(login, monkeypatch):
    import client.auth_dialogs as auth

    login.email_edit.setText("stranger@b.c")
    login._send_code()
    assert "немає доступного тесту" in login.status.text() and login.pages.currentIndex() == 0

    def broken(*_a):
        raise OSError("no network")

    monkeypatch.setattr(auth, "send_email", broken)
    login.email_edit.setText("a@b.c")
    login._send_code()
    _wait(login.btn_send.isEnabled)
    assert "Не вдалося надіслати" in login.status.text() and login.pages.currentIndex() == 0


def test_login_refuses_empty_test_without_attempt(login, db):
    db.execute("DELETE FROM questions")
    login.email = "a@b.c"
    code, _ = login.otp.request_code("a@b.c")
    login.pages.setCurrentIndex(1)
    login.code_edit.setText(code)
    login._check_code()
    assert "немає питань" in login.status.text()
    assert db.fetchone("SELECT COUNT(*) AS c FROM attempts")["c"] == 0


def test_login_reports_forbidden_programs(login, monkeypatch):
    import client.auth_dialogs as auth

    monkeypatch.setattr(auth, "find_blacklisted", lambda _b: ["anydesk.exe"])
    login._go(2)
    assert any("anydesk.exe" in w.text() for w in login.findChildren(QLabel))
    assert login.btn_check_next.isEnabled()


@pytest.mark.parametrize("show, text", [(True, "90%"), (False, "Результат повідомить адміністратор")])
def test_finished_dialog(db, show, text):
    from client.auth_dialogs import FinishedDialog

    tid, sid = _seed(db)
    aid = db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "completed", "start_time": NOW,
                                 "score": 9, "max_score": 10, "percent": 90, "passed": 1})
    dlg = FinishedDialog(db, {"show_score_to_student": show}, aid)
    assert any(text in w.text() for w in dlg.findChildren(QLabel))
    dlg._check_report()
    assert "Надсилаємо" in dlg.report.text()
    db.update("attempts", {"report_sent": 1}, "id = ?", (aid,))
    dlg._check_report()
    assert dlg.report.text() == "Звіт надіслано адміністратору."


# ---------- Стилі

def test_disabled_primary_button_looks_disabled(themed):
    btn = QPushButton("Далі")
    btn.setObjectName("primaryButton")
    btn.resize(140, 46)
    ui_theme.attach(btn)
    active = btn.grab().toImage()
    btn.setEnabled(False)
    assert btn.grab().toImage() != active


@pytest.mark.parametrize("accent", ["#00a9e0", "#3b82f6", "#ffff00", "#0b3d91"])
def test_button_accent_is_readable(accent):
    from PyQt6.QtGui import QColor

    color = QColor(ui_theme.button_accent(accent))
    assert 1.05 / (ui_theme._luminance(color) + 0.05) >= 4.5


def test_selected_list_item_uses_theme_text_color(themed):
    qss = ui_theme._render_qss("#00a9e0", "light")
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
    tab._save_all()
    assert tab._current_question_id == qid and tab.questions_list.currentRow() == 1
    assert tab.questions_list.currentItem().text() == "2. Змінено"
    assert not tab._question_dirty()


def test_delete_test_clears_editor(tab, monkeypatch):
    monkeypatch.setattr(Msg, "question", staticmethod(lambda *a, **k: Msg.StandardButton.Yes))
    tab.q_text.setPlainText("Змінено")
    tab._delete_test()
    assert tab._current_test_id is None and tab._current_question_id is None
    assert tab.questions_list.count() == 0 and tab.confirm_leave()


def test_unready_questions_are_marked(tab, db):
    db.execute("UPDATE options SET is_correct = 0 WHERE question_id = 2")
    tab._load_tests(tab._current_test_id)
    tab._load_questions(tab._current_test_id)
    assert "не готові: 1" in tab.tests_list.item(0).text()
    assert "немає питань" in tab.tests_list.item(1).text()
    assert [tab.questions_list.item(i).text() for i in range(2)] == ["1. Питання 1", "2. ⚠ Питання 2"]


def test_reorder_by_dragging_keeps_edits(tab, db):
    tab.q_text.setPlainText("Змінено")
    tab.questions_list.model().moveRow(tab.questions_list.rootIndex(), 0, tab.questions_list.rootIndex(), 2)
    QTest.qWait(10)
    assert [r["id"] for r in db.fetchall("SELECT id FROM questions ORDER BY order_index")] == [2, 1]
    assert tab.q_text.toPlainText() == "Змінено" and tab.questions_list.currentRow() == 1


def test_duplicate_question_and_test(tab, db):
    tab._duplicate_question()
    assert tab.questions_list.count() == 3 and len(tab._option_rows) == 8
    tab._duplicate_test()
    copy = db.fetchone("SELECT * FROM tests WHERE title = 'Тест А (копія)'")
    assert copy["shuffle_options"] == 1 and tab._current_test_id == copy["id"]
    assert db.fetchone("SELECT COUNT(*) AS c FROM questions WHERE test_id = ?", (copy["id"],))["c"] == 3
    assert not any(problem for _q, problem in tab._questions(copy["id"]))


def test_one_save_for_question_and_properties(tab, db):
    tab._open_editor()
    tab.q_text.setPlainText("Змінено")
    tab.no_return_cb.setChecked(True)
    tab._save_all()
    assert db.fetchone("SELECT no_return FROM tests WHERE id = 1")["no_return"] == 1
    assert db.fetchone("SELECT text FROM questions WHERE id = 1")["text"] == "Змінено"
    tab._close_editor()
    assert tab.pages.currentIndex() == 0


# ---------- Користувачі, результати, перегляд спроби

@pytest.fixture
def school(db):
    """Троє користувачів; у першого складена спроба з порушенням, у другого нескладена."""
    tid, sid = _seed(db)
    db.update("tests", {"pass_percent": 80}, "id = ?", (tid,))
    other = db.insert("students", {"full_name": "Бондар Ірина", "email": "b@b.c", "test_id": tid, "group_name": "Склад"})
    db.insert("students", {"full_name": "Шевчук Андрій", "email": "c@b.c"})
    for student, percent in ((sid, 90), (other, 9)):
        aid = db.insert("attempts", {
            "student_id": student, "test_id": tid, "status": "completed", "start_time": NOW, "percent": percent,
            "end_time": "2026-01-01T10:05:00+00:00", "score": percent / 100, "max_score": 2, "passed": int(percent > 80)})
        for q in db.fetchall("SELECT id FROM questions ORDER BY id"):
            right = db.fetchone("SELECT id FROM options WHERE question_id = ? AND is_correct = 1", (q["id"],))["id"]
            wrong = q["id"] == 2
            db.insert("answers", {"attempt_id": aid, "question_id": q["id"], "selected": f"[{right + wrong}]",
                                  "points_awarded": int(not wrong)})
    db.insert("violations", {"attempt_id": 1, "student_id": sid, "vtype": "focus_lost",
                             "occurred_at": "2026-01-01T10:02:00+00:00", "question_number": 1, "details": ""})
    return db


def _column(table, column):
    return [table.item(i, column).text() for i in range(table.rowCount())]


def test_bulk_actions_on_students(school, monkeypatch):
    from admin import students_tab

    tab = students_tab.StudentsTab(school, {})
    tab.table.selectAll()
    assert len(tab._selected_ids()) == 3 and not tab.btn_edit.isEnabled()

    def choose(dialog):
        dialog.findChild(students_tab.QComboBox).setCurrentText("Цех 1")
        return 1

    monkeypatch.setattr(students_tab.ChooseDialog, "exec", choose)
    monkeypatch.setattr(Msg, "question", staticmethod(lambda *a, **k: Msg.StandardButton.Yes))
    tab._assign_group()
    tab._allow_retry()
    rows = school.fetchall("SELECT group_name, attempts_allowed FROM students")
    assert {(r["group_name"], r["attempts_allowed"]) for r in rows} == {("Цех 1", 2)}
    tab.test_filter.setCurrentIndex(tab.test_filter.findData(0))
    assert _column(tab.table, 0) == ["Шевчук Андрій"]
    assert len(tab._selected_ids()) == 1  # прихованих фільтром дія не зачепить
    tab._delete_student()
    assert school.fetchone("SELECT COUNT(*) AS c FROM students")["c"] == 2


def test_buttons_are_visible_on_every_tab(school, themed):
    """Вкладка, якої ще не показували, не повинна сховати рядок кнопок."""
    from admin.main import MainWindow

    window = MainWindow(school, {})
    window.resize(1100, 700)
    window.show()
    for index, button in ((1, window.students_tab.btn_add), (2, window.results_tab.btn_export)):
        window._switch(index)
        app.processEvents()
        assert button.isVisible() and button.visibleRegion().boundingRect().height() >= 30
    window.tests_tab.tests_list.setCurrentRow(0)
    window._switch(0)
    window.tests_tab._open_editor()
    app.processEvents()
    assert window.tests_tab.btn_add_q.visibleRegion().boundingRect().height() >= 30
    window.resize(1000, 600)  # верхня панель не стискається й не обрізає логотип
    app.processEvents()
    assert window.centralWidget().layout().itemAt(0).widget().height() >= 72
    window.close()


def test_results_filters_sorting_and_export(school, tmp_path):
    import openpyxl
    from admin.results_tab import ResultsTab

    tab = ResultsTab(school, {})
    tab.table.sortItems(4, Qt.SortOrder.AscendingOrder)
    assert _column(tab.table, 4) == ["9%", "90%"]  # як числа, а не як текст
    assert _column(tab.table, 5) == ["Не складено", "Складено"]
    tab.violations_only.setChecked(True)
    assert _column(tab.table, 0) == ["Коваленко Олена"]
    tab._write_excel(tmp_path / "r.xlsx")
    assert openpyxl.load_workbook(tmp_path / "r.xlsx").active.max_row == 2


def test_attempt_view_shows_answers_and_violations(school):
    from admin.results_tab import ResultsTab

    tab = ResultsTab(school, {})
    tab._open_attempt(1)
    view = tab._view
    assert tab.pages.currentWidget() is view
    assert len(view.answer_rows) == 2 and len(view.violation_rows) == 1
    view.only_wrong.setChecked(True)
    assert [row.isHidden() for row in view.answer_rows] == [True, False]
    view.back.emit()
    assert tab.pages.currentIndex() == 0 and tab._view is None


def test_migration_to_v3_keeps_data(school):
    from core.db import SCHEMA_VERSION

    path = school.db_path
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE tests DROP COLUMN no_return")
        conn.execute("ALTER TABLE students DROP COLUMN group_name")
        conn.execute("UPDATE schema_version SET version = 2")
    for _ in range(2):  # повторне відкриття нічого не ламає
        db = Database(path)
    assert db.fetchone("SELECT version FROM schema_version")["version"] == SCHEMA_VERSION
    assert db.fetchone("SELECT no_return FROM tests")["no_return"] == 0
    assert [r["group_name"] for r in db.fetchall("SELECT group_name FROM students")] == ["", "", ""]
    assert db.fetchone("SELECT COUNT(*) AS c FROM attempts")["c"] == 2


# ---------- Налаштування

def test_settings_save_and_keep_other_keys(tmp_path, monkeypatch, themed):
    import json
    from pathlib import Path

    import admin.settings_tab as st
    from core.config_loader import save_config

    example = Path(__file__).resolve().parent.parent / "config.json.example"
    config = json.loads(example.read_text(encoding="utf-8"))
    config["admin_password_hash"] = "hash"
    path = tmp_path / "config.json"
    monkeypatch.setattr(st, "save_config", lambda data: save_config(data, path))
    warnings = []
    monkeypatch.setattr(Msg, "warning", staticmethod(lambda *a, **k: warnings.append(a)))
    tab = st.SettingsTab(config)
    assert not tab.is_dirty()
    tab.recipients.setPlainText("не адреса")
    assert not tab.save() and warnings and not path.exists()
    tab.recipients.setPlainText("a@b.c\n\n d@e.f ")
    tab.show_score.setChecked(True)
    assert tab.save() and not tab.is_dirty()
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["report_recipients"] == ["a@b.c", "d@e.f"] and stored["show_score_to_student"] is True
    assert stored["admin_password_hash"] == "hash" and stored["otp_ttl_minutes"] == 10
    assert config == stored  # інші вкладки бачать нові значення


# ---------- Таблиці

def test_status_and_time_are_visible(db, themed):
    from admin.results_tab import ResultsTab
    from admin.students_tab import StudentsTab

    tid, sid = _seed(db)
    db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "aborted", "start_time": NOW,
                           "end_time": "2026-01-01T10:17:05+00:00"})
    db.insert("attempts", {"student_id": sid, "test_id": tid, "status": "aborted", "start_time": NOW})
    results, students = ResultsTab(db, {}), StudentsTab(db, {})
    for widget, column in ((results, 8), (students, 5)):
        widget.resize(1100, 600)
        widget.show()
        app.processEvents()
        table = widget.table
        assert "Завершено користувачем" in table.item(0, column).text()
        assert table.columnWidth(column) >= table.sizeHintForColumn(column)
    assert [results.table.item(i, 6).text() for i in range(2)] == ["—", "17:05"]


def test_wide_logo_keeps_proportions_and_shrinks_in_narrow_window(db, themed):
    from admin.main import MainWindow
    from core.ui_theme import logo_pixmap

    for name in ("logo-admin-wide.png", "logo-client-wide.png"):
        pm = logo_pixmap(name, 60)
        assert pm.height() == round(60 * pm.devicePixelRatio()) and pm.width() > pm.height() * 3
    win = MainWindow(db, {})
    win.resize(800, 700)
    win.show()
    app.processEvents()
    assert win._logo.pixmap().width() > win._logo.pixmap().height() * 3
    win.resize(700, 600)
    app.processEvents()
    assert win._logo.pixmap().width() == win._logo.pixmap().height()
    bar = win._logo.parentWidget()
    before = (bar.height(), win._logo.geometry())
    ui_theme.set_theme("dark", persist=False)
    app.processEvents()
    assert (bar.height(), win._logo.geometry()) == before
    win.close()


def test_results_show_full_names_at_default_width(school, themed):
    from admin.main import MainWindow

    school.insert("attempts", {"student_id": 1, "test_id": 1, "status": "aborted", "percent": 0, "start_time": NOW})
    win = MainWindow(school, {})
    win.show()
    win._switch(2)
    app.processEvents()
    table = win.results_tab.table
    assert table.rowCount()
    for row in range(table.rowCount()):
        text = table.item(row, 0).text()
        assert table.columnWidth(0) >= table.fontMetrics().horizontalAdvance(text) + 12
    assert table.columnWidth(2) >= 76
    win.close()


# ---------- Довгі питання: учасник має побачити весь текст

LONG = "Вигаданий довгий варіант відповіді, у якому важливе кожне слово, бо варіанти схожі між собою. "


def _settle():
    for _ in range(4):
        app.processEvents()
        QTest.qWait(10)


def _set_options(quiz, text, count):
    qid = quiz.questions[0]["id"]
    quiz.db.execute("DELETE FROM options WHERE question_id = ?", (qid,))
    for i in range(count):
        quiz.db.insert("options", {"question_id": qid, "text": f"{i} {text}", "is_correct": int(i == 0), "order_index": i})
    quiz._option_order.clear()
    quiz._show_question(0)
    _settle()
    assert len(quiz._cards) == count


def _cut_lines(quiz):
    labels = [quiz.question_label] + [c.label for c in quiz._cards]
    return [x.text()[:20] for x in labels if x.height() < x.heightForWidth(x.width())]


@pytest.mark.parametrize("size", [(1097, 617), (1280, 720), (1366, 768), (1920, 1080)])
@pytest.mark.parametrize("repeat", [1, 4, 8, 20])
def test_long_answers_are_never_cut(make_quiz, themed, size, repeat):
    quiz = make_quiz()
    ui_theme.attach(quiz)
    quiz.resize(*size)
    _set_options(quiz, LONG * repeat, 4)
    assert _cut_lines(quiz) == []


def test_text_shrinks_only_when_needed(make_quiz, themed):
    quiz = make_quiz()
    ui_theme.attach(quiz)
    quiz.resize(1280, 720)
    _set_options(quiz, "короткий", 4)
    assert quiz._density == 0
    _set_options(quiz, LONG * 6, 4)
    assert quiz._density > 0
    assert quiz.page_scroll.verticalScrollBar().maximum() == 0 and not quiz.btn_more.isVisible()


def test_next_first_shows_the_rest_of_the_question(make_quiz, themed):
    quiz = make_quiz()
    ui_theme.attach(quiz)
    quiz.resize(1280, 720)
    _set_options(quiz, LONG * 20, 5)
    assert quiz.btn_more.isVisible() and "5" in quiz.btn_more.text()
    assert quiz.btn_next.text() == "Показати решту ↓"
    for _ in range(20):
        if quiz.btn_next.text() == "Далі →":
            break
        quiz._next()
        _settle()
        assert quiz._index == 0
    assert not quiz.btn_more.isVisible() and quiz._hidden_options() == []
    quiz._next()
    assert quiz._index == 1


def test_map_opens_over_question_and_closes(make_quiz, themed):
    quiz = make_quiz()
    ui_theme.attach(quiz)
    assert not quiz.map_overlay.isVisible()
    assert quiz.btn_map.text().startswith("Питання 1 з 2, без відповіді 2")
    quiz.btn_map.click()
    _settle()
    assert quiz.map_overlay.isVisible() and quiz.question_map.btn_finish.isVisible()
    quiz._pick_option(0)  # під картою варіанта не видно, тож цифра його не вибирає
    assert quiz._unanswered() == [0, 1]
    QTest.keyClick(quiz.window().windowHandle(), Qt.Key.Key_Escape)
    assert not quiz.map_overlay.isVisible()
    quiz.btn_map.click()
    quiz.question_map.cells[1].click()
    assert quiz._index == 1 and not quiz.map_overlay.isVisible()


def test_map_fits_screen_with_hundreds_of_questions(themed):
    from client.quiz_ui import QuestionMap

    for width in (900, 1041, 1224):
        panel = QuestionMap(300, lambda _i: None, lambda: None)
        ui_theme.attach(panel)
        panel.fit(width, 540)
        panel.show()
        _settle()
        assert panel.width() <= width and panel.height() <= 540
        area = panel._area
        assert area.widget().width() <= area.viewport().width()  # крайні клітинки не обрізані
        panel.close()
