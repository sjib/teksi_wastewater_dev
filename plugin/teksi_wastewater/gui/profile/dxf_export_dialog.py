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
    PAPER_SIZES,
    STANDARD_SCALES,
    plan_profile_drawing,
    suggest_scale,
)

#: Same steps as TwwProfileDockWidget.veLUT, without the dict coupling.
_VE_STEPS = (0.5, 1, 2, 3, 5, 10, 20, 30, 50, 100, 500)

#: Item data marking the "Custom…" scale entry (not a real denominator).
_CUSTOM = "custom"

#: Orange used for non-blocking fit warnings (visible on light and dark themes).
_WARNING_COLOR = "#cc6600"


class ProfileDxfExportDialog(QDialog):
    """Choose paper, horizontal scale and vertical exaggeration."""

    def __init__(self, data, current_ve=DEFAULT_VERTICAL_EXAGGERATION, parent=None):
        super().__init__(parent)
        self._data = data
        self.setWindowTitle(self.tr("Export profile to DXF"))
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
        v_scale = scale / plan["vertical_exaggeration"]

        # Clearly state whether the scale is the automatic suggestion or one
        # the user picked, so a non-fitting manual choice never reads as a
        # contradiction ("suggested 1:200 but does not fit").
        if manual_scale is None:
            line = self.tr(
                "Automatic horizontal scale: 1:{scale} (smallest that fits "
                "the sheet). Vertical scale: 1:{vertical} ({ve:g}x "
                "exaggeration)."
            )
        else:
            line = self.tr(
                "Selected horizontal scale: 1:{scale}. Vertical scale: "
                "1:{vertical} ({ve:g}x exaggeration)."
            )
        parts = [
            line.format(
                scale=scale,
                vertical=_format_denominator(v_scale),
                ve=plan["vertical_exaggeration"],
            )
        ]

        plot_left, _plot_bottom, plot_right, _plot_top = plan["plot_rect"]
        plot_w = plot_right - plot_left

        if not plan["fits_horizontal"]:
            needed = plan["path_length"] * 1000.0 / scale if scale else 0.0
            fitting = suggest_scale(plan["path_length"], paper)
            fits_with_fitting = plan["path_length"] * 1000.0 / fitting <= plot_w + 1e-9
            if fits_with_fitting:
                warning = self.tr(
                    "At 1:{scale} this profile needs {needed:.0f} mm, but only "
                    "{avail:.0f} mm is available on {paper} landscape. Choose "
                    "'Automatic' or a horizontal scale of 1:{fitting} or larger. "
                    "The drawing is still exported; in CAD you can view, plot "
                    "or crop it beyond the frame."
                ).format(
                    scale=scale,
                    needed=needed,
                    avail=plot_w,
                    paper=paper,
                    fitting=fitting,
                )
            else:
                warning = self.tr(
                    "This profile is too long for a single {paper} sheet even "
                    "at 1:{fitting} (needs {needed:.0f} mm, {avail:.0f} mm "
                    "available). It is still exported; use a larger scale, a "
                    "larger paper format, or crop/plot it in CAD."
                ).format(paper=paper, fitting=fitting, needed=needed, avail=plot_w)
            parts.append(f'<span style="color:{_WARNING_COLOR};">{warning}</span>')
        elif not plan["fits_vertical"]:
            parts.append(
                self.tr(
                    "The profile is taller than the sheet at this exaggeration; "
                    "the export will use {fit:.1f}x instead."
                ).format(fit=plan["fit_ve"])
            )

        self._info.setText("<br>".join(parts))
        # CAD model space is infinite: never block the export, just warn.
        self._ok.setEnabled(True)


def _format_denominator(value):
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}"
