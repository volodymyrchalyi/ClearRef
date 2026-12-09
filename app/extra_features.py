"""PureRef features for ClearRef: click-through window, image cropping and images from the web.

Mixed into BoardWindow, so `self` is the board window.
"""

import base64
import html
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QMenu, QSystemTrayIcon

from i18n import tr
import theme


HOTKEY_ID = 0xC1EA
MAX_DOWNLOAD = 150 * 1024 * 1024
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif", ".jfif")


# ---------------------------------------------------------------- global hotkey (Windows)
class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        try:
            if os.name == "nt" and bytes(event_type) == b"windows_generic_MSG":
                import ctypes.wintypes
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:  # WM_HOTKEY
                    self.callback()
                    return True, 0
        except Exception:
            pass
        return False, 0


def register_hotkey():
    """Ctrl+T, system-wide, while the window ignores the mouse."""
    if os.name != "nt":
        return False
    import ctypes
    MOD_CONTROL, MOD_NOREPEAT = 0x0002, 0x4000
    return bool(ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_NOREPEAT, ord("T")))


def unregister_hotkey():
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)


# ---------------------------------------------------------------- downloads
class DownloadJob(QThread):
    done = Signal(object, object)

    def __init__(self, urls, center, parent=None):
        super().__init__(parent)
        self.urls, self.center = urls, center

    def run(self):
        results = []
        for url in self.urls:
            try:
                results.append(fetch_image(url))
            except Exception:
                continue
        self.done.emit(results, self.center)


def fetch_image(url):
    if url.startswith("data:"):
        header, _, payload = url.partition(",")
        data = base64.b64decode(payload) if ";base64" in header else urllib.parse.unquote_to_bytes(payload)
        return tr("Зображення з браузера"), "", data
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 ClearRef", "Accept": "image/*,*/*;q=0.8"})
    with urllib.request.urlopen(request, timeout=25) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("too large")
    name = Path(urllib.parse.urlparse(url).path).name or tr("Зображення з браузера")
    return urllib.parse.unquote(name), url, data


def image_sources_from_html(text):
    sources = []
    for match in re.finditer(r"<img[^>]+?src\s*=\s*([\"'])(.*?)\1", text or "", re.IGNORECASE | re.DOTALL):
        source = html.unescape(match.group(2)).strip()
        if source.startswith(("http://", "https://", "data:image/")) and source not in sources:
            sources.append(source)
    return sources


def remote_urls(mime):
    urls = [url.toString() for url in mime.urls() if url.scheme() in ("http", "https")]
    if not urls and mime.hasHtml():
        urls = image_sources_from_html(mime.html())
    if not urls and mime.hasText():
        text = mime.text().strip()
        if re.fullmatch(r"https?://\S+", text) or text.startswith("data:image/"):
            urls = [text]
    return urls


class ExtraFeatures:
    # ============================================================ click-through window
    def setup_extra_features(self):
        self.passthrough = False
        self.menu_anchor = None
        self.hotkey_filter = HotkeyFilter(self.disable_passthrough_from_outside)
        QApplication.instance().installNativeEventFilter(self.hotkey_filter)
        self.tray = None
        self.crop_drag = None
        self.crop_preview = None
        self.downloads = []

    def set_passthrough(self, enabled):
        enabled = bool(enabled)
        if enabled == self.passthrough:
            return
        self.passthrough = enabled
        geometry = self.saveGeometry()
        state = self.windowState()
        opacity = self.windowOpacity()
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, enabled)
        self.restoreGeometry(geometry)
        self.setWindowState(state)
        self.setWindowOpacity(opacity)
        self.show()
        self.passthrough_action.setChecked(enabled)
        if enabled:
            hotkey = register_hotkey()
            self.show_tray()
            message = (tr("Режим «крізь вікно» увімкнено. Ctrl+T або значок у треї вимикає його.") if hotkey
                       else tr("Режим «крізь вікно» увімкнено. Вимкнути можна через значок у треї."))
            self.statusBar().showMessage(message, 8000)
            if self.tray is not None:
                self.tray.showMessage("ClearRef", message, QSystemTrayIcon.MessageIcon.Information, 3500)
        else:
            unregister_hotkey()
            self.hide_tray()
            self.statusBar().showMessage(tr("Режим «крізь вікно» вимкнено."), 4000)

    def disable_passthrough_from_outside(self):
        if self.passthrough:
            self.set_passthrough(False)
            self.raise_()
            self.activateWindow()

    def show_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(QApplication.instance().windowIcon(), self)
            self.tray.setToolTip("ClearRef")
            menu = QMenu(self)
            menu.addAction(theme.icon("mode"), tr("Вимкнути «крізь вікно»"), self.disable_passthrough_from_outside)
            menu.addSeparator()
            menu.addAction(theme.icon("close"), tr("Закрити"), self.close)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                                        and self.disable_passthrough_from_outside())
        self.tray.show()

    def hide_tray(self):
        if self.tray is not None:
            self.tray.hide()

    # ============================================================ cropping
    def default_shape(self, entry):
        from board import path_from
        from PySide6.QtGui import QTransform
        asset = self.model["assets"].get(entry["asset"], {})
        w, h = asset.get("w") or 600, asset.get("h") or 360
        shape = QPainterPath()
        shape.addRect(QTransform(*entry["image_matrix"]).mapRect(QRectF(0, 0, w, h)))
        return shape

    def card_shape(self, entry):
        from board import path_from
        shape = path_from(entry.get("clip"))
        return self.default_shape(entry) if shape.isEmpty() else shape

    def apply_clip(self, card):
        if card.entry["type"] != "image":
            return
        shape = self.card_shape(card.entry)
        if shape == card.path():
            return
        card.prepareGeometryChange()
        card.setPath(shape)
        for child in card.childItems():
            if isinstance(child, QGraphicsPathItem) and child.data(0) == "clip":
                child.setPath(shape)
        self.update_links()

    def start_crop(self):
        photos = self.selected_cards(("image",))
        if len(photos) != 1:
            self.statusBar().showMessage(tr("Вибери одне фото, щоб обрізати."), 4000)
            return
        self.set_mode("crop")
        self.crop_target = photos[0]
        self.statusBar().showMessage(tr("Обведи рамкою частину фото, яку треба залишити. Esc скасовує."))

    def crop_press(self, position):
        card = getattr(self, "crop_target", None)
        if card is None or card.entry["id"] not in self.cards:
            self.set_mode("")
            return
        self.crop_drag = position
        self.crop_preview = QGraphicsRectItem()
        pen = QPen(QColor("#ffffff"), 1.5, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        self.crop_preview.setPen(pen)
        self.crop_preview.setBrush(QColor(255, 255, 255, 28))
        self.crop_preview.setZValue(2_000_000_001)
        self.scene.addItem(self.crop_preview)

    def crop_move(self, position):
        if self.crop_drag is not None and self.crop_preview is not None:
            self.crop_preview.setRect(QRectF(self.crop_drag, position).normalized())

    def crop_release(self, position):
        start, self.crop_drag = self.crop_drag, None
        if self.crop_preview is not None:
            self.scene.removeItem(self.crop_preview)
            self.crop_preview = None
        card = getattr(self, "crop_target", None)
        if start is None or card is None:
            return
        first, second = card.mapFromScene(start), card.mapFromScene(position)
        local = QRectF(first, second).normalized().intersected(card.path().boundingRect())
        if local.width() < 4 or local.height() < 4:
            self.statusBar().showMessage(tr("Рамка замала. Спробуй ще раз або натисни Esc."), 4000)
            return
        from board import encode_path
        shape = QPainterPath()
        shape.addRect(local)
        before = self.edit_state()
        card.entry["clip"] = encode_path(shape)
        self.apply_clip(card)
        self.record_edit(before, tr("Обрізати фото"))
        self.set_mode("")
        self.scene.clearSelection()
        card.setSelected(True)

    def reset_crop(self):
        photos = [card for card in self.selected_cards(("image",)) if card.entry.get("clip")]
        if not photos:
            return
        before = self.edit_state()
        for card in photos:
            card.entry["clip"] = ""
            self.apply_clip(card)
        self.record_edit(before, tr("Скинути обрізання"))

    # ============================================================ images from the web
    def accepts_mime(self, mime):
        return mime.hasUrls() or mime.hasImage() or mime.hasHtml() or mime.hasText()

    def drop_mime(self, mime, center):
        """Handle images that are not local files: browser drags and clipboard content."""
        if mime.hasImage():
            image = mime.imageData()
            if image is not None and not image.isNull():
                from PySide6.QtCore import QBuffer, QIODevice
                buffer = QBuffer()
                buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                if image.save(buffer, "PNG"):
                    urls = remote_urls(mime)
                    name = Path(urllib.parse.urlparse(urls[0]).path).name if urls else ""
                    if self.add_image_data([(name or tr("Зображення з браузера"), urls[0] if urls else "",
                                             bytes(buffer.data()))], 1, center):
                        return True
        urls = remote_urls(mime)
        if urls:
            self.download_images(urls, center)
            return True
        return False

    def download_images(self, urls, center):
        self.statusBar().showMessage(tr("Завантажую зображення: {count}…", count=len(urls)))
        job = DownloadJob(urls[:30], center, self)
        job.done.connect(self.finish_download)
        job.finished.connect(lambda: self.downloads.remove(job) if job in self.downloads else None)
        job.finished.connect(job.deleteLater)
        self.downloads.append(job)
        job.start()

    def finish_download(self, results, center):
        if not results:
            self.statusBar().showMessage(tr("Не вдалося завантажити зображення."), 6000)
            return
        added = self.add_image_data(results, len(results), center)
        if added:
            self.statusBar().showMessage(tr("Додано зображень з інтернету: {count}", count=added), 5000)
        else:
            self.statusBar().showMessage(tr("За посиланням немає зображення."), 6000)
