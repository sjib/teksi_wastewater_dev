# -----------------------------------------------------------
#
# Elevation Profile — DXF Export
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
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA
#
# ---------------------------------------------------------------------
"""Minimal ASCII DXF (R12) export for TEKSI wastewater length profiles.

This module deliberately has **no QGIS imports**: it consumes plain dicts
built by the profile widget and writes a self-contained DXF, so it can be
unit-tested with a normal Python interpreter.

Coordinate contract
-------------------
The drawing is laid out in millimetres on paper (1 DXF unit = 1 mm), i.e.
the model space is already at print size for the chosen paper. The
horizontal scale is 1:``scale``; the vertical scale is
1:(``scale`` / vertical exaggeration), exactly like a conventional sewer
length profile.

Text is encoded as cp1252. That covers Swiss/German material terms
(umlauts) and ASCII identifiers; characters outside cp1252 are written as
``?`` because DXF R12 has no reliable Unicode text encoding.
"""

import math
from datetime import date

# Paper sizes in millimetres, landscape.
PAPER_SIZES = {
    "A4": (297.0, 210.0),
    "A3": (420.0, 297.0),
    "A2": (594.0, 420.0),
}
DEFAULT_PAPER = "A3"
DEFAULT_VERTICAL_EXAGGERATION = 10.0

# Standard engineering scales. "1:N" means one paper millimetre represents
# N millimetres on the ground.
STANDARD_SCALES = (100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000)

#: The automatic scale never goes past this. A sewer length profile is
#: drawn at 1:500 / 1:1000 so manholes and their values stay apart; a
#: profile longer than one sheet at this scale becomes a long strip (the
#: frame grows with it) instead of being squeezed to 1:50000.
MAX_AUTO_SCALE = 1000

#: Layer name -> AutoCAD Color Index. Kept here so the dock/plugin can list
#: the same contract without duplicating it. Colors are chosen to stay
#: readable when the drawing is plotted on white paper.
LAYERS = {
    "TWW_GRID": 8,  # grey: frame, axes, ticks, table grid
    "TWW_PROFILE": 7,  # black/white: pipe invert, change points
    "TWW_PIPE": 5,  # blue: pipe body (invert + soffit)
    "TWW_MANHOLE": 30,  # orange: shaft walls, floor, cover
    "TWW_LABEL": 7,  # black/white: title, annotations
    "TWW_TABLE": 8,  # grey: label-strip cells (text uses TWW_LABEL)
}

_MARGIN = 10.0
_AXIS_LABEL_WIDTH = 20.0  # left gutter reserved for elevation labels
_HEADER_WIDTH = 30.0  # fixed left row-header column of the data band
_ROW_H = 6.0  # reach-band row (length, slope, DN, material)
# In a dense cluster manhole values are rotated 90°. An alpine elevation such
# as "2714.50" is ~9 mm long at 1.4 mm text height in txt.shx, so these rows
# are taller than the reach rows.
_MANHOLE_ROW_H = 11.0
_REACH_ROWS = 4
_MANHOLE_ROWS = 4
#: Strip between the reach band and the manhole band. Each station gets a
#: leader from its true x (top) to its label column (bottom), so labels of a
#: cluster can fan out and still point at the right manhole.
_LEADER_H = 4.0
_TABLE_BOTTOM = _MARGIN + 6.0  # 16 mm, clears the bottom notes
_LEADER_BOTTOM = _TABLE_BOTTOM + _MANHOLE_ROWS * _MANHOLE_ROW_H  # 60 mm: top of manhole band
_BAND_SEP = _LEADER_BOTTOM + _LEADER_H  # 64 mm: bottom of the reach band
_TABLE_TOP = _BAND_SEP + _REACH_ROWS * _ROW_H  # 88 mm
_PROFILE_GAP = 10.0
_PROFILE_TOP_GAP = 32.0
# Title and scale line live in the band between the highest gridline and the
# frame. When the chosen exaggeration does not fill the sheet, the frame
# closes on this band instead of leaving the rest of the paper blank.
_HEADER_BAND = _PROFILE_TOP_GAP - _MARGIN  # 22 mm
# Chainage labels sit under the distance axis. Manhole column lines stop
# outside this band so they do not strike through the numbers.
_CHAINAGE_TEXT_DY = 4.5
_CHAINAGE_TEXT_H = 1.8
_CHAINAGE_TEXT_PAD = 0.6
#: Minimum inner width of the drawing frame. The frame hugs the actual
#: drawing, but never shrinks so far that the title and the bottom notes
#: collide on a very short profile.
_MIN_FRAME_INNER_WIDTH = 185.0
#: Horizontal inset keeping title, date, scale and bottom notes clear of the
#: left and right vertical frame borders.
_FRAME_TEXT_PAD = 2.5
#: Adjacent manhole columns closer than this (mm) get staggered labels tied
#: back with leader lines, so rotated values never overlap. Rotated text is
#: at most _ROTATED_TEXT_H thick, which leaves >= 1 mm of daylight.
_ROTATED_TEXT_H = 1.6
_MIN_MANHOLE_GAP = 2.8
#: On a long strip the elevation labels are repeated every this many mm so
#: the far end of the drawing can still be read without the left axis.
_AXIS_REPEAT_MM = 380.0

#: Data-band row labels, top -> bottom. The reach band sits above the manhole
#: band. Slope is written "[o/oo]" because DXF R12 is ASCII (cp1252) and the
#: raw Unicode permille U+2030 would be written as "?".
_REACH_FIELDS = ["Length [m]", "Slope [o/oo]", "DN [mm]", "Material"]
_MANHOLE_FIELDS = ["Manhole ID", "Cover [m]", "Bottom [m]", "Invert [m]"]


# ----------------------------------------------------------------------
# Public data contract
# ----------------------------------------------------------------------
#
# ``data`` is a dict:
#   {
#     "path_length": float,                       # metres along the path
#     "bands": [                                  # one per reach
#       {
#         "invert": [(distance_m, level_m), ...],
#         "clear_height_mm": float | None,
#         "obj_id": str | None,
#         "width_mm": float | None,                # nominal diameter
#         "material": str | None,                  # localized value-list term
#         "material_abbr": str | None,             # tww_vl abbr_* for that term
#         "length_m": float | None,                # length_effective
#         "slope_permill": float | None,
#         "from_level": float | None,
#         "to_level": float | None,
#       }, ...
#     ],
#     "manholes": [
#       {
#         "distance": float,
#         "identifier": str | None,
#         "cover_level": float | None,
#         "bottom_level": float | None,
#         "invert_level": float | None,
#         "width_mm": float | None,
#       }, ...
#     ],
#     "change_points": [
#       {"distance": float, "level": float, ...}, ...
#     ],
#   }


def _nice_scale(needed):
    """Smallest "1-2-2.5-5" scale denominator >= *needed*, unbounded.

    Reproduces :data:`STANDARD_SCALES` for ordinary profiles but keeps going
    past 1:10000, so a very long profile still gets a scale that fits the
    sheet. The DXF lives in an infinite CAD model space and the paper frame
    is only a visual reference, so there is no reason to cap the suggestion.
    """
    if needed is None or needed <= 0:
        return STANDARD_SCALES[0]
    # floor() of log10 can be one low due to float error; the 10*base fall
    # back below makes the result exact either way.
    exponent = math.floor(math.log10(needed))
    base = 10.0**exponent
    for mantissa in (1.0, 2.0, 2.5, 5.0):
        candidate = mantissa * base
        if candidate >= needed - 1e-9:
            return int(round(candidate))
    return int(round(10.0 * base))


def suggest_scale(path_length, paper=DEFAULT_PAPER):
    """Automatic horizontal scale denominator.

    The scale that fits the sheet, but never smaller than 1:MAX_AUTO_SCALE.
    Squeezing a 9 km profile onto one A3 (1:50000, 100 m = 2 mm) makes the
    manholes and their values pile up; past 1:1000 the drawing is exported as
    a long strip instead.
    """
    return min(fit_scale(path_length, paper), MAX_AUTO_SCALE)


def fit_scale(path_length, paper=DEFAULT_PAPER):
    """Smallest "nice" scale denominator that fits *path_length* on the sheet."""
    page_w, _ = PAPER_SIZES.get(paper, PAPER_SIZES[DEFAULT_PAPER])
    usable = page_w - _MARGIN * 2 - _AXIS_LABEL_WIDTH - _HEADER_WIDTH
    if usable <= 0 or path_length is None or path_length <= 0:
        return STANDARD_SCALES[0]
    needed = float(path_length) * 1000.0 / usable
    return _nice_scale(needed)


def resolve_export_path(path, selected_filter=""):
    """Resolve output file path and format ``(resolved_path, is_pdf)``.

    Honours an explicit ``*.pdf`` filter selection even if *path* still
    carries a ``.dxf`` suffix or contains dots in the stem (e.g.
    ``profile_v1.2``), while still allowing users to type ``.pdf`` directly
    when the default ``*.dxf`` filter is active.
    """
    raw = str(path).strip()
    lower = raw.lower()
    filter_wants_pdf = "*.pdf" in str(selected_filter).lower()

    if filter_wants_pdf:
        if lower.endswith(".dxf"):
            raw = raw[:-4] + ".pdf"
        elif not lower.endswith(".pdf"):
            raw = raw + ".pdf"
        return raw, True

    if lower.endswith(".pdf"):
        return raw, True

    if not lower.endswith(".dxf"):
        raw = raw + ".dxf"
    return raw, False


def plan_profile_drawing(
    data, paper=DEFAULT_PAPER, scale=None, vertical_exaggeration=DEFAULT_VERTICAL_EXAGGERATION
):
    """
    Compute the sheet layout without writing a file.

    Used by the export dialog for the automatic scale suggestion and for
    warning when the profile does not fit, and by the writer itself.

    :returns: dict with paper/page/scale/vertical data plus ``fits_*`` flags.
    """
    paper = paper if paper in PAPER_SIZES else DEFAULT_PAPER
    page_w, page_h = PAPER_SIZES[paper]
    path_length = float(data.get("path_length") or 0.0)
    scale = int(scale or suggest_scale(path_length, paper))

    plot_left = _MARGIN + _AXIS_LABEL_WIDTH + _HEADER_WIDTH
    plot_right = page_w - _MARGIN
    plot_bottom = _TABLE_TOP + _PROFILE_GAP
    plot_top = page_h - _PROFILE_TOP_GAP
    plot_w = max(plot_right - plot_left, 1.0)
    plot_h = max(plot_top - plot_bottom, 1.0)

    min_level, max_level = _level_range(data)
    if min_level is None:
        min_level, max_level = 0.0, 1.0
    # Half a metre of air at each end keeps the extreme pipe off the frame.
    base_level = min_level - 0.5
    top_level = max_level + 0.5
    level_span = max(top_level - base_level, 1e-6)

    exaggeration = float(vertical_exaggeration or DEFAULT_VERTICAL_EXAGGERATION)
    if exaggeration <= 0:
        exaggeration = 1.0

    def x_of(distance):
        return plot_left + float(distance) * 1000.0 / scale

    content_right = _content_right(data, path_length, plot_left, x_of)
    content_span = max(content_right - plot_left, path_length * 1000.0 / scale)

    # VE = horizontal scale / vertical scale, so:
    #   max VE that still fits = plot_h * scale / (span in mm on the ground)
    fit_ve = plot_h * scale / (level_span * 1000.0)
    fits_vertical = exaggeration <= fit_ve + 1e-9
    fits_horizontal = content_span <= plot_w + 1e-9
    # Too tall: reduce the exaggeration to what fits, but never compress the
    # vertical below true scale (VE 1). A steep alpine path at 1:1000 is then
    # taller than the sheet and the frame grows, like it does horizontally.
    if fits_vertical:
        applied_ve = exaggeration
    else:
        applied_ve = max(fit_ve, min(exaggeration, 1.0))

    frame_right = max(content_right + _MARGIN, _MARGIN + _MIN_FRAME_INNER_WIDTH)
    content_top = plot_bottom + level_span * 1000.0 * applied_ve / scale
    frame_top = max(plot_bottom + _HEADER_BAND, content_top + _HEADER_BAND)

    return {
        "paper": paper,
        "page_size": (page_w, page_h),
        "scale": scale,
        "vertical_exaggeration": exaggeration,
        "applied_vertical_exaggeration": applied_ve,
        "drawing_size": (frame_right + _MARGIN, frame_top + _MARGIN),
        "fit_ve": fit_ve,
        "fits_vertical": fits_vertical,
        "fits_horizontal": fits_horizontal,
        "path_length": path_length,
        "base_level": base_level,
        "top_level": top_level,
        "plot_rect": (plot_left, plot_bottom, plot_right, plot_top),
        "table_rect": (plot_left, _TABLE_BOTTOM, plot_right, _TABLE_TOP),
    }


def render_profile_drawing(
    data,
    writer,
    paper=DEFAULT_PAPER,
    scale=None,
    vertical_exaggeration=DEFAULT_VERTICAL_EXAGGERATION,
    title=None,
    cad_unit_note=True,
):
    """
    Draw the profile onto *writer* (any object exposing ``line``,
    ``polyline`` and ``text`` in paper millimetres, bottom-left origin).

    Shared by the DXF and vector PDF exporters so both produce identical
    engineering layout, scales, data bands and fit metadata.

    :returns: dict with the applied scale/exaggeration, fit flags and
        ``drawing_size`` ``(width_mm, height_mm)``.
    """
    plan = plan_profile_drawing(data, paper, scale, vertical_exaggeration)

    scale_used = plan["scale"]
    ve_used = plan["applied_vertical_exaggeration"]
    v_scale = scale_used / ve_used
    plot_left, plot_bottom, plot_right, plot_top = plan["plot_rect"]
    base_level = plan["base_level"]
    path_length = plan["path_length"]

    def x_of(distance):
        return plot_left + float(distance) * 1000.0 / scale_used

    def y_of(level):
        return plot_bottom + (float(level) - base_level) * 1000.0 / v_scale

    content_right = _drawing_right(data, plan, x_of)
    # The frame hugs the actual drawing width (and grows past the sheet when
    # the profile overflows), so its right border never cuts through the data
    # band. A minimum inner width keeps the title / notes readable.
    frame_right = max(content_right + _MARGIN, _MARGIN + _MIN_FRAME_INNER_WIDTH)
    # Same on the vertical: the frame closes just above the highest level.
    # A small exaggeration does not keep a sheet of blank paper above the
    # line, and a VE-1 alpine profile taller than the sheet grows the frame.
    content_top = y_of(plan["top_level"])
    frame_top = max(plot_bottom + _HEADER_BAND, content_top + _HEADER_BAND)
    plan = dict(plan, plot_rect=(plot_left, plot_bottom, plot_right, max(plot_top, content_top)))

    # On a long strip the date / scale stay next to the title on the first
    # sheet width instead of ending up metres away at the far end.
    info_right = min(frame_right, plan["page_size"][0] - _MARGIN)
    _draw_frame_and_title(
        writer,
        frame_right,
        frame_top,
        scale_used,
        v_scale,
        ve_used,
        title or _default_title(),
        info_right,
    )
    _draw_axes(writer, plan, path_length, base_level, content_right, x_of, y_of)
    _draw_profile(writer, data, x_of, y_of)
    _draw_label_strip(writer, data, plan, content_right, x_of)
    _draw_notes(writer, info_right, scale_used, v_scale, ve_used, cad_unit_note=cad_unit_note)

    return {
        "paper": plan["paper"],
        "scale": scale_used,
        "vertical_scale": v_scale,
        "vertical_exaggeration": ve_used,
        "requested_vertical_exaggeration": plan["vertical_exaggeration"],
        "clamped": ve_used < plan["vertical_exaggeration"] - 1e-9,
        "fits_horizontal": plan["fits_horizontal"],
        "fits_vertical": plan["fits_vertical"],
        "drawing_size": (frame_right + _MARGIN, frame_top + _MARGIN),
    }


def export_profile_dxf(
    data,
    path,
    paper=DEFAULT_PAPER,
    scale=None,
    vertical_exaggeration=DEFAULT_VERTICAL_EXAGGERATION,
    title=None,
):
    """
    Write the profile to an AutoCAD R12 DXF file.

    :param data: dict described above.
    :param path: output ``.dxf`` path.
    :param paper: ``A4``, ``A3`` or ``A2`` (landscape).
    :param scale: horizontal denominator, or None for the automatic suggestion.
    :param vertical_exaggeration: requested vertical exaggeration. When it
        would push the profile off the sheet it is reduced to ``fit_ve`` and
        the result reports ``clamped=True`` rather than silently distorting
        the drawing.
    :returns: dict with the applied scale/exaggeration and fit flags. When
        ``fits_horizontal`` is False the frame is widened past the selected
        paper so the whole profile stays inside it. A vertical exaggeration
        that does not fill the sheet shortens the frame instead of leaving
        an empty page above the profile.
    """
    writer = DxfWriter()
    result = render_profile_drawing(
        data,
        writer,
        paper=paper,
        scale=scale,
        vertical_exaggeration=vertical_exaggeration,
        title=title,
        cad_unit_note=True,
    )
    # Extents follow the frame, with the same outer margin the left border has.
    writer.write(path, result["drawing_size"])
    result["path"] = str(path)
    return result


# ----------------------------------------------------------------------
# DXF writer
# ----------------------------------------------------------------------
class DxfWriter:
    """Tiny ASCII DXF (R12) writer with LINE / POLYLINE / TEXT support."""

    def __init__(self):
        self._entities = []
        # Layer "0" is mandatory in the DXF LAYER table for clean AutoCAD AUDIT.
        self._layers = {"0": 7, **LAYERS}

    # -- entities ------------------------------------------------------
    def line(self, layer, x1, y1, x2, y2):
        self._add_layer(layer)
        self._entity(
            [
                (0, "LINE"),
                (8, layer),
                (10, float(x1)),
                (20, float(y1)),
                (30, 0.0),
                (11, float(x2)),
                (21, float(y2)),
                (31, 0.0),
            ]
        )

    def polyline(self, layer, points, closed=False):
        """2D POLYLINE through ``[(x, y), ...]`` (R12 entity, not LWPOLYLINE)."""
        if not points or len(points) < 2:
            return
        self._add_layer(layer)
        self._entity(
            [
                (0, "POLYLINE"),
                (8, layer),
                (66, 1),
                (10, 0.0),
                (20, 0.0),
                (30, 0.0),
                (70, 1 if closed else 0),
            ]
        )
        for x, y in points:
            self._entity(
                [
                    (0, "VERTEX"),
                    (8, layer),
                    (10, float(x)),
                    (20, float(y)),
                    (30, 0.0),
                ]
            )
        self._entity([(0, "SEQEND"), (8, layer)])

    def text(self, layer, x, y, value, height=2.0, align="left", rotation=0.0):
        self._add_layer(layer)
        halign = {"left": 0, "center": 1, "right": 2}.get(align, 0)
        self._entity(
            [
                (0, "TEXT"),
                (8, layer),
                (10, float(x)),
                (20, float(y)),
                (30, 0.0),
                (40, float(height)),
                (1, _clean_text(value)),
                (50, float(rotation)),
                (7, "STANDARD"),
                (72, halign),
                (73, 2),  # middle: labels are positioned by their centre line
                (11, float(x)),
                (21, float(y)),
                (31, 0.0),
            ]
        )

    # -- file ----------------------------------------------------------
    def write(self, path, extents=None):
        page_w, page_h = extents or (0.0, 0.0)
        records = []
        records += _pairs(
            [
                (0, "SECTION"),
                (2, "HEADER"),
                (9, "$ACADVER"),
                (1, "AC1009"),
                (9, "$DWGCODEPAGE"),
                (3, "ANSI_1252"),
                (9, "$INSBASE"),
                (10, 0.0),
                (20, 0.0),
                (30, 0.0),
                (9, "$EXTMIN"),
                (10, 0.0),
                (20, 0.0),
                (30, 0.0),
                (9, "$EXTMAX"),
                (10, float(page_w)),
                (20, float(page_h)),
                (30, 0.0),
                (9, "$LIMMIN"),
                (10, 0.0),
                (20, 0.0),
                (9, "$LIMMAX"),
                (10, float(page_w)),
                (20, float(page_h)),
                (9, "$LIMCHECK"),
                (70, 0),
                (9, "$LTSCALE"),
                (40, 1.0),
                (0, "ENDSEC"),
            ]
        )
        records += _pairs([(0, "SECTION"), (2, "TABLES")])
        records += _pairs(_vport_table(page_w, page_h))
        records += _pairs(_ltype_table())
        records += _pairs(_style_table())
        records += _pairs(_layer_table(self._layers))
        records += _pairs([(0, "ENDSEC"), (0, "SECTION"), (2, "BLOCKS"), (0, "ENDSEC")])
        records += _pairs([(0, "SECTION"), (2, "ENTITIES")])
        for entity in self._entities:
            records += _pairs(entity)
        records += _pairs([(0, "ENDSEC"), (0, "EOF")])

        with open(path, "w", encoding="cp1252", errors="replace", newline="\n") as handle:
            handle.write("\n".join(records))
            handle.write("\n")

    # -- internals -----------------------------------------------------
    def _add_layer(self, name):
        self._layers.setdefault(name, 7)

    def _entity(self, pairs):
        self._entities.append(list(pairs))


def _pairs(items):
    out = []
    for code, value in items:
        out.append(str(code))
        out.append(_format_value(value))
    return out


def _format_value(value):
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


def _clean_text(value):
    text = "" if value is None else str(value)
    # DXF is line-oriented: an embedded newline would corrupt the stream.
    return text.replace("\r", " ").replace("\n", " ").strip()[:255]


def _vport_table(page_w, page_h):
    """Active model-space viewport covering the entire drawing extents.

    Without an ``*ACTIVE`` VPORT, AutoCAD / Autodesk Viewer falls back to a
    small default view and flags ``AutoCAD-ClippedView`` on wide strip plots.
    """
    width = max(float(page_w), 1.0)
    height = max(float(page_h), 1.0)
    view_height = height * 1.05
    aspect = width / height
    return [
        (0, "TABLE"),
        (2, "VPORT"),
        (70, 1),
        (0, "VPORT"),
        (2, "*ACTIVE"),
        (70, 0),
        (10, 0.0),
        (20, 0.0),
        (11, 1.0),
        (21, 1.0),
        (12, width / 2.0),
        (22, height / 2.0),
        (13, 0.0),
        (23, 0.0),
        (14, 10.0),
        (24, 10.0),
        (15, 10.0),
        (25, 10.0),
        (16, 0.0),
        (26, 0.0),
        (36, 1.0),
        (17, 0.0),
        (27, 0.0),
        (37, 0.0),
        (40, view_height),
        (41, aspect),
        (42, 50.0),
        (43, 0.0),
        (44, 0.0),
        (50, 0.0),
        (51, 0.0),
        (71, 0),
        (72, 100),
        (73, 1),
        (74, 1),
        (75, 0),
        (76, 0),
        (77, 0),
        (78, 0),
        (0, "ENDTAB"),
    ]


def _ltype_table():
    return [
        (0, "TABLE"),
        (2, "LTYPE"),
        (70, 1),
        (0, "LTYPE"),
        (2, "CONTINUOUS"),
        (70, 64),
        (3, "Solid line"),
        (72, 65),
        (73, 0),
        (40, 0.0),
        (0, "ENDTAB"),
    ]


def _style_table():
    # "txt" (txt.shx) ships with AutoCAD and every compatible CAD, so the
    # drawing does not depend on a TrueType font being installed.
    return [
        (0, "TABLE"),
        (2, "STYLE"),
        (70, 1),
        (0, "STYLE"),
        (2, "STANDARD"),
        (70, 0),
        (40, 0.0),
        (41, 1.0),
        (50, 0.0),
        (71, 0),
        (42, 2.5),
        (3, "txt"),
        (4, ""),
        (0, "ENDTAB"),
    ]


def _layer_table(layers):
    items = [(0, "TABLE"), (2, "LAYER"), (70, len(layers))]
    for name, color in layers.items():
        items += [
            (0, "LAYER"),
            (2, name),
            (70, 0),
            (62, int(color)),
            (6, "CONTINUOUS"),
        ]
    items.append((0, "ENDTAB"))
    return items


# ----------------------------------------------------------------------
# Drawing
# ----------------------------------------------------------------------
def _default_title():
    return "TEKSI wastewater - length profile"


def _content_right(data, path_length, plot_left, x_of):
    """Paper x of the actual right end of the drawn content."""
    right = x_of(path_length) if path_length > 0 else plot_left
    for band in data.get("bands") or []:
        points = _valid_points(band.get("invert"))
        if points:
            right = max(right, max(x_of(d) for d, _ in points))
    for manhole in data.get("manholes") or []:
        distance = _to_float(manhole.get("distance"))
        if distance is not None:
            right = max(right, x_of(distance))
    return max(right, plot_left)


def _drawing_right(data, plan, x_of):
    """Paper x of the actual right end of the drawn content.

    Uses the path length when available and falls back to the farthest band
    end / manhole, so the data band and the frame can stop where the drawing
    really stops instead of at the sheet edge.
    """
    return _content_right(data, plan["path_length"], plan["plot_rect"][0], x_of)


def _draw_frame_and_title(
    writer, frame_right, frame_top, scale, v_scale, ve, title, info_right=None
):
    info_right = frame_right if info_right is None else info_right
    text_left = _MARGIN + _FRAME_TEXT_PAD
    text_right = info_right - _FRAME_TEXT_PAD
    writer.polyline(
        "TWW_GRID",
        [
            (_MARGIN, _MARGIN),
            (frame_right, _MARGIN),
            (frame_right, frame_top),
            (_MARGIN, frame_top),
        ],
        closed=True,
    )
    writer.text("TWW_LABEL", text_left, frame_top - 5.0, title, height=3.2)
    writer.text(
        "TWW_LABEL",
        text_right,
        frame_top - 5.0,
        date.today().isoformat(),
        height=2.2,
        align="right",
    )
    writer.text(
        "TWW_LABEL",
        text_right,
        frame_top - 11.0,
        f"M 1:{scale}   H 1:{_format_vertical_denominator(v_scale)} "
        f"({_format_exaggeration(ve)}x)",
        height=2.2,
        align="right",
    )


def _draw_axes(writer, plan, path_length, base_level, content_right, x_of, y_of):
    plot_left, plot_bottom, _plot_right, plot_top = plan["plot_rect"]
    # Grid lines span the actual drawing, not the whole sheet, so they never
    # run out into the empty right margin.
    right = max(content_right, plot_left)

    # Horizontal axis at the lowest drawn level.
    writer.line("TWW_GRID", plot_left, plot_bottom, right, plot_bottom)

    # Elevation grid: horizontal lines only, clamped between the axis and the
    # highest drawn elevation line, so nothing reaches the top frame.
    span = max(plan["top_level"] - base_level, 1e-6)
    step = _nice_step(span, 8)
    mm_per_metre = y_of(base_level + 1.0) - y_of(base_level)
    if mm_per_metre > 0:
        # Keep at least 4 mm between level labels so 1.8 mm text cannot
        # collide on a short, highly exaggerated profile.
        step = max(step, _nice_step(4.0 / mm_per_metre, 1))
    start = math.ceil(base_level / step) * step
    # Long strip: repeat the elevation labels along the drawing.
    repeat_xs = []
    x_repeat = plot_left + _AXIS_REPEAT_MM
    while x_repeat < right - _AXIS_REPEAT_MM * 0.25:
        repeat_xs.append(x_repeat)
        x_repeat += _AXIS_REPEAT_MM
    count = 0
    drawn_levels = 0
    level = start
    while level <= plan["top_level"] + 1e-9 and count < 200:
        y = y_of(level)
        if plot_bottom - 1e-6 <= y <= plot_top + 1e-6:
            # plot_bottom already has the horizontal axis line above.
            if abs(y - plot_bottom) > 1e-6:
                writer.line("TWW_GRID", plot_left, y, right, y)
            writer.text(
                "TWW_LABEL",
                plot_left - 2.0,
                y,
                _format_number(level, 2),
                height=1.8,
                align="right",
            )
            for xr in repeat_xs:
                writer.text(
                    "TWW_GRID", xr, y + 1.2, _format_number(level, 2), height=1.4, align="left"
                )
            drawn_levels += 1
        level += step
        count += 1

    # Always provide at least the datum elevation when a flat profile at small
    # scale / low exaggeration straddles no integer multiple of *step*.
    if drawn_levels == 0:
        writer.text(
            "TWW_LABEL",
            plot_left - 2.0,
            plot_bottom,
            _format_number(base_level, 2),
            height=1.8,
            align="right",
        )
        for xr in repeat_xs:
            writer.text(
                "TWW_GRID",
                xr,
                plot_bottom + 1.2,
                _format_number(base_level, 2),
                height=1.4,
                align="left",
            )

    # Chainage: only a short 2 mm tick on the axis line (no full-height grid
    # lines), with the chainage label centred under each tick.
    if path_length > 0:
        step = _nice_step(path_length, 10)
        mm_per_metre = x_of(1.0) - x_of(0.0)
        if mm_per_metre > 0:
            # 9 mm keeps 1.8 mm chainage labels apart even on short paths.
            step = max(step, _nice_step(9.0 / mm_per_metre, 1))
        chainage_digits = 1 if step < 1.0 - 1e-9 else 0
        d = 0.0
        tick = 0
        while d <= path_length + 1e-9 and tick < 500:
            x = x_of(d)
            if plot_left - 1e-6 <= x <= right + 1e-6:
                writer.line("TWW_GRID", x, plot_bottom, x, plot_bottom - 2.0)
                writer.text(
                    "TWW_LABEL",
                    x,
                    plot_bottom - _CHAINAGE_TEXT_DY,
                    _format_number(d, chainage_digits),
                    height=_CHAINAGE_TEXT_H,
                    align="center",
                )
            d += step
            tick += 1


def _draw_profile(writer, data, x_of, y_of):
    for band in data.get("bands") or []:
        invert = _valid_points(band.get("invert"))
        if len(invert) < 2:
            continue
        invert_paper = [(x_of(d), y_of(z)) for d, z in invert]
        writer.polyline("TWW_PROFILE", invert_paper)

        clear_height = _to_float(band.get("clear_height_mm"))
        if clear_height is None or clear_height <= 0:
            continue
        soffit = [(x_of(d), y_of(z + clear_height / 1000.0)) for d, z in invert]
        # Closed outline: invert forward, soffit backward. This gives CAD
        # users an actual pipe body instead of two loose lines.
        body = invert_paper + list(reversed(soffit))
        writer.polyline("TWW_PIPE", body, closed=True)

    for _distance, manhole in _unique_manholes(data):
        _draw_manhole(writer, manhole, x_of, y_of)

    for change_point in data.get("change_points") or []:
        _draw_change_point(writer, change_point, x_of, y_of)


def _draw_manhole(writer, manhole, x_of, y_of):
    distance = _to_float(manhole.get("distance"))
    if distance is None:
        return
    x = x_of(distance)
    cover = _to_float(manhole.get("cover_level"))
    bottom = _to_float(manhole.get("bottom_level"))
    invert = _to_float(manhole.get("invert_level"))

    known = [level for level in (bottom, invert, cover) if level is not None]
    if not known:
        return
    low, high = min(known), max(known)
    if high - low < 1e-6:
        # A single known level still gets a visible mark; no fabricated shaft.
        writer.line("TWW_MANHOLE", x - 1.6, y_of(low), x + 1.6, y_of(low))
        return

    # A manhole is ~0.6-0.9 m wide, i.e. sub-millimetre at these scales, so
    # the drawn width is schematic (1.2 mm half-width), not to scale.
    half = 1.2
    writer.line("TWW_MANHOLE", x - half, y_of(low), x - half, y_of(high))
    writer.line("TWW_MANHOLE", x + half, y_of(low), x + half, y_of(high))
    if bottom is not None:
        writer.line("TWW_MANHOLE", x - half - 0.4, y_of(bottom), x + half + 0.4, y_of(bottom))
    if cover is not None and (bottom is None or abs(cover - bottom) > 1e-4):
        writer.line("TWW_MANHOLE", x - half - 0.7, y_of(cover), x + half + 0.7, y_of(cover))
    if (
        invert is not None
        and (bottom is None or abs(invert - bottom) > 1e-4)
        and (cover is None or abs(invert - cover) > 1e-4)
    ):
        writer.line("TWW_MANHOLE", x - half - 0.2, y_of(invert), x + half + 0.2, y_of(invert))


def _draw_change_point(writer, change_point, x_of, y_of):
    distance = _to_float(change_point.get("distance"))
    level = _to_float(change_point.get("level"))
    if distance is None or level is None:
        return
    x, y = x_of(distance), y_of(level)
    size = 1.0
    writer.line("TWW_PROFILE", x - size, y - size, x + size, y + size)
    writer.line("TWW_PROFILE", x - size, y + size, x + size, y - size)


def _draw_label_strip(writer, data, plan, content_right, x_of):
    plot_left, table_bottom, _plot_right, table_top = plan["table_rect"]
    # The data band ends where the drawing actually ends, not at the sheet
    # edge, so the frame border stays clear of the table.
    table_right = max(content_right, plot_left)
    plot_bottom = plan["plot_rect"][1]
    header_left = plot_left - _HEADER_WIDTH

    # Outer frame around the fixed header column and the data columns.
    writer.polyline(
        "TWW_TABLE",
        [
            (header_left, table_bottom),
            (table_right, table_bottom),
            (table_right, table_top),
            (header_left, table_top),
        ],
        closed=True,
    )
    # Vertical divider between the header column and the data columns.
    writer.line("TWW_TABLE", plot_left, table_bottom, plot_left, table_top)
    # Reach rows are _ROW_H, then the leader strip, then the manhole rows of
    # _MANHOLE_ROW_H. The outer frame supplies the top and bottom.
    y = _TABLE_TOP
    for _ in range(_REACH_ROWS):
        y -= _ROW_H
        writer.line("TWW_TABLE", header_left, y, table_right, y)
    writer.line("TWW_TABLE", header_left, _LEADER_BOTTOM, table_right, _LEADER_BOTTOM)
    for i in range(1, _MANHOLE_ROWS):
        y = _LEADER_BOTTOM - i * _MANHOLE_ROW_H
        writer.line("TWW_TABLE", header_left, y, table_right, y)

    _draw_header_column(writer, header_left, plot_left)
    _draw_reach_cells(writer, data, x_of)
    _draw_manhole_cells(writer, data, x_of, plot_left, table_right)
    _draw_manhole_dividers(writer, data, x_of, plot_bottom, plot_left, table_right)


def _draw_header_column(writer, header_left, plot_left):
    """Fixed row-header labels in the leftmost column of the data band."""
    label_h = 1.7
    for i, label in enumerate(_REACH_FIELDS):
        writer.text(
            "TWW_LABEL", header_left + 1.0, _reach_row_y(i), label, height=label_h, align="left"
        )
    for i, label in enumerate(_MANHOLE_FIELDS):
        writer.text(
            "TWW_LABEL", header_left + 1.0, _manhole_row_y(i), label, height=label_h, align="left"
        )


def _draw_reach_cells(writer, data, x_of):
    bands = []
    for band in data.get("bands") or []:
        invert = _valid_points(band.get("invert"))
        if len(invert) < 2:
            continue
        dists = [d for d, _ in invert]
        bands.append((min(dists), max(dists), band))
    bands.sort(key=lambda item: (item[0], -item[1]))

    drawn_intervals = []
    for start, end, band in bands:
        x1, x2 = x_of(start), x_of(end)
        if x2 <= x1:
            continue
        # Twin parallel pipes or tree-mode branches occupying the same station
        # interval would overprint their numbers into an unreadable smear.
        cell_w = x2 - x1
        if any(
            min(x2, px2) - max(x1, px1) > 0.5 * min(cell_w, px2 - px1)
            for px1, px2 in drawn_intervals
        ):
            continue

        length = _to_float(band.get("length_m"))
        if length is None:
            length = end - start
        dn_mm = _to_float(band.get("width_mm"))
        if dn_mm is None:
            dn_mm = _to_float(band.get("clear_height_mm"))
        # Pure values only: the unit lives in the header row label, so cells
        # carry no "L=" / "S=" / "DN " prefix and no permille character.
        values = [
            _format_number(length, 1),
            _format_number(_to_float(band.get("slope_permill")), 1),
            _format_number(dn_mm, 0),
            _short_material(band.get("material"), band.get("material_abbr")),
        ]
        height, rotation = _reach_text_layout(values, cell_w)
        # A reach shorter than its label (about 10 m at 1:10000) is left
        # blank. Drawing the number anyway covers the neighbouring cell.
        if height is None:
            continue
        drawn_intervals.append((x1, x2))
        cx = (x1 + x2) / 2.0
        for i, value in enumerate(values):
            writer.text(
                "TWW_LABEL",
                cx,
                _reach_row_y(i),
                value,
                height=height,
                align="center",
                rotation=rotation,
            )


def _draw_manhole_cells(writer, data, x_of, plot_left, plot_right):
    manholes = _unique_manholes(data)
    if not manholes:
        return

    true_xs = [x_of(distance) for distance, _ in manholes]
    # Keep rotated columns clear of the left/right vertical table borders even
    # on a single isolated end station, while staying safe when table width < 2 mm.
    inset = min(1.0, max((plot_right - plot_left) * 0.25, 0.0))
    # Fan a tight cluster out as a group to one rotated-label width per
    # station. Clamping each label on its own piles every manhole at the
    # profile start or end onto one x.
    placed_xs, _moved = _stagger_positions(
        true_xs, _MIN_MANHOLE_GAP, plot_left + inset, plot_right - inset
    )
    # Manhole cells live strictly inside [plot_left, plot_right] so horizontal
    # labels never straddle the header divider or the right table border.
    slots = _manhole_slots(placed_xs, plot_left, plot_right)

    for index, (_, manhole) in enumerate(manholes):
        true_x = true_xs[index]
        tx = placed_xs[index]
        identifier = manhole.get("identifier")
        values = [
            str(identifier).strip() if identifier else "n/a",
            _format_number(_to_float(manhole.get("cover_level")), 2),
            _format_number(_to_float(manhole.get("bottom_level")), 2),
            _format_number(_to_float(manhole.get("invert_level")), 2),
        ]
        end = index == 0 or index == len(manholes) - 1
        anchor, height, align, rotation = _manhole_label_layout(values, slots[index], end=end)
        if anchor is None:
            # Too narrow for a horizontal label: write the column rotated on
            # its (fanned-out) x, capped by actual neighbour and border gaps
            # when a huge cluster had to be compressed into a short span.
            values[0] = _clip_for_row(values[0], _MANHOLE_ROW_H)
            anchor, align, rotation = tx, "center", 90.0
            neighbor_gap = min(
                (placed_xs[index] - placed_xs[index - 1]) if index > 0 else float("inf"),
                (placed_xs[index + 1] - placed_xs[index])
                if index + 1 < len(placed_xs)
                else float("inf"),
            )
            border_gap = 2.0 * min(max(tx - plot_left, 0.0), max(plot_right - tx, 0.0))
            max_thick = min(
                _ROTATED_TEXT_H,
                max(neighbor_gap - 0.3, 0.4),
                max(border_gap - 0.2, 0.4),
            )
            height = min(
                [max_thick] + [_fit_row_text_height(v, _MANHOLE_ROW_H) for v in values]
            )
        # Leader through the strip between the bands: from the station's
        # true x on the reach band down to its label column. Skip when a
        # horizontal end label sits right on a vertical table border that
        # already spans the full table height.
        on_table_border = (
            abs(true_x - plot_left) <= 1e-6 or abs(true_x - plot_right) <= 1e-6
        )
        if rotation != 0.0 or not on_table_border:
            leader_x = tx if rotation != 0.0 else true_x
            writer.line("TWW_TABLE", true_x, _BAND_SEP, leader_x, _LEADER_BOTTOM)
        for i, value in enumerate(values):
            writer.text(
                "TWW_LABEL",
                anchor,
                _manhole_row_y(i),
                value,
                height=height,
                align=align,
                rotation=rotation,
            )


def _draw_manhole_dividers(writer, data, x_of, plot_bottom, plot_left=None, table_right=None):
    """Vertical thin lines at manholes (and non-manhole reach joints)."""
    xs = [x_of(distance) for distance, _ in _unique_manholes(data)]
    clear_top, clear_bottom = _chainage_clearance(plot_bottom)
    for x in xs:
        # Tie the profile to the reach band, but stop at the manhole rows.
        # On the left/right table borders _draw_label_strip already drew
        # table_bottom.._TABLE_TOP, so stop at _TABLE_TOP to avoid overlap.
        writer.line("TWW_TABLE", x, plot_bottom, x, clear_top)
        on_border = (
            (plot_left is not None and abs(x - plot_left) <= 1e-6)
            or (table_right is not None and abs(x - table_right) <= 1e-6)
        )
        low_y = _TABLE_TOP if on_border else _BAND_SEP
        writer.line("TWW_TABLE", x, clear_bottom, x, low_y)

    # Reaches joining at a change point (or blind node without a manhole) still
    # need a cell border inside the reach band.
    reach_joint_xs = []
    for band in data.get("bands") or []:
        invert = _valid_points(band.get("invert"))
        if len(invert) < 2:
            continue
        dists = [d for d, _ in invert]
        for bx in (x_of(min(dists)), x_of(max(dists))):
            if plot_left is not None and bx <= plot_left + 0.2:
                continue
            if table_right is not None and bx >= table_right - 0.2:
                continue
            if any(abs(bx - mx) <= 0.2 for mx in xs):
                continue
            if any(abs(bx - rx) <= 0.1 for rx in reach_joint_xs):
                continue
            reach_joint_xs.append(bx)
    for bx in sorted(reach_joint_xs):
        writer.line("TWW_TABLE", bx, _BAND_SEP, bx, _TABLE_TOP)


def _draw_notes(writer, frame_right, scale, v_scale, ve, cad_unit_note=True):
    note_y = _MARGIN + 3.0
    note_text = "Elevations and chainage in metres; slope in per mille [o/oo]."
    if cad_unit_note:
        note_text = "1 unit = 1 mm on paper.  " + note_text
    writer.text(
        "TWW_LABEL",
        _MARGIN + _FRAME_TEXT_PAD,
        note_y,
        note_text,
        height=1.6,
    )
    writer.text(
        "TWW_LABEL",
        frame_right - _FRAME_TEXT_PAD,
        note_y,
        f"M 1:{scale}   H 1:{_format_vertical_denominator(v_scale)} "
        f"(VE {_format_exaggeration(ve)}x)",
        height=1.6,
        align="right",
    )


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _level_range(data):
    levels = []
    for band in data.get("bands") or []:
        clear_height = _to_float(band.get("clear_height_mm"))
        soffit_rise = 0.0
        if clear_height is not None and clear_height > 0:
            soffit_rise = clear_height / 1000.0
        for _, level in _valid_points(band.get("invert")):
            levels.append(level)
            if soffit_rise:
                levels.append(level + soffit_rise)
        for key in ("from_level", "to_level"):
            value = _to_float(band.get(key))
            if value is not None:
                levels.append(value)
                if soffit_rise:
                    levels.append(value + soffit_rise)
    for manhole in data.get("manholes") or []:
        for key in ("cover_level", "bottom_level", "invert_level"):
            value = _to_float(manhole.get(key))
            if value is not None:
                levels.append(value)
    for change_point in data.get("change_points") or []:
        value = _to_float(change_point.get("level"))
        if value is not None:
            levels.append(value)
    if not levels:
        return None, None
    return min(levels), max(levels)


def _unique_manholes(data):
    """Return ``[(distance, manhole_dict), ...]`` sorted and deduplicated to 1 mm.

    When two structure records coincide at the same chainage, fill missing
    attributes from the duplicate so neither an identifier nor a level is lost
    to arbitrary iteration order.
    """
    by_key = {}
    for manhole in data.get("manholes") or []:
        distance = _to_float(manhole.get("distance"))
        if distance is None:
            continue
        key = round(distance, 3)
        if key not in by_key:
            by_key[key] = (distance, dict(manhole))
        else:
            _, existing = by_key[key]
            if not existing.get("identifier") and manhole.get("identifier"):
                existing["identifier"] = manhole.get("identifier")
            for field in ("cover_level", "bottom_level", "invert_level", "width_mm"):
                if (
                    _to_float(existing.get(field)) is None
                    and _to_float(manhole.get(field)) is not None
                ):
                    existing[field] = manhole.get(field)
    return sorted(by_key.values(), key=lambda item: item[0])


def _valid_points(points):
    valid = []
    for distance, level in points or []:
        distance_value = _to_float(distance)
        level_value = _to_float(level)
        if distance_value is None or level_value is None:
            continue
        if not (math.isfinite(distance_value) and math.isfinite(level_value)):
            continue
        valid.append((distance_value, level_value))
    return valid


def _to_float(value):
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _format_number(value, digits):
    if value is None:
        return "n/a"
    return f"{float(value):.{digits}f}"


def _format_vertical_denominator(v_scale):
    if v_scale is None or v_scale <= 0:
        return "n/a"
    if abs(v_scale - round(v_scale)) < 0.05:
        return str(int(round(v_scale)))
    return f"{v_scale:.1f}"


def _format_exaggeration(value):
    rounded = round(float(value), 1)
    if abs(rounded - round(rounded)) < 0.05:
        return str(int(round(rounded)))
    return f"{rounded:.1f}"


def _text_width(text, height):
    """Paper width of *text* at *height*.

    Deliberately conservative: txt.shx digits and capitals advance about one
    text height each (glyph plus spacing), and other CAD fonts substituted
    for it are rarely narrower. Under-estimating this is what made labels
    run into each other ("312.5294.1"). Narrow punctuation counts half.
    """
    width = 0.0
    for char in str(text):
        width += height * (0.5 if char in ".,:;'!|il " else 1.0)
    return width


def _reach_row_y(i):
    """Paper y of the centre of reach row *i* (0 = top row)."""
    return _TABLE_TOP - (i + 0.5) * _ROW_H


def _manhole_row_y(i):
    """Paper y of the centre of manhole row *i* (0 = top of the manhole band)."""
    return _LEADER_BOTTOM - (i + 0.5) * _MANHOLE_ROW_H


def _manhole_slots(placed, left, right):
    """Room around each station.

    Returns ``(x, centered_width, gap_left, gap_right)``. Two neighbouring
    labels share the gap between them, so a label centred on the station may
    be as wide as the narrower gap (half of it on each side). Towards the
    band edge there is no neighbour label: that side counts double, so its
    half is the whole distance. ``gap_left`` / ``gap_right`` follow the same
    convention; a one-sided label may use half of the wider one.
    """
    slots = []
    count = len(placed)
    for index, x in enumerate(placed):
        prev = left if index == 0 else placed[index - 1]
        nxt = right if index == count - 1 else placed[index + 1]
        gap_left = max(x - prev, 0.0) * (2.0 if index == 0 else 1.0)
        gap_right = max(nxt - x, 0.0) * (2.0 if index == count - 1 else 1.0)
        slots.append((x, min(gap_left, gap_right), gap_left, gap_right))
    return slots


def _horizontal_fit(values, width, preferred=1.8, minimum=1.4):
    """Height of a horizontal label that fits in *width*, or None."""
    widest = max((_text_width(value, 1.0) for value in values), default=0.0)
    available = width - 0.8
    if widest <= 0.0 or available < widest * minimum:
        return None
    return max(minimum, min(preferred, available / widest))


def _manhole_label_layout(values, slot, end=False):
    """Horizontal on the station, or rotated when the column is narrow.

    An interior station never steps sideways into a neighbour's gap: in a
    cluster every station does that, and the labels land on top of each other.
    Only the first and last station may use the open reach beside the profile.
    A column that cannot hold its values horizontally is left blank. Rotated
    elevations in a tight cluster become one black block, which is worse than
    a gap. The station tick still marks the manhole.

    Returns ``(anchor_x, height, align, rotation)``, or ``(None, None, None,
    None)`` when nothing can be drawn without a collision.
    """
    x, centered, gap_left, gap_right = slot
    height = _horizontal_fit(values, centered)
    if height is not None:
        return x, height, "center", 0.0
    if end:
        pad = 0.6
        if gap_right >= gap_left:
            height = _horizontal_fit(values, gap_right * 0.5 - pad)
            if height is not None:
                return x + pad, height, "left", 0.0
        if gap_left > gap_right:
            height = _horizontal_fit(values, gap_left * 0.5 - pad)
            if height is not None:
                return x - pad, height, "right", 0.0
    return None, None, None, None


def _clip_to_width(text, available, height):
    """Shorten *text* until it fits in *available* mm at *height*."""
    text = str(text)
    if available <= 0.0 or _text_width(text, height) <= available + 1e-9:
        return text
    limit = len(text)
    while limit > 1:
        limit -= 1
        candidate = text[:limit].rstrip() + "."
        if _text_width(candidate, height) <= available + 1e-9:
            return candidate
    return text[:1]


def _clip_for_row(text, row_h, minimum=1.2):
    """Shorten *text* until a 90° label stays at least *minimum* mm tall."""
    text = str(text)
    if _fit_row_text_height(text, row_h) >= minimum - 1e-9:
        return text
    limit = len(text)
    while limit > 1:
        limit -= 1
        candidate = text[:limit].rstrip() + "."
        if _fit_row_text_height(candidate, row_h) >= minimum - 1e-9:
            return candidate
    return text[:1]


def _chainage_clearance(plot_bottom):
    """Y interval (high, low) kept free for the chainage labels under the axis."""
    center = plot_bottom - _CHAINAGE_TEXT_DY
    half = _CHAINAGE_TEXT_H / 2.0 + _CHAINAGE_TEXT_PAD
    return center + half, center - half


def _fit_row_text_height(text, row_h, preferred=1.8, padding=1.0):
    """Largest height <= *preferred* whose paper width fits in *row_h*.

    For 90°-rotated labels the text width runs along the row.
    """
    width_at_1 = _text_width(text, 1.0)
    available = row_h - padding
    if width_at_1 <= 0.0 or available <= 0.0:
        return preferred
    return min(preferred, available / width_at_1)


def _reach_text_layout(values, cell_w):
    """Pick (height, rotation) so reach-cell values fit inside *cell_w*.

    Returns ``(None, None)`` when the cell is too narrow for a readable label.
    A horizontal label that does not fit is rotated; if the rotated glyph
    would still be wider than the cell, the label is omitted rather than
    drawn across the next reach.
    """
    if cell_w <= 0:
        return None, None
    widest = max((_text_width(value, 1.0) for value in values), default=0.0)
    if widest <= 0.0:
        return None, None
    preferred, minimum = 1.8, 1.2
    available = cell_w - 0.6
    if available >= widest * minimum:
        return max(minimum, min(preferred, available / widest)), 0.0
    # A rotated glyph needs daylight on both sides. Below this the label is
    # left off: a run of short reaches otherwise becomes one black block.
    if cell_w < 2.4:
        return None, None
    thickness = cell_w - 0.8
    rot_height = (_ROW_H - 0.8) / widest
    height = min(preferred, rot_height, thickness)
    if height < 1.2:
        return None, None
    return height, 90.0


def _stagger_positions(xs, min_gap=_MIN_MANHOLE_GAP, left=None, right=None):
    """Re-space clusters of closer-than-*min_gap* x's evenly around their centroid.

    ``xs`` must be sorted. Returns ``(placed, moved)``. ``moved[i]`` is True
    when ``placed[i]`` was shifted away from ``xs[i]`` so the caller can draw
    a leader line tying the label back to its true column. Isolated interior
    x's are left untouched.

    When *left* and *right* are given, every position (including isolated end
    stations) is kept within ``[left, right]`` and any cluster that hangs past
    either end is translated as a whole. A cluster wider than that span is
    packed across it.
    """
    n = len(xs)
    if n == 0:
        return [], []
    if left is not None and right is not None:
        if left > right:
            mid = (left + right) / 2.0
            left = right = mid
        seeded = [min(max(float(x), left), right) for x in xs]
    else:
        seeded = [float(x) for x in xs]
    placed = list(seeded)
    moved = [False] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and seeded[j + 1] - seeded[j] < min_gap:
            j += 1
        if j > i:
            count = j - i + 1
            center = sum(seeded[i : j + 1]) / count
            first = center - (count - 1) * min_gap / 2.0
            for k in range(count):
                placed[i + k] = first + k * min_gap
            if left is not None and right is not None:
                _fit_cluster(placed, i, j, left, right)
        i = j + 1
    for k in range(n):
        if abs(placed[k] - float(xs[k])) > 1e-6:
            moved[k] = True
    return placed, moved


def _fit_cluster(placed, i, j, left, right):
    """Keep placed[i:j] inside [left, right] without collapsing the cluster."""
    lo = min(placed[i : j + 1])
    hi = max(placed[i : j + 1])
    span = right - left
    if span <= 0:
        return
    width = hi - lo
    if width <= span + 1e-9:
        shift = 0.0
        if lo < left:
            shift = left - lo
        elif hi > right:
            shift = right - hi
        if shift:
            for k in range(i, j + 1):
                placed[k] += shift
        return
    count = j - i + 1
    if count == 1:
        placed[i] = min(max(placed[i], left), right)
        return
    gap = span / (count - 1)
    for k in range(count):
        placed[i + k] = left + k * gap


#: English ``value_en`` codes, used when the export data has no
#: ``material_abbr``. The drawing prefers the ``abbr_*`` column of
#: ``tww_vl.reach_material`` (NB, HPE, PVC, …) passed in by the profile widget.
_MATERIAL_SHORT = {
    "asbestos_cement": "AC",
    "bricks": "bricks",
    "cast_ductile_iron": "ductile iron",
    "cast_gray_iron": "cast iron",
    "cement": "cement",
    "clay": "clay",
    "concrete_insitu": "in-situ concrete",
    "concrete_normal": "concrete",
    "concrete_presspipe": "concrete PP",
    "concrete_special": "special concrete",
    "concrete_unknown": "concrete",
    "fiber_cement": "fiber cement",
    "other": "other",
    "plastic_epoxy_resin": "epoxy",
    "plastic_highdensity_polyethylene": "HDPE",
    "plastic_polyester_gup": "GUP",
    "plastic_polyethylene": "PE",
    "plastic_polypropylene": "PP",
    "plastic_pvc": "PVC",
    "plastic_unknown": "plastic",
    "steel": "steel",
    "steel_stainless": "stainless steel",
    "stoneware": "stoneware",
    "unknown": "unknown",
}


def _short_material(value, abbr=None):
    if abbr is not None and str(abbr).strip():
        return str(abbr).strip()
    if not value:
        return "n/a"
    text = str(value).strip()
    short = _MATERIAL_SHORT.get(text.lower())
    if short is not None:
        return short
    return text.replace("_", " ").replace(".", " ")


def _nice_step(span, target):
    if span is None or span <= 0:
        return 1.0
    raw = float(span) / max(target, 1)
    for candidate in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if candidate >= raw:
            return float(candidate)
    return 1000.0
