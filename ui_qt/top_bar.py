"""視窗最上方：操作、書籍資料、匯出檔名三組，每一組不拆開。

沒開檔時只有操作，開檔或直接打字之後書籍資料和匯出檔名才出現。
放得下就全部同一列；放不下先把匯出檔名換到自己的一列，再換書籍資料；視窗窄於 NARROW_BELOW 固定三列。
只看寬度和實際內容決定，沒有另外的門檻，拖視窗時每個寬度只有一種排法，不會來回跳。
在書籍資料裡打字時不換列，離開欄位才重新判斷。"""

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from . import i18n
from .theme import CTL, CTL_SM, HEAD, HEAD_ROWS, HEAD_ROWS_LOW, LINE, NARROW_BELOW, S8, S12, S16, S24, active_tokens
from .widgets import MiddleElidedLabel


class DirtyMark(QLabel):
    """「未匯出」：主色圓點＋文字。藏起來時照樣佔位置，出現時檔名不會跳。"""

    def __init__(self, parent=None):
        super().__init__("未匯出", parent)
        self.setObjectName("exportDirty")
        self.setContentsMargins(S12, 0, 0, 0)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(active_tokens().key))
        side = S12 // 2
        painter.drawEllipse(QRectF(0, (self.height() - side) / 2, side, side))
        painter.end()


class ExportName(QWidget):
    """匯出檔名那一組：「匯出檔名」「格式…」、檔名、「未匯出」。「格式…」在檔名前面，不隨檔名長度移動。"""

    settings_requested = Signal()
    resized = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        self.caption = QLabel("匯出檔名")
        self.caption.setObjectName("fileLabel")
        layout.addWidget(self.caption)
        self.settings_button = QPushButton("格式…")
        self.settings_button.setProperty("ctl", "xs")
        self.settings_button.clicked.connect(self.settings_requested.emit)
        layout.addWidget(self.settings_button)
        self.name_label = MiddleElidedLabel()
        self.name_label.setObjectName("exportName")
        i18n.skip(self.name_label)             # 檔名自己有繁簡設定，不跟著介面轉
        layout.addWidget(self.name_label)
        self.dirty_mark = DirtyMark()
        layout.addWidget(self.dirty_mark)
        layout.addStretch(1)
        self.set_dirty(False)

    def set_name(self, name: str, folder: bool = False):
        """name：匯出的檔名（每章一個檔時是資料夾名稱）；沒有開檔是空的。"""
        i18n.set_text(self.caption, "匯出資料夾" if folder else "匯出檔名")
        self.name_label.setText(name)
        self.resized.emit()

    def set_inline(self, inline: bool):
        """跟操作、書籍資料同一列：「格式…」跟旁邊的按鈕同高。"""
        button = self.settings_button
        if button.property("tall") != inline:
            button.setProperty("tall", inline)
            button.style().unpolish(button)
            button.style().polish(button)

    def name(self) -> str:
        return self.name_label.text()

    def set_dirty(self, dirty: bool):
        self.dirty_mark.setVisible(dirty)

    def wanted_width(self) -> int:
        """檔名完整顯示、「未匯出」也放得下需要的寬度。"""
        return self.caption.sizeHint().width() + sum(
            S8 + widget.sizeHint().width() for widget in (self.settings_button, self.name_label, self.dirty_mark))


class TopBar(QWidget):
    """start、end：操作那一組的左半（開啟檔案）和右半（復原…一鍵排版），永遠在第一列的兩端。"""

    rows_changed = Signal()

    def __init__(self, start: QWidget, book, export: ExportName, end: QWidget, parent=None):
        super().__init__(parent)
        self.setObjectName("headerBar")
        self.start, self.book, self.export, self.end = start, book, export, end
        for group in (start, book, export, end):         # 這個順序就是 Tab 的順序
            group.setParent(self)
        # 高度不能用 Fixed：那會拿換寬度之前的 sizeHint 當上限，換列時高度慢一拍
        policy = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._low = False
        self._open = False
        book.hide()
        export.hide()
        self._decided = (1, -1)                 # （幾列, 在哪個寬度決定的）
        for group in (book, export):
            group.resized.connect(self.refresh)

    def set_open(self, is_open: bool):
        """有沒有開檔：書籍資料、匯出檔名沒有開檔時沒有東西可寫，不顯示。"""
        if is_open != self._open:
            self._open = is_open
            self.book.setVisible(is_open)
            self.export.setVisible(is_open)
            self.refresh()

    # ------------------------------------------------------------------ 幾列、多高

    def rows_for(self, width: int) -> int:
        if not self._open:
            return 1
        if width < NARROW_BELOW:
            return 3
        if self.book.is_editing() and self._decided[1] == width:
            return self._decided[0]
        ends = self.start.sizeHint().width() + self.end.sizeHint().width() + 2 * S16
        free = width - ends - S16 - self.book.wanted_width()
        if free >= 2 * S16 + LINE + self.export.wanted_width() + S16:
            return 1
        return 2 if free >= S24 else 3

    def _heights(self, rows: int, low: bool) -> tuple:
        split = HEAD_ROWS_LOW if low else HEAD_ROWS
        return (HEAD,) if rows == 1 else (HEAD, split[2]) if rows == 2 else split

    def height_for(self, width: int, low: bool | None = None) -> int:
        return sum(self._heights(self.rows_for(width), self._low if low is None else low))

    def set_low(self, low: bool):
        """視窗矮：分成三列時每列矮一點。"""
        if low != self._low:
            self._low = low
            self.refresh()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self.height_for(width)

    def sizeHint(self):
        return QSize(self.width(), self.height_for(self.width()))

    def minimumSizeHint(self):
        return QSize(0, self.height_for(self.width()))

    def refresh(self):
        """內容變了：重新決定幾列、重新排。"""
        self.updateGeometry()
        self._arrange()
        self.update()

    # ------------------------------------------------------------------ 排版

    def _arrange(self):
        width = self.width()
        rows = self.rows_for(width)
        changed = rows != self._decided[0]
        self._decided = (rows, width)
        heights = self._heights(rows, self._low)
        tops = [sum(heights[:index]) for index in range(rows)]

        def place(widget, row, x, w, h=CTL):
            widget.setGeometry(x, tops[row] + (heights[row] - h + LINE) // 2, max(0, w), h)

        self.export.set_inline(rows == 1)
        first, last = self.start.sizeHint().width(), self.end.sizeHint().width()
        place(self.start, 0, S16, first)
        place(self.end, 0, width - S16 - last, last)
        if self._open:
            self._arrange_book(place, rows, width, first, last)
        if changed:
            self.rows_changed.emit()

    def _arrange_book(self, place, rows, width, first, last):
        left, right = S16 + first + S16, width - S16 - last - S16
        if rows == 3:
            place(self.book, 1, S16, width - 2 * S16)
        else:
            # 打字途中不換列：書名變長時先擠匯出檔名，再不夠才切書名
            keep = 2 * S16 + LINE + self.export.caption.sizeHint().width() if rows == 1 else 0
            place(self.book, 0, left, min(self.book.wanted_width(), right - left - keep))
        if rows == 1:
            self._line_x = self.book.geometry().right() + 1 + S16
            place(self.export, 0, self._line_x + LINE + S16, right - self._line_x - LINE - S16)
        else:
            place(self.export, rows - 1, S16, width - 2 * S16)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def event(self, event):
        # 按鈕的字換了（匯出 TXT／EPUB、介面繁簡）：沒有 layout 的元件自己接
        if event.type() == QEvent.Type.LayoutRequest:
            self.refresh()
            return True
        return super().event(event)

    def paintEvent(self, _event):
        tokens = active_tokens()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(tokens.desk))
        line = QColor(tokens.line)
        rows, _width = self._decided
        heights = self._heights(rows, self._low)
        if rows == 1 and self._open:
            painter.fillRect(self._line_x, (HEAD - CTL_SM) // 2, LINE, CTL_SM, line)
        for index in range(1, rows):
            painter.fillRect(0, sum(heights[:index]), self.width(), LINE, line)
        painter.end()
