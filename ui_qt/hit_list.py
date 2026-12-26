"""尋找結果的列表：每筆兩行（命中的那一行、在哪一章），樣子跟檢查清單的列一樣，只畫看得到的。

每一列寫什麼用到才算，記的是命中（re.Match），不是文字：五千筆換一次結果不用等。"""

import re

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QFrame, QListView, QStyle, QStyledItemDelegate

from . import i18n
from .finding_list import HIT, LINE_1, LINE_2, LINE_H, action_rect, paint_action, paint_meta, paint_pieces
from .finding_panel import FindingPanel
from .theme import R_SM, ROW, ROW_2, S8, S16, active_tokens
from .widgets import qcolor

_LINE_AROUND = 400         # 一列最多看命中前後幾個字（一行可能有上萬字）
_MARKER_DISPLAY = re.compile(r"[ \t　]*\[::[XxWwTt]?\]")


class _Hits(QAbstractListModel):
    """一頁的命中。每一列寫什麼用到才算。"""

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self.matches: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.matches)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"{''.join(text for text, _kind in self._view.pieces(index.row()))}，{self._view.place(index.row())}"
        return None


class _HitDelegate(QStyledItemDelegate):
    def sizeHint(self, _option, _index):
        return QSize(0, ROW_2)

    def paint(self, painter, option, index):
        self.parent().paint_hit(painter, option, index.row())


class HitList(QListView):
    """↑↓ 走每一筆，Enter、點兩下到本文。"""

    moved = Signal(int)                # 使用者移到第幾筆
    opened = Signal()                  # Enter、點兩下
    act_requested = Signal()           # 選取列上的「只取代這筆」

    def __init__(self, parent=None):
        super().__init__(parent)
        self.chapter_at = lambda _start: ""        # 本文的第幾個字在哪一章
        self.action = ""                           # 選取列上小按鈕的字；空的＝沒有
        self._shown: dict = {}                     # 第幾列 → （那一行的字, 哪一章）
        self._over_action = False
        self.setObjectName("findResults")
        self.setAccessibleName("尋找結果")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        i18n.skip(self)                            # 內容是書的字
        self._hits = _Hits(self)
        self.setModel(self._hits)
        self.setItemDelegate(_HitDelegate(self))
        self.verticalScrollBar().setSingleStep(ROW)

    def count(self) -> int:
        return len(self._hits.matches)

    def set_matches(self, matches: list):
        self._hits.beginResetModel()
        self._hits.matches, self._shown = matches, {}
        self._hits.endResetModel()

    def set_action(self, text: str):
        self.action = text
        self.viewport().update()

    def choose(self, row: int):
        """程式選到第幾筆（-1＝都不選），捲到看得見。"""
        index = self._hits.index(row) if row >= 0 else QModelIndex()
        self.setCurrentIndex(index)
        if index.isValid():
            self.scrollTo(index)
        else:
            self.clearSelection()

    # ---- 一列寫什麼

    def _texts(self, row: int) -> tuple:
        known = self._shown.get(row)
        if known is None:
            match = self._hits.matches[row]
            content, start, end = match.string, match.start(), match.end()
            first = max(content.rfind("\n", max(0, start - _LINE_AROUND), start) + 1, start - _LINE_AROUND, 0)
            last = content.find("\n", end, end + _LINE_AROUND)
            # 跟本文一樣隱藏 [::] 這類行尾標記（只是顯示，不影響搜尋與取代）
            before, found, after = (_MARKER_DISPLAY.sub("", text) for text in (
                content[first:start], content[start:min(end, start + _LINE_AROUND)], content[end:last if last >= 0 else end + _LINE_AROUND]))
            pieces = FindingPanel.near(before + found + after, len(before), len(before) + len(found), (found, HIT))
            known = self._shown[row] = pieces, self.chapter_at(start)
        return known

    def pieces(self, row: int) -> list:
        return self._texts(row)[0]

    def place(self, row: int) -> str:
        return self._texts(row)[1]

    # ---- 畫

    def _action_box(self, row: int, top: int) -> QRect:
        if not self.action or row != self.currentIndex().row():
            return QRect()
        return action_rect(self, self.viewport().width(), top, self.action)

    def paint_hit(self, painter, option, row: int):
        tokens, top, width = active_tokens(), option.rect.top(), self.viewport().width()
        current = bool(option.state & QStyle.StateFlag.State_Selected)
        fill = tokens.sel if current else tokens.control if option.state & QStyle.StateFlag.State_MouseOver else None
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        if fill is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(fill))
            painter.drawRoundedRect(QRectF(S8, top, width - S8, ROW_2), R_SM, R_SM)
        right = width - S8
        paint_pieces(painter, self, self.pieces(row), QRect(S16, top + LINE_1, right - S16, LINE_H), current)
        box = self._action_box(row, top)
        if not box.isEmpty():
            paint_action(painter, self, box, self.action, self._over_action)
            right = box.left() - S8
        paint_meta(painter, self, self.place(row), QRect(S16, top + LINE_2, right - S16, LINE_H))
        painter.restore()

    # ---- 滑鼠、鍵盤

    def _on_action(self, spot) -> bool:
        index = self.currentIndex()
        return index.isValid() and self._action_box(index.row(), self.visualRect(index).top()).contains(spot)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        over = self._on_action(event.position().toPoint())
        if over != self._over_action:
            self._over_action = over
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
            self.viewport().update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._on_action(event.position().toPoint()):
            self.act_requested.emit()
            return
        super().mousePressEvent(event)
        index = self.indexAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and index.isValid():
            self.moved.emit(index.row())

    def mouseDoubleClickEvent(self, event):
        if self._on_action(event.position().toPoint()):
            self.act_requested.emit()              # 連點小按鈕：每一下都算
        elif self.indexAt(event.position().toPoint()).isValid():
            self.opened.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.opened.emit()
            return
        before = self.currentIndex().row()
        super().keyPressEvent(event)
        now = self.currentIndex().row()
        if now != before and now >= 0:
            self.moved.emit(now)

    def focus_rect(self) -> QRect:
        return self.rect()

    def refresh_theme(self):
        self.viewport().update()
