"""本文上的校對標記：紅筆標在字上，理由寫在右側的旁註欄；欄窄的時候收成行尾一個字的紅章。

全部是疊上去畫的，本文一個字、一個格式都不動：選取、複製、復原、行數、匯出都跟沒有標記時一樣，只畫看得到的那幾行，
標記再多也不影響打字和捲動。每次重畫才問來源（FindingPanel.marks_on）那一行有什麼，勾選、選到哪一筆、本文多一行少一行
都不用另外通知位置；那一行的字跟掃描時不一樣就不畫。"""

import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QApplication, QPushButton, QToolTip, QWidget

from . import i18n
from .text_positions import PositionMap
from .theme import CTL_XS, FS_SM, LINE, NOTE_COLUMN, NOTE_FONTS, NOTE_PX, R_SM, S4, S8, S24, active_tokens

_LINE_H = CTL_XS                       # 旁註一行多高：跟按鈕同高，也跟 100% 時的本文行高一樣
_RULE = S24 + S8                       # 旁註前面那條線多長
_STRIKE = 1.5                          # 刪除線的粗細
_FAINT = 0.62                          # 沒勾選的虛線多淡
_WAVE = 3.0                            # 波浪線半個波多寬


@dataclass
class Mark:
    """某一行上的一處標記。"""

    source: object                     # 哪一張清單
    item: object                       # 哪一筆（checks.Finding）
    line: str                          # 掃描時那一行的字；現在不一樣就不畫
    style: str                         # 下面幾種
    spans: tuple                       # 這一行的哪幾段（起, 迄），Python 位置；空的＝整行，起＝迄＝在那裡補字
    on: bool                           # 會被處理（勾著），或要使用者自己處理的：旁註寫出來
    current: bool                      # 清單選到的這一筆：整行黃底，旁註有按鈕
    note: str = ""                     # 旁註；連續好幾行的只寫在第一行
    button: str = ""
    stamp: str = ""                    # 紅章的一個字

    CUT, MAYBE, WAVE, JOIN, NOTE = "cut", "maybe", "wave", "join", "note"
    # 劃掉（補字的地方是插入號）；淡紅虛線（找到但沒勾）；波浪線（從這裡分段、需手動處理）；行尾劃掉的 ↵（下一行接上來）；
    # 字上不畫、只有旁註（章節標題旁的「移到第 400 章後面」「沒有正文」）


@dataclass
class _Note:
    """旁註欄的一則：同一行的幾處合在一起。"""

    marks: list
    text: str
    top: float
    height: float
    current: bool
    faint: bool                        # 選到但沒勾的：次要字色、虛線


def wave_path(left: float, right: float, y: float) -> QPainterPath:
    """波浪線（說明視窗的範例也用）。"""
    path = QPainterPath(QPointF(left, y))
    x, up = left, True
    while x < right:
        step = min(_WAVE, right - x)
        path.quadTo(QPointF(x + step / 2, y + (-_WAVE if up else _WAVE) / 1.5), QPointF(x + step, y))
        x, up = x + step, not up
    return path


class ProofMarks(QWidget):
    """自己是右側的旁註欄（放在本文右邊的留白裡），也替本文畫上去的標記（Editor.set_overlay）。

    sources 的每一個要有：marks_on(行號) → [Mark]、has_marks()。"""

    picked = Signal(object, object)    # 點了旁註、紅章：（哪一張清單, 哪一筆）
    acted = Signal(object, object)     # 按了旁註的按鈕
    room_changed = Signal()            # 要不要讓出旁註欄可能變了

    def __init__(self, editor, parent=None):
        super().__init__(parent or editor)
        self._editor = editor
        self._sources: list = []
        self._on = True
        self.current_source = None     # 開著的那一張清單：同一行有好幾處時它的排前面，也只有它的那一筆算「目前」
        self._notes: list = []
        self._layouts: dict = {}       # （旁註的字, 寬度）→ 分好行的
        self._hover = None
        self._pressed = None
        self.setMouseTracking(True)
        self.setAccessibleName("旁註")
        i18n.skip(self)                # 旁註在畫的時候轉繁簡
        self._button = QPushButton(self)
        self._button.setProperty("ctl", "xs")
        self._button.clicked.connect(self._act)
        self._button.hide()
        editor.set_overlay(self)
        editor.updateRequest.connect(self._on_text_moved)
        editor.port_changed.connect(self._place)
        self.hide()

    # ------------------------------------------------------------------ 內容

    def set_sources(self, sources: list):
        self._sources = list(sources)
        self.refresh()

    def set_on(self, on: bool):
        """「顯示」選單的校對標記。"""
        self._on = on
        self.refresh()

    def wants_room(self) -> bool:
        return self._on and any(source.has_marks() for source in self._sources)

    def refresh(self):
        """勾選、選到的那一筆、檢查結果變了：重畫。"""
        self.room_changed.emit()
        self.setVisible(self.wants_room())
        self._place()
        self._editor.viewport().update()

    def _marks(self, block) -> list:
        """這一段現在該畫的標記。"""
        found, row, text = [], block.blockNumber(), None
        for source in self._sources:
            for mark in source.marks_on(row):
                if text is None:
                    text = block.text()
                if mark.line == text:
                    mark.current = mark.current and source is self.current_source
                    found.append(mark)
        return found

    def _marked_blocks(self, clip: QRect):
        if self._on and self._sources:
            for block, origin in self._editor.visible_blocks(clip):
                marks = self._marks(block)
                if marks:
                    yield block, origin, marks

    # ------------------------------------------------------------------ 畫在本文上

    def paint_under(self, painter, clip: QRect):
        """目前這一筆的黃底，在字的下面。"""
        inner = round(self._editor.document().documentMargin())
        width = self._editor.viewport().width() - inner          # 右邊跟旁註的線接在一起
        for block, origin, marks in self._marked_blocks(clip):
            if any(mark.current for mark in marks):
                height = self._editor.blockBoundingRect(block).height()
                painter.fillRect(QRectF(inner, origin.y(), width, height), QColor(active_tokens().hit))

    def paint_over(self, painter, clip: QRect):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        metrics = self._editor.fontMetrics()
        strike = metrics.strikeOutPos() / max(1, metrics.ascent())
        for block, origin, marks in self._marked_blocks(clip):
            positions = PositionMap(block.text())
            whole = any(mark.style == Mark.CUT and not mark.spans for mark in marks)
            for mark in marks:
                if whole and mark.style == Mark.MAYBE:         # 整行已經劃掉了，另一組沒勾的虛線只會看起來更亂
                    continue
                self._paint_mark(painter, block, origin, mark, positions, strike)

    def _paint_mark(self, painter, block, origin, mark, positions, strike: float):
        if mark.style == Mark.NOTE:
            return
        text = mark.line
        color = QColor(active_tokens().mark)
        layout = block.layout()
        if mark.style == Mark.JOIN:
            line = layout.lineAt(layout.lineCount() - 1)
            left = origin.x() + line.cursorToX(positions.to_qt(len(text)))[0] + S4
            baseline = origin.y() + line.y() + line.ascent()
            painter.setFont(self._editor.font())
            painter.setPen(color)
            painter.drawText(QPointF(left, baseline), "↵")
            wide = QFontMetrics(self._editor.font()).horizontalAdvance("↵")
            painter.fillRect(QRectF(left, baseline - line.ascent() * strike, wide, _STRIKE), color)
            return
        if mark.style == Mark.MAYBE:
            color.setAlphaF(_FAINT)
        if not mark.spans and not text:            # 整段要刪的裡面有空行：沒有字可以劃，不能當成補字
            return
        for start, end in mark.spans or ((len(text) - len(text.lstrip()), len(text.rstrip())),):
            self._paint_span(painter, layout, origin, mark.style, positions.to_qt(start), positions.to_qt(end), color, strike)

    def _paint_span(self, painter, layout, origin, style: str, first: int, last: int, color, strike: float):
        if first == last:                  # 補字：插入號標在兩個字之間
            line = layout.lineForTextPosition(first)
            at = origin.x() + line.cursorToX(first)[0]
            foot = min(origin.y() + line.y() + line.ascent() + S4, origin.y() + line.y() + line.height() - LINE)
            painter.setPen(QPen(color, _STRIKE))
            painter.drawPolyline([QPointF(at - S4, foot), QPointF(at, foot - S8), QPointF(at + S4, foot)])
            return
        for number in range(layout.lineCount()):
            line = layout.lineAt(number)
            begin, stop = max(first, line.textStart()), min(last, line.textStart() + line.textLength())
            if begin >= stop:
                continue
            left, right = origin.x() + line.cursorToX(begin)[0], origin.x() + line.cursorToX(stop)[0]
            baseline = origin.y() + line.y() + line.ascent()
            below = min(baseline + S4, origin.y() + line.y() + line.height() - LINE)
            if style == Mark.CUT:
                painter.fillRect(QRectF(left, baseline - line.ascent() * strike, right - left, _STRIKE), color)
            elif style == Mark.MAYBE:
                painter.setPen(QPen(color, LINE, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(left, below), QPointF(right, below))
            else:
                painter.setPen(QPen(color, LINE))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(wave_path(left, right, below - LINE))

    # ------------------------------------------------------------------ 旁註欄的位置

    def _wide(self) -> bool:
        """放得下整欄旁註；放不下的收成紅章。"""
        return self.width() >= NOTE_COLUMN

    def _place(self):
        """跟文字區右邊的留白同一塊。"""
        port = self._editor.viewport().geometry()
        self.setGeometry(port.right() + 1, port.top(), self._editor.viewportMargins().right(), port.height())
        self._arrange()

    def _on_text_moved(self, _rect, _dy):
        """捲動、打字：本文那幾行換了位置。"""
        if self.isVisible():
            self._arrange()

    def _font(self) -> QFont:
        font = QFont()
        font.setFamilies(list(NOTE_FONTS))
        font.setPixelSize(NOTE_PX)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        return font

    def _text_left(self) -> int:
        """旁註的字從哪裡開始：本文右緣（文字區自己還有一點留白）加上那條線。"""
        return _RULE + S8 - round(self._editor.document().documentMargin())

    def _arrange(self):
        """現在看得到哪幾則、各放在哪裡；擠在一起的往下排。"""
        self._notes = []
        if not self.isHidden():
            wide, bottom = self._wide(), float("-inf")
            for block, origin, marks in self._marked_blocks(self._editor.viewport().rect()):
                note = self._make_note(marks)
                if note is None:
                    continue
                line = block.layout().lineAt(0)
                note.top = max(origin.y() + line.y() + (line.height() - _LINE_H) / 2, bottom)
                if wide:
                    note.height = self._note_box(note).height()
                bottom = note.top + note.height
                self._notes.append(note)
        self._place_button()
        self.update()

    def _make_note(self, marks) -> _Note | None:
        """同一行合成一則，照清單裡的順序接起來；沒勾的不寫，除非是目前這一筆。"""
        noted = [mark for mark in marks if mark.note and (mark.on or mark.current)]
        if not noted:
            return None
        first = sorted(noted, key=lambda mark: (not mark.current, mark.source is not self.current_source))
        text = "；".join(dict.fromkeys(i18n.T(mark.note) for mark in noted))
        return _Note(first, text, 0, _LINE_H, first[0].current, not any(mark.on for mark in noted))

    def _button_width(self, note) -> int:
        if not note.current or not note.marks[0].button:
            return 0
        font = QFont(self._button.font())
        font.setPixelSize(FS_SM)
        return QFontMetrics(font).horizontalAdvance(i18n.T(note.marks[0].button)) + 2 * S8

    def _note_room(self, note) -> int:
        button = self._button_width(note)
        return max(1, self.width() - S8 - self._text_left() - (button + S8 if button else 0))

    def _note_box(self, note) -> QRectF:
        """旁註的字佔的範圍。"""
        text = self._laid_out(note.text, self._note_room(note))
        wide = max(text.lineAt(index).naturalTextWidth() for index in range(text.lineCount()))
        return QRectF(self._text_left(), note.top, math.ceil(wide), max(_LINE_H, math.ceil(text.boundingRect().height())))

    def _laid_out(self, text: str, room: int) -> QTextLayout:
        """旁註的字照寬度分好行。drawText 的換行旗標會在標點前面斷開，右括號單獨掉到下一行。"""
        layout = self._layouts.get((text, room))
        if layout is None:
            layout = QTextLayout(text, self._font())
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)
            layout.beginLayout()
            top = 0.0
            while (line := layout.createLine()).isValid():
                line.setLineWidth(room)
                line.setPosition(QPointF(0, top))
                top += line.height()
            layout.endLayout()
            if len(self._layouts) > 200:         # 只有看得到的那幾則會用到
                self._layouts.clear()
            self._layouts[text, room] = layout
        return layout

    def _place_button(self):
        """單筆的按鈕只在目前這一筆的旁註後面；標了好幾行的（重複章節）在有按鈕的那一則。"""
        note = self._acting_note() if self._wide() else None
        width = self._button_width(note) if note is not None else 0
        if not width:
            self._button.hide()
            return
        self._button.setText(i18n.T(note.marks[0].button))
        self._button.setGeometry(round(self._note_box(note).right()) + S8, round(note.top), width, CTL_XS)
        self._button.show()

    # ------------------------------------------------------------------ 畫旁註

    def paintEvent(self, _event):
        if not self._notes:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font())
        for note in self._notes:
            self._paint_note(painter, note) if self._wide() else self._paint_stamp(painter, note)
        painter.end()

    def _paint_note(self, painter, note):
        tokens = active_tokens()
        color = QColor(tokens.sub if note.faint else tokens.mark)
        left = self._text_left()
        y = note.top + _LINE_H / 2
        painter.setPen(QPen(QColor(tokens.edge) if note.faint else color, LINE,
                            Qt.PenStyle.DashLine if note.faint else Qt.PenStyle.SolidLine))
        painter.drawLine(QPointF(0, y), QPointF(left - S8, y))
        box = self._note_box(note)
        painter.setPen(color)
        room = self._note_room(note)
        text = self._laid_out(note.text, room)
        text.draw(painter, QPointF(box.left(), box.top() + (box.height() - text.boundingRect().height()) / 2))
        if self._hover is note.marks[0].item:
            painter.fillRect(QRectF(box.left(), box.bottom() - LINE, box.width(), LINE), color)

    def _stamp_box(self, note) -> QRectF:
        return QRectF(S8 - round(self._editor.document().documentMargin()), note.top, CTL_XS, CTL_XS)

    def _paint_stamp(self, painter, note):
        """紅章：目前這一筆是實心。"""
        tokens = active_tokens()
        box = self._stamp_box(note)
        half = LINE / 2
        edge = QColor(tokens.mark)
        edge.setAlphaF(0.45)
        painter.setPen(QPen(edge, LINE))
        painter.setBrush(QColor(tokens.mark if note.current else tokens.sheet if self._hover is note.marks[0].item else tokens.paper))
        painter.drawRoundedRect(box.adjusted(half, half, -half, -half), R_SM, R_SM)
        painter.setPen(QColor(tokens.paper if note.current else tokens.mark))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, i18n.T(note.marks[0].stamp))

    # ------------------------------------------------------------------ 滑鼠：旁註以外的地方當作本文的留白

    def _note_at(self, spot) -> _Note | None:
        point = QPointF(spot)
        for note in self._notes:
            box = self._note_box(note).adjusted(-_RULE - S8, 0, 0, 0) if self._wide() else self._stamp_box(note)
            if box.contains(point):
                return note
        return None

    def mouseMoveEvent(self, event):
        note = self._note_at(event.position())
        item = note.marks[0].item if note is not None else None
        if item is not self._hover:
            self._hover = item
            self.setCursor(Qt.CursorShape.PointingHandCursor if item is not None else Qt.CursorShape.ArrowCursor)
            self.update()
        if note is None and self._pressed is None:
            event.ignore()

    def mousePressEvent(self, event):
        note = self._note_at(event.position()) if event.button() == Qt.MouseButton.LeftButton else None
        self._pressed = note.marks[0] if note is not None else None
        if note is None:
            event.ignore()

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if pressed is None:
            event.ignore()
            return
        note = self._note_at(event.position())
        if note is not None and note.marks[0].item is pressed.item:
            self.picked.emit(pressed.source, pressed.item)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def wheelEvent(self, event):
        QApplication.sendEvent(self._editor.viewport(), event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover = None
        self.update()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            note = None if self._wide() else self._note_at(event.pos())       # 紅章只有一個字：完整的寫在提示
            if note is not None:
                QToolTip.showText(event.globalPos(), note.text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def _acting_note(self) -> _Note | None:
        return next((note for note in self._notes if note.current and note.marks[0].button), None)

    def _act(self):
        note = self._acting_note()
        if note is not None:
            self.acted.emit(note.marks[0].source, note.marks[0].item)

    def refresh_theme(self):
        self._arrange()
