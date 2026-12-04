"""Dibujo del QR de asistencia de un dictado (SVG en la página, sin archivos)."""

from __future__ import annotations

import segno


def qr_svg(texto: str) -> str:
    """SVG escalable (con viewBox): sirve igual proyectado en grande que impreso en la planilla."""
    return segno.make(texto, error="m").svg_inline(scale=1, border=2, omitsize=True, dark="#000", light="#fff")
