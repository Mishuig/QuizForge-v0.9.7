"""
Вкладка «Користувачі» — білий список, імпорт, спроби, повторна спроба.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from PyQt6.QtCore import QItemSelection, QItemSelectionModel, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QSpinBox, QTableWidget, QVBoxLayout, QWidget,
)

from core import ui_theme
from core.ui_kit import field, button_row, icon_button
from core.dialogs import Msg, ThemedDialog
from core.ui_theme import SortItem, status_item

logger = logging.getLogger(__name__)

STATUS_KIND = {"waiting": "muted", "in_progress": "info", "completed": "ok", "blocked": "bad", "aborted": "bad"}
STATUS_LABELS = {"waiting": "Очікує", "in_progress": "Проходить", "completed": "Завершено", "blocked": "Заблоковано", "aborted": "Завершено користувачем"}

COLUMNS = ["ПІБ", "Email", "Група", "Тест", "Спроб", "Статус", "ID"]
ID_COLUMN = len(COLUMNS) - 1

NAME_COLUMNS = {"name", "full_name", "ім'я", "піб", "прізвище", "фио", "фіо"}
GROUP_COLUMNS = {"group", "група", "відділ", "підрозділ", "клас"}
TEST_COLUMNS = {"test", "тест"}
EMAIL_COLUMNS = {"email", "пошта", "електронна пошта", "e-mail", "mail"}


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _extract_field(row: dict, candidates: set) -> str:
    for key in row:
        if key and key.lower().strip() in candidates:
            val = row.get(key)
            return str(val).strip() if val else ""
    return ""


def group_combo(db) -> QComboBox:
    """Поле групи з підказкою наявних."""
    combo = QComboBox()
    combo.setEditable(True)
    combo.addItem("")
    combo.addItems([r["group_name"] for r in db.fetchall(
        "SELECT DISTINCT group_name FROM students WHERE group_name != '' ORDER BY group_name")])
    combo.setCurrentText("")
    combo.lineEdit().setPlaceholderText("Без групи")
    return combo


def test_combo(db, first: str) -> QComboBox:
    combo = QComboBox()
    combo.addItem(first, None)
    for row in db.fetchall("SELECT id, title FROM tests ORDER BY title"):
        combo.addItem(row["title"], row["id"])
    return combo


class ChooseDialog(ThemedDialog):
    """Одне поле й підтвердження: тест або група для вибраних користувачів."""

    def __init__(self, parent, title, subtitle, caption, widget, ok_text="Зберегти"):
        super().__init__(parent, title, subtitle, min_width=460, max_width=620)
        self.body.addWidget(field(caption, widget))
        self.body.addStretch(1)
        self.add_button("Скасувати")
        self.add_button(ok_text, accept=True, primary=True, default=True)


class ImportDialog(ThemedDialog):
    """Підсумок файлу й те, чого в ньому може не бути: тест і група."""

    def __init__(self, parent, db, summary):
        super().__init__(parent, "Імпорт користувачів", summary, min_width=480, max_width=640)
        self.test_combo = test_combo(db, "— не призначати —")
        self.group_edit = group_combo(db)
        self.body.addWidget(field("Тест для нових користувачів, якщо його немає у файлі", self.test_combo))
        self.body.addWidget(field("Група для нових користувачів, якщо її немає у файлі", self.group_edit))
        self.body.addStretch(1)
        self.add_button("Скасувати")
        self.add_button("Імпортувати", accept=True, primary=True, default=True)


class StudentDialog(ThemedDialog):
    def __init__(self, db, parent=None, student_id=None, data=None):
        super().__init__(parent, "Редагувати" if student_id else "Новий користувач",
            "Користувач зможе пройти тест за кодом на пошту.", min_width=520, max_width=760)
        self.db = db
        self.student_id = student_id
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Прізвище Ім'я")
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("name@company.com")
        self.test_combo = test_combo(db, "— не призначено —")
        self.attempts_spin = QSpinBox()
        self.attempts_spin.setRange(1, 100)
        self.attempts_spin.setValue(1)
        self.group_edit = group_combo(db)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(14)
        grid.addWidget(field("ПІБ", self.name_edit), 0, 0, 1, 2)
        grid.addWidget(field("Пошта", self.email_edit), 1, 0, 1, 2)
        grid.addWidget(field("Група або відділ", self.group_edit), 2, 0, 1, 2)
        grid.addWidget(field("Тест", self.test_combo), 3, 0)
        grid.addWidget(field("Спроб", self.attempts_spin), 3, 1)
        self.body.addLayout(grid)
        self.error = self.make_error_label()
        self.body.addWidget(self.error)
        self.add_button("Скасувати")
        self.add_button("Зберегти", primary=True, default=True, callback=self._validate_and_accept)
        if data:
            self.name_edit.setText(data.get("full_name", ""))
            self.email_edit.setText(data.get("email", ""))
            self.group_edit.setCurrentText(data.get("group_name") or "")
            self.attempts_spin.setValue(int(data.get("attempts_allowed") or 1))
            tid = data.get("test_id")
            idx = self.test_combo.findData(tid)
            if idx >= 0:
                self.test_combo.setCurrentIndex(idx)
        self.name_edit.setFocus()

    def _fail(self, text):
        self.error.setText(text)
        self.error.show()

    def _validate_and_accept(self):
        name = self.name_edit.text().strip()
        email = _normalize_email(self.email_edit.text())
        if not name:
            self._fail("Вкажіть ПІБ.")
            return
        if not email or "@" not in email:
            self._fail("Вкажіть коректну пошту.")
            return
        existing = self.db.fetchone("SELECT id FROM students WHERE email = ?", (email,))
        if existing and existing["id"] != self.student_id:
            self._fail(f"Пошта «{email}» уже є.")
            return
        self.accept()

    def get_data(self):
        return {"group_name": self.group_edit.currentText().strip(), "full_name": self.name_edit.text().strip(), "email": _normalize_email(self.email_edit.text()),
                "test_id": self.test_combo.currentData(), "attempts_allowed": self.attempts_spin.value()}


class StudentsTab(QWidget):
    def __init__(self, db, config, parent=None):
        super().__init__(parent)
        self.db = db
        self.config = config
        self._build_ui()
        self.reload()
        # Кольори статусів залежать від теми
        ui_theme.bus.changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _theme):
        if self.isVisible():  # приховану вкладку заповнить reload() під час переходу
            self._apply_filter()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        
        title = QLabel("Користувачі")
        title.setObjectName("titleLabel")
        root.addWidget(title)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Пошук: ПІБ або email")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.search_edit, stretch=1)
        self.group_filter = QComboBox()
        self.test_filter = QComboBox()
        self.status_filter = QComboBox()
        self.status_filter.addItem("Усі статуси", "")
        for key, label in STATUS_LABELS.items():
            self.status_filter.addItem(label, key)
        for combo in (self.group_filter, self.test_filter, self.status_filter):
            combo.setMaximumWidth(260)
            combo.currentIndexChanged.connect(self._apply_filter)
            top.addWidget(combo)
        root.addLayout(top)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setColumnHidden(ID_COLUMN, True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column in (0, 1, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self._edit_student)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        root.addWidget(self.table, stretch=1)

        self.btn_add = icon_button("user-plus", "Додати користувача", self._add_student, "primary")
        self.btn_import = icon_button("arrow-up-tray", "Імпорт з Excel або CSV", self._import_file)
        self.btn_edit = icon_button("pencil-square", "Редагувати", self._edit_student)
        self.btn_assign = icon_button("clipboard-document-check", "Призначити тест", self._assign_test)
        self.btn_group = icon_button("user-group", "Змінити групу", self._assign_group)
        self.btn_retry = icon_button("arrow-path-rounded-square", "Дозволити ще спробу", self._allow_retry)
        self.btn_delete = icon_button("trash", "Видалити", self._delete_student, "danger")
        root.addWidget(button_row(self.btn_add, self.btn_import, self.btn_edit, self.btn_assign,
                                  self.btn_group, self.btn_retry, self.btn_delete))

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("subtitleLabel")
        root.addWidget(self.stats_label)

    def reload(self):
        rows = self.db.fetchall("""
            SELECT s.id, s.full_name, s.email, s.test_id, s.attempts_allowed, s.group_name, t.title AS test_title,
                   (SELECT a.status FROM attempts a WHERE a.student_id = s.id ORDER BY a.id DESC LIMIT 1) AS last_status,
                   (SELECT COUNT(*) FROM attempts a WHERE a.student_id = s.id AND a.status IN ('in_progress', 'completed', 'blocked', 'aborted')) AS used_attempts
            FROM students s LEFT JOIN tests t ON t.id = s.test_id ORDER BY s.full_name
        """)
        self._all_rows = [dict(r) for r in rows]
        groups = sorted({r["group_name"] for r in self._all_rows if r["group_name"]}, key=str.casefold)
        tests = sorted({(r["test_title"], r["test_id"]) for r in self._all_rows if r["test_id"]})
        for combo, first, items in (
            (self.group_filter, "Усі групи", [(g, g) for g in groups]),
            (self.test_filter, "Усі тести", tests + [("Тест не призначено", 0)]),
        ):
            chosen = combo.currentData()
            blocked = combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, None)
            for text, key in items:
                combo.addItem(text, key)
            combo.setCurrentIndex(max(0, combo.findData(chosen)))
            combo.blockSignals(blocked)
        self._apply_filter()

    def _apply_filter(self, *_args):
        query = self.search_edit.text().strip().lower()
        status_key = self.status_filter.currentData() or ""
        group, test_id = self.group_filter.currentData(), self.test_filter.currentData()
        keep = set(self._selected_ids())
        filtered = []
        for r in self._all_rows:
            status = r.get("last_status") or "waiting"
            if status_key and status != status_key:
                continue
            if group is not None and r["group_name"] != group:
                continue
            if test_id is not None and (r["test_id"] or 0) != test_id:
                continue
            if query and query not in f"{r.get('full_name', '')} {r.get('email', '')}".lower():
                continue
            filtered.append(r)
        self.table.setSortingEnabled(False)  # інакше рядки пересуваються під час заповнення
        self.table.clearSelection()
        self.table.setRowCount(len(filtered))
        for i, r in enumerate(filtered):
            status = r.get("last_status") or "waiting"
            used, allowed = r.get("used_attempts") or 0, r.get("attempts_allowed") or 1
            id_item = SortItem(str(r["id"]), r["id"])
            id_item.setData(Qt.ItemDataRole.UserRole, r["id"])
            for column, item in enumerate((
                SortItem(r["full_name"]), SortItem(r["email"]), SortItem(r["group_name"]),
                SortItem(r["test_title"] or "—"), SortItem(f"{used} з {allowed}", (used, allowed)),
                status_item(STATUS_LABELS.get(status, status), STATUS_KIND.get(status, "muted")), id_item,
            )):
                self.table.setItem(i, column, item)
        self.table.setSortingEnabled(True)
        model, selection = self.table.model(), QItemSelection()
        for i in range(self.table.rowCount()):
            if self.table.item(i, ID_COLUMN).data(Qt.ItemDataRole.UserRole) in keep:
                selection.select(model.index(i, 0), model.index(i, ID_COLUMN))
        self.table.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._sync_buttons()

    def _sync_buttons(self):
        count = len(self._selected_ids())
        self.btn_edit.setEnabled(count == 1)
        for btn in (self.btn_assign, self.btn_group, self.btn_retry, self.btn_delete):
            btn.setEnabled(count > 0)
        text = f"Показано: {self.table.rowCount()} з {len(self._all_rows)}"
        self.stats_label.setText(f"{text}. Вибрано: {count}" if count else f"{text}. Щоб вибрати кількох, тримайте Ctrl або Shift.")

    def _selected_ids(self) -> list[int]:
        items = (self.table.item(i.row(), ID_COLUMN) for i in self.table.selectionModel().selectedRows())
        return [i.data(Qt.ItemDataRole.UserRole) for i in items if i is not None]

    def _selected_rows(self) -> list[dict]:
        ids = set(self._selected_ids())
        return [r for r in self._all_rows if r["id"] in ids]

    def _selected_row_data(self):
        rows = self._selected_rows()
        return rows[0] if len(rows) == 1 else None

    @staticmethod
    def _who(rows) -> str:
        return f"Користувач: {rows[0]['full_name']}." if len(rows) == 1 else f"Вибрано користувачів: {len(rows)}."

    def _update_selected(self, column, value, action):
        ids = self._selected_ids()
        self.db.executemany(f"UPDATE students SET {column} = ? WHERE id = ?", [(value, i) for i in ids])
        self.db.log_audit(action, "admin", f"ids={ids}, value={value}")
        self.reload()

    def _assign_test(self):
        rows = self._selected_rows()
        if not rows:
            return
        combo = test_combo(self.db, "— не призначено —")
        combo.setCurrentIndex(max(0, combo.findData(rows[0]["test_id"])))
        if ChooseDialog(self, "Призначити тест", self._who(rows), "Тест", combo).exec():
            self._update_selected("test_id", combo.currentData(), "test_assigned")

    def _assign_group(self):
        rows = self._selected_rows()
        if not rows:
            return
        combo = group_combo(self.db)
        combo.setCurrentText(rows[0]["group_name"])
        if ChooseDialog(self, "Змінити групу", self._who(rows), "Група або відділ", combo).exec():
            self._update_selected("group_name", combo.currentText().strip(), "group_assigned")

    def _add_student(self):
        dlg = StudentDialog(self.db, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        data = dlg.get_data()
        try:
            sid = self.db.insert("students", data)
            self.db.log_audit("student_created", "admin", f"id={sid}")
            self.reload()
        except Exception as exc:
            Msg.critical(self, "Помилка", str(exc))

    def _edit_student(self):
        row = self._selected_row_data()
        if not row:
            return
        dlg = StudentDialog(self.db, self, student_id=row["id"], data=row)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        data = dlg.get_data()
        try:
            self.db.update("students", data, "id = ?", (row["id"],))
            self.reload()
        except Exception as exc:
            Msg.critical(self, "Помилка", str(exc))

    def _delete_student(self):
        rows = self._selected_rows()
        if not rows:
            return
        reply = Msg.question(
            self, "Видалити користувачів?" if len(rows) > 1 else "Видалити користувача?",
            f"{self._who(rows)}\n\nРазом із ними зникнуть їхні спроби, відповіді та порушення. Скасувати це неможливо.",
            default=Msg.StandardButton.No, yes_text="Видалити", no_text="Скасувати", primary=Msg.StandardButton.No)
        if reply != Msg.StandardButton.Yes:
            return
        self.db.executemany("DELETE FROM students WHERE id = ?", [(r["id"],) for r in rows])
        self.db.log_audit("students_deleted", "admin", f"ids={[r['id'] for r in rows]}")
        self.reload()

    def _allow_retry(self):
        rows = self._selected_rows()
        if not rows:
            return
        if len(rows) > 1 and Msg.question(self, "Дозволити ще спробу?", self._who(rows), yes_text="Дозволити",
                                          no_text="Скасувати") != Msg.StandardButton.Yes:
            return
        self.db.executemany("UPDATE students SET attempts_allowed = attempts_allowed + 1 WHERE id = ?",
                            [(r["id"],) for r in rows])
        self.db.log_audit("retry_allowed", "admin", f"ids={[r['id'] for r in rows]}")
        self.reload()

    def _import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Імпорт", "", "Excel/CSV (*.xlsx *.csv)")
        if not path:
            return
        try:
            ext = Path(path).suffix.lower()
            if ext == ".csv":
                rows = self._parse_csv(path)
            elif ext == ".xlsx":
                rows = self._parse_xlsx(path)
            else:
                Msg.warning(self, "Імпорт", "Непідтримуваний формат файлу.")
                return
            if not rows:
                Msg.information(self, "Імпорт", "Файл порожній або не знайдено даних.")
                return
            
            # Завантажуємо існуючі email з id та іменем
            existing = {r["email"].lower(): (r["id"], r["full_name"]) for r in self.db.fetchall("SELECT id, email, full_name FROM students")}
            
            tests = {r["title"].strip().casefold(): r["id"] for r in self.db.fetchall("SELECT id, title FROM tests")}
            to_insert = []
            to_update = []  # (new_name, id, old_name, email)
            skipped_details = []
            seen_in_file = set()
            
            for i, r in enumerate(rows, start=2):
                email = _normalize_email(_extract_field(r, EMAIL_COLUMNS))
                name = _extract_field(r, NAME_COLUMNS)
                
                if not name:
                    skipped_details.append(f"Рядок {i}: немає імені")
                    continue
                if not email:
                    skipped_details.append(f"Рядок {i}: немає email")
                    continue
                if "@" not in email:
                    skipped_details.append(f"Рядок {i}: невірний email «{email}»")
                    continue
                if email in seen_in_file:
                    skipped_details.append(f"Рядок {i}: дублікат «{email}» у файлі")
                    continue
                
                seen_in_file.add(email)
                
                if email in existing:
                    old_id, old_name = existing[email]
                    if name != old_name:
                        to_update.append((name, old_id, old_name, email))
                else:
                    test_name = _extract_field(r, TEST_COLUMNS)
                    test_id = tests.get(test_name.casefold())
                    if test_name and test_id is None:
                        skipped_details.append(f"Рядок {i}: тест «{test_name}» не знайдено, користувача додано без нього")
                    to_insert.append((name, email, _extract_field(r, GROUP_COLUMNS), test_id, bool(test_name)))
            
            # Якщо є зміни — показуємо прев'ю
            update_existing = False
            if to_update:
                preview_lines = []
                for new_name, _, old_name, email in to_update[:5]:
                    preview_lines.append(f"«{old_name}» → «{new_name}» ({email})")
                if len(to_update) > 5:
                    preview_lines.append(f"... та ще {len(to_update) - 5}")
                
                preview_msg = f"Знайдено {len(to_update)} змін:\n\n" + "\n".join(preview_lines)
                choice = Msg.choice(
                    self, "Оновити існуючих?",
                    preview_msg,
                    ["Оновити", "Пропустити"]
                )
                if choice == -1:
                    return
                update_existing = (choice == 0)
            
            if not to_insert and not (update_existing and to_update):
                msg = "Немає записів для імпорту."
                if skipped_details:
                    msg += f"\n\nПропущено ({len(skipped_details)}):\n" + "\n".join(skipped_details[:10])
                Msg.warning(self, "Імпорт", msg)
                return
            
            # Фінальне підтвердження
            parts = []
            if to_insert:
                parts.append(f"додати {len(to_insert)}")
            if update_existing and to_update:
                parts.append(f"оновити {len(to_update)}")
            dlg = ImportDialog(self, self.db, f"Буде виконано: {' та '.join(parts)}.")
            if not dlg.exec():
                return
            group, default_test = dlg.group_edit.currentText().strip(), dlg.test_combo.currentData()

            # Виконання
            if to_insert:
                self.db.executemany(
                    "INSERT INTO students (full_name, email, attempts_allowed, group_name, test_id) VALUES (?, ?, 1, ?, ?)",
                    [(name, email, own_group or group, test_id if named else default_test)
                     for name, email, own_group, test_id, named in to_insert]
                )
            if update_existing and to_update:
                self.db.executemany(
                    "UPDATE students SET full_name = ? WHERE id = ?",
                    [(name, id_) for name, id_, _, _ in to_update]
                )
            
            self.db.log_audit("students_imported", "admin", 
                f"inserted={len(to_insert)}, updated={len(to_update) if update_existing else 0}, skipped={len(skipped_details)}")
            
            self.reload()
            
            # Результат
            result_parts = []
            if to_insert:
                result_parts.append(f"Додано: {len(to_insert)}")
            if update_existing and to_update:
                result_parts.append(f"Оновлено: {len(to_update)}")
            if skipped_details:
                result_parts.append(f"Зауваження: {len(skipped_details)}")
            result_msg = "\n".join(result_parts)
            if skipped_details:
                result_msg += "\n\n" + "\n".join(skipped_details[:10])
                if len(skipped_details) > 10:
                    result_msg += f"\n... та ще {len(skipped_details) - 10}"
            Msg.information(self, "Імпорт", result_msg)
            
        except Exception as exc:
            logger.exception("Помилка імпорту")
            Msg.critical(self, "Помилка", str(exc))

    def _parse_csv(self, path):
        rows = []
        for encoding in ("utf-8-sig", "utf-8", "cp1251", "latin-1"):
            try:
                with open(path, encoding=encoding) as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        rows.append(dict(row))
                return rows
            except UnicodeDecodeError:
                rows = []
                continue
        return rows

    def _parse_xlsx(self, path):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True)
            ws = wb.active
            rows = []
            headers = None
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i == 0:
                    headers = [str(c).lower().strip() if c else "" for c in row]
                    continue
                if headers:
                    rows.append(dict(zip(headers, row)))
            wb.close()
            return rows
        except ImportError:
            Msg.warning(self, "Імпорт", "Встановіть openpyxl: pip install openpyxl")
            return []
