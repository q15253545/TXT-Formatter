"""匯出檔名的格式：變數是一塊一塊的標籤，可省略的段落（沒有內容時整段不寫）下面畫虛線。

存的還是 core.filename_meta 那一種文字：「《{title}》[（缺{missing}）]」。標籤、可省略段落的開頭和結尾在文件裡各是一個物件
（U+FFFC），刪掉、選取都是整個一起；段落的開頭、結尾是看得到一點空隙的窄物件，游標停在它的前面或後面，分得出打的字在段落裡還是外面。
直接打 [ ]、{title} 也算：打完成對就換成標籤。複製、貼上的是格式的文字。

復原自己記（每一步的格式文字）：段落少了一半時會自動整理，用 Qt 的復原會退回少一半的樣子、又馬上被整理掉，永遠退不回去。"""

import re

from PySide6.QtCore import QMimeData, QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QKeySequence, QPainter, QPen, QPyTextObject, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat,
)
from PySide6.QtWidgets import QApplication, QMenu, QTextEdit

from core.filename_meta import FILENAME_VARIABLES

from . import i18n
from .theme import FOCUS, R_SM, S4, S8, active_tokens
from .widgets import qcolor

_TYPE = QTextFormat.ObjectTypes.UserObject.value + 1
_NAME = QTextFormat.Property.UserProperty.value + 1
_OPEN, _CLOSE = "[", "]"
_NAMES = dict(FILENAME_VARIABLES)
_TOKEN = re.compile(r"\{([A-Za-z_]+)\}|\[|\]")
_OBJECT = "\ufffc"
_CHIP_H, _LINE = 20, 27                    # 標籤高、行高
_EDGE_W = 3                                # 段落開頭、結尾的窄物件


def parse(template: str) -> list:
    """格式拆成一塊一塊：（"text", 字）、（"object", 變數名稱或 "["、"]"）。沒有配對的 [ ]、認不得的 {變數} 照字寫。"""
    marks = list(_TOKEN.finditer(template))
    paired, stack = set(), []
    for mark in marks:
        if mark.group() == _OPEN:
            stack.append(mark.start())
        elif mark.group() == _CLOSE and stack:
            paired |= {stack.pop(), mark.start()}
    parts, at = [], 0
    for mark in marks:
        name = mark.group(1)
        if mark.start() not in paired and name not in _NAMES:
            continue
        if mark.start() > at:
            parts.append(("text", template[at:mark.start()]))
        parts.append(("object", name or mark.group()))
        at = mark.end()
    if at < len(template):
        parts.append(("text", template[at:]))
    return parts


class _Tags(QPyTextObject):
    """畫標籤；段落的開頭、結尾不畫東西（虛線由 TemplateEdit 畫）。"""

    @staticmethod
    def _font(document) -> QFont:
        return document.defaultFont()

    def intrinsicSize(self, document, _position, form):
        name = form.property(_NAME)
        if name in (_OPEN, _CLOSE):
            return QSizeF(_EDGE_W, _CHIP_H)
        width = QFontMetricsF(self._font(document)).horizontalAdvance(i18n.T(_NAMES[name]))
        return QSizeF(width + 2 * S8 + 2 * FOCUS, _CHIP_H)

    def drawObject(self, painter, rect, document, _position, form):
        name = form.property(_NAME)
        if name in (_OPEN, _CLOSE):
            return
        tokens = active_tokens()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(tokens.chosen))
        painter.drawRoundedRect(QRectF(rect).adjusted(FOCUS, 0, -FOCUS, 0), R_SM, R_SM)
        painter.setPen(QColor(tokens.ink))
        painter.setFont(self._font(document))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, i18n.T(_NAMES[name]))
        painter.restore()


class TemplateEdit(QTextEdit):
    """只有一行（放不下自己換行，框跟著變高）；Enter 交給視窗。"""

    edited = Signal()
    height_changed = Signal()

    def __init__(self, template: str, name: str, parent=None):
        super().__init__(parent)
        self.setObjectName("templateEdit")
        self.setAccessibleName(name)
        self.setTabChangesFocus(True)
        self.setAcceptRichText(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUndoRedoEnabled(False)
        self.document().setDocumentMargin(0)
        self._tags = _Tags(self)
        self.document().documentLayout().registerHandler(_TYPE, self._tags)
        self._writing = False
        self._steps: list = []                 # 每一步：（格式, 游標）
        self._step = -1
        self.set_template(template)
        self._note_step()
        self.textChanged.connect(self._on_changed)

    # ------------------------------------------------------------------ 格式 ↔ 文件

    def template(self) -> str:
        return "".join(self._units())

    def _units(self) -> list:
        """文件的每一個位置各代表格式裡的哪幾個字；佔兩格的字，後一格是空的。"""
        return [unit for unit, _tag in self._pieces()]

    def _tag_places(self) -> list:
        """哪幾個位置是標籤、段落的開頭結尾（不是打出來的字）。"""
        return [place for place, (_unit, tag) in enumerate(self._pieces()) if tag]

    def _pieces(self) -> list:
        pieces, walk = [], self.document().firstBlock()
        while walk.isValid():
            piece = walk.begin()
            while not piece.atEnd():
                fragment = piece.fragment()
                name = fragment.charFormat().property(_NAME)
                for char in fragment.text():
                    if char == _OBJECT and name is not None:
                        pieces.append((name if name in (_OPEN, _CLOSE) else "{" + name + "}", True))
                        continue
                    pieces.append((char, False))
                    if ord(char) > 0xFFFF:
                        pieces.append(("", False))
                piece += 1
            walk = walk.next()
        return pieces

    def set_template(self, template: str, caret: int | None = None):
        """caret：游標放在格式的第幾個字後面；不給就是最後面。"""
        self._writing = True
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()
        spacing = QTextBlockFormat()
        spacing.setLineHeight(_LINE, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        cursor.setBlockFormat(spacing)
        self._write(cursor, template)
        cursor.endEditBlock()
        self._writing = False
        units, at, place = self._units(), 0, 0
        while place < len(units) and (caret is None or at < caret):
            at += len(units[place])
            place += 1
        cursor.setPosition(place)
        self.setTextCursor(cursor)
        self._fit()

    @staticmethod
    def _write(cursor, template: str):
        cursor.beginEditBlock()                # 全部放完才算一次變動：放到一半時段落還沒有成對
        for kind, text in parse(template.replace("\n", " ")):
            if kind == "text":
                cursor.insertText(text, QTextCharFormat())
                continue
            form = QTextCharFormat()
            form.setObjectType(_TYPE)
            form.setProperty(_NAME, text)
            form.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.insertText(_OBJECT, form)
        cursor.setCharFormat(QTextCharFormat())
        cursor.endEditBlock()

    def _on_changed(self):
        """打出來的 [ ]、{title} 換成標籤；開頭或結尾被刪掉的段落，另一半也拿掉。"""
        if self._writing:
            return
        units, tags = self._units(), self._tag_places()
        stack, lonely = [], set()
        for place in tags:
            if units[place] == _OPEN:
                stack.append(place)
            elif units[place] == _CLOSE:
                lonely.add(place) if not stack else stack.pop()
        lonely |= set(stack)
        typed = "".join("\n" if place in tags else unit for place, unit in enumerate(units))
        if lonely or any(kind == "object" for kind, _text in parse(typed)):
            caret = self.textCursor().position()
            self.set_template("".join(unit for place, unit in enumerate(units) if place not in lonely),
                              sum(len(unit) for place, unit in enumerate(units[:caret]) if place not in lonely))
        self._note_step()
        self._fit()
        self.edited.emit()

    def _note_step(self):
        template = self.template()
        if not self._steps or template != self._steps[self._step][0]:
            del self._steps[self._step + 1:]
            self._steps.append((template, sum(len(unit) for unit in self._units()[:self.textCursor().position()])))
            self._step = len(self._steps) - 1

    def _go_to_step(self, direction: int):
        step = self._step + direction
        if 0 <= step < len(self._steps):
            self._step = step
            self.set_template(*self._steps[step])
            self.edited.emit()

    # ------------------------------------------------------------------ 插入

    def insert(self, name: str):
        """在游標的位置放一個變數。"""
        cursor = self.textCursor()
        self._write(cursor, "{" + name + "}")
        self.setTextCursor(cursor)
        self.setFocus()

    def insert_optional(self):
        """選起來的部分變成可省略的段落；沒有選就放一段空的，游標停在裡面。"""
        cursor = self.textCursor()
        inside = self._selected()
        self._write(cursor, _OPEN + inside + _CLOSE)
        if not inside:
            cursor.movePosition(QTextCursor.MoveOperation.Left)
        self.setTextCursor(cursor)
        self.setFocus()

    def _selected(self) -> str:
        cursor = self.textCursor()
        return "".join(self._units()[cursor.selectionStart():cursor.selectionEnd()])

    # 複製不走 createMimeDataFromSelection：Python 做的 QMimeData 留在剪貼簿裡，程式結束時會崩潰（PySide 6.10）

    def copy(self):
        if self.textCursor().hasSelection():
            QApplication.clipboard().setText(self._selected())

    def cut(self):
        self.copy()
        self.textCursor().removeSelectedText()

    def createMimeDataFromSelection(self):
        """拖曳選取的字：格式的文字。"""
        data = QMimeData()
        data.setText(self._selected())
        return data

    def insertFromMimeData(self, source):
        if source.hasText():
            cursor = self.textCursor()
            self._write(cursor, " ".join(source.text().split("\n")))
            self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.ignore()
            return
        keys = QKeySequence.StandardKey
        for key, action in ((keys.Undo, lambda: self._go_to_step(-1)), (keys.Redo, lambda: self._go_to_step(1)),
                            (keys.Copy, self.copy), (keys.Cut, self.cut)):
            if event.matches(key):
                action()
                return
        typed = event.text()
        if typed and typed.isprintable() and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier,
                                                                   Qt.KeyboardModifier.KeypadModifier):
            cursor = self.textCursor()
            cursor.insertText(typed, QTextCharFormat())    # 接在標籤後面、蓋掉標籤打的字不能帶著標籤的格式
            self.setTextCursor(cursor)
            return
        super().keyPressEvent(event)

    def inputMethodEvent(self, event):
        """中文輸入法打的字，同樣不能帶著標籤的格式。"""
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.removeSelectedText()
            self.setTextCursor(cursor)
        self.setCurrentCharFormat(QTextCharFormat())
        super().inputMethodEvent(event)

    def contextMenuEvent(self, event):
        menu, chosen = QMenu(self), self.textCursor().hasSelection()
        for entry in (("復原", lambda: self._go_to_step(-1), self._step > 0),
                      ("重做", lambda: self._go_to_step(1), self._step < len(self._steps) - 1), None,
                      ("剪下", self.cut, chosen), ("複製", self.copy, chosen),
                      ("貼上", self.paste, bool(QApplication.clipboard().text())), ("全選", self.selectAll, True)):
            if entry is None:
                menu.addSeparator()
                continue
            name, slot, usable = entry
            action = menu.addAction(name)
            action.triggered.connect(lambda _checked=False, slot=slot: slot())
            action.setEnabled(usable)
        menu.exec(event.globalPos())

    # ------------------------------------------------------------------ 樣子

    def _fit(self):
        frame = self.height() - self.viewport().height() if self.isVisible() else 2 * (S4 + 1)
        document = self.document()
        document.setTextWidth(max(1, self.viewport().width()))
        height = max(_LINE, round(document.size().height())) + S8 + frame       # 標籤和虛線在字的下面，最後一行要多留一點
        if height != self.height():
            self.setFixedHeight(height)
            self.height_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit()

    def _spans(self) -> list:
        """可省略的段落：（開頭的位置, 結尾之後的位置, 第幾層）。"""
        stack, spans = [], []
        for place, (unit, tag) in enumerate(self._pieces()):
            if tag and unit == _OPEN:
                stack.append(place)
            elif tag and unit == _CLOSE and stack:
                spans.append((stack.pop(), place + 1, len(stack)))
        return spans

    def paintEvent(self, event):
        super().paintEvent(event)
        layout = self.document().firstBlock().layout()
        if not layout.lineCount():
            return
        painter = QPainter(self.viewport())
        pen = QPen(QColor(active_tokens().edge), 1, Qt.PenStyle.DotLine)
        painter.setPen(pen)
        shift = -self.verticalScrollBar().value()
        for start, end, depth in self._spans():
            for number in range(layout.lineCount()):
                line = layout.lineAt(number)
                first, last = max(start, line.textStart()), min(end, line.textStart() + line.textLength())
                if first < last:
                    y = shift + line.y() + line.ascent() + _CHIP_H // 2 - depth * (FOCUS + 1)       # 外層的在下面
                    painter.drawLine(round(line.cursorToX(first)[0]), round(y), round(line.cursorToX(last)[0]), round(y))
        painter.end()

    def refresh_theme(self):
        self.viewport().update()
