"""還沒有本文時蓋住整個本文欄的那一頁：開始、正在開啟、編碼不符。

本文區一直在它底下、焦點也在那裡：貼上、直接打字（包括注音、拼音這類要先組字的）都進本文，有字就變成未命名的新文件，
這一頁跟著收起來。"""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from . import i18n
from .dialogs import decode_problem
from .notices import fill
from .theme import CTL_SM, ICON, S4, S8, S12, S24
from .widgets import NoticeBar, WrapAnywhereLabel
from .window_common import OPENABLE_NAMES

START, LOADING, ENCODING = "start", "loading", "encoding"
_TEXT_WIDTH = 420
_BAR_WIDTH = 300
_NOTICE_WIDTH = 560
_COMBO_WIDTH = 190
_DROP_MARGINS = (S24 + S24 + S12, S24)     # 開始的虛線框左右留多少：一般、本文欄很窄
_DROP_PAD = S24 + S24                    # 虛線框上下
_ROOMY = 400


class StatePage(QWidget):
    open_requested = Signal()
    reload_requested = Signal(str)          # 編碼不符：換這一種重新讀取（選單上的名稱）
    lossy_requested = Signal()              # 編碼不符：照原本的編碼開
    cancelled = Signal()                    # 正在開啟、編碼不符按「取消」

    def __init__(self, column: QWidget):
        super().__init__(column)
        self.setObjectName("statePage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.mode = START
        layout = QVBoxLayout(self)
        layout.setContentsMargins(S12, S24, S12, S24)
        layout.setSpacing(S12)
        layout.addStretch(1)
        self.notice = NoticeBar(closable=True)
        self.notice.close_button.setToolTip("關閉")
        i18n.skip(self.notice.label)
        self._notice_text = ("", ())
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.notice, 100)
        row.addStretch(1)
        layout.addLayout(row)
        self._panels = {START: self._build_start(), LOADING: self._build_loading(), ENCODING: self._build_encoding()}
        for panel in self._panels.values():
            layout.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        column.installEventFilter(self)
        self._show_mode(START)

    # ------------------------------------------------------------------ 組成

    @staticmethod
    def _panel(framed: bool = False):
        panel = QFrame()
        panel.setObjectName("startDrop" if framed else "statePanel")
        layout = QVBoxLayout(panel)
        layout.setSpacing(S12)
        if not framed:
            layout.setContentsMargins(0, 0, 0, 0)
        return panel, layout

    @staticmethod
    def _text(text: str, name: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _centered(layout, *widgets):
        row = QHBoxLayout()
        row.setSpacing(S8)
        row.addStretch(1)
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch(1)
        layout.addLayout(row)

    def _build_start(self) -> QWidget:
        panel, layout = self._panel(framed=True)
        self._drop_layout = layout
        texts = [self._text("把小說檔案拖到這裡", "stateTitle"), self._text(OPENABLE_NAMES, "stateText"),
                 self._text("貼上或直接輸入文字，建立未命名的新文件", "fileLabel")]
        for label in texts:
            label.setWordWrap(False)          # 都很短；會換行的話框會縮成跟標題一樣窄
        layout.addWidget(texts[0])
        layout.addWidget(texts[1])
        self.open_button = QPushButton("開啟檔案")
        self.open_button.setObjectName("primary")
        self.open_button.clicked.connect(self.open_requested.emit)
        self._centered(layout, self.open_button)
        layout.addWidget(texts[2])
        return panel

    def _build_loading(self) -> QWidget:
        panel, layout = self._panel()
        layout.addWidget(self._text("正在開啟", "stateTitle"))
        self.name_label = WrapAnywhereLabel(quiet=True, align=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.name_label)
        self.bar = QProgressBar()
        self.bar.setFixedWidth(_BAR_WIDTH)
        self._centered(layout, self.bar)
        self.detail = self._text("", "fileLabel")
        layout.addWidget(self.detail)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.cancelled.emit)
        self._centered(layout, self.cancel_button)
        return panel

    def _build_encoding(self) -> QWidget:
        panel, layout = self._panel()
        layout.addWidget(self._text("編碼不符，檔案尚未開啟", "stateTitle"))
        self.problem = self._text("", "stateText")
        layout.addWidget(self.problem)
        self.encoding_combo = QComboBox()
        self.encoding_combo.setAccessibleName("編碼")
        self.encoding_combo.setFixedWidth(_COMBO_WIDTH)
        self.reload_button = QPushButton("重新讀取")
        self.reload_button.setObjectName("primary")
        self.reload_button.clicked.connect(lambda: self.reload_requested.emit(self.encoding_combo.currentText()))
        self._centered(layout, self.encoding_combo, self.reload_button)
        self.lossy_button = QPushButton()
        self.lossy_button.clicked.connect(self.lossy_requested.emit)
        self.give_up_button = QPushButton("取消")
        self.give_up_button.clicked.connect(self.cancelled.emit)
        for button in (self.lossy_button, self.give_up_button):
            button.setProperty("ctl", "sm")
        self._centered(layout, self.lossy_button, self.give_up_button)
        return panel

    # ------------------------------------------------------------------ 換哪一頁

    def _show_mode(self, mode: str):
        self.mode = mode
        for name, panel in self._panels.items():
            panel.setVisible(name == mode)

    def show_start(self):
        self._show_mode(START)

    def show_loading(self, name: str):
        self.notice.hide()
        self.name_label.setText(name)
        self.detail.setText(" ")
        self._show_mode(LOADING)
        self._fit()
        self.cancel_button.setFocus()

    def show_step(self, value: int, maximum: int, detail: str):
        self.bar.setMaximum(maximum)
        self.bar.setValue(value)
        i18n.set_text(self.detail, detail)

    def end_loading(self):
        if self.mode == LOADING:
            self.show_start()

    def show_encoding(self, encoding_name: str, count: int | None, choices: list):
        self.notice.hide()
        i18n.set_text(self.problem, decode_problem(encoding_name, count))
        self.encoding_combo.clear()
        self.encoding_combo.addItems(choices)
        i18n.set_text(self.lossy_button, f"仍以 {encoding_name} 開啟")
        self._show_mode(ENCODING)
        self._fit()
        self.encoding_combo.setFocus()

    # ------------------------------------------------------------------ 提示、按鍵

    def show_notice(self, text: str, *fields):
        """不支援的格式、設定檔讀不到…：沒有本文，本文上方的提示列看不到，寫在這裡。fields：檔名，不轉繁簡。"""
        self._notice_text = (text, fields)
        self.notice.label.setText(fill(text, fields))
        self.notice.set_warning(True)
        self.notice.setVisible(bool(text))
        self._fit_notice()

    def refresh_language(self):
        text, fields = self._notice_text
        self.notice.label.setText(fill(text, fields))
        self._fit_notice()

    def on_escape(self) -> bool:
        """Esc：正在開啟、編碼不符是取消；開始那一頁收起提示。有做事回傳 True。"""
        if self.isHidden():
            return False
        if self.mode != START:
            self.cancelled.emit()
        elif self.notice.isHidden():
            return False
        else:
            self.notice.hide()
        return True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        side = _DROP_MARGINS[0] if self.width() >= _ROOMY else _DROP_MARGINS[1]
        self._drop_layout.setContentsMargins(side, _DROP_PAD, side, _DROP_PAD)
        self._fit()
        self._fit_notice()

    def _fit_notice(self):
        """跟下面的虛線框一樣寬；字比較長才放寬。"""
        if self.notice.isHidden():
            return
        margins = self.notice.layout().contentsMargins()
        extra = margins.left() + margins.right() + ICON + 2 * S8 + CTL_SM + S4
        words = self.notice.label.fontMetrics().horizontalAdvance(self.notice.label.text()) + extra
        self.notice.setFixedWidth(min(max(words, self._panels[START].sizeHint().width()), _NOTICE_WIDTH, self.width() - 2 * S12))
        self.notice.refit()

    def _fit(self):
        """正在開啟、編碼不符：檔名、說明會換行，高度要照寬度算好。"""
        width = min(_TEXT_WIDTH, self.width() - 2 * S12)
        for mode in (LOADING, ENCODING):
            panel = self._panels[mode]
            if panel.isHidden():
                continue
            for widget in panel.findChildren(QWidget):
                widget.ensurePolished()
            panel.layout().activate()
            panel.setFixedSize(width, panel.layout().totalHeightForWidth(width))

    def keyPressEvent(self, event):
        if self.mode == ENCODING and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.reload_button.click()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return False
