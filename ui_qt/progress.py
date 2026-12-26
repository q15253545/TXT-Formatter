"""進行中：要等一段時間的工作，0.4 秒還沒好才出現（很快做完的不閃一下）。

    with Progress(主視窗, "開啟檔案", 檔名) as progress:
        if not progress.step(86, 240, "讀取第 86／240 頁"): 使用者取消了，不留半份結果就離開

還沒開檔時寫在整頁的「正在開啟」（pages.py），已經開著檔案時是小視窗。工作在主執行緒做，每一步讓 Qt 處理一次事件，
畫面才會動、取消才按得到；這段期間主視窗的其他操作一律擋住，不然會在讀到一半時又開一個檔。"""

import time

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QProgressBar, QWidget

from . import i18n
from .dialogs import veiled
from .theme import S8, S12, S16
from .widgets import WrapAnywhereLabel
from .window_frame import add_button, dialog_frame, place_near_top

DELAY = 0.4               # 幾秒還沒好才出現
REFRESH = 0.03            # 多久更新一次畫面：每一步都更新的話，光畫進度就要好幾倍的時間
PROGRESS_WIDTH = 420


class ProgressDialog(QDialog):
    """「讀取第 86／240 頁」。不能取消的沒有按鈕、沒有 ✕，按鍵全部擋下。"""

    def __init__(self, parent, title: str, name: str, cancellable: bool):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self._cancellable = cancellable
        self.cancelled = False
        if not cancellable:
            self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint)
        content, footer = dialog_frame(self, margins=(S16, S12, S16, S16), enter_submits=True)
        content.setSpacing(S8)
        self.name_label = WrapAnywhereLabel(name)
        self.name_label.setObjectName("progressName")
        content.addWidget(self.name_label)
        self.bar = QProgressBar()
        content.addWidget(self.bar)
        self.detail = QLabel(" ")
        self.detail.setObjectName("fileLabel")
        self.detail.setWordWrap(True)
        content.addWidget(self.detail)
        footer.addStretch(1)
        self.cancel_button = add_button(footer, "取消", self.reject)
        self.default_button = self.cancel_button
        if not cancellable:                 # 分隔線和按鈕列都不要
            for index in (1, 2):
                self.layout().itemAt(index).widget().hide()

    def show_step(self, value: int, maximum: int, detail: str):
        self.bar.setMaximum(maximum)
        self.bar.setValue(value)
        self.detail.setText(i18n.T(detail))

    def reject(self):
        """取消、Esc、✕：只記下來，工作走到下一步才停。"""
        if self._cancellable:
            self.cancelled = True

    def closeEvent(self, event):
        event.ignore()
        self.reject()

    def keyPressEvent(self, event):
        if self._cancellable:
            super().keyPressEvent(event)
        else:
            event.accept()

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            for widget in self.findChildren(QWidget):
                widget.ensurePolished()
            self.layout().activate()
            self.setFixedSize(PROGRESS_WIDTH, self.layout().totalHeightForWidth(PROGRESS_WIDTH))
            place_near_top(self)
            if self._cancellable:
                self.cancel_button.setFocus()


class _InputGate(QObject):
    """整頁的「正在開啟」不是模式視窗：除了那一頁上的「取消」和 Esc，其他操作都先擋住。"""

    _INPUT = {
        QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride, QEvent.Type.InputMethod,
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
        QEvent.Type.Wheel, QEvent.Type.ContextMenu, QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop,
    }

    def __init__(self, page: QWidget, cancel):
        super().__init__()
        self._page, self._cancel = page, cancel

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.Shortcut and isinstance(watched, (QShortcut, QAction)):
            if event.key() == QKeySequence(Qt.Key.Key_Escape):      # 主視窗有 Esc 快捷鍵，按鍵事件不會送到這裡
                self._cancel()
            return True
        if kind not in self._INPUT or not isinstance(watched, QWidget):
            return False
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self._cancel()
            return True
        return not (watched is self._page or self._page.isAncestorOf(watched))


class Progress:
    """window：主視窗（window.progress 是正在跑的那一個，關閉視窗、拖曳檔案前要看）。cancellable=False：做完才能關閉程式。
    page：整頁的那一頁（pages.StatePage），沒開檔時給；其他時候是小視窗。over：小視窗放在哪個視窗上面，不給就是主視窗。"""

    def __init__(self, window, title: str, name: str = "", *, cancellable: bool = True, page=None, over=None):
        self._window, self._title, self._name = window, title, name
        self.cancellable = cancellable
        self._page = page
        self._over = over or window
        self._started = time.perf_counter()
        self._shown_at = 0.0
        self._dialog = self._veil = self._gate = None
        self._cancelled = False
        self._outer = None

    def __enter__(self):
        self._outer, self._window.progress = self._window.progress, self
        return self

    def __exit__(self, *_error):
        self._window.progress = self._outer
        self.pause()

    def pause(self):
        """要問使用者之前先收起來（不然詢問會被擋住）；下一次 step() 再出現。"""
        if self._gate is not None:
            QApplication.instance().removeEventFilter(self._gate)
            self._gate = None
            self._page.end_loading()
        if self._dialog is not None:
            self._cancelled = self.cancelled
            self._dialog.hide()
            self._dialog.deleteLater()
            self._veil.__exit__()
            self._dialog = self._veil = None

    @property
    def shown(self) -> bool:
        return self._dialog is not None or self._gate is not None

    @property
    def cancelled(self) -> bool:
        return self._cancelled or (self._dialog is not None and self._dialog.cancelled)

    def cancel(self):
        if self.cancellable:
            self._cancelled = True

    def rename(self, name: str):
        """換成下一個檔案。"""
        self._name = name
        if self._dialog is not None:
            self._dialog.name_label.setText(name)

    def step(self, value: int, maximum: int, detail: str, *, now: bool = False) -> bool:
        """做到哪裡了；回傳 False＝使用者取消。now：已經知道要等很久（大檔），不用等 0.4 秒。"""
        moment = time.perf_counter()
        if not self.shown:
            if not now and moment - self._started < DELAY:
                return True
            self._show()
        if now or value >= maximum or moment - self._shown_at >= REFRESH:
            (self._dialog or self._page).show_step(value, maximum, detail)
            QApplication.processEvents()
            self._shown_at = time.perf_counter()
        return not self.cancelled

    def _show(self):
        if self._page is not None:
            self._page.show_loading(self._name)
            self._gate = _InputGate(self._page, self.cancel)
            QApplication.instance().installEventFilter(self._gate)
            return
        self._dialog = ProgressDialog(self._over, self._title, self._name, self.cancellable)
        self._veil = veiled(self._over)
        self._veil.__enter__()
        self._dialog.show()
