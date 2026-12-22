# -----------------------------------------------------------
#
# Elevation Profile — Vector PDF Export
# Copyright (C) 2026  TEKSI Contributors and Peter Zhao
# -----------------------------------------------------------
#
# licensed under the terms of GNU GPL 2
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# ---------------------------------------------------------------------
"""Vector PDF export for TEKSI wastewater length profiles.

Reuses the exact engineering layout, scales and data bands computed by
``dxf_export.render_profile_drawing`` and renders the recorded primitives
through ``QPdfWriter`` + ``QPainter`` in paper millimetres.

Qt imports are deferred to ``PdfWriter.write`` so the command-recording
layer and page-size helpers can be unit-tested without QGIS/PyQt.
"""

from .dxf_export import (
    DEFAULT_PAPER,
    DEFAULT_VERTICAL_EXAGGERATION,
    PAPER_SIZES,
    render_profile_drawing,
)

#: Resolution (DPI) used when rendering onto QPdfWriter. Vector lines and
#: text stay resolution-independent in the output PDF; 300 DPI gives smooth
#: coordinate precision without excessive integer rounding.
_PDF_DPI = 300
_MM_PER_INCH = 25.4
_PT_PER_INCH = 72.0

#: Layer name -> (hex color, stroke width in mm) tuned for white paper.
LAYER_STYLES = {
    "TWW_GRID": ("#9e9e9e", 0.15),
    "TWW_TABLE": ("#8c8c8c", 0.18),
    "TWW_PROFILE": ("#222222", 0.35),
    "TWW_PIPE": ("#1d5fa7", 0.35),
    "TWW_MANHOLE": ("#d96b00", 0.30),
    "TWW_LABEL": ("#1a1a1a", 0.20),
}
_DEFAULT_STYLE = ("#1a1a1a", 0.25)

#: Font cap-height to point-size factor. DXF text ``height`` is cap height
#: in mm; multiplying by ~1.25 yields a matching sans-serif em-height that
#: stays comfortably inside the cell widths budgeted by ``dxf_export``.
_TEXT_HEIGHT_FACTOR = 1.25


def resolve_pdf_page_size(paper, drawing_size):
    """
    Compute the PDF page size ``(width_mm, height_mm)``.

    When the drawing fits inside the chosen standard sheet (A4/A3/A2
    landscape), keep that exact sheet size so printing at 100% scale yields
    the requested 1:N scale on physical paper. When the drawing overflows
    into a long strip (or tall alpine sheet), expand the page to hold the
    entire drawing without clipping.
    """
    paper_w, paper_h = PAPER_SIZES.get(paper, PAPER_SIZES[DEFAULT_PAPER])
    draw_w, draw_h = drawing_size
    return (max(float(paper_w), float(draw_w)), max(float(paper_h), float(draw_h)))


class PdfWriter:
    """Vector PDF writer implementing the same interface as ``DxfWriter``."""

    def __init__(self):
        self._commands = []

    # -- entities ------------------------------------------------------
    def line(self, layer, x1, y1, x2, y2):
        self._commands.append(("line", layer, float(x1), float(y1), float(x2), float(y2)))

    def polyline(self, layer, points, closed=False):
        if not points or len(points) < 2:
            return
        pts = [(float(x), float(y)) for x, y in points]
        self._commands.append(("polyline", layer, pts, bool(closed)))

    def text(self, layer, x, y, value, height=2.0, align="left", rotation=0.0):
        # PDF supports full Unicode, so upgrade the ASCII DXF fallback "[o/oo]".
        text = str(value).replace("\r", " ").replace("\n", " ").replace("[o/oo]", "[\u2030]")
        self._commands.append(
            ("text", layer, float(x), float(y), text, float(height), align, float(rotation))
        )

    # -- file ----------------------------------------------------------
    def write(self, path, drawing_size, page_size=None):
        """Render recorded primitives to a vector PDF at *path*."""
        from qgis.PyQt.QtCore import QMarginsF, QPointF, QSizeF, Qt
        from qgis.PyQt.QtGui import (
            QColor,
            QFont,
            QFontMetricsF,
            QPageLayout,
            QPageSize,
            QPainter,
            QPainterPath,
            QPdfWriter,
            QPen,
        )

        draw_w, draw_h = drawing_size
        page_w, page_h = page_size or drawing_size
        mm_to_px = _PDF_DPI / _MM_PER_INCH

        pdf_writer = QPdfWriter(str(path))
        pdf_writer.setResolution(_PDF_DPI)
        pdf_writer.setTitle("TEKSI wastewater — length profile")
        # Pass the explicit (width_mm, height_mm) with Portrait orientation so
        # Qt uses width and height verbatim without swapping dimensions on
        # landscape sheets or custom long strips.
        qt_page_size = QPageSize(QSizeF(page_w, page_h), QPageSize.Unit.Millimeter)
        layout = QPageLayout(
            qt_page_size,
            QPageLayout.Orientation.Portrait,
            QMarginsF(0.0, 0.0, 0.0, 0.0),
        )
        pdf_writer.setPageLayout(layout)

        painter = QPainter()
        if not painter.begin(pdf_writer):
            raise OSError(f"Could not open PDF for writing: {path}")

        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

            # Top-align the drawing on the page: y_mm = draw_h sits at y = 0,
            # so the frame's top border (draw_h - 10 mm) is always 10 mm from
            # the top edge of the sheet regardless of vertical exaggeration.
            def to_px(x_mm, y_mm):
                return (x_mm * mm_to_px, (draw_h - y_mm) * mm_to_px)

            pens = {}
            for layer_name, (hex_color, width_mm) in LAYER_STYLES.items():
                pen = QPen(QColor(hex_color))
                pen.setWidthF(width_mm * mm_to_px)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pens[layer_name] = pen
            default_pen = QPen(QColor(_DEFAULT_STYLE[0]))
            default_pen.setWidthF(_DEFAULT_STYLE[1] * mm_to_px)

            base_font = QFont("Helvetica")
            base_font.setStyleHint(QFont.StyleHint.SansSerif)

            for cmd in self._commands:
                kind = cmd[0]
                layer = cmd[1]
                pen = pens.get(layer, default_pen)

                if kind == "line":
                    _, _, x1, y1, x2, y2 = cmd
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    px1, py1 = to_px(x1, y1)
                    px2, py2 = to_px(x2, y2)
                    painter.drawLine(QPointF(px1, py1), QPointF(px2, py2))

                elif kind == "polyline":
                    _, _, pts, closed = cmd
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    qpath = QPainterPath()
                    x0, y0 = to_px(pts[0][0], pts[0][1])
                    qpath.moveTo(x0, y0)
                    for x, y in pts[1:]:
                        px, py = to_px(x, y)
                        qpath.lineTo(px, py)
                    if closed:
                        qpath.closeSubpath()
                    painter.drawPath(qpath)

                elif kind == "text":
                    _, _, x, y, text, height, align, rotation = cmd
                    font = QFont(base_font)
                    font.setPointSizeF(height * (_PT_PER_INCH / _MM_PER_INCH) * _TEXT_HEIGHT_FACTOR)
                    painter.setFont(font)
                    painter.setPen(pen.color())
                    fm = QFontMetricsF(font)
                    text_w = (
                        fm.horizontalAdvance(text)
                        if hasattr(fm, "horizontalAdvance")
                        else fm.width(text)
                    )
                    cap_h = fm.capHeight()
                    dy = cap_h / 2.0 if cap_h > 0 else (fm.ascent() - fm.descent()) / 2.0
                    if align == "center":
                        dx = -text_w / 2.0
                    elif align == "right":
                        dx = -text_w
                    else:
                        dx = 0.0

                    px, py = to_px(x, y)
                    painter.save()
                    painter.translate(px, py)
                    if rotation:
                        # DXF rotation is counter-clockwise; QPainter rotates clockwise.
                        painter.rotate(-rotation)
                    painter.drawText(QPointF(dx, dy), text)
                    painter.restore()
        finally:
            painter.end()


def export_profile_pdf(
    data,
    path,
    paper=DEFAULT_PAPER,
    scale=None,
    vertical_exaggeration=DEFAULT_VERTICAL_EXAGGERATION,
    title=None,
):
    """
    Write the profile to a vector PDF file using the same layout as DXF.

    :param data: dict matching the ``dxf_export`` data contract.
    :param path: output ``.pdf`` path.
    :param paper: ``A4``, ``A3`` or ``A2`` (landscape).
    :param scale: horizontal denominator, or None for the automatic suggestion.
    :param vertical_exaggeration: requested vertical exaggeration.
    :returns: dict with the applied scale/exaggeration, fit flags,
        ``drawing_size``, ``page_size`` and ``path``.
    """
    writer = PdfWriter()
    result = render_profile_drawing(
        data,
        writer,
        paper=paper,
        scale=scale,
        vertical_exaggeration=vertical_exaggeration,
        title=title,
        cad_unit_note=False,
    )
    page_size = resolve_pdf_page_size(result["paper"], result["drawing_size"])
    writer.write(path, result["drawing_size"], page_size=page_size)
    result["page_size"] = page_size
    result["path"] = str(path)
    return result
