"""Unit tests for the profile vector PDF export (no QGIS required)."""

import importlib.util
import sys
import types
from pathlib import Path

try:
    import pytest

    pytestmark = pytest.mark.no_qgis
except ImportError:  # pragma: no cover - plain `python test_pdf_export.py`
    pass


def _load_modules():
    profile_dir = (
        Path(__file__).resolve().parents[2] / "teksi_wastewater" / "gui" / "profile"
    )
    pkg_name = "_tww_profile_test_pkg"
    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(profile_dir)]
    sys.modules[pkg_name] = pkg

    def _load(name):
        spec = importlib.util.spec_from_file_location(
            f"{pkg_name}.{name}", profile_dir / f"{name}.py"
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"{pkg_name}.{name}"] = mod
        spec.loader.exec_module(mod)
        return mod

    return _load("dxf_export"), _load("pdf_export")


dxf, pdf = _load_modules()


def _sample_profile():
    return {
        "path_length": 120.0,
        "bands": [
            {
                "invert": [(0.0, 420.0), (60.0, 418.8)],
                "clear_height_mm": 300.0,
                "obj_id": "reach-1",
                "width_mm": 300.0,
                "material": "Concrete",
                "material_abbr": "Bet",
                "length_m": 60.0,
                "slope_permill": 20.0,
                "from_level": 420.0,
                "to_level": 418.8,
            },
            {
                "invert": [(60.0, 418.8), (120.0, 417.6)],
                "clear_height_mm": 300.0,
                "obj_id": "reach-2",
                "width_mm": 300.0,
                "material": "Concrete",
                "material_abbr": "Bet",
                "length_m": 60.0,
                "slope_permill": 20.0,
                "from_level": 418.8,
                "to_level": 417.6,
            },
        ],
        "manholes": [
            {
                "distance": 0.0,
                "identifier": "MH-1",
                "cover_level": 422.5,
                "bottom_level": 419.8,
                "invert_level": 420.0,
                "width_mm": 1000.0,
            },
            {
                "distance": 60.0,
                "identifier": "MH-2",
                "cover_level": 421.3,
                "bottom_level": 418.6,
                "invert_level": 418.8,
                "width_mm": 1000.0,
            },
            {
                "distance": 120.0,
                "identifier": "MH-3",
                "cover_level": 420.1,
                "bottom_level": 417.4,
                "invert_level": 417.6,
                "width_mm": 1000.0,
            },
        ],
        "change_points": [],
    }


def test_layer_styles_cover_all_dxf_layers():
    for layer in dxf.LAYERS:
        assert layer in pdf.LAYER_STYLES, f"Missing PDF style for layer {layer}"


def test_resolve_pdf_page_size_keeps_standard_sheet_when_fitting():
    assert pdf.resolve_pdf_page_size("A3", (300.0, 180.0)) == (420.0, 297.0)
    assert pdf.resolve_pdf_page_size("A4", (250.0, 190.0)) == (297.0, 210.0)


def test_resolve_pdf_page_size_expands_for_long_strip_or_tall_profile():
    assert pdf.resolve_pdf_page_size("A3", (850.0, 220.0)) == (850.0, 297.0)
    assert pdf.resolve_pdf_page_size("A3", (300.0, 410.0)) == (420.0, 410.0)


def test_pdf_writer_records_same_entity_counts_as_dxf_writer():
    data = _sample_profile()
    dxf_writer = dxf.DxfWriter()
    pdf_writer = pdf.PdfWriter()

    dxf_res = dxf.render_profile_drawing(
        data, dxf_writer, paper="A3", scale=500, vertical_exaggeration=10
    )
    pdf_res = dxf.render_profile_drawing(
        data,
        pdf_writer,
        paper="A3",
        scale=500,
        vertical_exaggeration=10,
        cad_unit_note=False,
    )

    assert pdf_res["scale"] == dxf_res["scale"]
    assert pdf_res["drawing_size"] == dxf_res["drawing_size"]

    dxf_types = [e[0][1] for e in dxf_writer._entities]
    pdf_kinds = [c[0] for c in pdf_writer._commands]
    assert pdf_kinds.count("line") == dxf_types.count("LINE")
    assert pdf_kinds.count("polyline") == dxf_types.count("POLYLINE")
    assert pdf_kinds.count("text") == dxf_types.count("TEXT")


def test_pdf_writer_preserves_unicode_and_upgrades_permille():
    writer = pdf.PdfWriter()
    dxf.render_profile_drawing(
        _sample_profile(),
        writer,
        paper="A3",
        scale=500,
        vertical_exaggeration=10,
        cad_unit_note=False,
    )
    texts = [cmd[4] for cmd in writer._commands if cmd[0] == "text"]
    assert any("[\u2030]" in t for t in texts)
    assert not any("[o/oo]" in t for t in texts)
    assert not any("1 unit = 1 mm" in t for t in texts)

    # Arbitrary Unicode characters are preserved (not downgraded to '?').
    writer.text("TWW_LABEL", 10, 10, "检查井 ÄÖÜ")
    assert writer._commands[-1][4] == "检查井 ÄÖÜ"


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
