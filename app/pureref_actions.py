"""PureRef-style image commands for the ClearRef board window.

Normalize, arrange, layer order, reset transform, grayscale, lock, export, new board,
next/previous image and help. Mixed into BoardWindow, so `self` is the board window.
"""

import math
import random
import re
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem, QDialog, QFileDialog, QTextBrowser, QVBoxLayout, QDialogButtonBox

from i18n import tr


FORMAT_EXTENSIONS = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png", "webp": ".webp", "gif": ".gif",
                     "bmp": ".bmp", "tiff": ".tif", "tif": ".tif"}


class PureRefActions:
    # ---------- helpers ----------
    def card_class(self):
        from board import Card
        return Card

    def selected_cards(self, kinds=("image", "note", "drawing")):
        card_type = self.card_class()
        return [item for item in self.scene.selectedItems()
                if isinstance(item, card_type) and item.entry["type"] in kinds]

    def arrangeable_photos(self):
        photos = self.selected_photos()
        if not photos:
            photos = [card for card in self.cards.values() if card.entry["type"] == "image"
                      and card.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable]
        return [card for card in photos if card.entry["id"] != self.model.get("lopa")]

    def photo_rect(self, card):
        return card.mapToScene(card.path()).boundingRect()

    @staticmethod
    def scene_scale(card):
        transform = card.sceneTransform()
        return math.sqrt(abs(transform.determinant())) or 1.0

    def scale_card_about_center(self, card, factor):
        self.apply_photo_transform({card: card.sceneTransform()}, self.photo_rect(card).center(),
                                   QTransform.fromScale(factor, factor))

    # ---------- normalize ----------
    def normalize_photos(self, kind):
        cards = [card for card in self.selected_photos() if card.entry["id"] != self.model.get("lopa")]
        if len(cards) < 2:
            self.statusBar().showMessage(tr("Вибери щонайменше два фото."), 4000)
            return
        measure = {
            "height": lambda card: self.photo_rect(card).height(),
            "width": lambda card: self.photo_rect(card).width(),
            "size": lambda card: math.sqrt(self.photo_rect(card).width() * self.photo_rect(card).height()),
            "scale": self.scene_scale,
        }[kind]
        target = sum(measure(card) for card in cards) / len(cards)
        before = self.edit_state()
        for card in sorted(cards, key=self.card_depth):
            value = measure(card)
            if value > 0:
                self.scale_card_about_center(card, target / value)
        self.record_edit(before, tr("Нормалізувати фото"))

    # ---------- arrange ----------
    def arrange_photos(self, order):
        cards = self.arrangeable_photos()
        if len(cards) < 2:
            self.statusBar().showMessage(tr("Немає що розкладати: вибери кілька фото."), 4000)
            return
        rects = {card: self.photo_rect(card) for card in cards}
        start = QRectF()
        for rect in rects.values():
            start = start.united(rect)
        if order == "name":
            cards.sort(key=lambda card: natural_key(card.entry.get("name") or ""))
        elif order == "added":
            index = {entry["id"]: number for number, entry in enumerate(self.model["items"])}
            cards.sort(key=lambda card: index.get(card.entry["id"], 0))
        elif order == "random":
            random.shuffle(cards)
        else:
            cards.sort(key=lambda card: -rects[card].height())
        heights = [rects[card].height() for card in cards]
        gap = max(2.0, sum(heights) / len(heights) * .03)
        area = sum(rects[card].width() * rects[card].height() for card in cards)
        row_limit = max(max(rects[card].width() for card in cards), math.sqrt(area) * 1.25)
        positions, x, y, row_height = {}, start.left(), start.top(), 0.0
        for card in cards:
            rect = rects[card]
            if x > start.left() and x + rect.width() > start.left() + row_limit:
                x, y, row_height = start.left(), y + row_height + gap, 0.0
            offset = QPointF(x, y) - rect.topLeft()
            positions[card] = card.mapToScene(QPointF()) + offset
            x += rect.width() + gap
            row_height = max(row_height, rect.height())
        before = self.edit_state()
        self.place_cards(positions)
        self.record_edit(before, tr("Розкласти фото"))

    def stack_photos(self):
        cards = self.arrangeable_photos()
        if len(cards) < 2:
            return
        rects = {card: self.photo_rect(card) for card in cards}
        anchor = min((rect.topLeft() for rect in rects.values()), key=lambda point: (point.y(), point.x()))
        step = sum(rect.height() for rect in rects.values()) / len(rects) * .04
        positions = {}
        for number, card in enumerate(cards):
            offset = anchor + QPointF(step * number, step * number) - rects[card].topLeft()
            positions[card] = card.mapToScene(QPointF()) + offset
        before = self.edit_state()
        self.place_cards(positions)
        self.record_edit(before, tr("Скласти стосом"))

    # ---------- layer order ----------
    def change_layer(self, front):
        cards = self.selected_cards()
        if not cards:
            return
        before = self.edit_state()
        if front:
            # A drawing or note pinned to a photo can only rise within that photo. To bring it above
            # every picture, unpin it from the photo and keep it exactly where it is on screen.
            for card in cards:
                if card.parentItem() is not None and card.entry["type"] != "image":
                    matrix = card.sceneTransform()
                    card.setParentItem(None)
                    card.setPos(0, 0)
                    card.setTransform(matrix)
                    card.entry["parent"] = None
        values = [card.entry["z"] for card in self.cards.values()]
        edge = (max(values) if front else min(values)) if values else 0
        for number, card in enumerate(sorted(cards, key=lambda card: card.entry["z"]), 1):
            card.entry["z"] = edge + number if front else edge - len(cards) - 1 + number
            card.setZValue(card.entry["z"])
        self.apply_lopa_layer()
        self.record_edit(before, tr("На передній план") if front else tr("На задній план"))

    def step_layer(self, up):
        """Move the selection one layer up or down among its siblings (cards with the same parent)."""
        chosen = set(self.selected_cards())
        if not chosen:
            return
        before = self.edit_state()
        parents = {card.parentItem() for card in chosen}
        for parent in parents:
            order = sorted((card for card in self.cards.values() if card.parentItem() is parent),
                           key=lambda card: card.entry["z"])
            base = order[0].entry["z"]
            indexes = range(len(order) - 2, -1, -1) if up else range(1, len(order))
            for index in indexes:
                other = index + 1 if up else index - 1
                if order[index] in chosen and order[other] not in chosen:
                    order[index], order[other] = order[other], order[index]
            for number, card in enumerate(order):
                card.entry["z"] = base + number
                card.setZValue(card.entry["z"])
        self.apply_lopa_layer()
        self.record_edit(before, tr("На шар вище") if up else tr("На шар нижче"))

    # ---------- transform / look ----------
    def reset_transform(self):
        cards = self.selected_transformables()
        if not cards:
            return
        before = self.edit_state()
        for card in sorted(cards, key=self.card_depth):
            old = card.sceneTransform()
            center = card.mapToScene(QPointF())
            inverse, ok = old.inverted()
            if ok:
                self.apply_photo_transform({card: old}, QPointF(), inverse * QTransform.fromTranslate(center.x(), center.y()))
        self.record_edit(before, tr("Скинути трансформацію"))

    def base_pixmap(self, card):
        return self.tier_pixmap(card.entry["asset"], getattr(card, "tier", 840))

    def refresh_card_state(self, card):
        """Bring a card's look in line with its entry: layer, lock and grayscale."""
        card.setZValue(card.entry["z"])
        if card.entry["type"] == "image" and hasattr(self, "apply_clip"):
            self.apply_clip(card)
        if card.entry["id"] != self.model.get("lopa"):
            card.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not card.entry.get("locked"))
        image_item = getattr(card, "image_item", None)
        pixmap = self.base_pixmap(card) if card.entry["type"] == "image" else None
        if image_item is None or pixmap is None:
            return
        if card.entry.get("grayscale"):
            gray = pixmap.toImage().convertToFormat(QImage.Format.Format_Grayscale8)
            image_item.setPixmap(QPixmap.fromImage(gray))
        else:
            image_item.setPixmap(pixmap)

    def toggle_grayscale(self):
        cards = self.selected_cards(("image",))
        if not cards:
            return
        before = self.edit_state()
        value = not all(card.entry.get("grayscale") for card in cards)
        for card in cards:
            card.entry["grayscale"] = value
            self.refresh_card_state(card)
        self.record_edit(before, tr("Чорно-біле"))

    def toggle_locked(self):
        cards = [card for card in self.selected_cards() if card.entry["id"] != self.model.get("lopa")]
        if not cards:
            return
        before = self.edit_state()
        value = not all(card.entry.get("locked") for card in cards)
        for card in cards:
            card.entry["locked"] = value
            self.refresh_card_state(card)
        self.record_edit(before, tr("Заблокувати") if value else tr("Розблокувати"))
        self.statusBar().showMessage(tr("Заблоковано: {count}", count=len(cards)) if value
                                     else tr("Розблоковано: {count}", count=len(cards)), 3000)

    # ---------- navigation ----------
    def focus_neighbor_image(self, step):
        images = [card for card in self.cards.values() if card.entry["type"] == "image"]
        if not images:
            return
        images.sort(key=lambda card: (round(self.photo_rect(card).top() / 50), self.photo_rect(card).left()))
        current = self.selected_cards(("image",))
        index = images.index(current[0]) + step if current and current[0] in images else 0
        card = images[index % len(images)]
        self.scene.clearSelection()
        card.setSelected(True)
        self.focus_selected()

    # ---------- new / recent ----------
    def new_board(self):
        if self.job is not None or not self.confirm_leave():
            return
        self.flush_recovery()
        from board import new_project
        self.set_board(new_project(), "")
        self.statusBar().showMessage(tr("Нова дошка."), 3000)

    def open_most_recent(self):
        recent = [path for path in self.recent_boards() if Path(path).is_file()]
        if recent:
            self.open_path(recent[0])
        else:
            self.statusBar().showMessage(tr("Немає нещодавніх дошок."), 4000)

    # ---------- export ----------
    def export_scene(self, selected_only=False):
        card_type = self.card_class()
        cards = self.selected_cards() if selected_only else [card for card in self.cards.values()]
        cards = [card for card in cards if isinstance(card, card_type)]
        if not cards:
            self.statusBar().showMessage(tr("Немає що експортувати."), 4000)
            return
        bounds = QRectF()
        for card in cards:
            bounds = bounds.united(card.sceneBoundingRect())
        filename, _ = QFileDialog.getSaveFileName(self, tr("Експортувати полотно"), "ClearRef.png",
                                                  "PNG (*.png);;JPEG (*.jpg)",
                                                  options=QFileDialog.Option.DontUseNativeDialog)
        if not filename:
            return
        longest = max(bounds.width(), bounds.height()) or 1
        scale = min(1.0, 16000 / longest) if longest > 16000 else 1.0
        image = QImage(max(1, int(bounds.width() * scale)), max(1, int(bounds.height() * scale)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(self.scene.backgroundBrush().color())
        selection = self.scene.selectedItems()
        hidden = []
        if selected_only:
            for card in self.cards.values():
                if card not in cards and card.isVisible() and card.parentItem() is None:
                    card.hide()
                    hidden.append(card)
        self.scene.clearSelection()
        guide_visible = self.guide.isVisible()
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
        if image.save(filename):
            self.statusBar().showMessage(tr("Збережено: {path}", path=filename), 5000)
        else:
            self.statusBar().showMessage(tr("Не вдалося зберегти файл."), 5000)

    def export_images(self, selected_only=True):
        cards = self.selected_cards(("image",)) if selected_only else \
            [card for card in self.cards.values() if card.entry["type"] == "image"]
        if not cards:
            self.statusBar().showMessage(tr("Вибери фото для експорту."), 4000)
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Папка для зображень"), "",
                                                  QFileDialog.Option.DontUseNativeDialog)
        if not folder:
            return
        used, written = set(), 0
        for card in cards:
            asset = self.model["assets"].get(card.entry["asset"], {})
            data = asset.get("data")
            if not data:
                continue
            stem = Path(card.entry.get("name") or asset.get("source") or "image").stem
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip() or "image"
            extension = FORMAT_EXTENSIONS.get((asset.get("format") or "").lower(), Path(asset.get("source") or "").suffix or ".png")
            name, number = stem + extension, 1
            while name.lower() in used or (Path(folder) / name).exists():
                number += 1
                name = f"{stem} ({number}){extension}"
            used.add(name.lower())
            try:
                (Path(folder) / name).write_bytes(data)
                written += 1
            except OSError:
                continue
        self.statusBar().showMessage(tr("Експортовано зображень: {count}", count=written), 5000)

    # ---------- help ----------
    def show_help(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Довідка ClearRef"))
        dialog.resize(760, 640)
        layout = QVBoxLayout(dialog)
        text = QTextBrowser(dialog)
        from i18n import current_language
        start = Path(__file__).resolve().parent.parent / ("START_en.txt" if current_language() == "en" else "START.txt")
        try:
            body = start.read_text(encoding="utf-8")
        except OSError:
            body = ""
        text.setPlainText(shortcut_summary() + "\n\n" + body)
        layout.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, dialog)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()


def natural_key(text):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def shortcut_summary():
    rows = [
        ("Ctrl+K", "Нова дошка"), ("Ctrl+O / Ctrl+L", "Відкрити"), ("Ctrl+Shift+L", "Відкрити останню"),
        ("Ctrl+S / Ctrl+Shift+S", "Зберегти / Зберегти як"), ("Ctrl+I", "Додати фото"),
        ("Ctrl+E / Ctrl+Shift+E", "Експорт полотна / виділеного як PNG"),
        ("Ctrl+Shift+I", "Експорт виділених зображень у папку"),
        ("Ctrl+Z / Ctrl+Shift+Z", "Скасувати / Повторити"), ("Ctrl+C / Ctrl+V", "Копіювати / Вставити"),
        ("Ctrl+A / Esc / Del", "Виділити все / Зняти виділення / Видалити"),
        ("Ctrl+P", "Розкласти оптимально"), ("Ctrl+Alt+N / A / R", "Розкласти за назвою / порядком / випадково"),
        ("Ctrl+Alt+S", "Скласти стосом"),
        ("Ctrl+Alt+← → ↑ ↓", "Нормалізувати висоту / ширину / розмір / масштаб"),
        ("Ctrl+← → ↑ ↓", "Вирівняти краї"), ("↑ / ↓", "На передній / задній план"), ("PgUp / PgDn", "На шар вище / нижче"),
        ("Ctrl+Shift+T", "Скинути трансформацію"), ("Ctrl+Alt+Shift+C / Ctrl+Shift+C", "Обрізати / Скинути обрізання"),
        ("Ctrl+T", "Крізь вікно (кліки проходять наскрізь)"), ("Alt+G", "Чорно-біле"), ("Alt+L", "Заблокувати фото"),
        ("Alt+Shift+H / V", "Віддзеркалити"), ("Space / Ctrl+Space", "Наблизити виділене / Усе полотно"),
        ("← / →", "Попереднє / наступне фото"), ("Ctrl+0", "Масштаб 100%"), ("G", "Сітка"),
        ("Ctrl+N", "Нотатка"), ("D / Ctrl+Shift+D", "Малювати (увімк. / вимк.)"), ("P", "Піпетка (колір для малювання)"),
        ("Ctrl+Shift+A", "Поверх усіх вікон"), ("Ctrl+Shift+= / -", "Непрозорість вікна"),
        ("Ctrl+M / Ctrl+F", "Згорнути / Розгорнути"), ("Ctrl+H", "Довідка"), ("Ctrl+Q", "Закрити"),
        ("Ліва кнопка + Ctrl", "Повернути"), ("Ліва кнопка + Ctrl+Alt", "Масштабувати"),
        ("Середня кнопка / Alt + ліва", "Рухати полотно"), ("Права кнопка (перетяг)", "Рухати вікно"),
    ]
    lines = [tr("Гарячі клавіші (як у PureRef)"), ""]
    lines += [f"{keys:<28} {tr(label)}" for keys, label in rows]
    return "\n".join(lines)
