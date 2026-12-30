"""
Екран проходження тесту: одне питання, таймер, автозбереження.
"""

from __future__ import annotations

import json
import logging
import random
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.db import Database
from core.dialogs import Msg, ThemedDialog
from core.option_card import OptionCard
from core.ui_kit import AdaptiveLabel
from core.ui_theme import repolish
from core.scoring import score_attempt
from client.monitor import PeriodicScreenshot, ProcessMonitor
from client.screenshots import capture_screenshot

logger = logging.getLogger(__name__)


QUESTION_FONT, OPTION_FONT = 24, 18
FONT_STEP_MIN, FONT_STEP_MAX = -4, 8
TIME_WARNINGS = {300: "Залишилося 5 хвилин.", 60: "Залишилася 1 хвилина."}
NOTICE_MS = 10_000

# Ці порушення показує вікно, решту — смуга вгорі, щоб не закривати питання, поки йде час
SERIOUS_VIOLATIONS = {"blacklist_process", "display_added", "emergency_close"}


def _question_font(text_len: int) -> int:
    """Довші питання трохи дрібніші, але завжди читабельні. Решту робить прокрутка."""
    return QUESTION_FONT if text_len < 300 else 20 if text_len < 1000 else 17


def _option_font(text_len: int) -> int:
    return OPTION_FONT if text_len < 300 else 16


class QuestionMap(QFrame):
    """Карта питань: де є відповідь, де немає і що позначено."""

    COLUMNS = 5

    def __init__(self, count: int, on_select: Callable[[int], None], clickable: bool = True) -> None:
        super().__init__()
        self.setObjectName("card")
        self.setFixedWidth(284)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)
        self.title = QLabel()
        self.title.setObjectName("sectionLabel")
        lay.addWidget(self.title)

        holder = QWidget()
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.cells: list[QPushButton] = []
        for i in range(count):
            cell = QPushButton(str(i + 1))
            cell.setObjectName("mapCell")
            cell.setFixedSize(42, 38)
            cell.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if clickable:
                cell.setCursor(Qt.CursorShape.PointingHandCursor)
                cell.clicked.connect(lambda _=False, n=i: on_select(n))
            grid.addWidget(cell, i // self.COLUMNS, i % self.COLUMNS)
            self.cells.append(cell)
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._area.setFrameShape(QFrame.Shape.NoFrame)
        self._area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._area.setWidget(holder)
        rows = (count + self.COLUMNS - 1) // self.COLUMNS
        self._area.setFixedHeight(min(rows, 7) * 44)
        lay.addWidget(self._area)

        legend = [("answered", "є відповідь"), ("", "без відповіді")]
        if clickable:
            legend.append(("flagged", "повернутися"))
        for state, text in legend:
            row = QHBoxLayout()
            row.setSpacing(8)
            mark = QFrame()
            mark.setObjectName("mapLegend")
            mark.setProperty("state", state)
            mark.setFixedSize(16, 16)
            caption = QLabel(text)
            caption.setObjectName("subtitleLabel")
            row.addWidget(mark)
            row.addWidget(caption, 1)
            lay.addLayout(row)

    def refresh(self, answered: list[bool], flagged: set[int], current: int) -> None:
        self.title.setText(f"Відповіді: {sum(answered)} з {len(answered)}")
        for i, cell in enumerate(self.cells):
            state = (answered[i], i in flagged, i == current)
            if cell.property("cellState") == str(state):
                continue
            cell.setProperty("cellState", str(state))
            for name, value in zip(("answered", "flagged", "current"), state):
                cell.setProperty(name, value)
            notes = ["є відповідь" if answered[i] else "без відповіді"] + (["повернутися"] if i in flagged else [])
            cell.setAccessibleName(f"Питання {i + 1}, {', '.join(notes)}")
            repolish(cell)
        self._area.ensureWidgetVisible(self.cells[current])


class FinishConfirm(ThemedDialog):
    """Підтвердження завершення з переходом до пропущених питань."""

    def __init__(self, parent, unanswered: list[int], flagged: list[int], can_jump: bool) -> None:
        super().__init__(parent, "Завершити тест?", "Після завершення змінити відповіді буде неможливо.",
                         kind="question", min_width=460, max_width=600)
        self.target: int | None = None
        for caption, items in (("Без відповіді", unanswered), ("Позначено, щоб повернутися", flagged)):
            if not items:
                continue
            self.add_text(f"{caption}: {len(items)}", selectable=False)
            if can_jump:
                # Сітка, а не рядок із переносом: той займає висоту, як у найвужчому вікні
                grid = QGridLayout()
                grid.setSpacing(6)
                grid.setColumnStretch(8, 1)
                for n, i in enumerate(items[:24]):
                    btn = QPushButton(str(i + 1))
                    btn.setObjectName("mapCell")
                    btn.setFixedSize(42, 38)
                    btn.setAutoDefault(False)
                    btn.clicked.connect(lambda _=False, index=i: self._jump(index))
                    grid.addWidget(btn, n // 8, n % 8)
                self.body.addLayout(grid)
        self.body.addStretch(1)
        self.add_button("Повернутися", primary=bool(unanswered), default=True)
        self.add_button("Завершити тест", accept=True, primary=not unanswered, danger=bool(unanswered))

    def _jump(self, index: int) -> None:
        self.target = index
        self.reject()


def _points_text(points: float) -> str:
    """1 бал, 2 бали, 5 балів, 1,5 бала."""
    if points != int(points):
        return f"{points:g} бала".replace(".", ",")
    n = int(points)
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} бал"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} бали"
    return f"{n} балів"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class QuizScreen(QWidget):
    """Екран проходження тесту з непрозорим фоном."""
    """Повноекранний інтерфейс проходження тесту."""

    def __init__(
        self,
        db: Database,
        config: dict[str, Any],
        student: dict,
        attempt_id: int,
        test: dict,
        questions: list[dict],
        on_finished: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("quizScreen")

        # Непрозорий фон для тесту
        self.setAutoFillBackground(True)
        self.db = db
        self.config = config
        self.student = student
        self.attempt_id = attempt_id
        self.test = test
        self.questions = questions  # already ordered / shuffled
        self.on_finished = on_finished
        self._font_delta = 0  # A+/A-, діє на всі питання
        self._no_return = bool(test.get("no_return"))
        self._flagged: set[int] = set()  # індекси питань «повернутися»
        self.timed_out = False
        self.partial_credit = bool(config.get("partial_credit", False))
        self.violation_threshold = int(test.get("violation_threshold") or 5)
        self.screenshot_quality = int(config.get("screenshot_quality", 70))
        self._violation_count = 0
        self._on_violation_external = None  # optional callback from main (lockdown)
        self._ignore_focus = False  # ігнорувати втрату фокуса під час діалогів

        self._index = 0
        self._answers: dict[int, str] = {}  # question_id → selected JSON/text
        self._question_seconds: dict[int, int] = {}  # question_id → seconds
        self._option_order: dict[int, list[int]] = {}  # question_id → порядок варіантів на всю спробу
        self._current_q_start: datetime | None = None
        self._finished = False

        # Завантажити вже збережені відповіді (на випадок відновлення — поки просто)
        for row in db.fetchall(
            "SELECT question_id, selected FROM answers WHERE attempt_id = ?",
            (attempt_id,),
        ):
            self._answers[row["question_id"]] = row["selected"] or ""

        for row in db.fetchall(
            "SELECT question_id, seconds FROM question_times WHERE attempt_id = ?",
            (attempt_id,),
        ):
            self._question_seconds[row["question_id"]] = int(row["seconds"] or 0)

        self._build_ui()
        self._start_timers()
        self._start_monitors()
        self._show_question(0)

    def _font_increase(self):
        self._font_delta = min(FONT_STEP_MAX, self._font_delta + 1)
        self._apply_font_size()

    def _font_decrease(self):
        self._font_delta = max(FONT_STEP_MIN, self._font_delta - 1)
        self._apply_font_size()

    def _apply_font_size(self):
        """Розмір шрифту питання й відповідей з урахуванням A+/A-."""
        size = _question_font(len(self.question_label.text())) + self._font_delta
        self.question_label.setStyleSheet(f"font-size: {size}px;")
        for card in self._cards:
            card.label.setStyleSheet(f"font-size: {_option_font(len(card.label.text())) + self._font_delta}px;")
        if self._open_edit is not None:
            self._open_edit.setStyleSheet(f"font-size: {OPTION_FONT + self._font_delta}px;")

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---------- верхня панель: тест, учасник | збереження, шрифт, таймер
        topbar = QWidget()
        topbar.setObjectName("quizTopbar")
        top = QHBoxLayout(topbar)
        top.setContentsMargins(28, 12, 28, 12)
        top.setSpacing(16)
        test_label = AdaptiveLabel(str(self.test.get("title") or ""), max_font=16, min_font=12)
        test_label.setObjectName("logoLabel")
        top.addWidget(test_label, 1)
        user = QLabel(str(self.student.get("full_name", "")))
        user.setObjectName("userLabel")
        top.addWidget(user)
        self.save_label = QLabel("")
        self.save_label.setObjectName("saveLabel")
        self.save_label.setMinimumWidth(96)
        self.save_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.save_label)
        for text, tip, handler in (("A−", "Зменшити шрифт", self._font_decrease),
                                   ("A+", "Збільшити шрифт", self._font_increase)):
            btn = QPushButton(text)
            btn.setObjectName("fontButton")
            btn.setFixedSize(44, 36)
            btn.setToolTip(tip)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(handler)
            top.addWidget(btn)
        self.timer_label = QLabel()
        self.timer_label.setObjectName("timerLabel")
        self.timer_label.setProperty("low", False)
        self.timer_label.setToolTip("Минуло часу" if int(self.test.get("time_limit_minutes") or 0) <= 0 else "Залишилося часу")
        top.addWidget(self.timer_label)
        root.addWidget(topbar)

        # ---------- смуга повідомлень: порушення й попередження про час
        self.notice = QFrame()
        self.notice.setObjectName("notice")
        notice_row = QHBoxLayout(self.notice)
        notice_row.setContentsMargins(28, 8, 20, 8)
        self.notice_label = QLabel()
        self.notice_label.setObjectName("noticeText")
        self.notice_label.setWordWrap(True)
        self.notice_label.setTextFormat(Qt.TextFormat.PlainText)
        notice_row.addWidget(self.notice_label, 1)
        close_notice = QPushButton("Зрозуміло")
        close_notice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        close_notice.clicked.connect(self.notice.hide)
        notice_row.addWidget(close_notice)
        self.notice.hide()
        root.addWidget(self.notice)
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self.notice.hide)

        # ---------- дебаг-бар (режим розробника)
        self.debug_bar = QLabel("")
        self.debug_bar.setObjectName("debugBar")
        self.debug_bar.setWordWrap(True)
        self._dev_mode = bool(self.config.get("developer_mode"))
        self.debug_bar.setVisible(self._dev_mode)
        root.addWidget(self.debug_bar)

        # ---------- питання ліворуч, карта праворуч
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 28, 0)
        body.setSpacing(12)
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(40, 32, 28, 32)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1000)
        grid.setColumnStretch(2, 1)
        grid.setRowStretch(1, 1)

        column = QWidget()
        column.setMaximumWidth(1000)
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(18)

        meta_row = QHBoxLayout()
        self.meta_label = QLabel()
        self.meta_label.setObjectName("questionMeta")
        self.meta_label.setWordWrap(True)
        meta_row.addWidget(self.meta_label, 1)
        self.btn_flag = QPushButton("Повернутися пізніше")
        self.btn_flag.setObjectName("flagButton")
        self.btn_flag.setCheckable(True)
        self.btn_flag.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_flag.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_flag.clicked.connect(self._toggle_flag)
        self.btn_flag.setVisible(not self._no_return)
        meta_row.addWidget(self.btn_flag)
        col.addLayout(meta_row)

        self.question_label = QLabel()
        self.question_label.setWordWrap(True)
        self.question_label.setObjectName("questionLabel")
        self.question_label.setTextFormat(Qt.TextFormat.PlainText)
        self.question_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        col.addWidget(self.question_label)

        self.answers_container = QWidget()
        self.answers_layout = QVBoxLayout(self.answers_container)
        self.answers_layout.setContentsMargins(0, 6, 0, 0)
        self.answers_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.answers_layout.setSpacing(12)
        col.addWidget(self.answers_container)
        col.addStretch(1)
        grid.addWidget(column, 0, 1)
        self.page_scroll.setWidget(page)
        body.addWidget(self.page_scroll, 1)

        side = QVBoxLayout()
        side.setContentsMargins(0, 28, 0, 20)
        side.setSpacing(12)
        self.question_map = QuestionMap(len(self.questions), self._go_to, clickable=not self._no_return)
        side.addWidget(self.question_map)
        self.btn_finish = QPushButton("Завершити тест")
        self.btn_finish.setMinimumHeight(44)
        self.btn_finish.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_finish.clicked.connect(self._confirm_finish)
        side.addWidget(self.btn_finish)
        side.addStretch(1)
        body.addLayout(side)
        root.addLayout(body, 1)

        # ---------- нижня панель: навігація
        footer = QWidget()
        footer.setObjectName("quizFooter")
        nav = QHBoxLayout(footer)
        nav.setContentsMargins(28, 14, 28, 14)
        nav.setSpacing(12)
        self.btn_prev = QPushButton("← Назад")
        self.btn_prev.setMinimumSize(130, 46)
        self.btn_prev.clicked.connect(self._prev)
        self.btn_prev.setVisible(not self._no_return)
        self.rec_label = QLabel()
        self.rec_label.setObjectName("subtitleLabel")
        self.rec_label.setToolTip("Програма періодично робить знімки екрана й веде журнал порушень")
        self.btn_next = QPushButton("Далі →")
        self.btn_next.setObjectName("primaryButton")
        self.btn_next.setMinimumSize(160, 46)
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.clicked.connect(self._next)
        nav.addWidget(self.btn_prev)
        nav.addStretch(1)
        nav.addWidget(self.rec_label)
        nav.addStretch(1)
        nav.addWidget(self.btn_next)
        root.addWidget(footer)
        self._update_rec_label()

        self._cards: list[OptionCard] = []
        self._option_widgets: list[QWidget] = []
        self._button_group: QButtonGroup | None = None
        self._open_edit: QLineEdit | None = None

        # Поле відкритої відповіді саме забирає цифри й стрілки, тож там скорочення не заважають
        for n in range(1, 10):
            QShortcut(QKeySequence(str(n)), self, activated=lambda i=n - 1: self._pick_option(i))
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=self._prev)
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=self._next_by_key)

    # ---------- повідомлення й стан

    def _show_notice(self, text: str, kind: str = "warn") -> None:
        self.notice_label.setText(text)
        self.notice.setProperty("kind", kind)
        repolish(self.notice)
        repolish(self.notice_label)
        self.notice.show()
        self._notice_timer.start(NOTICE_MS)

    def _update_rec_label(self) -> None:
        text = "Ведуться знімки екрана"
        if self._violation_count:
            text += f". Порушень: {self._violation_count}"
        self.rec_label.setText(text)

    def _is_answered(self, question: dict) -> bool:
        value = self._answers.get(question["id"], "")
        if question["qtype"] == "open":
            return bool(value.strip())
        try:
            return bool(json.loads(value or "[]"))
        except (json.JSONDecodeError, TypeError):
            return False

    def _unanswered(self) -> list[int]:
        return [i for i, q in enumerate(self.questions) if not self._is_answered(q)]

    def _refresh_map(self) -> None:
        self.question_map.refresh([self._is_answered(q) for q in self.questions], self._flagged, self._index)

    def _toggle_flag(self) -> None:
        self._flagged ^= {self._index}
        self._sync_flag()
        self._refresh_map()

    def _sync_flag(self) -> None:
        flagged = self._index in self._flagged
        self.btn_flag.setChecked(flagged)
        self.btn_flag.setText("Позначено, повернуся" if flagged else "Повернутися пізніше")

    def _pick_option(self, index: int) -> None:
        if not self._finished and index < len(self._cards):
            self._cards[index].button.click()

    def _go_to(self, index: int) -> None:
        if index != self._index:
            self._show_question(index)

    def _start_timers(self) -> None:
        limit_min = int(self.test.get("time_limit_minutes") or 0)
        self._unlimited = limit_min <= 0
        self._seconds_left = limit_min * 60 if not self._unlimited else 0
        self._elapsed = 0
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start(1000)
        self._update_timer_label()
        self._update_debug()

    def _on_tick(self) -> None:
        if self._finished:
            return
        self._elapsed += 1
        if self._unlimited:
            self._seconds_left = self._elapsed  # Показуємо час що минув
        else:
            self._seconds_left -= 1
        # час на поточне питання
        if self._current_q_start and self.questions:
            qid = self.questions[self._index]["id"]
            self._question_seconds[qid] = self._question_seconds.get(qid, 0) + 1
        self._update_timer_label()
        if not self._unlimited and self._seconds_left in TIME_WARNINGS:
            self._show_notice(TIME_WARNINGS[self._seconds_left], "bad" if self._seconds_left <= 60 else "warn")
        if not self._unlimited and self._seconds_left <= 0:
            self._auto_finish()

    def _update_debug(self) -> None:
        if not getattr(self, "_dev_mode", False):
            return
        q = self.questions[self._index] if self.questions else {}
        self.debug_bar.setText(
            f"DEV | Q {self._index + 1}/{len(self.questions)} "
            f"| id={q.get('id', '—')} type={q.get('qtype', '—')} "
            f"| violations={self._violation_count} "
            f"| time={self._seconds_left}s "
            f"| attempt={self.attempt_id}"
        )

    def toggle_dev_mode(self) -> None:
        self._dev_mode = not self._dev_mode
        self.debug_bar.setVisible(self._dev_mode)
        if self._dev_mode:
            self._update_debug()

    def _update_timer_label(self) -> None:
        s = max(0, self._seconds_left)
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        self.timer_label.setText(f"{h}:{m:02d}:{sec:02d}" if h > 0 else f"{m:02d}:{sec:02d}")
        # Червоний тільки для лімітованого режиму
        if not self._unlimited and s <= 60:
            if not self.timer_label.property("low"):
                self.timer_label.setProperty("low", True)
                repolish(self.timer_label)

    def _show_question(self, index: int) -> None:
        if not self.questions:
            return
        # Зберегти відповідь і час попереднього. Перший показ зберігати ще нічого
        if self._current_q_start is not None:
            self._save_current_answer()
            self._persist_question_time()

        self._index = index
        q = self.questions[index]
        self._current_q_start = datetime.now(timezone.utc)

        total = len(self.questions)
        self.question_label.setText(q["text"] or "")
        kinds = {
            "single": "одна правильна відповідь",
            "multiple": "оберіть усі правильні відповіді",
            "open": "впишіть відповідь",
        }
        meta = f"Питання {index + 1} з {total}: {kinds.get(q['qtype'], '')}"
        if q.get("points"):
            meta += f". {_points_text(float(q['points']))}"
        self.meta_label.setText(meta)
        self._update_debug()

        while self.answers_layout.count():
            w = self.answers_layout.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        self._cards.clear()
        self._option_widgets.clear()
        self._button_group = None
        self._open_edit = None

        saved = self._answers.get(q["id"], "")
        if q["qtype"] == "open":
            self._open_edit = QLineEdit()
            self._open_edit.setPlaceholderText("Ваша відповідь")
            self._open_edit.setMinimumHeight(60)
            self._open_edit.setText(saved)
            self._open_edit.textChanged.connect(lambda: self._save_current_answer())
            self.answers_layout.addWidget(self._open_edit)
            self._open_edit.setFocus()
        else:
            self._add_options(q, saved)

        self._apply_font_size()
        self._sync_flag()
        self._refresh_map()
        self.page_scroll.verticalScrollBar().setValue(0)
        self.btn_prev.setEnabled(index > 0)
        self.btn_next.setText("Далі →" if index < total - 1 else "Завершити тест")

    def _add_options(self, q: dict, saved: str) -> None:
        opts = list(self.db.fetchall(
            "SELECT id, text FROM options WHERE question_id = ? ORDER BY order_index, id", (q["id"],)))
        if self.test.get("shuffle_options"):
            opts = self._shuffled_once(q["id"], opts)
        try:
            selected_ids = set(json.loads(saved or "[]"))
        except (json.JSONDecodeError, TypeError):
            selected_ids = set()

        is_single = q["qtype"] == "single"
        if is_single:
            self._button_group = QButtonGroup(self)
        for number, opt in enumerate(opts, 1):
            card = OptionCard(opt["text"], opt["id"], number, is_radio=is_single)
            card.button.setChecked(opt["id"] in selected_ids)
            if is_single:
                self._button_group.addButton(card.button)
                card.button.toggled.connect(lambda checked: self._save_current_answer() if checked else None)
            else:
                card.button.toggled.connect(lambda _checked: self._save_current_answer())
            self.answers_layout.addWidget(card)
            self._cards.append(card)
            self._option_widgets.append(card.button)

    def _shuffled_once(self, question_id: int, opts: list) -> list:
        """Перемішує варіанти один раз: після повернення до питання порядок той самий."""
        if question_id not in self._option_order:
            ids = [o["id"] for o in opts]
            random.shuffle(ids)
            self._option_order[question_id] = ids
        by_id = {o["id"]: o for o in opts}
        return [by_id[i] for i in self._option_order[question_id] if i in by_id]

    def _collect_answer(self) -> str:
        q = self.questions[self._index]
        qtype = q["qtype"]
        if qtype == "open":
            return (self._open_edit.text() if self._open_edit else "").strip()
        ids = []
        for w in self._option_widgets:
            if isinstance(w, QRadioButton) and w.isChecked():
                ids.append(w.property("option_id"))
            elif isinstance(w, QCheckBox) and w.isChecked():
                ids.append(w.property("option_id"))
        return json.dumps(ids)

    def _save_current_answer(self) -> None:
        if self._finished or not self.questions:
            return
        q = self.questions[self._index]
        selected = self._collect_answer()
        self._answers[q["id"]] = selected
        self._refresh_map()
        try:
            self._store_answer(q, selected)
        except sqlite3.Error:
            logger.exception("Не вдалося зберегти відповідь attempt=%s", self.attempt_id)
            self._set_save_state("Не збережено", failed=True)
        else:
            self._set_save_state("Збережено" if self._is_answered(q) else "")

    def _set_save_state(self, text: str, failed: bool = False) -> None:
        self.save_label.setText(text)
        self.save_label.setProperty("failed", failed)
        repolish(self.save_label)

    def _store_answer(self, q: dict, selected: str) -> None:
        existing = self.db.fetchone(
            "SELECT id FROM answers WHERE attempt_id = ? AND question_id = ?",
            (self.attempt_id, q["id"]),
        )
        if existing:
            self.db.update(
                "answers",
                {"selected": selected},
                "id = ?",
                (existing["id"],),
            )
        else:
            self.db.insert(
                "answers",
                {
                    "attempt_id": self.attempt_id,
                    "question_id": q["id"],
                    "selected": selected,
                    "is_correct": None,
                    "points_awarded": 0,
                },
            )

    def _persist_question_time(self) -> None:
        if not self.questions or self._index >= len(self.questions):
            return
        qid = self.questions[self._index]["id"]
        secs = self._question_seconds.get(qid, 0)
        existing = self.db.fetchone(
            "SELECT id FROM question_times WHERE attempt_id = ? AND question_id = ?",
            (self.attempt_id, qid),
        )
        if existing:
            self.db.update(
                "question_times",
                {"seconds": secs},
                "id = ?",
                (existing["id"],),
            )
        else:
            self.db.insert(
                "question_times",
                {
                    "attempt_id": self.attempt_id,
                    "question_id": qid,
                    "seconds": secs,
                },
            )

    def _prev(self) -> None:
        if self._index > 0 and not self._no_return:
            self._show_question(self._index - 1)

    def _next_by_key(self) -> None:
        # Стрілка гортає питання, але не завершує тест
        if self._index < len(self.questions) - 1:
            self._next()

    def _next(self) -> None:
        if self._index >= len(self.questions) - 1:
            self._confirm_finish()
            return
        if self._no_return and not self._is_answered(self.questions[self._index]) and not self._confirm_skip():
            return
        if not self._finished:
            self._show_question(self._index + 1)

    def _confirm_skip(self) -> bool:
        self._ignore_focus = True
        try:
            reply = Msg.question(
                self, "Питання без відповіді", "Повернутися до цього питання буде неможливо.",
                default=Msg.StandardButton.No, yes_text="Пропустити", no_text="Відповісти",
                primary=Msg.StandardButton.No,
            )
        finally:
            self._ignore_focus = False
        return reply == Msg.StandardButton.Yes

    def _confirm_finish(self) -> None:
        dlg = FinishConfirm(self, self._unanswered(), sorted(self._flagged), can_jump=not self._no_return)
        self._ignore_focus = True
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted
        finally:
            self._ignore_focus = False
        if self._finished:  # поки вікно було відкрите, вийшов час
            return
        if accepted:
            self._finish()
        elif dlg.target is not None:
            self._go_to(dlg.target)

    def _auto_finish(self) -> None:
        """Час вийшов: завершуємо одразу, про це скаже фінальне вікно."""
        if self._finished:
            return
        self.timed_out = True
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QDialog):
            dialog.reject()
        self._finish()

    def _start_monitors(self) -> None:
        blacklist = self.config.get("process_blacklist") or []
        self._process_monitor = ProcessMonitor(
            blacklist=blacklist,
            on_violation=self._on_blacklist_process,
            interval_sec=5,
            parent=self,
        )
        self._process_monitor.start()

        interval = int(self.config.get("screenshot_interval_sec", 45))
        self._periodic_ss = PeriodicScreenshot(
            interval_sec=interval,
            on_capture=self._periodic_screenshot,
            parent=self,
        )
        self._periodic_ss.start()

    def _stop_monitors(self) -> None:
        if hasattr(self, "_process_monitor"):
            self._process_monitor.stop()
        if hasattr(self, "_periodic_ss"):
            self._periodic_ss.stop()

    def set_violation_callback(self, cb) -> None:
        """Дозволяє зовнішній callback (наприклад, від lockdown)."""
        self._on_violation_external = cb

    def record_violation(self, vtype: str, details: str = "", silent: bool = False) -> None:
        """Записує порушення і показує попередження (без блокування)."""
        if self._finished:
            return
        self._violation_count += 1
        self._update_rec_label()
        qnum = self._index + 1 if self.questions else None
        student_id = self.student.get("id") or 0

        sid = capture_screenshot(
            self.db,
            self.attempt_id,
            quality=self.screenshot_quality,
            is_periodic=False,
        )

        vid = self.db.insert(
            "violations",
            {
                "attempt_id": self.attempt_id,
                "student_id": student_id,
                "vtype": vtype,
                "occurred_at": _utc_now_iso(),
                "question_number": qnum,
                "details": details or "",
                "screenshot_id": sid,
            },
        )
        if sid:
            self.db.update("screenshots", {"violation_id": vid}, "id = ?", (sid,))

        logger.warning(
            "Порушення #%s: %s (%s) attempt=%s",
            self._violation_count,
            vtype,
            details,
            self.attempt_id,
        )

        if self._on_violation_external:
            try:
                self._on_violation_external(vtype, details)
            except Exception:
                pass

        # Якщо діалог уже відкрито, порушення лише записується: вікна не накопичуються
        if silent or self._ignore_focus:
            return

        labels = {
            "focus_lost": "Спроба згорнути або перемкнути вікно",
            "blocked_key": f"Натиснуто заборонену комбінацію: {details}",
            "blacklist_process": f"Виявлено сторонню програму: {details}",
            "emergency_close": "Спроба аварійного закриття",
            "display_added": f"Підключено ще один екран: {details}",
        }
        text = labels.get(vtype, f"Зафіксовано порушення: {details or vtype}")
        if vtype not in SERIOUS_VIOLATIONS:
            self._show_notice(f"{text}. Порушення записано у звіт.", "bad")
            return
        self._ignore_focus = True
        try:
            Msg.warning(
                self,
                "Попередження",
                f"{text}\n\nПорушення записано в звіт.",
            )
        finally:
            self._ignore_focus = False

    def handle_blocked_key(self, combo: str) -> None:
        """Alt+F4 — спроба вийти, тому питаємо. Про решту комбінацій повідомляє смуга."""
        if self._finished:
            return
        if combo != "Alt+F4":
            self.record_violation("blocked_key", combo)
            return
        self.record_violation("blocked_key", combo, silent=True)
        if self._ignore_focus:
            return
        self._ignore_focus = True
        try:
            reply = Msg.question(
                self,
                "Вийти з тесту?",
                "Натиснуто Alt+F4. Це записано у звіт як порушення.\n\n"
                "Якщо завершити зараз, результат не зарахується, а спроба буде використана.",
                default=Msg.StandardButton.No,
                yes_text="Завершити без результату",
                no_text="Продовжити тест",
                primary=Msg.StandardButton.No,
            )
        finally:
            self._ignore_focus = False
        if reply == Msg.StandardButton.Yes:
            self._finish(zero_score=True, user_aborted=True)

    def handle_alt_f4(self) -> None:
        """Сумісність: перенаправляє на загальний обробник."""
        self.handle_blocked_key("Alt+F4")

    def _on_blacklist_process(self, process_name: str) -> None:
        self.record_violation("blacklist_process", process_name)

    def _periodic_screenshot(self) -> None:
        if self._finished:
            return
        capture_screenshot(
            self.db,
            self.attempt_id,
            quality=self.screenshot_quality,
            is_periodic=True,
        )

    def _finish(self, blocked: bool = False, zero_score: bool = False, user_aborted: bool = False) -> None:
        if self._finished:
            return
        self._finished = True
        self._tick_timer.stop()
        self._stop_monitors()
        try:
            self._store_result(zero_score, user_aborted)
        finally:
            # Навіть якщо БД недоступна, блокування екрана треба зняти
            self.on_finished()

    def _store_result(self, zero_score: bool, user_aborted: bool) -> None:
        self._save_current_answer()
        self._persist_question_time()

        # Зберегти час по всіх питаннях
        for qid, secs in self._question_seconds.items():
            existing = self.db.fetchone(
                "SELECT id FROM question_times WHERE attempt_id = ? AND question_id = ?",
                (self.attempt_id, qid),
            )
            if existing:
                self.db.update("question_times", {"seconds": secs}, "id = ?", (existing["id"],))
            else:
                self.db.insert(
                    "question_times",
                    {"attempt_id": self.attempt_id, "question_id": qid, "seconds": secs},
                )

        end_time = _utc_now_iso()
        status = "aborted" if user_aborted else "completed"
        self.db.update(
            "attempts",
            {"status": status, "end_time": end_time},
            "id = ?",
            (self.attempt_id,),
        )

        try:
            if zero_score or user_aborted:
                self.db.update(
                    "attempts",
                    {"score": 0, "percent": 0},
                    "id = ?",
                    (self.attempt_id,),
                )
            else:
                score_attempt(self.db, self.attempt_id, partial_credit=self.partial_credit)
        except Exception:
            logger.exception("Помилка підрахунку балів attempt=%s", self.attempt_id)

        # PDF-звіт (синхронно) + розсилка (асинхронно)
        report_path = None
        try:
            from core.report_builder import build_report
            report_path = build_report(self.db, self.attempt_id)
            logger.info("Звіт сформовано: %s", report_path)
        except Exception:
            logger.exception("Помилка формування звіту attempt=%s", self.attempt_id)

        # Відправка в окремому потоці (не блокує UI)
        if report_path:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(100, lambda: self._send_report_async(report_path))

    def _send_report_async(self, report_path) -> None:
        """Асинхронна відправка звіту (не блокує UI)."""
        import threading
        def _send():
            try:
                from core.report_builder import send_report_with_retry
                sent = send_report_with_retry(self.db, self.config, self.attempt_id, report_path, max_attempts=3)
                if sent:
                    logger.info("Звіт надіслано: %s", report_path)
                else:
                    logger.warning("Звіт не відправлено (буде повтор)")
            except Exception:
                logger.exception("Помилка відправки звіту")
        threading.Thread(target=_send, daemon=True).start()
