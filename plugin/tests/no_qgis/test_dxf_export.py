"""Layout checks for the profile DXF export.

The module is loaded from its file path so this test does not import QGIS.
"""

import importlib.util
import tempfile
from pathlib import Path

try:
    import pytest

    pytestmark = pytest.mark.no_qgis
except ImportError:  # pragma: no cover - plain `python test_dxf_export.py`
    pass


def _load():
    path = (
        Path(__file__).resolve().parents[2]
        / "teksi_wastewater"
        / "gui"
        / "profile"
        / "dxf_export.py"
    )
    spec = importlib.util.spec_from_file_location("tww_dxf_export", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dxf = _load()


def _pairs(text):
    lines = text.splitlines()
    return [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]


def _entities(text):
    entities = []
    current = None
    in_entities = False
    for code, value in _pairs(text):
        if code == "2" and value == "ENTITIES":
            in_entities = True
            continue
        if not in_entities:
            continue
        if code == "0" and value == "ENDSEC":
            if current:
                entities.append(current)
            break
        if code == "0":
            if current:
                entities.append(current)
            current = {"type": value, "codes": []}
        elif current is not None:
            current["codes"].append((code, value))
    return entities


def _first(entity, code):
    for group, value in entity["codes"]:
        if group == code:
            return value
    return None


def _header_xy(text, name):
    pairs = _pairs(text)
    for index, (code, value) in enumerate(pairs):
        if code == "9" and value == name:
            x = y = None
            for code2, value2 in pairs[index + 1 :]:
                if code2 in ("9", "0"):
                    break
                if code2 == "10":
                    x = float(value2)
                elif code2 == "20":
                    y = float(value2)
            return x, y
    raise AssertionError(name)


def _layer_colors(text):
    colors = {}
    capture = False
    name = color = None
    for code, value in _pairs(text):
        if code == "0" and value == "LAYER":
            if name is not None and color is not None:
                colors[name] = color
            capture = True
            name = color = None
            continue
        if code == "0" and capture:
            if name is not None and color is not None:
                colors[name] = color
            capture = False
            continue
        if not capture:
            continue
        if code == "2":
            name = value
        elif code == "62":
            color = int(float(value))
    return colors


def _profile():
    # No cover above the pipe. Soffit is invert + 2 m and must set the vertical range.
    return {
        "path_length": 30.0,
        "bands": [
            {
                "invert": [(0.0, 400.0), (30.0, 399.5)],
                "clear_height_mm": 2000,
                "material": "Beton_Normalbeton",
                "material_abbr": "NB",
                "length_m": 30.0,
                "slope_permill": 16.7,
                "width_mm": 800,
            }
        ],
        "manholes": [
            {
                "distance": 0.0,
                "identifier": "S0",
                "cover_level": 400.2,
                "bottom_level": 399.0,
                "invert_level": 400.0,
            },
            {
                "distance": 0.3,
                "identifier": "S1",
                "cover_level": 400.2,
                "bottom_level": 398.8,
                "invert_level": 399.9,
            },
            {
                "distance": 30.0,
                "identifier": "S2",
                "cover_level": 400.1,
                "bottom_level": 398.4,
                "invert_level": 399.5,
            },
        ],
        "change_points": [{"distance": 15.0, "level": 399.7}],
    }


def test_level_range_includes_soffit():
    low, high = dxf._level_range(_profile())
    assert low == 398.4
    assert high == 402.0  # 400 + 2000 mm, above every cover


def test_material_abbr_wins_over_localized_name():
    assert dxf._short_material("Beton_Normalbeton", "NB") == "NB"
    assert dxf._short_material("plastic_PVC") == "PVC"
    assert dxf._short_material("plastic_polyester_GUP") == "GUP"
    assert dxf._short_material("Beton_Normalbeton") == "Beton Normalbeton"


def test_rotated_reach_text_stays_inside_its_row():
    height, rotation = dxf._reach_text_layout(["9.5"], 3.0)
    assert rotation == 90.0
    assert height <= 3.0
    assert dxf._text_width("9.5", height) <= dxf._ROW_H + 1e-9


def test_reach_narrower_than_its_label_is_left_blank():
    # 8 m at 1:10000 is 0.8 mm on paper: any digit drawn here covers the next cell.
    height, rotation = dxf._reach_text_layout(["8.0", "40.0", "400", "PE"], 0.8)
    assert height is None
    assert rotation is None
    # 1.5 mm is enough for a hairline but not for a separated label.
    height, rotation = dxf._reach_text_layout(["54.9"], 1.5)
    assert height is None
    assert rotation is None


def test_manhole_at_the_profile_start_uses_the_open_reach():
    values = ["S0", "2707.50", "2702.80", "2702.70"]
    # Centred room is only 6 mm. The reach to the right is 26 mm. Only an end
    # station may step into that gap.
    slot = (60.0, 6.0, 3.0, 26.0)
    anchor, _height, align, rotation = dxf._manhole_label_layout(values, slot, end=True)
    assert rotation == 0.0
    assert align == "left"
    assert anchor > 60.0
    anchor, _height, align, rotation = dxf._manhole_label_layout(values, slot, end=False)
    assert anchor is None
    assert align is None
    assert rotation is None


def test_stagger_keeps_a_cluster_at_the_origin_apart():
    placed, _moved = dxf._stagger_positions([0.0, 1.0, 2.0], 3.5, left=0.0, right=100.0)
    assert placed[0] == 0.0
    assert abs(placed[1] - placed[0] - 3.5) < 1e-9
    assert abs(placed[2] - placed[1] - 3.5) < 1e-9


def test_stagger_packs_a_cluster_wider_than_the_span_without_stacking():
    placed, _moved = dxf._stagger_positions([0.0, 0.1, 0.2, 0.3, 0.4], 3.5, left=0.0, right=5.0)
    assert len({round(value, 4) for value in placed}) == 5
    assert min(placed) >= -1e-9
    assert max(placed) <= 5.0 + 1e-9


def test_export_drawing():
    data = _profile()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "profile.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=1000, vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")

    plan = dxf.plan_profile_drawing(data, "A3", 1000, 10)
    _plot_left, plot_bottom, _plot_right, plot_top = plan["plot_rect"]
    entities = _entities(text)

    colors = _layer_colors(text)
    assert colors["TWW_PIPE"] == 5
    assert colors["TWW_MANHOLE"] == 30
    assert colors["TWW_PROFILE"] == 7

    pipe_ys = []
    change_point_lines = 0
    for entity in entities:
        layer = _first(entity, "8")
        if entity["type"] == "VERTEX" and layer == "TWW_PIPE":
            pipe_ys.append(float(_first(entity, "20")))
        if entity["type"] == "LINE" and layer == "TWW_PROFILE":
            change_point_lines += 1
    assert pipe_ys
    assert max(pipe_ys) <= plot_top + 1e-6
    assert change_point_lines >= 2

    texts = []
    rotated = []
    for entity in entities:
        if entity["type"] != "TEXT":
            continue
        value = _first(entity, "1")
        height = float(_first(entity, "40"))
        texts.append(value)
        rotation = float(_first(entity, "50") or 0)
        if abs(rotation - 90.0) > 1e-6:
            continue
        rotated.append((value, float(_first(entity, "10")), height))
        assert dxf._text_width(value, height) <= dxf._MANHOLE_ROW_H + 1e-6

    assert "NB" in texts
    assert "S2" in texts
    # S0 and S1 are 0.3 m apart: both columns are written (rotated and fanned
    # out), none is dropped.
    assert "S0" in texts
    assert "S1" in texts
    assert not any(value.startswith("Beton") for value in texts)
    assert {value for value, _x, _h in rotated} >= {"S0", "S1"}
    xs_by_value = {}
    for value, x, _h in rotated:
        xs_by_value.setdefault(value, x)
    assert abs(xs_by_value["S1"] - xs_by_value["S0"]) >= dxf._MIN_MANHOLE_GAP - 1e-6

    plot_left = plan["plot_rect"][0]
    clear_top, clear_bottom = dxf._chainage_clearance(plot_bottom)
    for entity in entities:
        if entity["type"] != "LINE" or _first(entity, "8") != "TWW_TABLE":
            continue
        x1 = float(_first(entity, "10"))
        x2 = float(_first(entity, "11"))
        if abs(x1 - x2) > 1e-6:
            continue
        y1 = float(_first(entity, "20"))
        y2 = float(_first(entity, "21"))
        low, high = sorted((y1, y2))
        assert not (low < clear_top - 1e-6 and high > clear_bottom + 1e-6)
        # Station lines stop where the manhole values start; below the reach
        # band only the leader strip is crossed. The header border at
        # plot_left is the one line that runs the full table.
        if abs(x1 - plot_left) > 0.5 and low < dxf._TABLE_TOP:
            assert low >= dxf._LEADER_BOTTOM - 1e-6


def test_wide_manhole_gap_is_written_horizontally():
    data = _profile()
    data["manholes"] = [data["manholes"][0], data["manholes"][-1]]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "wide_gap.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=1000, vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")
    rotations = {}
    for entity in _entities(text):
        if entity["type"] != "TEXT":
            continue
        value = _first(entity, "1")
        if value in ("S0", "S2", "400.20", "400.10"):
            rotations[value] = float(_first(entity, "50") or 0)
    assert rotations["400.10"] == 0.0
    assert rotations["S2"] == 0.0


def test_low_exaggeration_closes_the_frame():
    data = _profile()
    data["bands"][0]["invert"] = [(0.0, 500.0), (30.0, 250.0)]
    data["bands"][0]["clear_height_mm"] = 200
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "short.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=20000, vertical_exaggeration=2)
        text = path.read_text(encoding="cp1252")
    _ext_x, ext_y = _header_xy(text, "$EXTMAX")
    assert ext_y < dxf.PAPER_SIZES["A3"][1] - 40
    assert ext_y > dxf._TABLE_TOP


def test_long_identifier_stays_readable_when_rotated():
    long_id = "MW_MANHOLE_INTERLIS_IDENTIFIER_123456"
    clipped = dxf._clip_for_row(long_id, dxf._MANHOLE_ROW_H)
    assert len(clipped) < len(long_id)
    assert dxf._fit_row_text_height(clipped, dxf._MANHOLE_ROW_H) >= 1.2 - 1e-9


def test_wide_profile_grows_the_frame_past_the_paper():
    data = _profile()
    data["path_length"] = 800.0
    data["bands"][0]["invert"] = [(0.0, 400.0), (800.0, 390.0)]
    data["manholes"][-1]["distance"] = 800.0
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "wide.dxf"
        result = dxf.export_profile_dxf(data, path, paper="A4", scale=100, vertical_exaggeration=5)
        text = path.read_text(encoding="cp1252")
    assert result["fits_horizontal"] is False
    ext_x, _ext_y = _header_xy(text, "$EXTMAX")
    assert ext_x > dxf.PAPER_SIZES["A4"][0]


def _cluster_profile():
    """9 km alpine path with seven manholes inside 650 m (the reported case).

    6144.3 / 6438.4 are ~6 mm apart at 1:50000: wide enough for horizontal
    labels only if each label stays within its half of the gap.
    """
    stations = [0.0, 1803.3, 3443.4, 5200.7, 5350.0, 5480.0, 5600.0, 5700.0, 5850.0]
    stations += [6144.3, 6438.4, 7669.7, 8944.2]
    levels = [3176.5, 2951.5, 2796.5, 2714.5, 2702.7, 2702.0, 2702.0, 2702.0, 2683.0]
    levels += [2668.5, 2655.5, 2559.82, 2492.5]
    bands = []
    for (d1, z1), (d2, z2) in zip(zip(stations, levels), zip(stations[1:], levels[1:])):
        bands.append(
            {
                "invert": [(d1, z1), (d2, z2)],
                "clear_height_mm": 500,
                "width_mm": 500,
                "material_abbr": "CN",
                "length_m": d2 - d1,
                "slope_permill": (z1 - z2) / (d2 - d1) * 1000.0,
            }
        )
    manholes = [
        {
            "distance": d,
            "identifier": f"10.{index:03d}",
            "cover_level": z + 4.0,
            "bottom_level": z,
            "invert_level": z,
        }
        for index, (d, z) in enumerate(zip(stations, levels))
    ]
    return {"path_length": stations[-1], "bands": bands, "manholes": manholes}


def test_automatic_scale_is_readable_not_squeezed_onto_one_sheet():
    assert dxf.suggest_scale(9000.0, "A3") == dxf.MAX_AUTO_SCALE
    assert dxf.fit_scale(9000.0, "A3") == 50000
    # A short profile still gets the larger scale that fills the sheet.
    assert dxf.suggest_scale(30.0, "A3") == 100


def test_text_width_is_conservative_for_txt_shx():
    # Digits advance about one text height in txt.shx.
    assert dxf._text_width("2714.50", 1.0) >= 6.0


def test_dense_cluster_labels_are_all_written_and_do_not_overlap():
    data = _cluster_profile()
    for scale in (None, 50000):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cluster.dxf"
            dxf.export_profile_dxf(data, path, paper="A3", scale=scale, vertical_exaggeration=10)
            text = path.read_text(encoding="cp1252")
        rows = {round(dxf._manhole_row_y(i), 3): [] for i in range(dxf._MANHOLE_ROWS)}
        values = set()
        for entity in _entities(text):
            if entity["type"] != "TEXT":
                continue
            y = round(float(_first(entity, "21")), 3)
            if y not in rows:
                continue
            value = _first(entity, "1")
            values.add(value)
            x = float(_first(entity, "11"))
            h = float(_first(entity, "40"))
            rotation = float(_first(entity, "50") or 0)
            align = _first(entity, "72")
            if rotation:
                assert dxf._text_width(value, h) <= dxf._MANHOLE_ROW_H + 1e-6
                lo, hi = x - h / 2.0, x + h / 2.0
            else:
                w = dxf._text_width(value, h)
                lo = {"0": x, "1": x - w / 2.0, "2": x - w}[align]
                hi = lo + w
            rows[y].append((lo, hi, value))
        for identifier in (m["identifier"] for m in data["manholes"]):
            assert identifier in values, (scale, identifier)
        for boxes in rows.values():
            boxes.sort()
            for (_lo1, hi1, v1), (lo2, _hi2, v2) in zip(boxes, boxes[1:]):
                assert hi1 <= lo2 + 1e-6, (scale, v1, v2)


def test_steep_profile_never_goes_below_true_scale():
    data = _cluster_profile()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "steep.dxf"
        result = dxf.export_profile_dxf(data, path, paper="A3", vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")
    assert result["scale"] == 1000
    assert result["vertical_exaggeration"] == 1.0
    _ext_x, ext_y = _header_xy(text, "$EXTMAX")
    assert ext_y > dxf.PAPER_SIZES["A3"][1]  # frame grows instead of compressing


def test_active_vport_covers_full_drawing_extents():
    data = _cluster_profile()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "vport.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")
    ext_x, ext_y = _header_xy(text, "$EXTMAX")
    pairs = _pairs(text)
    vport = {}
    in_active = False
    for code, value in pairs:
        if code == "0" and value == "VPORT":
            in_active = True
            continue
        if in_active and code == "0":
            break
        if in_active:
            vport[code] = value
    assert vport.get("2") == "*ACTIVE"
    cx, cy = float(vport["12"]), float(vport["22"])
    view_h = float(vport["40"])
    view_w = view_h * float(vport["41"])
    assert abs(cx - ext_x / 2.0) < 1e-3
    assert abs(cy - ext_y / 2.0) < 1e-3
    assert view_w >= ext_x
    assert view_h >= ext_y


def _manhole_row_boxes(entities, plot_left):
    rows = {round(dxf._manhole_row_y(i), 3): [] for i in range(dxf._MANHOLE_ROWS)}
    for entity in entities:
        if entity["type"] != "TEXT":
            continue
        y = round(float(_first(entity, "21")), 3)
        if y not in rows:
            continue
        value = _first(entity, "1")
        x = float(_first(entity, "11"))
        # Skip the fixed left row-header column (Manhole ID, Cover [m], ...).
        if x < plot_left - 1e-6 and value in dxf._MANHOLE_FIELDS:
            continue
        h = float(_first(entity, "40"))
        rotation = float(_first(entity, "50") or 0)
        align = _first(entity, "72")
        if rotation:
            lo, hi = x - h / 2.0, x + h / 2.0
        else:
            w = dxf._text_width(value, h)
            lo = {"0": x, "1": x - w / 2.0, "2": x - w}[align]
            hi = lo + w
        rows[y].append((lo, hi, value))
    return rows


def test_manhole_labels_stay_strictly_inside_table_borders():
    # Case 1: wide gap (horizontal start/end labels must not straddle borders).
    wide = _profile()
    wide["manholes"] = [wide["manholes"][0], wide["manholes"][-1]]

    # Case 2: unclustered narrow gap at start/end (3.5 mm apart at 1:1000 ->
    # rotated fallback on end stations must not sit on plot_left / table_right).
    unclustered = _profile()
    unclustered["manholes"] = [
        {
            "distance": 0.0,
            "identifier": "MH-START",
            "cover_level": 2707.5,
            "bottom_level": 2702.8,
            "invert_level": 2702.8,
        },
        {
            "distance": 3.5,
            "identifier": "MH-SECOND",
            "cover_level": 2707.4,
            "bottom_level": 2702.6,
            "invert_level": 2702.6,
        },
        {
            "distance": 26.5,
            "identifier": "MH-PENULT",
            "cover_level": 2706.5,
            "bottom_level": 2701.8,
            "invert_level": 2701.8,
        },
        {
            "distance": 30.0,
            "identifier": "MH-END",
            "cover_level": 2706.2,
            "bottom_level": 2701.5,
            "invert_level": 2701.5,
        },
    ]

    # Case 3: dense 8-manhole cluster packed inside a narrow 10 mm table.
    packed = {
        "path_length": 10.0,
        "bands": [
            {
                "invert": [(0.0, 400.0), (10.0, 399.8)],
                "clear_height_mm": 300,
                "material_abbr": "PVC",
            }
        ],
        "manholes": [
            {
                "distance": i * (10.0 / 7.0),
                "identifier": f"M{i}",
                "cover_level": 401.0,
                "bottom_level": 399.8,
                "invert_level": 399.8,
            }
            for i in range(8)
        ],
    }

    for case in (wide, unclustered, packed):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "borders.dxf"
            dxf.export_profile_dxf(case, path, paper="A3", scale=1000, vertical_exaggeration=10)
            text = path.read_text(encoding="cp1252")
        plan = dxf.plan_profile_drawing(case, "A3", 1000, 10)
        plot_left = plan["plot_rect"][0]
        table_right = plot_left + case["path_length"] * 1000.0 / 1000.0
        rows = _manhole_row_boxes(_entities(text), plot_left)
        for boxes in rows.values():
            assert boxes
            boxes.sort()
            for lo, hi, val in boxes:
                assert lo >= plot_left + 1e-6, (val, lo, plot_left)
                assert hi <= table_right - 1e-6, (val, hi, table_right)
            for (_lo1, hi1, v1), (lo2, _hi2, v2) in zip(boxes, boxes[1:]):
                assert hi1 <= lo2 + 1e-6, (v1, v2, hi1, lo2)


def test_resolve_export_path_honours_filter_and_dotted_filenames():
    assert dxf.resolve_export_path("tww_profile_2026-12-24.dxf", "PDF document (*.pdf)") == (
        "tww_profile_2026-12-24.pdf",
        True,
    )
    assert dxf.resolve_export_path("section_1.2", "PDF document (*.pdf)") == (
        "section_1.2.pdf",
        True,
    )
    assert dxf.resolve_export_path("section_1.2", "DXF drawing (*.dxf)") == (
        "section_1.2.dxf",
        False,
    )
    assert dxf.resolve_export_path("manual.pdf", "DXF drawing (*.dxf)") == (
        "manual.pdf",
        True,
    )
    assert dxf.resolve_export_path("plain_name", "DXF drawing (*.dxf)") == (
        "plain_name.dxf",
        False,
    )


def test_flat_profile_always_writes_at_least_datum_elevation():
    # base_level = 415.7, top_level = 419.3; at 1:2000 VE 2x step is 5.0 m
    # (420.0 > 419.3), so no multiple of 5 m falls inside the vertical range.
    data = {
        "path_length": 100.0,
        "bands": [
            {
                "invert": [(0.0, 416.5), (100.0, 416.2)],
                "clear_height_mm": 300,
            }
        ],
        "manholes": [
            {"distance": 0.0, "identifier": "S0", "cover_level": 418.8, "bottom_level": 416.5},
            {"distance": 100.0, "identifier": "S1", "cover_level": 418.5, "bottom_level": 416.2},
        ],
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "flat.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=2000, vertical_exaggeration=2)
        text = path.read_text(encoding="cp1252")
    plan = dxf.plan_profile_drawing(data, "A3", 2000, 2)
    plot_left, plot_bottom, _, _ = plan["plot_rect"]
    elev_labels = [
        _first(e, "1")
        for e in _entities(text)
        if e["type"] == "TEXT"
        and float(_first(e, "11")) < plot_left
        and float(_first(e, "21")) >= plot_bottom - 1e-6
    ]
    assert "415.70" in elev_labels


def test_plan_drawing_size_matches_rendered_drawing_size():
    for case, paper, scale, ve in (
        (_profile(), "A3", 1000, 10),
        (_profile(), "A3", 20000, 2),
        (_cluster_profile(), "A3", None, 10),
    ):
        plan = dxf.plan_profile_drawing(case, paper, scale, ve)
        writer = dxf.DxfWriter()
        rendered = dxf.render_profile_drawing(
            case, writer, paper=paper, scale=scale, vertical_exaggeration=ve
        )
        assert plan["drawing_size"] == rendered["drawing_size"]


def test_dxf_layer_zero_and_no_duplicate_collinear_lines():
    # min_level = 400.5 -> base_level = 400.0 (exact grid multiple), and
    # bottom_level == invert_level on manholes.
    data = {
        "path_length": 40.0,
        "bands": [
            {
                "invert": [(0.0, 401.0), (40.0, 400.5)],
                "clear_height_mm": 500,
                "material_abbr": "NB",
            }
        ],
        "manholes": [
            {
                "distance": 0.0,
                "identifier": "S0",
                "cover_level": 403.0,
                "bottom_level": 401.0,
                "invert_level": 401.0,
            },
            {
                "distance": 40.0,
                "identifier": "S1",
                "cover_level": 402.5,
                "bottom_level": 400.5,
                "invert_level": 400.5,
            },
        ],
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "clean.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=500, vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")

    colors = _layer_colors(text)
    assert "0" in colors

    seen_lines = set()
    for entity in _entities(text):
        if entity["type"] != "LINE":
            continue
        layer = _first(entity, "8")
        p1 = (round(float(_first(entity, "10")), 4), round(float(_first(entity, "20")), 4))
        p2 = (round(float(_first(entity, "11")), 4), round(float(_first(entity, "21")), 4))
        key = (layer, tuple(sorted((p1, p2))))
        assert key not in seen_lines, f"Duplicate LINE entity: {key}"
        seen_lines.add(key)


def test_non_manhole_reach_joint_divider_and_twin_reach_dedup():
    data = {
        "path_length": 30.0,
        "bands": [
            # Reversed vertex order on reach 1, joining reach 2 at 15 m (no manhole)
            {
                "invert": [(15.0, 399.7), (0.0, 400.0)],
                "clear_height_mm": 300,
                "material_abbr": "PVC",
            },
            # Twin parallel reach on 0..15 m that must not overprint reach 1's cells
            {
                "invert": [(0.0, 400.1), (15.0, 399.8)],
                "clear_height_mm": 400,
                "material_abbr": "PE",
            },
            {
                "invert": [(15.0, 399.7), (30.0, 399.4)],
                "clear_height_mm": 400,
                "material_abbr": "NB",
            },
        ],
        "manholes": [
            # Coincident duplicate where only the second has identifier, plus str distance
            {"distance": "0.0", "identifier": None, "cover_level": 401.5},
            {"distance": 0.0, "identifier": "S0", "bottom_level": 400.0},
            {"distance": 30.0, "identifier": "S2", "cover_level": 401.0, "bottom_level": 399.4},
        ],
        "change_points": [{"distance": 15.0, "level": 399.7}],
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "joints.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=500, vertical_exaggeration=10)
        text = path.read_text(encoding="cp1252")

    plan = dxf.plan_profile_drawing(data, "A3", 500, 10)
    plot_left = plan["plot_rect"][0]
    joint_x = plot_left + 15.0 * 1000.0 / 500.0
    entities = _entities(text)

    # Non-manhole reach joint at 15 m gets a vertical divider across the reach band.
    has_joint_divider = any(
        e["type"] == "LINE"
        and _first(e, "8") == "TWW_TABLE"
        and abs(float(_first(e, "10")) - joint_x) < 1e-4
        and abs(float(_first(e, "11")) - joint_x) < 1e-4
        and sorted((round(float(_first(e, "20")), 2), round(float(_first(e, "21")), 2)))
        == [round(dxf._BAND_SEP, 2), round(dxf._TABLE_TOP, 2)]
        for e in entities
    )
    assert has_joint_divider

    # Coincident manhole metadata merged ("S0" kept) and twin reach not overprinted ("PE" skipped).
    texts = [_first(e, "1") for e in entities if e["type"] == "TEXT"]
    assert "S0" in texts
    assert "PVC" in texts
    assert "NB" in texts
    assert "PE" not in texts


def test_large_scale_fractional_chainage_ticks_are_distinct():
    data = {
        "path_length": 3.0,
        "bands": [{"invert": [(0.0, 400.0), (3.0, 399.9)], "clear_height_mm": 200}],
        "manholes": [],
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "short_large_scale.dxf"
        dxf.export_profile_dxf(data, path, paper="A3", scale=50, vertical_exaggeration=5)
        text = path.read_text(encoding="cp1252")
    plan = dxf.plan_profile_drawing(data, "A3", 50, 5)
    chainage_y = round(plan["plot_rect"][1] - dxf._CHAINAGE_TEXT_DY, 3)
    labels = [
        _first(e, "1")
        for e in _entities(text)
        if e["type"] == "TEXT" and round(float(_first(e, "21")), 3) == chainage_y
    ]
    assert len(labels) == len(set(labels))
    assert "0.5" in labels


if __name__ == "__main__":
    import traceback

    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
            except Exception:
                failed += 1
                traceback.print_exc()
            else:
                print("ok", name)
    raise SystemExit(failed)
