"""
Вкладка «Результати»: спроби з фільтрами, перегляд спроби, PDF, повторна відправка, експорт Excel.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QStackedWidget, QTableWidget, QVBoxLayout, QWidget,
)

from admin.attempt_view import STATUS_UA, AttemptView, fmt_dt, fmt_seconds, parse_dt, verdict
from core import ui_theme
from core.dialogs import Msg
from core.report_builder import build_report, send_report
from core.ui_kit import button_row, icon_button
from core.ui_theme import SortItem, colored_item, status_item

logger = logging.getLogger(__name__)

STATUS_KIND = {"completed": "ok", "in_progress": "info"}
COLUMNS = ["Користувач", "Група", "Тест", "Дата", "Результат", "Висновок", "Час", "Порушення", "Статус", "ID"]
ID_COLUMN = len(COLUMNS) - 1
PERIODS = [("За весь час", None), ("Сьогодні", 0), ("За 7 днів", 7), ("За 30 днів", 30)]


def _period_start(days: int | None):
    if days is None:
        return None
    today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=days)


class ResultsTab(QWidget):
    def __init__(self, db, config, parent=None):
        super().__init__(parent)
        self.db = db
        self.config = config
        self._rows: list[dict] = []
        self._shown: list[dict] = []
        self._view: AttemptView | None = None
        self._build_ui()
        self.reload()
        # Кольори статусів залежать від теми
        ui_theme.bus.changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _theme):
        if self.isVisible():  # приховану вкладку заповнить reload() під час переходу
            self._fill_table()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        outer.addWidget(self.pages)
        page = QWidget()
        self.pages.addWidget(page)
        root = QVBoxLayout(page)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel("Результати")
        title.setObjectName("titleLabel")
        root.addWidget(title)

        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Пошук: ПІБ, email або група")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._fill_table)
        filters.addWidget(self.search_edit, 1)
        self.test_filter = QComboBox()
        self.verdict_filter = QComboBox()
        for text, key in (("Усі висновки", ""), ("Складено", "ok"), ("Не складено", "bad"), ("Ще проходять", "info")):
            self.verdict_filter.addItem(text, key)
        self.period_filter = QComboBox()
        for text, days in PERIODS:
            self.period_filter.addItem(text, days)
        for combo in (self.test_filter, self.verdict_filter, self.period_filter):
            combo.setMaximumWidth(260)
            combo.currentIndexChanged.connect(self._fill_table)
            filters.addWidget(combo)
        self.violations_only = QCheckBox("Лише з порушеннями")
        self.violations_only.toggled.connect(self._fill_table)
        filters.addWidget(self.violations_only)
        root.addLayout(filters)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setColumnHidden(ID_COLUMN, True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        # Прізвище завжди видно повністю, решту місця забирає назва тесту
        self.table.setObjectName("denseTable")
        header.setMinimumSectionSize(76)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self._show_details)
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        root.addWidget(self.table, stretch=1)

        self.btn_details = icon_button("eye", "Переглянути спробу", self._show_details, "primary")
        self.btn_pdf = icon_button("document-text", "Відкрити PDF", self._open_pdf)
        self.btn_resend = icon_button("paper-airplane", "Надіслати звіт", self._resend)
        self.btn_export = icon_button("arrow-down-tray", "Експорт у Excel", self._export_excel)
        self.btn_refresh = icon_button("arrow-path", "Оновити", self.reload)
        root.addWidget(button_row(self.btn_details, self.btn_pdf, self.btn_resend, self.btn_export, self.btn_refresh))

        self.stats = QLabel("")
        self.stats.setObjectName("subtitleLabel")
        root.addWidget(self.stats)

    def reload(self):
        rows = self.db.fetchall("""
            SELECT a.id, a.score, a.max_score, a.percent, a.status, a.start_time, a.end_time, a.test_id,
                   s.full_name, s.email, s.group_name, t.title AS test_title, t.pass_percent,
                   (SELECT COUNT(*) FROM violations v WHERE v.attempt_id = a.id) AS vcount
            FROM attempts a JOIN students s ON s.id = a.student_id JOIN tests t ON t.id = a.test_id
            WHERE a.status IN ('completed', 'blocked', 'aborted', 'in_progress') ORDER BY a.id DESC
        """)
        self._rows = [dict(r) for r in rows]
        chosen = self.test_filter.currentData()
        blocked = self.test_filter.blockSignals(True)
        self.test_filter.clear()
        self.test_filter.addItem("Усі тести", None)
        for tid, title in sorted({(r["test_id"], r["test_title"]) for r in self._rows}, key=lambda x: x[1].casefold()):
            self.test_filter.addItem(title, tid)
        self.test_filter.setCurrentIndex(max(0, self.test_filter.findData(chosen)))
        self.test_filter.blockSignals(blocked)
        self._fill_table()

    def _matches(self, r: dict, tone: str) -> bool:
        query = self.search_edit.text().strip().casefold()
        if query and query not in f"{r['full_name']} {r['email']} {r['group_name']}".casefold():
            return False
        test_id = self.test_filter.currentData()
        if test_id is not None and r["test_id"] != test_id:
            return False
        if self.verdict_filter.currentData() and tone != self.verdict_filter.currentData():
            return False
        if self.violations_only.isChecked() and not r["vcount"]:
            return False
        since = _period_start(self.period_filter.currentData())
        started = parse_dt(r["start_time"])
        return since is None or (started is not None and started >= since)

    def _fill_table(self, *_args):
        selected = self._selected_id()
        shown = []
        for r in self._rows:
            text, tone = verdict(r["status"], r["percent"], r["pass_percent"])
            if self._matches(r, tone):
                shown.append((r, text, tone))
        self._shown = [r for r, _, _ in shown]
        self.table.setSortingEnabled(False)  # інакше рядки пересуваються під час заповнення
        self.table.setRowCount(len(shown))
        for i, (r, text, tone) in enumerate(shown):
            start, end = parse_dt(r["start_time"]), parse_dt(r["end_time"])
            seconds = int((end - start).total_seconds()) if start and end else None
            name = SortItem(r["full_name"])
            name.setToolTip(r["email"])
            test = SortItem(r["test_title"])
            test.setToolTip(r["test_title"])
            percent = float(r["percent"] or 0)
            finished = r["status"] != "in_progress"
            vc = int(r["vcount"] or 0)
            id_item = SortItem(str(r["id"]), r["id"])
            id_item.setData(Qt.ItemDataRole.UserRole, r["id"])
            for column, item in enumerate((
                name,
                SortItem(r["group_name"]),
                test,
                SortItem(fmt_dt(r["start_time"]), start.timestamp() if start else 0.0),
                colored_item(f"{percent:g}%", tone, key=percent) if finished else SortItem("—", -1.0),
                colored_item(text, tone),
                SortItem("—" if seconds is None else fmt_seconds(seconds), -1 if seconds is None else seconds),
                colored_item(str(vc), "bad" if vc else "muted", key=vc),
                status_item(STATUS_UA.get(r["status"], ""), STATUS_KIND.get(r["status"], "bad")),
                id_item,
            )):
                self.table.setItem(i, column, item)
        self.table.setSortingEnabled(True)
        if selected is not None:
            for i in range(self.table.rowCount()):
                if self.table.item(i, ID_COLUMN).data(Qt.ItemDataRole.UserRole) == selected:
                    self.table.selectRow(i)
                    break
        self.stats.setText(f"Показано спроб: {len(shown)} з {len(self._rows)}")
        self._sync_buttons()

    def _sync_buttons(self):
        chosen = self._selected_id() is not None
        for btn in (self.btn_details, self.btn_pdf, self.btn_resend):
            btn.setEnabled(chosen)
        self.btn_export.setEnabled(bool(self._shown))

    def _selected_id(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.table.item(rows[0].row(), ID_COLUMN)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    # ---------- Перегляд спроби

    def _show_details(self, *_args):
        aid = self._selected_id()
        if aid is not None:
            self._open_attempt(aid)

    def _open_attempt(self, attempt_id):
        self._close_attempt()
        self._view = AttemptView(self.db, attempt_id)
        self._view.back.connect(self._close_attempt)
        self._view.open_pdf.connect(self._open_pdf)
        self._view.resend.connect(self._resend)
        self._view.allow_retry.connect(self._allow_retry)
        self.pages.addWidget(self._view)
        self.pages.setCurrentWidget(self._view)

    def _close_attempt(self):
        if self._view is not None:
            self.pages.removeWidget(self._view)
            self._view.deleteLater()
            self._view = None

    def _allow_retry(self, attempt_id):
        student = self.db.fetchone(
            "SELECT s.* FROM students s JOIN attempts a ON a.student_id = s.id WHERE a.id = ?", (attempt_id,))
        allowed = int(student["attempts_allowed"] or 1) + 1
        self.db.update("students", {"attempts_allowed": allowed}, "id = ?", (student["id"],))
        self.db.log_audit("retry_allowed", "admin", f"student_id={student['id']}, allowed={allowed}")
        Msg.information(self, "Ще одна спроба", f"{student['full_name']}: тепер дозволено спроб {allowed}.")

    def _open_pdf(self, attempt_id=None):
        aid = attempt_id or self._selected_id()
        if aid is None:
            return
        try:
            path = build_report(self.db, aid)
            if sys.platform == "win32":
                import os
                os.startfile(str(path))
        except Exception as exc:
            logger.exception("PDF")
            Msg.critical(self, "PDF", str(exc))

    def _resend(self, attempt_id=None):
        aid = attempt_id or self._selected_id()
        if aid is None:
            return
        try:
            path = build_report(self.db, aid)
            if send_report(self.db, self.config, aid, path):
                Msg.information(self, "Звіт", "Звіт надіслано.")
            else:
                Msg.warning(self, "Звіт", "Звіт не надіслано. Перевірте пошту в налаштуваннях.")
            self.reload()
        except Exception as exc:
            logger.exception("Звіт")
            Msg.critical(self, "Помилка", str(exc))

    def _export_excel(self):
        path, _ = QFileDialog.getSaveFileName(self, "Експорт", "results.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        try:
            self._write_excel(path)
            Msg.information(self, "Експорт", f"Записано спроб: {len(self._shown)}.")
        except Exception as exc:
            logger.exception("Експорт")
            Msg.critical(self, "Помилка", str(exc))

    def _write_excel(self, path):
        """Записує лише те, що показано за поточними фільтрами."""
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Користувач", "Email", "Група", "Тест", "Дата", "Бали", "Максимум", "%", "Висновок", "Порушення", "Статус"])
        for r in self._shown:
            text, _ = verdict(r["status"], r["percent"], r["pass_percent"])
            ws.append([r["full_name"], r["email"], r["group_name"], r["test_title"], fmt_dt(r["start_time"]),
                       r["score"], r["max_score"], r["percent"], text, r["vcount"], STATUS_UA.get(r["status"], "")])
        wb.save(path)
