"""Іконки Heroicons (outline, 24 px, MIT) з assets/icons/heroicons, пофарбовані під тему.

Щоб додати нову, покладіть SVG з https://heroicons.com у ту саму папку й передайте його назву без .svg.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from core.ui_theme import ASSETS

logger = logging.getLogger(__name__)

ICON_DIR = ASSETS / "icons" / "heroicons"
SCALES = (1, 1.25, 1.5, 2, 3)  # масштаби екрана Windows, щоб контур лишався різким


def _draw(svg: str, color: str, size: int, scale: float) -> QPixmap:
    pixmap = QPixmap(round(size * scale), round(size * scale))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.replace("currentColor", color).encode())).render(painter, QRectF(pixmap.rect()))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


@lru_cache(maxsize=256)
def icon(name: str, color: str, disabled: str, size: int = 22) -> QIcon:
    result = QIcon()
    try:
        svg = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8")
    except OSError:
        logger.error("Немає іконки %s", name)
        return result
    for scale in SCALES:
        result.addPixmap(_draw(svg, color, size, scale), QIcon.Mode.Normal)
        result.addPixmap(_draw(svg, disabled, size, scale), QIcon.Mode.Disabled)
    return result
