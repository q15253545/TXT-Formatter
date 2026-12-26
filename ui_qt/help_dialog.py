"""「說明」視窗（「更多」選單、F1）：章節標記、校對標記、設定檔。
每一節一個粗體標題、後面括號寫這一節的範圍；內容放在淺色底的表格裡，跟介面同一個字級。"""

import html
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from . import i18n
from .theme import S4, S8, S12, S16, S24
from .widgets import Divider, size_dialog


class HelpDialog(QDialog):
    def __init__(self, tokens, marker_guide, data_dir: Path, parent=None, on_restore=None):
        super().__init__(parent)
        self.setWindowTitle("說明")
        size_dialog(self, 640, 640)
        self._data_dir = Path(data_dir)
        self._tokens = tokens

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("panelScrollContent")
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        self._body = QVBoxLayout(content)
        self._body.setContentsMargins(S24, S16, S24, S12)
        self._body.setSpacing(S8)

        # 標記、路徑也用介面字體（<code> 會換成等寬字，跟旁邊的字對不齊）
        self._section("章節標記", "由使用者手動標記並寫入本文，便於排版；可設定匯出時移除",
                      self._table([(f"<span style='color:{tokens.pencil}'>{html.escape(mark)}</span>", detail)
                                   for mark, detail in marker_guide]))
        # 表格裡的刪除線、虛線照一般字色畫：Qt 的文字表格沒有另外指定線條顏色的寫法
        self._section("校對標記", "檢查清單的結果畫在本文上，僅影響顯示；可在本文的「顯示」關閉", self._table([
            (f"<span style='{style}'>{name}</span>", detail)
            for style, name, detail in (
                (f"color:{tokens.mark}; text-decoration:line-through", "紅筆", "勾選要刪、要改的字，理由在右側旁註"),
                (f"color:{tokens.mark}", "紅色波浪線", "從這裡分段、接回上一行，或需手動處理的字"),
                (f"color:{tokens.mark}", "紅色虛線", "找到、沒有勾選的字"),
                (f"background-color:{tokens.hit}", "黃底", "清單目前這一筆"),
                (f"color:{tokens.pencil}", "藍字", "不是原文：顯示中的章節標記、章節管理開關的預覽"),
            )]))

        # 設定檔：路徑本身就是連結（點了打開資料夾），右邊是還原預設
        link = QUrl.fromLocalFile(str(self._data_dir)).toString()
        path_label = QLabel(f"<a href='{link}' style='color:{tokens.key}'>{html.escape(str(self._data_dir))}</a>")
        path_label.setTextFormat(Qt.TextFormat.RichText)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        path_label.setOpenExternalLinks(False)
        path_label.linkActivated.connect(self._open_link)
        i18n.skip(path_label)
        row = QHBoxLayout()
        row.setSpacing(S12)
        row.addWidget(path_label, 1)
        self.restore_button = QPushButton("還原預設")
        self.restore_button.setEnabled(on_restore is not None)
        if on_restore is not None:
            self.restore_button.clicked.connect(lambda: on_restore(self))
        row.addWidget(self.restore_button)
        self._heading("設定檔", "辨識章節的組合、排版設定、開關與視窗大小")
        self._body.addLayout(row)
        self._body.addStretch(1)

        buttons = QDialogButtonBox()
        close_button = buttons.addButton("關閉", QDialogButtonBox.ButtonRole.AcceptRole)
        close_button.setObjectName("primary")
        close_button.clicked.connect(self.accept)
        # 按鈕列跟捲動區分開：上面一條分隔線，不會壓到最後一行說明
        outer.addWidget(Divider())
        footer = QWidget()
        footer.setObjectName("dialogFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        button_row = QVBoxLayout(footer)
        button_row.setContentsMargins(S24, S8, S24, S8)
        button_row.addWidget(buttons)
        outer.addWidget(footer)

    def _table(self, rows) -> str:
        """淺色底、沒有框線的兩欄表格；第一欄不換行。"""
        cells = "".join(
            f"<tr><td style='padding:{S4}px {S12}px; white-space:nowrap'>{first}</td>"
            f"<td style='padding:{S4}px {S12}px {S4}px 0'>{second}</td></tr>"
            for first, second in rows)
        return (f"<table width='100%' cellspacing='0' cellpadding='0' "
                f"bgcolor='{self._tokens.paper}'>{cells}</table>")

    def _heading(self, title: str, note: str):
        heading = QLabel(f"{html.escape(title)}<span style='font-weight:normal; color:{self._tokens.sub}'>"
                         f"（{html.escape(note)}）</span>")
        heading.setObjectName("appTitle")
        heading.setTextFormat(Qt.TextFormat.RichText)
        heading.setWordWrap(True)
        self._body.addWidget(heading)

    def _section(self, title: str, note: str, body_html: str):
        self._heading(title, note)
        body = QLabel(body_html)
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setWordWrap(True)
        self._body.addWidget(body)
        self._body.addSpacing(S8)
        self._body.addWidget(Divider())
        self._body.addSpacing(S8)

    def _open_link(self, url: str):
        self._data_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl(url))
