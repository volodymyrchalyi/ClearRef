"""Desktop canvas for cabin reference boards."""

import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
import math
import os
import re
from pathlib import Path
import sys
import tempfile
import traceback
import uuid
from zipfile import ZipFile, ZIP_STORED

from PySide6.QtCore import QByteArray, QBuffer, QDataStream, QEvent, QIODevice, QLineF, QPoint, QPointF, QRect, QRectF, QSaveFile, QSizeF, QSettings, QSize, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QCursor, QDesktopServices, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPalette, QPen, QPixmap, QTextCharFormat, QFont, QTextCursor, QTextDocument, QTransform, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (QApplication, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QInputDialog, QGraphicsEllipseItem, QWidgetAction,
    QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem,
    QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsTextItem, QGraphicsView, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea, QSlider,
    QHeaderView, QSpinBox, QTextEdit, QToolBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from i18n import tr, set_language, current_language
from pur_import import IDENTITY, read_pur
from pureref_actions import PureRefActions
from extra_features import ExtraFeatures
from clipboard_items import ClipboardItems, MIME as ITEMS_MIME
from note_format import NoteFormat
import updater
import theme
import fill_panel
import grid_settings
from grid_settings import GRID_DEFAULTS


ITEM = QGraphicsItem.GraphicsItemFlag
LEFT = Qt.MouseButton.LeftButton
MIDDLE = Qt.MouseButton.MiddleButton
RIGHT = Qt.MouseButton.RightButton
FRAME_MARGIN = 7
BELOW = -2_000_000_000
LINK_Z = -1_000_000_000
PIN_Z = 2_000_000_000
CANVAS_PRESETS = (("Як у PureRef (типово)", theme.CANVAS), ("Чорний", "#000000"), ("Темно-сірий", "#2b2b2b"),
                  ("Сірий", "#808080"), ("Світлий", "#e6e6e6"), ("Білий", "#ffffff"))
CAMERA_WIDTH = 1.4  # camera strokes are drawn slightly heavier than ordinary lines


def new_project():
    return {"version": 1, "title": "Нова дошка", "items": [], "assets": {}, "lopa": None,
            "links": [], "color": "#46d8a2", "missing": [], "skipped_drawings": []}


def read_project(path):
    with ZipFile(path) as archive:
        model = json.loads(archive.read("board.json"))
        if model.get("version") not in (1, 2, 3):
            raise ValueError(tr("Формат дошки не підтримується."))
        for ident, asset in model["assets"].items():
            asset["data"] = archive.read("images/" + ident) if asset.pop("embedded") else None
    return model


def save_project(path, model):
    handle, temporary = tempfile.mkstemp(prefix=".lopa-", suffix=".tmp", dir=Path(path).parent)
    os.close(handle)
    try:
        with ZipFile(temporary, "w", ZIP_STORED) as archive:
            assets = {}
            for ident, info in model["assets"].items():
                assets[ident] = {key: value for key, value in info.items() if key != "data"}
                assets[ident]["embedded"] = bool(info["data"])
                if info["data"]:
                    archive.writestr("images/" + ident, info["data"])
            version = 1
            for link in model["links"]:
                if "target_point" in link:
                    version = 3
                    break
                if link.get("source") is not None:
                    version = 2
            archive.writestr("board.json", json.dumps(dict(model, version=version, assets=assets), ensure_ascii=False))
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_recovery(target, model):
    target.parent.mkdir(parents=True, exist_ok=True)
    save_project(str(target), model)


DRAW_PALETTE_STYLE = """
QToolBar#drawPalette {background: #1c1c1c; border: 1px solid #3a3a3a; border-radius: 10px; spacing: 4px; padding: 5px 8px;}
QToolBar#drawPalette QToolButton {background: transparent; border: 0; border-radius: 6px; padding: 5px; margin: 0 1px;}
QToolBar#drawPalette QToolButton:hover {background: #333333;}
QToolBar#drawPalette QToolButton:checked {background: #484848;}
QToolBar#drawPalette::separator {background: #3a3a3a; width: 1px; margin: 5px 8px;}
QToolBar#drawPalette QSpinBox {background: #262626; border: 1px solid #3a3a3a; border-radius: 6px; padding: 3px 4px; min-width: 52px; color: #e6e6e6;}
"""
BASE_TIER = 840
LOPA_TIER = 3600
TIERS = (840, 1680, 3360, 6720, None)


def read_asset(data, limit):
    if not data:
        return None, 0, 0, ""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    size = reader.size()
    if not size.isValid():
        return None, 0, 0, ""
    if limit is not None and max(size.width(), size.height()) > limit:
        reader.setScaledSize(size.scaled(QSize(limit, limit), Qt.AspectRatioMode.KeepAspectRatio))
    format_ = bytes(reader.format()).decode("ascii", "replace")
    return reader.read(), size.width(), size.height(), format_


RAW_IMAGE_FORMATS = ("image/png", "image/jpeg", "image/webp", "image/gif", "image/tiff")


def clipboard_image_bytes(mime, image_getter):
    """Original bytes of a clipboard/dropped image when it carries an encoded file (no re-encoding);
    otherwise the bitmap saved losslessly as PNG."""
    for fmt in RAW_IMAGE_FORMATS:
        if mime.hasFormat(fmt):
            data = bytes(mime.data(fmt))
            image, *_ = read_asset(data, 1)
            if image is not None and not image.isNull():
                return data
    image = image_getter()
    if image is None or image.isNull():
        return None
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.save(buffer, "PNG", 100):
        return bytes(buffer.data())
    return None


def path_from(encoded):
    path = QPainterPath()
    if encoded:
        stream = QDataStream(QByteArray(base64.b64decode(encoded)))
        stream >> path
    return path


def encode_path(path):
    data = QByteArray()
    stream = QDataStream(data, QIODevice.OpenModeFlag.WriteOnly)
    stream << path
    return base64.b64encode(bytes(data)).decode("ascii")


def transform_list(transform):
    return [transform.m11(), transform.m12(), transform.m13(), transform.m21(), transform.m22(),
            transform.m23(), transform.m31(), transform.m32(), transform.m33()]


def attachment(rect, toward):
    center = rect.center()
    dx, dy = toward.x() - center.x(), toward.y() - center.y()
    horizontal = abs(dx) / max(rect.width(), 1e-8)
    vertical = abs(dy) / max(rect.height(), 1e-8)
    if horizontal >= vertical:
        return QPointF(rect.left() if dx < 0 else rect.right(), center.y())
    return QPointF(center.x(), rect.top() if dy < 0 else rect.bottom())


def edge_direction(card, point):
    rect = card.path().boundingRect()
    _, normal = min(((abs(point.x() - rect.left()), QPointF(-1, 0)),
                            (abs(point.x() - rect.right()), QPointF(1, 0)),
                            (abs(point.y() - rect.top()), QPointF(0, -1)),
                            (abs(point.y() - rect.bottom()), QPointF(0, 1))),
                           key=lambda edge: edge[0])
    return card.mapToScene(point + normal) - card.mapToScene(point)


def curve(start, end, outgoing=None, incoming=None):
    delta = end - start
    length = QLineF(start, end).length()
    path = QPainterPath(start)
    if length < 1e-8:
        return path
    axis = delta / length
    handle = length * .42

    def direction(vector, fallback):
        norm = QLineF(QPointF(), vector).length() if vector is not None else 0
        return vector / norm if norm > 1e-8 else fallback

    first = direction(outgoing, direction(-incoming if incoming is not None else None, axis))
    last = direction(incoming, -axis)
    path.cubicTo(start + first * handle, end + last * handle, end)
    return path


CALLOUT_PATTERNS = (
    ("solid", "Суцільна", Qt.PenStyle.SolidLine),
    ("dash", "Штрихова", Qt.PenStyle.DashLine),
    ("dot", "Крапкова", Qt.PenStyle.DotLine),
    ("dash_dot", "Штрихпунктирна", Qt.PenStyle.DashDotLine),
)
CALLOUT_PENS = {key: style for key, _, style in CALLOUT_PATTERNS}
CALLOUT_COLOR = "#FFB46B"
CALLOUT_OUTLINES = (("ellipse", "Еліпс"), ("rectangle", "Прямокутник"))
CALLOUT_STYLE = {"curve": False, "bend": 30, "pattern": "solid",
                 "line_color": "", "start_color": "", "end_color": "", "end_size": 12, "outline": "ellipse"}


def callout_pen(color, width=2.4, pattern="solid"):
    pen = QPen(QColor(color), width, CALLOUT_PENS.get(pattern, Qt.PenStyle.SolidLine))
    pen.setCosmetic(True)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    return pen


class CalloutStyleDialog(QDialog):
    def __init__(self, parent, values, default_color, dimensions=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Стиль виноски"))
        self.values = CALLOUT_STYLE | values
        self.default_color = default_color
        form = QFormLayout(self)
        self.outline = QComboBox()
        for key, label in CALLOUT_OUTLINES:
            self.outline.addItem(tr(label), key)
        self.outline.setCurrentIndex(max(0, self.outline.findData(self.values["outline"])))
        form.addRow(tr("Форма обводки"), self.outline)
        self.geometry_type = QComboBox()
        for label in ("Пряма лінія", "Крива лінія"):
            self.geometry_type.addItem(tr(label))
        self.geometry_type.setCurrentIndex(int(self.values["curve"]))
        form.addRow(tr("Форма лінії"), self.geometry_type)
        self.bend = QSpinBox()
        self.bend.setRange(-100, 100)
        self.bend.setValue(self.values["bend"])
        self.bend.setEnabled(self.values["curve"])
        self.geometry_type.currentIndexChanged.connect(lambda index: self.bend.setEnabled(index == 1))
        form.addRow(tr("Вигин"), self.bend)
        self.pattern = QComboBox()
        for key, label, _ in CALLOUT_PATTERNS:
            self.pattern.addItem(tr(label), key)
        self.pattern.setCurrentIndex(max(0, self.pattern.findData(self.values["pattern"])))
        form.addRow(tr("Тип штриха"), self.pattern)
        self.end_size = QSpinBox()
        self.end_size.setRange(4, 80)
        self.end_size.setSuffix(" px")
        self.end_size.setValue(self.values["end_size"])
        form.addRow(tr("Розмір кінця"), self.end_size)
        self.size_inputs = []
        if dimensions is not None:
            for value, label in zip(dimensions, ("Ширина обводки", "Висота обводки")):
                field = QDoubleSpinBox()
                field.setRange(0.1, 1_000_000)
                field.setDecimals(1)
                field.setSuffix(" px")
                field.setValue(value)
                self.size_inputs.append((field, field.value()))
                form.addRow(tr(label), field)
        self.color_buttons = {}
        for key, label in (("line_color", "Колір лінії"), ("start_color", "Колір початку"), ("end_color", "Колір кінця")):
            row = QHBoxLayout()
            button = QPushButton()
            button.clicked.connect(lambda checked=False, name=key: self.pick_color(name))
            row.addWidget(button, 1)
            reset = QPushButton("↺")
            reset.setToolTip(tr("Колір виносок за замовчуванням"))
            reset.setAccessibleName(reset.toolTip())
            reset.clicked.connect(lambda checked=False, name=key: self.set_color(name, ""))
            row.addWidget(reset)
            form.addRow(tr(label), row)
            self.color_buttons[key] = button
            self.set_color(key, self.values[key])
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Застосувати"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Скасувати"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def set_color(self, key, color):
        self.values[key] = color
        shown = color or self.default_color
        button = self.color_buttons[key]
        ink = "#16191f" if QColor(shown).lightness() >= 125 else "#ffffff"
        button.setText(shown.upper())
        button.setToolTip(tr("Натисни, щоб змінити колір"))
        button.setStyleSheet(f"QPushButton {{background: {shown}; color: {ink}; border: 1px solid #737a85;"
                             "border-radius: 4px; padding: 4px 8px;}")

    def pick_color(self, key):
        color = QColorDialog.getColor(QColor(self.values[key] or self.default_color), self,
                                      self.windowTitle())
        if color.isValid():
            self.set_color(key, color.name())

    def chosen_style(self):
        style = dict(self.values, curve=self.geometry_type.currentIndex() == 1,
                     bend=self.bend.value(), pattern=self.pattern.currentData(), end_size=self.end_size.value(),
                     outline=self.outline.currentData())
        if not style["curve"] or style["bend"] != self.values["bend"]:
            style.pop("controls", None)
        return style

    def changed_dimensions(self):
        return [field.value() if field.value() != initial else None for field, initial in self.size_inputs]


class Wire(QGraphicsPathItem):
    def paint(self, painter, option, widget=None):
        pen = QPen(self.pen())
        if self.isSelected():
            pen.setColor(pen.color().lighter(140))
            pen.setWidthF(3.4)
        painter.setPen(pen)
        painter.drawPath(self.path())


class LocalNote(QTextDocument):
    def loadResource(self, type_, name):
        return None


class Card(QGraphicsPathItem):
    def __init__(self, board, entry, shape):
        super().__init__(shape)
        self.board, self.entry = board, entry
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setFlags(ITEM.ItemIsSelectable | ITEM.ItemSendsGeometryChanges | ITEM.ItemSendsScenePositionChanges)
        self.setFlag(ITEM.ItemIsMovable, not entry["locked"])
        self.setTransform(QTransform(*entry["matrix"]))
        self.setZValue(entry["z"])
        if entry["opacity"] is not None:
            self.setOpacity(entry["opacity"])

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemScenePositionHasChanged:
            if not self.board.loading and self.entry["id"] in self.board.cards:
                self.board.changed = True
                self.board.update_links()
        return super().itemChange(change, value)

    def paint(self, painter, option, widget=None):
        if self.isSelected():
            pen = QPen(QColor("#58d9ae"), 1.4)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if self.entry["type"] == "image":
                painter.drawPath(self.path())
            else:
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawRect(self.path().boundingRect())


class BoardView(QGraphicsView):
    def __init__(self, board):
        super().__init__(board.scene)
        self.board = board
        self.pan = None
        self.photo_drag = None
        self.transform_drag = None
        self.right_drag = None
        self.opacity_drag = None
        self.drag_start = None
        self.pin_drag = None
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)

    def keyPressEvent(self, event):
        if (self.board.mode == "draw" and self.board.inline_note is None
                and not event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            key, native = event.key(), event.nativeVirtualKey()
            if key == Qt.Key.Key_BracketLeft or native == 0xDB:
                self.board.step_draw_width(-1)
                return
            if key == Qt.Key.Key_BracketRight or native == 0xDD:
                self.board.step_draw_width(1)
                return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.board.zoom_step(1.16 ** (delta / 120), wheel=True, cursor=event.position())
        event.accept()

    def scale_at_cursor(self, factor, cursor):
        scene_point = self.viewportTransform().inverted()[0].map(cursor)
        anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.scale(factor, factor)
        offset = self.viewportTransform().map(scene_point) - cursor
        for bar, correction in ((self.horizontalScrollBar(), offset.x()), (self.verticalScrollBar(), offset.y())):
            bar.setValue(bar.value() + round(correction))
        self.setTransformationAnchor(anchor)

    def mousePressEvent(self, event):
        mods = event.modifiers()
        if self.board.inline_note is not None:
            if event.button() == RIGHT and self.board.note_editor_contains(self.mapToScene(event.position().toPoint())):
                return
            if event.button() == LEFT and self.board.note_editor_contains(self.mapToScene(event.position().toPoint())):
                QGraphicsView.mousePressEvent(self, event)
                return
            self.board.finish_note()
            if event.button() == LEFT:
                return
        if event.button() == RIGHT:
            self.right_drag = (event.globalPosition().toPoint(), self.board.pos(),
                               self.board.windowOpacity(), bool(mods & Qt.KeyboardModifier.AltModifier), False)
            return
        if event.button() == MIDDLE or (event.button() == LEFT and mods == Qt.KeyboardModifier.AltModifier):
            self.pan = (event.button(), event.position(), False)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() == LEFT:
            if mods == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier |
                        Qt.KeyboardModifier.ShiftModifier):
                self.opacity_drag = (event.globalPosition().toPoint(), self.board.windowOpacity())
                return
        if event.button() == LEFT and self.board.picking:
            self.board.pick_color(event.position().toPoint())
            return
        if event.button() == LEFT and self.board.mode:
            pixel = event.position().toPoint()
            position = self.mapToScene(pixel)
            photo = self.board.card_at(pixel)
            if self.board.mode == "crop":
                self.board.crop_press(position)
                return
            if self.board.mode == "callout":
                self.board.press_callout(pixel, position, photo)
                return
            if self.board.mode == "draw":
                self.board.begin_drawing(position, photo)
                return
            if self.board.mode == "ruler":
                self.board.begin_measurement(position, photo)
                return
            if self.board.mode == "note":
                self.board.edit_note(position=position, parent=photo)
                return
            new_source = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            if self.board.mode == "link" and (self.board.pending is None or new_source):
                photo = self.board.callout_at(pixel, photo) or photo
            self.board.board_click(photo, position, new_source)
            return
        if event.button() == LEFT and not mods and self.board.begin_label_drag(event.position().toPoint()):
            return
        if event.button() == LEFT:
            self.drag_start = None
            pixel = event.position().toPoint()
            card = self.board.card_at(pixel, ("image", "note", "drawing"))
            if mods == Qt.KeyboardModifier.ShiftModifier and card is not None and card.flags() & ITEM.ItemIsSelectable:
                card.setSelected(not card.isSelected())
                return
            control = bool(mods & Qt.KeyboardModifier.ControlModifier)
            alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            if control or (alt and shift):
                if card is not None and card.entry["type"] in ("image", "note", "drawing") and card.flags() & ITEM.ItemIsMovable and not card.isSelected():
                    self.board.scene.clearSelection()
                    card.setSelected(True)
                if self.board.selected_transformables():
                    kind = "resize" if control and alt else "snap_rotate" if control and shift else "rotate" if control else "flip"
                    self.begin_transform("resize_horizontal" if kind == "resize" else kind, self.mapToScene(pixel))
                    return
            if self.rotate_handle_at(pixel):
                self.begin_transform("rotate", self.mapToScene(pixel))
                return
            handle = self.resize_handle_at(pixel)
            if handle is not None:
                corner, opposite = handle
                self.begin_transform("resize", self.mapToScene(pixel), opposite, corner)
                return
            if self.board.press_callout_wire(pixel, self.mapToScene(pixel)):
                return
            links = self.board.lopa_links_at(pixel)
            if links:
                origin = self.board.source_card(links[0]).mapToScene(QPointF(*links[0]["point"]))
                self.pin_drag = links, self.mapToScene(pixel) - origin, self.board.edit_state()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                return
            card = self.board.card_at(pixel)
            if card is None or card.entry["id"] == self.board.model["lopa"]:
                wire = self.board.wire_at(pixel)
                if wire is not None:
                    if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                        self.board.scene.clearSelection()
                    wire.setSelected(True)
                    return
            if any(item.flags() & ITEM.ItemIsMovable for item in self.items(pixel)):
                self.drag_start = self.board.edit_state()
        super().mousePressEvent(event)
        grabbed = self.board.scene.mouseGrabberItem()
        if (event.button() == LEFT and isinstance(grabbed, Card) and grabbed.isSelected()
                and grabbed.flags() & ITEM.ItemIsMovable):
            roots = [item for item in self.board.scene.selectedItems()
                     if isinstance(item, Card) and item.flags() & ITEM.ItemIsMovable]
            cards = self.board.dragged_cards(roots)
            origins = {item: item.mapToScene(QPointF()) for item in cards}
            start = self.mapToScene(event.position().toPoint())
            rect = grabbed.path().boundingRect()
            clicked = grabbed.mapFromScene(start)
            corner = QPointF(rect.left() if clicked.x() < rect.center().x() else rect.right(),
                             rect.top() if clicked.y() < rect.center().y() else rect.bottom())
            self.photo_drag = (start, origins, grabbed.mapToScene(corner), False)

    def brush_ring_radius(self):
        """Screen radius of the brush outline for the current tool and size."""
        width = self.board.draw_width
        return max(2.0, width * 1.5 + 6) if self.board.draw_kind == "eraser" else max(2.0, width / 2)

    def leaveEvent(self, event):
        self.brush_pos = None
        self.viewport().update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        if self.board.label_drag is not None:
            self.board.move_label_drag(self.mapToScene(event.position().toPoint()))
            return
        if self.board.mode == "draw":
            self.brush_pos = event.position()
            self.viewport().update()
        if self.board.inline_note is not None and self.scene().mouseGrabberItem() is self.board.inline_note[1]:
            QGraphicsView.mouseMoveEvent(self, event)
            return
        if self.board.crop_drag is not None:
            self.board.crop_move(self.mapToScene(event.position().toPoint()))
            return
        if self.right_drag is not None:
            start, origin, opacity, translucent, moved = self.right_drag
            offset = event.globalPosition().toPoint() - start
            if moved or offset.manhattanLength() >= QApplication.startDragDistance():
                if translucent:
                    self.board.show_opacity(opacity + offset.x() / 400)
                else:
                    board = self.board
                    if board.isMaximized():
                        # un-maximize like a title-bar drag: keep the cursor at the same relative spot
                        fraction = (start.x() - board.x()) / max(1, board.width())
                        grab_y = max(10, min(start.y() - board.y(), 60))
                        board.restore_from_maximized()
                        origin = start - QPoint(round(board.width() * fraction), grab_y)
                    board.move(origin + offset)
                self.right_drag = (start, origin, opacity, translucent, True)
            return
        if self.opacity_drag is not None:
            start, opacity = self.opacity_drag
            self.board.show_opacity(opacity + (event.globalPosition().toPoint() - start).x() / 400)
            return
        if self.pan is not None:
            button, last, moved = self.pan
            delta = event.position() - last
            if not moved and not delta.isNull():
                self.board.remember_view()
                moved = True
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(delta.y()))
            self.pan = (button, event.position(), moved)
            return
        point = self.mapToScene(event.position().toPoint())
        if self.board.callout_curve_drag is not None:
            self.board.move_callout_curve(point)
            return
        if self.board.mode == "callout":
            self.board.preview_callout(point, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            return
        if self.transform_drag is not None:
            self.update_transform(point)
            return
        if self.photo_drag is not None:
            start, origins, corner, moved = self.photo_drag
            delta = point - start
            if moved or delta.manhattanLength() * self.transform().m11() >= QApplication.startDragDistance():
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    delta = QPointF(delta.x(), 0) if abs(delta.x()) >= abs(delta.y()) else QPointF(0, delta.y())
                delta = self.board.snap_point(corner + delta) - corner
                self.board.place_cards({card: pos + delta for card, pos in origins.items()})
                self.photo_drag = (start, origins, corner, True)
            return
        if self.board.drawing is not None:
            self.board.extend_drawing(point, self.angle_snap(event))
            return
        if self.board.measuring is not None:
            self.board.extend_measurement(point)
            return
        if self.pin_drag is not None:
            links, offset, _ = self.pin_drag
            self.board.move_lopa_pin(links, self.mapToScene(event.position().toPoint()) - offset)
            return
        if self.board.pending is not None and self.board.guide.isVisible():
            self.board.update_guide(self.mapToScene(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == LEFT and self.board.label_drag is not None:
            self.board.finish_label_drag()
            return
        if self.board.inline_note is not None and self.scene().mouseGrabberItem() is self.board.inline_note[1]:
            QGraphicsView.mouseReleaseEvent(self, event)
            return
        if event.button() == LEFT and self.board.crop_drag is not None:
            self.board.crop_release(self.mapToScene(event.position().toPoint()))
            return
        if (event.button() == RIGHT and self.right_drag is None and self.board.inline_note is not None
                and self.board.note_editor_contains(self.mapToScene(event.position().toPoint()))):
            self.board.show_text_menu(event.globalPosition().toPoint())
            return
        if event.button() == RIGHT:
            if self.right_drag is not None:
                _, _, _, translucent, moved = self.right_drag
                self.right_drag = None
                if not moved and not translucent:
                    self.board.show_commands(event.position().toPoint(), event.globalPosition().toPoint())
                if moved and translucent:
                    self.board.store_opacity()
            return
        if self.opacity_drag is not None and event.button() == LEFT:
            self.opacity_drag = None
            self.board.store_opacity()
            return
        if self.pan is not None and event.button() == self.pan[0]:
            self.pan = None
            self.setCursor(Qt.CursorShape.BlankCursor if self.board.mode == "draw" else
                           Qt.CursorShape.CrossCursor if self.board.mode else Qt.CursorShape.ArrowCursor)
            return
        if event.button() == LEFT and self.board.callout_curve_drag is not None:
            self.board.finish_callout_curve(self.mapToScene(event.position().toPoint()))
            return
        if event.button() == LEFT and self.board.mode == "callout":
            pixel = event.position().toPoint()
            self.board.release_callout(self.mapToScene(pixel), self.board.card_at(pixel),
                                       bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            return
        if event.button() == LEFT and self.transform_drag is not None:
            kind, _, _, _, _, before = self.transform_drag
            self.transform_drag = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            label = {"resize": tr("Масштабувати фото"), "resize_horizontal": tr("Масштабувати фото"), "rotate": tr("Повернути фото"),
                     "snap_rotate": tr("Повернути фото"), "flip": tr("Віддзеркалити фото")}[kind]
            self.board.record_edit(before, label)
            return
        if event.button() == LEFT and self.photo_drag is not None:
            self.photo_drag = None
        if event.button() == LEFT and self.board.drawing is not None:
            self.board.finish_drawing(self.mapToScene(event.position().toPoint()), self.angle_snap(event))
            return
        if event.button() == LEFT and self.board.measuring is not None:
            self.board.finish_measurement(self.mapToScene(event.position().toPoint()))
            return
        if event.button() == LEFT and self.pin_drag is not None:
            _, _, before = self.pin_drag
            self.pin_drag = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.board.record_edit(before, tr("Перемістити точку LOPA"))
            return
        super().mouseReleaseEvent(event)
        if event.button() == LEFT and self.drag_start is not None:
            before, self.drag_start = self.drag_start, None
            self.board.record_edit(before, tr("Перемістити елементи"))

    @staticmethod
    def angle_snap(event):
        return bool(event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

    def mouseDoubleClickEvent(self, event):
        if self.board.inline_note is not None:
            QGraphicsView.mouseDoubleClickEvent(self, event)
            return
        if self.board.mode == "callout" and event.button() == LEFT:
            self.mousePressEvent(event)
            return
        if not self.board.mode and event.button() == LEFT:
            pixel = event.position().toPoint()
            camera = self.board.card_at(pixel, ("drawing",))
            if camera is not None and (camera.entry.get("camera") or camera.entry.get("label")):
                self.board.edit_camera_label(camera)
                return
            card = self.board.card_at(pixel, ("image", "note"))
            if card is not None and card.flags() & ITEM.ItemIsSelectable:
                if card.entry["type"] == "note":
                    self.board.edit_note(card=card)
                else:
                    self.board.preview(card)
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if event.reason() == event.Reason.Keyboard:
            self.board.show_commands(event.pos(), event.globalPos())
        event.accept()

    def grid_step(self):
        step = self.board.grid["step"]
        while step * self.transform().m11() < 14:
            step *= 2
        return step

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        style = self.board.grid["style"]
        if style == "none":
            return
        step = self.grid_step()
        xs = range(math.floor(rect.left() / step) * step, math.ceil(rect.right() / step) * step + 1, step)
        ys = range(math.floor(rect.top() / step) * step, math.ceil(rect.bottom() / step) * step + 1, step)
        grid = self.board.grid
        if style == "lines":
            pen = QPen(QColor(grid["line_color"]), grid["line_width"])
        else:
            pen = QPen(QColor(grid["dot_color"]), grid["dot_size"])
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        if style == "lines":
            painter.drawLines([QLineF(x, rect.top(), x, rect.bottom()) for x in xs] +
                              [QLineF(rect.left(), y, rect.right(), y) for y in ys])
        else:
            painter.drawPoints([QPointF(x, y) for y in ys for x in xs])

    def begin_transform(self, kind, start, pivot=None, corner=None):
        photos = self.board.selected_transformables()
        if not photos:
            return
        if pivot is None:
            pivot = self.board.photo_bounds(photos).center()
        vector = (corner if corner is not None else start) - pivot
        matrices = {card: card.sceneTransform() for card in photos}
        self.transform_drag = (kind, start, pivot, vector, matrices, self.board.edit_state())
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def update_transform(self, point):
        kind, start, pivot, vector, matrices, _ = self.transform_drag
        delta = (point - start) * self.transform().m11()
        if kind in ("resize", "resize_horizontal"):
            length = QPointF.dotProduct(vector, vector)
            ratio = (math.exp(max(-3, min(3, delta.x() / 160))) if kind == "resize_horizontal"
                     else 1 + QPointF.dotProduct(point - start, vector) / max(length, 1e-6))
            scale = max(.05, min(20, ratio))
            transform = QTransform.fromScale(scale, scale)
        elif kind == "flip":
            horizontal = abs(delta.x()) >= abs(delta.y())
            active = delta.manhattanLength() >= QApplication.startDragDistance()
            transform = QTransform.fromScale(-1 if active and horizontal else 1,
                                             -1 if active and not horizontal else 1)
        else:
            current = point - pivot
            angle = (math.degrees(math.atan2(current.y(), current.x()) - math.atan2(vector.y(), vector.x()))
                     if vector.manhattanLength() * self.transform().m11() >= 6 else delta.x() / 2)
            if kind == "snap_rotate":
                angle = round(angle / 45) * 45
            transform = QTransform().rotate(angle)
        self.board.apply_photo_transform(matrices, pivot, transform)

    def resize_handles(self):
        photos = self.board.selected_transformables()
        if not photos or self.board.mode or self.board.inline_note is not None:
            return []
        bounds = self.board.photo_bounds(photos)
        corners = [bounds.topLeft(), bounds.topRight(), bounds.bottomRight(), bounds.bottomLeft()]
        if (self.mapFromScene(corners[0]) - self.mapFromScene(corners[2])).manhattanLength() < 25:
            return []
        middles = [(corners[i] + corners[(i + 1) % 4]) / 2 for i in range(4)]
        return ([(corner, corners[(i + 2) % 4]) for i, corner in enumerate(corners)]
                + [(middle, middles[(i + 2) % 4]) for i, middle in enumerate(middles)])

    def resize_handle_at(self, pixel):
        for corner, opposite in self.resize_handles():
            if (self.mapFromScene(corner) - pixel).manhattanLength() <= 9:
                return corner, opposite
        return None

    def rotate_handle(self):
        """Scene point of the round rotation handle above the selection (screen distance 26 px)."""
        handles = self.resize_handles()
        if not handles:
            return None
        top = handles[4][0]
        return self.mapToScene(self.mapFromScene(top) - QPoint(0, 26))

    def rotate_handle_at(self, pixel):
        point = self.rotate_handle()
        return point is not None and (self.mapFromScene(point) - pixel).manhattanLength() <= 11

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if (self.board.mode == "draw" and not self.board.picking and getattr(self, "brush_pos", None) is not None
                and self.pan is None):
            zoom = self.transform().m11()
            center = self.mapToScene(self.brush_pos.toPoint())
            radius = self.brush_ring_radius() / zoom
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for color, width in ((QColor(0, 0, 0, 150), 2.6), (QColor(255, 255, 255, 230), 1.1)):
                pen = QPen(color, width / zoom)
                painter.setPen(pen)
                painter.drawEllipse(center, radius, radius)
            painter.setPen(QPen(QColor(255, 255, 255, 230), 1.6 / zoom))
            painter.drawPoint(center)
            painter.restore()
        if self.board.mode == "ruler":
            self.draw_measurements(painter)
        handles = self.resize_handles()
        if handles:
            painter.save()
            zoom = self.transform().m11()
            pen = QPen(QColor("#58d9ae"), 1 / zoom, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if len(self.board.selected_transformables()) > 1:
                painter.drawRect(QRectF(handles[0][0], handles[2][0]).normalized())
            rotate = self.rotate_handle()
            painter.drawLine(handles[4][0], rotate)
            painter.setPen(QPen(QColor("#142823"), 1 / zoom))
            painter.setBrush(QColor("#58d9ae"))
            radius = 3.5 / zoom
            for index, (point, _) in enumerate(handles):
                if index < 4:
                    painter.drawRect(QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius))
                else:
                    painter.drawEllipse(point, radius, radius)
            painter.drawEllipse(rotate, radius * 1.3, radius * 1.3)
            painter.restore()

    def draw_measurements(self, painter):
        measurements = self.board.measurements
        if self.board.measuring is not None:
            measurements = measurements[-1:] + [self.board.measuring]
        if not measurements:
            return
        painter.save()
        mapping = painter.worldTransform()
        painter.resetTransform()
        metrics = painter.fontMetrics()
        for index, (start, end, _) in enumerate(measurements):
            color = QColor("#ffd166" if index == len(measurements) - 1 else "#63b8ff")
            first, last = mapping.map(start), mapping.map(end)
            painter.setPen(QPen(QColor("#181c22"), 4))
            painter.drawLine(first, last)
            painter.setPen(QPen(color, 1.5))
            painter.drawLine(first, last)
            painter.setBrush(color)
            for point in (first, last):
                painter.drawEllipse(point, 3, 3)
            text = self.board.measurement_label(measurements, index)
            width = metrics.horizontalAdvance(text) + 14
            height = metrics.height() + 8
            center = (first + last) / 2
            x = max(0, min(center.x() - width / 2, self.viewport().width() - width))
            y = center.y() - height - 10 if index == 0 else center.y() + 10
            y = max(0, min(y, self.viewport().height() - height))
            label = QRectF(x, y, width, height)
            painter.setBrush(QColor("#181c22"))
            painter.drawRoundedRect(label, 4, 4)
            painter.setPen(color)
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()

    def dragEnterEvent(self, event):
        if self.board.accepts_mime(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self.board.accepts_mime(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        mime = event.mimeData()
        center = self.mapToScene(event.position().toPoint())
        files = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
        if len(files) == 1 and Path(files[0]).suffix.lower() in (".pur", ".lopaboard"):
            self.board.open_path(files[0])
        elif files:
            self.board.add_images(files, center)
        else:
            self.board.drop_mime(mime, center)
        event.acceptProposedAction()


class OpenJob(QThread):
    done = Signal(object, str)
    failed = Signal(str)

    def __init__(self, filename):
        super().__init__()
        self.filename = filename

    def run(self):
        try:
            path = Path(self.filename)
            if path.suffix.lower() == ".pur":
                self.done.emit(read_pur(path), "")
            else:
                self.done.emit(read_project(path), str(path))
        except Exception as error:
            self.failed.emit(str(error))


class FloatingPalette(QToolBar):
    """Tool palette that floats over the board next to the cursor; drag its empty area to move it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.drag = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)  # a normal arrow over the palette, not the brush

    def enterEvent(self, event):
        view = self.parentWidget()
        view.brush_pos = None  # hide the brush outline while the pointer is on the palette
        view.viewport().update()
        # the board hides the system cursor while drawing; force a normal arrow over the palette
        if not getattr(self, "arrow_forced", False):
            QApplication.setOverrideCursor(Qt.CursorShape.ArrowCursor)
            self.arrow_forced = True
        super().enterEvent(event)

    def release_arrow(self):
        if getattr(self, "arrow_forced", False):
            QApplication.restoreOverrideCursor()
            self.arrow_forced = False

    def leaveEvent(self, event):
        self.release_arrow()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.release_arrow()
        super().hideEvent(event)

    def place_near(self, global_point):
        area = self.parentWidget().rect()
        self.adjustSize()
        size = self.sizeHint()
        self.resize(size)
        point = self.parentWidget().mapFromGlobal(global_point)
        if not area.contains(point):
            point = QPoint(area.center().x(), area.bottom() - size.height() // 2 - 30)
            x, y = point.x() - size.width() // 2, point.y()
        else:
            gap = 24
            x = point.x() + gap if point.x() + gap + size.width() <= area.right() else point.x() - gap - size.width()
            y = point.y() + gap if point.y() + gap + size.height() <= area.bottom() else point.y() - gap - size.height()
        x = min(max(x, 8), max(8, area.right() - size.width() - 8))
        y = min(max(y, 8), max(8, area.bottom() - size.height() - 8))
        self.move(x, y)
        self.raise_()

    def mousePressEvent(self, event):
        if event.button() == LEFT:
            self.drag = event.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            area = self.parentWidget().rect()
            point = event.globalPosition().toPoint() - self.drag
            self.move(min(max(point.x(), 0), max(0, area.right() - self.width())),
                      min(max(point.y(), 0), max(0, area.bottom() - self.height())))
        event.accept()

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        event.accept()


class BoardEdit(QUndoCommand):
    def __init__(self, board, label, before, after):
        super().__init__(label)
        self.board = board
        self.before, self.after = before, after
        self.first_redo = True

    def undo(self):
        self.board.restore_edit(self.before)
        self.board.schedule_recovery()

    def redo(self):
        if self.first_redo:
            self.first_redo = False
        else:
            self.board.restore_edit(self.after)
            self.board.schedule_recovery()


class WindowGrip(QWidget):
    def __init__(self, board, column, row):
        super().__init__(board)
        self.column, self.row = column, row
        self.drag = None
        cursor = (Qt.CursorShape.SizeHorCursor if row == 0 else
                  Qt.CursorShape.SizeVerCursor if column == 0 else
                  Qt.CursorShape.SizeFDiagCursor if column == row else
                  Qt.CursorShape.SizeBDiagCursor)
        self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() == LEFT:
            if self.parentWidget().isMaximized():
                self.parentWidget().restore_from_maximized()
            self.drag = event.globalPosition().toPoint(), self.parentWidget().geometry()
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        board = self.parentWidget()
        start, bounds = self.drag
        delta = event.globalPosition().toPoint() - start
        minimum = board.minimumSize().expandedTo(board.minimumSizeHint())
        width = min(board.maximumWidth(), max(minimum.width(), bounds.width() + self.column * delta.x()))
        height = min(board.maximumHeight(), max(minimum.height(), bounds.height() + self.row * delta.y()))
        x = bounds.x() + (bounds.width() - width if self.column < 0 else 0)
        y = bounds.y() + (bounds.height() - height if self.row < 0 else 0)
        board.setGeometry(x, y, width, height)

    def mouseReleaseEvent(self, event):
        if event.button() == LEFT:
            self.drag = None
        else:
            event.ignore()


class WindowTitleStrip(QWidget):
    def __init__(self, board):
        super().__init__(board)
        self.start = None
        self.offset = None

    def mousePressEvent(self, event):
        if event.button() == LEFT:
            self.start = event.globalPosition().toPoint()
            self.offset = None
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if self.start is None:
            return
        board = self.parentWidget()
        position = event.globalPosition().toPoint()
        if self.offset is None:
            if (position - self.start).manhattanLength() < QApplication.startDragDistance():
                return
            self.offset = board.mapFromGlobal(self.start)
            if board.isMaximized():
                fraction = self.offset.x() / max(1, board.width())
                board.restore_from_maximized()
                self.offset.setX(round(board.width() * fraction))
        board.move(position - self.offset)

    def mouseReleaseEvent(self, event):
        if event.button() == LEFT:
            self.start = self.offset = None
        else:
            event.ignore()

    def mouseDoubleClickEvent(self, event):
        if event.button() == LEFT:
            self.start = self.offset = None
            self.parentWidget().toggle_maximized()
        else:
            event.ignore()


class NoteTextItem(QGraphicsTextItem):
    """Text of a note on the board; becomes editable right where it is drawn."""

    def __init__(self, board):
        super().__init__()
        self.board = board

    def keyPressEvent(self, event):
        control = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if event.key() == Qt.Key.Key_Escape:
            self.board.finish_note(commit=False)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and control:
            self.board.finish_note()
        elif control and event.key() == Qt.Key.Key_M:
            self.board.dictate()
        elif control and event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.board.note_font_step(1)
        elif control and event.key() == Qt.Key.Key_Minus:
            self.board.note_font_step(-1)
        else:
            super().keyPressEvent(event)


class BoardWindow(NoteFormat, ClipboardItems, ExtraFeatures, PureRefActions, QMainWindow):
    def __init__(self):
        super().__init__()
        self.model = new_project()
        self.cards, self.link_items, self.cache = {}, {}, {}
        self.grid = GRID_DEFAULTS.copy()  # replaced by the saved app-wide grid right after QSettings is created
        self.filename = ""
        self.changed = False
        self.unsaved_import = False
        self.history = QUndoStack(self)
        self.history.setUndoLimit(60)
        self.history.cleanChanged.connect(self.sync_dirty)
        self.loading = False
        self.job = None
        self.mode = ""
        self.picking = False
        self.label_drag = None
        self.pending = None
        self.callout_draft = None
        self.callout_sizing = False
        self.callout_rebind = None
        self.callout_curve_drag = None
        self.callout_shape = "arrow"
        self.callout_style = CALLOUT_STYLE.copy()
        self.drawing = None
        self.erasing = None
        self.camera_edit = None
        self.measuring = None
        self.measurements = []
        self.inline_note = None
        self.view_history = []
        self.view_forward = []
        self.tier_timer = QTimer(self)
        self.tier_timer.setSingleShot(True)
        self.tier_timer.setInterval(180)
        self.tier_timer.timeout.connect(self.refresh_tiers)
        self.tier_watch = QTimer(self)
        self.tier_watch.setInterval(250)
        self.tier_watch.timeout.connect(self.watch_view)
        self.tier_watch.start()
        self.wheel_burst = QTimer(self)
        self.wheel_burst.setSingleShot(True)
        self.wheel_burst.setInterval(275)
        self.scene = QGraphicsScene(self)
        self.scene.setBackgroundBrush(QColor(theme.CANVAS))
        self.view = BoardView(self)
        self.setCentralWidget(self.view)
        for scrollbar in (self.view.horizontalScrollBar(), self.view.verticalScrollBar()):
            scrollbar.valueChanged.connect(self.position_note_editor)
        self.scene.selectionChanged.connect(self.view.viewport().update)
        self.scene.selectionChanged.connect(self.refresh_photo_actions)
        self.make_note_bar()
        self.resize(1280, 800)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.settings = QSettings("ClearRef", "ClearRef")
        self.note_font = QTextDocument().defaultFont()
        self.grid = grid_settings.load(self.settings)
        self.apply_canvas_color(self.settings.value("canvas_color", theme.CANVAS, type=str))
        kind = self.settings.value("draw/kind", "free", type=str)
        self.draw_kind = kind if kind in ("free", "line", "circle", "square", "cross", "arrow", "camera", "eraser") else "free"
        self.draw_width = min(max(self.settings.value("draw/width", 3, type=int), 1), 40)
        self.draw_color = self.settings.value("draw/color", "", type=str) or None
        self.draw_fill = self.settings.value("draw/fill", "", type=str) or None
        self.draw_fill_opacity = min(max(self.settings.value("draw/fill_opacity", fill_panel.DEFAULT_OPACITY, type=int), 5), 100)
        ui_size = self.settings.value("interface_font_size", 0, type=int)
        if ui_size > 0:
            self.set_interface_font_size(ui_size)
        if not self.settings.contains("opacity"):
            legacy = QSettings("CabinBoard", "CabinBoard")
            self.settings.setValue("opacity", legacy.value("opacity", 1.0))
        set_language(self.settings.value("language", "uk"))
        self.recovery_dir = Path(os.environ.get("LOCALAPPDATA") or
                                 QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)) / "ClearRef" / "Autosave"
        self.recovery_id = uuid.uuid4().hex[:12]
        self.recovery_source = ""
        self.recovering = False
        self.recovery_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clearref-autosave")
        self.recovery_future = None
        self.recovery_pending = False
        self.recovery_timer = QTimer(self)
        self.recovery_timer.setSingleShot(True)
        self.recovery_timer.setInterval(2500)
        self.recovery_timer.timeout.connect(self.run_recovery)
        self.recovery_poll = QTimer(self)
        self.recovery_poll.setInterval(250)
        self.recovery_poll.timeout.connect(self.poll_recovery)
        self.open_action = self.action("Відкрити", self.open_dialog, "Ctrl+O")
        self.save_action = self.action("Зберегти", self.save, "Ctrl+S")
        self.save_as_action = self.action("Зберегти як", lambda: self.save(True), "Ctrl+Shift+S")
        self.add_action = self.action("Додати фото", self.add_dialog, "Ctrl+I")
        self.paste_action = self.action("Вставити", self.paste_image, QKeySequence.StandardKey.Paste)
        self.copy_action = self.action("Копіювати", self.copy_items, QKeySequence.StandardKey.Copy)
        self.undo_action = self.action("Скасувати дію", self.history.undo, "Ctrl+Z")
        self.redo_action = self.action("Повторити дію", self.history.redo, "Ctrl+Y")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.history.canUndoChanged.connect(self.refresh_history_actions)
        self.history.canRedoChanged.connect(self.refresh_history_actions)
        self.refresh_history_actions()
        self.lopa_action = self.action("Позначити LOPA", self.choose_lopa, "L", True)
        self.lock_action = self.action("Блок. LOPA", self.set_lopa_lock, "K", True)
        self.lock_action.setToolTip(tr("Заблокувати виділення та перетягування LOPA (K)"))
        self.lock_action.setEnabled(False)
        self.link_action = self.action("Зв’язок", self.choose_link, "C", True)
        self.callout_action = self.action("Виноска", self.choose_callout, "V", True)
        self.color_action = self.action("Колір ліній", self.color_dialog)
        self.note_action = self.action("Нотатка", self.choose_note, "N", True)
        self.draw_action = self.action("Малювати", self.choose_draw, "D", True)
        self.picker_action = self.action("Піпетка", self.start_picking, "P")
        self.ruler_action = self.action("Лінійка", self.choose_ruler, "R", True)
        self.fit_action = self.action("Уся дошка", self.fit_board, "Home")
        self.focus_action = self.action("До LOPA", self.focus_lopa, "F")
        self.delete_action = self.action("Видалити виділене", self.delete_selection, "Del")
        self.escape_action = self.action("Скасувати режим / зняти виділення", self.escape, "Esc")
        self.selection_mode_action = self.action("Режим вибору", self.selection_mode, "Q")
        self.flip_x_action = self.action("Віддзеркалити по горизонталі", lambda: self.flip_photos(True), "Alt+Shift+H")
        self.flip_y_action = self.action("Віддзеркалити по вертикалі", lambda: self.flip_photos(False), "Alt+Shift+V")
        self.grid_action = self.action("Показати / сховати сітку", self.toggle_grid, "G")
        self.select_action = self.action("Виділити все", self.select_all, "Ctrl+A")
        self.fit_action.setShortcuts([QKeySequence("Ctrl+Space"), QKeySequence("Home")])
        self.open_action.setShortcuts([QKeySequence("Ctrl+L"), QKeySequence("Ctrl+O")])
        self.note_action.setShortcuts([QKeySequence("Ctrl+N"), QKeySequence("N")])
        self.draw_action.setShortcuts([QKeySequence("Ctrl+Shift+D"), QKeySequence("D")])
        self.stay_on_top_action = self.action("Поверх усіх вікон", self.set_stay_on_top, "Ctrl+Shift+A", True)
        stay_on_top = self.settings.value("stay_on_top", False, type=bool)
        self.stay_on_top_action.setChecked(stay_on_top)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, stay_on_top)
        self.minimize_action = self.action("Згорнути", self.showMinimized, "Ctrl+M")
        self.maximize_action = self.action("Розгорнути / відновити", self.toggle_maximized, "Ctrl+F")
        self.close_action = self.action("Закрити", self.close, "Ctrl+Q")
        self.opacity_up = self.action("Збільшити непрозорість", lambda: self.change_opacity(.1), "Ctrl+Shift+=")
        self.opacity_up.setShortcuts([QKeySequence("Ctrl+Shift+="), QKeySequence("Ctrl+Shift++")])
        self.opacity_down = self.action("Зменшити непрозорість", lambda: self.change_opacity(-.1), "Ctrl+Shift+-")
        self.align_actions = {}
        for key, title, axis, edge in (
            ("Ctrl+Left", "Ліві краї", "x", "left"), (None, "Центри за X", "x", "center"),
            ("Ctrl+Right", "Праві краї", "x", "right"), ("Ctrl+Up", "Верхні краї", "y", "top"),
            (None, "Центри за Y", "y", "center"), ("Ctrl+Down", "Нижні краї", "y", "bottom"),
        ):
            self.align_actions[title] = self.action(title, lambda a=axis, e=edge: self.align_photos(a, e), key)
        self.focus_items_action = self.action("Наблизити виділене", self.focus_selected, "Space")
        self.zoom_in_action = self.action("Збільшити масштаб полотна", lambda: self.zoom_step(1.16), "Ctrl++")
        self.zoom_in_action.setShortcuts([QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")])
        self.zoom_out_action = self.action("Зменшити масштаб полотна", lambda: self.zoom_step(1 / 1.16), "Ctrl+-")
        self.zoom_reset_action = self.action("Масштаб полотна 100%", self.reset_zoom, "Ctrl+0")
        self.previous_view_action = self.action("Попередній вигляд", self.previous_view, "Shift+Z")
        self.next_view_action = self.action("Наступний вигляд", self.next_view, "Shift+Y")
        self.make_pureref_actions()
        self.make_title_strip()
        self.setup_updates()
        self.setup_extra_features()
        self.assign_icons()
        self.window_grips = [WindowGrip(self, x, y) for y in (-1, 0, 1) for x in (-1, 0, 1) if x or y]
        self.make_draw_palette()
        self.make_callout_palette()
        self.refresh_photo_actions()
        self.statusBar().setStyleSheet("QStatusBar {background:#212121; color:#9a9a9a; padding:3px 6px;}")
        self.reset_scene()
        self.update_title()
        self.statusBar().showMessage(tr("Відкрий .pur або перетягни файл у вікно. Правий клік — меню. Правий перетяг — вікно. Середня кнопка — панорама. Коліщатко — зум."))

    def action(self, text, callback, shortcut=None, check=False):
        action = QAction(tr(text), self)
        action.setProperty("sourceText", text)
        action.setCheckable(check)
        action.triggered.connect(callback if check else lambda checked=False: callback())
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        self.addAction(action)
        return action

    def make_pureref_actions(self):
        """PureRef-compatible commands and shortcuts (see pureref_actions.py)."""
        self.open_action.setShortcuts([QKeySequence("Ctrl+O"), QKeySequence("Ctrl+L")])
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        self.new_action = self.action("Нова дошка", self.new_board, "Ctrl+K")
        self.recent_action = self.action("Відкрити останню", self.open_most_recent, "Ctrl+Shift+L")
        self.export_scene_action = self.action("Полотно як зображення…", self.export_scene, "Ctrl+E")
        self.export_selection_action = self.action("Виділене як зображення…", lambda: self.export_scene(True), "Ctrl+Shift+E")
        self.export_images_action = self.action("Виділені фото у папку…", self.export_images, "Ctrl+Shift+I")
        self.export_all_images_action = self.action("Усі фото у папку…", lambda: self.export_images(False), "Ctrl+Alt+I")
        self.normalize_actions = [
            self.action("Висота", lambda: self.normalize_photos("height"), "Ctrl+Alt+Left"),
            self.action("Ширина", lambda: self.normalize_photos("width"), "Ctrl+Alt+Right"),
            self.action("Розмір", lambda: self.normalize_photos("size"), "Ctrl+Alt+Up"),
            self.action("Масштаб", lambda: self.normalize_photos("scale"), "Ctrl+Alt+Down"),
        ]
        self.arrange_actions = [
            self.action("Оптимально", lambda: self.arrange_photos("optimal"), "Ctrl+P"),
            self.action("За назвою", lambda: self.arrange_photos("name"), "Ctrl+Alt+N"),
            self.action("За порядком додавання", lambda: self.arrange_photos("added"), "Ctrl+Alt+A"),
            self.action("Випадково", lambda: self.arrange_photos("random"), "Ctrl+Alt+R"),
        ]
        self.stack_action = self.action("Скласти стосом", self.stack_photos, "Ctrl+Alt+S")
        self.front_action = self.action("На передній план", lambda: self.change_layer(True), "Up")
        self.back_action = self.action("На задній план", lambda: self.change_layer(False), "Down")
        self.forward_action = self.action("На шар вище", lambda: self.step_layer(True), "PgUp")
        self.backward_action = self.action("На шар нижче", lambda: self.step_layer(False), "PgDown")
        self.reset_transform_action = self.action("Скинути трансформацію", self.reset_transform, "Ctrl+Shift+T")
        self.grayscale_action = self.action("Чорно-біле", self.toggle_grayscale, "Alt+G")
        self.locked_action = self.action("Заблокувати / розблокувати", self.toggle_locked, "Alt+L")
        self.next_image_action = self.action("Наступне фото", lambda: self.focus_neighbor_image(1), "Right")
        self.previous_image_action = self.action("Попереднє фото", lambda: self.focus_neighbor_image(-1), "Left")
        self.help_action = self.action("Довідка", self.show_help, "Ctrl+H")
        self.restart_action = self.action("Перезапустити ClearRef", self.request_restart)
        self.passthrough_action = self.action("Крізь вікно (кліки проходять наскрізь)", self.set_passthrough, "Ctrl+T", True)
        self.crop_action = self.action("Обрізати…", self.start_crop, "Ctrl+Alt+Shift+C")
        self.reset_crop_action = self.action("Скинути обрізання", self.reset_crop, "Ctrl+Shift+C")

    def assign_icons(self):
        pairs = {
            "help_action": "help", "undo_action": "undo", "redo_action": "redo", "copy_action": "copy",
            "paste_action": "paste", "note_action": "note", "draw_action": "draw", "picker_action": "picker", "new_action": "new",
            "close_action": "close", "open_action": "open", "save_action": "save", "save_as_action": "save",
            "add_action": "import", "recent_action": "recent", "export_scene_action": "export",
            "export_selection_action": "export", "export_images_action": "export",
            "export_all_images_action": "export", "fit_action": "fit", "focus_items_action": "focus",
            "zoom_in_action": "zoom_in", "zoom_out_action": "zoom_out", "zoom_reset_action": "zoom_in",
            "previous_view_action": "reset", "next_view_action": "reset", "next_image_action": "next", "previous_image_action": "previous",
            "grid_action": "grid", "select_action": "select", "delete_action": "delete",
            "escape_action": "escape", "selection_mode_action": "mode", "ruler_action": "ruler",
            "lopa_action": "target", "lock_action": "lock", "link_action": "link", "callout_action": "callout",
            "color_action": "palette", "focus_action": "focus", "stay_on_top_action": "pin",
            "opacity_up": "opacity", "opacity_down": "opacity", "minimize_action": "minimize",
            "maximize_action": "maximize", "stack_action": "stack", "front_action": "front",
            "back_action": "back", "reset_transform_action": "reset", "grayscale_action": "grayscale",
            "locked_action": "lock", "flip_x_action": "flip_h", "flip_y_action": "flip_v",
            "restart_action": "restart", "passthrough_action": "mode", "crop_action": "crop",
            "reset_crop_action": "reset",
        }
        for attribute, name in pairs.items():
            action = getattr(self, attribute, None)
            if action is not None:
                action.setIcon(theme.icon(name))
                action.setIconVisibleInMenu(True)
        for action in self.normalize_actions:
            action.setIcon(theme.icon("normalize"))
        for action in self.arrange_actions:
            action.setIcon(theme.icon("arrange"))
        for action in self.align_actions.values():
            action.setIcon(theme.icon("align"))

    @staticmethod
    def submenu(parent, title, icon_name):
        child = parent.addMenu(theme.icon(icon_name), tr(title))
        return child

    def show_commands(self, pixel, global_pos):
        if self.loading:
            return
        precise = self.precise_callout_at(pixel)
        if precise is None:
            precise = next((link for link in self.model["links"] if "target_point" in link
                            and link["id"] in self.link_items and self.link_items[link["id"]][0].isSelected()), None)
        card = self.card_at(pixel, ("image", "note", "drawing"))
        if precise is not None:
            self.select_callout(precise)
        elif card is not None and card.flags() & ITEM.ItemIsSelectable and not card.isSelected():
            self.scene.clearSelection()
            card.setSelected(True)
        elif card is None or card.entry["id"] == self.model["lopa"]:
            wire = self.wire_at(pixel)
            if wire is not None and not wire.isSelected():
                self.scene.clearSelection()
                wire.setSelected(True)
        menu = QMenu(self)
        if precise is not None:
            self.add_callout_commands(menu, precise)
            menu.addSeparator()
        selected = bool(self.selected_transformables())
        any_selected = bool(self.selected_cards())
        images_selected = bool(self.selected_cards(("image",)))

        # Block 0: saving, always first
        menu.addActions([self.save_action, self.save_as_action])
        export = self.submenu(menu, "Експорт", "export")
        export.addActions([self.export_scene_action, self.export_selection_action])
        export.addSeparator()
        export.addActions([self.export_images_action, self.export_all_images_action])
        self.export_selection_action.setEnabled(any_selected)
        self.export_images_action.setEnabled(images_selected)
        exportable = card if card is not None and card.entry["type"] == "image" else None
        if exportable is None and len(self.selected_photos()) == 1:
            exportable = self.selected_photos()[0]
        if exportable is not None:
            export.addSeparator()
            export.addAction(theme.icon("export"), tr("Зберегти фото з розміткою як PNG…"),
                             lambda: self.export_annotated_photo(exportable))
        menu.addSeparator()

        # Block 1: hierarchy (ClearRef links)
        links = self.submenu(menu, "Ієрархія: LOPA і зв’язки", "hierarchy")
        links.addActions([self.lopa_action, self.lock_action, self.focus_action])
        links.addSeparator()
        links.addActions([self.link_action, self.callout_action, self.color_action])
        links.addSeparator()
        links.addAction(theme.icon("delete"), tr("Видалити виділені зв’язки"), self.delete_links)
        menu.addSeparator()

        # Block 3: clipboard and quick creation
        menu.addActions([self.copy_action, self.paste_action, self.note_action, self.draw_action])
        layers = self.submenu(menu, "Шари", "front")
        layers.addActions([self.front_action, self.forward_action, self.backward_action, self.back_action])
        layers.setEnabled(any_selected)
        self.add_fill_menu(menu)
        menu.addSeparator()

        # Block 4: mode, window, canvas, images
        modes = self.submenu(menu, "Режим", "mode")
        modes.addActions([self.selection_mode_action, self.note_action, self.draw_action, self.picker_action,
                          self.ruler_action])
        if card is not None and card.entry["type"] == "drawing":
            modes.addSeparator()
            if card.entry.get("camera"):
                modes.addAction(theme.icon("camera"), tr("Змінити напрям і розмір камери"), lambda: self.edit_camera(card))
            modes.addAction(theme.icon("note"), tr("Виноска…"), lambda: self.edit_camera_label(card))
        callout = self.callout_at(pixel, self.card_at(pixel))
        if callout is not None:
            modes.addAction(theme.icon("link"), tr("Зв’язок від позначки"), lambda: self.start_callout(callout))
        if self.mode:
            modes.addSeparator()
            modes.addAction(self.escape_action)

        window = self.submenu(menu, "Вікно", "window")
        window.addActions([self.stay_on_top_action, self.passthrough_action])
        window.addSeparator()
        window.addAction(theme.icon("opacity"), tr("Непрозорість…"), self.choose_opacity)
        window.addActions([self.opacity_up, self.opacity_down])
        window.addSeparator()
        window.addActions([self.minimize_action, self.maximize_action])

        canvas = self.submenu(menu, "Полотно", "canvas")
        canvas.addActions([self.fit_action, self.focus_items_action, self.previous_image_action,
                           self.next_image_action])
        canvas.addSeparator()
        canvas.addActions([self.zoom_in_action, self.zoom_out_action, self.zoom_reset_action,
                           self.previous_view_action, self.next_view_action])
        canvas.addSeparator()
        background = self.submenu(canvas, "Колір фону", "fill")
        current = QColor(self.scene.backgroundBrush().color()).name()
        for title, color in CANVAS_PRESETS:
            item = background.addAction(tr(title))
            item.setCheckable(True)
            item.setChecked(current == color)
            item.triggered.connect(lambda checked=False, value=color: self.set_canvas_color(value))
        background.addSeparator()
        custom = background.addAction(theme.icon("palette"), tr("Свій колір…"), self.choose_canvas_color)
        custom.setCheckable(True)
        custom.setChecked(current not in {color for _, color in CANVAS_PRESETS})
        grid = self.submenu(canvas, "Сітка", "grid")
        grid.addAction(self.grid_action)
        grid.addSeparator()
        for title, style in ((tr("Вимкнено"), "none"), (tr("Лінії"), "lines"), (tr("Точки"), "dots")):
            action = grid.addAction(title)
            action.setCheckable(True)
            action.setChecked(self.grid["style"] == style)
            action.triggered.connect(lambda checked=False, value=style: self.set_grid(style=value))
        grid.addSeparator()
        grid.addAction(theme.icon("settings"), tr("Налаштування сітки…"), self.open_grid_settings)
        grid.addAction(tr("Крок сітки…"), self.change_grid_step)
        snap = grid.addAction(tr("Прив’язка до сітки"))
        snap.setCheckable(True)
        snap.setChecked(self.grid["snap"])
        snap.toggled.connect(lambda checked: self.set_grid(snap=checked))
        canvas.addSeparator()
        canvas.addActions([self.select_action, self.delete_action])

        photos = self.submenu(menu, "Зображення", "images")
        normalize = self.submenu(photos, "Нормалізувати", "normalize")
        normalize.addActions(self.normalize_actions)
        normalize.setEnabled(len(self.selected_photos()) >= 2)
        arrange = self.submenu(photos, "Розкласти", "arrange")
        arrange.addActions(self.arrange_actions)
        arrange.addSeparator()
        arrange.addAction(self.stack_action)
        align = self.submenu(photos, "Вирівняти", "align")
        align.addActions(list(self.align_actions.values()))
        align.setEnabled(len(self.selected_photos()) >= 2)
        photos.addSeparator()
        photos.addActions([self.crop_action, self.reset_crop_action])
        self.crop_action.setEnabled(len(self.selected_cards(("image",))) == 1)
        self.reset_crop_action.setEnabled(any(card.entry.get("clip") for card in self.selected_cards(("image",))))
        photos.addSeparator()
        photos.addAction(self.reset_transform_action)
        photos.addAction(theme.icon("scale"), tr("Масштабувати…"), self.resize_photos).setEnabled(selected)
        photos.addAction(theme.icon("rotate"), tr("Повернути…"), self.rotate_photos).setEnabled(selected)
        photos.addActions([self.flip_x_action, self.flip_y_action])
        photos.addSeparator()
        photos.addActions([self.grayscale_action, self.locked_action])
        for action in (self.reset_transform_action, self.flip_x_action, self.flip_y_action):
            action.setEnabled(selected)
        self.grayscale_action.setEnabled(images_selected)
        for action in (self.front_action, self.forward_action, self.backward_action, self.back_action,
                       self.locked_action):
            action.setEnabled(any_selected)
        menu.addSeparator()

        # Block 5: open / new scene
        opening = self.submenu(menu, "Відкрити", "open")
        opening.addActions([self.open_action, self.recent_action])
        recent = [path for path in self.recent_boards() if Path(path).is_file()]
        if recent:
            opening.addSeparator()
            for path in recent[:10]:
                opening.addAction(theme.icon("recent"), Path(path).name,
                                  lambda value=path: self.open_path(value)).setToolTip(path)
        opening.addSeparator()
        opening.addActions([self.add_action, self.paste_action])
        menu.addAction(self.new_action)
        menu.addSeparator()

        # Block 6: settings and help, then close
        settings = self.submenu(menu, "Налаштування", "settings")
        language = self.submenu(settings, "Мова", "language")
        for code, name in (("uk", "Українська"), ("en", "English")):
            item = language.addAction(name)
            item.setCheckable(True)
            item.setChecked(current_language() == code)
            item.triggered.connect(lambda checked=False, value=code: self.choose_language(value))
        settings.addAction(theme.icon("font"), tr("Розмір шрифту інтерфейсу…"), self.choose_interface_font_size)
        recovery = self.submenu(settings, "Автозбереження", "autosave")
        automatic = recovery.addAction(tr("Автоматично зберігати копію"))
        automatic.setCheckable(True)
        automatic.setChecked(self.recovery_enabled())
        automatic.toggled.connect(self.enable_recovery)
        recovery.addAction(theme.icon("open"), tr("Відкрити копію…"), self.open_recovery)
        recovery.addAction(theme.icon("open"), tr("Відкрити папку копій"), self.open_recovery_folder)
        settings.addSeparator()
        settings.addAction(self.restart_action)
        settings.addAction(tr("Версія {version}", version=updater.VERSION)).setEnabled(False)
        menu.addAction(self.help_action)
        menu.addSeparator()

        # Block 7: close
        menu.addAction(self.close_action)
        self.menu_anchor = self.view.mapToScene(pixel)
        try:
            menu.exec(global_pos)
        finally:
            self.menu_anchor = None
        menu.deleteLater()

    # ---------- self-update ----------
    def setup_updates(self):
        self.restart_requested = False
        self.update_button = QPushButton(self)
        self.update_button.setStyleSheet("QPushButton {background:#317e68;color:#ffffff;border:0;"
                                         "border-radius:6px;padding:8px 14px;font-weight:600;}"
                                         "QPushButton:hover {background:#3a947a;}")
        self.update_button.clicked.connect(self.request_restart)
        self.update_button.hide()
        self.update_watcher = updater.UpdateWatcher(self)
        self.update_watcher.available.connect(self.update_available)
        geometry = self.settings.value("window_geometry")
        if geometry:
            self.restoreGeometry(geometry)
        message = updater.updated_message()
        if message:
            QTimer.singleShot(400, lambda: self.statusBar().showMessage(message, 8000))

    def update_available(self, version):
        busy = (self.changed or self.job is not None or self.loading or self.mode
                or self.inline_note is not None or QApplication.activeModalWidget() is not None
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton)
        if not busy:
            self.request_restart()
            return
        self.update_button.setText(tr("Нова версія {version} готова · Перезапустити", version=version))
        self.update_button.adjustSize()
        self.place_update_button()
        self.update_button.show()
        self.update_button.raise_()

    def place_update_button(self):
        if hasattr(self, "update_button"):
            margin = 16
            self.update_button.move(self.width() - self.update_button.width() - margin,
                                    self.height() - self.update_button.height() - margin - self.statusBar().height())

    def request_restart(self):
        self.restart_requested = True
        if not self.close():
            self.restart_requested = False

    def choose_language(self, language):
        if language == current_language():
            return
        set_language(language)
        self.settings.setValue("language", language)
        for action in self.actions():
            label = action.property("sourceText")
            if label:
                action.setText(tr(label))
        self.lock_action.setToolTip(tr("Заблокувати виділення та перетягування LOPA (K)"))
        self.opacity_label.setText(tr("Непрозорість"))
        for label, button in self.title_buttons.items():
            button.setToolTip(tr(label))
        pin = self.title_buttons.get("Поверх усіх вікон")
        if pin is not None:
            pin.setToolTip(tr("Закріплено поверх усіх вікон" if pin.isChecked() else "Закріпити поверх усіх вікон"))
        for (button, _, _), label in zip(self.history_buttons, ("Скасувати дію", "Повторити дію")):
            button.setToolTip(tr(label))
        self.translate_draw_palette()
        self.translate_callout_palette()
        for item in self.scene.items():
            if isinstance(item, QGraphicsTextItem) and item.property("missingImage"):
                item.setPlainText(tr("Зображення відсутнє"))
        self.update_title()
        self.statusBar().clearMessage()

    def recovery_enabled(self):
        return self.settings.value("autosave", True, type=bool)

    def enable_recovery(self, enabled):
        self.settings.setValue("autosave", enabled)
        if enabled and self.changed:
            self.schedule_recovery()
        if not enabled:
            self.recovery_timer.stop()
            self.recovery_pending = False

    def schedule_recovery(self):
        if self.recovery_enabled():
            self.recovery_pending = True
            self.recovery_timer.start()

    def recovery_name(self):
        title = self.model["title"]
        name = re.sub(r'[^\w .-]+', "_", title).strip(" .")[:100] or "Board"
        return self.recovery_dir / f"{name}-{self.recovery_id}.lopaboard"

    def submit_recovery(self):
        target = self.recovery_name()
        model = {**self.model, **self.edit_state(), "recovery_source": self.recovery_source or self.filename}
        self.recovery_pending = False
        self.recovery_future = self.recovery_writer.submit(write_recovery, target, model)
        self.recovery_poll.start()

    def run_recovery(self):
        if not self.recovery_pending or not self.recovery_enabled():
            return
        if self.recovery_future is not None or self.loading:
            self.recovery_timer.start(2500)
        else:
            self.submit_recovery()

    def poll_recovery(self):
        if self.recovery_future is None or not self.recovery_future.done():
            return
        self.recovery_poll.stop()
        future, self.recovery_future = self.recovery_future, None
        try:
            future.result()
        except Exception as error:
            self.statusBar().showMessage(tr("Не вдалося зберегти копію: {error}", error=error), 6000)
        else:
            self.statusBar().showMessage(tr("Резервну копію оновлено."), 2500)

    def flush_recovery(self):
        self.recovery_timer.stop()
        if self.recovery_pending and self.recovery_enabled():
            self.submit_recovery()

    def open_recovery(self):
        if not any(self.recovery_dir.glob("*.lopaboard")):
            self.statusBar().showMessage(tr("Немає збережених копій."), 3500)
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, tr("Відкрити копію…"), str(self.recovery_dir), tr("Копії автозбереження (*.lopaboard)"),
            options=QFileDialog.Option.DontUseNativeDialog)
        if filename:
            self.open_path(filename, recovery=True)

    def open_recovery_folder(self):
        try:
            self.recovery_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.statusBar().showMessage(tr("Не вдалося зберегти копію: {error}", error=error), 6000)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.recovery_dir)))

    def refresh_photo_actions(self):
        if hasattr(self, "flip_x_action"):
            available = bool(self.selected_transformables()) and not self.loading
            self.flip_x_action.setEnabled(available)
            self.flip_y_action.setEnabled(available)

    def make_title_strip(self):
        self.title_strip = WindowTitleStrip(self)
        self.title_strip.setObjectName("titleStrip")
        self.title_strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.title_strip.setStyleSheet("""#titleStrip {background:#222222;}
            QPushButton {border:0;border-radius:4px;padding:5px;background:transparent;}
            QPushButton:hover {background:#333333;} QPushButton:checked {background:#333333;}
            QPushButton#closeButton:hover {background:#c42b1c;}
            QLabel {color:#8a8a8a;}
            QSlider::groove:horizontal {height:8px;background:#181818;border-radius:4px;}
            QSlider::sub-page:horizontal {background:#181818;border-radius:4px;}
            QSlider::add-page:horizontal {background:#181818;border-radius:4px;}
            QSlider::handle:horizontal {background:#333333;width:16px;height:16px;margin:-4px 0;border-radius:8px;}
            QSlider::handle:horizontal:hover {background:#4a4a4a;}""")
        layout = QHBoxLayout(self.title_strip)
        layout.setContentsMargins(8, 2, 3, 2)
        self.history_buttons = []
        for icon_name, tooltip, action in (("undo", "Скасувати дію", self.undo_action),
                                           ("redo", "Повторити дію", self.redo_action)):
            button = QPushButton()
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(28, 28)
            button.setToolTip(tr(tooltip))
            button.clicked.connect(lambda checked=False, target=action: target.trigger())
            self.history_buttons.append((button, icon_name, action))
            layout.addWidget(button)
        layout.addSpacing(6)
        self.title_label = QLabel(self.windowTitle())
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.windowTitleChanged.connect(self.title_label.setText)
        layout.addWidget(self.title_label, 1)
        self.opacity_label = QLabel(tr("Непрозорість"))
        self.opacity_label.hide()
        self.title_buttons = {}
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(20, 100)
        self.opacity_slider.setFixedWidth(80)
        self.opacity_slider.setFixedHeight(20)
        try:
            opacity = float(self.settings.value("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        self.show_opacity(opacity)
        self.opacity_slider.valueChanged.connect(lambda value: self.show_opacity(value / 100))
        self.opacity_slider.sliderReleased.connect(self.store_opacity)
        self.opacity_slider.setToolTip(tr("Непрозорість"))
        layout.addWidget(self.opacity_slider)
        layout.addSpacing(10)
        for icon_name, tooltip, command in (
            ("pin", "Поверх усіх вікон", None), ("minimize", "Згорнути", self.showMinimized),
            ("maximize", "Розгорнути / відновити", self.toggle_maximized), ("close", "Закрити", self.close),
        ):
            button = QPushButton()
            button.setIcon(theme.icon(icon_name, "#ffffff"))
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(28, 28)
            button.setToolTip(tr(tooltip))
            if icon_name == "close":
                button.setObjectName("closeButton")
            self.title_buttons[tooltip] = button
            if command is None:
                button.setCheckable(True)
                button.setChecked(self.stay_on_top_action.isChecked())
                button.toggled.connect(lambda checked: self.stay_on_top_action.isChecked() != checked
                                       and self.stay_on_top_action.trigger())
                self.stay_on_top_action.toggled.connect(button.setChecked)

                def refresh_pin(checked, button=button):
                    button.setIcon(theme.icon("pin" if checked else "pin_off", "#ffffff" if checked else "#9a9a9a"))
                    button.setToolTip(tr("Закріплено поверх усіх вікон" if checked else "Закріпити поверх усіх вікон"))

                button.toggled.connect(refresh_pin)
                refresh_pin(button.isChecked())
            else:
                button.clicked.connect(command)
            layout.addWidget(button)
        self.refresh_history_actions()
        self.title_strip.hide()
        self.title_timer = QTimer(self)
        self.title_timer.timeout.connect(self.update_title_strip)
        self.title_timer.start(65)

    def update_title_strip(self):
        point = self.mapFromGlobal(QCursor.pos())
        height = max(38, self.title_strip.height())
        # the strip appears as soon as the cursor enters its own height at the top, not only at the very edge
        # (not while a button is held, so that dragging or drawing near the top is not interrupted)
        idle = self.title_strip.isVisible() or QApplication.mouseButtons() == Qt.MouseButton.NoButton
        visible = (self.isVisible() and not self.isMinimized() and 0 <= point.x() < self.width()
                   and 0 <= point.y() < height and QApplication.activePopupWidget() is None and idle)
        was_visible = self.title_strip.isVisible()
        self.title_strip.setVisible(visible or self.title_strip.start is not None)
        if self.title_strip.isVisible():
            self.title_strip.setGeometry(0, 0, self.width(), max(38, self.title_strip.sizeHint().height()))
        if self.title_strip.isVisible() and not was_visible:
            self.title_strip.raise_()
            self.layout_window_grips()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout_window_grips()
        self.position_note_editor()
        self.place_update_button()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self.layout_window_grips()

    def layout_window_grips(self):
        border = FRAME_MARGIN
        for grip in getattr(self, "window_grips", ()):
            x = (0, border, self.width() - border)[grip.column + 1]
            y = (0, border, self.height() - border)[grip.row + 1]
            width = border if grip.column else self.width() - 2 * border
            height = border if grip.row else self.height() - 2 * border
            grip.setGeometry(x, y, width, height)
            grip.setVisible(not self.isMaximized() and not self.isFullScreen())
            grip.raise_()

    def set_interface_font_size(self, size):
        font = QApplication.font()
        font.setPointSize(size)
        QApplication.setFont(font)
        self.settings.setValue("interface_font_size", size)

    def choose_interface_font_size(self):
        size, ok = QInputDialog.getInt(self, tr("Розмір шрифту інтерфейсу…"),
                                      tr("Розмір шрифту (пт)"), QApplication.font().pointSize(), 8, 28)
        if ok:
            self.set_interface_font_size(size)

    def restore_from_maximized(self):
        """Leave the maximized state and make sure the window really gets a smaller size."""
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        normal = self.normalGeometry()
        size = normal.size()
        if not size.isValid() or (size.width() >= screen.width() - 8 and size.height() >= screen.height() - 8):
            size = QSize(round(screen.width() * .7), round(screen.height() * .75))
        position = normal.topLeft() if normal.isValid() else screen.topLeft() + QPoint(60, 60)
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMaximized & ~Qt.WindowState.WindowFullScreen)
        self.showNormal()
        QApplication.processEvents()
        self.setGeometry(QRect(position, size))
        self.layout_window_grips()

    def toggle_maximized(self):
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        covers = self.width() >= screen.width() - 16 and self.height() >= screen.height() - 16
        if self.isMaximized() and covers:
            self.restore_from_maximized()
            return
        # state flag and real size can disagree after earlier restores: start from a clean normal state
        if self.isMaximized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMaximized)
        self.showMaximized()
        QTimer.singleShot(150, self.ensure_maximized_size)

    def ensure_maximized_size(self):
        if not self.isMaximized():
            return
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        if self.width() < screen.width() - 16 or self.height() < screen.height() - 16:
            self.setGeometry(screen)
        self.layout_window_grips()

    def set_stay_on_top(self, enabled):
        self.settings.setValue("stay_on_top", enabled)
        if os.name == "nt" and self.isVisible():
            # change only the z-order flag: no window re-creation, so nothing flickers
            try:
                import ctypes
                from ctypes import wintypes
                function = ctypes.windll.user32.SetWindowPos
                function.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, wintypes.UINT]
                function.restype = wintypes.BOOL
                # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
                if function(int(self.winId()), -1 if enabled else -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010):
                    return
            except Exception:
                pass
        geometry = self.saveGeometry()
        state = self.windowState()
        opacity = self.windowOpacity()
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if visible:
            self.restoreGeometry(geometry)
            self.setWindowState(state)
            self.setWindowOpacity(opacity)
            self.show()

    def show_opacity(self, value):
        value = max(.20, min(1.0, value))
        self.setWindowOpacity(value)
        blocked = self.opacity_slider.blockSignals(True)
        self.opacity_slider.setValue(round(value * 100))
        self.opacity_slider.blockSignals(blocked)

    def store_opacity(self):
        self.settings.setValue("opacity", self.windowOpacity())

    def change_opacity(self, delta):
        self.show_opacity(self.windowOpacity() + delta)
        self.store_opacity()

    def choose_opacity(self):
        value, ok = QInputDialog.getInt(self, tr("Непрозорість вікна"), tr("Непрозорість, %"), round(self.windowOpacity() * 100), 20, 100)
        if ok:
            self.show_opacity(value / 100)
            self.store_opacity()

    def focus_selected(self):
        bounds = QRectF()
        for card in self.scene.selectedItems():
            bounds = bounds.united(card.sceneBoundingRect())
        if bounds.isEmpty():
            self.fit_board()
        else:
            self.remember_view()
            margin = max(bounds.width(), bounds.height()) * .08
            self.view.fitInView(bounds.adjusted(-margin, -margin, margin, margin), Qt.AspectRatioMode.KeepAspectRatio)

    def remember_view(self):
        self.wheel_burst.stop()
        snapshot = self.view.transform(), self.view.mapToScene(self.view.viewport().rect().center())
        if not self.view_history or self.view_history[-1] != snapshot:
            self.view_history.append(snapshot)
            del self.view_history[:-40]
            self.view_forward.clear()

    def previous_view(self):
        self.wheel_burst.stop()
        while self.view_history:
            transform, center = self.view_history.pop()
            current = self.view.mapToScene(self.view.viewport().rect().center())
            if transform != self.view.transform() or QLineF(center, current).length() * transform.m11() > 2:
                self.view_forward.append((self.view.transform(), current))
                self.view.setTransform(transform)
                self.view.centerOn(center)
                break

    def next_view(self):
        """Shift+Y: step forward again after Shift+Z went back."""
        self.wheel_burst.stop()
        while self.view_forward:
            transform, center = self.view_forward.pop()
            current = self.view.mapToScene(self.view.viewport().rect().center())
            if transform != self.view.transform() or QLineF(center, current).length() * transform.m11() > 2:
                self.view_history.append((self.view.transform(), current))
                self.view.setTransform(transform)
                self.view.centerOn(center)
                break

    def reset_zoom(self):
        self.remember_view()
        self.view.resetTransform()

    def zoom_step(self, factor, wheel=False, cursor=None):
        if 0.0002 < self.view.transform().m11() * factor < 40:
            if not wheel or not self.wheel_burst.isActive():
                self.remember_view()
            if wheel:
                self.wheel_burst.start()
            if cursor is not None:
                self.view.scale_at_cursor(factor, cursor)
            else:
                self.view.scale(factor, factor)

    def selection_mode(self):
        if self.inline_note is not None:
            self.finish_note()
        if self.view.transform_drag is not None or self.view.pin_drag is not None or self.view.drag_start is not None:
            self.escape()
        self.set_mode("")
        self.view.setFocus()

    def escape(self):
        if self.picking:
            self.stop_picking()
        elif self.inline_note is not None:
            self.finish_note(commit=False)
        elif self.callout_curve_drag is not None:
            self.cancel_callout_curve()
        elif self.view.transform_drag is not None:
            before = self.view.transform_drag[-1]
            self.restore_edit(before)
        elif self.view.pin_drag is not None:
            self.restore_edit(self.view.pin_drag[-1])
        elif self.view.drag_start is not None:
            self.restore_edit(self.view.drag_start)
        elif self.mode:
            self.set_mode("")
        else:
            self.scene.clearSelection()

    def select_all(self):
        for card in self.cards.values():
            if card.flags() & ITEM.ItemIsSelectable:
                card.setSelected(True)

    def toggle_grid(self):
        if self.grid["style"] == "none":
            self.set_grid(style=self.grid.get("shown_style", "dots"))
        else:
            self.set_grid(style="none")

    def selected_photos(self):
        return [item for item in self.scene.selectedItems() if isinstance(item, Card)
                and item.entry["type"] == "image" and item.flags() & ITEM.ItemIsMovable]

    def selected_transformables(self):
        """Photos, notes and drawings that can be scaled / rotated / flipped like photos."""
        return [item for item in self.scene.selectedItems() if isinstance(item, Card)
                and item.entry["type"] in ("image", "note", "drawing") and item.flags() & ITEM.ItemIsMovable]

    def dragged_cards(self, roots):
        branches = {}
        for link in self.model["links"]:
            source = link.get("source")
            if source is not None and "target_point" not in link:
                branches.setdefault(source, []).append(link.get("target"))
        for card in self.cards.values():
            parent = card.parentItem()
            if isinstance(parent, Card):
                branches.setdefault(parent.entry["id"], []).append(card.entry["id"])
        pending = [card.entry["id"] for card in roots]
        affected = set()
        while pending:
            ident = pending.pop()
            if ident not in affected:
                affected.add(ident)
                pending.extend(branches.get(ident, ()))
        return [card for ident, card in self.cards.items()
                if ident in affected and card.flags() & ITEM.ItemIsMovable]

    @staticmethod
    def card_depth(card):
        level = 0
        parent = card.parentItem()
        while parent is not None:
            level += 1
            parent = parent.parentItem()
        return level

    def place_cards(self, positions):
        self.loading = True
        try:
            for card in sorted(positions, key=self.card_depth):
                old = card.mapToScene(QPointF())
                new = positions[card]
                parent = card.parentItem()
                if parent is not None:
                    old, new = parent.mapFromScene(old), parent.mapFromScene(new)
                card.setPos(card.pos() + new - old)
        finally:
            self.loading = False
        self.update_links()
        self.view.viewport().update()

    def photo_bounds(self, cards):
        bounds = QRectF()
        for card in cards:
            bounds = bounds.united(card.mapToScene(card.path()).boundingRect())
        return bounds

    def apply_photo_transform(self, originals, pivot, transform):
        adjustment = (QTransform.fromTranslate(-pivot.x(), -pivot.y()) * transform
                      * QTransform.fromTranslate(pivot.x(), pivot.y()))
        self.loading = True
        try:
            for card in sorted(originals, key=self.card_depth):
                matrix = originals[card] * adjustment
                parent = card.parentItem()
                if parent is not None:
                    inverse, ok = parent.sceneTransform().inverted()
                    if not ok:
                        continue
                    matrix *= inverse
                card.setPos(QPointF())
                card.setTransform(matrix)
        finally:
            self.loading = False
        self.update_links()
        self.view.viewport().update()

    def transform_selection(self, transform, label):
        cards = self.selected_transformables()
        if cards:
            before = self.edit_state()
            self.apply_photo_transform({card: card.sceneTransform() for card in cards},
                                       self.photo_bounds(cards).center(), transform)
            for card in cards:
                if card.entry["type"] == "drawing" and card.entry.get("label"):
                    self.render_drawing(card)
            self.record_edit(before, label)

    def resize_photos(self):
        if not self.selected_transformables():
            return
        percent, ok = QInputDialog.getDouble(self, tr("Розмір фото"), tr("Масштаб від поточного розміру, %"), 100, 5, 2000, 1)
        if ok and percent != 100:
            self.transform_selection(QTransform.fromScale(percent / 100, percent / 100), tr("Змінити розмір фото"))

    def rotate_photos(self):
        if not self.selected_transformables():
            return
        angle, ok = QInputDialog.getDouble(self, tr("Поворот фото"), tr("Кут, градуси"), 0, -360, 360, 1)
        if ok and angle:
            self.transform_selection(QTransform().rotate(angle), tr("Повернути фото"))

    def flip_photos(self, horizontal):
        self.transform_selection(QTransform.fromScale(-1 if horizontal else 1, 1 if horizontal else -1),
                                 tr("Віддзеркалити фото"))

    def align_photos(self, axis, edge):
        cards = self.selected_photos()
        if len(cards) < 2:
            return
        bounds = {card: card.sceneBoundingRect() for card in cards}

        def coordinate(rect):
            if edge == "center":
                return rect.center().x() if axis == "x" else rect.center().y()
            return getattr(rect, edge)()

        values = [coordinate(rect) for rect in bounds.values()]
        target = min(values) if edge in ("left", "top") else max(values)
        if edge == "center":
            target = (min(values) + max(values)) / 2
        before = self.edit_state()
        positions = {}
        for card, rect in bounds.items():
            delta = target - coordinate(rect)
            positions[card] = card.mapToScene(QPointF()) + (QPointF(delta, 0) if axis == "x" else QPointF(0, delta))
        self.place_cards(positions)
        self.record_edit(before, tr("Вирівняти фото"))

    def apply_grid(self, values):
        """Show a grid look without storing it (used for live preview)."""
        self.grid = grid_settings.clean(values)
        self.model["grid"] = self.grid.copy()
        self.view.viewport().update()

    def set_grid(self, **settings):
        """The grid is an app-wide preference: stored for every board and every launch, not part of undo."""
        values = dict(self.grid, **settings)
        if values["style"] != "none":
            values["shown_style"] = values["style"]
        self.apply_grid(values)
        grid_settings.save(self.settings, self.grid)

    def open_grid_settings(self):
        grid_settings.GridDialog(self).exec()

    def change_grid_step(self):
        value, ok = QInputDialog.getInt(self, tr("Крок сітки"), tr("Крок в одиницях полотна"), self.grid["step"], 5, 10000)
        if ok:
            self.set_grid(step=value)

    def snap_point(self, point):
        if not self.grid["snap"]:
            return point
        step = self.grid["step"]
        return QPointF(round(point.x() / step) * step, round(point.y() / step) * step)

    def sync_dirty(self):
        self.changed = self.unsaved_import or not self.history.isClean()

    def refresh_history_actions(self):
        self.undo_action.setEnabled(not self.loading and self.history.canUndo())
        self.redo_action.setEnabled(not self.loading and self.history.canRedo())
        for button, icon_name, action in getattr(self, "history_buttons", ()):
            button.setEnabled(action.isEnabled())
            button.setIcon(theme.icon(icon_name, "#ffffff" if action.isEnabled() else "#5f5f5f"))

    def edit_state(self):
        state = {key: deepcopy(self.model[key]) for key in ("lopa", "links", "color")}
        state["lopa_locked"] = self.model.get("lopa_locked", False)
        state["assets"] = self.model["assets"].copy()
        state["items"] = []
        for card in self.cards.values():
            entry = deepcopy(card.entry)
            transform = card.transform() * QTransform.fromTranslate(card.x(), card.y())
            entry["matrix"] = transform_list(transform)
            parent = card.parentItem()
            entry["parent"] = parent.entry["id"] if isinstance(parent, Card) else None
            state["items"].append(entry)
        return state

    def record_edit(self, before, label):
        after = self.edit_state()
        if before != after:
            self.history.push(BoardEdit(self, label, before, after))
            self.schedule_recovery()
        self.sync_dirty()

    def restore_edit(self, state):
        self.finish_note(commit=False)
        # Undo / redo must not throw the user out of the tool they are using (e.g. drawing):
        # the mode stays, only its half-finished gesture is dropped.
        self.set_mode(self.mode if self.mode != "crop" else "")
        self.loading = True
        self.scene.clearSelection()
        self.view.drag_start = None
        self.view.pin_drag = None
        self.view.transform_drag = None
        self.view.photo_drag = None
        items = deepcopy(state["items"])
        self.model.update(grid=self.grid.copy(), items=items, assets=state["assets"].copy(), lopa=state["lopa"],
                          lopa_locked=state["lopa_locked"], color=state["color"],
                          links=deepcopy(state["links"]))
        retained = {entry["id"] for entry in items}
        removed = self.cards.keys() - retained
        for ident in removed:
            for child in self.cards[ident].childItems():
                if isinstance(child, Card) and child.entry["id"] in retained:
                    child.setParentItem(None)
        for ident in sorted(removed, key=lambda ident: self.card_depth(self.cards[ident]), reverse=True):
            self.scene.removeItem(self.cards.pop(ident))
        for entry in items:
            card = self.cards.get(entry["id"])
            if card is None:
                self.make_card(entry)
            else:
                redraw_note = entry["type"] == "note" and entry["html"] != card.entry["html"]
                redraw_drawing = entry["type"] == "drawing" and (entry["strokes"] != card.entry["strokes"]
                                                                 or entry.get("label") != card.entry.get("label")
                                                                 or entry.get("label_pos") != card.entry.get("label_pos"))
                card.entry = entry
                if redraw_note:
                    self.render_note(card)
                card.setPos(0, 0)
                card.setTransform(QTransform(*entry["matrix"]))
                if redraw_drawing or (entry["type"] == "drawing" and entry.get("label")):
                    self.render_drawing(card)
                self.refresh_card_state(card)
        self.attach_parents(items)
        self.apply_lopa_layer()
        self.loading = False
        self.update_links()
        self.view.viewport().update()

    def update_title(self):
        self.setWindowTitle(f"{tr(self.model['title'])}  ·  ClearRef")

    def reset_scene(self):
        self.finish_note(commit=False)
        self.callout_curve_drag = None
        self.view_history.clear()
        self.view_forward.clear()
        self.measuring = None
        self.measurements.clear()
        self.wheel_burst.stop()
        self.loading = True
        self.view.drag_start = None
        self.view.pin_drag = None
        self.view.transform_drag = None
        self.view.photo_drag = None
        self.scene.clear()
        self.cards, self.link_items, self.cache = {}, {}, {}
        self.guide = QGraphicsPathItem()
        self.guide.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.guide.setZValue(PIN_Z)
        self.scene.addItem(self.guide)
        self.guide_fill = QGraphicsPathItem(self.guide)
        self.guide_fill.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.guide_fill.setFlag(ITEM.ItemStacksBehindParent)
        self.guide.hide()
        self.callout_preview_mark = QGraphicsPathItem()
        self.callout_preview_mark.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.callout_preview_mark.setZValue(PIN_Z)
        self.scene.addItem(self.callout_preview_mark)
        self.callout_preview_mark.hide()
        self.loading = False

    def card_at(self, position, kinds=("image",)):
        for graphics in self.view.items(position):
            while graphics is not None:
                if isinstance(graphics, Card) and graphics.entry["type"] in kinds:
                    return graphics
                graphics = graphics.parentItem()
        return None

    def callout_at(self, pixel, photo):
        top = self.card_at(pixel, ("note", "drawing", "image"))
        if top is not None and top.entry["type"] != "image":
            return top
        point = self.view.mapToScene(pixel)
        for card in reversed(list(self.cards.values())):
            if card.parentItem() is photo and card.entry.get("marker"):
                if card.path().boundingRect().contains(card.mapFromScene(point)):
                    return card
        return None

    def lopa_links_at(self, pixel):
        candidates = []
        for link in self.model["links"]:
            graphics = self.link_items.get(link["id"])
            if link.get("source") is None and graphics is not None:
                center = self.view.viewportTransform().map(graphics[1].pos())
                distance = QLineF(QPointF(pixel), center).length()
                if distance <= 9:
                    candidates.append((distance, link["point"]))
        if not candidates:
            return []
        point = min(candidates, key=lambda candidate: candidate[0])[1]
        return [link for link in self.model["links"]
                if link.get("source") is None and link["point"] == point]

    def move_lopa_pin(self, links, position):
        card = self.source_card(links[0])
        point = card.mapFromScene(self.snap_point(position))
        if card.path().contains(point):
            for link in links:
                link["point"] = [point.x(), point.y()]
            self.update_links()

    def wire_at(self, pixel):
        stroker = QPainterPathStroker()
        stroker.setWidth(14)
        transform = self.view.viewportTransform()
        for wire, _, _ in reversed(list(self.link_items.values())):
            path = transform.map(wire.path())
            if path.boundingRect().adjusted(-7, -7, 7, 7).contains(pixel):
                if stroker.createStroke(path).contains(pixel):
                    return wire
        return None

    def make_card(self, entry):
        kind = entry["type"]
        pixmap = None
        if kind == "image":
            asset = self.model["assets"].get(entry["asset"], {})
            w, h = asset.get("w") or 600, asset.get("h") or 360
            shape = path_from(entry.get("clip"))
            image_matrix = QTransform(*entry["image_matrix"])
            if shape.isEmpty():
                shape.addRect(image_matrix.mapRect(QRectF(0, 0, w, h)))
            tier = self.base_tier(entry)
            pixmap = self.tier_pixmap(entry["asset"], tier)
        else:
            shape = QPainterPath()
        card = Card(self, entry, shape)
        if kind == "image":
            card.tier = tier
        if kind == "image":
            if pixmap is not None:
                clip = QGraphicsPathItem(shape, card)
                clip.setData(0, "clip")
                clip.setPen(QPen(Qt.PenStyle.NoPen))
                clip.setFlag(ITEM.ItemClipsChildrenToShape)
                child = QGraphicsPixmapItem(pixmap, clip)
                card.image_item = child
                child.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                fit = QTransform.fromScale(w / pixmap.width(), h / pixmap.height())
                child.setTransform(fit * image_matrix)
            else:
                child = QGraphicsPathItem(shape, card)
                child.setData(0, "clip")
                child.setBrush(QColor("#382c35"))
                child.setPen(QPen(QColor("#b66d83")))
                label = QGraphicsTextItem(tr("Зображення відсутнє"), child)
                label.setProperty("missingImage", True)
                label.setDefaultTextColor(QColor("#eadce0"))
                label.setPos(shape.boundingRect().topLeft())
        elif kind == "note":
            self.render_note(card)
        elif kind == "drawing":
            self.render_drawing(card)
        self.scene.addItem(card)
        self.cards[entry["id"]] = card
        if kind == "image" and entry.get("grayscale"):
            self.refresh_card_state(card)
        return card

    # ---- full-quality display: the pixmap resolution follows the zoom level
    def base_tier(self, entry):
        return LOPA_TIER if entry["id"] == self.model.get("lopa") else BASE_TIER

    def tier_pixmap(self, asset_id, tier):
        """Pixmap of an asset decoded so that its longest side is `tier` pixels (None = original size)."""
        key = (asset_id, tier or 0)
        if key not in self.cache:
            asset = self.model["assets"].get(asset_id, {})
            image, _, _, _ = read_asset(asset.get("data"), tier)
            self.cache[key] = QPixmap.fromImage(image) if image is not None and not image.isNull() else None
        return self.cache[key]

    def apply_tier(self, card, tier):
        asset = self.model["assets"].get(card.entry["asset"], {})
        w, h = asset.get("w") or 600, asset.get("h") or 360
        pixmap = self.tier_pixmap(card.entry["asset"], tier)
        child = getattr(card, "image_item", None)
        if pixmap is None or child is None:
            return
        card.tier = tier
        child.setPixmap(pixmap)
        child.setTransform(QTransform.fromScale(w / pixmap.width(), h / pixmap.height())
                           * QTransform(*card.entry["image_matrix"]))
        if card.entry.get("grayscale"):
            self.refresh_card_state(card)

    def wanted_tier(self, card, visible):
        asset = self.model["assets"].get(card.entry["asset"], {})
        side = max(asset.get("w") or 0, asset.get("h") or 0)
        base = self.base_tier(card.entry)
        if not visible or side <= base:
            return base
        matrix = card.sceneTransform() if card.scene() else QTransform(*card.entry["matrix"])
        image_matrix = QTransform(*card.entry["image_matrix"])
        scale = math.sqrt(abs(matrix.determinant() * image_matrix.determinant())) * self.view.transform().m11()
        scale *= self.view.devicePixelRatioF()
        needed = side * scale
        for tier in TIERS:
            if tier is None or tier >= side:
                return None if side > base else base
            if tier >= needed:
                return max(tier, base)
        return None

    def refresh_tiers(self, limit=2):
        """Load sharper pixmaps for photos that are zoomed in, drop them for photos that are not."""
        if self.loading:
            return
        area = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
        changed = 0
        pending = False
        for card in list(self.cards.values()):
            if card.entry["type"] != "image" or getattr(card, "image_item", None) is None:
                continue
            current = getattr(card, "tier", BASE_TIER)
            visible = card.sceneBoundingRect().intersects(area)
            wanted = self.wanted_tier(card, visible)
            rank = lambda tier: 1 << 60 if tier is None else tier
            if rank(wanted) > rank(current) or (rank(wanted) * 3 < rank(current)) or (not visible and wanted != current):
                if changed >= limit:
                    pending = True
                    continue
                self.apply_tier(card, wanted)
                changed += 1
        used = {(card.entry["asset"], getattr(card, "tier", BASE_TIER) or 0) for card in self.cards.values()
                if card.entry["type"] == "image"}
        for key in [key for key in self.cache if key not in used and key[1] not in (BASE_TIER, LOPA_TIER)]:
            del self.cache[key]
        if pending:
            QTimer.singleShot(50, self.refresh_tiers)

    def watch_view(self):
        view = self.view
        state = (tuple(view.viewportTransform().toAffine() if hasattr(view.viewportTransform(), "toAffine") else
                       (view.viewportTransform().m11(), view.viewportTransform().dx(), view.viewportTransform().dy())),
                 len(self.cards))
        if state != getattr(self, "_tier_state", None):
            self._tier_state = state
            self.tier_timer.start()

    @staticmethod
    def drawing_pen(stroke):
        pen = QPen(QColor(stroke["color"]), stroke["width"])
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    @staticmethod
    def drawing_brush(stroke):
        """Colour inside a stroke: a translucent fill, a camera's solid body, or None."""
        if stroke.get("fill_color"):
            return QColor(stroke["fill_color"])
        return QColor(stroke["color"]) if stroke.get("fill") else None

    def render_drawing(self, card):
        for child in card.childItems():
            if isinstance(child, QGraphicsPathItem) and not isinstance(child, Card):
                child.setParentItem(None)
                if child.scene() is not None:
                    child.scene().removeItem(child)
        shape = QPainterPath()
        for stroke in card.entry["strokes"]:
            path = path_from(stroke["path"])
            child = QGraphicsPathItem(path, card)
            pen = self.drawing_pen(stroke)
            child.setPen(pen if stroke.get("outline", True) else QPen(Qt.PenStyle.NoPen))
            brush = self.drawing_brush(stroke)
            if brush is not None:
                child.setBrush(brush)
                shape.addPath(path)
            shape.addPath(QPainterPathStroker(pen).createStroke(path))
        label = card.entry.get("label")
        card.label_box = None
        if label:
            shape.addPath(self.render_callout_label(card, str(label)))
        card.setPath(shape)

    LABEL_INK = "#a3161a"  # callout look: white box, dark red frame and bold text, thin dark red leader

    @staticmethod
    def label_anchor(card):
        """Where the leader meets the drawing: the camera body centre, else the drawing's centre."""
        if card.entry.get("camera"):
            return QPointF()
        bounds = QRectF()
        for stroke in card.entry["strokes"]:
            bounds = bounds.united(path_from(stroke["path"]).boundingRect())
        return bounds.center()

    @staticmethod
    def label_size(card):
        strokes = card.entry["strokes"]
        if card.entry.get("camera") and len(strokes) >= 2:
            body = path_from(strokes[1]["path"]).boundingRect()
            return max(6.0, max(body.width(), body.height()) / 1.41 * .9)
        bounds = path_from(strokes[0]["path"]).boundingRect()
        return max(6.0, strokes[0]["width"] * 5, min(max(bounds.width(), bounds.height()) * .35, 40.0))

    def render_callout_label(self, card, text):
        """Callout box joined to the drawing by a thin leader; returns its outline for hit testing.
        The box sits at entry["label_pos"] (drawing coordinates) and can be dragged anywhere."""
        size = self.label_size(card)
        ink = QColor(self.LABEL_INK)
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(1, round(size)))
        caption = QGraphicsTextItem()
        caption.setFont(font)
        caption.setDefaultTextColor(ink)
        caption.document().setDocumentMargin(0)
        caption.setPlainText(text)
        option = caption.document().defaultTextOption()
        option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        caption.document().setDefaultTextOption(option)
        caption.setTextWidth(caption.document().idealWidth() + 1)
        caption.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        text_box = caption.boundingRect()
        pad_x, pad_y = size * .35, size * .2
        width, height = text_box.width() + pad_x * 2, text_box.height() + pad_y * 2
        anchor = self.label_anchor(card)
        saved = card.entry.get("label_pos")
        if saved:
            center = QPointF(*saved)
        else:
            reach = path_from(card.entry["strokes"][0]["path"]).boundingRect()
            distance = max(reach.width(), reach.height(), size * 3) + width / 2
            center = anchor + QPointF(-distance, 0)
        box = QRectF(center.x() - width / 2, center.y() - height / 2, width, height)
        line_width = max(size * .06, .5)
        if not box.contains(anchor):
            # leader from the middle of the facing side of the box to the anchor
            if box.left() <= anchor.x() <= box.right():
                edge = QPointF(box.center().x(), box.bottom() if anchor.y() > box.center().y() else box.top())
            else:
                edge = QPointF(box.right() if anchor.x() > box.center().x() else box.left(), box.center().y())
            leader = QPainterPath(edge)
            leader.lineTo(anchor)
            leader_item = QGraphicsPathItem(leader, card)
            leader_item.setPen(QPen(ink, line_width))
            leader_item.setZValue(-1)
        corner = min(height, width) * .22
        outline = QPainterPath()
        outline.addRoundedRect(box, corner, corner)
        frame = QGraphicsPathItem(outline, card)
        frame.setPen(QPen(ink, line_width * 1.6))
        frame.setBrush(QColor("#ffffff"))
        caption.setParentItem(frame)
        caption.setPos(box.center().x() - text_box.width() / 2, box.center().y() - text_box.height() / 2)
        matrix = card.sceneTransform() if card.scene() is not None else card.transform()
        if matrix.m11() < 0 or matrix.m22() < 0:  # keep the text readable on a mirrored drawing
            middle = box.center()
            frame.setTransform(QTransform.fromTranslate(-middle.x(), -middle.y())
                               * QTransform.fromScale(-1 if matrix.m11() < 0 else 1, -1 if matrix.m22() < 0 else 1)
                               * QTransform.fromTranslate(middle.x(), middle.y()))
        card.label_box = box
        result = QPainterPath()
        result.addRoundedRect(box.adjusted(-line_width, -line_width, line_width, line_width), corner, corner)
        return result

    def label_hit(self, pixel):
        point = self.view.mapToScene(pixel)
        for card in sorted(self.cards.values(), key=lambda item: item.zValue(), reverse=True):
            box = getattr(card, "label_box", None)
            if box is not None and card.isVisible() and box.contains(card.mapFromScene(point)):
                return card
        return None

    def begin_label_drag(self, pixel):
        if self.mode or self.inline_note is not None:
            return False
        card = self.label_hit(pixel)
        if card is None or not card.flags() & ITEM.ItemIsMovable:
            return False
        point = card.mapFromScene(self.view.mapToScene(pixel))
        self.label_drag = card, point - card.label_box.center(), self.edit_state()
        self.scene.clearSelection()
        card.setSelected(True)
        return True

    def move_label_drag(self, position):
        card, offset, _ = self.label_drag
        center = card.mapFromScene(position) - offset
        card.entry["label_pos"] = [center.x(), center.y()]
        self.render_drawing(card)

    def finish_label_drag(self):
        card, _, before = self.label_drag
        self.label_drag = None
        self.record_edit(before, tr("Перемістити виноску"))

    def edit_camera_label(self, card):
        current = str(card.entry.get("label") or "")
        text, accepted = QInputDialog.getMultiLineText(
            self, tr("Виноска"), tr("Текст виноски (наприклад 12B, або Cabin1 і з нового рядка Front):"), current)
        text = text.strip()
        if not accepted or text == current:
            return False
        before = self.edit_state()
        if text:
            card.entry["label"] = text
        else:
            card.entry.pop("label", None)
        self.render_drawing(card)
        self.record_edit(before, tr("Виноска"))
        return True

    def render_note(self, card):
        entry = card.entry
        for child in card.childItems():
            if not isinstance(child, Card):
                child.setParentItem(None)
                if child.scene() is not None:
                    self.scene.removeItem(child)
        document = LocalNote()
        document.setDefaultFont(self.note_font)
        foreground = self.load_note_text(document, entry)
        if entry["size"][0] > 0:
            document.setTextWidth(entry["size"][0])
        else:
            document.setTextWidth(-1)
        child = NoteTextItem(self)
        child.setParentItem(card)
        child.setDocument(document)
        child.setDefaultTextColor(foreground)
        child.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        child.document_ref = document
        card.note_text = child
        note_bounds = child.boundingRect()
        if entry["size"][1] > 0:
            note_bounds.setHeight(max(note_bounds.height(), entry["size"][1]))
        background = QColor(entry["background"] or "transparent")
        if background.isValid() and background.alpha() > 0:
            block = QGraphicsRectItem(note_bounds, card)
            block.setPen(QPen(Qt.PenStyle.NoPen))
            block.setBrush(background)
            block.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            child.setZValue(1)
        shape = QPainterPath()
        shape.addRect(note_bounds)
        card.setPath(shape)

    def load_note_text(self, document, entry):
        background = QColor(entry["background"] or "#1b1d22")
        if not background.isValid() or background.alpha() == 0:
            background = QColor("#1b1d22")

        def luminance(color):
            channels = (color.redF(), color.greenF(), color.blueF())
            linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4
                      for value in channels]
            return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]

        light = luminance(background)
        foreground = QColor("#15191d" if light > .18 else "#f6f8fa")
        document.setDefaultStyleSheet(f"body {{ color: {foreground.name()}; }}")
        document.setHtml(entry["html"])
        unreadable = []
        block = document.begin()
        while block.isValid():
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                ink = fragment.charFormat().foreground().color()
                value = luminance(ink) if ink.isValid() else light
                contrast = (max(value, light) + .05) / (min(value, light) + .05)
                if contrast < 3:
                    unreadable.append((fragment.position(), fragment.length()))
                fragments += 1
            block = block.next()
        ink = QTextCharFormat()
        ink.setForeground(foreground)
        cursor = QTextCursor(document)
        for position, length in unreadable:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(ink)
        return foreground

    def set_board(self, model, filename):
        self.recovery_timer.stop()
        self.recovery_pending = False
        self.reset_scene()
        self.model, self.filename = model, filename
        self.grid = grid_settings.load(self.settings)
        model["grid"] = self.grid.copy()
        self.loading = True
        for entry in model["items"]:
            self.make_card(entry)
        self.attach_parents(model["items"])
        self.apply_lopa_layer()
        self.loading = False
        self.set_mode("")
        self.update_links()
        self.fit_board(remember=False)
        self.view_history.clear()
        self.view_forward.clear()
        self.update_title()
        self.unsaved_import = not bool(filename) and bool(model["items"])
        self.history.clear()
        self.sync_dirty()
        image_count = sum(item["type"] == "image" for item in model["items"])
        missing = len(model["missing"])
        skipped = len(model["skipped_drawings"])
        status = tr("{count} зображень на полотні", count=image_count)
        if missing or skipped:
            status += tr(" · відсутні джерела: {missing} · непрочитані малюнки: {skipped}", missing=missing, skipped=skipped)
        if model["lopa"] is not None:
            status += tr(" · LOPA визначено. Натисни «До LOPA» або F.")
        self.statusBar().showMessage(status)

    def attach_parents(self, items):
        for entry in items:
            parent = self.cards.get(entry["parent"])
            child = self.cards[entry["id"]]
            ancestor = parent
            while ancestor is not None and ancestor is not child:
                ancestor = ancestor.parentItem()
            if parent != child.parentItem() and ancestor is not child:
                child.setParentItem(parent)

    def open_dialog(self):
        recent = self.recent_boards()
        filename = self.choose_recent_board(recent) if recent else self.browse_for_board(self)
        if filename:
            self.open_path(filename)

    def recent_boards(self):
        return self.settings.value("recent_boards", [], type=list)

    def remember_board(self, filename):
        filename = os.path.abspath(filename)
        key = os.path.normcase(filename)
        recent = [path for path in self.recent_boards() if os.path.normcase(path) != key]
        self.settings.setValue("recent_boards", [filename, *recent[:11]])
        self.settings.setValue("last_board_dir", os.path.dirname(filename))

    def browse_for_board(self, parent):
        directory = self.settings.value("last_board_dir", "", type=str)
        if directory and not Path(directory).is_dir():
            directory = ""
        filename, _ = QFileDialog.getOpenFileName(parent, tr("Відкрити дошку"), directory,
            tr("Дошки (*.pur *.lopaboard);;PureRef 2.1 (*.pur);;ClearRef (*.lopaboard)"),
            options=QFileDialog.Option.DontUseNativeDialog)
        return filename

    def choose_recent_board(self, recent):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Нещодавні дошки"))
        dialog.resize(720, 340)
        layout = QVBoxLayout(dialog)
        boards = QTreeWidget(dialog)
        boards.setHeaderLabels([tr("Файл"), tr("Папка")])
        boards.setRootIsDecorated(False)
        boards.setAlternatingRowColors(True)
        boards.setUniformRowHeights(True)
        boards.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        boards.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(boards)
        for filename in recent:
            path = Path(filename)
            item = QTreeWidgetItem([path.name, str(path.parent)])
            item.setData(0, Qt.ItemDataRole.UserRole, filename)
            item.setToolTip(0, filename)
            item.setToolTip(1, filename)
            boards.addTopLevelItem(item)
        boards.setCurrentItem(boards.topLevelItem(0))

        buttons = QDialogButtonBox(dialog)
        browse = buttons.addButton(tr("Огляд…"), QDialogButtonBox.ButtonRole.ActionRole)
        open_button = buttons.addButton(tr("Відкрити"), QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = buttons.addButton(tr("Скасувати"), QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)
        chosen = ""

        def accept_path(filename):
            nonlocal chosen
            chosen = filename
            dialog.accept()

        def open_item(item, _column=0):
            if item is None:
                return
            filename = item.data(0, Qt.ItemDataRole.UserRole)
            if Path(filename).is_file():
                accept_path(filename)
            else:
                QMessageBox.warning(dialog, tr("Відкрити дошку"), tr("Файл недоступний:\n{path}", path=filename))

        def browse_files():
            filename = self.browse_for_board(dialog)
            if filename:
                accept_path(filename)

        open_button.setDefault(True)
        open_button.clicked.connect(lambda: open_item(boards.currentItem()))
        cancel.clicked.connect(dialog.reject)
        browse.clicked.connect(browse_files)
        boards.itemDoubleClicked.connect(open_item)
        boards.setFocus()
        return chosen if dialog.exec() == QDialog.DialogCode.Accepted else ""

    def set_busy(self, busy):
        self.loading = busy
        self.view.setEnabled(not busy)
        for action in (self.open_action, self.save_action, self.link_action, self.lopa_action,
                       self.note_action, self.draw_action, self.ruler_action, self.callout_action):
            action.setEnabled(not busy)
        self.lock_action.setEnabled(not busy and self.model["lopa"] in self.cards)
        self.refresh_photo_actions()
        self.refresh_history_actions()

    def open_path(self, filename, recovery=False):
        if self.job is not None or not self.confirm_leave():
            return
        self.flush_recovery()
        self.recovering = recovery
        self.set_busy(True)
        self.statusBar().showMessage(tr("Завантаження дошки…"))
        job = OpenJob(filename)
        self.job = job
        job.done.connect(self.finish_open)
        job.failed.connect(self.fail_open)
        job.finished.connect(self.clear_job)
        job.start()

    def clear_job(self):
        job = self.sender()
        if self.job is job:
            self.job = None
        job.deleteLater()

    def finish_open(self, model, filename):
        try:
            opened_path = str(self.job.filename) if self.job is not None else filename
            self.recovery_source = str(model.get("recovery_source") or "") if self.recovering else opened_path
            if self.recovering:
                self.recovery_id = uuid.uuid4().hex[:12]
            else:
                source = os.path.normcase(os.path.abspath(opened_path))
                self.recovery_id = sha256(source.encode("utf-8")).hexdigest()[:12]
            self.set_board(model, "" if self.recovering else filename)
            if self.recovering:
                self.statusBar().showMessage(tr("Копію відкрито. Збережи її як окрему дошку."))
            elif opened_path:
                self.remember_board(opened_path)
        except Exception as error:
            self.fail_open(str(error))
        finally:
            self.recovering = False
            self.set_busy(False)

    def fail_open(self, message):
        self.recovering = False
        self.set_busy(False)
        self.statusBar().showMessage(tr("Не вдалося відкрити дошку."))
        QMessageBox.warning(self, tr("Дошка"), message)

    def confirm_leave(self):
        self.finish_note()
        if not self.changed:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, tr("Зберегти дошку?"),
                          tr("Зберегти поточну дошку перед закриттям?"),
                          QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                          QMessageBox.StandardButton.Cancel, self)
        for button, label in ((QMessageBox.StandardButton.Save, "Зберегти"),
                              (QMessageBox.StandardButton.Discard, "Не зберігати"),
                              (QMessageBox.StandardButton.Cancel, "Скасувати")):
            box.button(button).setText(tr(label))
        box.setStyleSheet(
            "QPushButton {min-width: 96px; padding: 6px 14px; border-radius: 6px; border: 1px solid #3c3c3c; "
            "background: #2c2c2c; color: #e6e6e6;}"
            "QPushButton:hover {background: #383838;}")
        box.button(QMessageBox.StandardButton.Save).setStyleSheet(
            "QPushButton {background: #2f9b6b; border: 1px solid #3fb985; color: #ffffff; font-weight: bold;}"
            "QPushButton:hover {background: #38b07c;}")
        box.button(QMessageBox.StandardButton.Discard).setStyleSheet(
            "QPushButton {background: #5a2a2d; border: 1px solid #a8454b; color: #ffd9db;}"
            "QPushButton:hover {background: #7a3338;}")
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        confirm = box.exec()
        if confirm == QMessageBox.StandardButton.Save:
            return self.save()
        return confirm == QMessageBox.StandardButton.Discard

    def closeEvent(self, event):
        if self.job is not None or not self.confirm_leave():
            event.ignore()
        else:
            self.flush_recovery()
            self.recovery_writer.shutdown(wait=True)
            self.poll_recovery()
            self.settings.setValue("window_geometry", self.saveGeometry())
            if getattr(self, "passthrough", False):
                from extra_features import unregister_hotkey
                unregister_hotkey()
            if getattr(self, "restart_requested", False):
                updater.start_new_instance(self.filename)
            event.accept()

    def save(self, save_as=False):
        if self.loading:
            return False
        self.finish_note()
        filename = self.filename
        if not filename or save_as:
            filename, _ = QFileDialog.getSaveFileName(self, tr("Зберегти дошку"), filename or "ClearRef.lopaboard",
                                                       "ClearRef (*.lopaboard)",
                                                       options=QFileDialog.Option.DontUseNativeDialog)
            if not filename:
                return False
            if Path(filename).suffix.lower() != ".lopaboard":
                filename += ".lopaboard"
        for ident, card in self.cards.items():
            entry = card.entry
            matrix = QTransform(card.transform())
            matrix *= QTransform.fromTranslate(card.x(), card.y())
            entry["matrix"] = transform_list(matrix)
            parent = card.parentItem()
            entry["parent"] = parent.entry["id"] if isinstance(parent, Card) else None
        try:
            model = {key: value for key, value in self.model.items() if key != "recovery_source"}
            save_project(filename, model)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Збереження дошки"), str(error))
            return False
        self.filename = self.recovery_source = filename
        self.remember_board(filename)
        self.model.pop("recovery_source", None)
        self.unsaved_import = False
        self.history.setClean()
        self.sync_dirty()
        self.statusBar().showMessage(tr("Дошку збережено."), 4500)
        return True

    def fit_board(self, remember=True):
        if remember:
            self.remember_view()
        bounds = self.scene.itemsBoundingRect()
        if bounds.isEmpty():
            bounds = QRectF(-640, -400, 1280, 800)
        margin = max(bounds.width(), bounds.height(), 500) * .035
        frame = bounds.adjusted(-margin, -margin, margin, margin)
        span = max(frame.width(), frame.height(), 1000)
        self.scene.setSceneRect(frame.adjusted(-span, -span, span, span))
        self.view.fitInView(frame, Qt.AspectRatioMode.KeepAspectRatio)

    def focus_lopa(self):
        lopa = self.cards.get(self.model["lopa"])
        if lopa:
            self.remember_view()
            margin = max(lopa.sceneBoundingRect().height(), 1000) * .045
            self.view.fitInView(lopa.sceneBoundingRect().adjusted(-margin, -margin, margin, margin),
                                Qt.AspectRatioMode.KeepAspectRatio)
        else:
            self.statusBar().showMessage(tr("Спочатку познач зображення LOPA."))

    def apply_lopa_layer(self):
        lopa = self.cards.get(self.model["lopa"])
        locked = lopa is not None and self.model.get("lopa_locked", False)
        for card in self.cards.values():
            card.setZValue(card.entry["z"])
            protected = card is lopa and locked
            if protected:
                card.setSelected(False)
            card.setFlag(ITEM.ItemIsSelectable, not protected)
            card.setFlag(ITEM.ItemIsMovable, not protected and not card.entry["locked"])
        self.lock_action.setEnabled(lopa is not None)
        self.lock_action.setChecked(locked)
        if lopa is not None:
            if lopa.parentItem() is not None:
                scene_matrix = lopa.sceneTransform()
                lopa.setParentItem(None)
                lopa.setPos(0, 0)
                lopa.setTransform(scene_matrix)
            lopa.setZValue(BELOW)

    def set_lopa_lock(self, enabled):
        if self.loading or self.model["lopa"] not in self.cards:
            return
        before = self.edit_state()
        self.model["lopa_locked"] = enabled
        self.apply_lopa_layer()
        self.record_edit(before, tr("Змінити блокування LOPA"))
        message = (tr("LOPA заблоковано. Точки зв’язків доступні через C.")
                   if enabled else tr("LOPA знову можна виділяти."))
        self.statusBar().showMessage(message, 5000)

    def set_mode(self, mode):
        self.picking = False
        self.finish_note()
        self.cancel_callout_curve()
        previous, self.mode = self.mode, mode
        if mode != "crop" and getattr(self, "crop_preview", None) is not None:
            self.scene.removeItem(self.crop_preview)
            self.crop_preview = None
        if mode != "crop":
            self.crop_drag = None
        self.pending = None
        self.callout_draft = None
        self.callout_sizing = False
        self.callout_rebind = None
        self.drawing = None
        self.erasing = None
        self.camera_edit = None
        self.measuring = None
        self.measurements.clear()
        self.guide.hide()
        self.guide_fill.setPath(QPainterPath())
        self.callout_preview_mark.hide()
        self.lopa_action.setChecked(mode == "lopa")
        self.link_action.setChecked(mode == "link")
        self.callout_action.setChecked(mode == "callout")
        self.note_action.setChecked(mode == "note")
        self.draw_action.setChecked(mode == "draw")
        self.ruler_action.setChecked(mode == "ruler")
        self.draw_palette.setVisible(mode == "draw")
        if mode == "draw" and previous != "draw":
            # the drawing palette appears next to the cursor at the moment drawing is switched on
            self.draw_palette.place_near(QCursor.pos())
        self.callout_palette.setVisible(mode == "callout")
        self.view.setCursor(Qt.CursorShape.BlankCursor if mode == "draw" else
                            Qt.CursorShape.CrossCursor if mode else Qt.CursorShape.ArrowCursor)
        self.view.viewport().update()
        self.view.viewport().update()
        if not mode:
            self.statusBar().showMessage(tr("Перетягни фото, щоб змінити розкладку. C — новий зв’язок. F — до LOPA."))

    def choose_note(self, enabled):
        self.set_mode("note" if enabled else "")
        if enabled:
            self.statusBar().showMessage(tr("Клацни на дошці, щоб поставити нотатку."))

    def start_picking(self):
        """Eyedropper (P): the next left click on the board takes its colour as the drawing colour.
        The current mode (e.g. drawing) stays on."""
        self.picking = True
        self.view.setCursor(theme.picker_cursor())
        self.view.viewport().update()
        self.statusBar().showMessage(tr("Піпетка: клацни на дошці, щоб узяти колір. Esc — скасувати."))

    def stop_picking(self):
        self.picking = False
        self.view.setCursor(Qt.CursorShape.BlankCursor if self.mode == "draw" else
                            Qt.CursorShape.CrossCursor if self.mode else Qt.CursorShape.ArrowCursor)
        self.view.viewport().update()

    def pick_color(self, pixel):
        zoom = self.view.transform().m11()
        point = self.view.mapToScene(pixel)
        image = QImage(1, 1, QImage.Format.Format_ARGB32)
        image.fill(self.scene.backgroundBrush().color())
        painter = QPainter(image)
        self.scene.render(painter, QRectF(0, 0, 1, 1), QRectF(point, QSizeF(1 / zoom, 1 / zoom)))
        painter.end()
        color = image.pixelColor(0, 0).name()
        self.stop_picking()
        self.set_draw_color(color)
        self.statusBar().showMessage(tr("Колір {color} узято для малювання.", color=color), 4000)

    def apply_canvas_color(self, color):
        color = QColor(color)
        if not color.isValid():
            color = QColor(theme.CANVAS)
        self.scene.setBackgroundBrush(color)
        self.view.viewport().update()

    def set_canvas_color(self, color):
        """Canvas background, app-wide and remembered between launches. Default = PureRef's dark canvas."""
        self.apply_canvas_color(color)
        self.settings.setValue("canvas_color", QColor(color).name())

    def choose_canvas_color(self):
        before = QColor(self.scene.backgroundBrush().color())
        dialog = QColorDialog(before, self)
        dialog.setWindowTitle(tr("Колір фону"))
        dialog.currentColorChanged.connect(self.apply_canvas_color)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selectedColor().isValid():
            self.set_canvas_color(dialog.selectedColor().name())
        else:
            self.apply_canvas_color(before)

    def choose_draw(self, enabled):
        self.set_mode("draw" if enabled else "")
        if enabled:
            self.update_draw_swatch()
            self.statusBar().showMessage(tr("Малюй лівою кнопкою. Палітра біля курсора, її можна перетягнути. [ і ] — розмір пензлика. P — піпетка. Alt+Shift+H / V — віддзеркалити намальоване. Q — режим вибору."))

    def choose_ruler(self, enabled):
        self.set_mode("ruler" if enabled else "")
        if enabled:
            self.statusBar().showMessage(tr("Потягни від початку до кінця відрізка. Q — режим вибору."))

    def begin_measurement(self, position, photo):
        self.measuring = position, position, photo.entry["id"] if photo is not None else None
        self.view.viewport().update()

    def extend_measurement(self, position):
        start, _, photo = self.measuring
        self.measuring = start, position, photo
        self.view.viewport().update()

    def finish_measurement(self, position):
        self.extend_measurement(position)
        start, end, _ = self.measuring
        if QLineF(start, end).length() * self.view.transform().m11() >= 2:
            self.measurements = self.measurements[-1:] + [self.measuring]
        self.measuring = None
        self.view.viewport().update()

    def measurement_distance(self, measurement):
        start, end, ident = measurement
        card = self.cards.get(ident)
        if card is not None:
            local_start, local_end = card.mapFromScene(start), card.mapFromScene(end)
            inverse, valid = QTransform(*card.entry["image_matrix"]).inverted()
            if valid and card.path().contains(local_start) and card.path().contains(local_end):
                return QLineF(inverse.map(local_start), inverse.map(local_end)).length(), ident
        return QLineF(start, end).length(), None

    def measurement_label(self, measurements, index):
        distance, ident = self.measurement_distance(measurements[index])
        label = tr("{distance} пкс фото" if ident is not None else "{distance} од. дошки",
                   distance=f"{distance:.1f}")
        if index == 1:
            previous, previous_ident = self.measurement_distance(measurements[0])
            if previous > 0 and ident == previous_ident:
                label += tr(" · ×{ratio} до попереднього", ratio=f"{distance / previous:.2f}")
        return label

    def new_annotation(self, kind, position, parent=None, transform=None, **content):
        matrix = (transform or QTransform()) * QTransform.fromTranslate(position.x(), position.y())
        if parent is not None:
            inverse, invertible = parent.sceneTransform().inverted()
            if invertible:
                matrix *= inverse
            else:
                parent = None
        entry = {"id": uuid.uuid4().hex, "type": kind, "name": "",
                 "parent": parent.entry["id"] if parent is not None else None,
                 "matrix": transform_list(matrix),
                 "z": max((card.entry["z"] for card in self.cards.values()), default=0) + 1,
                 "locked": False, "opacity": 1, **content}
        self.model["items"].append(entry)
        loading, self.loading = self.loading, True
        try:
            card = self.make_card(entry)
            if parent is not None:
                card.setParentItem(parent)
        finally:
            self.loading = loading
        return card

    def edit_note(self, position=None, card=None, parent=None):
        """Edit a note directly on the board: same place, size and font, no separate window."""
        self.finish_note()
        if card is not None:
            position = card.mapToScene(QPointF())
            parent = card.parentItem()
            item = card.note_text
            background = QColor(card.entry["background"] or "#1b1d22")
            if not background.isValid() or background.alpha() == 0:
                background = QColor("#1b1d22")
            holder = QGraphicsRectItem(card)
            minimum = QSizeF(card.entry["size"][0] if card.entry["size"][0] > 0 else 0,
                             card.entry["size"][1] if card.entry["size"][1] > 0 else 0)
        else:
            item = NoteTextItem(self)
            document = LocalNote()
            document.setDefaultFont(self.note_font)
            item.setDocument(document)
            item.setDefaultTextColor(QColor("#f6f8fa"))
            background = QColor("#292f36")
            holder = QGraphicsRectItem()
            scale = self.view.transform().m11()
            holder.setTransform(QTransform.fromScale(1 / scale, 1 / scale))
            holder.setPos(position)
            self.scene.addItem(holder)
            item.setParentItem(holder)
            minimum = QSizeF(140, 0)
        holder.setBrush(background)
        frame = QPen(QColor("#58d9ae"), 1.2)
        frame.setCosmetic(True)
        holder.setPen(frame)
        holder.setZValue(0.5)
        holder.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        item.setZValue(1)
        item.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        item.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        baseline = item.document().toHtml()

        def fit_frame():
            box = item.boundingRect()
            holder.setRect(0, 0, max(box.width(), minimum.width()), max(box.height(), minimum.height(), 22))

        item.document().contentsChanged.connect(fit_frame)
        fit_frame()
        self.inline_note = holder, item, position, card, parent, baseline
        item.setFocus(Qt.FocusReason.OtherFocusReason)
        cursor = item.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        item.setTextCursor(cursor)
        self.statusBar().showMessage(tr("Ctrl+Enter — зберегти нотатку, Esc — скасувати, Ctrl +/− — розмір шрифту."))

    def show_text_menu(self, global_position):
        item = self.inline_note[1]
        cursor = item.textCursor()
        clipboard = QApplication.clipboard()
        menu = QMenu(self)
        has_selection = cursor.hasSelection()

        def cut():
            clipboard.setText(cursor.selection().toPlainText())
            cursor.removeSelectedText()
            item.setTextCursor(cursor)

        def copy():
            clipboard.setText(cursor.selection().toPlainText())

        def paste():
            cursor.insertText(clipboard.text())
            item.setTextCursor(cursor)

        def select_all():
            cursor.select(QTextCursor.SelectionType.Document)
            item.setTextCursor(cursor)

        for label, handler, enabled in ((tr("Вирізати"), cut, has_selection), (tr("Копіювати"), copy, has_selection),
                                        (tr("Вставити"), paste, bool(clipboard.text())),
                                        (tr("Виділити все"), select_all, True)):
            action = menu.addAction(label, handler)
            action.setEnabled(enabled)
        menu.addSeparator()
        menu.addAction(theme.icon("mic"), tr("Диктувати (Ctrl+M)"), self.dictate)
        menu.exec(global_position)
        if self.inline_note is not None:
            self.inline_note[1].setFocus(Qt.FocusReason.OtherFocusReason)

    def dictate(self):
        """Start Windows voice typing (Win+H) for the note being edited; it understands the languages
        installed in Windows, e.g. English and Ukrainian."""
        if self.inline_note is None:
            target = self.note_target()
            if target is None or target[0] != "card":
                self.statusBar().showMessage(tr("Диктувати можна під час редагування нотатки: двічі клацни по ній."), 5000)
                return
            self.edit_note(card=target[1])
        self.inline_note[1].setFocus(Qt.FocusReason.OtherFocusReason)
        if os.name != "nt":
            self.statusBar().showMessage(tr("Диктовка працює у Windows (Win+H)."), 5000)
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            for code, flags in ((0x5B, 0), (0x48, 0), (0x48, 2), (0x5B, 2)):
                user32.keybd_event(code, 0, flags, 0)
        except Exception:
            self.statusBar().showMessage(tr("Не вдалося запустити диктовку. Натисни Win+H."), 5000)
            return
        self.statusBar().showMessage(tr("Диктовка Windows: говори англійською чи українською. Мова — Win+Пробіл."), 7000)

    def note_font_step(self, delta):
        if self.inline_note is None:
            return
        document = self.inline_note[1].document()
        whole = QTextCursor(document)
        whole.select(QTextCursor.SelectionType.Document)
        size = whole.charFormat().fontPointSize() or document.defaultFont().pointSizeF()
        style = QTextCharFormat()
        style.setFontPointSize(max(4, min(512, size + delta)))
        whole.mergeCharFormat(style)

    def position_note_editor(self):
        pass

    def note_editor_contains(self, scene_point):
        if self.inline_note is None:
            return False
        item = self.inline_note[1]
        return item.sceneBoundingRect().contains(scene_point)

    def finish_note(self, commit=True):
        if self.inline_note is None:
            return
        holder, item, position, card, parent, baseline = self.inline_note
        html = item.document().toHtml()
        has_text = bool(item.toPlainText().strip())
        pending = getattr(item, "pending_background", None)
        self.inline_note = None
        item.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        item.clearFocus()
        if holder.scene() is not None:
            self.scene.removeItem(holder)
        if commit and has_text and (card is None or html != baseline or pending):
            before = self.edit_state()
            if card is None:
                scale = self.view.transform().m11()
                matrix = QTransform.fromScale(1 / scale, 1 / scale)
                self.new_annotation("note", position, parent=parent, transform=matrix,
                                    html=html, size=[-1, -1], background=pending or "#292f36")
            else:
                card.entry["html"] = html
                if pending:
                    card.entry["background"] = pending
                self.render_note(card)
                self.update_links()
            self.record_edit(before, tr("Змінити нотатку") if card else tr("Додати нотатку"))
        elif card is not None and card.entry["id"] in self.cards:
            self.render_note(card)
        self.set_mode("")
        self.view.setFocus()

    def make_draw_palette(self):
        self.draw_palette = FloatingPalette(self.view)
        self.draw_palette.setObjectName("drawPalette")
        self.draw_palette.setMovable(False)
        self.draw_palette.setFloatable(False)
        self.draw_palette.setIconSize(QSize(20, 20))
        self.draw_palette.setStyleSheet(DRAW_PALETTE_STYLE)
        tools = QActionGroup(self.draw_palette)
        self.draw_buttons = []
        light = "#e6e6e6"
        for kind, icon, label in (("free", "pencil", "Від руки"), ("line", "tool_line", "Пряма лінія"),
                                  ("circle", "tool_circle", "Овал (Shift — коло)"),
                                  ("square", "tool_square", "Прямокутник (Shift — квадрат)"),
                                  ("cross", "tool_cross", "Хрестик X"),
                                  ("arrow", "tool_arrow", "Стрілка"), ("camera", "tool_camera", "Камера"),
                                  ("eraser", "eraser", "Гумка")):
            if kind == "eraser":
                self.draw_palette.addSeparator()
            button = self.draw_palette.addAction(theme.icon(icon, light), "")
            if kind == "camera":
                self.camera_draw_action = button
            button.setCheckable(True)
            button.setChecked(kind == self.draw_kind)
            button.triggered.connect(lambda checked=False, value=kind: self.set_draw_kind(value))
            tools.addAction(button)
            self.draw_buttons.append((button, label))
        self.draw_palette.addSeparator()
        for color, name in (("#ff6333", "Помаранчевий"), ("#ff526d", "Червоний"), ("#ffd166", "Жовтий"),
                            ("#46d8a2", "Зелений"), ("#63b8ff", "Блакитний"), ("#f6f8fa", "Білий")):
            swatch = QPushButton()
            swatch.setFixedSize(20, 20)
            swatch.setCursor(Qt.CursorShape.PointingHandCursor)
            swatch.setStyleSheet(f"QPushButton {{background: {color}; border: 2px solid #2b2b2b; border-radius: 10px;}}"
                                 "QPushButton:hover {border: 2px solid #e6e6e6;}")
            swatch.clicked.connect(lambda checked=False, value=color: self.set_draw_color(value))
            self.draw_palette.addWidget(swatch)
            self.draw_buttons.append((swatch, name))
        self.draw_color_button = QPushButton()
        self.draw_color_button.clicked.connect(self.choose_draw_color)
        self.draw_palette.addWidget(self.draw_color_button)
        self.draw_buttons.append((self.draw_color_button, "Колір штриха"))
        self.draw_fill_button = QPushButton()
        self.draw_fill_button.setIconSize(QSize(20, 20))
        self.draw_fill_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.draw_fill_button.setStyleSheet(
            "QPushButton {background: transparent; color: #e6e6e6; border: 0; border-radius: 6px; padding: 4px 6px;}"
            "QPushButton:hover {background: #333333;}")
        self.draw_fill_button.clicked.connect(self.open_draw_fill)
        self.draw_palette.addWidget(self.draw_fill_button)
        self.draw_buttons.append((self.draw_fill_button, "Заливка замкнених фігур"))
        self.draw_width_input = QSpinBox()
        self.draw_width_input.setRange(1, 40)
        self.draw_width_input.setSuffix(" px")
        self.draw_width_input.setValue(self.draw_width)
        self.draw_width_input.valueChanged.connect(self.set_draw_width)
        # give the keyboard back to the board, so D, Q and Ctrl+Z keep working after typing a width
        self.draw_width_input.editingFinished.connect(lambda: self.view.setFocus())
        self.draw_palette.addWidget(self.draw_width_input)
        self.draw_buttons.append((self.draw_width_input, "Товщина штриха"))
        self.draw_palette.addSeparator()
        self.ruler_action.setIcon(theme.icon("ruler", light))
        self.draw_palette.addAction(self.picker_action)
        self.draw_palette.addAction(self.ruler_action)
        self.update_draw_swatch()
        self.translate_draw_palette()
        self.draw_palette.hide()

    def translate_draw_palette(self):
        self.draw_fill_button.setText(tr("Заливка"))
        for button, label in self.draw_buttons:
            button.setToolTip(tr(label))
            widget = self.draw_palette.widgetForAction(button) if isinstance(button, QAction) else button
            if widget is not None:
                widget.setAccessibleName(tr(label))

    def update_draw_swatch(self):
        color = self.draw_color or self.model["color"]
        self.draw_color_button.setText(color.upper())
        self.draw_color_button.setStyleSheet(
            f"QPushButton {{background: transparent; color: #e6e6e6; border: 0; border-bottom: 3px solid {color}; "
            "border-radius: 0; padding: 3px 6px 1px 6px;}")
        self.draw_fill_button.setIcon(fill_panel.swatch_icon(self.draw_fill, self.draw_fill_opacity))

    # ---- fill of closed shapes: for new ones from the drawing palette, for existing ones from the context menu
    def set_draw_fill(self, color, opacity):
        self.draw_fill, self.draw_fill_opacity = color, opacity
        self.settings.setValue("draw/fill", color or "")
        self.settings.setValue("draw/fill_opacity", opacity)
        self.update_draw_swatch()

    def ask_fill_color(self, color, opacity):
        """Any colour, with its opacity (alpha) in the same dialog; None when cancelled."""
        start = QColor(fill_panel.argb(color or self.draw_color or self.model["color"], opacity))
        chosen = QColorDialog.getColor(start, self, tr("Колір заливки"),
                                       QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if not chosen.isValid():
            return None
        return chosen.name(), min(100, max(5, round(chosen.alphaF() * 100)))

    def fill_menu_panel(self, menu, color, opacity):
        panel = fill_panel.FillPanel(color, opacity, lambda: self.draw_color or self.model["color"], menu)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(panel)
        menu.addAction(holder)
        return panel

    def open_draw_fill(self):
        menu = QMenu(self)
        panel = self.fill_menu_panel(menu, self.draw_fill, self.draw_fill_opacity)
        panel.changed.connect(self.set_draw_fill)

        def custom():
            menu.close()
            QTimer.singleShot(0, choose)

        def choose():
            chosen = self.ask_fill_color(self.draw_fill, self.draw_fill_opacity)
            if chosen is not None:
                self.set_draw_fill(*chosen)

        panel.custom.connect(custom)
        menu.exec(self.draw_fill_button.mapToGlobal(QPoint(0, self.draw_fill_button.height() + 6)))
        menu.deleteLater()
        self.view.setFocus()

    @staticmethod
    def fillable(stroke):
        return bool(stroke.get("fill_color")) or fill_panel.is_closed(path_from(stroke["path"]))

    def fillable_cards(self):
        return [card for card in self.selected_cards(("drawing",))
                if not card.entry.get("camera") and not card.entry.get("locked")
                and any(self.fillable(stroke) for stroke in card.entry["strokes"])]

    @classmethod
    def filled_strokes(cls, strokes, color, opacity):
        """Copy of the strokes with every closed one filled (color None = without fill)."""
        result = []
        for stroke in strokes:
            stroke = dict(stroke)
            if cls.fillable(stroke):
                if color is None:
                    if not stroke.get("outline", True):
                        continue  # only the fill was left of it
                    stroke.pop("fill_color", None)
                else:
                    if not stroke.get("fill_color"):
                        path = path_from(stroke["path"])
                        path.setFillRule(Qt.FillRule.WindingFill)  # no holes where a loop crosses itself
                        stroke["path"] = encode_path(path)
                    stroke["fill_color"] = fill_panel.argb(color, opacity)
            result.append(stroke)
        return result or strokes  # a drawing never becomes empty

    def fill_cards(self, originals, color, opacity):
        for card, strokes in originals.items():
            if self.cards.get(card.entry["id"]) is card:
                card.entry["strokes"] = self.filled_strokes(strokes, color, opacity)
                self.render_drawing(card)

    def add_fill_menu(self, menu):
        cards = self.fillable_cards()
        if not cards:
            return
        current = next((QColor(stroke["fill_color"]) for card in cards for stroke in card.entry["strokes"]
                        if stroke.get("fill_color")), None)
        color = current.name() if current is not None else None
        opacity = max(5, round(current.alphaF() * 100)) if current is not None else self.draw_fill_opacity
        fill = self.submenu(menu, "Заливка", "fill")
        panel = self.fill_menu_panel(fill, color, opacity)
        originals = {card: deepcopy(card.entry["strokes"]) for card in cards}
        session = {}

        def begin():
            session["before"] = self.edit_state()

        def finish():  # everything tried while the menu was open is one undo step
            before = session.pop("before", None)
            if before is not None:
                self.record_edit(before, tr("Змінити заливку"))

        def choose():
            chosen = self.ask_fill_color(panel.color, panel.opacity)
            if chosen is not None:
                before = self.edit_state()
                self.fill_cards(originals, *chosen)
                self.record_edit(before, tr("Змінити заливку"))

        def custom():
            menu.close()
            QTimer.singleShot(0, choose)

        fill.aboutToShow.connect(begin)
        fill.aboutToHide.connect(finish)
        panel.changed.connect(lambda value, amount: self.fill_cards(originals, value, amount))
        panel.custom.connect(custom)

    def set_draw_color(self, color):
        self.draw_color = color
        self.settings.setValue("draw/color", color or "")
        self.update_draw_swatch()

    def set_draw_kind(self, kind):
        self.draw_kind = kind
        self.view.viewport().update()
        self.settings.setValue("draw/kind", kind)

    def step_draw_width(self, direction):
        """[ makes the brush (pen, eraser, shapes) thinner, ] makes it thicker."""
        width = self.draw_width
        step = 1 if width < 10 else 2 if width < 20 else 4
        new = max(1, min(40, width + direction * step))
        self.draw_width_input.setValue(new)
        self.statusBar().showMessage(tr("Розмір пензлика: {width} px", width=new), 1500)

    def set_draw_width(self, width):
        self.draw_width = width
        self.settings.setValue("draw/width", width)
        self.view.viewport().update()

    def choose_draw_color(self):
        color = QColorDialog.getColor(QColor(self.draw_color or self.model["color"]), self, tr("Колір штриха"))
        if color.isValid():
            self.set_draw_color(color.name())

    def edit_camera(self, card):
        self.choose_draw(True)
        self.camera_draw_action.trigger()
        self.camera_edit = card
        self.view.setFocus()
        self.statusBar().showMessage(tr("Потягни в напрямку камери. Ctrl або Shift — крок 15°."), 6000)

    @staticmethod
    def camera_paths(start, end):
        axis = end - start
        length = math.hypot(axis.x(), axis.y())
        side = QPointF(-axis.y(), axis.x()) * .48
        body = QPainterPath()
        half = length * .17
        body.addRect(QRectF(-half, -half, half * 2, half * 2))
        rotation = QTransform().rotate(math.degrees(math.atan2(axis.y(), axis.x())))
        body = (rotation * QTransform.fromTranslate(start.x(), start.y())).map(body)
        # The rays meet at the middle of the body's front edge, not inside the square.
        apex = start + (axis / length * half if length else QPointF())
        fan = QPainterPath(end - side)
        fan.lineTo(apex)
        fan.lineTo(end + side)
        return fan, body

    # ---- eraser: removes pieces of freehand strokes and shapes under the brush
    def eraser_radius(self):
        return (self.draw_width * 1.5 + 6) / self.view.transform().m11()

    def show_eraser_guide(self, position):
        radius = self.eraser_radius()
        ring = QPainterPath()
        ring.addEllipse(position, radius, radius)
        pen = QPen(QColor("#ffffff"), 1.2)
        pen.setCosmetic(True)
        self.guide.setPen(pen)
        self.guide_fill.setPath(QPainterPath())
        self.guide.setPath(QPainterPath())

    @staticmethod
    def erase_polyline(points, center, radius):
        """Cut the part of a polyline that lies inside the circle; returns the remaining pieces."""
        dense = []
        step = max(radius / 3, 0.5)
        for index, point in enumerate(points):
            if index and dense:
                last = dense[-1]
                distance = math.hypot(point.x() - last.x(), point.y() - last.y())
                count = int(distance / step)
                for number in range(1, count + 1):
                    ratio = number / (count + 1)
                    dense.append(QPointF(last.x() + (point.x() - last.x()) * ratio,
                                         last.y() + (point.y() - last.y()) * ratio))
            dense.append(QPointF(point))
        pieces, current, hit = [], [], False
        for point in dense:
            if math.hypot(point.x() - center.x(), point.y() - center.y()) > radius:
                current.append(point)
            else:
                hit = True
                if len(current) >= 2:
                    pieces.append(current)
                current = []
        if len(current) >= 2:
            pieces.append(current)
        return pieces, hit

    def erase_filled(self, stroke, path, center, radius):
        """Rub a hole in a filled shape. The first touch splits it into a fill without outline and the outline line."""
        brush = QPainterPath()
        brush.addEllipse(center, radius, radius)
        rest = path.subtracted(brush) if path.intersects(brush) else path
        parts = [dict(stroke, path=encode_path(rest), outline=False)] if not rest.isEmpty() else []
        if not stroke.get("outline", True):
            return parts if rest is not path else [stroke]
        line = {key: value for key, value in stroke.items() if key != "fill_color"}
        pieces, touched = [], rest is not path
        for polygon in path.toSubpathPolygons():
            left, hit = self.erase_polyline(list(polygon), center, radius + stroke["width"] / 2)
            pieces.extend(left)
            touched = touched or hit
        if not touched:
            return [stroke]
        result = QPainterPath()
        for piece in pieces:
            result.moveTo(piece[0])
            for point in piece[1:]:
                result.lineTo(point)
        if pieces:
            parts.append(dict(line, path=encode_path(result)))
        return parts

    def erase_at(self, position):
        radius = self.eraser_radius()
        state = self.erasing
        for card in list(self.cards.values()):
            if card.entry["type"] != "drawing" or card.entry["id"] in state["gone"] or card.entry.get("locked"):
                continue
            if not card.sceneBoundingRect().adjusted(-radius, -radius, radius, radius).contains(position):
                continue
            inverse, valid = card.sceneTransform().inverted()
            if not valid:
                continue
            center = inverse.map(position)
            local = radius * math.sqrt(abs(inverse.determinant()))
            strokes, changed = [], False
            for stroke in card.entry["strokes"]:
                path = path_from(stroke["path"])
                reach = local + stroke["width"] / 2
                if not path.boundingRect().adjusted(-reach, -reach, reach, reach).contains(center):
                    strokes.append(stroke)
                    continue
                if stroke.get("fill_color"):
                    parts = self.erase_filled(stroke, path, center, local)
                    changed = changed or parts != [stroke]
                    strokes.extend(parts)
                    continue
                if stroke.get("fill") or card.entry.get("camera"):
                    hit = QPainterPathStroker()
                    hit.setWidth(stroke["width"] + 2 * local)
                    if hit.createStroke(path).contains(center) or (stroke.get("fill") and path.contains(center)):
                        strokes = []
                        changed = True
                        break
                    strokes.append(stroke)
                    continue
                pieces, touched = [], False
                for polygon in path.toSubpathPolygons():
                    part, hit = self.erase_polyline(list(polygon), center, reach)
                    pieces.extend(part)
                    touched = touched or hit
                if not touched:
                    strokes.append(stroke)
                    continue
                changed = True
                if pieces:
                    result = QPainterPath()
                    for piece in pieces:
                        result.moveTo(piece[0])
                        for point in piece[1:]:
                            result.lineTo(point)
                    strokes.append(dict(stroke, path=encode_path(result)))
            if not changed:
                continue
            state["changed"] = True
            card.entry["strokes"] = strokes
            if strokes:
                self.render_drawing(card)
            else:
                state["gone"].add(card.entry["id"])
                card.hide()

    def finish_erasing(self, position):
        state, self.erasing = self.erasing, None
        self.drawing = None
        self.guide.hide()
        self.guide.setPath(QPainterPath())
        if not state["changed"]:
            return
        gone = state["gone"]
        for ident in gone:
            self.cards[ident].show()
        if gone:
            after = self.edit_state()
            kept = []
            for entry in after["items"]:
                if entry["id"] in gone:
                    continue
                if entry["parent"] in gone:
                    entry = dict(entry, parent=None, matrix=transform_list(self.cards[entry["id"]].sceneTransform()))
                kept.append(entry)
            after["items"] = kept
            after["links"] = [link for link in after["links"]
                              if link.get("source") not in gone and link.get("target") not in gone]
            self.restore_edit(after)
            self.set_mode("draw")
        self.record_edit(state["before"], tr("Гумка"))

    def begin_drawing(self, position, parent=None):
        if self.draw_kind == "eraser":
            self.erasing = {"before": self.edit_state(), "gone": set(), "changed": False}
            self.drawing = position, QPainterPath(), parent, "eraser", self.draw_width, "#ffffff"
            self.show_eraser_guide(position)
            self.erase_at(position)
            return
        camera = self.camera_edit if self.draw_kind == "camera" else None
        color = self.draw_color or self.model["color"]
        if camera is not None:
            position = camera.mapToScene(QPointF())
            color = camera.entry["strokes"][0]["color"]
        self.drawing = position, QPainterPath(position), parent, self.draw_kind, self.draw_width, color
        pen = QPen(QColor(self.drawing[-1]), self.draw_width)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.guide.setPen(pen)
        self.guide.setPath(self.drawing[1])
        self.guide.show()

    def extend_drawing(self, position, snap=False):
        if self.erasing is not None:
            self.show_eraser_guide(position)
            self.erase_at(position)
            return
        start, path, parent, kind, width, color = self.drawing
        if snap and kind in ("line", "arrow", "camera"):
            delta = position - start
            step = math.pi / 12
            angle = round(math.atan2(delta.y(), delta.x()) / step) * step
            position = start + QPointF(math.cos(angle), math.sin(angle)) * math.hypot(delta.x(), delta.y())
        if kind == "free":
            path.setFillRule(Qt.FillRule.WindingFill)
            path.lineTo(position)
        elif kind == "camera":
            paths = self.camera_paths(start, position)
            path = paths[0] + paths[1]
            self.drawing = start, paths, parent, kind, width, color
            self.show_camera_guide(paths, color)
            return
        elif kind == "line":
            path = QPainterPath(start)
            path.lineTo(position)
            self.drawing = start, path, parent, kind, width, color
        else:
            path = QPainterPath()
            delta = position - start
            if kind == "square" or kind == "circle":
                # rectangle / ellipse by default; Shift (or Ctrl) makes equal sides: square / circle
                corner = position
                if snap:
                    size = max(abs(delta.x()), abs(delta.y()))
                    corner = start + QPointF(math.copysign(size, delta.x()), math.copysign(size, delta.y()))
                rect = QRectF(start, corner).normalized()
                if kind == "circle":
                    path.addEllipse(rect)
                else:
                    path.addRect(rect)
            elif kind == "cross":
                # an even X: always equal arms (square bounds), drawn from the start corner
                size = max(abs(delta.x()), abs(delta.y()))
                corner = start + QPointF(math.copysign(size, delta.x() or 1), math.copysign(size, delta.y() or 1))
                rect = QRectF(start, corner).normalized()
                path.moveTo(rect.topLeft())
                path.lineTo(rect.bottomRight())
                path.moveTo(rect.topRight())
                path.lineTo(rect.bottomLeft())
            else:
                length = math.hypot(delta.x(), delta.y())
                if length > 0:
                    unit = delta / length
                    head = min(length * .4, max(11, width * 3) / self.view.transform().m11())
                    side = QPointF(-unit.y(), unit.x()) * head * .45
                    base = position - unit * head
                    path.moveTo(start)
                    path.lineTo(position)
                    path.moveTo(base + side)
                    path.lineTo(position)
                    path.lineTo(base - side)
            self.drawing = start, path, parent, kind, width, color
        fill = QPainterPath()
        if self.draw_fill and self.shape_closed(kind, path):
            fill = path
            self.guide_fill.setPen(QPen(Qt.PenStyle.NoPen))
            self.guide_fill.setBrush(QColor(fill_panel.argb(self.draw_fill, self.draw_fill_opacity)))
        self.guide_fill.setPath(fill)
        self.guide.setPath(path)

    @staticmethod
    def shape_closed(kind, path):
        return kind in ("circle", "square") or kind == "free" and fill_panel.is_closed(path)

    def show_camera_guide(self, paths, color):
        """Live preview of a camera: open rays plus a filled body, drawn a little heavier than other strokes."""
        pen = QPen(QColor(color), self.draw_width * CAMERA_WIDTH)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.guide.setPen(pen)
        self.guide.setPath(paths[0])
        self.guide_fill.setPen(pen)
        self.guide_fill.setBrush(QColor(color))
        self.guide_fill.setPath(paths[1])

    def finish_drawing(self, position, snap=False):
        if self.erasing is not None:
            self.erase_at(position)
            self.finish_erasing(position)
            return
        self.extend_drawing(position, snap)
        start, path, parent, kind, width, color = self.drawing
        self.drawing = None
        self.guide.hide()
        self.guide_fill.setPath(QPainterPath())
        filled = bool(self.draw_fill) and self.shape_closed(kind, path)
        if filled and kind == "free":
            path.closeSubpath()
        paths = path if kind == "camera" else (path,)
        if paths[0].isEmpty() or (kind != "free" and start == position):
            return
        before = self.edit_state()
        editing = self.camera_edit if kind == "camera" else None
        transform = QTransform.fromTranslate(-start.x(), -start.y())
        stroke_width = width * (CAMERA_WIDTH if kind == "camera" else 1) / self.view.transform().m11()
        if editing is not None:
            transform, valid = editing.sceneTransform().inverted()
            if not valid:
                return
            stroke_width = editing.entry["strokes"][0]["width"]
        strokes = [{"path": encode_path(transform.map(part)), "width": stroke_width,
                    "color": color, "fill": index == 1} for index, part in enumerate(paths)]
        if filled:
            strokes = self.filled_strokes(strokes, self.draw_fill, self.draw_fill_opacity)
        if editing is None:
            card = self.new_annotation("drawing", start, parent=parent, marker=kind in ("circle", "square", "cross"),
                                       camera=kind == "camera", strokes=strokes)
        else:
            card = editing
            card.entry["strokes"] = strokes
            self.render_drawing(card)
            self.camera_edit = None
        self.scene.clearSelection()
        card.setSelected(True)
        self.record_edit(before, tr("Змінити напрям і розмір камери" if editing is not None else "Намалювати штрих"))
        if kind == "camera" and editing is None:
            QTimer.singleShot(0, lambda: self.edit_camera_label(card) if card.entry["id"] in self.cards else None)

    def choose_lopa(self, enabled):
        self.set_mode("lopa" if enabled else "")
        if enabled:
            self.statusBar().showMessage(tr("Клацни по зображенню, яке буде фоном LOPA."))

    def choose_link(self, enabled):
        self.set_mode("link" if enabled else "")
        if enabled:
            self.statusBar().showMessage(tr("Клацни позначку, нотатку або фото, потім фото призначення."))

    def make_callout_palette(self):
        self.callout_palette = QToolBar(self)
        self.callout_palette.setMovable(False)
        self.callout_palette.setFloatable(False)
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, self.callout_palette)
        self.callout_outline_label = QLabel()
        self.callout_palette.addWidget(self.callout_outline_label)
        self.callout_outline = QComboBox()
        for key, label in CALLOUT_OUTLINES:
            self.callout_outline.addItem(tr(label), key)
        self.callout_outline.currentIndexChanged.connect(self.choose_callout_outline)
        self.callout_palette.addWidget(self.callout_outline)
        self.callout_palette.addSeparator()
        self.callout_caption = QLabel(self.callout_palette)
        self.callout_palette.addWidget(self.callout_caption)
        group = QActionGroup(self.callout_palette)
        self.callout_symbols = {}
        for shape, symbol in (("arrow", "↗"), ("square", "□"), ("circle", "○")):
            action = self.callout_palette.addAction(symbol)
            action.setCheckable(True)
            action.setChecked(shape == self.callout_shape)
            action.triggered.connect(lambda checked=False, value=shape: self.change_callout_shape(value))
            group.addAction(action)
            self.callout_symbols[shape] = action
        self.callout_palette.addSeparator()
        self.callout_style_button = self.callout_palette.addAction("")
        self.callout_style_button.triggered.connect(lambda: self.edit_callout_style())
        self.translate_callout_palette()
        self.callout_palette.hide()

    def translate_callout_palette(self):
        self.callout_outline_label.setText(tr("Обводка"))
        for index, (_, label) in enumerate(CALLOUT_OUTLINES):
            self.callout_outline.setItemText(index, tr(label))
        self.callout_caption.setText(tr("Кінець виноски"))
        self.callout_style_button.setText(tr("Стиль нових виносок…"))
        for shape, label in (("arrow", "Стрілка"), ("square", "Квадрат"), ("circle", "Коло")):
            action = self.callout_symbols[shape]
            action.setToolTip(tr(label))
            self.callout_palette.widgetForAction(action).setAccessibleName(tr(label))

    def choose_callout(self, enabled):
        self.set_mode("callout" if enabled else "")
        if enabled:
            self.view.setFocus()
            self.statusBar().showMessage(tr("Потягни від центру обводки. Shift — коло або квадрат."))

    def choose_callout_outline(self, index):
        outline = self.callout_outline.itemData(index)
        self.callout_style["outline"] = outline
        if self.callout_draft is not None:
            self.callout_draft["style"]["outline"] = outline
            pixel = self.view.viewport().mapFromGlobal(QCursor.pos())
            self.preview_callout(self.view.mapToScene(pixel))

    def change_callout_shape(self, shape, link=None):
        self.callout_shape = shape
        self.callout_symbols[shape].setChecked(True)
        if link is not None and link["tip_shape"] != shape:
            before = self.edit_state()
            link["tip_shape"] = shape
            self.update_links()
            self.record_edit(before, tr("Змінити кінець виноски"))

    def edit_callout_style(self, link=None):
        old = self.callout_style if link is None else link.get("style", {})
        dimensions = None
        if link is not None:
            source = self.cards[link["source"]]
            center = QPointF(*link["point"])
            zoom = self.view.transform().m11()
            scale = [max(1e-9, QLineF(source.mapToScene(center), source.mapToScene(center + axis)).length() * zoom)
                     for axis in (QPointF(1, 0), QPointF(0, 1))]
            dimensions = [2 * radius * factor for radius, factor in zip(self.outline_radii(link), scale)]
        dialog = CalloutStyleDialog(self, old, CALLOUT_COLOR, dimensions)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        style = dialog.chosen_style()
        sizes = dialog.changed_dimensions()
        if link is None:
            self.callout_style = style
            self.callout_outline.setCurrentIndex(self.callout_outline.findData(style["outline"]))
            if self.callout_draft is not None:
                self.callout_draft["style"] = style.copy()
                position = self.view.viewport().mapFromGlobal(QCursor.pos())
                self.preview_callout(self.view.mapToScene(position))
            self.view.setFocus()
        elif (CALLOUT_STYLE | old) != style or any(value is not None for value in sizes):
            before = self.edit_state()
            link["style"] = style
            if any(value is not None for value in sizes):
                old_radii = self.outline_radii(link)
                link["radius"], link["radius_y"] = [
                    radius if value is None else value / (2 * factor)
                    for value, factor, radius in zip(sizes, scale, old_radii)]
            self.update_links()
            self.record_edit(before, tr("Змінити стиль виноски"))

    @staticmethod
    def anchor_coordinates(card, scene_point):
        return list(card.mapFromScene(scene_point).toTuple())

    def press_callout(self, pixel, position, photo):
        if self.callout_rebind is not None:
            return
        if self.callout_draft is not None:
            if photo is not None:
                before = self.edit_state()
                self.model["links"].append(dict(self.callout_draft, id=uuid.uuid4().hex,
                                                target=photo.entry["id"],
                                                target_point=self.anchor_coordinates(photo, position),
                                                tip_shape=self.callout_shape))
                self.update_links()
                self.record_edit(before, tr("Додати виноску"))
                self.choose_callout(True)
            return

        existing = self.precise_callout_at(pixel, ends_only=True)
        if existing is not None:
            link, endpoint = existing
            self.select_callout(link)
            self.callout_rebind = link["id"], endpoint, pixel
            return
        if self.press_callout_wire(pixel, position):
            return
        if photo is None:
            return
        self.scene.clearSelection()
        local = photo.mapFromScene(position)
        screen_radius = self.view.mapToScene(pixel + QPoint(12, 0))
        radius = QLineF(local, photo.mapFromScene(screen_radius)).length()
        self.callout_draft = {"source": photo.entry["id"], "point": list(local.toTuple()),
                              "radius": radius, "style": self.callout_style.copy()}
        self.callout_sizing = True
        self.preview_callout(position)

    def release_callout(self, position, photo, lock_aspect=False):
        if self.callout_sizing:
            self.preview_callout(position, lock_aspect)
            self.callout_sizing = False
            self.statusBar().showMessage(tr("Клацни точне місце кінця виноски на фото або LOPA."))
        elif self.callout_rebind is not None:
            ident, endpoint, press = self.callout_rebind
            pixel = self.view.mapFromScene(position)
            if press is not None and (pixel - press).manhattanLength() < QApplication.startDragDistance():
                self.begin_callout_rebind(ident, endpoint)
            elif photo is not None or endpoint == "joint":
                original = self.get_callout(ident)
                if original is not None:
                    before = self.edit_state()
                    self.rebind_callout(original, endpoint, photo, position)
                    self.update_links()
                    self.record_edit(before, tr("Переприв’язати виноску"))
                self.choose_callout(True)
            elif press is not None:
                self.choose_callout(True)

    def preview_callout(self, position, lock_aspect=False):
        if self.callout_draft is not None:
            link = self.callout_draft
            source = self.cards[link["source"]]
            center = QPointF(*link["point"])
            if self.callout_sizing:
                offset = source.mapFromScene(position) - center
                if QLineF(source.mapToScene(center), position).length() * self.view.transform().m11() >= 2:
                    x, y = abs(offset.x()), abs(offset.y())
                    if lock_aspect:
                        x = y = max(x, y)
                    zoom = self.view.transform().m11()
                    minimum = [1.5 / max(1e-9, QLineF(source.mapToScene(center),
                               source.mapToScene(center + axis)).length() * zoom)
                               for axis in (QPointF(1, 0), QPointF(0, 1))]
                    link["radius"], link["radius_y"] = max(minimum[0], x), max(minimum[1], y)
            ring, path = self.callout_paths(source, link, position)
            self.paint_callout_preview(link, ring, path if not self.callout_sizing else None)
        elif self.callout_rebind is not None:
            ident, endpoint, _ = self.callout_rebind
            link = self.get_callout(ident)
            if link is None:
                return
            source, target = self.cards[link["source"]], self.cards[link["target"]]
            end = target.mapToScene(QPointF(*link["target_point"]))
            if endpoint == "point":
                moving = dict(link, point=self.anchor_coordinates(source, position))
                ring, path = self.callout_paths(source, moving, end)
            elif endpoint == "joint":
                moving = dict(link, joint=self.outline_angle(source, link, position))
                ring, path = self.callout_paths(source, moving, end)
            else:
                ring, path = self.callout_paths(source, link, position)
            self.paint_callout_preview(link, ring, path)

    def paint_callout_preview(self, link, ring, path):
        style = CALLOUT_STYLE | link.get("style", {})
        color = CALLOUT_COLOR
        self.callout_preview_mark.setPath(ring)
        self.callout_preview_mark.setPen(callout_pen(style["start_color"] or color, 2))
        self.callout_preview_mark.show()
        if path is not None:
            self.guide.setPath(path)
            self.guide.setPen(callout_pen(style["line_color"] or color, 1.7, style["pattern"]))
            self.guide.show()
        else:
            self.guide.hide()

    def get_callout(self, ident):
        return next((link for link in self.model["links"] if link["id"] == ident and "target_point" in link), None)

    def select_callout(self, link):
        self.scene.clearSelection()
        self.link_items[link["id"]][0].setSelected(True)

    def begin_callout_rebind(self, ident, endpoint):
        self.choose_callout(True)
        self.callout_rebind = ident, endpoint, None
        message = ("Клацни нове місце стику на обводці." if endpoint == "joint"
                   else "Клацни нове місце прив’язки на фото або LOPA.")
        self.statusBar().showMessage(tr(message))

    @staticmethod
    def outline_radii(link):
        return link["radius"], link.get("radius_y", link["radius"])

    @staticmethod
    def outline_angle(source, link, position):
        direction = source.mapFromScene(position) - QPointF(*link["point"])
        return math.atan2(direction.y(), direction.x())

    def callout_radii_on(self, link, photo):
        source = self.cards[link["source"]]
        origin = QPointF(*link["point"])
        first = photo.mapFromScene(source.mapToScene(origin))
        rx, ry = self.outline_radii(link)
        return [max(.01, QLineF(first, photo.mapFromScene(source.mapToScene(origin + axis))).length())
                for axis in (QPointF(rx, 0), QPointF(0, ry))]

    def rebind_callout(self, link, endpoint, photo, position):
        if endpoint == "joint":
            link["joint"] = self.outline_angle(self.cards[link["source"]], link, position)
            return
        if endpoint == "point":
            if link["source"] != photo.entry["id"]:
                link["radius"], link["radius_y"] = self.callout_radii_on(link, photo)
            link["source"] = photo.entry["id"]
        else:
            link["target"] = photo.entry["id"]
        link[endpoint] = self.anchor_coordinates(photo, position)

    def reverse_callout(self, link):
        before = self.edit_state()
        link["radius"], link["radius_y"] = self.callout_radii_on(link, self.cards[link["target"]])
        link["source"], link["target"] = link["target"], link["source"]
        link["point"], link["target_point"] = link["target_point"], link["point"]
        link.pop("joint", None)
        if "style" in link:
            style = CALLOUT_STYLE | link["style"]
            link["style"] = dict(style, start_color=style["end_color"], end_color=style["start_color"],
                                 bend=-style["bend"])
            if "controls" in style:
                x1, y1, x2, y2 = style["controls"]
                link["style"]["controls"] = [1 - x2, -y2, 1 - x1, -y1]
        self.update_links()
        self.record_edit(before, tr("Розвернути виноску"))

    def reset_callout_joint(self, link):
        before = self.edit_state()
        link.pop("joint", None)
        self.refresh_single_callout(link)
        self.record_edit(before, tr("Переприв’язати виноску"))

    def add_callout_commands(self, menu, link):
        commands = QMenu(tr("Редагувати виноску"), menu)
        menu.addMenu(commands)
        commands.addAction(tr("Стиль виноски…"), lambda: self.edit_callout_style(link))
        commands.addAction(tr("Текст виноски…"), lambda: self.edit_callout_text(link))
        commands.addAction(tr("Вигнути лінію на полотні"), lambda: self.prompt_callout_bend(link))
        for title, endpoint in (("Переприв’язати початок", "point"), ("Переприв’язати кінець", "target_point")):
            commands.addAction(tr(title), lambda checked=False, key=endpoint: self.begin_callout_rebind(link["id"], key))
        commands.addAction(tr("Пересунути стик на обводці"), lambda: self.begin_callout_rebind(link["id"], "joint"))
        commands.addAction(tr("Автоматичний стик"), lambda: self.reset_callout_joint(link)).setEnabled("joint" in link)
        commands.addAction(tr("Розвернути виноску"), lambda: self.reverse_callout(link))
        shapes = QMenu(tr("Кінець виноски"), commands)
        commands.addMenu(shapes)
        for shape, title in (("arrow", "Стрілка"), ("square", "Квадрат"), ("circle", "Коло")):
            action = shapes.addAction(tr(title))
            action.setCheckable(True)
            action.setChecked(link["tip_shape"] == shape)
            action.triggered.connect(lambda checked=False, value=shape: self.change_callout_shape(value, link))

    def precise_callout_at(self, pixel, ends_only=False):
        transform = self.view.viewportTransform()
        for link in reversed(self.model["links"]):
            if "target_point" not in link or link["id"] not in self.link_items:
                continue
            wire, ring, tip = self.link_items[link["id"]]
            label = getattr(wire, "caption", None)
            if (not ends_only and label is not None and label.isVisible()
                    and label.deviceTransform(transform).mapRect(label.boundingRect()).contains(pixel)):
                return link
            if (QLineF(QPointF(pixel), transform.map(tip.pos())).length() <= 11
                    or self.path_hit(tip.deviceTransform(transform).map(tip.path()), pixel)):
                return (link, "target_point") if ends_only else link
            start = self.cards[link["source"]].mapToScene(QPointF(*link["point"]))
            center_distance = QLineF(QPointF(pixel), transform.map(start)).length()
            if (ends_only and center_distance > 5 and not wire.path().isEmpty()
                    and QLineF(QPointF(pixel), transform.map(wire.path().pointAtPercent(0))).length() <= 8):
                return link, "joint"
            if (center_distance <= 9
                    or self.path_hit(transform.map(ring.path()), pixel)):
                return (link, "point") if ends_only else link
            if not ends_only and self.path_hit(transform.map(wire.path()), pixel):
                return link
        return None

    def prompt_callout_bend(self, link):
        self.set_mode("")
        self.select_callout(link)
        self.statusBar().showMessage(tr("Потягни за будь-яке місце на лінії виноски, щоб змінити вигин."))
        self.view.setFocus()

    def press_callout_wire(self, pixel, position):
        if not self.mode:
            hit = self.precise_callout_at(pixel, ends_only=True)
            if hit is not None and hit[1] == "joint":
                link, endpoint = hit
                self.choose_callout(True)
                self.select_callout(link)
                self.callout_rebind = link["id"], endpoint, pixel
                return True
        link = self.precise_callout_at(pixel)
        if link is None:
            return False
        wire, _, _ = self.link_items[link["id"]]
        self.select_callout(link)
        path = wire.path()
        if not self.path_hit(self.view.viewportTransform().map(path), pixel):
            return True
        start, end = path.pointAtPercent(0), path.pointAtPercent(1)
        chord = end - start
        length_squared = QPointF.dotProduct(chord, chord)
        if length_squared < 1e-8:
            return True

        def distance_squared(parameter):
            offset = path.pointAtPercent(parameter) - position
            return QPointF.dotProduct(offset, offset)

        nearest = min(range(65), key=lambda step: distance_squared(step / 64))
        low, high = max(0, (nearest - 1) / 64), min(1, (nearest + 1) / 64)
        for _ in range(16):
            first, second = (2 * low + high) / 3, (low + 2 * high) / 3
            if distance_squared(first) < distance_squared(second):
                high = second
            else:
                low = first
        t = max(.02, min(.98, (low + high) / 2))
        weights = 3 * t * (1 - t)**2, 3 * t**2 * (1 - t)
        weight_squared = sum(weight**2 for weight in weights)
        self.callout_curve_drag = {
            "link": link, "press": position, "chord": chord,
            "influence": tuple(weight / weight_squared for weight in weights),
            "controls": self.callout_controls(link), "style": link.get("style"),
            "before": None,
        }
        return True

    def refresh_single_callout(self, link):
        self.update_precise_callout(link, self.cards[link["source"]], self.cards[link["target"]],
                                    QColor(CALLOUT_COLOR))

    def move_callout_curve(self, position):
        drag = self.callout_curve_drag
        displacement = position - drag["press"]
        if displacement.manhattanLength() * self.view.transform().m11() < 2:
            if drag["before"] is not None:
                self.restore_callout_curve(drag)
            return
        if drag["before"] is None:
            drag["before"] = self.edit_state()
        chord = drag["chord"]
        normal = QPointF(-chord.y(), chord.x())
        divisor = QPointF.dotProduct(chord, chord)
        dx = QPointF.dotProduct(displacement, chord) / divisor
        dy = QPointF.dotProduct(displacement, normal) / divisor
        x1, y1, x2, y2 = drag["controls"]
        first, second = drag["influence"]
        style = CALLOUT_STYLE | (drag["style"] or {})
        link = drag["link"]
        link["style"] = dict(style, curve=True, controls=[x1 + dx * first, y1 + dy * first,
                                                        x2 + dx * second, y2 + dy * second])
        self.refresh_single_callout(link)

    def finish_callout_curve(self, position):
        self.move_callout_curve(position)
        drag, self.callout_curve_drag = self.callout_curve_drag, None
        if drag["before"] is not None:
            self.record_edit(drag["before"], tr("Змінити вигин виноски"))

    def restore_callout_curve(self, drag):
        link = drag["link"]
        if drag["style"] is None:
            link.pop("style", None)
        else:
            link["style"] = drag["style"]
        self.refresh_single_callout(link)

    def cancel_callout_curve(self):
        drag, self.callout_curve_drag = self.callout_curve_drag, None
        if drag is not None and drag["before"] is not None:
            self.restore_callout_curve(drag)

    @staticmethod
    def path_hit(path, pixel):
        if not path.boundingRect().adjusted(-7, -7, 7, 7).contains(pixel):
            return False
        stroker = QPainterPathStroker()
        stroker.setWidth(14)
        return stroker.createStroke(path).contains(pixel)

    def callout_paths(self, source, link, end):
        center = QPointF(*link["point"])
        rx, ry = self.outline_radii(link)
        style = CALLOUT_STYLE | link.get("style", {})
        rect = QRectF(center.x() - rx, center.y() - ry, 2 * rx, 2 * ry)
        ring = QPainterPath()
        angle = link["joint"] if "joint" in link else self.outline_angle(source, link, end)
        x, y = math.cos(angle), math.sin(angle)
        if style["outline"] == "rectangle":
            ring.addRect(rect)
            distance = 1 / max(abs(x) / rx, abs(y) / ry)
        else:
            ring.addEllipse(rect)
            distance = 1 / math.hypot(x / rx, y / ry)
        start = source.mapToScene(center + QPointF(x * distance, y * distance))
        path = QPainterPath(start)
        if style["curve"]:
            delta = end - start
            normal = QPointF(-delta.y(), delta.x())
            x1, y1, x2, y2 = self.callout_controls(link)
            path.cubicTo(start + delta * x1 + normal * y1, start + delta * x2 + normal * y2, end)
        else:
            path.lineTo(end)
        return source.mapToScene(ring), path

    @staticmethod
    def callout_controls(link):
        style = CALLOUT_STYLE | link.get("style", {})
        bend = style["bend"] / 100 if style["curve"] else 0
        return style.get("controls", (1 / 3, bend, 2 / 3, bend))

    def update_precise_callout(self, link, source, target, color):
        ident = link["id"]
        if ident not in self.link_items:
            wire, ring, tip = Wire(), QGraphicsPathItem(), QGraphicsPathItem()
            wire.setFlag(ITEM.ItemIsSelectable)
            tip.setFlag(ITEM.ItemIgnoresTransformations)
            for item, z in ((wire, PIN_Z - 2), (ring, PIN_Z - 1), (tip, PIN_Z)):
                item.setZValue(z)
                item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self.scene.addItem(item)
            self.link_items[ident] = wire, ring, tip
        wire, ring, tip = self.link_items[ident]
        end = target.mapToScene(QPointF(*link["target_point"]))
        ring_path, line = self.callout_paths(source, link, end)
        ring.setPath(ring_path)
        wire.setPath(line)
        style = CALLOUT_STYLE | link.get("style", {})
        wire.setPen(callout_pen(style["line_color"] or color, pattern=style["pattern"]))
        ring.setPen(callout_pen(style["start_color"] or color))
        tip.setPen(callout_pen(style["end_color"] or color))
        shape = link["tip_shape"]
        symbol = QPainterPath()
        size = style["end_size"]
        half = size / 2
        if shape == "circle":
            symbol.addEllipse(QPointF(), half, half)
        elif shape == "square":
            symbol.addRect(QRectF(-half, -half, size, size))
        else:
            symbol.moveTo(-size, -half)
            symbol.lineTo(0, 0)
            symbol.lineTo(-size, half)
        tip.setPos(end)
        tangent = end - line.pointAtPercent(.99) if not line.isEmpty() else end - source.mapToScene(QPointF(*link["point"]))
        tip.setRotation(math.degrees(math.atan2(tangent.y(), tangent.x())) if shape == "arrow" else 0)
        tip.setPath(symbol)
        tip.setBrush(QColor("#20252c") if shape != "arrow" else Qt.BrushStyle.NoBrush)
        self.update_callout_text(wire, link, end, tangent)

    def edit_callout_text(self, link):
        text, accepted = QInputDialog.getMultiLineText(self, tr("Текст виноски…"),
                                                       tr("Текст біля кінцевої позначки"), link.get("text", ""))
        if accepted and text.strip() != link.get("text", ""):
            before = self.edit_state()
            link["text"] = text.strip()
            self.refresh_single_callout(link)
            self.record_edit(before, tr("Змінити текст виноски"))

    def update_callout_text(self, wire, link, end, tangent):
        text = link.get("text", "")
        label = getattr(wire, "caption", None)
        if not text:
            if label is not None:
                label.hide()
            return
        if label is None:
            anchor = QGraphicsRectItem(wire)
            anchor.setFlag(ITEM.ItemIgnoresTransformations)
            anchor.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            label = QGraphicsTextItem(anchor)
            label.anchor = anchor
            label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            font = label.font()
            font.setPixelSize(15)
            label.setFont(font)
            label.background = QGraphicsRectItem(label)
            label.background.setFlag(ITEM.ItemStacksBehindParent)
            label.background.setPen(QPen(Qt.PenStyle.NoPen))
            label.background.setBrush(QColor("#282f38"))
            label.background.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            wire.caption = label
        if label.toPlainText() != text:
            label.setPlainText(text)
            text_format = QTextCharFormat()
            text_format.setForeground(QColor("#f4f7fa"))
            cursor = QTextCursor(label.document())
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.mergeCharFormat(text_format)
            label.setTextWidth(-1)
            if label.boundingRect().width() > 320:
                label.setTextWidth(320)
            label.background.setRect(label.boundingRect())
        gap = (CALLOUT_STYLE | link.get("style", {}))["end_size"] + 4
        x = gap if tangent.x() >= 0 else -gap - label.boundingRect().width()
        label.anchor.setPos(end)
        label.setPos(x, -label.boundingRect().height() / 2)
        label.show()

    def start_callout(self, card):
        self.set_mode("link")
        self.begin_link(card, self.view.mapToScene(self.view.viewport().mapFromGlobal(QCursor.pos())))
        self.view.setFocus()

    def begin_link(self, card, position):
        ident = card.entry["id"]
        is_lopa = ident == self.model["lopa"]
        kind = card.entry["type"]
        snapped = card.mapFromScene(self.snap_point(position)) if is_lopa else None
        point = snapped if snapped is not None and card.path().contains(snapped) else card.mapFromScene(position)
        if kind != "image":
            point = card.path().boundingRect().center()
        elif not is_lopa:
            point = attachment(card.path().boundingRect(), point)
        source = None if is_lopa else ident
        for link in self.model["links"]:
            if link.get("source") != source or "target_point" in link:
                continue
            pin = QPointF(*link["point"])
            if QLineF(card.mapToScene(pin), card.mapToScene(point)).length() * self.view.transform().m11() <= 11:
                point = pin
                break
        self.pending = {"source": source, "point": [point.x(), point.y()]}
        pen = QPen(QColor(self.model["color"]), 1.5, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self.guide.setPen(pen)
        self.update_guide(position)
        self.statusBar().showMessage(tr("Клацни фото призначення. Shift+клік — вибрати новий початок."))

    def board_click(self, card, position, new_source=False):
        if self.mode == "lopa":
            if card is not None:
                if self.model["lopa"] != card.entry["id"] and any("target_point" not in link and (
                        link.get("source") in (None, card.entry["id"]) or link["target"] == card.entry["id"]
                        ) for link in self.model["links"]):
                    QMessageBox.information(self, "LOPA", tr("Спочатку видали зв’язки поточної LOPA або вибраного фото."))
                    return
                before = self.edit_state()
                if self.model["lopa"] != card.entry["id"]:
                    self.model["lopa_locked"] = False
                self.model["lopa"] = card.entry["id"]
                self.apply_tier(card, LOPA_TIER)
                self.apply_lopa_layer()
                self.set_mode("")
                self.record_edit(before, tr("Призначити LOPA"))
            return
        if card is None:
            return
        card_id = card.entry["id"]
        is_lopa = card_id == self.model["lopa"]
        if self.pending is None or new_source or is_lopa or card_id == self.pending["source"]:
            self.begin_link(card, position)
            return

        if card.entry["type"] != "image":
            return
        link = dict(self.pending, target=card_id)
        if any(existing.get("source") == link["source"] and existing["point"] == link["point"]
               and existing["target"] == card_id for existing in self.model["links"]):
            self.statusBar().showMessage(tr("Це фото вже під’єднане до цієї точки."))
            return
        if self.makes_cycle(link):
            self.statusBar().showMessage(tr("Цей зв’язок замкнув би гілку в коло."))
            return
        before = self.edit_state()
        self.model["links"].append(dict(link, id=uuid.uuid4().hex))
        self.update_links()
        self.record_edit(before, tr("Додати зв’язок"))
        self.guide.hide()
        self.statusBar().showMessage(tr("Клацни наступне фото цієї гілки, Shift+клік — новий початок, Esc — вийти."))

    def makes_cycle(self, link):
        source = link["source"]
        if source is None:
            return False
        children = {}
        for existing in self.model["links"]:
            if "target_point" not in existing:
                children.setdefault(existing.get("source"), []).append(existing["target"])
        for card in self.cards.values():
            parent = card.parentItem()
            if isinstance(parent, Card):
                children.setdefault(parent.entry["id"], []).append(card.entry["id"])
        todo, visited = [link["target"]], set()
        while todo:
            node = todo.pop()
            if node == source:
                return True
            if node not in visited:
                visited.add(node)
                todo.extend(children.get(node, ()))
        return False

    def source_card(self, link):
        ident = link.get("source")
        return self.cards.get(self.model["lopa"] if ident is None else ident)

    def link_anchor(self, source, link, toward):
        if source.entry["type"] != "image":
            return attachment(source.path().boundingRect(), source.mapFromScene(toward))
        return QPointF(*link["point"])

    def update_guide(self, position):
        source = self.source_card(self.pending)
        if source is None:
            self.guide.hide()
            return
        local = self.link_anchor(source, self.pending, position)
        outgoing = edge_direction(source, local) if self.pending["source"] is not None else None
        self.guide.setPath(curve(source.mapToScene(local), position, outgoing))
        self.guide.show()

    def update_links(self):
        color = QColor(self.model["color"])
        live = set()
        for link in self.model["links"]:
            source, target = self.source_card(link), self.cards.get(link["target"])
            if source is None or target is None:
                continue
            ident = link["id"]
            live.add(ident)
            if "target_point" in link:
                self.update_precise_callout(link, source, target, QColor(CALLOUT_COLOR))
                continue
            from_lopa = link.get("source") is None
            if ident not in self.link_items:
                wire = Wire()
                wire.setZValue(PIN_Z - 1 if source.entry["type"] != "image" else LINK_Z)
                wire.setFlag(ITEM.ItemIsSelectable)
                self.scene.addItem(wire)
                dots = []
                for radius in (4.5 if from_lopa else 3.3, 3.3):
                    dot = QGraphicsEllipseItem(-radius, -radius, radius * 2, radius * 2)
                    dot.setFlag(ITEM.ItemIgnoresTransformations)
                    dot.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                    dot.setZValue(PIN_Z)
                    self.scene.addItem(dot)
                    dots.append(dot)
                self.link_items[ident] = (wire, *dots)
            wire, origin, tip = self.link_items[ident]
            local = self.link_anchor(source, link, target.sceneBoundingRect().center())
            start = source.mapToScene(local)
            end_local = attachment(target.path().boundingRect(), target.mapFromScene(start))
            end = target.mapToScene(end_local)
            outgoing = None if from_lopa else edge_direction(source, local)
            wire.setPath(curve(start, end, outgoing, edge_direction(target, end_local)))
            pen = QPen(color, 2.4)
            pen.setCosmetic(True)
            wire.setPen(pen)
            origin.setPos(start)
            origin.setVisible(source.entry["type"] == "image")
            origin.setBrush(QColor("#22272c") if from_lopa else color)
            origin.setPen(QPen(color, 2) if from_lopa else QPen(Qt.PenStyle.NoPen))
            tip.setPos(end)
            tip.setBrush(color)
            tip.setPen(QPen(Qt.PenStyle.NoPen))
        for ident in set(self.link_items) - live:
            for item in self.link_items.pop(ident):
                self.scene.removeItem(item)

    def color_dialog(self):
        color = QColorDialog.getColor(QColor(self.model["color"]), self, tr("Колір ліній"))
        if color.isValid() and color.name() != self.model["color"]:
            before = self.edit_state()
            self.model["color"] = color.name()
            self.update_links()
            self.record_edit(before, tr("Змінити колір ліній"))

    def delete_selection(self):
        removed = {item.entry["id"] for item in self.scene.selectedItems()
                   if isinstance(item, Card) and item.flags() & ITEM.ItemIsSelectable}
        wires = {ident for ident, (line, _, _) in self.link_items.items() if line.isSelected()}
        if not removed and not wires:
            return
        before = self.edit_state()
        after = dict(before)
        after["items"] = []
        for entry in before["items"]:
            if entry["id"] in removed:
                continue
            if entry["parent"] in removed:
                card = self.cards[entry["id"]]
                entry = dict(entry, parent=None, matrix=transform_list(card.sceneTransform()))
            after["items"].append(entry)
        assets = {entry.get("asset") for entry in after["items"]}
        deleted_assets = {entry.get("asset") for entry in before["items"] if entry["id"] in removed} - assets
        after["assets"] = {ident: asset for ident, asset in before["assets"].items() if ident not in deleted_assets}
        if before["lopa"] in removed:
            after.update(lopa=None, lopa_locked=False)
        after["links"] = [link for link in before["links"] if link["id"] not in wires and
                          link.get("source") not in removed and link.get("target") not in removed and
                          (after["lopa"] == before["lopa"] or link.get("source") is not None)]
        self.restore_edit(after)
        self.record_edit(before, tr("Видалити виділене"))

    def delete_links(self):
        selected = {ident for ident, (line, _, _) in self.link_items.items() if line.isSelected()}
        if selected:
            before = self.edit_state()
            self.model["links"] = [link for link in self.model["links"] if link["id"] not in selected]
            self.update_links()
            self.record_edit(before, tr("Видалити зв’язок"))
        else:
            self.statusBar().showMessage(tr("Вибери лінію на полотні, потім натисни Delete."), 4500)

    def add_dialog(self):
        names, _ = QFileDialog.getOpenFileNames(self, tr("Додати фото"), "",
            tr("Зображення (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.tiff *.tif);;Усі файли (*)"),
            options=QFileDialog.Option.DontUseNativeDialog)
        if names:
            self.add_images(names, self.view.mapToScene(self.view.viewport().rect().center()))

    def add_images(self, filenames, center):
        def sources():
            for filename in filenames:
                path = Path(filename)
                try:
                    yield path.name, str(path), path.read_bytes()
                except OSError:
                    continue

        return self.add_image_data(sources(), len(filenames), center)

    def paste_image(self):
        if self.loading:
            return
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        if mime is None:
            return
        if mime.hasFormat(ITEMS_MIME) and self.paste_items(mime):
            return
        center = self.paste_target()
        files = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
        if files and self.add_images(files, center):
            return
        if mime.hasImage() or any(fmt.startswith("image/") for fmt in mime.formats()):
            data = clipboard_image_bytes(mime, clipboard.image)
            if data and self.add_image_data([(tr("Фото з буфера обміну"), "", data)], 1, center):
                return
        if self.drop_mime(mime, center):
            return
        self.statusBar().showMessage(tr("У буфері обміну немає зображення."), 4000)

    def add_image_data(self, sources, total, center):
        if self.loading:
            return 0
        before = self.edit_state()
        empty = not self.cards
        scale = self.view.transform().m11()
        added = 0
        for name, source, data in sources:
            image, w, h, format_ = read_asset(data, 840)
            if image is None or image.isNull():
                continue
            ident = uuid.uuid4().hex
            self.model["assets"][ident] = {"data": data, "w": w, "h": h, "source": source, "format": format_}
            self.cache[(ident, BASE_TIER)] = QPixmap.fromImage(image)
            factor = 260 / (max(w, h) * scale)
            x = center.x() + (added % 3 - (min(total, 3) - 1) / 2) * 282 / scale
            y = center.y() + (added // 3) * 282 / scale
            x, y = self.snap_point(QPointF(x, y)).toTuple()
            item = {"id": ident, "name": name, "type": "image", "asset": ident, "parent": None,
                    "matrix": [factor, 0, 0, 0, factor, 0, x, y, 1],
                    "z": max((card.entry["z"] for card in self.cards.values()), default=0) + 1,
                    "locked": False, "opacity": 1, "clip": "",
                    "image_matrix": [1, 0, 0, 0, 1, 0, -w / 2, -h / 2, 1]}
            self.model["items"].append(item)
            self.make_card(item)
            added += 1
        if added:
            self.record_edit(before, tr("Додати фото"))
            if empty:
                self.fit_board()
        if added < total:
            self.statusBar().showMessage(tr("Додано {added} з {total} зображень.", added=added, total=total))
        return added

    def annotated_photo_image(self, card):
        asset = self.model["assets"].get(card.entry["asset"], {})
        image, _, _, _ = read_asset(asset.get("data"), None)
        transform = QTransform(*card.entry["image_matrix"]) * card.sceneTransform()
        to_pixels, valid = transform.inverted()
        if not valid or image is None or image.isNull():
            return None
        output = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(output)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        try:
            for mark in sorted(self.cards.values(), key=lambda item: item.zValue()):
                kind = mark.entry["type"]
                if kind not in ("drawing", "note") or mark.parentItem() not in (None, card):
                    continue
                if not mark.isVisible() or not mark.sceneBoundingRect().intersects(card.sceneBoundingRect()):
                    continue
                painter.setWorldTransform(mark.sceneTransform() * to_pixels)
                painter.setOpacity(mark.effectiveOpacity())
                if kind == "drawing":
                    for stroke in mark.entry["strokes"]:
                        pen = self.drawing_pen(stroke)
                        painter.setPen(pen if stroke.get("outline", True) else Qt.PenStyle.NoPen)
                        painter.setBrush(self.drawing_brush(stroke) or Qt.BrushStyle.NoBrush)
                        painter.drawPath(path_from(stroke["path"]))
                else:
                    background = QColor(mark.entry["background"] or "transparent")
                    painter.fillRect(mark.boundingRect(), background)
                    mark.note_text.document().drawContents(painter)
            painter.resetTransform()
            painter.setOpacity(1)
            self.paint_photo_callouts(painter, card, to_pixels, max(1, max(output.width(), output.height()) / 1200))
        finally:
            painter.end()
        return output

    def paint_photo_callouts(self, painter, card, to_pixels, scale):
        ident = card.entry["id"]
        for link in self.model["links"]:
            if "target_point" not in link or ident not in (link["source"], link["target"]):
                continue
            graphics = self.link_items.get(link["id"])
            if graphics is None:
                continue
            wire, outline, tip = graphics
            items = [wire]
            if link["source"] == ident:
                items.append(outline)
            for item in items:
                pen = item.pen()
                pen.setWidthF(pen.widthF() * scale)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(to_pixels.map(item.path()))
            if link["target"] == ident:
                painter.save()
                end = to_pixels.map(tip.pos())
                painter.translate(end)
                painter.scale(scale, scale)
                painter.save()
                line = wire.path()
                direction = end - to_pixels.map(line.pointAtPercent(.99))
                if link["tip_shape"] == "arrow" and not line.isEmpty():
                    painter.rotate(math.degrees(math.atan2(direction.y(), direction.x())))
                painter.setPen(tip.pen())
                painter.setBrush(tip.brush())
                painter.drawPath(tip.path())
                painter.restore()
                label = getattr(wire, "caption", None)
                if label is not None and label.isVisible():
                    gap = (CALLOUT_STYLE | link.get("style", {}))["end_size"] + 4
                    x = gap if direction.x() >= 0 else -gap - label.boundingRect().width()
                    painter.translate(x, -label.boundingRect().height() / 2)
                    painter.fillRect(label.background.rect(), label.background.brush())
                    label.document().drawContents(painter)
                painter.restore()

    def export_annotated_photo(self, card):
        name = Path(card.entry.get("name") or "ClearRef").stem
        filename, _ = QFileDialog.getSaveFileName(self, tr("Зберегти фото з розміткою як PNG…"),
                                                 f"{name}_annotated.png", "PNG (*.png)")
        if not filename:
            return
        if Path(filename).suffix.lower() != ".png":
            filename += ".png"
        image = self.annotated_photo_image(card)
        output = QSaveFile(filename)
        if (image is None or not output.open(QIODevice.OpenModeFlag.WriteOnly)
                or not image.save(output, "PNG") or not output.commit()):
            QMessageBox.warning(self, tr("Зберегти фото з розміткою як PNG…"),
                                tr("Не вдалося зберегти PNG. Перевір доступність фото й папки."))

    def preview(self, card):
        asset = self.model["assets"].get(card.entry.get("asset"), {})
        image, *_ = read_asset(asset.get("data"), None)
        if image is None or image.isNull():
            return
        box = QDialog(self)
        box.setWindowTitle(card.entry["name"] or tr("Референс"))
        area = QScrollArea(box)
        label = QLabel()
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setPixmap(QPixmap.fromImage(image))
        area.setWidget(label)
        area.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(box)
        layout.addWidget(area)
        available = self.screen().availableSize()
        box.resize(min(image.width() + 34, available.width() - 80),
                   min(image.height() + 34, available.height() - 100))
        box.exec()


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClearRef.ClearRef")
        except Exception:
            pass
    QImageReader.setAllocationLimit(0)
    app = QApplication(sys.argv)
    app.setApplicationName("ClearRef")
    app.setApplicationDisplayName("ClearRef")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent.parent / "ClearRef_app.ico")))
    app.setStyle(theme.PureRefStyle())
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.STYLESHEET)
    try:
        import file_assoc
        file_assoc.register()
    except Exception:
        pass
    window = BoardWindow()
    window.show()
    if len(sys.argv) > 1:
        window.open_path(sys.argv[1])
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        message = traceback.format_exc()
        path = Path(tempfile.gettempdir()) / "ClearRef-error.txt"
        path.write_text(message, encoding="utf-8")
        raise
