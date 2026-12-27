"""Fill of closed drawings (ellipses, rectangles, closed freehand loops): colour + opacity.

A stroke keeps its fill in stroke["fill_color"] = "#AARRGGBB"; no key = no fill.
stroke["outline"] = False marks a fill whose outline has been split off by the eraser.
(stroke["fill"] is older and different: a solid body in the stroke's own colour, used by cameras.)
"""
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget

from i18n import tr

COLORS = (("#ff6333", "Помаранчевий"), ("#ff526d", "Червоний"), ("#ffd166", "Жовтий"),
          ("#46d8a2", "Зелений"), ("#63b8ff", "Блакитний"), ("#f6f8fa", "Білий"), ("#101010", "Чорний"))
DEFAULT_OPACITY = 35
CLOSE_GAP = .2  # a freehand loop counts as closed when its ends are this near, relative to its size


def is_closed(path):
    """One continuous line whose ends meet (or almost meet)."""
    count = path.elementCount()
    if count < 4 or any(path.elementAt(index).isMoveTo() for index in range(1, count)):
        return False
    box = path.boundingRect()
    if box.width() <= 0 or box.height() <= 0:
        return False
    gap = path.currentPosition() - path.elementAt(0)
    return (gap.x() ** 2 + gap.y() ** 2) <= CLOSE_GAP ** 2 * (box.width() ** 2 + box.height() ** 2)


def argb(color, opacity):
    color = QColor(color)
    color.setAlphaF(opacity / 100)
    return color.name(QColor.NameFormat.HexArgb)


def swatch_icon(color, opacity, size=20):
    """Colour drop over a small checkerboard, so that the transparency is visible; crossed out = no fill."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(1, 1, size - 2, size - 2, 5, 5)
    if color is None:
        painter.setPen(QPen(QColor("#8a8a8a"), 1.4))
        painter.drawPath(clip)
        painter.setPen(QPen(QColor("#ff526d"), 1.8))
        painter.drawLine(5, size - 5, size - 5, 5)
    else:
        painter.save()
        painter.setClipPath(clip)
        cell = size / 4
        for row in range(4):
            for column in range(4):
                shade = "#8c8c8c" if (row + column) % 2 else "#5a5a5a"
                painter.fillRect(int(column * cell), int(row * cell), int(cell), int(cell), QColor(shade))
        painter.fillRect(0, 0, size, size, QColor(argb(color, opacity)))
        painter.restore()
        painter.setPen(QPen(QColor(color), 1.6))
        painter.drawPath(clip)
    painter.end()
    return QIcon(pixmap)


class FillPanel(QWidget):
    """Colours, "no fill", any other colour and an opacity slider; lives inside a menu."""
    changed = Signal(object, int)  # colour name or None, opacity in percent
    custom = Signal()

    def __init__(self, color, opacity, fallback, parent=None):
        super().__init__(parent)
        self.color, self.opacity, self.fallback = color, opacity, fallback
        self.setCursor(Qt.CursorShape.ArrowCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(5)
        self.buttons = []
        for value, name in ((None, "Без заливки"), *COLORS):
            button = QPushButton()
            button.setFixedSize(24, 24)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(tr(name))
            button.setAccessibleName(tr(name))
            button.clicked.connect(lambda checked=False, choice=value: self.choose(choice))
            if value is None:
                button.setIcon(swatch_icon(None, 0, 18))
                button.setIconSize(QSize(18, 18))
            row.addWidget(button)
            self.buttons.append((button, value))
        other = QPushButton(tr("Інший…"))
        other.setCursor(Qt.CursorShape.PointingHandCursor)
        other.setStyleSheet("QPushButton {background: #333333; color: #e6e6e6; border: 0; border-radius: 6px; padding: 4px 9px;}"
                            "QPushButton:hover {background: #484848;}")
        other.clicked.connect(self.custom)
        row.addWidget(other)
        layout.addLayout(row)
        line = QHBoxLayout()
        line.setSpacing(8)
        self.caption = QLabel(tr("Непрозорість"))
        self.caption.setStyleSheet("color: #b8b8b8; background: transparent;")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(5, 100)
        self.slider.setPageStep(10)
        self.slider.setAccessibleName(tr("Непрозорість"))
        self.slider.setStyleSheet(
            "QSlider {background: transparent; min-height: 20px;}"
            "QSlider::groove:horizontal {height: 4px; background: #484848; border-radius: 2px;}"
            "QSlider::sub-page:horizontal {background: #46d8a2; border-radius: 2px;}"
            "QSlider::handle:horizontal {width: 14px; margin: -5px 0; border-radius: 7px; background: #e6e6e6;}")
        self.percent = QLabel()
        self.percent.setFixedWidth(40)
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.percent.setStyleSheet("color: #e6e6e6; background: transparent;")
        self.slider.valueChanged.connect(self.set_opacity)
        line.addWidget(self.caption)
        line.addWidget(self.slider, 1)
        line.addWidget(self.percent)
        layout.addLayout(line)
        self.load(color, opacity)

    def load(self, color, opacity):
        """Show these values without reporting a change."""
        self.color, self.opacity = color, opacity
        self.slider.blockSignals(True)
        self.slider.setValue(opacity)
        self.slider.blockSignals(False)
        self.refresh()

    def refresh(self):
        self.percent.setText(f"{self.opacity}%")
        for button, value in self.buttons:
            ring = "#e6e6e6" if value == self.color else "#2b2b2b"
            button.setStyleSheet(f"QPushButton {{background: {value or '#262626'}; border: 2px solid {ring}; "
                                 "border-radius: 12px; padding: 0;} QPushButton:hover {border-color: #a8a8a8;}")

    def choose(self, color):
        self.color = color
        self.refresh()
        self.changed.emit(self.color, self.opacity)

    def set_opacity(self, opacity):
        self.opacity = opacity
        if self.color is None:  # moving the slider switches the fill on
            self.color = self.fallback()
        self.refresh()
        self.changed.emit(self.color, self.opacity)
