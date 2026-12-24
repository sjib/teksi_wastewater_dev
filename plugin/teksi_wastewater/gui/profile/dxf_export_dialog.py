# -----------------------------------------------------------
#
# Elevation Profile — DXF Export Dialog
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
"""Small settings dialog for the profile DXF export."""

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLabel,
    QVBoxLayout,
)

from .dxf_export import (
    DEFAULT_PAPER,
    DEFAULT_VERTICAL_EXAGGERATION,
    MAX_AUTO_SCALE,
    PAPER_SIZES,
    STANDARD_SCALES,
    fit_scale,
    plan_profile_drawing,
)

#: Same steps as TwwProfileDockWidget.veLUT, without the dict coupling.
_VE_STEPS = (0.5, 1, 2, 3, 5, 10, 20, 30, 50, 100, 500)

#: Item data marking the "Custom…" scale entry (not a real denominator).
_CUSTOM = "custom"

#: Orange used for non-blocking fit warnings (visible on light and dark themes).
_WARNING_COLOR = "#cc6600"


class ProfileDxfExportDialog(QDialog):
    """Choose paper, horizontal scale and vertical exaggeration."""

    def __init__(
        self,
        data,
        current_ve=DEFAULT_VERTICAL_EXAGGERATION,
        parent=None,
        export_format="DXF",
    ):
        super().__init__(parent)
        self._data = data
        self._export_format = str(export_format or "DXF").upper()
        self.setWindowTitle(
            self.tr("Export profile to {fmt}").format(fmt=export_format)
        )
        self.setMinimumWidth(440)

        self._paper = QComboBox()
        for name in PAPER_SIZES:
            self._paper.addItem(self.tr("{name} landscape").format(name=name), name)
        paper_index = self._paper.findData(DEFAULT_PAPER)
        if paper_index >= 0:
            self._paper.setCurrentIndex(paper_index)

        self._scale = QComboBox()
        self._scale.addItem(self.tr("Automatic"), None)
        for value in STANDARD_SCALES:
            self._scale.addItem(f"1:{value}", value)
        self._scale.addItem(self.tr("Custom…"), _CUSTOM)
        self._last_scale_index = 0
        self._last_custom = None

        self._ve = QComboBox()
        for value in _VE_STEPS:
            self._ve.addItem(f"{value:g}x", float(value))
        self._select_nearest_ve(current_ve)

        self._info = QLabel()
        self._info.setWordWrap(True)

        form = QFormLayout()
        form.addRow(self.tr("Paper"), self._paper)
        form.addRow(self.tr("Horizontal scale"), self._scale)
        form.addRow(self.tr("Vertical exaggeration"), self._ve)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._info)
        layout.addWidget(buttons)

        self._paper.currentIndexChanged.connect(self._update_info)
        self._scale.currentIndexChanged.connect(self._onScaleChanged)
        self._ve.currentIndexChanged.connect(self._update_info)
        self._update_info()

    # -- public getters ------------------------------------------------
    def paper(self):
        return self._paper.currentData()

    def scale(self):
        """Horizontal denominator, or None for the automatic suggestion."""
        data = self._scale.currentData()
        if isinstance(data, int):
            return data
        return None

    def vertical_exaggeration(self):
        return float(self._ve.currentData())

    # -- internals -----------------------------------------------------
    def _select_nearest_ve(self, current_ve):
        target = float(current_ve or DEFAULT_VERTICAL_EXAGGERATION)
        best_index, best_delta = 0, None
        for index in range(self._ve.count()):
            delta = abs(float(self._ve.itemData(index)) - target)
            if best_delta is None or delta < best_delta:
                best_index, best_delta = index, delta
        self._ve.setCurrentIndex(best_index)

    def _onScaleChanged(self, _index):
        """Resolve the "Custom…" entry into a real denominator, then refresh."""
        if self._scale.currentData() != _CUSTOM:
            self._last_scale_index = self._scale.currentIndex()
            self._update_info()
            return

        default = self._last_custom
        if default is None:
            previous = self._scale.itemData(self._last_scale_index)
            default = int(previous) if isinstance(previous, int) and previous > 0 else 1000
        value, ok = QInputDialog.getInt(
            self,
            self.tr("Custom scale"),
            self.tr("Enter the horizontal scale denominator (1:N):"),
            default,
            1,
            1000000,
            1,
        )
        if not ok or value <= 0:
            self._scale.blockSignals(True)
            self._scale.setCurrentIndex(self._last_scale_index)
            self._scale.blockSignals(False)
            self._update_info()
            return

        self._last_custom = value
        self._scale.blockSignals(True)
        existing = self._scale.findData(value)
        if existing >= 0:
            self._scale.setCurrentIndex(existing)
        else:
            insert_at = self._scale.findData(_CUSTOM)
            self._scale.insertItem(insert_at, f"1:{value}", value)
            self._scale.setCurrentIndex(insert_at)
        self._scale.blockSignals(False)
        self._last_scale_index = self._scale.currentIndex()
        self._update_info()

    def _update_info(self):
        paper = self.paper()
        manual_scale = self.scale()  # None when "Automatic" is selected
        plan = plan_profile_drawing(self._data, paper, manual_scale, self.vertical_exaggeration())
        scale = plan["scale"]
        applied_ve = plan["applied_vertical_exaggeration"]
        v_scale = scale / applied_ve

        # Clearly state whether the scale is the automatic suggestion or one
        # the user picked, so a non-fitting manual choice never reads as a
        # contradiction ("suggested 1:200 but does not fit").
        if manual_scale is None:
            line = self.tr(
                "Automatic horizontal scale: 1:{scale} (fills the sheet, at most "
                "1:{max_auto} so manholes and values stay readable). Vertical "
                "scale: 1:{vertical} ({ve:g}x exaggeration)."
            )
        else:
            line = self.tr(
                "Selected horizontal scale: 1:{scale}. Vertical scale: "
                "1:{vertical} ({ve:g}x exaggeration)."
            )
        parts = [
            line.format(
                scale=scale,
                max_auto=MAX_AUTO_SCALE,
                vertical=_format_denominator(v_scale),
                ve=round(applied_ve, 1),
            )
        ]

        plot_left, _plot_bottom, plot_right, _plot_top = plan["plot_rect"]
        plot_w = plot_right - plot_left
        drawing_w, drawing_h = plan["drawing_size"]
        if self._export_format == "PDF":
            page_w, page_h = plan["page_size"]
            out_w, out_h = max(page_w, drawing_w), max(page_h, drawing_h)
        else:
            out_w, out_h = drawing_w, drawing_h

        if not plan["fits_horizontal"]:
            if manual_scale is None:
                # Expected for a long path: not a problem, just tell the size.
                parts.append(
                    self.tr(
                        "The profile is longer than one {paper} sheet at this scale "
                        "and is exported as a long strip of about {w:.0f} x {h:.0f} mm."
                    ).format(paper=paper, w=out_w, h=out_h)
                )
            else:
                needed = plan["path_length"] * 1000.0 / scale if scale else 0.0
                warning = self.tr(
                    "At 1:{scale} this profile needs {needed:.0f} mm, but only "
                    "{avail:.0f} mm is available on {paper} landscape (1:{fitting} "
                    "would fit one sheet). It is exported as a long strip of "
                    "about {w:.0f} x {h:.0f} mm."
                ).format(
                    scale=scale,
                    needed=needed,
                    avail=plot_w,
                    paper=paper,
                    fitting=fit_scale(plan["path_length"], paper),
                    w=out_w,
                    h=out_h,
                )
                parts.append(f'<span style="color:{_WARNING_COLOR};">{warning}</span>')
        if not plan["fits_vertical"]:
            if applied_ve < plan["vertical_exaggeration"] - 1e-9:
                parts.append(
                    self.tr(
                        "The profile is taller than the sheet at {ve:g}x; the export "
                        "uses {applied:.1f}x."
                    ).format(ve=plan["vertical_exaggeration"], applied=applied_ve)
                )
            if applied_ve > plan["fit_ve"] + 1e-9:
                parts.append(
                    self.tr(
                        "Even at true vertical scale the profile is taller than the "
                        "sheet; the frame is extended upwards."
                    )
                )

        self._info.setText("<br>".join(parts))
        # CAD model space is infinite: never block the export, just warn.
        self._ok.setEnabled(True)


def _format_denominator(value):
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}"
