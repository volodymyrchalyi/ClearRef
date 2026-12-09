"""Copy and paste any board objects (photos, notes, drawings) inside ClearRef.

Ctrl+C puts the selection on the clipboard in a ClearRef format (and, for a single photo, also as a
normal image for other programs). Ctrl+V puts the copy back centred under the mouse pointer.
Mixed into BoardWindow, so `self` is the board window.
"""

import base64
import json
import uuid
from copy import deepcopy

from PySide6.QtCore import QMimeData, QPointF, QRectF
from PySide6.QtGui import QCursor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication

from i18n import tr


MIME = "application/x-clearref-items"
KINDS = ("image", "note", "drawing")
MAX_CLIPBOARD_BYTES = 400 * 1024 * 1024


class ClipboardItems:
    def paste_target(self):
        """Scene point where pasted objects should land: menu click, else mouse pointer, else view centre."""
        if getattr(self, "menu_anchor", None) is not None:
            return self.menu_anchor
        viewport = self.view.viewport()
        position = viewport.mapFromGlobal(QCursor.pos())
        if self.isActiveWindow() and viewport.rect().contains(position):
            return self.view.mapToScene(position)
        return self.view.mapToScene(viewport.rect().center())

    # ------------------------------------------------------------------ copy
    def with_annotations(self, cards):
        """Selected cards plus the notes and drawings attached to the selected photos."""
        from board import Card
        result, seen = [], set()

        def add(card):
            if card.entry["id"] not in seen:
                seen.add(card.entry["id"])
                result.append(card)

        for card in cards:
            add(card)
        for card in list(result):
            pending = list(card.childItems())
            while pending:
                child = pending.pop()
                if isinstance(child, Card) and child.entry["type"] in ("note", "drawing"):
                    add(child)
                    pending.extend(child.childItems())
        return result

    def copy_items(self):
        if self.loading:
            return
        cards = self.with_annotations(self.selected_cards(KINDS))
        if not cards:
            self.statusBar().showMessage(tr("Нічого не виділено для копіювання."), 4000)
            return
        chosen = {card.entry["id"]: card for card in cards}
        order = {card.entry["id"]: number for number, card in enumerate(sorted(cards, key=lambda c: c.entry["z"]))}
        items, assets, bounds = [], {}, QRectF()
        for card in cards:
            entry = deepcopy(card.entry)
            parent = card.parentItem()
            if parent is not None and getattr(parent, "entry", None) and parent.entry["id"] in chosen:
                inverse, ok = parent.sceneTransform().inverted()
                matrix = card.sceneTransform() * inverse if ok else card.sceneTransform()
                entry["parent"] = parent.entry["id"]
            else:
                matrix = card.sceneTransform()
                entry["parent"] = None
                bounds = bounds.united(card.sceneBoundingRect())
            entry["matrix"] = [matrix.m11(), matrix.m12(), matrix.m13(), matrix.m21(), matrix.m22(),
                               matrix.m23(), matrix.m31(), matrix.m32(), matrix.m33()]
            entry["z"] = order[entry["id"]]
            items.append(entry)
            if entry["type"] == "image":
                asset = self.model["assets"].get(entry["asset"])
                if asset is not None and entry["asset"] not in assets:
                    data = asset.get("data")
                    assets[entry["asset"]] = {key: value for key, value in asset.items() if key != "data"}
                    assets[entry["asset"]]["data"] = base64.b64encode(data).decode("ascii") if data else ""
        center = bounds.center() if not bounds.isNull() else QPointF()
        payload = json.dumps({"version": 1, "center": [center.x(), center.y()], "items": items,
                              "assets": assets}, ensure_ascii=False)
        mime = QMimeData()
        if len(payload) <= MAX_CLIPBOARD_BYTES:
            mime.setData(MIME, payload.encode("utf-8"))
        bitmap = self.clipboard_bitmap(cards)
        if bitmap is not None:
            from PySide6.QtCore import QBuffer, QIODevice
            png = QBuffer()
            png.open(QIODevice.OpenModeFlag.WriteOnly)
            if bitmap.save(png, "PNG"):
                mime.setData("image/png", png.data())
            mime.setImageData(bitmap)
        if not mime.formats():
            self.statusBar().showMessage(tr("Виділене завелике для копіювання."), 5000)
            return
        QApplication.clipboard().setMimeData(mime)
        self.statusBar().showMessage(tr("Скопійовано об’єктів: {count}", count=len(cards)), 3000)

    def clipboard_bitmap(self, cards):
        """Real picture for other programs (Photoshop etc.): one photo as its full-size original,
        anything else as a rendering of the selection."""
        from board import read_asset
        photos = [card for card in cards if card.entry["type"] == "image"]
        if len(photos) == 1:
            asset = self.model["assets"].get(photos[0].entry["asset"], {})
            image, *_ = read_asset(asset.get("data"), None)
            if image is not None and not image.isNull():
                return image.convertToFormat(QImage.Format.Format_ARGB32)
        top = [card for card in cards if card.parentItem() is None]
        bounds = QRectF()
        for card in top:
            bounds = bounds.united(card.sceneBoundingRect())
        if bounds.isEmpty():
            return None
        scale = min(1.0, 8000 / max(bounds.width(), bounds.height()))
        image = QImage(max(1, int(bounds.width() * scale)), max(1, int(bounds.height() * scale)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        hidden = [card for card in self.cards.values()
                  if card not in cards and card.isVisible() and card.parentItem() is None]
        selection = self.scene.selectedItems()
        guide_visible = self.guide.isVisible()
        for card in hidden:
            card.hide()
        self.scene.clearSelection()
        self.guide.hide()
        painter = QPainter(image)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.scene.render(painter, QRectF(image.rect()), bounds)
        painter.end()
        for card in hidden:
            card.show()
        self.guide.setVisible(guide_visible)
        for item in selection:
            item.setSelected(True)
        return image

    # ------------------------------------------------------------------ paste
    def paste_items(self, mime):
        try:
            payload = json.loads(bytes(mime.data(MIME)).decode("utf-8"))
            entries = payload["items"]
            incoming = payload.get("assets", {})
            center = QPointF(*payload["center"])
        except (ValueError, KeyError, TypeError):
            return False
        if not entries:
            return False
        target = self.snap_point(self.paste_target())
        delta = target - center
        before = self.edit_state()
        new_ids = {entry["id"]: uuid.uuid4().hex for entry in entries}
        top = max((card.entry["z"] for card in self.cards.values()), default=0)
        created = []
        for entry in sorted(entries, key=lambda item: item["z"]):
            copy = deepcopy(entry)
            copy["id"] = new_ids[entry["id"]]
            parent = entry.get("parent")
            copy["parent"] = new_ids.get(parent) if parent else None
            matrix = list(copy["matrix"])
            if copy["parent"] is None:
                matrix[6] += delta.x()
                matrix[7] += delta.y()
            copy["matrix"] = matrix
            top += 1
            copy["z"] = top
            copy["locked"] = False
            if copy["type"] == "image":
                ident = copy["asset"]
                if ident not in self.model["assets"]:
                    info = dict(incoming.get(ident, {}))
                    encoded = info.pop("data", "")
                    info["data"] = base64.b64decode(encoded) if encoded else None
                    if not info["data"]:
                        continue
                    self.model["assets"][ident] = info
            self.model["items"].append(copy)
            self.make_card(copy)
            created.append(copy)
        if not created:
            return False
        self.attach_parents(created)
        self.apply_lopa_layer()
        self.update_links()
        self.scene.clearSelection()
        for copy in created:
            if copy["parent"] is None:
                self.cards[copy["id"]].setSelected(True)
        self.record_edit(before, tr("Вставити"))
        self.statusBar().showMessage(tr("Вставлено об’єктів: {count}", count=len(created)), 3000)
        return True
