"""本文上方的提示列：一次一則、右邊 ✕，不擋操作。動作一般只有一個（做完的是「復原」）；more 是放在它前面的另一顆，
只給「查看」「開啟資料夾」這種不改本文的。

post(代號, 文字, …) 放一則，同一個代號的後一則蓋掉前一則；drop(代號) 拿掉。文字裡有章名、檔名時用 {} 佔位、
另外放在 fields：介面切成簡體時只轉換程式自己的字，書的內容照原樣。
先後：現在做不到的原因（HINT）、做完的動作（DONE）、檔案的提醒。前面的只是先蓋住：關掉、過期之後，後面的會再出現。"""

from dataclasses import dataclass
from typing import Callable

from PySide6.QtWidgets import QHBoxLayout, QWidget

from . import i18n
from .theme import S8, S12
from .widgets import NoticeBar

DONE = "done"              # 做完的動作：本文再改過就過期（MainWindow._notify_done）
HINT = "hint"              # 現在做不到、要先做別的（MainWindow._hint）


@dataclass
class Notice:
    key: str
    text: str
    action: tuple | None               # （按鈕文字, 按了做什麼）
    warn: bool                         # 前面加提醒圖示
    close_tip: str
    on_close: Callable | None          # 使用者按了 ✕（「這本書不再提示」要記下來）
    fields: tuple = ()                 # 填進文字裡 {} 的書名、章名
    more: tuple | None = None          # 放在 action 前面的另一顆

    def shown_text(self) -> str:
        return fill(self.text, self.fields)


def fill(text: str, fields=()) -> str:
    """程式的字照介面轉繁簡，fields（書的內容）照原樣填進去。"""
    text = i18n.T(text)
    return text.format(*fields) if fields else text


class BodyNotices(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._notices: dict[str, Notice] = {}
        self._shown: Notice | None = None
        self.bar = NoticeBar(closable=True)
        self.more_button = self.bar.add_button("")
        self.button = self.bar.add_button("")
        i18n.skip(self)                # 內容會變，切換繁簡時整則重寫（refresh_language）
        self.more_button.clicked.connect(lambda: self._act("more"))
        self.button.clicked.connect(lambda: self._act("action"))
        self.bar.dismissed.connect(self._close)
        layout = QHBoxLayout(self)
        layout.addWidget(self.bar)
        self.set_left(S12)
        self.hide()

    def set_left(self, left: int):
        """文字從本文的左邊開始對齊（提示列自己的內距要先扣掉）。"""
        self.layout().setContentsMargins(max(S12, left - S12), 0, S12, S8)

    def post(self, key: str, text: str, *, action: tuple | None = None, warn: bool = False, close_tip: str = "關閉",
             on_close: Callable | None = None, fields: tuple = (), more: tuple | None = None):
        self._notices[key] = Notice(key, text, action, warn, close_tip, on_close, tuple(fields), more)
        self._refresh()

    def drop(self, key: str):
        if self._notices.pop(key, None) is not None:
            self._refresh()

    def clear(self):
        self._notices.clear()
        self._refresh()

    def shown(self) -> Notice | None:
        return self._shown

    def has(self, key: str) -> bool:
        return key in self._notices

    def _refresh(self):
        notice = self._notices.get(HINT) or self._notices.get(DONE) or next(iter(self._notices.values()), None)
        self._shown = notice
        self.setVisible(notice is not None)
        if notice is None:
            return
        self.bar.label.setText(notice.shown_text())
        self.bar.set_warning(notice.warn)
        for button, choice in ((self.more_button, notice.more), (self.button, notice.action)):
            button.setVisible(choice is not None)
            button.setText(i18n.T(choice[0]) if choice else "")
        self.bar.close_button.setToolTip(i18n.T(notice.close_tip))
        self.bar.show()
        self.bar.refit()

    def _act(self, which: str = "action"):
        choice = getattr(self._shown, which, None)
        if choice is not None:
            choice[1]()

    def _close(self):
        notice = self._shown
        if notice is not None:
            self.drop(notice.key)
            if notice.on_close is not None:
                notice.on_close()

    def refresh_language(self):
        self._refresh()
