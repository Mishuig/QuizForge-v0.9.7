"""
Вкладка «Тести» — створення/редагування тестів і питань.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QRadioButton, QButtonGroup, QComboBox, QDoubleSpinBox, QFileDialog,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QFrame,
)

from core.dialogs import Msg, ThemedDialog
from core.excel_import import generate_template, parse_excel, questions_to_db_payload
from core.models import QuestionType
from core.option_card import OptionCard
from core.ui_kit import field, icon_button, button_row, AdaptiveLabel

logger = logging.getLogger(__name__)


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


class OptionRow(QWidget):
    def __init__(self, text="", is_correct=False, is_single=False, parent=None):
        super().__init__(parent)
        self.setObjectName("optionRow")
        self.setMinimumHeight(44)
        self._is_single = is_single
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        
        if is_single:
            self.correct_widget = QRadioButton()
            self.correct_widget.setToolTip("Правильна відповідь (одна)")
        else:
            self.correct_widget = QCheckBox()
            self.correct_widget.setToolTip("Правильна відповідь")
        self.correct_widget.setChecked(is_correct)
        self.correct_widget.setFixedWidth(24)
        
        self.text_edit = QLineEdit(text)
        self.text_edit.setCursorPosition(0)  # довгий варіант видно з початку
        self.text_edit.setPlaceholderText("Текст варіанту")
        self.text_edit.setMinimumHeight(36)
        self.remove_btn = icon_button("x-mark", "Видалити варіант", kind="danger", size=18)
        self.expand_btn = icon_button("arrows-pointing-out", "Редагувати у великому вікні", self._expand, size=18)
        layout.addWidget(self.correct_widget)
        layout.addWidget(self.text_edit, stretch=1)
        layout.addWidget(self.expand_btn)
        layout.addWidget(self.remove_btn)

    def _expand(self):
        from PyQt6.QtWidgets import QDialog, QVBoxLayout, QTextEdit, QDialogButtonBox
        dlg = QDialog(self)
        dlg.setWindowTitle("Редагування варіанту")
        dlg.setMinimumSize(400, 200)
        lay = QVBoxLayout(dlg)
        edit = QTextEdit()
        edit.setPlainText(self.text_edit.text())
        lay.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec():
            self.text_edit.setText(edit.toPlainText())

    def get_data(self):
        try:
            return self.text_edit.text().strip(), self.correct_widget.isChecked()
        except RuntimeError:
            return "", False

    def set_checked(self, checked: bool):
        try:
            self.correct_widget.setChecked(checked)
        except RuntimeError:
            pass

    def is_checked(self) -> bool:
        try:
            return self.correct_widget.isChecked()
        except RuntimeError:
            return False


class TestsTab(QWidget):
    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._current_test_id = None
        self._current_question_id = None
        self._option_rows = []
        self._radio_group = None
        # Стан редактора після завантаження чи збереження. Відмінність від нього = незбережені правки
        self._saved_question = None
        self._saved_props = None
        self._problems = {}
        self._build_ui()
        self._load_tests()

    @staticmethod
    def _card():
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)
        return card, lay

    @staticmethod
    def _button(text, handler, name=""):
        btn = QPushButton(text)
        btn.setObjectName(name)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda: handler())
        return btn

    @staticmethod
    def _scroll(content):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(content)
        return area

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        root.addWidget(self.pages)
        self.pages.addWidget(self._build_list_page())
        self.pages.addWidget(self._build_editor_page())
        self._set_editor_enabled(False)

    def _build_list_page(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        title = QLabel("Тести")
        title.setObjectName("titleLabel")
        root.addWidget(title)

        self.btn_new_test = icon_button("plus", "Новий тест", self._new_test, "primary")
        self.btn_import = icon_button("arrow-up-tray", "Імпорт з Excel", self._import_excel)
        self.btn_template = icon_button("document-arrow-down", "Завантажити шаблон Excel", self._download_template)
        self.btn_open_test = icon_button("pencil-square", "Відкрити тест", self._open_editor)
        self.btn_copy_test = icon_button("document-duplicate", "Створити копію тесту", self._duplicate_test)
        self.btn_export = icon_button("arrow-down-tray", "Експорт у Excel", self._export_test)
        self.btn_delete_test = icon_button("trash", "Видалити тест", self._delete_test, "danger")
        root.addWidget(button_row(self.btn_new_test, self.btn_import, self.btn_template))

        self.tests_list = QListWidget()
        self.tests_list.setObjectName("testList")
        self.tests_list.currentItemChanged.connect(self._on_test_selected)
        self.tests_list.itemActivated.connect(lambda _item: self._open_editor())
        root.addWidget(self.tests_list, 1)
        self.empty_hint = QLabel("Тестів ще немає. Створіть перший або імпортуйте питання з Excel.")
        self.empty_hint.setObjectName("hintLabel")
        root.addWidget(self.empty_hint)
        root.addWidget(button_row(self.btn_open_test, self.btn_copy_test, self.btn_export, self.btn_delete_test))
        return page

    def _build_editor_page(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(icon_button("arrow-left", "Усі тести", self._close_editor))
        self.editor_title = AdaptiveLabel("", max_font=16, min_font=11)
        self.editor_title.setObjectName("titleLabel")
        top.addWidget(self.editor_title, 1)
        self.saved_label = QLabel()
        self.saved_label.setObjectName("hintLabel")
        top.addWidget(self.saved_label)
        self.btn_preview = icon_button("eye", "Як бачить студент", self._preview)
        top.addWidget(self.btn_preview)
        self.btn_save = icon_button("check", "Зберегти питання і властивості (Ctrl+S)", self._save_all, "primary")
        self.btn_save.setShortcut(QKeySequence.StandardKey.Save)
        top.addWidget(self.btn_save)
        root.addLayout(top)

        tabs = QHBoxLayout()
        self.sections = QStackedWidget()
        self._section_buttons = []
        for i, name in enumerate(("Питання", "Властивості тесту")):
            btn = self._button(name, lambda n=i: self._show_section(n), "navTab")
            btn.setCheckable(True)
            tabs.addWidget(btn)
            self._section_buttons.append(btn)
        tabs.addStretch(1)
        root.addLayout(tabs)
        self.sections.addWidget(self._build_questions_section())
        self.sections.addWidget(self._build_props_section())
        root.addWidget(self.sections, 1)
        self._show_section(0)
        return page

    def _show_section(self, index):
        self.sections.setCurrentIndex(index)
        for i, btn in enumerate(self._section_buttons):
            btn.setChecked(i == index)
        self.btn_preview.setVisible(index == 0)

    def _build_props_section(self):
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Назва тесту")
        self.time_spin = QSpinBox()
        self.time_spin.setRange(0, 600)
        self.time_spin.setValue(60)
        self.time_spin.setSuffix(" хв")
        self.time_spin.setSpecialValueText("Без ліміту")
        self.pass_spin = QDoubleSpinBox()
        self.pass_spin.setRange(0, 100)
        self.pass_spin.setDecimals(1)
        self.pass_spin.setSuffix(" %")
        self.pass_spin.setSpecialValueText("Немає")
        self.shuffle_q_cb = QCheckBox("Перемішувати питання")
        self.shuffle_o_cb = QCheckBox("Перемішувати варіанти")
        self.no_return_cb = QCheckBox("Не дозволяти повертатися до попередніх питань")

        props, pl = self._card()
        props.setMaximumWidth(760)
        pl.addWidget(field("Назва", self.title_edit))
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(field("Ліміт часу", self.time_spin), 1)
        row.addWidget(field("Прохідний бал", self.pass_spin), 1)
        pl.addLayout(row)
        pl.addSpacing(6)
        for box in (self.shuffle_q_cb, self.shuffle_o_cb, self.no_return_cb):
            pl.addWidget(box)
        hint = QLabel("Перемішування і заборона повертатися ускладнюють списування. "
                      "Порядок варіантів лишається однаковим протягом однієї спроби.")
        hint.setObjectName("hintLabel")
        hint.setWordWrap(True)
        pl.addWidget(hint)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.addWidget(props)
        lay.addStretch(1)
        return self._scroll(content)

    def _build_questions_section(self):
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(14)

        left, ll = self._card()
        left.setMinimumWidth(230)
        self.questions_title = QLabel()
        self.questions_title.setObjectName("sectionLabel")
        ll.addWidget(self.questions_title)
        self.questions_list = QListWidget()
        self.questions_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.questions_list.setToolTip("Перетягніть питання, щоб змінити порядок")
        self.questions_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.questions_list.currentItemChanged.connect(self._on_question_selected)
        # Після завершення перетягування, а не посеред нього
        self.questions_list.model().rowsMoved.connect(lambda *_: QTimer.singleShot(0, self._store_order))
        ll.addWidget(self.questions_list, 1)
        self.btn_add_q = icon_button("plus", "Додати питання", self._add_question, "primary")
        self.btn_copy_q = icon_button("document-duplicate", "Створити копію питання", self._duplicate_question)
        self.btn_q_up = icon_button("arrow-up", "Перемістити вище", lambda: self._move_question(-1))
        self.btn_q_down = icon_button("arrow-down", "Перемістити нижче", lambda: self._move_question(1))
        self.btn_del_q = icon_button("trash", "Видалити питання", self._delete_question, "danger")
        ll.addWidget(button_row(self.btn_add_q, self.btn_copy_q, self.btn_q_up, self.btn_q_down, self.btn_del_q))
        splitter.addWidget(left)

        right, rl = self._card()
        self.q_warning = QLabel()
        self.q_warning.setObjectName("errorLabel")
        self.q_warning.setWordWrap(True)
        self.q_warning.hide()
        rl.addWidget(self.q_warning)
        self.q_text = QTextEdit()
        self.q_text.setAcceptRichText(False)
        self.q_text.setPlaceholderText("Текст питання")
        self.q_text.setMinimumHeight(90)
        self.q_text.setMaximumHeight(130)
        rl.addWidget(field("Текст питання", self.q_text))

        self.q_type = QComboBox()
        self.q_type.addItem("Одна правильна", QuestionType.SINGLE.value)
        self.q_type.addItem("Кілька правильних", QuestionType.MULTIPLE.value)
        self.q_type.addItem("Відкрита відповідь", QuestionType.OPEN.value)
        self.q_type.currentIndexChanged.connect(self._on_type_changed)
        self.q_points = QDoubleSpinBox()
        self.q_points.setRange(0.01, 1000)
        self.q_points.setDecimals(2)
        self.q_points.setValue(1.0)
        tp = QHBoxLayout()
        tp.setSpacing(12)
        tp.addWidget(field("Тип", self.q_type), 2)
        tp.addWidget(field("Бали", self.q_points), 1)
        rl.addLayout(tp)

        self.options_group = QWidget()
        og = QVBoxLayout(self.options_group)
        og.setContentsMargins(0, 0, 0, 0)
        og.setSpacing(6)
        cap = QLabel("Варіанти відповідей. Позначте правильні ліворуч")
        cap.setObjectName("fieldLabel")
        og.addWidget(cap)
        self.options_container = QVBoxLayout()
        self.options_container.setSpacing(4)
        og.addLayout(self.options_container)
        og.addWidget(button_row(icon_button("plus", "Додати варіант", lambda: self._add_option_row(focus=True))))
        rl.addWidget(self.options_group)

        self.open_group = QWidget()
        og2 = QVBoxLayout(self.open_group)
        og2.setContentsMargins(0, 0, 0, 0)
        self.open_answers_edit = QLineEdit()
        self.open_answers_edit.setPlaceholderText("Київ; Kyiv")
        og2.addWidget(field("Допустимі відповіді через крапку з комою", self.open_answers_edit))
        rl.addWidget(self.open_group)
        self.open_group.hide()
        rl.addStretch(1)

        area = self._scroll(right)
        area.setMinimumWidth(340)
        splitter.addWidget(area)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 5)
        splitter.setSizes([330, 740])
        return splitter

    # ---------- Перехід між списком і редактором

    def _open_editor(self):
        if self._current_test_id is None:
            return
        self._show_section(0)
        self.saved_label.clear()
        if self._current_question_id is None and self.questions_list.count():
            self.questions_list.setCurrentRow(0)
        self.pages.setCurrentIndex(1)

    def _close_editor(self):
        if self.confirm_leave():
            self._load_tests(self._current_test_id)
            self.pages.setCurrentIndex(0)

    def _is_single_type(self) -> bool:
        try:
            return self.q_type.currentData() == QuestionType.SINGLE.value
        except RuntimeError:
            return False

    def _set_editor_enabled(self, enabled):
        for w in (self.title_edit, self.time_spin, self.shuffle_q_cb, self.shuffle_o_cb, self.no_return_cb,
                  self.pass_spin, self.questions_list, self.btn_add_q, self.btn_save, self.btn_open_test,
                  self.btn_copy_test, self.btn_export, self.btn_delete_test):
            w.setEnabled(enabled)
        self._set_question_enabled(enabled and self._current_question_id is not None)

    def _set_question_enabled(self, enabled):
        for w in (self.q_text, self.q_type, self.q_points, self.options_group, self.open_group, self.btn_preview,
                  self.btn_copy_q, self.btn_del_q, self.btn_q_up, self.btn_q_down):
            w.setEnabled(enabled)

    # ---------- Незбережені правки

    def _props_state(self):
        return (self.title_edit.text().strip(), self.time_spin.value(), self.pass_spin.value(),
                self.shuffle_q_cb.isChecked(), self.shuffle_o_cb.isChecked(), self.no_return_cb.isChecked())

    def _question_state(self):
        options = [data for data in (r.get_data() for r in self._option_rows) if data[0]]
        return (self.q_text.toPlainText().strip(), self.q_type.currentData(), self.q_points.value(),
                self.open_answers_edit.text().strip(), options)

    def _question_dirty(self) -> bool:
        return self._current_question_id is not None and self._question_state() != self._saved_question

    def _props_dirty(self) -> bool:
        return self._current_test_id is not None and self._props_state() != self._saved_props

    def confirm_leave(self, include_props: bool = True) -> bool:
        """Питає про незбережені правки. False — залишитися в редакторі."""
        question = self._question_dirty()
        props = include_props and self._props_dirty()
        if not question and not props:
            return True
        what = "питанні та властивостях тесту" if question and props else "питанні" if question else "властивостях тесту"
        choice = Msg.choice(self, "Незбережені зміни", f"У {what} є незбережені зміни.",
                            ["Зберегти", "Не зберігати"])
        if choice == -1:
            return False
        if choice == 0:
            if question and not self._write_question():
                return False
            if props and not self._write_props():
                return False
        else:
            if question:
                self._load_question(self._current_question_id)
            if props:
                self._load_test_props(self._current_test_id)
        return True

    @staticmethod
    def _select_by_id(list_widget, item_id) -> None:
        for i in range(list_widget.count()):
            if list_widget.item(i).data(Qt.ItemDataRole.UserRole) == item_id:
                list_widget.setCurrentRow(i)
                return

    def _ask_then_switch(self, list_widget, old_id, new_id, include_props) -> None:
        """Повертає виділення на місце, питає про правки й лише тоді переходить."""
        blocked = list_widget.blockSignals(True)
        self._select_by_id(list_widget, old_id)
        list_widget.blockSignals(blocked)
        if self.confirm_leave(include_props):
            self._select_by_id(list_widget, new_id)

    def _load_tests(self, select_id=None):
        """Перечитує список. select_id лишається виділеним, редактор не змінюється."""
        blocked = self.tests_list.blockSignals(True)
        try:
            self._fill_tests()
            if select_id is not None:
                self._select_by_id(self.tests_list, select_id)
        finally:
            self.tests_list.blockSignals(blocked)

    def _fill_tests(self):
        self.tests_list.clear()
        rows = self.db.fetchall(
            "SELECT t.*, (SELECT COUNT(*) FROM students s WHERE s.test_id = t.id) AS students FROM tests t ORDER BY t.title")
        for row in rows:
            problems = [p for _q, p in self._questions(row["id"])]
            unready = sum(1 for p in problems if p)
            details = [
                f"Питань: {len(problems)}",
                f"{row['time_limit_minutes']} хв" if row["time_limit_minutes"] else "без ліміту часу",
                f"прохідний бал {row['pass_percent']:g}%" if row["pass_percent"] else "без прохідного бала",
                f"призначено: {row['students']}",
            ]
            if not problems:
                details.append("⚠ немає питань")
            elif unready:
                details.append(f"⚠ не готові: {unready}")
            item = QListWidgetItem(f"{row['title']}\n{'  ·  '.join(details)}")
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            self.tests_list.addItem(item)
        self.empty_hint.setVisible(not rows)

    def _questions(self, test_id):
        """Питання тесту по порядку й причина, чому кожне не готове (порожня, якщо готове)."""
        options = {}
        for o in self.db.fetchall(
                "SELECT o.question_id, o.is_correct FROM options o JOIN questions q ON q.id = o.question_id "
                "WHERE q.test_id = ?", (test_id,)):
            options.setdefault(o["question_id"], []).append(bool(o["is_correct"]))
        result = []
        for q in self.db.fetchall("SELECT * FROM questions WHERE test_id = ? ORDER BY order_index, id", (test_id,)):
            flags = options.get(q["id"], [])
            problem = ""
            if q["qtype"] == QuestionType.OPEN.value:
                if not any(a.strip() for a in (q["open_answers"] or "").split(";")):
                    problem = "Немає допустимої відповіді."
            elif len(flags) < 2:
                problem = "Потрібно щонайменше два варіанти."
            elif not any(flags):
                problem = "Не позначено правильної відповіді."
            elif q["qtype"] == QuestionType.SINGLE.value and sum(flags) > 1:
                problem = "Правильних відповідей кілька, а тип питання дозволяє одну."
            result.append((q, problem))
        return result

    def _on_test_selected(self, current, _prev):
        if current is None:
            self._current_test_id = None
            self._set_editor_enabled(False)
            self.questions_list.clear()
            self._clear_question_editor()
            return
        test_id = current.data(Qt.ItemDataRole.UserRole)
        if test_id != self._current_test_id and (self._question_dirty() or self._props_dirty()):
            # Після обробки кліку, інакше список сам виділить новий рядок
            old_id = self._current_test_id
            QTimer.singleShot(0, lambda: self._ask_then_switch(self.tests_list, old_id, test_id, True))
            return
        self._current_test_id = test_id
        self._current_question_id = None
        self._set_editor_enabled(True)
        self._load_test_props(test_id)
        self._load_questions(test_id)
        self._clear_question_editor()

    def _load_test_props(self, test_id):
        row = self.db.fetchone("SELECT * FROM tests WHERE id = ?", (test_id,))
        if not row:
            return
        self.title_edit.setText(row["title"])
        self.time_spin.setValue(row["time_limit_minutes"])
        self.shuffle_q_cb.setChecked(bool(row["shuffle_questions"]))
        self.shuffle_o_cb.setChecked(bool(row["shuffle_options"]))
        self.no_return_cb.setChecked(bool(row["no_return"]))
        self.pass_spin.setValue(float(row["pass_percent"] or 0))
        self.editor_title.setFullText(row["title"])
        self._saved_props = self._props_state()

    def _new_test(self):
        if not self.confirm_leave():
            return
        title, ok = Msg.getText(self, "Новий тест", "Назва:")
        if not ok or not title.strip():
            return
        tid = self.db.insert("tests", {"title": title.strip(), "time_limit_minutes": 60, "created_at": _utc_now()})
        self._load_tests()
        self._select_by_id(self.tests_list, tid)
        self._open_editor()

    def _copy_question(self, qid, test_id, order_index):
        q = dict(self.db.fetchone("SELECT * FROM questions WHERE id = ?", (qid,)))
        q.pop("id")
        new_id = self.db.insert("questions", {**q, "test_id": test_id, "order_index": order_index})
        for o in self.db.fetchall("SELECT * FROM options WHERE question_id = ? ORDER BY id", (qid,)):
            o = dict(o)
            o.pop("id")
            self.db.insert("options", {**o, "question_id": new_id})
        return new_id

    def _duplicate_test(self):
        if not self._current_test_id or not self.confirm_leave():
            return
        test = dict(self.db.fetchone("SELECT * FROM tests WHERE id = ?", (self._current_test_id,)))
        test.pop("id")
        tid = self.db.insert("tests", {**test, "title": f"{test['title']} (копія)", "created_at": _utc_now()})
        for i, (q, _problem) in enumerate(self._questions(self._current_test_id)):
            self._copy_question(q["id"], tid, i)
        self._load_tests()
        self._select_by_id(self.tests_list, tid)

    def _delete_test(self):
        if not self._current_test_id:
            return
        title = self.db.fetchone("SELECT title FROM tests WHERE id = ?", (self._current_test_id,))["title"]
        attempts = self.db.fetchone("SELECT COUNT(*) AS c FROM attempts WHERE test_id = ?", (self._current_test_id,))["c"]
        text = f"Видалити тест «{title}» з усіма питаннями?"
        if attempts:
            text += f"\n\nРазом із ним зникнуть результати спроб: {attempts}. Повернути їх не можна."
        if Msg.question(self, "Видалити тест", text, yes_text="Видалити", no_text="Скасувати") != Msg.StandardButton.Yes:
            return
        self.db.execute("DELETE FROM tests WHERE id = ?", (self._current_test_id,))
        self._load_tests()
        self._on_test_selected(None, None)

    def _save_all(self):
        """Одна кнопка для питання і властивостей."""
        unready = bool(self._problems.get(self._current_question_id))
        if (self._question_dirty() or unready) and not self._write_question():
            return
        if self._props_dirty() and not self._write_props():
            return
        self.saved_label.setText("Збережено")
        QTimer.singleShot(3000, self.saved_label.clear)

    def _write_props(self) -> bool:
        if not self.title_edit.text().strip():
            Msg.warning(self, "Властивості не збережено", "Введіть назву тесту.")
            return False
        self.db.update("tests", {
            "title": self.title_edit.text().strip(),
            "time_limit_minutes": self.time_spin.value(),
            "shuffle_questions": int(self.shuffle_q_cb.isChecked()),
            "shuffle_options": int(self.shuffle_o_cb.isChecked()),
            "no_return": int(self.no_return_cb.isChecked()),
            "pass_percent": self.pass_spin.value() or None,
        }, "id = ?", (self._current_test_id,))
        self._saved_props = self._props_state()
        self.editor_title.setFullText(self.title_edit.text().strip())
        self._load_tests(self._current_test_id)
        return True

    def _load_questions(self, test_id, select_id=None):
        """Перечитує список. select_id лишається виділеним, редактор не змінюється."""
        blocked = self.questions_list.blockSignals(True)
        try:
            self._fill_questions(test_id)
            if select_id is not None:
                self._select_by_id(self.questions_list, select_id)
        finally:
            self.questions_list.blockSignals(blocked)

    def _fill_questions(self, test_id):
        self.questions_list.clear()
        rows = self._questions(test_id)
        self._problems = {q["id"]: problem for q, problem in rows}
        for i, (q, problem) in enumerate(rows):
            text = " ".join(q["text"].split())
            item = QListWidgetItem(f"{i + 1}. {'⚠ ' if problem else ''}{text}")
            item.setData(Qt.ItemDataRole.UserRole, q["id"])
            item.setToolTip(f"{q['text']}\n\n⚠ {problem}" if problem else q["text"])
            self.questions_list.addItem(item)
        unready = sum(1 for p in self._problems.values() if p)
        self.questions_title.setText(f"Питань: {len(rows)}" + (f", не готові: {unready}" if unready else ""))
        self._show_problem()

    def _show_problem(self):
        problem = self._problems.get(self._current_question_id, "")
        self.q_warning.setText(f"Питання ще не готове. {problem}")
        self.q_warning.setVisible(bool(problem))

    def _on_question_selected(self, current, _prev):
        if current is None:
            self._current_question_id = None
            self._clear_question_editor()
            return
        qid = current.data(Qt.ItemDataRole.UserRole)
        if qid == self._current_question_id:
            return  # те саме питання після перетягування: правки лишаються
        if self._question_dirty():
            old_id = self._current_question_id
            QTimer.singleShot(0, lambda: self._ask_then_switch(self.questions_list, old_id, qid, False))
            return
        self._current_question_id = qid
        self._load_question(qid)

    def _load_question(self, qid):
        row = self.db.fetchone("SELECT * FROM questions WHERE id = ?", (qid,))
        if not row:
            return
        self.q_text.setPlainText(row["text"])
        idx = self.q_type.findData(row["qtype"])
        if idx >= 0:
            self.q_type.setCurrentIndex(idx)
        self.q_points.setValue(float(row["points"] or 1))
        self.open_answers_edit.setText(row["open_answers"] or "")
        self._clear_options()
        opts = self.db.fetchall("SELECT * FROM options WHERE question_id = ? ORDER BY id", (qid,))
        for o in opts:
            self._add_option_row(o["text"], bool(o["is_correct"]))
        self._saved_question = self._question_state()
        self._set_question_enabled(True)
        self._show_problem()

    def _clear_question_editor(self):
        self.q_text.clear()
        self.q_type.setCurrentIndex(0)
        self.q_points.setValue(1.0)
        self.open_answers_edit.clear()
        self._clear_options()
        self._current_question_id = None
        self._set_question_enabled(False)
        self.q_warning.hide()

    def _clear_options(self):
        """Безпечне очищення рядків варіантів та радіогрупи."""
        # Видаляємо віджети
        while self.options_container.count():
            item = self.options_container.takeAt(0)
            if item and item.widget():
                try:
                    item.widget().deleteLater()
                except RuntimeError:
                    pass
        self._option_rows.clear()
        
        # Безпечно видаляємо радіогрупу
        if self._radio_group is not None:
            try:
                # Видаляємо всі кнопки з групи
                for btn in self._radio_group.buttons():
                    try:
                        self._radio_group.removeButton(btn)
                    except RuntimeError:
                        pass
                self._radio_group.deleteLater()
            except RuntimeError:
                pass
            self._radio_group = None

    def _add_option_row(self, text="", is_correct=False, focus=False):
        is_single = self._is_single_type()
        row = OptionRow(text, is_correct, is_single=is_single)
        row.remove_btn.clicked.connect(lambda checked=False, r=row: self._remove_option_row(r))
        
        if is_single:
            if self._radio_group is None:
                self._radio_group = QButtonGroup(self)
                self._radio_group.setExclusive(True)
            try:
                self._radio_group.addButton(row.correct_widget)
            except RuntimeError:
                logger.warning("Не вдалося додати радіокнопку до групи")
        
        self.options_container.addWidget(row)
        self._option_rows.append(row)
        if focus:
            row.text_edit.setFocus()

    def _remove_option_row(self, row):
        """Безпечне видалення рядка варіанту."""
        try:
            if self._radio_group is not None and hasattr(row, 'correct_widget'):
                try:
                    self._radio_group.removeButton(row.correct_widget)
                except RuntimeError:
                    pass
            self.options_container.removeWidget(row)
            row.deleteLater()
            if row in self._option_rows:
                self._option_rows.remove(row)
        except RuntimeError:
            logger.warning("Помилка при видаленні рядка варіанту")

    def _preview(self):
        """Питання так, як його побачить студент, разом із незбереженими правками."""
        dlg = ThemedDialog(self, "Як бачить студент", "Разом із незбереженими правками.", min_width=720, scroll=True)
        text = QLabel(self.q_text.toPlainText().strip() or "Текст питання порожній")
        text.setObjectName("questionLabel")
        text.setWordWrap(True)
        text.setTextFormat(Qt.TextFormat.PlainText)
        dlg.body.addWidget(text)
        if self.q_type.currentData() == QuestionType.OPEN.value:
            answer = QLineEdit()
            answer.setPlaceholderText("Введіть відповідь")
            answer.setMinimumHeight(48)
            dlg.body.addWidget(answer)
        else:
            single = self._is_single_type()
            group = QButtonGroup(dlg)
            group.setExclusive(single)
            options = [t for t, _correct in (r.get_data() for r in self._option_rows) if t]
            for i, option in enumerate(options, 1):
                card = OptionCard(option, i, i, single)
                group.addButton(card.button)
                dlg.body.addWidget(card)
        dlg.body.addStretch(1)
        dlg.add_button("Закрити", primary=True, default=True)
        dlg.resize(760, 560)
        dlg.exec()

    def _on_type_changed(self):
        try:
            qtype = self.q_type.currentData()
            self.options_group.setVisible(qtype != QuestionType.OPEN.value)
            self.open_group.setVisible(qtype == QuestionType.OPEN.value)
            self._rebuild_options()
        except RuntimeError:
            logger.warning("Помилка при зміні типу питання")

    def _rebuild_options(self):
        """Перестворює рядки варіантів з правильним типом кнопки."""
        try:
            data = [(r.get_data()[0], r.is_checked()) for r in self._option_rows]
            self._clear_options()
            for text, checked in data:
                self._add_option_row(text, checked)
        except RuntimeError:
            logger.warning("Помилка при перестворенні варіантів")

    def _add_question(self):
        if not self._current_test_id or not self.confirm_leave(include_props=False):
            return
        qid = self.db.insert("questions", {
            "test_id": self._current_test_id,
            "text": "Нове питання",
            "qtype": QuestionType.SINGLE.value,
            "points": 1.0,
            "order_index": self._next_order(),
        })
        self._open_new_question(qid)
        for _ in range(4):
            self._add_option_row()
        self.q_text.setFocus()
        self.q_text.selectAll()

    def _next_order(self):
        return self.db.fetchone("SELECT COALESCE(MAX(order_index), -1) + 1 AS n FROM questions WHERE test_id = ?",
                                (self._current_test_id,))["n"]

    def _open_new_question(self, qid):
        self._load_questions(self._current_test_id)
        self._select_by_id(self.questions_list, qid)

    def _duplicate_question(self):
        if not self._current_question_id or not self.confirm_leave(include_props=False):
            return
        self._open_new_question(self._copy_question(self._current_question_id, self._current_test_id, self._next_order()))

    def _delete_question(self):
        if not self._current_question_id:
            return
        if Msg.question(self, "Видалити питання", "Видалити це питання? Відповіді на нього зникнуть і з минулих спроб.",
                        yes_text="Видалити", no_text="Скасувати") != Msg.StandardButton.Yes:
            return
        row = self.questions_list.currentRow()
        self.db.execute("DELETE FROM questions WHERE id = ?", (self._current_question_id,))
        self._clear_question_editor()
        self._load_questions(self._current_test_id)
        if self.questions_list.count():
            self.questions_list.setCurrentRow(min(row, self.questions_list.count() - 1))

    def _question_ids(self):
        return [self.questions_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.questions_list.count())]

    def _store_order(self, ids=None):
        """Записує порядок зі списку (після перетягування) або переданий."""
        for i, qid in enumerate(ids or self._question_ids()):
            self.db.execute("UPDATE questions SET order_index = ? WHERE id = ?", (i, qid))
        self._load_questions(self._current_test_id, select_id=self._current_question_id)

    def _move_question(self, direction):
        ids = self._question_ids()
        if self._current_question_id not in ids:
            return
        row = ids.index(self._current_question_id)
        if 0 <= row + direction < len(ids):
            ids.insert(row + direction, ids.pop(row))
            self._store_order(ids)

    def _question_error(self) -> str:
        """Чому питання не можна зберегти, або порожній рядок."""
        if not self.q_text.toPlainText().strip():
            return "Введіть текст питання."
        if self.q_type.currentData() == QuestionType.OPEN.value:
            if not any(a.strip() for a in self.open_answers_edit.text().split(";")):
                return "Вкажіть хоча б одну допустиму відповідь."
            return ""
        options = [data for data in (r.get_data() for r in self._option_rows) if data[0]]
        if len(options) < 2:
            return "Додайте щонайменше два варіанти."
        if not any(correct for _text, correct in options):
            return "Позначте правильну відповідь."
        return ""

    def _write_question(self) -> bool:
        error = self._question_error()
        if error:
            Msg.warning(self, "Питання не збережено", error)
            return False
        is_open = self.q_type.currentData() == QuestionType.OPEN.value
        self.db.update("questions", {
            "text": self.q_text.toPlainText().strip(),
            "qtype": self.q_type.currentData(),
            "points": self.q_points.value(),
            "open_answers": self.open_answers_edit.text().strip() if is_open else "",
        }, "id = ?", (self._current_question_id,))
        self.db.execute("DELETE FROM options WHERE question_id = ?", (self._current_question_id,))
        for row in ([] if is_open else self._option_rows):
            text, correct = row.get_data()
            if text:
                self.db.insert("options", {"question_id": self._current_question_id, "text": text, "is_correct": int(correct)})
        self._saved_question = self._question_state()
        self._load_questions(self._current_test_id, select_id=self._current_question_id)
        return True

    def _import_excel(self):
        path, _ = QFileDialog.getOpenFileName(self, "Імпорт", "", "Excel (*.xlsx)")
        if not path:
            return
        try:
            result = parse_excel(path)
            if result.errors:
                Msg.warning(self, "Імпорт", "\n".join(result.errors[:5]))
                return
            if not result.questions:
                Msg.information(self, "Імпорт", "Не знайдено питань.")
                return
            title, ok = Msg.getText(self, "Імпорт", "Назва тесту:", text="Імпортований тест")
            if not ok or not title.strip():
                return
            tid = self.db.insert("tests", {"title": title.strip(), "time_limit_minutes": 60, "created_at": _utc_now()})
            for i, q in enumerate(result.questions):
                payload = questions_to_db_payload([q])
                if payload:
                    qdata = payload[0]
                    qid = self.db.insert("questions", {
                        "test_id": tid,
                        "text": qdata["text"],
                        "qtype": qdata["qtype"],
                        "points": qdata["points"],
                        "open_answers": qdata.get("open_answers", ""),
                        "order_index": i,
                    })
                    for opt in qdata.get("options", []):
                        opt["question_id"] = qid
                        self.db.insert("options", opt)
            self._load_tests()
            self._select_by_id(self.tests_list, tid)
            self._open_editor()
            Msg.information(self, "Імпорт", f"Імпортовано питань: {len(result.questions)}.")
        except Exception as exc:
            Msg.critical(self, "Помилка", str(exc))

    def _export_test(self):
        """Експорт тесту з ідентифікаторами для ручної перевірки."""
        logger.info("Export started, test_id=%s", self._current_test_id)
        if not self._current_test_id:
            Msg.warning(self, "Помилка", "Оберіть тест для експорту")
            return
        try:
            self._do_export_safe()
        except Exception as exc:
            logger.exception("Export failed")
            Msg.critical(self, "Помилка експорту", f"{type(exc).__name__}: {exc}")

    def _do_export_safe(self):
        """Внутрішня функція експорту з логуванням."""
        from PyQt6.QtWidgets import QFileDialog
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        
        path, _ = QFileDialog.getSaveFileName(
            self, "Експорт тесту", "test_export.xlsx", "Excel (*.xlsx)"
        )
        if not path:
            return
        
        questions = self.db.fetchall(
            "SELECT * FROM questions WHERE test_id = ? ORDER BY order_index, id",
            (self._current_test_id,),
        )
        
        wb = Workbook()
        ws = wb.active
        ws.title = "Тест з ID"
        
        # Заголовки з ID
        headers = ["Q_ID", "Питання", "Тип", 
                   "В1_ID", "В1", "В2_ID", "В2", 
                   "В3_ID", "В3", "В4_ID", "В4", 
                   "В5_ID", "В5", "В6_ID", "В6", 
                   "Правильні", "Бали"]
        header_fill = PatternFill("solid", fgColor="3B82F6")
        header_font = Font(bold=True, color="FFFFFF")
        
        for col, h in enumerate(headers, 1):
            cell = ws.cell(1, col, h)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        
        # Дані
        for row_idx, q in enumerate(questions, 2):
            opts = self.db.fetchall(
                "SELECT id, text, is_correct FROM options WHERE question_id = ? ORDER BY order_index, id",
                (q["id"],),
            )
            correct_ids = [str(o["id"]) for o in opts if o["is_correct"]]
            
            ws.cell(row_idx, 1, f"Q{q['id']:03d}")
            ws.cell(row_idx, 2, q["text"])
            ws.cell(row_idx, 3, q["qtype"])
            
            q_num = row_idx - 1  # Номер питання (1-based)
            for i, opt in enumerate(opts[:6]):
                ws.cell(row_idx, 4 + i*2, f"B{i+1}_{q_num:03d}")
                ws.cell(row_idx, 5 + i*2, opt["text"])
            
            ws.cell(row_idx, 16, ",".join(correct_ids))
            ws.cell(row_idx, 17, q["points"] if q["points"] else 1)
        
        # Ширина колонок
        ws.column_dimensions["A"].width = 8
        ws.column_dimensions["B"].width = 50
        for col in "DEFGHIJKLMNO":
            ws.column_dimensions[col].width = 30
        
        wb.save(path)
        Msg.information(self, "Експорт", f"Тест експортовано:\n{path}")

    def _download_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "Шаблон", "template.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            generate_template(path)
            Msg.information(self, "Шаблон", f"Збережено: {path}")
        except Exception as exc:
            Msg.critical(self, "Помилка", str(exc))
