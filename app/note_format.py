"""Formatting bar above a selected or edited note (colour, highlight, fill, B/I/U, size, font, dictation)."""

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIntValidator, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtWidgets import (QApplication, QColorDialog, QComboBox, QFontComboBox, QFrame, QHBoxLayout, QInputDialog,
                               QMenu, QPushButton, QWidget)

import theme
from i18n import tr

BAR_STYLE = """
QFrame#noteBar, QFrame#notePop {background: #1f1f1f; border: 1px solid #343434; border-radius: 10px;}
QFrame#noteBar QPushButton, QFrame#notePop QPushButton {background: transparent; border: 0; border-radius: 6px;
    color: #e6e6e6; min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px; padding: 0;}
QFrame#noteBar QPushButton:hover, QFrame#notePop QPushButton:hover {background: #333333;}
QFrame#noteBar QPushButton:checked, QFrame#notePop QPushButton:checked {background: #4a4a4a;}
QFrame#noteBar QComboBox, QFrame#noteBar QFontComboBox {background: #2b2b2b; border: 0; border-radius: 6px;
    padding: 2px 6px; color: #e6e6e6; min-height: 26px; font-size: 14px;}
QFrame#noteBar QComboBox {min-width: 38px; max-width: 54px;}
QFrame#noteBar QFontComboBox {min-width: 104px; max-width: 120px;}
QFrame#noteBar QComboBox::drop-down {border: 0; width: 16px;}
QFrame#noteBar QFrame#sep {background: #3a3a3a; min-width: 1px; max-width: 1px; margin: 6px 3px;}
"""
LIGHT = "#e6e6e6"


class NoteFormat:
    """Mixed into BoardWindow."""

    def make_note_bar(self):
        self.note_colors = {"text": "#ffffff", "mark": "#ffd166", "fill": "#2f9b6b"}
        frame = QFrame(self.view.viewport())
        frame.setObjectName("noteBar")
        frame.setStyleSheet(BAR_STYLE)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(3)
        self.note_color_buttons = {}
        self.note_flag_buttons = {}

        def button(icon, handler, tip, key=None, flag=None):
            widget = QPushButton(frame)
            widget.setIcon(theme.icon(icon, LIGHT))
            widget.setIconSize(QSize(20, 20))
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            widget.setToolTip(tr(tip))
            widget.clicked.connect(lambda checked=False: handler())
            layout.addWidget(widget)
            if key:
                self.note_color_buttons[key] = widget
            if flag:
                widget.setCheckable(True)
                self.note_flag_buttons[flag] = widget
            return widget

        def separator():
            line = QFrame(frame)
            line.setObjectName("sep")
            layout.addWidget(line)

        button("text_a", lambda: self.pick_note_color("text"), "Колір тексту", "text")
        button("marker", lambda: self.pick_note_color("mark"), "Маркер", "mark")
        button("fill", lambda: self.pick_note_color("fill"), "Заливка", "fill")
        separator()
        for icon, tip, flag in (("t_bold", "Жирний", "bold"), ("t_italic", "Курсив", "italic"),
                                ("t_underline", "Підкреслений", "underline")):
            button(icon, lambda flag=flag: self.toggle_note_style(flag), tip, flag=flag)
        separator()
        button("link_t", self.link_note, "Посилання")
        separator()
        self.note_list_button = button("list_bullet", lambda: self.show_note_popup("list"), "Списки")
        self.note_align_button = button("al_left", lambda: self.show_note_popup("align"), "Вирівнювання")
        separator()
        self.note_size_box = QComboBox(frame)
        self.note_size_box.setEditable(True)
        self.note_size_box.addItems([str(size) for size in (8, 10, 12, 14, 16, 18, 24, 32, 48, 64, 96, 128)])
        self.note_size_box.setValidator(QIntValidator(4, 512, self.note_size_box))
        self.note_size_box.setToolTip(tr("Розмір шрифту (пт)"))
        self.note_size_box.activated.connect(lambda index: self.set_note_size(int(self.note_size_box.itemText(index))))
        self.note_size_box.lineEdit().editingFinished.connect(self.size_typed)
        layout.addWidget(self.note_size_box)
        self.note_font_box = QFontComboBox(frame)
        self.note_font_box.setToolTip(tr("Шрифт"))
        self.note_font_box.activated.connect(lambda index: self.set_note_family(self.note_font_box.currentFont()))
        layout.addWidget(self.note_font_box)
        separator()
        button("mic", self.dictate, "Диктувати (Ctrl+M)")
        button("expand", self.fit_note_box, "Підігнати рамку під текст")
        separator()
        button("chev_down", self.show_note_more, "Ще")
        frame.hide()
        self.note_bar = frame
        self.note_bar_busy = False
        self.update_note_buttons()
        self.note_bar_timer = QTimer(self)
        self.note_bar_timer.setInterval(120)
        self.note_bar_timer.timeout.connect(self.update_note_bar)
        self.note_bar_timer.start()
        self.scene.selectionChanged.connect(self.update_note_bar)

    def size_typed(self):
        text = self.note_size_box.currentText().strip()
        if text.isdigit() and not self.note_bar_busy:
            self.set_note_size(max(4, min(512, int(text))))

    def show_note_popup(self, kind):
        """Small dark panel with icon buttons above the bar (lists or alignment), like PureRef."""
        if kind == "list":
            items = (("list_bullet", "Маркований список", lambda: self.set_note_list("bullet")),
                     ("list_num", "Нумерований список", lambda: self.set_note_list("number")),
                     ("list_check", "Список із позначками", lambda: self.set_note_list("check")))
            anchor = self.note_list_button
        else:
            items = (("al_left", "Вирівняти ліворуч", lambda: self.align_note(Qt.AlignmentFlag.AlignLeft)),
                     ("al_center", "Вирівняти по центру", lambda: self.align_note(Qt.AlignmentFlag.AlignHCenter)),
                     ("al_justify", "Вирівняти по ширині", lambda: self.align_note(Qt.AlignmentFlag.AlignJustify)),
                     ("al_right", "Вирівняти праворуч", lambda: self.align_note(Qt.AlignmentFlag.AlignRight)))
            anchor = self.note_align_button
        popup = QFrame(self, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        popup.setObjectName("notePop")
        popup.setStyleSheet(BAR_STYLE)
        layout = QHBoxLayout(popup)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        for icon, tip, handler in items:
            widget = QPushButton(popup)
            widget.setIcon(theme.icon(icon, LIGHT))
            widget.setIconSize(QSize(20, 20))
            widget.setToolTip(tr(tip))
            widget.clicked.connect(lambda checked=False, handler=handler: (popup.close(), handler()))
            layout.addWidget(widget)
        popup.adjustSize()
        spot = anchor.mapToGlobal(QPoint(anchor.width() // 2 - popup.width() // 2, -popup.height() - 8))
        popup.move(spot)
        popup.show()

    def set_note_list(self, kind):
        def apply(cursor):
            current = cursor.currentList()
            checked = cursor.blockFormat().marker() != QTextBlockFormat.MarkerType.NoMarker
            if current is not None and ((kind == "number") == (current.format().style() == QTextListFormat.Style.ListDecimal)
                                        and (kind == "check") == checked):
                cursor.beginEditBlock()
                block = cursor.block()
                end = cursor.selectionEnd()
                probe = QTextCursor(cursor.document())
                probe.setPosition(cursor.selectionStart())
                while True:
                    group = probe.currentList()
                    if group is not None:
                        group.remove(probe.block())
                    fmt = probe.blockFormat()
                    fmt.setMarker(QTextBlockFormat.MarkerType.NoMarker)
                    fmt.setIndent(0)
                    probe.setBlockFormat(fmt)
                    if not probe.movePosition(QTextCursor.MoveOperation.NextBlock) or probe.position() > end:
                        break
                cursor.endEditBlock()
                return
            fmt = QTextListFormat()
            fmt.setStyle(QTextListFormat.Style.ListDecimal if kind == "number" else QTextListFormat.Style.ListDisc)
            cursor.createList(fmt)
            if kind == "check":
                probe = QTextCursor(cursor.document())
                probe.setPosition(cursor.selectionStart())
                end = cursor.selectionEnd()
                while True:
                    block = probe.blockFormat()
                    block.setMarker(QTextBlockFormat.MarkerType.Unchecked)
                    probe.setBlockFormat(block)
                    if not probe.movePosition(QTextCursor.MoveOperation.NextBlock) or probe.position() > end:
                        break

        self.format_note(None, "Список", block=apply, block_only=True)

    def link_note(self):
        target = self.note_target()
        if target is None:
            return
        url, accepted = QInputDialog.getText(self, tr("Посилання"), tr("Адреса посилання:"))
        url = url.strip()
        if not accepted or not url:
            return
        if "://" not in url:
            url = "https://" + url

        def change(fmt):
            fmt.setAnchor(True)
            fmt.setAnchorHref(url)
            fmt.setForeground(QColor("#6cb6ff"))
            fmt.setFontUnderline(True)

        if target[0] == "edit" and not target[1].textCursor().hasSelection():
            cursor = target[1].textCursor()
            fmt = QTextCharFormat()
            change(fmt)
            cursor.insertText(url, fmt)
            target[1].setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self.format_note(change, "Посилання")

    def fit_note_box(self):
        """Let the frame follow the text again (no fixed width or height)."""
        target = self.note_target()
        if target is None or target[0] != "card":
            self.statusBar().showMessage(tr("Щоб підігнати рамку, виділи нотатку (без редагування)."), 4000)
            return
        card = target[1]
        before = self.edit_state()
        card.entry["size"] = [-1, -1]
        self.render_note(card)
        self.record_edit(before, tr("Підігнати рамку під текст"))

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
        if not self.note_size_box.lineEdit().hasFocus() and not self.note_font_box.hasFocus():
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
            self.note_size_box.setEditText(str(round(size)))
            for flag, widget in self.note_flag_buttons.items():
                widget.setChecked(self.current_flag(flag))
            alignment = cursor.blockFormat().alignment()
            icon = ("al_center" if alignment & Qt.AlignmentFlag.AlignHCenter else
                    "al_right" if alignment & Qt.AlignmentFlag.AlignRight else
                    "al_justify" if alignment & Qt.AlignmentFlag.AlignJustify else "al_left")
            if getattr(self, "_align_icon", None) != icon:
                self._align_icon = icon
                self.note_align_button.setIcon(theme.icon(icon, LIGHT))
            family = fmt.fontFamilies()
            self.note_font_box.setCurrentFont(QFont(family[0] if family else document.defaultFont().family()))
        finally:
            self.note_bar_busy = False

    # -------------------------------------------------------------- applying
    def format_note(self, change, label="Формат тексту", block=None, block_only=False):
        """Apply `change(QTextCharFormat)` to the selected text, or to the whole note when nothing is selected."""
        target = self.note_target()
        if target is None:
            return
        kind, item, _ = target
        if kind == "edit":
            document = item.document()
            cursor = item.textCursor()
            if not cursor.hasSelection() and not block_only:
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

        self.format_note(None, "Вирівнювання", block=apply, block_only=True)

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

        def strike(fmt):
            fmt.setFontStrikeOut(True)

        menu.addAction(tr("Закреслений"), lambda: self.format_note(strike))
        menu.addAction(tr("Повернути на 90°"), self.rotate_note_quarter)
        menu.addSeparator()
        menu.addAction(tr("Скинути форматування"), self.clear_note_format)
        menu.exec(self.note_bar.mapToGlobal(QPoint(self.note_bar.width() - 150, self.note_bar.height() + 2)))
        if self.inline_note is not None:
            self.inline_note[1].setFocus(Qt.FocusReason.OtherFocusReason)
