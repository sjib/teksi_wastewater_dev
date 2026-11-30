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

#: Layer name -> AutoCAD Color Index. Kept here so the dock/plugin can list
#: the same contract without duplicating it.
LAYERS = {
    "TWW_GRID": 8,  # grey: frame, axes, ticks, table grid
    "TWW_PROFILE": 7,  # black/white: pipe invert line
    "TWW_PIPE": 4,  # cyan: pipe body (invert + soffit)
    "TWW_MANHOLE": 2,  # yellow: shaft walls, floor, cover
    "TWW_LABEL": 7,  # black/white: title, annotations
    "TWW_TABLE": 8,  # grey: label-strip cells (text uses TWW_LABEL)
}

_MARGIN = 10.0
_AXIS_LABEL_WIDTH = 20.0  # left gutter reserved for elevation labels
_HEADER_WIDTH = 30.0  # fixed left row-header column of the data band
_ROW_H = 5.0  # height of one data-band row
_REACH_ROWS = 4
_MANHOLE_ROWS = 4
_TABLE_BOTTOM = _MARGIN + 6.0  # 16 mm, clears the bottom notes
_TABLE_TOP = _TABLE_BOTTOM + (_REACH_ROWS + _MANHOLE_ROWS) * _ROW_H  # 56 mm
_BAND_SEP = _TABLE_TOP - _REACH_ROWS * _ROW_H  # 36 mm: reach / manhole boundary
_PROFILE_GAP = 10.0
_PROFILE_TOP_GAP = 32.0
#: Minimum inner width of the drawing frame. The frame hugs the actual
#: drawing, but never shrinks so far that the title and the bottom notes
#: collide on a very short profile.
_MIN_FRAME_INNER_WIDTH = 160.0
#: Adjacent manhole columns closer than this (mm) get staggered labels tied
#: back with leader lines, so rotated values never overlap.
_MIN_MANHOLE_GAP = 3.5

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
#         "material": str | None,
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
    """Smallest scale denominator that fits *path_length* into the paper width.

    Not capped at 1:10000: the automatic suggestion always fits the sheet,
    even for very long profiles (the "too long for one sheet" case therefore
    only arises for a manual/custom scale the user picked themselves).
    """
    page_w, _ = PAPER_SIZES.get(paper, PAPER_SIZES[DEFAULT_PAPER])
    usable = page_w - _MARGIN * 2 - _AXIS_LABEL_WIDTH - _HEADER_WIDTH
    if usable <= 0 or path_length is None or path_length <= 0:
        return STANDARD_SCALES[0]
    needed = float(path_length) * 1000.0 / usable
    return _nice_scale(needed)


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

    # VE = horizontal scale / vertical scale, so:
    #   max VE that still fits = plot_h * scale / (span in mm on the ground)
    fit_ve = plot_h * scale / (level_span * 1000.0)
    fits_vertical = exaggeration <= fit_ve + 1e-9
    fits_horizontal = path_length * 1000.0 / scale <= plot_w + 1e-9

    return {
        "paper": paper,
        "page_size": (page_w, page_h),
        "scale": scale,
        "vertical_exaggeration": exaggeration,
        "fit_ve": fit_ve,
        "fits_vertical": fits_vertical,
        "fits_horizontal": fits_horizontal,
        "path_length": path_length,
        "base_level": base_level,
        "top_level": top_level,
        "plot_rect": (plot_left, plot_bottom, plot_right, plot_top),
        "table_rect": (plot_left, _TABLE_BOTTOM, plot_right, _TABLE_TOP),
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
        ``fits_horizontal`` is False the profile is drawn beyond the sheet
        frame — CAD model space is not clipped, so the file is still written
        and the caller can warn the user instead of blocking the export.
    """
    plan = plan_profile_drawing(data, paper, scale, vertical_exaggeration)

    scale_used = plan["scale"]
    ve_used = min(plan["vertical_exaggeration"], max(plan["fit_ve"], 0.1))
    v_scale = scale_used / ve_used
    page_w, page_h = plan["page_size"]
    plot_left, plot_bottom, plot_right, plot_top = plan["plot_rect"]
    base_level = plan["base_level"]
    path_length = plan["path_length"]

    writer = DxfWriter()

    def x_of(distance):
        return plot_left + float(distance) * 1000.0 / scale_used

    def y_of(level):
        return plot_bottom + (float(level) - base_level) * 1000.0 / v_scale

    content_right = _drawing_right(data, plan, x_of)
    # The frame hugs the actual drawing width (and grows past the sheet when
    # the profile overflows), so its right border never cuts through the data
    # band. A minimum inner width keeps the title / notes readable.
    frame_right = max(content_right + _MARGIN, _MARGIN + _MIN_FRAME_INNER_WIDTH)

    _draw_frame_and_title(
        writer, frame_right, page_h, scale_used, v_scale, ve_used, title or _default_title()
    )
    _draw_axes(writer, plan, path_length, base_level, content_right, x_of, y_of)
    _draw_profile(writer, data, x_of, y_of)
    _draw_label_strip(writer, data, plan, content_right, x_of)
    _draw_notes(writer, frame_right, scale_used, v_scale, ve_used)

    writer.write(path, (max(page_w, frame_right), page_h))
    return {
        "path": str(path),
        "paper": plan["paper"],
        "scale": scale_used,
        "vertical_scale": v_scale,
        "vertical_exaggeration": ve_used,
        "requested_vertical_exaggeration": plan["vertical_exaggeration"],
        "clamped": ve_used < plan["vertical_exaggeration"] - 1e-9,
        "fits_horizontal": plan["fits_horizontal"],
        "fits_vertical": plan["fits_vertical"],
    }


# ----------------------------------------------------------------------
# DXF writer
# ----------------------------------------------------------------------
class DxfWriter:
    """Tiny ASCII DXF (R12) writer with LINE / POLYLINE / TEXT support."""

    def __init__(self):
        self._entities = []
        self._layers = dict(LAYERS)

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
                (9, "$LTSCALE"),
                (40, 1.0),
                (0, "ENDSEC"),
            ]
        )
        records += _pairs([(0, "SECTION"), (2, "TABLES")])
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


def _drawing_right(data, plan, x_of):
    """Paper x of the actual right end of the drawn content.

    Uses the path length when available and falls back to the farthest band
    end / manhole, so the data band and the frame can stop where the drawing
    really stops instead of at the sheet edge.
    """
    plot_left = plan["plot_rect"][0]
    path_length = plan["path_length"]
    right = x_of(path_length) if path_length > 0 else plot_left
    for band in data.get("bands") or []:
        points = _valid_points(band.get("invert"))
        if points:
            right = max(right, x_of(points[-1][0]))
    for manhole in data.get("manholes") or []:
        distance = _to_float(manhole.get("distance"))
        if distance is not None:
            right = max(right, x_of(distance))
    return max(right, plot_left)


def _draw_frame_and_title(writer, frame_right, page_h, scale, v_scale, ve, title):
    writer.polyline(
        "TWW_GRID",
        [
            (_MARGIN, _MARGIN),
            (frame_right, _MARGIN),
            (frame_right, page_h - _MARGIN),
            (_MARGIN, page_h - _MARGIN),
        ],
        closed=True,
    )
    writer.text("TWW_LABEL", _MARGIN, page_h - 15.0, title, height=3.2)
    writer.text(
        "TWW_LABEL",
        frame_right,
        page_h - 15.0,
        date.today().isoformat(),
        height=2.2,
        align="right",
    )
    writer.text(
        "TWW_LABEL",
        frame_right,
        page_h - 21.0,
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
    count = 0
    level = start
    while level <= plan["top_level"] + 1e-9 and count < 200:
        y = y_of(level)
        if plot_bottom - 1e-6 <= y <= plot_top + 1e-6:
            writer.line("TWW_GRID", plot_left, y, right, y)
            writer.text(
                "TWW_LABEL",
                plot_left - 2.0,
                y,
                _format_number(level, 2),
                height=1.8,
                align="right",
            )
        level += step
        count += 1

    # Chainage: only a short 2 mm tick on the axis line (no full-height grid
    # lines), with the chainage label centred under each tick.
    if path_length > 0:
        step = _nice_step(path_length, 10)
        mm_per_metre = x_of(1.0) - x_of(0.0)
        if mm_per_metre > 0:
            # 9 mm keeps 1.8 mm chainage labels apart even on short paths.
            step = max(step, _nice_step(9.0 / mm_per_metre, 1))
        d = 0.0
        tick = 0
        while d <= path_length + 1e-9 and tick < 500:
            x = x_of(d)
            if plot_left - 1e-6 <= x <= right + 1e-6:
                writer.line("TWW_GRID", x, plot_bottom, x, plot_bottom - 2.0)
                writer.text(
                    "TWW_LABEL",
                    x,
                    plot_bottom - 4.5,
                    _format_number(d, 0),
                    height=1.8,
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

    for manhole in sorted(
        data.get("manholes") or [], key=lambda item: item.get("distance") or 0.0
    ):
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
    if cover is not None:
        writer.line("TWW_MANHOLE", x - half - 0.7, y_of(cover), x + half + 0.7, y_of(cover))
    if invert is not None:
        writer.line("TWW_MANHOLE", x - half - 0.2, y_of(invert), x + half + 0.2, y_of(invert))


def _draw_change_point(writer, change_point, x_of, y_of):
    distance = _to_float(change_point.get("distance"))
    level = _to_float(change_point.get("level"))
    if distance is None or level is None:
        return
    x, y = x_of(distance), y_of(level)
    size = 1.0
    writer.line("TWW_MANHOLE", x - size, y - size, x + size, y + size)
    writer.line("TWW_MANHOLE", x - size, y + size, x + size, y - size)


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
    # Seven internal horizontal dividers make eight 5 mm rows (4 reach + 4
    # manhole). The middle divider doubles as the reach / manhole band sep.
    for i in range(1, _REACH_ROWS + _MANHOLE_ROWS):
        y = _TABLE_TOP - i * _ROW_H
        writer.line("TWW_TABLE", header_left, y, table_right, y)

    _draw_header_column(writer, header_left, plot_left)
    _draw_reach_cells(writer, data, x_of)
    _draw_manhole_cells(writer, data, x_of, plot_left, table_right)
    _draw_manhole_dividers(writer, data, x_of, plot_bottom, table_bottom)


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
        bands.append((invert[0][0], invert[-1][0], band))
    bands.sort(key=lambda item: item[0])

    for start, end, band in bands:
        x1, x2 = x_of(start), x_of(end)
        if x2 <= x1:
            continue
        length = _to_float(band.get("length_m"))
        if length is None:
            length = end - start
        # Pure values only: the unit lives in the header row label, so cells
        # carry no "L=" / "S=" / "DN " prefix and no permille character.
        values = [
            _format_number(length, 1),
            _format_number(_to_float(band.get("slope_permill")), 1),
            _format_number(_to_float(band.get("width_mm")), 0),
            _short_material(band.get("material")),
        ]
        cell_w = max(x2 - x1, 1.0)
        height, rotation = _reach_text_layout(values, cell_w)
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
    manholes = []
    seen = set()
    for manhole in data.get("manholes") or []:
        distance = _to_float(manhole.get("distance"))
        if distance is None:
            continue
        key = round(distance, 3)
        if key in seen:
            continue
        seen.add(key)
        manholes.append((distance, manhole))
    manholes.sort(key=lambda item: item[0])
    if not manholes:
        return

    true_xs = [x_of(distance) for distance, _ in manholes]
    placed_xs, moved = _stagger_positions(true_xs, _MIN_MANHOLE_GAP)
    # Keep staggered labels inside the printable data area.
    placed_xs = [min(max(x, plot_left + 1.0), plot_right - 1.0) for x in placed_xs]

    label_h = 1.8
    leader_y = _TABLE_TOP + 2.5  # jog sits in the gap above the data band
    for index, (_, manhole) in enumerate(manholes):
        true_x = true_xs[index]
        tx = placed_xs[index]
        if moved[index] and abs(tx - true_x) > 1e-6:
            writer.polyline(
                "TWW_TABLE",
                [(true_x, _TABLE_TOP), (true_x, leader_y), (tx, leader_y), (tx, _TABLE_TOP)],
            )
        identifier = manhole.get("identifier")
        values = [
            str(identifier) if identifier else "n/a",
            _format_number(_to_float(manhole.get("cover_level")), 2),
            _format_number(_to_float(manhole.get("bottom_level")), 2),
            _format_number(_to_float(manhole.get("invert_level")), 2),
        ]
        for i, value in enumerate(values):
            writer.text(
                "TWW_LABEL",
                tx,
                _manhole_row_y(i),
                value,
                height=label_h,
                align="center",
                rotation=90.0,
            )


def _draw_manhole_dividers(writer, data, x_of, plot_bottom, table_bottom):
    """Vertical thin line at every manhole, tying the profile to its column."""
    seen = set()
    xs = []
    for manhole in data.get("manholes") or []:
        distance = _to_float(manhole.get("distance"))
        if distance is None:
            continue
        key = round(distance, 3)
        if key in seen:
            continue
        seen.add(key)
        xs.append(x_of(distance))
    for x in sorted(xs):
        writer.line("TWW_TABLE", x, plot_bottom, x, table_bottom)


def _draw_notes(writer, frame_right, scale, v_scale, ve):
    note_y = _MARGIN + 3.0
    writer.text(
        "TWW_LABEL",
        _MARGIN,
        note_y,
        "1 unit = 1 mm on paper.  Elevations and chainage in metres; "
        "slope in per mille [o/oo].",
        height=1.6,
    )
    writer.text(
        "TWW_LABEL",
        frame_right,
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
        for _, level in _valid_points(band.get("invert")):
            levels.append(level)
        for key in ("from_level", "to_level"):
            value = _to_float(band.get(key))
            if value is not None:
                levels.append(value)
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
    """Rough paper width of *text* at *height* (CJK counts as one em)."""
    width = 0.0
    for char in str(text):
        width += height if ord(char) > 127 else height * 0.62
    return width


def _reach_row_y(i):
    """Paper y of the centre of reach row *i* (0 = top row)."""
    return _TABLE_TOP - (i + 0.5) * _ROW_H


def _manhole_row_y(i):
    """Paper y of the centre of manhole row *i* (0 = top of the manhole band)."""
    return _BAND_SEP - (i + 0.5) * _ROW_H


def _reach_text_layout(values, cell_w):
    """Pick (height, rotation) so reach-cell values fit inside *cell_w*.

    Values stay horizontal and are shrunk to fit; only when even the minimum
    height would overflow the column are they rotated 90 deg, which keeps a
    short reach's labels from colliding with the neighbouring column.
    """
    padding = 1.0
    widest = max((_text_width(value, 1.0) for value in values), default=0.0)
    preferred, minimum = 1.8, 1.2
    available = cell_w - padding
    if widest <= 0.0 or available <= 0.0:
        return preferred, 0.0
    if widest * minimum <= available:
        return max(minimum, min(preferred, available / widest)), 0.0
    # Rotated text runs vertically inside its 5 mm row.
    rot_height = (_ROW_H - 1.0) / max(widest, 1e-6)
    return max(1.0, min(preferred, rot_height)), 90.0


def _stagger_positions(xs, min_gap=_MIN_MANHOLE_GAP):
    """Re-space clusters of closer-than-*min_gap* x's evenly around their centroid.

    Returns ``(placed, moved)``. ``moved[i]`` is True when ``placed[i]`` was
    shifted away from ``xs[i]`` so the caller can draw a leader line tying
    the label back to its true column. Isolated x's are left untouched.
    """
    n = len(xs)
    placed = [float(x) for x in xs]
    moved = [False] * n
    if n < 2:
        return placed, moved
    i = 0
    while i < n:
        j = i
        while j + 1 < n and xs[j + 1] - xs[j] < min_gap:
            j += 1
        if j > i:
            count = j - i + 1
            center = sum(xs[i : j + 1]) / count
            first = center - (count - 1) * min_gap / 2.0
            for k in range(count):
                new_x = first + k * min_gap
                if abs(new_x - xs[i + k]) > 1e-6:
                    moved[i + k] = True
                placed[i + k] = new_x
        i = j + 1
    return placed, moved


#: Short labels for the TEKSI ``reach_material`` value list so a long code
#: such as ``concrete_special`` never overflows its data-band cell. Unknown
#: codes (including localized German labels) fall back to replacing the
#: underscore/dot separators with spaces.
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
    "plastic_polyethylene": "PE",
    "plastic_polypropylene": "PP",
    "plastic_unknown": "plastic",
    "steel": "steel",
    "steel_stainless": "stainless steel",
    "stoneware": "stoneware",
    "unknown": "unknown",
}


def _short_material(value):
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
