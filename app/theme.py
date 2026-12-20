"""PureRef-like look for ClearRef: colours, rounded dark menus with icons, line icons."""

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImageReader, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QProxyStyle, QStyle, QStyleFactory, QStyleOptionMenuItem


# Colours sampled from PureRef 2 (dark preset).
CANVAS = "#1d1d1d"  # PureRef default canvas, sampled from a PureRef screenshot (2026-12-15)
PANEL = "#222222"
PANEL_EDGE = "#111111"
HOVER = "#333333"
SEPARATOR = "#454545"
TEXT = "#e0e0e0"
TEXT_DIM = "#5f5f5f"
ARROW = "#9a9a9a"
ICON = "#cfcfcf"
GRID_DOT = "#444444"
GRID_LINE = "#262626"
STATUS = "#212121"

# 24x24 line icons, drawn for ClearRef. Each value is the inside of an <svg>.
ICONS = {
    "text_a": '<path d="M6 17 12 4.500 18 17M8.300 12.500h7.400"/>',
    "marker": '<path d="m14.500 4.500 5 5-8 8H7.500l-2-2v-2.500z"/><path d="m12 7 5 5M5 21h8"/>',
    "fill": '<path d="m5.500 11.500 6.500-6.500 6.500 6.500-5.500 5.500a2 2 0 0 1-2.800 0z"/><path d="M5.500 11.500h13M20 15.500c1.300 1.800 1.300 3 0 3.800s-2.800-.2-1.300-2.200"/>',
    "t_bold": '<path d="M7.500 5h5.500a3.300 3.300 0 0 1 0 6.600H7.500zM7.500 11.600h6.500a3.700 3.700 0 0 1 0 7.400H7.500z"/>',
    "t_italic": '<path d="M14.500 5h-4.500M14 19H9.500M14.800 5l-5.300 14"/>',
    "t_underline": '<path d="M7 4.500v6.500a5 5 0 0 0 10 0V4.500M5 20h14"/>',
    "link_t": '<path d="M10 14a4 4 0 0 0 5.600 0l3-3a4 4 0 0 0-5.600-5.600l-1 1M14 10a4 4 0 0 0-5.600 0l-3 3a4 4 0 0 0 5.600 5.600l1-1"/>',
    "list_bullet": '<path d="M9.500 6.500h10.500M9.500 12h10.500M9.500 17.500h10.500"/><circle cx="4.800" cy="6.500" r=".9" fill="#cfcfcf"/><circle cx="4.800" cy="12" r=".9" fill="#cfcfcf"/><circle cx="4.800" cy="17.500" r=".9" fill="#cfcfcf"/>',
    "list_num": '<path d="M10 6.500h10M10 12h10M10 17.500h10M4 5.500l1.500-1V9M3.800 14h2.700l-2.700 3h2.800"/>',
    "list_check": '<path d="m3.500 6.500 1.300 1.300L7 5M3.500 17l1.300 1.300L7 15.500M11 6.500h9M11 12h9M11 17.500h9"/>',
    "al_left": '<path d="M4 6h16M4 10h10M4 14h16M4 18h10"/>',
    "al_center": '<path d="M4 6h16M7 10h10M4 14h16M7 18h10"/>',
    "al_justify": '<path d="M4 6h16M4 10h16M4 14h16M4 18h16"/>',
    "al_right": '<path d="M4 6h16M10 10h10M4 14h16M10 18h10"/>',
    "expand": '<path d="M4.500 9.500v-5h5M19.500 9.500v-5h-5M4.500 14.500v5h5M19.500 14.500v5h-5"/>',
    "chev_down": '<path d="m6.500 9.500 5.500 5.500 5.500-5.500"/>',
    "pencil": '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/><path d="m14.5 5.5 3 3"/>',
    "tool_line": '<path d="M5 19 19 5"/>',
    "tool_circle": '<circle cx="12" cy="12" r="8"/>',
    "tool_square": '<rect x="4.5" y="4.5" width="15" height="15" rx="1.5"/>',
    "tool_cross": '<path d="M5.500 5.500 18.500 18.500M18.500 5.500 5.500 18.500"/>',
    "tool_arrow": '<path d="M5 19 19 5"/><path d="M9 5h10v10"/>',
    "tool_camera": '<path d="M4 20 12 12"/><path d="M5 5l7 7 7-7"/><rect x="9.5" y="9.5" width="5" height="5" fill="#cfcfcf"/>',
    "eraser": '<path d="M19 20H8.5l-4.2-4.2a1.5 1.5 0 0 1 0-2.1L13.700 4.300a1.500 1.500 0 0 1 2.100 0l4.200 4.200a1.500 1.500 0 0 1 0 2.100L11 19.500"/><path d="m7 11 6 6"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.500 11a6.500 6.500 0 0 0 13 0M12 17.500V21M8.500 21h7"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.3 9.2a2.8 2.8 0 1 1 3.9 2.6c-.8.4-1.2 1-1.2 1.8v.6"/><path d="M12 17.2h.01"/>',
    "hierarchy": '<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M6 16v-4h12v4"/>',
    "settings": '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    "undo": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "redo": '<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>',
    "copy": '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "paste": '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V3h6v1"/><rect x="9" y="2.5" width="6" height="3" rx="1"/>',
    "note": '<path d="M4 4h16v11l-5 5H4z"/><path d="M15 20v-5h5"/><path d="M8 9h8M8 13h5"/>',
    "draw": '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/><path d="m14.5 5.5 3 3"/>',
    "mode": '<path d="M5 3l14 7-6 2-2 6z"/>',
    "window": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M6.5 6.5h.01M9 6.5h.01"/>',
    "canvas": '<circle cx="6" cy="6" r=".6"/><circle cx="12" cy="6" r=".6"/><circle cx="18" cy="6" r=".6"/><circle cx="6" cy="12" r=".6"/><circle cx="12" cy="12" r=".6"/><circle cx="18" cy="12" r=".6"/><circle cx="6" cy="18" r=".6"/><circle cx="12" cy="18" r=".6"/><circle cx="18" cy="18" r=".6"/>',
    "images": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 16-5-5-9 9"/>',
    "save": '<path d="M5 3h11l4 4v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 1-2z"/><path d="M8 3v5h7V3"/><rect x="7" y="13" width="10" height="8" rx="1"/>',
    "open": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "new": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 8v8M8 12h8"/>',
    "close": '<path d="M6 6l12 12M18 6 6 18"/>',
    "export": '<path d="M12 15V3M7 8l5-5 5 5"/><path d="M5 14v5a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-5"/>',
    "import": '<path d="M12 3v12M7 10l5 5 5-5"/><path d="M5 14v5a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-5"/>',
    "recent": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4M11 8v6M8 11h6"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4M8 11h6"/>',
    "fit": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "focus": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/><rect x="9" y="9" width="6" height="6" rx="1"/>',
    "grid": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18M15 3v18M3 9h18M3 15h18"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "grayscale": '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="#cfcfcf"/>',
    "front": '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5" stroke-opacity=".45"/>',
    "back": '<path d="m3 8 9 5 9-5" stroke-opacity=".45"/><path d="m12 11 9 5-9 5-9-5z"/>',
    "reset": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "rotate": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "scale": '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    "flip_h": '<path d="M12 3v18"/><path d="M8 7 3 12l5 5z"/><path d="m16 7 5 5-5 5z"/>',
    "flip_v": '<path d="M3 12h18"/><path d="M7 8l5-5 5 5z"/><path d="m7 16 5 5 5-5z"/>',
    "align": '<path d="M4 3v18"/><rect x="7" y="6" width="12" height="4" rx="1"/><rect x="7" y="14" width="7" height="4" rx="1"/>',
    "arrange": '<rect x="3" y="3" width="8" height="10" rx="1"/><rect x="13" y="3" width="8" height="6" rx="1"/><rect x="13" y="11" width="8" height="10" rx="1"/><rect x="3" y="15" width="8" height="6" rx="1"/>',
    "normalize": '<rect x="3" y="6" width="5" height="12" rx="1"/><rect x="10" y="6" width="5" height="12" rx="1"/><rect x="17" y="6" width="4" height="12" rx="1"/>',
    "stack": '<rect x="7" y="7" width="13" height="13" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/>',
    "ruler": '<path d="M3 17 17 3l4 4L7 21z"/><path d="m7 13 2 2M10 10l2 2M13 7l2 2"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "callout": '<path d="M4 5h16v10H10l-5 4v-4H4z"/>',
    "target": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    "palette": '<path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.7-.8 1.7-1.6 0-1-.8-1.4-.8-2.3 0-.9.7-1.6 1.6-1.6H17a4 4 0 0 0 4-4c0-4.7-4-8.5-9-8.5z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10" cy="7" r="1"/><circle cx="15" cy="7.5" r="1"/>',
    "pin_off": '<path d="M9 3h6l-1 6 3 3v2H7v-2l3-3z"/><path d="M12 14v7"/><path d="M3.500 3.500l17 17"/>',
    "pin": '<path d="M9 3h6l-1 6 3 3v2H7v-2l3-3z"/><path d="M12 14v7"/>',
    "opacity": '<path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z"/>',
    "minimize": '<path d="M5 12h14"/>',
    "maximize": '<rect x="5" y="5" width="14" height="14" rx="1"/>',
    "language": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9s-1.3 6.3-3.8 9c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/>',
    "font": '<path d="M4 20 10 4h1l6 16M6.5 14h8"/><path d="M17 9h4M19 7v4"/>',
    "restart": '<path d="M20 12a8 8 0 1 1-2.3-5.7L20 9"/><path d="M20 4v5h-5"/>',
    "delete": '<path d="M4 7h16M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "select": '<rect x="3" y="3" width="18" height="18" rx="2" stroke-dasharray="3 3"/>',
    "escape": '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/>',
    "camera": '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    "crop": '<path d="M6 2v14a2 2 0 0 0 2 2h14"/><path d="M18 22V8a2 2 0 0 0-2-2H2"/>',
    "next": '<path d="m9 6 6 6-6 6"/>',
    "previous": '<path d="m15 6-6 6 6 6"/>',
    "picker": '<path d="M3.500 20.500 4 18l9-9 3 3-9 9z"/><path d="m11.500 7.500 5 5M14 10l3.200-3.200a2.100 2.100 0 0 0-3-3L11 7"/>',
    "autosave": '<path d="M5 3h11l4 4v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 1-2z"/><path d="M12 10v4l2 1"/><circle cx="12" cy="13" r="4"/>',
}

_cache = {}


def icon(name, color=ICON):
    key = (name, color)
    if key in _cache:
        return _cache[key]
    body = ICONS.get(name)
    result = QIcon()
    if body is not None:
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
               f'stroke="{color}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
               f'{body.replace("#cfcfcf", color)}</svg>')
        data = QByteArray(svg.encode("utf-8"))
        for size in (16, 20, 24, 32, 48):
            for ratio in (1, 2):
                buffer = QBuffer(data)
                buffer.open(QIODevice.OpenModeFlag.ReadOnly)
                reader = QImageReader(buffer, QByteArray(b"svg"))
                reader.setScaledSize(QSize(size * ratio, size * ratio))
                image = reader.read()
                if image.isNull():
                    continue
                pixmap = QPixmap.fromImage(image)
                pixmap.setDevicePixelRatio(ratio)
                result.addPixmap(pixmap)
    _cache[key] = result
    return result


def picker_cursor():
    """Eyedropper cursor: white pipette with a dark outline, hot spot on its tip (bottom-left)."""
    from PySide6.QtGui import QCursor
    body = ICONS["picker"]
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke-linecap="round" '
           f'stroke-linejoin="round"><g stroke="#000000" stroke-width="3.400" stroke-opacity=".75">{body}</g>'
           f'<g stroke="#ffffff" stroke-width="1.600">{body}</g></svg>')
    data = QByteArray(svg.encode("utf-8"))  # keep a reference: QBuffer does not own it
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer, QByteArray(b"svg"))
    reader.setScaledSize(QSize(48, 48))
    image = reader.read()
    if image.isNull():
        return QCursor(Qt.CursorShape.CrossCursor)
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(2)
    return QCursor(pixmap, 3, 21)


def palette():
    colors = {"Window": PANEL, "WindowText": TEXT, "Base": CANVAS, "AlternateBase": "#2a2a2a",
              "Text": TEXT, "Button": "#2b2b2b", "ButtonText": TEXT, "Highlight": "#3f6f62",
              "HighlightedText": "#ffffff", "ToolTipBase": PANEL, "ToolTipText": TEXT,
              "PlaceholderText": TEXT_DIM, "Link": "#7fc8ff"}
    result = QPalette()
    for key, color in colors.items():
        result.setColor(getattr(QPalette.ColorRole, key), QColor(color))
    for role in ("WindowText", "Text", "ButtonText"):
        result.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor(TEXT_DIM))
    return result


STYLESHEET = f"""
QToolTip {{ background:{PANEL}; color:{TEXT}; border:1px solid {PANEL_EDGE}; padding:4px 6px; }}
QDialog, QMessageBox, QInputDialog, QFileDialog {{ background:{PANEL}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit, QTextBrowser, QTreeWidget, QListView, QTreeView {{
    background:{CANVAS}; color:{TEXT}; border:1px solid #2e2e2e; border-radius:4px; padding:3px 5px;
    selection-background-color:#3f6f62; }}
QPushButton {{ background:#2b2b2b; color:{TEXT}; border:1px solid #333; border-radius:4px; padding:5px 14px; }}
QPushButton:hover {{ background:{HOVER}; }}
QPushButton:pressed {{ background:#1c1c1c; }}
QPushButton:disabled {{ color:{TEXT_DIM}; }}
QHeaderView::section {{ background:{PANEL}; color:{TEXT}; border:0; border-bottom:1px solid #2e2e2e; padding:4px; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background:transparent; border:0; width:10px; height:10px; }}
QScrollBar::handle {{ background:#3a3a3a; border-radius:4px; min-height:24px; min-width:24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QStatusBar {{ background:{STATUS}; color:#9a9a9a; }}
QStatusBar::item {{ border:0; }}
"""


class PureRefStyle(QProxyStyle):
    """Fusion with PureRef-like popup menus: rounded dark panel, icons, dimmed shortcuts."""

    ITEM_HEIGHT = 28
    SEPARATOR_HEIGHT = 15
    PAD = 12
    ICON_SIZE = 16
    GAP = 10

    def __init__(self):
        super().__init__(QStyleFactory.create("Fusion"))

    def polish(self, target):
        if isinstance(target, QMenu):
            target.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            target.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            target.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        return super().polish(target)

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in (QStyle.PixelMetric.PM_MenuHMargin, QStyle.PixelMetric.PM_MenuVMargin):
            return 6
        if metric == QStyle.PixelMetric.PM_MenuPanelWidth:
            return 1
        if metric == QStyle.PixelMetric.PM_SmallIconSize and isinstance(widget, QMenu):
            return self.ICON_SIZE
        if metric == QStyle.PixelMetric.PM_SubMenuOverlap:
            return 2
        return super().pixelMetric(metric, option, widget)

    def styleHint(self, hint, option=None, widget=None, data=None):
        if hint == QStyle.StyleHint.SH_Menu_SubMenuPopupDelay:
            return 120
        if hint == QStyle.StyleHint.SH_MenuBar_AltKeyNavigation:
            return 0
        return super().styleHint(hint, option, widget, data)

    def sizeFromContents(self, kind, option, size, widget=None):
        if kind == QStyle.ContentsType.CT_MenuItem and isinstance(option, QStyleOptionMenuItem):
            if option.menuItemType == QStyleOptionMenuItem.MenuItemType.Separator:
                return QSize(size.width(), self.SEPARATOR_HEIGHT)
            label, _, shortcut = option.text.partition("\t")
            metrics = option.fontMetrics
            width = (self.PAD + self.ICON_SIZE + self.GAP + metrics.horizontalAdvance(label.replace("&", ""))
                     + 36 + (metrics.horizontalAdvance(shortcut) if shortcut else 0) + 22)
            return QSize(max(width, 190), self.ITEM_HEIGHT)
        return super().sizeFromContents(kind, option, size, widget)

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PrimitiveElement.PE_PanelMenu:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(PANEL_EDGE), 1))
            painter.setBrush(QColor(PANEL))
            painter.drawRoundedRect(QRectF(option.rect).adjusted(.5, .5, -.5, -.5), 7, 7)
            painter.restore()
            return
        if element == QStyle.PrimitiveElement.PE_FrameMenu:
            return
        super().drawPrimitive(element, option, painter, widget)

    def drawControl(self, element, option, painter, widget=None):
        if element == QStyle.ControlElement.CE_MenuEmptyArea:
            return
        if element != QStyle.ControlElement.CE_MenuItem or not isinstance(option, QStyleOptionMenuItem):
            return super().drawControl(element, option, painter, widget)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.menuItemType == QStyleOptionMenuItem.MenuItemType.Separator:
            painter.setPen(QPen(QColor(SEPARATOR), 1))
            y = rect.center().y() + .5
            painter.drawLine(QRectF(rect).adjusted(8, 0, -8, 0).left(), y, rect.right() - 8, y)
            painter.restore()
            return
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        selected = bool(option.state & QStyle.StateFlag.State_Selected) and enabled
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(HOVER))
            painter.drawRoundedRect(QRectF(rect).adjusted(4, 1, -4, -1), 4, 4)
        x = rect.left() + self.PAD
        icon_rect = QRectF(x, rect.center().y() - self.ICON_SIZE / 2 + .5, self.ICON_SIZE, self.ICON_SIZE)
        checked = option.checkType != QStyleOptionMenuItem.CheckType.NotCheckable and option.checked
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#3a3a3a"))
            painter.drawRoundedRect(icon_rect.adjusted(-3, -3, 3, 3), 4, 4)
        if not option.icon.isNull():
            mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
            pixmap = option.icon.pixmap(QSize(self.ICON_SIZE, self.ICON_SIZE), painter.device().devicePixelRatioF(), mode)
            if not enabled:
                painter.setOpacity(.4)
            painter.drawPixmap(icon_rect.toRect(), pixmap)
            painter.setOpacity(1)
        elif checked:
            pen = QPen(QColor(TEXT), 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(icon_rect.left() + 3, icon_rect.center().y())
            path.lineTo(icon_rect.left() + 6.5, icon_rect.bottom() - 4)
            path.lineTo(icon_rect.right() - 2.5, icon_rect.top() + 4)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        label, _, shortcut = option.text.partition("\t")
        text_left = x + self.ICON_SIZE + self.GAP
        painter.setFont(option.font)
        painter.setPen(QColor(TEXT if enabled else TEXT_DIM))
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextShowMnemonic | Qt.TextFlag.TextHideMnemonic
        painter.drawText(QRectF(text_left, rect.top(), rect.right() - text_left, rect.height()),
                         int(flags | Qt.AlignmentFlag.AlignLeft), label)
        right = rect.right() - 14
        if option.menuItemType == QStyleOptionMenuItem.MenuItemType.SubMenu:
            pen = QPen(QColor(ARROW if enabled else TEXT_DIM), 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            cy = rect.center().y() + .5
            path = QPainterPath()
            path.moveTo(right - 3, cy - 4)
            path.lineTo(right + 1, cy)
            path.lineTo(right - 3, cy + 4)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            right -= 14
        if shortcut:
            painter.setPen(QColor(TEXT_DIM))
            painter.drawText(QRectF(text_left, rect.top(), right - text_left, rect.height()),
                             int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), shortcut)
        painter.restore()
