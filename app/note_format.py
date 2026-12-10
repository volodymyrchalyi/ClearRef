"""Formatting bar above a selected or edited note (colour, highlight, fill, B/I/U, size, font, dictation)."""

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextBlockFormat
from PySide6.QtWidgets import (QApplication, QColorDialog, QFontComboBox, QFrame, QHBoxLayout, QMenu, QPushButton,
                               QSpinBox, QWidget)

import theme
from i18n import tr

BAR_STYLE = """
QFrame#noteBar {background: #1e1e1e; border: 1px solid #333333; border-radius: 7px;}
QFrame#noteBar QPushButton {background: transparent; border: 0; border-radius: 5px; color: #e6e6e6;
    min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px; font-size: 13px; padding: 0;}
QFrame#noteBar QPushButton:hover {background: #333333;}
QFrame#noteBar QPushButton:checked {background: #484848;}
QFrame#noteBar QSpinBox, QFrame#noteBar QFontComboBox {background: #2a2a2a; border: 0; border-radius: 5px;
    padding: 1px 3px; color: #e6e6e6; min-height: 18px; font-size: 12px;}
QFrame#noteBar QSpinBox {min-width: 30px; max-width: 38px;}
QFrame#noteBar QSpinBox::up-button, QFrame#noteBar QSpinBox::down-button {width: 0; height: 0;}
QFrame#noteBar QFontComboBox {min-width: 84px; max-width: 96px;}
QFrame#noteBar QFrame#sep {background: #3a3a3a; min-width: 1px; max-width: 1px; margin: 3px 2px;}
"""


class NoteFormat:
    """Mixed into BoardWindow."""

    def make_note_bar(self):
        self.note_colors = {"text": "#ffffff", "mark": "#ffd166", "fill": "#2f9b6b"}
        frame = QFrame(self.view.viewport())
        frame.setObjectName("noteBar")
        frame.setStyleSheet(BAR_STYLE)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(1)
        self.note_color_buttons = {}

        def button(text, handler, tip, key=None):
            widget = QPushButton(text, frame)
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            widget.setToolTip(tr(tip))
            widget.clicked.connect(lambda checked=False: handler())
            layout.addWidget(widget)
            if key:
                self.note_color_buttons[key] = widget
            return widget

        def separator():
            line = QFrame(frame)
            line.setObjectName("sep")
            layout.addWidget(line)

        button("A", lambda: self.pick_note_color("text"), "Колір тексту", "text")
        button("✎", lambda: self.pick_note_color("mark"), "Маркер", "mark")
        button("▰", lambda: self.pick_note_color("fill"), "Заливка", "fill")
        separator()
        for text, tip, flag in (("B", "Жирний", "bold"), ("I", "Курсив", "italic"), ("U", "Підкреслений", "underline")):
            widget = button(text, lambda flag=flag: self.toggle_note_style(flag), tip)
            font = widget.font()
            font.setBold(flag == "bold")
            font.setItalic(flag == "italic")
            font.setUnderline(flag == "underline")
            widget.setFont(font)
        separator()
        self.note_size_box = QSpinBox(frame)
        self.note_size_box.setRange(4, 512)
        self.note_size_box.setValue(12)
        self.note_size_box.setToolTip(tr("Розмір шрифту (пт)"))
        self.note_size_box.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.note_size_box.valueChanged.connect(self.set_note_size)
        layout.addWidget(self.note_size_box)
        self.note_font_box = QFontComboBox(frame)
        self.note_font_box.setToolTip(tr("Шрифт"))
        self.note_font_box.currentFontChanged.connect(self.set_note_family)
        layout.addWidget(self.note_font_box)
        separator()
        mic = button("", self.dictate, "Диктувати (Ctrl+M)")
        mic.setIcon(theme.icon("mic", "#e6e6e6"))
        more = button("⌄", self.show_note_more, "Ще")
        frame.hide()
        self.note_bar = frame
        self.note_bar_busy = False
        self.update_note_buttons()
        self.note_bar_timer = QTimer(self)
        self.note_bar_timer.setInterval(120)
        self.note_bar_timer.timeout.connect(self.update_note_bar)
        self.note_bar_timer.start()
        self.scene.selectionChanged.connect(self.update_note_bar)

    # -------------------------------------------------------------- target
    def note_target(self):
        """('edit', item) while a note is being edited, ('card', card) for one selected note, else None."""
        if self.inline_note is not None:
            return "edit", self.inline_note[1], self.inline_note[0]
        if self.mode or self.loading:
            return None
        cards = [card for card in self.scene.selectedItems()
                 if hasattr(card, "entry") and card.entry.get("type") == "note"]
        if len(cards) == 1 and len(self.scene.selectedItems()) == 1:
            return "card", cards[0], cards[0]
        return None

    def update_note_bar(self):
        target = self.note_target()
        bar = self.note_bar
        if target is None or QApplication.activeModalWidget() is not None:
            if bar.isVisible():
                bar.hide()
            return
        bar.adjustSize()
        anchor = target[2].sceneBoundingRect()
        top_left = self.view.mapFromScene(anchor.topLeft())
        bottom = self.view.mapFromScene(anchor.bottomLeft())
        viewport = self.view.viewport()
        x = max(4, min(top_left.x(), viewport.width() - bar.width() - 4))
        y = top_left.y() - bar.height() - 34
        if y < 4:
            y = bottom.y() + 12
        y = max(4, min(y, viewport.height() - bar.height() - 4))
        if bar.pos() != QPoint(x, y):
            bar.move(x, y)
        if not bar.isVisible():
            bar.show()
            bar.raise_()
        if not self.note_size_box.hasFocus() and not self.note_font_box.hasFocus():
            self.sync_note_bar_values()

    def update_note_buttons(self):
        for key, widget in self.note_color_buttons.items():
            if key in self.note_colors:
                widget.setStyleSheet(
                    f"QPushButton {{border-bottom: 3px solid {self.note_colors[key]}; border-radius: 0;}}"
                    "QPushButton:hover {background: #333333;}")

    def sync_note_bar_values(self):
        target = self.note_target()
        if target is None:
            return
        self.note_bar_busy = True
        try:
            text = target[1] if target[0] == "edit" else target[1].note_text
            document = text.document()
            cursor = text.textCursor() if target[0] == "edit" else QTextCursor(document)
            fmt = cursor.charFormat()
            size = fmt.fontPointSize() or document.defaultFont().pointSizeF()
            self.note_size_box.setValue(round(size))
            family = fmt.fontFamilies()
            self.note_font_box.setCurrentFont(QFont(family[0] if family else document.defaultFont().family()))
        finally:
            self.note_bar_busy = False

    # -------------------------------------------------------------- applying
    def format_note(self, change, label="Формат тексту", block=None):
        """Apply `change(QTextCharFormat)` to the selected text, or to the whole note when nothing is selected."""
        target = self.note_target()
        if target is None:
            return
        kind, item, _ = target
        if kind == "edit":
            document = item.document()
            cursor = item.textCursor()
            if not cursor.hasSelection():
                cursor = QTextCursor(document)
                cursor.select(QTextCursor.SelectionType.Document)
            if block is not None:
                block(cursor)
            else:
                fmt = QTextCharFormat()
                change(fmt)
                cursor.mergeCharFormat(fmt)
            item.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        from board import LocalNote
        card = item
        before = self.edit_state()
        document = LocalNote()
        document.setDefaultFont(self.note_font)
        self.load_note_text(document, card.entry)
        cursor = QTextCursor(document)
        cursor.select(QTextCursor.SelectionType.Document)
        if block is not None:
            block(cursor)
        else:
            fmt = QTextCharFormat()
            change(fmt)
            cursor.mergeCharFormat(fmt)
        card.entry["html"] = document.toHtml()
        self.render_note(card)
        self.update_links()
        self.record_edit(before, tr(label))

    def current_flag(self, flag):
        target = self.note_target()
        if target is None:
            return False
        item = target[1] if target[0] == "edit" else target[1].note_text
        document = item.document()
        cursor = item.textCursor() if target[0] == "edit" and item.textCursor().hasSelection() else QTextCursor(document)
        fmt = cursor.charFormat()
        if flag == "bold":
            return fmt.fontWeight() > QFont.Weight.Normal
        return fmt.fontItalic() if flag == "italic" else fmt.fontUnderline()

    def toggle_note_style(self, flag):
        state = not self.current_flag(flag)

        def change(fmt):
            if flag == "bold":
                fmt.setFontWeight(QFont.Weight.Bold if state else QFont.Weight.Normal)
            elif flag == "italic":
                fmt.setFontItalic(state)
            else:
                fmt.setFontUnderline(state)

        self.format_note(change)

    def set_note_size(self, size):
        if not self.note_bar_busy:
            self.format_note(lambda fmt: fmt.setFontPointSize(size))

    def set_note_family(self, font):
        if not self.note_bar_busy:
            self.format_note(lambda fmt: fmt.setFontFamilies([font.family()]))

    def pick_note_color(self, key):
        titles = {"text": "Колір тексту", "mark": "Маркер", "fill": "Заливка"}
        color = QColorDialog.getColor(QColor(self.note_colors[key]), self, tr(titles[key]),
                                      QColorDialog.ColorDialogOption.ShowAlphaChannel if key == "fill" else
                                      QColorDialog.ColorDialogOption(0))
        if not color.isValid():
            return
        self.note_colors[key] = color.name(QColor.NameFormat.HexArgb) if key == "fill" else color.name()
        self.update_note_buttons()
        if key == "text":
            self.format_note(lambda fmt: fmt.setForeground(color))
        elif key == "mark":
            self.format_note(lambda fmt: fmt.setBackground(color))
        else:
            self.set_note_fill(color)

    def set_note_fill(self, color):
        target = self.note_target()
        if target is None:
            return
        kind, item, holder = target
        if kind == "edit":
            item.pending_background = color.name(QColor.NameFormat.HexArgb)
            holder.setBrush(color)
            item.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        card = item
        before = self.edit_state()
        card.entry["background"] = color.name(QColor.NameFormat.HexArgb) if color.alpha() else ""
        self.render_note(card)
        self.record_edit(before, tr("Заливка"))

    def clear_note_format(self):
        def reset(cursor):
            cursor.setCharFormat(QTextCharFormat())

        self.format_note(None, "Формат тексту", block=reset)

    def align_note(self, alignment):
        def apply(cursor):
            fmt = QTextBlockFormat()
            fmt.setAlignment(alignment)
            cursor.mergeBlockFormat(fmt)

        self.format_note(None, "Вирівнювання", block=apply)

    def rotate_note_quarter(self):
        from PySide6.QtGui import QTransform
        target = self.note_target()
        if target is None or target[0] != "card":
            self.statusBar().showMessage(tr("Щоб повернути текст, виділи нотатку (без редагування)."), 4000)
            return
        before = self.edit_state()
        card = target[1]
        self.apply_photo_transform({card: card.sceneTransform()}, card.sceneBoundingRect().center(),
                                   QTransform().rotate(90))
        self.record_edit(before, tr("Повернути фото"))

    def show_note_more(self):
        menu = QMenu(self)
        menu.addAction(tr("Вирівняти ліворуч"), lambda: self.align_note(Qt.AlignmentFlag.AlignLeft))
        menu.addAction(tr("Вирівняти по центру"), lambda: self.align_note(Qt.AlignmentFlag.AlignHCenter))
        menu.addAction(tr("Вирівняти праворуч"), lambda: self.align_note(Qt.AlignmentFlag.AlignRight))
        menu.addSeparator()
        menu.addAction(tr("Повернути на 90°"), self.rotate_note_quarter)
        menu.addAction(tr("Скинути форматування"), self.clear_note_format)
        menu.exec(self.note_bar.mapToGlobal(QPoint(self.note_bar.width() - 140, self.note_bar.height() + 2)))
        if self.inline_note is not None:
            self.inline_note[1].setFocus(Qt.FocusReason.OtherFocusReason)
