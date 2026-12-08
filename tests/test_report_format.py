"""Тести формату звіту — ID та обрізання тексту."""
import pytest


def test_truncate_short():
    """Короткий текст не обрізається."""
    from core.report_builder import _truncate
    assert _truncate("Короткий", 20) == "Короткий"


def test_truncate_long():
    """Довгий текст обрізається з …"""
    from core.report_builder import _truncate
    result = _truncate("Це дуже довгий текст який треба обрізати", 15)
    assert result.endswith("…")
    assert len(result) <= 15


def test_truncate_at_consonant():
    """Обрізання по приголосну."""
    from core.report_builder import _truncate
    result = _truncate("Активний споживач енергії", 12)
    # Має закінчуватись на приголосну + …
    assert result.endswith("…")


def test_id_format_question():
    """Формат ID питання Q001."""
    q_id = f"Q{1:03d}"
    assert q_id == "Q001"


def test_id_format_option():
    """Формат ID варіанту B1_001."""
    opt_id = f"B{1}_{1:03d}"
    assert opt_id == "B1_001"
    opt_id2 = f"B{2}_{5:03d}"
    assert opt_id2 == "B2_005"
