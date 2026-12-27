"""目錄：部、卷、章和缺章列，一列自己畫；捲動時目前的卷標題固定在上緣。

「目前位置」（set_place：本文正在看的那一章）和「選取」（Qt 的選取：複製、剪下、只檢查選取的章都看它）是兩件事，
畫法也不同；什麼時候要讓選取跟著目前位置走由主視窗決定（見 window_place.py）。
缺章列是真的一列（螢幕報讀讀得到），但不能選取、鍵盤會跳過，也不算任何章節操作的對象：
走訪目錄一律用 toc_ops.tree_children，它會跳過缺章列。

目錄每次重建，舊的項目就整批刪掉，而重建和下一次重畫之間隔多久不一定：跨過一次事件還要用的項目，
用 QPersistentModelIndex 記（刪掉之後自己變成無效），不要握著 QTreeWidgetItem。"""

from PySide6.QtCore import (
    QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QPersistentModelIndex, QPoint, QRect, QRectF, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QApplication, QToolTip, QTreeWidget, QTreeWidgetItem, QWidget

from . import fonts, i18n, icons
from .theme import (
    CTL_XS, FS, FS_SM, IMAGE_PX, LINE, NOTE_FONTS, NOTE_PX, R_SM, ROW, S4, S8, S12, S16, S24, UI_STRONG, active_tokens,
    blend,
)
from .widgets import qcolor

_MOVES = {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End,
          Qt.Key.Key_Left, Qt.Key.Key_Right}
_MARK = 12                 # 缺章的插入號
_PICKED = 0.55             # 多選的底色：選取色疊幾成


def _role(offset: int):
    return Qt.ItemDataRole.UserRole + offset


class TocTree(QTreeWidget):
    PART_ROLE = _role(41)       # 部：小一級的次要字
    FOLD_ROLE = _role(42)       # 部的分隔列：沒有子項目，但有箭頭可以摺疊
    GAP_ROLE = _role(43)        # 缺章列
    COUNT_ROLE = _role(44)      # 右邊的字數（文字），沒有就不寫
    VOLUME_ROLE = _role(45)     # 卷（底下沒有章的也是）

    navigated = Signal(object)          # 用鍵盤移到這一項：本文跟著跳，焦點留在目錄
    text_requested = Signal()           # Enter、點兩下章：到本文
    ends_requested = Signal(bool)       # Ctrl+Home／End：True＝最後面
    gap_clicked = Signal(object)        # 點了缺章列

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = QPersistentModelIndex()
        self._place = None              # 只拿來比對是不是同一項，不讀它的內容
        self._picked = 0                # 選了幾項
        self._pressed = None            # 按在缺章列、箭頭上，還沒放開
        self._empty_text = ""           # 一項都沒有時寫什麼
        self.setMouseTracking(True)
        self.setIndentation(0)          # 縮排、箭頭都自己畫、自己判斷點在哪裡
        self._pinned = _PinnedVolume(self)
        self._pin_timer = QTimer(self)
        self._pin_timer.setSingleShot(True)
        self._pin_timer.setInterval(0)
        self._pin_timer.timeout.connect(self._update_pin)

    # ------------------------------------------------------------------ 內容

    def add_gap(self, parent, position: int, text: str) -> QTreeWidgetItem:
        """在 parent（None＝最上層）的第 position 項插一列缺章。"""
        item = QTreeWidgetItem([text])
        item.setData(0, self.GAP_ROLE, True)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        if parent is None:
            self.insertTopLevelItem(position, item)
        else:
            parent.insertChild(position, item)
        return item

    def remove_gaps(self, items):
        """拿掉缺章列（換了章號檢查方式，要重新插）。"""
        self._pressed = None
        for item in items:
            parent = item.parent()
            if parent is not None:
                parent.removeChild(item)
            else:
                self.takeTopLevelItem(self.indexOfTopLevelItem(item))

    def set_empty_text(self, text: str):
        self._empty_text = text
        self.viewport().update()

    @classmethod
    def is_gap(cls, item) -> bool:
        return bool(item.data(0, cls.GAP_ROLE))

    @classmethod
    def _is_folder(cls, index) -> bool:
        """有箭頭的列。"""
        return bool(index.data(cls.FOLD_ROLE)) or index.model().hasChildren(index)

    # ------------------------------------------------------------------ 目前位置、選取

    def set_place(self, item):
        """本文正在看的那一章；收在摺起來的卷裡時由主視窗換成看得到的那一卷。None＝沒有。"""
        if item is not self._place:
            self._place = item
            self._repaint_rows()

    def place(self):
        return self._place

    def clear(self):
        self._place = None
        self._pressed = None
        self._hover = QPersistentModelIndex()
        self._pinned.show_for(None)
        # Qt 一項一項刪，每刪掉一次目前項目就換到下一項、自動捲過去：上萬章的目錄光捲動就要好幾秒
        self.setAutoScroll(False)
        super().clear()
        self.setAutoScroll(True)
        self._pin_timer.start()

    def setCurrentItem(self, item, column: int = 0, command=None):
        """只選這一項。Qt 沒有指定時會看鍵盤上按著什麼：按著 Ctrl（Ctrl+Home、Ctrl＋滾輪）由程式換目前項目，會變成加選。"""
        if command is None:
            command = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        super().setCurrentItem(item, column, command)

    def set_current(self, item):
        """選到 item，不捲動、不展開收起來的卷，也不當成使用者的操作。"""
        self.setAutoScroll(False)
        blocked = self.blockSignals(True)
        try:
            self.setCurrentItem(item)
        finally:
            self.blockSignals(blocked)
            self.setAutoScroll(True)

    def select_chapters(self):
        """Ctrl+A：全部的章（收起來的卷裡的也算），不含卷、部。"""
        chosen = QItemSelection()
        model = self.model()

        def collect(parent):
            start = None
            count = model.rowCount(parent)
            for row in range(count + 1):
                index = model.index(row, 0, parent) if row < count else QModelIndex()
                chapter = row < count and not self._is_folder(index) and not index.data(self.VOLUME_ROLE)
                if chapter and start is None:
                    start = row
                elif not chapter and start is not None:
                    chosen.select(model.index(start, 0, parent), model.index(row - 1, 0, parent))
                    start = None
                if row < count and model.hasChildren(index):
                    collect(index)

        collect(QModelIndex())
        self.selectionModel().select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect
                                     | QItemSelectionModel.SelectionFlag.Rows)

    def selectionChanged(self, selected, deselected):
        super().selectionChanged(selected, deselected)
        self._picked = len(self.selectedIndexes())
        self._repaint_rows()

    def _repaint_rows(self):
        self.viewport().update()
        self._pinned.update()

    # ------------------------------------------------------------------ 位置

    @staticmethod
    def _depth(index) -> int:
        depth, index = 0, index.parent()
        while index.isValid():
            depth, index = depth + 1, index.parent()
        return depth

    def _arrow_box(self, index, top: int) -> QRect:
        return QRect(S16 + S12 * self._depth(index), top + (ROW - CTL_XS) // 2, CTL_XS, CTL_XS)

    def _text_left(self, index) -> int:
        """這一列的字從哪裡開始：章在 32，卷、部的名稱在箭頭右邊。"""
        depth = self._depth(index)
        if self._is_folder(index) or index.data(self.VOLUME_ROLE):
            return S16 + CTL_XS + 2 * LINE + S12 * depth
        return S8 + S24 + S12 * max(0, depth - 1)

    def _row_box(self, index, top: int) -> tuple:
        """（底色的範圍, 圓角）：卷是整條，其他左邊留一點。"""
        width = self.viewport().width()
        volume = (self._is_folder(index) or index.data(self.VOLUME_ROLE)) and not index.data(self.PART_ROLE)
        return (QRectF(0, top, width, ROW), 0) if volume else (QRectF(S8, top, width - S8, ROW), R_SM)

    # ------------------------------------------------------------------ 畫

    def drawRow(self, painter, option, index):
        self.paint_row(painter, option.rect.top(), index, self._hover == index)

    def drawBranches(self, painter, rect, index):
        pass                            # 箭頭跟字一起畫

    def paint_row(self, painter, top: int, index, hovered: bool):
        tokens = active_tokens()
        item = self.itemFromIndex(index)
        gap, part = index.data(self.GAP_ROLE), index.data(self.PART_ROLE)
        folder = self._is_folder(index)
        here = item is self._place
        picked = not gap and self.selectionModel().isSelected(index)
        # 只選一項、又不是目前位置（在別章上按右鍵）：選到的那一項用選取色，目前位置只留框線
        many = self._picked > 1
        alone = here and not picked and self._picked > 0
        fill = outline = None
        if picked and many and not here:
            fill = blend(tokens.sel, tokens.sheet, _PICKED)
        elif picked or (here and not alone):
            fill = tokens.sel
        elif hovered:
            fill = tokens.control
        if alone:
            outline = tokens.edge
        elif picked and here and many:
            outline = tokens.key
        box, radius = self._row_box(index, top)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if fill is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(fill))
            painter.drawRoundedRect(box, radius, radius)
        if outline is not None:
            half = LINE / 2
            painter.setPen(QPen(QColor(outline), LINE))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(half, half, -half, -half), radius, radius)
        if folder:
            box_ = self._arrow_box(index, top)
            # 範圍剛好是圖示的大小：給整格的話，高解析度螢幕上 Qt 會把圖放大，箭頭有鋸齒
            arrow = QRect(box_.left() + (CTL_XS - IMAGE_PX) // 2, box_.top() + (CTL_XS - IMAGE_PX) // 2, IMAGE_PX, IMAGE_PX)
            icons.make_icon("chevron-down" if self.isExpanded(index) else "chevron-right", tokens.ink,
                            IMAGE_PX).paint(painter, arrow)
        left, right = self._text_left(index), self.viewport().width() - S12
        font = self.row_font(index, bold=picked or here)
        painter.setFont(font)
        if gap:
            icons.make_icon("insert-mark", tokens.mark, _MARK).paint(
                painter, QRect(left, top + (ROW - _MARK) // 2, _MARK, _MARK))
            left += _MARK + S4
        count = index.data(self.COUNT_ROLE)
        if count and not gap:
            small = QFont(self.font())
            small.setPixelSize(FS_SM)
            wide = QFontMetrics(small).horizontalAdvance(count)
            painter.save()
            painter.setFont(small)
            painter.setPen(QColor(tokens.sub))
            painter.drawText(QRect(right - wide, top, wide, ROW), Qt.AlignmentFlag.AlignVCenter, count)
            painter.restore()
            right -= wide + S8
        brush = index.data(Qt.ItemDataRole.ForegroundRole)
        color = QColor(tokens.mark if gap else tokens.sub if part else tokens.ink) if brush is None else brush.color()
        if fill == tokens.sel and color == QColor(tokens.pencil):
            color = QColor(tokens.pencil_on_sel)
        painter.setPen(color)
        text = painter.fontMetrics().elidedText(index.data(), Qt.TextElideMode.ElideRight, max(0, right - left))
        painter.drawText(QRect(left, top, max(0, right - left), ROW),
                         Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine, text)
        painter.restore()

    def row_font(self, index, bold: bool = False) -> QFont:
        """部小一級、卷半粗、目前這一章和選到的半粗、預覽斜體、缺章用旁註的楷體。"""
        font = QFont(index.data(Qt.ItemDataRole.FontRole) or self.font())
        font.setHintingPreference(fonts.hinting())
        if index.data(self.GAP_ROLE):
            font.setFamilies(list(NOTE_FONTS))
            font.setPixelSize(NOTE_PX - LINE)
            return font
        part = index.data(self.PART_ROLE)
        font.setPixelSize(FS_SM if part else FS)
        if bold or (not part and (self._is_folder(index) or index.data(self.VOLUME_ROLE))):
            font.setWeight(QFont.Weight(UI_STRONG))
        return font

    def _text_cut(self, index) -> bool:
        """名稱放不下、被截掉了。"""
        left, right = self._text_left(index), self.viewport().width() - S12
        count = index.data(self.COUNT_ROLE)
        if count:
            small = QFont(self.font())
            small.setPixelSize(FS_SM)
            right -= QFontMetrics(small).horizontalAdvance(count) + S8
        return QFontMetrics(self.row_font(index)).horizontalAdvance(index.data()) > right - left

    # ------------------------------------------------------------------ 滑鼠

    def _set_hover(self, index):
        if self._hover != index:
            self._hover = QPersistentModelIndex(index)
            self.viewport().update()
            # 其他列維持箭頭游標（清單），缺章列是連結
            gap = index.isValid() and index.data(self.GAP_ROLE)
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if gap else Qt.CursorShape.ArrowCursor)

    def mouseMoveEvent(self, event):
        self._set_hover(self.indexAt(event.position().toPoint()))
        if self._pressed is None:
            super().mouseMoveEvent(event)

    def _hit(self, spot: QPoint):
        """按在缺章列上：（"gap", 項目）；按在箭頭上：（"arrow", 項目）；其他是 None。"""
        index = self.indexAt(spot)
        if not index.isValid():
            return None
        if index.data(self.GAP_ROLE):
            return "gap", self.itemFromIndex(index)
        if self._is_folder(index) and self._arrow_box(index, self.visualRect(index).top()).contains(spot):
            return "arrow", self.itemFromIndex(index)
        return None

    def mousePressEvent(self, event):
        self._pressed = self._hit(event.position().toPoint())
        if self._pressed is None:
            super().mousePressEvent(event)
        elif self._pressed[0] == "arrow" and event.button() == Qt.MouseButton.LeftButton:
            self.toggle(self._pressed[1])

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        if pressed is None:
            super().mouseReleaseEvent(event)
        elif pressed[0] == "gap" and event.button() == Qt.MouseButton.LeftButton \
                and self._hit(event.position().toPoint()) == pressed:
            self.gap_clicked.emit(pressed[1])

    def mouseDoubleClickEvent(self, event):
        self._pressed = self._hit(event.position().toPoint())
        if self._pressed is not None:
            if self._pressed[0] == "arrow":
                self.toggle(self._pressed[1])       # 連點箭頭：每一下都算
            return
        super().mouseDoubleClickEvent(event)
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and event.button() == Qt.MouseButton.LeftButton and not self._is_folder(index):
            self.text_requested.emit()

    def toggle(self, item):
        item.setExpanded(not item.isExpanded())

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QEvent.Type.Leave:
            self._set_hover(QModelIndex())
        elif kind == QEvent.Type.ToolTip:
            index = self.indexAt(event.pos())
            if index.isValid() and not index.data(Qt.ItemDataRole.ToolTipRole):
                if self._text_cut(index):
                    QToolTip.showText(event.globalPos(), index.data(), self.viewport(), self.visualRect(index))
                else:
                    QToolTip.hideText()
                return True
        return super().viewportEvent(event)

    def itemAt(self, *spot):
        """固定在上緣的卷標題蓋住的地方，算那一卷。"""
        point = spot[0] if len(spot) == 1 else QPoint(*spot)
        pinned = self.pinned_item()
        if pinned is not None and 0 <= point.y() < ROW:
            return pinned
        return super().itemAt(point)

    # ------------------------------------------------------------------ 鍵盤

    def keyPressEvent(self, event):
        key = event.key()
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        plain = modifiers == Qt.KeyboardModifier.NoModifier
        control = modifiers == Qt.KeyboardModifier.ControlModifier
        if plain and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.text_requested.emit()
        elif control and key == Qt.Key.Key_A:
            self.select_chapters()
        elif control and key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.ends_requested.emit(key == Qt.Key.Key_End)
        elif plain and key == Qt.Key.Key_Space:
            pass                        # Qt 的空白鍵會改選取：目錄沒有要勾的東西
        else:
            before = self.currentItem()
            super().keyPressEvent(event)
            current = self.currentItem()
            if plain and key in _MOVES and current is not None and current is not before:
                self.navigated.emit(current)

    # ------------------------------------------------------------------ 固定在上緣的卷標題

    def shows(self, item) -> bool:
        """這一項現在看得到：沒有收在卷、部裡，沒有捲到畫面外，也沒有被固定的卷標題蓋住。"""
        pin = self._wanted_pin()
        if item is pin:
            return True
        rect = self.visualItemRect(item)
        return not rect.isEmpty() and (ROW if pin else 0) <= rect.center().y() < self.viewport().height()

    def _wanted_pin(self):
        """畫面最上面那一列所屬的卷；那一列就是卷標題、或不在任何卷裡時不用固定。"""
        index = self.indexAt(QPoint(1, 1))
        parent = index.parent()
        if not parent.isValid() or index.model().hasChildren(index):
            return None
        return self.itemFromIndex(parent)

    def _update_pin(self):
        self._pinned.show_for(self._wanted_pin())

    def pinned_item(self):
        return self._pinned.item()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self._update_pin()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_pin()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._empty_text and not self.topLevelItemCount():
            painter = QPainter(self.viewport())
            font = QFont(self.font())
            font.setPixelSize(FS_SM)
            painter.setFont(font)
            painter.setPen(QColor(active_tokens().sub))
            painter.drawText(self.viewport().rect().adjusted(S16, 0, -S8, 0), Qt.TextFlag.TextWordWrap, i18n.T(self._empty_text))
            painter.end()
        # 展開、摺疊、換了內容之後第一列可能不一樣：畫完再換，不在畫的途中動元件
        if self._wanted_pin() is not self.pinned_item():
            self._pin_timer.start()

    def scrollTo(self, index, hint=QTreeWidget.ScrollHint.EnsureVisible):
        super().scrollTo(index, hint)
        # 剛好停在最上面的那一列會被固定的卷標題蓋住：多捲一列（一列跟標題一樣高）
        if self._wanted_pin() is not None and self.visualRect(index).top() < ROW and index.parent().isValid():
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - 1)

    def refresh_theme(self):
        self._repaint_rows()


class _PinnedVolume(QWidget):
    """疊在目錄上緣的一條：跟目錄裡的卷標題同一個樣子，下緣多一條線。掛在目錄上、不掛在捲動的內容上，才不會跟著捲走。"""

    def __init__(self, tree: TocTree):
        super().__init__(tree)
        self._tree = tree
        self._index = QPersistentModelIndex()        # 固定的是哪一卷；目錄清掉之後自己變成無效
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)        # 滑進、滑出 Qt 自己會重畫
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(tree.customContextMenuRequested.emit)
        self.hide()

    def item(self):
        """固定的那一卷；沒有、或那一卷已經不在了是 None。"""
        return self._tree.itemFromIndex(QModelIndex(self._index)) if self._index.isValid() else None

    def show_for(self, item):
        self._index = QPersistentModelIndex(self._tree.indexFromItem(item)) if item is not None else QPersistentModelIndex()
        if item is None:
            self.hide()
            return
        area = self._tree.viewport().geometry()
        self.setGeometry(area.left(), area.top(), area.width(), ROW)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        if not self._index.isValid():
            return
        tokens = active_tokens()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(tokens.sheet))
        self._tree.paint_row(painter, 0, QModelIndex(self._index), self.underMouse())
        painter.fillRect(0, ROW - LINE, self.width(), LINE, QColor(tokens.line))
        painter.end()

    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        tree, item = self._tree, self.item()
        if event.button() != Qt.MouseButton.LeftButton or item is None \
                or not self.rect().contains(event.position().toPoint()):
            return
        index = tree.indexFromItem(item)
        if tree._arrow_box(index, 0).contains(event.position().toPoint()):
            tree.toggle(item)
            tree.scrollToItem(item, QTreeWidget.ScrollHint.PositionAtTop)
            return
        tree.setCurrentItem(item)
        tree.scrollToItem(item, QTreeWidget.ScrollHint.PositionAtTop)
        tree.itemClicked.emit(item, 0)

    def wheelEvent(self, event):
        QApplication.sendEvent(self._tree.viewport(), event)
