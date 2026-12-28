"""「說明」視窗（「更多」選單、F1）：快捷鍵、標記與顏色、設定檔。"""

from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget

from . import i18n, icons
from .index_tabs import paint_count
from .proof_marks import wave_path
from .theme import BODY_FONTS, BODY_PX, ICON, LINE, S4, S8, S12, S16, S24, STRIKE, active_tokens
from .top_bar import DirtyMark
from .widgets import Divider, PanelScroll
from .window_frame import WindowSize, add_button, dialog_frame

# 兩欄；每一節（標題, [(做什麼, 按鍵)]）
SHORTCUTS = (
    (("檔案", (("開啟檔案", "Ctrl+O"), ("匯出", "Ctrl+S"), ("貼上文字成新文件", "Ctrl+V"))),
     ("編輯", (("復原", "Ctrl+Z"), ("重做", "Ctrl+Y"), ("一鍵排版", "Ctrl+Enter"), ("尋找", "Ctrl+F"), ("取代", "Ctrl+H"),
              ("尋找：下一個、上一個", "Enter、Shift+Enter"), ("放大、縮小", "Ctrl+滾輪"), ("縮放回到 100%", "Ctrl+0"),
              ("重新掃描目錄", "F5"), ("到最前面", "Ctrl+Home"), ("到最後面", "Ctrl+End"))),
     ("閱讀版面", (("上一章", "←"), ("下一章", "→"), ("離開", "Esc")))),
    (("檢查清單", (("下一筆", "F8"), ("上一筆", "Shift+F8"), ("移動", "↑ ↓"), ("到本文那一行", "Enter"), ("收合、展開分組", "← →"),
                ("勾選", "空白鍵"), ("只處理這一筆", "Delete"), ("全部選取", "Ctrl+A"))),
     ("目錄", (("移動，本文一起跳", "↑ ↓"), ("收起、展開卷", "← →"), ("到本文", "Enter"), ("選取全部的章", "Ctrl+A"),
             ("選取多章", "Shift+↑ ↓"))),
     ("視窗", (("換到下一區", "F6"), ("收起清單、關閉視窗", "Esc"), ("說明", "F1"), ("開啟記錄檔資料夾", "Ctrl+Shift+L")))),
)
_CUT, _MAYBE, _WAVE, _HIT, _ADDED, _COUNT, _DONE = range(7)
_MARKS = ((_CUT, "勾選後會刪去或改掉的字，理由在右側旁註"), (_MAYBE, "找到了，沒有勾選"),
          (_WAVE, "要分段、要加入目錄，或需手動處理的字"), (_HIT, "目前這一筆"),
          (_ADDED, "程式加上去、檔案裡沒有的字：章節標記、預覽中的標題"))
_STATES = ((_COUNT, "標籤上的筆數：待處理的項目"), (_DONE, "檢查完成，沒有待處理的項目"))
_MARK_W = 84


class _Sample(QWidget):
    """「文字」兩個字，畫上本文裡的那一種標記；標籤上的筆數、打勾照標籤的畫法。"""

    def __init__(self, kind: int):
        super().__init__()
        self._kind = kind
        self.setFixedWidth(_MARK_W)

    def _face(self) -> QFont:
        font = QFont(list(BODY_FONTS))
        font.setPixelSize(BODY_PX)
        return font

    def sizeHint(self):
        return QSize(_MARK_W, QFontMetrics(self._face()).height())

    def paintEvent(self, _event):
        tokens, text = active_tokens(), i18n.T("文字")
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._kind in (_COUNT, _DONE):
            middle = self.height() // 2
            if self._kind == _COUNT:
                paint_count(painter, self.font(), QPointF(ICON / 2 + S4, middle), 32)
            else:
                icons.make_icon("check", tokens.ok, ICON).paint(painter, QRect(S4, middle - ICON // 2, ICON, ICON))
            painter.end()
            return
        painter.setFont(self._face())
        metrics = painter.fontMetrics()
        wide, base = metrics.horizontalAdvance(text), metrics.ascent()
        if self._kind == _HIT:
            painter.fillRect(QRectF(0, 0, wide, metrics.height()), QColor(tokens.hit))
        painter.setPen(QColor(tokens.pencil if self._kind == _ADDED else tokens.ink))
        painter.drawText(0, base, text)
        mark = QColor(tokens.mark)
        if self._kind == _CUT:
            painter.fillRect(QRectF(0, base - metrics.strikeOutPos(), wide, STRIKE), mark)
        elif self._kind == _MAYBE:
            painter.setPen(QPen(mark, LINE, Qt.PenStyle.DashLine))
            painter.drawLine(0, base + S4, wide, base + S4)
        elif self._kind == _WAVE:
            painter.setPen(QPen(mark, LINE))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(wave_path(0, wide, base + S4))
        painter.end()

    def refresh_theme(self):
        self.update()


class HelpDialog(QDialog):
    """marker_guide：[(標記, 說明)]。on_restore(視窗)：還原預設；open_logs()：打開記錄檔資料夾。"""

    def __init__(self, marker_guide, data_dir: Path, parent=None, on_restore=None, open_logs=None):
        super().__init__(parent)
        self.setWindowTitle("說明")
        self._data_dir = Path(data_dir)
        root, footer = dialog_frame(self, margins=(0, S4, 0, 0), enter_submits=True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_keys(), "快捷鍵")
        self.tabs.addTab(self._build_marks(marker_guide), "標記與顏色")
        self.tabs.addTab(self._build_settings(on_restore, open_logs), "設定")
        root.addWidget(self.tabs, 1)
        footer.addStretch(1)
        self.default_button = add_button(footer, "關閉", self.accept)
        self._size = WindowSize(self, "help", 620, 648)
        self.default_button.setFocus()

    @staticmethod
    def _page() -> tuple:
        scroll = PanelScroll()
        layout = QVBoxLayout(scroll.content)
        layout.setContentsMargins(S16, S12, S4, S16)
        layout.setSpacing(S8)
        return scroll, layout

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    @staticmethod
    def _small(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("fileLabel")
        label.setWordWrap(True)
        return label

    def _build_keys(self) -> QWidget:
        scroll, layout = self._page()
        columns = QHBoxLayout()
        columns.setSpacing(S24)
        for sections in SHORTCUTS:
            column = QVBoxLayout()
            column.setSpacing(S4)
            for index, (title, rows) in enumerate(sections):
                if index:
                    column.addSpacing(S12)
                column.addWidget(self._heading(title))
                for name, keys in rows:
                    row = QHBoxLayout()
                    row.setSpacing(S8)
                    what = QLabel(name)
                    what.setWordWrap(True)             # 視窗拉窄、螢幕很小時換行，不要把視窗撐寬
                    row.addWidget(what, 1)
                    row.addWidget(self._keys(keys))
                    column.addLayout(row)
            column.addStretch(1)
            columns.addLayout(column, 1)
        layout.addLayout(columns)
        layout.addStretch(1)
        return scroll

    @staticmethod
    def _keys(keys: str) -> QLabel:
        label = QLabel(keys.replace("+", " + "))
        label.setObjectName("fileLabel")
        return label

    def _build_marks(self, marker_guide) -> QWidget:
        scroll, layout = self._page()
        layout.addWidget(self._heading("章節標記"))
        layout.addLayout(self._table((self._marker(mark), text) for mark, text in marker_guide))
        layout.addWidget(self._small("標記寫在標題行的結尾，匯出時可以移除"))
        self._part(layout)
        layout.addWidget(self._heading("校對標記"))
        layout.addLayout(self._table((_Sample(kind), text) for kind, text in _MARKS))
        layout.addWidget(self._small("校對標記只在畫面上，不會寫進檔案；可以在本文的「顯示」關閉"))
        self._part(layout)
        layout.addWidget(self._heading("狀態"))
        layout.addLayout(self._table([*((_Sample(kind), text) for kind, text in _STATES), (DirtyMark(), "有修改還沒有匯出")]))
        layout.addStretch(1)
        return scroll

    @staticmethod
    def _marker(mark: str) -> QLabel:
        label = QLabel(mark)
        label.setObjectName("addedText")
        label.setFixedWidth(_MARK_W)
        return i18n.skip(label)

    @staticmethod
    def _table(rows) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(0)
        grid.setVerticalSpacing(S4)
        grid.setColumnStretch(1, 1)
        for index, (first, text) in enumerate(rows):
            label = QLabel(text)
            label.setWordWrap(True)
            grid.addWidget(first, index, 0, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(label, index, 1)
        return grid

    @staticmethod
    def _part(layout):
        layout.addSpacing(S8)
        layout.addWidget(Divider())
        layout.addSpacing(S8)

    def _build_settings(self, on_restore, open_logs) -> QWidget:
        scroll, layout = self._page()
        layout.addWidget(self._heading("設定檔"))
        self.path_field = QLineEdit(str(self._data_dir))
        self.path_field.setReadOnly(True)
        self.path_field.setAccessibleName("設定檔位置")
        layout.addWidget(self.path_field)
        row = QHBoxLayout()
        row.setSpacing(S8)
        self.folder_button = self._button(row, "開啟設定檔位置", self._open_folder)
        self.log_button = self._button(row, "開啟記錄檔資料夾", open_logs)
        row.addStretch(1)
        layout.addLayout(row)
        self._part(layout)
        layout.addWidget(self._heading("還原預設"))
        what = QLabel("辨識章節的寫法、排版設定、篩選與顯示、視窗大小")
        what.setObjectName("stateText")
        what.setWordWrap(True)
        layout.addWidget(what)
        row = QHBoxLayout()
        self.restore_button = self._button(row, "還原預設…", (lambda: on_restore(self)) if on_restore is not None else None)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return scroll

    @staticmethod
    def _button(row, text: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.setEnabled(slot is not None)
        if slot is not None:
            button.clicked.connect(lambda _checked=False: slot())
        row.addWidget(button)
        return button

    def _open_folder(self):
        self._data_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._data_dir)))
