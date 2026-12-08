"""
Побудова PDF-звіту про спробу тесту (reportlab, кирилиця).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from core.db import Database


def _optimize_for_pdf(path: Path, max_width: int = 600) -> Path:
    """Стискає зображення для PDF. Повертає шлях до оптимізованого або оригінал."""
    try:
        from PIL import Image as PILImage
        img = PILImage.open(path)
        if img.width > max_width:
            ratio = max_width / img.width
            img = img.resize((max_width, int(img.height * ratio)), PILImage.LANCZOS)
        out = path.with_suffix(".pdf.jpg")
        img.save(out, "JPEG", quality=55, optimize=True, progressive=True)
        return out
    except Exception:
        logger.warning("Не вдалося оптимізувати %s, використовую оригінал", path)
        return path

logger = logging.getLogger(__name__)

# Кандидати шляхів до шрифту з кирилицею
_FONT_CANDIDATES = [
    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    # Windows
    "C:/Windows/Fonts/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/Arial.ttf",
    # macOS
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
]


def _find_font() -> tuple[str | None, str | None]:
    """Повертає (regular_path, bold_path)."""
    regular = None
    bold = None
    # Шукаємо поруч із пакетом (для збірки PyInstaller)
    bundled = Path(__file__).resolve().parent.parent / "fonts"
    for name, target in [("DejaVuSans.ttf", "regular"), ("DejaVuSans-Bold.ttf", "bold")]:
        p = bundled / name
        if p.is_file():
            if target == "regular":
                regular = str(p)
            else:
                bold = str(p)

    for path in _FONT_CANDIDATES:
        if os.path.isfile(path):
            lower = path.lower()
            if "bold" in lower and bold is None:
                bold = path
            elif regular is None:
                regular = path
    return regular, bold


_FONTS_REGISTERED = False
_FONT_NAME = "Helvetica"
_FONT_BOLD = "Helvetica-Bold"


def _ensure_fonts() -> None:
    global _FONTS_REGISTERED, _FONT_NAME, _FONT_BOLD
    if _FONTS_REGISTERED:
        return
    regular, bold = _find_font()
    try:
        if regular:
            pdfmetrics.registerFont(TTFont("STFont", regular))
            _FONT_NAME = "STFont"
        if bold:
            pdfmetrics.registerFont(TTFont("STFont-Bold", bold))
            _FONT_BOLD = "STFont-Bold"
        elif regular:
            _FONT_BOLD = "STFont"
    except Exception:
        logger.exception("Не вдалося зареєструвати шрифт, використовуємо Helvetica")
    _FONTS_REGISTERED = True


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local = dt.astimezone()
        return local.strftime("%d.%m.%Y %H:%M:%S")
    except Exception:
        return iso


def _truncate(text: str, max_len: int) -> str:
    """Скорочує текст до max_len, обрізаючи по останню приголосну."""
    text = (text or "").replace("\n", " ").replace("\r", "").strip()
    if len(text) <= max_len:
        return text
    # Обрізаємо і шукаємо останню приголосну
    cut = text[:max_len-3]
    consonants = "бвгґджзйклмнпрстфхцчшщbcdfghjklmnpqrstvwxyz"
    for i in range(len(cut)-1, max(0, len(cut)-10), -1):
        if cut[i].lower() in consonants:
            return cut[:i+1] + "…"
    return cut + "…"


def _fmt_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _reports_dir(db_path: Path) -> Path:
    d = db_path.parent / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_report(db: Database, attempt_id: int) -> Path:
    """
    Формує PDF-звіт для спроби і зберігає в reports/.
    Повертає шлях до файлу. Оновлює таблиці attempts/reports.
    """
    _ensure_fonts()

    attempt = db.fetchone("SELECT * FROM attempts WHERE id = ?", (attempt_id,))
    if not attempt:
        raise ValueError(f"Attempt {attempt_id} not found")
    attempt = dict(attempt)

    student = db.fetchone("SELECT * FROM students WHERE id = ?", (attempt["student_id"],))
    student = dict(student) if student else {}
    test = db.fetchone("SELECT * FROM tests WHERE id = ?", (attempt["test_id"],))
    test = dict(test) if test else {}

    questions = [
        dict(r) for r in db.fetchall(
            "SELECT * FROM questions WHERE test_id = ? ORDER BY order_index, id",
            (attempt["test_id"],),
        )
    ]
    answers = {
        r["question_id"]: dict(r)
        for r in db.fetchall(
            "SELECT * FROM answers WHERE attempt_id = ?",
            (attempt_id,),
        )
    }
    # Резолвимо option IDs → текст
    import json
    options_map = {}
    for q in questions:
        opts = db.fetchall("SELECT id, text FROM options WHERE question_id = ?", (q["id"],))
        options_map[q["id"]] = {o["id"]: o["text"] for o in opts}

    def _resolve_selected(q_id, selected_raw):
        if not selected_raw:
            return "—"
        try:
            ids = json.loads(selected_raw)
            if isinstance(ids, list):
                texts = [options_map.get(q_id, {}).get(oid, str(oid)) for oid in ids]
                return ", ".join(texts) if texts else "—"
        except (json.JSONDecodeError, TypeError):
            pass
        return selected_raw[:50]
    qtimes = {
        r["question_id"]: r["seconds"]
        for r in db.fetchall(
            "SELECT question_id, seconds FROM question_times WHERE attempt_id = ?",
            (attempt_id,),
        )
    }
    violations = db.fetchall(
        "SELECT * FROM violations WHERE attempt_id = ? ORDER BY occurred_at",
        (attempt_id,),
    )
    # Скріншоти порушень (до 10)
    v_shots = []
    for v in violations[:10]:
        if v["screenshot_id"]:
            sh = db.fetchone("SELECT * FROM screenshots WHERE id = ?", (v["screenshot_id"],))
            if sh and sh["file_path"] and Path(sh["file_path"]).is_file():
                v_shots.append((v, sh))

    # Час
    total_sec = sum(qtimes.values())
    if attempt["start_time"] and attempt["end_time"]:
        try:
            t0 = datetime.fromisoformat(attempt["start_time"])
            t1 = datetime.fromisoformat(attempt["end_time"])
            total_sec = max(total_sec, int((t1 - t0).total_seconds()))
        except Exception:
            pass

    limit_min = (test or {}).get("time_limit_minutes") or 0
    score = attempt["score"] or 0
    max_score = attempt["max_score"] or 0
    percent = attempt["percent"] or 0
    passed = attempt["passed"]
    if passed is None:
        result_text = "—"
    elif passed:
        result_text = "Склав"
    else:
        result_text = "Не склав"

    status_map = {
        "completed": "Завершено",
        "blocked": "Заблоковано",
        "in_progress": "Проходить",
        "waiting": "Очікує",
    }
    status_text = status_map.get(attempt["status"], attempt["status"])

    # ---- PDF ----
    out_dir = _reports_dir(db.db_path)
    email_safe = ((student or {}).get("email") or "unknown").replace("@", "_at_")
    filename = f"report_{attempt_id}_{email_safe}.pdf"
    out_path = out_dir / filename

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
    )

    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="STTitle",
            fontName=_FONT_BOLD,
            fontSize=16,
            alignment=TA_CENTER,
            spaceAfter=8,
        )
    )
    styles.add(
        ParagraphStyle(
            name="STHeading",
            fontName=_FONT_BOLD,
            fontSize=12,
            spaceBefore=10,
            spaceAfter=4,
        )
    )
    styles.add(
        ParagraphStyle(
            name="STBody",
            fontName=_FONT_NAME,
            fontSize=10,
            leading=14,
        )
    )
    styles.add(
        ParagraphStyle(
            name="STSmall",
            fontName=_FONT_NAME,
            fontSize=8,
            leading=10,
        )
    )

    story: list[Any] = []
    story.append(Paragraph("Звіт про проходження тесту", styles["STTitle"]))
    story.append(Spacer(1, 4 * mm))

    # Основна інформація
    info_data = [
        ["ПІБ:", (student or {}).get("full_name") or "—"],
        ["Email:", (student or {}).get("email") or "—"],
        ["Тест:", (test or {}).get("title") or "—"],
        ["Статус спроби:", status_text],
        ["Початок:", _fmt_dt(attempt["start_time"])],
        ["Кінець:", _fmt_dt(attempt["end_time"])],
        ["Витрачений час:", _fmt_duration(total_sec)],
        ["Ліміт часу:", f"{limit_min} хв" if limit_min else "—"],
        ["Бали:", f"{score:g} / {max_score:g} ({percent:g}%)"],
        ["Результат:", result_text],
        ["Порушень:", str(len(violations))],
    ]
    info_table = Table(info_data, colWidths=[45 * mm, 120 * mm])
    info_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (0, -1), _FONT_BOLD),
                ("FONTNAME", (1, 0), (1, -1), _FONT_NAME),
                ("FONTSIZE", (0, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(info_table)
    story.append(Spacer(1, 6 * mm))

    # Об'єднана таблиця: результати + час
    story.append(Paragraph("Результати по питаннях", styles["STHeading"]))
    combined_rows = [["Q_ID", "Питання", "В_ID", "Відповідь", "Рез.", "Бали", "Час"]]
    for i, q in enumerate(questions, start=1):
        ans = answers.get(q["id"])
        sec = int(qtimes.get(q["id"], 0))
        q_id = f"Q{q['id']:03d}"
        preview = _truncate(q["text"], 25)
        if not ans or not (ans.get("selected") or "").strip():
            result = "—"
            pts = "0"
            selected = "—"
            ans_id = "—"
        else:
            selected_raw = ans.get("selected") or ""
            try:
                sel_ids = json.loads(selected_raw)
                ans_id = ",".join(f"B{j+1}_{i:03d}" for j, x in enumerate(sel_ids[:3]))
            except:
                ans_id = "—"
            selected = _truncate(_resolve_selected(q["id"], selected_raw), 15)
            is_ok = ans.get("is_correct")
            pts_val = ans.get("points_awarded") or 0
            if is_ok == 1:
                result = "✓"
            elif pts_val > 0:
                result = "~"
            else:
                result = "✗"
            pts = f"{pts_val:g}"
        combined_rows.append([q_id, preview, ans_id, selected, result, pts, _fmt_duration(sec)])

    if len(combined_rows) > 1:
        ct = Table(combined_rows, colWidths=[12 * mm, 42 * mm, 20 * mm, 32 * mm, 12 * mm, 12 * mm, 18 * mm])
        ct.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, 0), _FONT_BOLD),
                    ("FONTNAME", (0, 1), (-1, -1), _FONT_NAME),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.9, 0.95, 0.95)),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (3, 1), (5, -1), "CENTER"),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                    ("LEFTPADDING", (0, 0), (-1, -1), 2),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        story.append(ct)
    story.append(Spacer(1, 4 * mm))

    # Порушення
    story.append(Paragraph("Журнал порушень", styles["STHeading"]))
    if violations:
        v_rows = [["Час", "Тип", "Питання", "Деталі"]]
        type_labels = {
            "focus_lost": "Спроба згорнути вікно",
            "blocked_key": "Заборонена комбінація",
            "emergency_close": "Аварійне закриття",
            "blacklist_process": "Сторонній додаток",
            "threshold_exceeded": "Поріг порушень",
        }
        for v in violations:
            v_rows.append(
                [
                    _fmt_dt(v["occurred_at"]),
                    type_labels.get(v["vtype"], v["vtype"]),
                    str(v["question_number"] or "—"),
                    (v["details"] or "")[:40],
                ]
            )
        vt = Table(v_rows, colWidths=[40 * mm, 40 * mm, 20 * mm, 55 * mm])
        vt.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, 0), _FONT_BOLD),
                    ("FONTNAME", (0, 1), (-1, -1), _FONT_NAME),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.Color(1, 0.9, 0.9)),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ]
            )
        )
        story.append(vt)
    else:
        story.append(Paragraph("Порушень немає.", styles["STBody"]))

    # Мініатюри скріншотів
    if v_shots:
        story.append(Paragraph("Скріншоти порушень (до 10)", styles["STHeading"]))
        for v, sh in v_shots:
            try:
                opt_path = _optimize_for_pdf(Path(sh["file_path"]))
                img = Image(str(opt_path), width=80 * mm, height=45 * mm, kind="proportional")
                story.append(img)
                story.append(
                    Paragraph(
                        f"{_fmt_dt(v['occurred_at'])} — {v['vtype']}: {v['details'] or ''}",
                        styles["STSmall"],
                    )
                )
                story.append(Spacer(1, 3 * mm))
            except Exception:
                logger.exception("Не вдалося вставити зображення %s", sh["file_path"])

    doc.build(story)
    logger.info("PDF-звіт створено: %s", out_path)

    # Запис у БД
    existing = db.fetchone("SELECT id FROM reports WHERE attempt_id = ?", (attempt_id,))
    if existing:
        db.update(
            "reports",
            {
                "file_path": str(out_path),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "sent": 0,
                "last_send_error": "",
            },
            "id = ?",
            (existing["id"],),
        )
    else:
        db.insert(
            "reports",
            {
                "attempt_id": attempt_id,
                "file_path": str(out_path),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "sent": 0,
                "last_send_error": "",
            },
        )

    db.update(
        "attempts",
        {"report_path": str(out_path), "report_sent": 0},
        "id = ?",
        (attempt_id,),
    )
    return out_path


def send_report_with_retry(
    db: Database,
    config: dict[str, Any],
    attempt_id: int,
    report_path: Path | None = None,
    max_attempts: int = 3,
    delay_sec: int = 5,
) -> bool:
    """Відправка звіту з повторними спробами."""
    import time
    for attempt in range(max_attempts):
        try:
            result = send_report(db, config, attempt_id, report_path)
            if result:
                return True
            logger.warning("Спроба %d/%d невдала для attempt=%s", attempt + 1, max_attempts, attempt_id)
        except Exception as e:
            logger.warning("Спроба %d/%d помилка: %s", attempt + 1, max_attempts, type(e).__name__)
        if attempt < max_attempts - 1:
            time.sleep(delay_sec)
    logger.error("Всі %d спроби невдалі для attempt=%s", max_attempts, attempt_id)
    return False


def send_report(
    db: Database,
    config: dict[str, Any],
    attempt_id: int,
    report_path: Path | None = None,
) -> bool:
    """
    Надсилає PDF-звіт одержувачам з config + опційно студенту.
    Повертає True при успіху.
    """
    from core.mailer import MailerError, send_email
    from email.mime.application import MIMEApplication
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formataddr
    import smtplib
    import ssl

    attempt = db.fetchone("SELECT * FROM attempts WHERE id = ?", (attempt_id,))
    if not attempt:
        return False
    attempt = dict(attempt)
    student = db.fetchone("SELECT * FROM students WHERE id = ?", (attempt["student_id"],))
    student = dict(student) if student else {}
    test = db.fetchone("SELECT * FROM tests WHERE id = ?", (attempt["test_id"],))
    test = dict(test) if test else {}

    path = Path(report_path or attempt["report_path"] or "")
    if not path.is_file():
        path = build_report(db, attempt_id)

    recipients: list[str] = list(config.get("report_recipients") or [])
    # Завжди додаємо адміна (from_address) — він має отримувати все
    smtp_cfg = config.get("smtp") or {}
    admin_email = smtp_cfg.get("from_address") or smtp_cfg.get("username") or ""
    if admin_email and admin_email not in recipients:
        recipients.append(admin_email)
        logger.info("Адмін доданий до одержувачів: %s", admin_email)
    if config.get("send_copy_to_student") and student and student["email"]:
        recipients.append(student["email"])
    # унікальні
    seen = set()
    unique = []
    for r in recipients:
        r = (r or "").strip().lower()
        if r and r not in seen:
            seen.add(r)
            unique.append(r)
    recipients = unique

    if not recipients:
        logger.warning("Немає одержувачів звіту для attempt=%s", attempt_id)
        db.update(
            "reports",
            {"last_send_error": "Немає одержувачів у config.json"},
            "attempt_id = ?",
            (attempt_id,),
        )
        return False

    org = (config.get("organization") or {}).get("name") or "SecureTest"
    name = (student or {}).get("full_name") or ""
    email = (student or {}).get("email") or ""
    title = (test or {}).get("title") or ""
    subject = f"[{org}] Звіт: {name} — {title}"
    body = (
        f"Звіт про проходження тесту.\n\n"
        f"Користувач: {name}\n"
        f"Email: {email}\n"
        f"Тест: {title}\n"
        f"Бали: {attempt['score']:g} / {attempt['max_score']:g} ({attempt['percent']:g}%)\n"
        f"Статус: {attempt['status']}\n\n"
        f"PDF у вкладенні.\n\n— {org}"
    )

    smtp_cfg = config.get("smtp") or {}
    
    # Перевірка доступності SMTP перед відправкою
    from core.mailer import check_smtp_available
    available, smtp_error = check_smtp_available(smtp_cfg, timeout=10)
    if not available:
        logger.warning("SMTP недоступний: %s", smtp_error)
        db.update("reports", {"sent": 0, "last_send_error": smtp_error}, "attempt_id = ?", (attempt_id,))
        schedule_retry(db, attempt_id, delay_minutes=5)
        return False
    
    from_addr = smtp_cfg.get("from_address") or ""
    from_name = smtp_cfg.get("from_name") or "SecureTest"

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_addr))
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(body, "plain", "utf-8"))

    with open(path, "rb") as f:
        part = MIMEApplication(f.read(), Name=path.name)
    part["Content-Disposition"] = f'attachment; filename="{path.name}"'
    msg.attach(part)

    try:
        host = smtp_cfg.get("host", "")
        port = int(smtp_cfg.get("port", 587))
        security = (smtp_cfg.get("security") or "starttls").lower()
        username = smtp_cfg.get("username") or ""
        password = smtp_cfg.get("password") or ""

        import socket
        if security == "ssl":
            context = ssl.create_default_context()
            server = smtplib.SMTP_SSL(host, port, context=context, timeout=120)
        else:
            server = smtplib.SMTP(host, port, timeout=120)
            server.ehlo()
            if security == "starttls":
                context = ssl.create_default_context()
                server.starttls(context=context)
                server.ehlo()
        if username:
            server.login(username, password)
        server.sendmail(from_addr, recipients, msg.as_string())
        server.quit()

        db.update("reports", {"sent": 1, "last_send_error": ""}, "attempt_id = ?", (attempt_id,))
        db.update("attempts", {"report_sent": 1}, "id = ?", (attempt_id,))
        logger.info("Звіт attempt=%s надіслано: %s", attempt_id, recipients)
        return True
    except socket.timeout:
        err = "Час очікування вичерпано (120с)"
        logger.error("SMTP timeout attempt=%s", attempt_id)
    except smtplib.SMTPAuthenticationError:
        err = "Помилка автентифікації SMTP"
        logger.error("SMTP auth failed attempt=%s", attempt_id)
    except smtplib.SMTPRecipientsRefused as exc:
        err = f"Одержувач відхилений: {exc}"
        logger.error("SMTP recipients refused attempt=%s: %s", attempt_id, exc)
    except smtplib.SMTPException as exc:
        err = f"SMTP помилка: {type(exc).__name__}"
        logger.error("SMTP error attempt=%s: %s", attempt_id, type(exc).__name__)
    except OSError as exc:
        err = f"Мережева помилка: {exc}"
        logger.error("Network error attempt=%s: %s", attempt_id, type(exc).__name__)
    except Exception as exc:
        err = str(exc)[:200]
        logger.error("Send failed attempt=%s: %s", attempt_id, type(exc).__name__)
    
    db.update("reports", {"sent": 0, "last_send_error": err[:500]}, "attempt_id = ?", (attempt_id,))
    db.update("attempts", {"report_sent": 0}, "id = ?", (attempt_id,))
    return False


def check_delivery_status(db: Database, attempt_id: int) -> dict:
    """Перевіряє статус доставки звіту."""
    row = db.fetchone(
        "SELECT sent, last_send_error, file_path FROM reports WHERE attempt_id = ?",
        (attempt_id,),
    )
    if not row:
        return {"status": "not_found", "error": "Звіт не знайдено"}
    if row["sent"]:
        return {"status": "delivered", "error": None}
    return {"status": "pending", "error": row["last_send_error"]}


def schedule_retry(db: Database, attempt_id: int, delay_minutes: int = 5) -> None:
    """Планує повторну відправку через N хвилин."""
    from datetime import datetime, timedelta, timezone
    retry_at = (datetime.now(timezone.utc) + timedelta(minutes=delay_minutes)).isoformat()
    db.update(
        "reports",
        {"retry_at": retry_at},
        "attempt_id = ?",
        (attempt_id,),
    )
    logger.info("Заплановано повтор для attempt=%s о %s", attempt_id, retry_at)


def process_scheduled_retries(db: Database, config: dict[str, Any]) -> int:
    """Обробляє заплановані повторні відправки. Повертає кількість успішних."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    rows = db.fetchall(
        "SELECT attempt_id, file_path FROM reports WHERE sent = 0 AND retry_at <= ?",
        (now,),
    )
    ok = 0
    for r in rows:
        path = Path(r["file_path"]) if r["file_path"] else None
        if path and path.is_file():
            if send_report_with_retry(db, config, r["attempt_id"], path, max_attempts=2):
                ok += 1
            else:
                # Плануємо ще одну спробу через 15 хвилин
                schedule_retry(db, r["attempt_id"], delay_minutes=15)
    return ok


def retry_unsent_reports(db: Database, config: dict[str, Any]) -> int:
    """Повторна відправка невідправлених звітів. Повертає кількість успішних."""
    rows = db.fetchall(
        "SELECT attempt_id, file_path FROM reports WHERE sent = 0"
    )
    ok = 0
    for r in rows:
        path = Path(r["file_path"]) if r["file_path"] else None
        if path and path.is_file():
            if send_report(db, config, r["attempt_id"], path):
                ok += 1
        else:
            # спробувати згенерувати знову
            try:
                build_report(db, r["attempt_id"])
                if send_report(db, config, r["attempt_id"]):
                    ok += 1
            except Exception:
                logger.exception("retry report attempt=%s", r["attempt_id"])
    return ok
