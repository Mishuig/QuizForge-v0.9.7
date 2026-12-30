"""Перегляд однієї спроби: порушення за часом зі знімками екрана та відповіді текстом."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPixmap, QPixmapCache
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QToolTip,
    QVBoxLayout, QWidget,
)

from core.ui_kit import icon_button
from core import ui_theme

logger = logging.getLogger(__name__)

STATUS_UA = {"waiting": "Очікує", "in_progress": "Проходить", "completed": "Завершено",
             "blocked": "Заблоковано", "aborted": "Завершено користувачем"}
VIOLATION_UA = {
    "focus_lost": "Втрата фокуса вікна",
    "blocked_key": "Заборонена комбінація клавіш",
    "blacklist_process": "Стороння програма",
    "emergency_close": "Аварійне закриття",
    "display_added": "Підключено ще один екран",
}
THUMB = (150, 84)


def parse_dt(iso):
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fmt_dt(iso) -> str:
    dt = parse_dt(iso)
    return dt.astimezone().strftime("%d.%m.%Y %H:%M") if dt else "—"


def fmt_seconds(sec) -> str:
    h, rem = divmod(max(0, int(sec or 0)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def verdict(status, percent, pass_percent) -> tuple[str, str]:
    """(текст, тон) за прохідним балом тесту. Без прохідного балу висновку немає."""
    if status == "in_progress":
        return "Ще проходить", "info"
    if status == "aborted":
        return "Не зараховано", "bad"
    if not pass_percent:
        return "Без прохідного балу", "muted"
    return ("Складено", "ok") if float(percent or 0) >= float(pass_percent) else ("Не складено", "bad")


def load_attempt(db, attempt_id: int) -> dict:
    """Усе для екрана: спроба, порушення і відповіді словами замість внутрішніх номерів."""
    attempt = dict(db.fetchone("""
        SELECT a.*, s.full_name, s.email, s.attempts_allowed, t.title, t.pass_percent, t.time_limit_minutes,
               (SELECT COUNT(*) FROM attempts x WHERE x.student_id = a.student_id AND x.id <= a.id) AS number
        FROM attempts a JOIN students s ON s.id = a.student_id JOIN tests t ON t.id = a.test_id
        WHERE a.id = ?
    """, (attempt_id,)))
    start = parse_dt(attempt["start_time"])
    end = parse_dt(attempt["end_time"])

    violations = []
    for row in db.fetchall("""
        SELECT v.*, sh.file_path FROM violations v LEFT JOIN screenshots sh ON sh.id = v.screenshot_id
        WHERE v.attempt_id = ? ORDER BY v.occurred_at, v.id
    """, (attempt_id,)):
        item = dict(row)
        at = parse_dt(item["occurred_at"])
        item["offset"] = max(0, int((at - start).total_seconds())) if at and start else 0
        item["path"] = resolve_screenshot(db, item["file_path"])
        violations.append(item)
    if end is None:
        last = violations[-1]["offset"] if violations else 0
        duration = None
        span = max(last, 1)
    else:
        duration = int((end - start).total_seconds()) if start else 0
        span = max(duration, 1)

    options: dict[int, list] = {}
    for o in db.fetchall("SELECT o.* FROM options o JOIN questions q ON q.id = o.question_id "
                         "WHERE q.test_id = ? ORDER BY o.order_index, o.id", (attempt["test_id"],)):
        options.setdefault(o["question_id"], []).append(o)

    answers = []
    rows = db.fetchall("""
        SELECT q.*, a.selected, a.points_awarded, a.is_correct, qt.seconds
        FROM questions q
        LEFT JOIN answers a ON a.question_id = q.id AND a.attempt_id = ?
        LEFT JOIN question_times qt ON qt.question_id = q.id AND qt.attempt_id = ?
        WHERE q.test_id = ? ORDER BY q.order_index, q.id
    """, (attempt_id, attempt_id, attempt["test_id"]))
    for number, q in enumerate(rows, 1):
        if q["qtype"] == "open":
            given = (q["selected"] or "").strip()
            right = "; ".join(a.strip() for a in (q["open_answers"] or "").split(";") if a.strip())
        else:
            try:
                ids = set(json.loads(q["selected"] or "[]"))
            except (ValueError, TypeError):
                ids = set()
            opts = options.get(q["id"], [])
            given = "; ".join(o["text"] for o in opts if o["id"] in ids)
            if len(ids - {o["id"] for o in opts}):
                given = "; ".join(filter(None, [given, "(варіант видалено з тесту)"]))
            right = "; ".join(o["text"] for o in opts if o["is_correct"])
        awarded = float(q["points_awarded"] or 0)
        answers.append({"number": number, "text": q["text"], "given": given, "right": right, "awarded": awarded,
                        "points": float(q["points"] or 0), "seconds": q["seconds"],
                        "ok": awarded >= float(q["points"] or 0)})
    return {"attempt": attempt, "violations": violations, "answers": answers, "duration": duration, "span": span}


def resolve_screenshot(db, file_path) -> Path | None:
    """Базу могли перенести на інший комп'ютер, тоді знімки шукаємо поруч із нею."""
    if not file_path:
        return None
    # Шлях записано на Windows, тому ім'я беремо незалежно від роздільника
    name = str(file_path).replace("\\", "/").rsplit("/", 1)[-1]
    for path in (Path(file_path), Path(db.db_path).parent / "screenshots" / name):
        if path.is_file():
            return path
    return None


class Timeline(QWidget):
    """Шкала спроби з точками порушень."""

    picked = pyqtSignal(int)

    def __init__(self, violations: list[dict], span: int) -> None:
        super().__init__()
        self._items, self._span = violations, span
        self.setFixedHeight(34)
        self.setMouseTracking(True)
        self.setAccessibleName(f"Шкала часу, порушень: {len(violations)}")
        ui_theme.bus.changed.connect(self._repaint)

    def _repaint(self, *_args) -> None:
        self.update()

    def _x(self, offset: int) -> float:
        return 10 + (self.width() - 20) * min(1.0, offset / self._span)

    def _at(self, x: float) -> int | None:
        near = min(range(len(self._items)), key=lambda i: abs(self._x(self._items[i]["offset"]) - x), default=None)
        return near if near is not None and abs(self._x(self._items[near]["offset"]) - x) <= 10 else None

    def paintEvent(self, _event) -> None:
        pal = ui_theme.PALETTES[ui_theme.current_theme()]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal["BORDER"]))
        p.drawRoundedRect(QRectF(4, 14, self.width() - 8, 6), 3, 3)
        for item in self._items:
            center = QPointF(self._x(item["offset"]), 17)
            p.setBrush(QColor(pal["SURFACE"]))
            p.drawEllipse(center, 9, 9)
            p.setBrush(QColor(pal["ERR_ACCENT"]))
            p.drawEllipse(center, 6.5, 6.5)

    def mouseMoveEvent(self, event) -> None:
        i = self._at(event.position().x())
        self.setCursor(Qt.CursorShape.PointingHandCursor if i is not None else Qt.CursorShape.ArrowCursor)
        if i is None:
            QToolTip.hideText()
        else:
            item = self._items[i]
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"{fmt_seconds(item['offset'])}: {violation_title(item)}", self)

    def mousePressEvent(self, event) -> None:
        i = self._at(event.position().x())
        if i is not None:
            self.picked.emit(i)


def violation_title(item: dict) -> str:
    title = VIOLATION_UA.get(item["vtype"], item["vtype"])
    details = (item["details"] or "").strip()
    return title if not details or details == title else f"{title}: {details}"


class Thumb(QLabel):
    """Мініатюра знімка, клік відкриває великий."""

    def __init__(self, path: Path | None) -> None:
        super().__init__("немає знімка" if path is None else "")
        self._path = path
        self.setObjectName("thumb")
        self.setFixedSize(*THUMB)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if path is None:
            return
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Відкрити знімок")
        pm = QPixmapCache.find(f"thumb:{path}")
        if pm is None:
            pm = QPixmap(str(path)).scaled(THUMB[0] - 4, THUMB[1] - 4, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)
            QPixmapCache.insert(f"thumb:{path}", pm)
        self.setPixmap(pm) if not pm.isNull() else self.setText("знімок пошкоджено")

    def mouseReleaseEvent(self, _event) -> None:
        if self._path is None:
            return
        dlg = QDialog(self.window())
        dlg.setWindowTitle(self._path.name)
        lay = QVBoxLayout(dlg)
        room = self.screen().availableGeometry().size() * 0.85
        pm = QPixmap(str(self._path))
        image = QLabel()
        if pm.width() > room.width() or pm.height() > room.height():
            pm = pm.scaled(room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        image.setPixmap(pm)
        lay.addWidget(image)
        dlg.exec()


def _label(text: str, name: str = "bodyLabel") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName(name)
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.TextFormat.PlainText)
    return lbl


def _card(title: str) -> tuple[QFrame, QVBoxLayout, QHBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(18, 16, 18, 8)
    lay.setSpacing(10)
    head = QHBoxLayout()
    head.addWidget(_label(title, "sectionLabel"), 1)
    lay.addLayout(head)
    return card, lay, head


def _scroll_list() -> tuple[QScrollArea, QVBoxLayout]:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    holder = QWidget()
    lay = QVBoxLayout(holder)
    lay.setContentsMargins(0, 0, 8, 0)
    lay.setSpacing(0)
    area.setWidget(holder)
    return area, lay


class AttemptView(QWidget):
    """Сторінка спроби всередині вкладки «Результати»."""

    back = pyqtSignal()
    open_pdf = pyqtSignal(int)
    resend = pyqtSignal(int)
    allow_retry = pyqtSignal(int)

    def __init__(self, db, attempt_id: int, parent=None) -> None:
        super().__init__(parent)
        self.data = load_attempt(db, attempt_id)
        a = self.data["attempt"]
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 16)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(10)
        btn_back = icon_button("arrow-left", "Усі результати", self.back.emit)
        head.addWidget(btn_back, alignment=Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(_label(a["full_name"], "titleLabel"))
        names.addWidget(_label(f"{a['title']}. Спроба {a['number']}, {fmt_dt(a['start_time'])}. {a['email']}",
                               "subtitleLabel"))
        head.addLayout(names, 1)
        for icon_name, text, signal in (("document-text", "Відкрити PDF", self.open_pdf),
                                        ("paper-airplane", "Надіслати звіт", self.resend),
                                        ("arrow-path-rounded-square", "Дозволити ще спробу", self.allow_retry)):
            btn = icon_button(icon_name, text, lambda s=signal: s.emit(attempt_id))
            head.addWidget(btn, alignment=Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        text, tone = verdict(a["status"], a["percent"], a["pass_percent"])
        count = len(self.data["violations"])
        limit = a["time_limit_minutes"]
        duration = self.data["duration"]
        spent = "—" if duration is None else fmt_seconds(duration) + (f" з {limit}:00" if limit else "")
        stats = QGridLayout()
        stats.setSpacing(12)
        for col, (caption, value, t) in enumerate((
            (STATUS_UA.get(a["status"], a["status"]), text, tone),
            (f"Прохідний бал {a['pass_percent']:g}%" if a["pass_percent"] else "Результат",
             f"{a['percent'] or 0:g}% ({a['score'] or 0:g} з {a['max_score'] or 0:g})", tone),
            ("Час", spent, ""),
            ("Порушення", str(count), "bad" if count else "ok"),
        )):
            card = QFrame()
            card.setObjectName("statCard")
            lay = QVBoxLayout(card)
            lay.addWidget(_label(caption, "fieldLabel"))
            v = _label(value, "statValue")
            v.setProperty("tone", t)
            lay.addWidget(v)
            stats.addWidget(card, 0, col)
        root.addLayout(stats)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        columns.addWidget(self._violations_card(), 4)
        columns.addWidget(self._answers_card(), 5)
        root.addLayout(columns, 1)

    def _violations_card(self) -> QFrame:
        items = self.data["violations"]
        card, lay, _ = _card("Порушення за часом")
        self.violation_rows: list[QFrame] = []
        if not items:
            lay.addWidget(_label("Порушень не зафіксовано.", "subtitleLabel"))
            lay.addStretch(1)
            return card
        self.timeline = Timeline(items, self.data["span"])
        lay.addWidget(self.timeline)
        ends = QHBoxLayout()
        ends.addWidget(QLabel("00:00", objectName="subtitleLabel"))
        ends.addStretch(1)
        ends.addWidget(QLabel(fmt_seconds(self.data["span"]), objectName="subtitleLabel"))
        lay.addLayout(ends)
        area, rows = _scroll_list()
        for item in items:
            row = QFrame()
            row.setObjectName("listRow")
            box = QHBoxLayout(row)
            box.setContentsMargins(0, 10, 0, 10)
            box.setSpacing(14)
            box.addWidget(Thumb(item["path"]))
            texts = QVBoxLayout()
            texts.setSpacing(4)
            where = f", питання {item['question_number']}" if item["question_number"] else ""
            texts.addWidget(_label(fmt_seconds(item["offset"]) + where, "sectionLabel"))
            texts.addWidget(_label(violation_title(item)))
            texts.addStretch(1)
            box.addLayout(texts, 1)
            rows.addWidget(row)
            self.violation_rows.append(row)
        rows.addStretch(1)
        self.timeline.picked.connect(lambda i: area.ensureWidgetVisible(self.violation_rows[i]))
        lay.addWidget(area, 1)
        return card

    def _answers_card(self) -> QFrame:
        answers = self.data["answers"]
        wrong = sum(not a["ok"] for a in answers)
        card, lay, head = _card(f"Відповіді: правильних {len(answers) - wrong} з {len(answers)}")
        self.only_wrong = QCheckBox(f"Лише помилкові: {wrong}")
        self.only_wrong.setEnabled(bool(wrong))
        head.addWidget(self.only_wrong)
        area, rows = _scroll_list()
        self.answer_rows: list[QFrame] = []
        for a in answers:
            row = QFrame()
            row.setObjectName("listRow")
            box = QHBoxLayout(row)
            box.setContentsMargins(0, 10, 0, 10)
            box.setSpacing(12)
            number = _label(f"{a['number']}.", "sectionLabel")
            number.setFixedWidth(30)
            box.addWidget(number, alignment=Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(4)
            texts.addWidget(_label(a["text"], "sectionLabel"))
            texts.addWidget(_label(f"Відповідь: {a['given'] or 'немає'}", "answerRight" if a["ok"] else "answerWrong"))
            if not a["ok"]:
                texts.addWidget(_label(f"Правильно: {a['right'] or 'не вказано в тесті'}", "answerRight"))
            box.addLayout(texts, 1)
            side = QVBoxLayout()
            for text, name in ((f"{a['awarded']:g} з {a['points']:g}", "sectionLabel"),
                               (fmt_seconds(a["seconds"]) if a["seconds"] else "", "subtitleLabel")):
                lbl = QLabel(text, objectName=name)
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
                side.addWidget(lbl)
            side.addStretch(1)
            box.addLayout(side)
            row.setProperty("ok", a["ok"])
            rows.addWidget(row)
            self.answer_rows.append(row)
        rows.addStretch(1)
        self.only_wrong.toggled.connect(
            lambda on: [row.setVisible(not on or not row.property("ok")) for row in self.answer_rows])
        lay.addWidget(area, 1)
        return card
