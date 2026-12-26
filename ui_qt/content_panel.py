"""「非正文內容」（功能列「非正文」）、「標點校對」（功能列「標點」）兩張清單。

目前是打開工具視窗的按鈕。「逐筆檢查」打開本文上方的逐筆檢查列（review_bar.py）：非正文內容一筆一筆跳過去看、
刪掉；整批刪除在非正文內容視窗裡，可以先逐筆看過再刪。
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .theme import S8, S12, S16
from .widgets import CardButton, PanelScroll, make_column_foot, make_column_header


class ActionPanel(QWidget):
    """一張只有幾顆動作按鈕的清單。actions：[（代號, 圖示, 文字）]，按了由 requested 送出代號。"""

    requested = Signal(str)

    def __init__(self, title: str, actions, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header, _header_layout = make_column_header(title)
        outer.addWidget(header)
        self._scroll = PanelScroll()
        outer.addWidget(self._scroll, 1)
        body = QVBoxLayout(self._scroll.content)
        body.setContentsMargins(S16, S12, S16, S12)
        body.setSpacing(S8)
        self.buttons: dict[str, CardButton] = {}
        for key, icon_name, text in actions:
            button = CardButton(icon_name, text)
            button.clicked.connect(lambda _checked=False, key=key: self.requested.emit(key))
            self.buttons[key] = button
            body.addWidget(button)
        body.addStretch(1)
        self.foot, _foot_layout = make_column_foot()
        outer.addWidget(self.foot)

    def focus_target(self) -> QWidget:
        """打開清單、按 F6 時焦點放哪裡。"""
        return self._scroll
