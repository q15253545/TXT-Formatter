"""合併多個檔案（開啟檔案旁邊的箭頭、一次拖好幾個檔進視窗）：排好順序，合成一份新的本文（core/file_merge.py）。

一開始照檔名裡的數字排。順序可以上移、下移、拖曳，也可以再加入、移除檔案；讀不到的列出原因，不會合併。"""

from dataclasses import dataclass

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QStackedLayout, QStyledItemDelegate, QWidget,
)

from core.file_merge import first_line, natural_key, starts_with_heading, title_from_filename
from core.word_count import char_count

from . import i18n
from .finding_list import row_font
from .preview_table import PreviewTable
from .theme import CTL_XS, FOCUS, FS_SM, ROW, S4, S8, S12, S16, active_tokens
from .widgets import IconButton, ToggleSwitch, dropped_paths
from .window_frame import PaperPreview, PreviewSplitter, WindowSize, add_button, dialog_frame

_ORDER_W, _NAME_W, _COUNT_W, _NUMBER_W = 44, 258, 184, 72
_NOTE_ROLE = Qt.ItemDataRole.UserRole + 200
_FEWEST = 2
_LEAST_ROWS = 3                 # 視窗再矮也看得到幾列


@dataclass(eq=False)
class MergeFile:
    name: str
    path: str = ""
    text: str | None = None            # None＝讀不到
    reason: str = ""
    count: int = 0
    first: str = ""
    title: str = ""                    # 開頭沒有章節標題時，拿檔名來當的章名

    @classmethod
    def read(cls, path: str, text: str):
        """字數、第一行每個檔只算一次，換順序不用重數。"""
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        title = "" if starts_with_heading(text.strip("\n")) else title_from_filename(name)
        if title in {line.strip() for line in text.split("\n")}:           # 檔裡已經有這一行（core.file_merge.merge_texts 不會再補）
            title = ""
        return cls(name, path, text, "", char_count(text), first_line(text)[:80], title)


class _WithNote(QStyledItemDelegate):
    """格子裡的字後面接一段次要的小字。"""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        note = index.data(_NOTE_ROLE)
        if not note:
            return
        left = option.rect.left() + S16 + option.fontMetrics.horizontalAdvance(index.data()) + S8
        painter.save()
        painter.setFont(row_font(option.widget, FS_SM))
        painter.setPen(QColor(active_tokens().sub))
        painter.drawText(QRect(left, option.rect.top(), option.rect.right() - left, option.rect.height()),
                         Qt.AlignmentFlag.AlignVCenter, note)
        painter.restore()


class MergeTable(PreviewTable):
    """可以把一列拖到別的位置；選到的那一列有上移、下移、移除。"""

    moved = Signal(int, int)           # 從第幾列、放到第幾列前面
    step_requested = Signal(int)
    remove_requested = Signal()

    def __init__(self):
        super().__init__(4, "要合併的檔案")
        self.setHorizontalHeaderLabels(["", "檔名", "第一行", "字數"])
        header = self.horizontalHeader()
        self.horizontalHeaderItem(3).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for column, mode in enumerate((QHeaderView.ResizeMode.Fixed, QHeaderView.ResizeMode.Interactive,
                                       QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.Fixed)):
            header.setSectionResizeMode(column, mode)
        self.setColumnWidth(0, _ORDER_W)
        self.setColumnWidth(1, _NAME_W)
        self.setColumnWidth(3, _COUNT_W)
        self.setItemDelegateForColumn(2, _WithNote(self))
        self.setMinimumHeight(_LEAST_ROWS * ROW)
        self._press = None             # 按下去的（第幾列, 位置）
        self._drop_at = None           # 拖著時：會放在第幾列前面
        self.tools = QWidget(self.viewport())
        row = QHBoxLayout(self.tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(S4)
        self.up_button, self.down_button, self.remove_button = (
            IconButton(icon, tip, ctl="xs") for icon, tip in (("chevron-up", "上移"), ("chevron-down", "下移"), ("x", "移除")))
        for button, slot in ((self.up_button, lambda: self.step_requested.emit(-1)),
                             (self.down_button, lambda: self.step_requested.emit(1)), (self.remove_button, self.remove_requested.emit)):
            button.setObjectName("rowAction")
            button.clicked.connect(lambda _checked=False, slot=slot: slot())
            row.addWidget(button)
        self.tools.hide()

    def place_tools(self):
        """小按鈕放在選到的那一列、字數的左邊。"""
        row = self.selected_row()
        shown = row >= 0 and self._drop_at is None
        if shown:
            self.up_button.setEnabled(row > 0)
            self.down_button.setEnabled(row < self.rowCount() - 1)
            size = self.tools.sizeHint()
            right = self.columnViewportPosition(3) + _COUNT_W - _NUMBER_W
            self.tools.setGeometry(right - size.width(), self.rowViewportPosition(row) + (ROW - CTL_XS) // 2, size.width(), CTL_XS)
        self.tools.setVisible(shown)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.place_tools()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_tools()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.selected_row() >= 0:
            self.remove_requested.emit()
            return
        super().keyPressEvent(event)

    # ---- 拖一列換順序

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        spot = event.position().toPoint()
        self._press = (self.rowAt(spot.y()), spot) if event.button() == Qt.MouseButton.LeftButton else None

    def mouseMoveEvent(self, event):
        if self._press is None or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        row, start = self._press
        spot = event.position().toPoint()
        if row < 0 or (self._drop_at is None and (spot - start).manhattanLength() < QApplication.startDragDistance()):
            return
        if not 0 <= spot.y() < self.viewport().height():               # 拖到上下緣外面：捲動
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + (-1 if spot.y() < 0 else 1))
        under = self.rowAt(max(0, min(spot.y(), self.viewport().height() - 1)))
        self._drop_at = self.rowCount() if under < 0 else under + (spot.y() > self.rowViewportPosition(under) + ROW // 2)
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        self.place_tools()
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        press, self._press = self._press, None
        target, self._drop_at = self._drop_at, None
        self.viewport().unsetCursor()
        self.viewport().update()
        self.place_tools()
        if press is not None and target is not None and target not in (press[0], press[0] + 1):
            self.moved.emit(press[0], target)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_at is None or not self.rowCount():
            return
        last = self.rowCount() - 1
        top = self.rowViewportPosition(self._drop_at) if self._drop_at <= last else self.rowViewportPosition(last) + ROW
        painter = QPainter(self.viewport())
        painter.fillRect(0, max(0, top - FOCUS // 2), self.viewport().width(), FOCUS, QColor(active_tokens().key))
        painter.end()


class MergeFilesDialog(QDialog):
    def __init__(self, parts: list, title_from_name: bool = True, parent=None, skipped=(), more=None, leave=None):
        """parts：[(路徑, 文字)]，已經照檔名排好；skipped：[(檔名, 原因)] 沒讀到的檔。
        more(路徑清單或 None)：再加入檔案（None＝先選檔），回傳跟上面一樣的 (parts, skipped)，沒有要加是 None。
        leave()：按了合併、換掉目前的本文之前要問的；回傳 False＝留在這個視窗。
        接受後結果在 result_parts、result_title_from_name。"""
        super().__init__(parent)
        self.setWindowTitle("合併多個檔案")
        self.setAcceptDrops(True)
        self._more, self._leave = more, leave
        self.files = [MergeFile.read(*part) for part in parts] + [MergeFile(name, reason=reason) for name, reason in skipped]
        self.result_parts = self.result_title_from_name = None

        root, footer = dialog_frame(self, margins=(0, 0, 0, 0))
        root.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(S16, S12, S16, S8)
        self.add_button = QPushButton("＋ 加入檔案…")
        self.add_button.clicked.connect(lambda: self._add())
        self.add_button.setVisible(more is not None)
        top.addWidget(self.add_button)
        top.addStretch(1)
        self.sort_button = QPushButton("依檔名排序")
        self.sort_button.clicked.connect(lambda: self._sort())
        top.addWidget(self.sort_button)
        root.addLayout(top)

        self.table = MergeTable()
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.moved.connect(self._drop_row)
        self.table.step_requested.connect(self._move)
        self.table.remove_requested.connect(self._remove)
        self.preview = PaperPreview("這個檔案的開頭")
        holder = QWidget()
        self._pages = QStackedLayout(holder)
        self._pages.addWidget(PreviewSplitter(self.table, self.preview))
        empty = QLabel("加入要合併的檔案，或把檔案拖到這裡")
        empty.setObjectName("stateText")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pages.addWidget(empty)
        root.addWidget(holder, 1)

        self.title_toggle = ToggleSwitch("開頭沒有章節標題的檔案，用檔名當章名")
        self.title_toggle.setChecked(title_from_name)
        self.title_toggle.toggled.connect(lambda _on: self._refresh(self.table.selected_row()))
        row = QHBoxLayout()
        row.setContentsMargins(S16, S8, S16, S8)
        row.addWidget(self.title_toggle)
        root.addLayout(row)

        self.note_label = QLabel("")
        self.note_label.setObjectName("fileLabel")
        footer.addWidget(self.note_label)
        footer.addStretch(1)
        self.merge_button = add_button(footer, "合併", self._accept, "primary")
        add_button(footer, "取消", self.reject)
        self._refresh(0)
        self._size = WindowSize(self, "merge", 760, 580)

    # ------------------------------------------------------------------ 清單

    def parts(self) -> list:
        """讀得到的檔，照現在的順序：[(路徑, 文字)]。"""
        return [(file.path, file.text) for file in self.files if file.text is not None]

    def _refresh(self, selected: int):
        """清單照目前的順序重寫，選到第 selected 列。"""
        table, warn = self.table, QColor(active_tokens().warn)
        faint = QColor(active_tokens().sub)
        table.blockSignals(True)
        table.setRowCount(len(self.files))
        for row, file in enumerate(self.files):
            lacking = bool(file.title) and self.title_toggle.isChecked()
            order, name, first, count = (table.set_cell(row, column, text) for column, text in enumerate(
                (str(row + 1), file.name, file.title if lacking else file.first, f"{file.count:,}")))
            order.setForeground(faint)
            name.setToolTip(file.path or file.name)
            if lacking:
                first.setData(_NOTE_ROLE, i18n.T("用檔名當章名"))
            if file.text is None:
                first.setText(i18n.T("無法讀取：") + file.reason)
                first.setToolTip(file.reason)
                first.setForeground(warn)
                count.setText("—")
            count.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        table.clearSelection()
        table.blockSignals(False)
        if self.files:
            table.selectRow(max(0, min(selected, len(self.files) - 1)))
            table.scrollTo(table.currentIndex())
        self._pages.setCurrentIndex(0 if self.files else 1)
        self._on_selection_changed()
        ready = len(self.parts())
        unread = len(self.files) - ready
        i18n.set_text(self.note_label, "至少要兩個讀得到的檔案" if ready < _FEWEST
                      else f"{unread:,} 個無法讀取，不會合併" if unread else "")
        i18n.set_text(self.merge_button, f"合併 {ready:,} 個檔案")
        self.merge_button.setEnabled(ready >= _FEWEST)
        self.sort_button.setVisible(len(self.files) > 1)

    def _on_selection_changed(self):
        self.table.place_tools()
        row = self.table.selected_row()
        file = self.files[row] if 0 <= row < len(self.files) else None
        if file is None or file.text is None:
            self.preview.show_text(file.name if file is not None else "", [i18n.T("無法讀取：") + file.reason] if file is not None else [])
            return
        lines = [line for line in file.text[:20_000].split("\n") if line.strip()]
        self.preview.show_text(lines[0].strip() if lines else file.name, lines[1:])

    def _move(self, step: int):
        row = self.table.selected_row()
        target = row + step
        if row >= 0 and 0 <= target < len(self.files):
            self.files[row], self.files[target] = self.files[target], self.files[row]
            self._refresh(target)

    def _drop_row(self, row: int, before: int):
        file = self.files.pop(row)
        target = before - (before > row)
        self.files.insert(target, file)
        self._refresh(target)

    def _remove(self):
        row = self.table.selected_row()
        if row >= 0:
            del self.files[row]
            self._refresh(row)
            self.table.setFocus()

    def _sort(self):
        row = self.table.selected_row()
        chosen = self.files[row] if row >= 0 else None
        self.files.sort(key=lambda file: natural_key(file.name))
        self._refresh(self.files.index(chosen) if chosen is not None else 0)

    def _add(self, paths: list | None = None):
        """再加入檔案，接在最後；已經在清單裡的不重複加。"""
        found = self._more(paths) if self._more is not None else None
        if found is None:
            return
        parts, skipped = found
        have = {file.path for file in self.files if file.path}
        new = [MergeFile.read(*part) for part in parts if part[0] not in have]
        names = {file.name for file in self.files if file.text is None}
        new += [MergeFile(name, reason=reason) for name, reason in skipped if name not in names]
        first = len(self.files)
        self.files += new
        self._refresh(first if new else self.table.selected_row())

    # ---- 把檔案拖進這個視窗

    def dragEnterEvent(self, event):
        if self._more is not None and dropped_paths(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        paths = dropped_paths(event)
        if self._more is not None and paths:
            event.acceptProposedAction()
            self._add(paths)

    def _accept(self):
        if len(self.parts()) < _FEWEST or (self._leave is not None and not self._leave()):
            return
        self.result_parts = self.parts()
        self.result_title_from_name = self.title_toggle.isChecked()
        self.accept()
