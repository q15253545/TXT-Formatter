"""視窗裡的表格（合併多個檔案、辨識章節本文符合的行）：一列 32、整列選取、滑過整列加淡底，沒有外框、不畫格線。"""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QTableWidget, QTableWidgetItem

from .theme import ROW, active_tokens
from .widgets import qcolor


class PreviewTable(QTableWidget):
    """kind：edge＝貼齊視窗兩側；inline＝第一欄跟上面的字左邊對齊。"""

    click_again_closes = False     # 選取只是為了看下面的前後文：再點一次選到的那一列就取消選取

    def __init__(self, columns: int, name: str, kind: str = "edge"):
        super().__init__(0, columns)
        self.setAccessibleName(name)
        self.setProperty("plain", kind)
        self.setProperty("gutterReserved", True)       # 不留捲軸的位置（widgets.reserve_scrollbar_gutter）
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 預設 Tab 只在格子之間繞，永遠到不了下面的按鈕；都是整列選取，上下鍵就夠了
        self.setTabKeyNavigation(False)
        rows = self.verticalHeader()
        rows.hide()
        rows.setMinimumSectionSize(ROW)
        rows.setDefaultSectionSize(ROW)
        self.horizontalHeader().setFixedHeight(ROW)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._hover_row = -1
        self.setMouseTracking(True)

    def selected_row(self) -> int:
        """選到第幾列；沒有選是 -1。"""
        rows = self.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def set_cell(self, row: int, column: int, text: str) -> QTableWidgetItem:
        cell = QTableWidgetItem(text)
        self.setItem(row, column, cell)
        return cell

    def _set_hover_row(self, row: int):
        if row != self._hover_row:
            self._hover_row = row
            self.viewport().update()

    def mouseMoveEvent(self, event):
        self._set_hover_row(self.rowAt(event.position().toPoint().y()))
        super().mouseMoveEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Leave:
            self._set_hover_row(-1)
        return super().viewportEvent(event)

    def paintEvent(self, event):
        # 樣式表只知道滑鼠底下那一格，整列的底色先在這裡鋪好，格子本身沒有底色
        if 0 <= self._hover_row < self.rowCount():
            painter = QPainter(self.viewport())
            painter.fillRect(0, self.rowViewportPosition(self._hover_row), self.viewport().width(),
                             self.rowHeight(self._hover_row), qcolor(active_tokens().control))
            painter.end()
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if self.click_again_closes and event.button() == Qt.MouseButton.LeftButton \
                and event.modifiers() == Qt.KeyboardModifier.NoModifier \
                and self.rowAt(event.position().toPoint().y()) == self.selected_row() >= 0:
            self.clearSelection()
            event.accept()
            return
        super().mousePressEvent(event)
