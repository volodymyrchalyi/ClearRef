"""Grid look and persistence: app-wide settings, applied to every board and every launch."""

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QSpinBox, QVBoxLayout)

from i18n import tr


GRID_DEFAULTS = {"style": "dots", "shown_style": "dots", "step": 16, "snap": False,
                 "dot_size": 1.0, "dot_color": "#525252", "line_width": 1.0, "line_color": "#2a2a2a"}
SETTINGS_KEY = "grid_settings"
STYLES = (("none", "Вимкнено"), ("lines", "Лінії"), ("dots", "Точки"))


def valid_color(value, fallback):
    color = QColor(str(value))
    return color.name() if color.isValid() else fallback


def clean(values):
    """Merge saved values over the defaults and drop anything invalid."""
    grid = dict(GRID_DEFAULTS)
    if not isinstance(values, dict):
        return grid
    if values.get("dot_color") == "#444444" and values.get("dot_size") == 2.2:
        # untouched dots of 1.12.x and older: move them to the new PureRef-like defaults
        values = {key: value for key, value in values.items() if key not in ("dot_color", "dot_size")}
    if values.get("style") in ("none", "lines", "dots"):
        grid["style"] = values["style"]
    if values.get("shown_style") in ("lines", "dots"):
        grid["shown_style"] = values["shown_style"]
    for key, low, high in (("step", 5, 10000), ("dot_size", .5, 12.0), ("line_width", .5, 8.0)):
        try:
            grid[key] = min(max(type(GRID_DEFAULTS[key])(values[key]), low), high) if key in values else grid[key]
        except (TypeError, ValueError):
            pass
    grid["snap"] = bool(values.get("snap", grid["snap"]))
    for key in ("dot_color", "line_color"):
        grid[key] = valid_color(values.get(key, grid[key]), GRID_DEFAULTS[key])
    return grid


def load(settings):
    try:
        return clean(json.loads(settings.value(SETTINGS_KEY, "{}", type=str)))
    except ValueError:
        return clean({})


def save(settings, grid):
    settings.setValue(SETTINGS_KEY, json.dumps(grid))
    settings.sync()


class GridDialog(QDialog):
    """Live-preview dialog: changes show at once and are stored when OK is pressed."""

    def __init__(self, board):
        super().__init__(board)
        self.board = board
        self.original = dict(board.grid)
        self.values = dict(board.grid)
        self.setWindowTitle(tr("Налаштування сітки"))
        self.setMinimumWidth(380)
        form = QFormLayout()
        self.style_box = QComboBox()
        for key, label in STYLES:
            self.style_box.addItem(tr(label), key)
        self.style_box.setCurrentIndex([key for key, _ in STYLES].index(self.values["style"]))
        form.addRow(tr("Вигляд"), self.style_box)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(2, 32)
        self.size_label = QLabel()
        self.size_label.setMinimumWidth(46)
        row = QHBoxLayout()
        row.addWidget(self.slider, 1)
        row.addWidget(self.size_label)
        self.size_caption = QLabel()
        form.addRow(self.size_caption, row)
        self.color_button = QPushButton()
        self.color_button.setMinimumHeight(28)
        form.addRow(tr("Колір"), self.color_button)
        self.step_box = QSpinBox()
        self.step_box.setRange(5, 10000)
        self.step_box.setValue(self.values["step"])
        form.addRow(tr("Крок"), self.step_box)
        self.snap_box = QCheckBox(tr("Прив’язка до сітки"))
        self.snap_box.setChecked(self.values["snap"])
        form.addRow("", self.snap_box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Гаразд"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Скасувати"))
        reset = buttons.addButton(tr("Типові значення"), QDialogButtonBox.ButtonRole.ResetRole)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.style_box.currentIndexChanged.connect(self.pick_style)
        self.slider.valueChanged.connect(self.pick_size)
        self.color_button.clicked.connect(self.pick_color)
        self.step_box.valueChanged.connect(lambda value: self.change(step=value))
        self.snap_box.toggled.connect(lambda checked: self.change(snap=checked))
        reset.clicked.connect(self.reset)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.refresh_controls()

    @property
    def keys(self):
        return ("line_width", "line_color") if self.values["style"] == "lines" else ("dot_size", "dot_color")

    def refresh_controls(self):
        size_key, color_key = self.keys
        lines = self.values["style"] == "lines"
        self.size_caption.setText(tr("Товщина лінії") if lines else tr("Розмір точки"))
        enabled = self.values["style"] != "none"
        for widget in (self.slider, self.color_button):
            widget.setEnabled(enabled)
        self.slider.blockSignals(True)
        self.slider.setValue(round(self.values[size_key] * 4))
        self.slider.blockSignals(False)
        self.size_label.setText(f"{self.values[size_key]:.2f} px")
        color = self.values[color_key]
        text = QColor(color).lightness() > 128 and "#000000" or "#ffffff"
        self.color_button.setText(color.upper())
        self.color_button.setStyleSheet(f"QPushButton {{background:{color}; color:{text}; border:1px solid #555;}}")

    def change(self, **settings):
        self.values.update(settings)
        if self.values["style"] != "none":
            self.values["shown_style"] = self.values["style"]
        self.board.apply_grid(self.values)

    def pick_style(self, index):
        self.change(style=self.style_box.itemData(index))
        self.refresh_controls()

    def pick_size(self, value):
        self.change(**{self.keys[0]: value / 4})
        self.size_label.setText(f"{value / 4:.2f} px")

    def pick_color(self):
        key = self.keys[1]
        color = QColorDialog.getColor(QColor(self.values[key]), self, tr("Колір сітки"))
        if color.isValid():
            self.change(**{key: color.name()})
            self.refresh_controls()

    def reset(self):
        defaults = {key: GRID_DEFAULTS[key] for key in ("dot_size", "dot_color", "line_width", "line_color")}
        self.change(**defaults)
        self.refresh_controls()

    def accept(self):
        self.board.set_grid(**self.values)
        super().accept()

    def reject(self):
        self.board.apply_grid(self.original)
        super().reject()
