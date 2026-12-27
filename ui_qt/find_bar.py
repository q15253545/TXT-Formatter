"""尋找與取代：左邊的一張清單（功能列「尋找」、Ctrl+F）。

幾個刻意的設計：

* 結果清單只畫看得到的那幾列（hit_list.HitList），並限制最多保留幾筆：每一筆一個元件的話，上萬筆命中會讓程式卡死。
* 每一列從命中的字附近開始寫、截斷成一行：清單只是用來確認「是不是這一筆」，整段看右邊的本文。
* 正則模式不邊打邊搜尋，要按 Enter 或「搜尋」。使用者寫的正則可能花上
  好幾秒（例如 (a+)+ 這種巢狀量詞），每打一個字就跑一次等於邊打邊當。
* 只取代這一筆是選取列上的小按鈕，全部取代在底列、一定要按按鈕：分不出哪個是「這一筆」哪個是「全部」的話後果差很多。
"""

import re
import time
from html import escape

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from core import safe_regex
from core.line_diff import replaced_rows
from core.user_rules import RISKY_REGEX as _RISKY_REGEX
from . import i18n, icons
from .hit_list import HitList
from .theme import CTL_SM, CTL_XS, ICON, S8, S12, S16, active_tokens
from .widgets import IconButton, SearchInput, make_column_foot, make_column_header, snippet_button

# 結果清單一次最多列幾筆（一「頁」）。超過時在最後一筆按「下一個」會從那裡
# 接著往下找下一頁，不會跳回第一筆；「全部取代」不受這個上限影響（它直接在
# 整份文字上取代，不靠這份清單）。
MAX_MATCHES = 5000
# 在第一筆按「上一個」要繞到最後一筆時，最多往後載入幾頁（避免寫壞的正則
# 在超大檔案上一路跑下去）。
MAX_WRAP_PAGES = 200
# 搜尋最久跑多久（秒）。純文字搜尋不會碰到，正則寫得不好才會。
SEARCH_DEADLINE = 1.5
# A regex search slower than this (seconds) is not rerun automatically after every edit.
_AUTO_RESEARCH_LIMIT = 0.3
_SLOW_SEARCH = 0.5         # 搜尋超過幾秒，在狀態文字說花了多久

# Building blocks for the "+" menus next to the inputs (regex mode): (heading, ((label, text, hint), ...)).
# They are inserted at the caret, so several can be combined. In the text, "‸" is where the caret ends up
# (a selection is wrapped there) and «X» is a placeholder that gets selected, ready to be typed over.
REGEX_SNIPPETS = (
    ("位置", (
        ("行首", "^", "一行的開頭"),
        ("行尾", "$", "一行的結尾"),
        ("換行", r"\n", "兩行之間的換行（跨行時用）"),
        ("整行", "^.*$", "一整行，不含換行；例如「^.*A.*$」是有 A 的整行"),
    )),
    ("文字", (
        ("任意文字（最短）", ".*?", "同一行裡任意長度的文字，到最近的下一個條件為止"),
        ("任意文字（最長）", ".*", "同一行裡任意長度的文字，到最遠的下一個條件為止"),
        ("數字", r"\d+", "一串數字（半形、全形都算）"),
        ("中文數字", "[一二兩两三四五六七八九十百千萬万零〇]+", "一串中文數字"),
        ("空白", r"[ \t　]+", "半形、全形空白與 Tab"),
        ("連續問號", r"\?{2,}", "兩個以上的半形問號（轉存時丟掉的字常變成「??」）"),
    )),
    ("組合", (
        ("A 開頭、B 結尾", "«A».*?B", "從 A 到同一行最近的 B；插入後直接打字換掉 A，再把 B 改掉"),
        ("A 或 B", "(?:«A»|B)", "A、B 其中一個；插入後直接打字換掉 A，再把 B 改掉"),
        ("擷取 ( )", "(‸)", "括起來的部分，取代時可以用 $1、$2 代入；有選取文字時把它括起來"),
        ("出現兩次以上", "{2,}", "前一個字或 ( ) 連續出現兩次以上"),
        ("符號本身", "\\", "? . * + ( ) [ ] 這些符號有特別意思，前面加 \\ 才是找符號本身"),
    )),
    ("章節", (
        ("第…章", "第.*?章", "從「第」到同一行最近的「章」"),
        ("章號＋同行標題", "^第.*?章.*$", "一整行的「第○章 標題」"),
    )),
)
REPLACE_SNIPPETS = (
    ("代入", (
        ("第 1 組 ( )", "$1", "搜尋時第一個 ( ) 找到的內容"),
        ("第 2 組 ( )", "$2", "搜尋時第二個 ( ) 找到的內容"),
        ("整段找到的文字", "$0", "這一筆找到的整段文字"),
        ("換行", r"\n", "取代成換行"),
    )),
)


# Many editors write group references as $1 / ${name}; accept those too (not when escaped as \$).
_DOLLAR_GROUP = re.compile(r"(?<!\\)\$(?:(\d+)|\{(\w+)\})")

# 全部取代之後行數會不會變：可能對到換行的搜尋寫法（不認得的反斜線、「除了…以外」、括號問號開頭的都算）、可能多出換行的取代寫法
_MAY_CROSS_LINES = re.compile(r"\\[^dwSbB.()\[\]{}*+?^$|/\\-]|\[\^|\(\?|\n")
_MAY_BREAK_LINE = re.compile(r"\\[^g\d]")


def _dollar_groups(replacement: str) -> str:
    """Turn $1 / ${name} into Python group references; an escaped dollar sign stays a plain dollar sign."""
    return _DOLLAR_GROUP.sub(r"\\g<\1\2>", replacement).replace("\\$", "$")


class _ShiftEnter(QObject):
    """Shift+Enter in an input: run the callback instead of the plain Enter (returnPressed)."""

    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._callback = callback

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._callback()
            return True
        return False


# 取代文字裡代入的寫法：$1、${name}、\1、\g<1>、\g<name>
_REFERENCE = re.compile(r"(?<!\\)\$(?:(?P<a>\d+)|\{(?P<b>\w+)\})|(?<!\\)\\(?:(?P<c>[1-9]\d?)|g<(?P<d>\w+)>)")


class FindBar(QWidget):
    """不直接碰文件內容——每次搜尋都在呼叫端提供的純文字上重新比對，
    取代／取代全部才透過回呼請 MainWindow 動手修改編輯器內容。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("findPanel")

        self._matches: list[re.Match] = []
        self._current = -1
        # _truncated：這一頁之後還有命中（清單只列了前 MAX_MATCHES 筆）。
        self._truncated = False
        self._timed_out = False
        # 每一頁從正文的哪個位置開始找、前面已經有幾筆：編號才能接著算
        # （第 2 頁的第一筆是 5001），往回翻頁時也知道要從哪裡重找。
        self._page_starts: list[int] = [0]
        self._page_skips: list = [None]      # 每一頁開頭要略過的那一筆（見 _after）
        self._page_bases: list[int] = [0]
        # 搜尋結果記的是字元位置，正文一改就全部失效：記下當時的正文版本，
        # 取代前再比對一次，才不會把「改之前算出來的位置」套到新的正文上。
        self._source_version: object = None
        # 目前這批結果是用哪個搜尋字串、哪種模式找出來的：字串改了但計時器還沒
        # 重新搜尋的那一小段時間，按取代不能拿舊結果去改。None＝還沒搜尋過。
        self._source_query: object = None
        self._replace_failed = ""            # 全部取代沒有做成的原因；取代文字、搜尋文字一改就收掉
        self._research_timer = QTimer(self)
        self._research_timer.setSingleShot(True)
        self._research_timer.setInterval(250)
        self._research_timer.timeout.connect(self._run_search)
        self._edit_timer = QTimer(self)
        self._edit_timer.setSingleShot(True)
        self._edit_timer.setInterval(250)
        self._edit_timer.timeout.connect(self._research_after_edit)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header, header_layout = make_column_header("尋找與取代")
        self.replace_toggle = QPushButton("取代")
        self.replace_toggle.setProperty("ctl", "sm")
        self.replace_toggle.setCheckable(True)
        self.replace_toggle.toggled.connect(self._on_replace_toggled)
        self.replace_toggle.clicked.connect(
            lambda on: (self.replace_input if on and self.find_input.text() else self.find_input).setFocus())
        header_layout.addWidget(self.replace_toggle)
        outer.addWidget(header)

        root = QVBoxLayout()
        root.setContentsMargins(S16, 0, S16, S12)
        root.setSpacing(S8)
        outer.addLayout(root)

        self.find_input = SearchInput("尋找")
        self.find_input.textChanged.connect(self._on_text_changed)
        self.find_input.returnPressed.connect(self._on_return_pressed)
        # 輸入框的 Shift+Enter 也會送出 returnPressed（變成下一個）：先攔下來改成上一個
        self._shift_enter = _ShiftEnter(self._on_shift_return_pressed, self)
        self.find_input.installEventFilter(self._shift_enter)
        self.find_snippet_button = self._snippet_button(self.find_input, REGEX_SNIPPETS, "插入正則寫法")
        self.regex_button = QToolButton()
        self.regex_button.setText(".*")
        self.regex_button.setToolTip("正則表達式（按 Enter 或「搜尋」執行）")
        self.regex_button.setAccessibleName("正則表達式")
        self.regex_button.setCheckable(True)
        self.regex_button.setProperty("filled", True)
        self.regex_button.setProperty("ctl", "xs")
        self.regex_button.setFixedSize(CTL_XS, CTL_XS)
        self.regex_button.toggled.connect(self._on_regex_toggled)
        self.find_input.add_button(self.regex_button)
        root.addWidget(self.find_input)

        self.replace_input = SearchInput("取代為")
        # Enter＝取代這一筆（接著到下一筆）；全部取代一定要按按鈕，不會誤按
        self.replace_input.returnPressed.connect(self.replace_one)
        self.replace_input.textChanged.connect(self._on_replace_text_changed)
        self.replace_snippet_button = self._snippet_button(self.replace_input, REPLACE_SNIPPETS, "插入代入的寫法")
        root.addWidget(self.replace_input)

        # 第幾筆／共幾筆，或為什麼沒有結果；右邊是「搜尋」（只在正則模式）、上一個、下一個
        self._state_row = QWidget()
        self._state_row.setMinimumHeight(CTL_SM)
        row = QHBoxLayout(self._state_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(S8)
        self._state_icon = QLabel()
        row.addWidget(self._state_icon)
        self.match_label = QLabel()
        self.match_label.setObjectName("fileLabel")
        self.match_label.setWordWrap(True)
        row.addWidget(self.match_label, 1)
        self.search_button = QPushButton("搜尋")
        self.search_button.setProperty("ctl", "sm")
        self.search_button.clicked.connect(self._run_search)
        row.addWidget(self.search_button)
        self.prev_button = IconButton("chevron-left", "上一個（Shift+Enter）", ctl="sm")
        self.prev_button.clicked.connect(self.find_previous)
        self.next_button = IconButton("chevron-right", "下一個（Enter）", ctl="sm")
        self.next_button.clicked.connect(self.find_next)
        row.addWidget(self.prev_button)
        row.addWidget(self.next_button)
        root.addWidget(self._state_row)

        # 取代文字寫錯了：全部取代不能按
        self._replace_row = QWidget()
        row = QHBoxLayout(self._replace_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(S8)
        self._replace_icon = QLabel()
        row.addWidget(self._replace_icon)
        self.replace_label = QLabel()
        self.replace_label.setWordWrap(True)
        row.addWidget(self.replace_label, 1)
        root.addWidget(self._replace_row)

        self.results_list = HitList()
        self.results_list.moved.connect(self._go_to)
        self.results_list.opened.connect(lambda: self._on_open_text())
        self.results_list.act_requested.connect(self.replace_one)
        outer.addWidget(self.results_list, 1)

        self.foot, foot_layout = make_column_foot()
        self.replace_all_button = QPushButton("全部取代")
        self.replace_all_button.setObjectName("strong")
        self.replace_all_button.setProperty("ctl", "sm")
        self.replace_all_button.clicked.connect(self._on_replace_all_clicked)
        foot_layout.addWidget(self.replace_all_button, 1)
        outer.addWidget(self.foot)

        self._get_text = lambda: ""
        self._on_select = lambda start, end: None
        self._on_replace_one = lambda start, end, new_text: None
        self._on_replace_all_text = lambda new_text, count: None
        self._on_matches_changed = lambda spans, current: None
        self._get_version = lambda: None
        self._on_message = lambda text: None
        self._get_cursor = lambda: None
        self._on_open_text = lambda: None
        # How long the last search took: after an edit a fast search is simply rerun, a slow regex waits
        # until the next "next / previous".
        self._last_elapsed = 0.0
        self._on_replace_toggled(False)

    def _snippet_button(self, line_edit: SearchInput, groups, tooltip: str) -> IconButton:
        button = snippet_button(self, line_edit, groups, tooltip, ctl="xs")
        button.setVisible(False)          # only in regex mode
        line_edit.add_button(button)
        return button

    # ------------------------------------------------------------------

    def bind(self, get_text, on_select, on_replace_one, on_replace_all_text, on_matches_changed,
             get_version=None, on_message=None, get_cursor=None, chapter_at=None, on_open_text=None):
        """由 MainWindow 注入：怎麼取得目前文字與它的版本、選取一段範圍、
        取代單筆、用新的整份文字做全部取代、命中清單改變時怎麼畫反白。
        get_cursor：本文目前的選取（起, 迄），Python 字元位置；下一個／上一個從這裡開始找。
        chapter_at(位置)：那個字在哪一章；on_open_text：焦點到本文。"""
        self._get_text = get_text
        self._on_select = on_select
        self._on_replace_one = on_replace_one
        self._on_replace_all_text = on_replace_all_text
        self._on_matches_changed = on_matches_changed
        self._get_version = get_version or self._get_version
        self._on_message = on_message or self._on_message
        self._get_cursor = get_cursor or self._get_cursor
        self.results_list.chapter_at = chapter_at or self.results_list.chapter_at
        self._on_open_text = on_open_text or self._on_open_text

    def focus_target(self) -> QLineEdit:
        """打開清單、按 F6 時焦點放哪裡。"""
        return self.find_input

    def focus_input(self):
        self.find_input.setFocus()
        self.find_input.selectAll()

    def focus_replace(self):
        """Ctrl+H：展開取代。還沒打要找什麼時先到尋找欄。"""
        self.set_replace_open(True)
        target = self.replace_input if self.find_input.text() else self.find_input
        target.setFocus()
        target.selectAll()

    def refresh(self):
        """Panel opened, theme changed: highlight the matches again (search again only if the text changed),
        without moving the caret."""
        if self._waiting():
            self._show_state()
        elif self._is_stale():
            self._run_search(select=False)
        else:
            self._show_page(select=False)

    def spans(self) -> list[tuple[int, int]]:
        return [(match.start(), match.end()) for match in self._matches]

    # ------------------------------------------------------------------ 取代那一列（記住展開沒有）

    def replace_open(self) -> bool:
        return self.replace_toggle.isChecked()

    def set_replace_open(self, on: bool):
        self.replace_toggle.setChecked(on)

    def _on_replace_toggled(self, on: bool):
        self.replace_input.setVisible(on)
        self.results_list.set_action("只取代這筆" if on else "")
        self._show_state()

    def _on_replace_text_changed(self, _text):
        self._replace_failed = ""
        self._show_state()

    # ------------------------------------------------------------------ 搜尋

    def _compiled(self) -> tuple:
        """（編好的搜尋字串, 錯誤）；沒打字是 (None, None)。"""
        text = self.find_input.text()
        if not text:
            return None, None
        if self.regex_button.isChecked():
            # 使用者寫的正則交給 safe_regex：寫法不好時能在期限內停下來，不會卡死介面。
            # MULTILINE: ^ and $ match at every line, like other editors (the text is a novel, one paragraph per line).
            try:
                return safe_regex.compile(text, re.MULTILINE), None
            except safe_regex.errors as error:
                return None, error
        return re.compile(re.escape(text)), None

    def _pattern(self):
        return self._compiled()[0]

    def _waiting(self) -> bool:
        """正則打好了還沒執行。"""
        return self.regex_button.isChecked() and bool(self.find_input.text()) and self._source_query != self._query_key()

    def _on_regex_toggled(self, checked: bool):
        for button in (self.find_snippet_button, self.replace_snippet_button):
            button.setVisible(checked)
        self.find_input.fit()
        self.replace_input.fit()
        if checked:
            self._clear_results()              # 按 Enter 或「搜尋」才執行
        else:
            self._run_search()

    def _on_text_changed(self, _text):
        self._replace_failed = ""
        if self.regex_button.isChecked():
            # 正則可能很慢，不邊打邊跑；先把舊結果清掉免得誤會。
            self._clear_results()
            return
        self._research_timer.start()

    def _on_return_pressed(self):
        if self._matches and self._source_query == self._query_key():
            self.find_next()
        else:
            self._run_search()

    def _on_shift_return_pressed(self):
        if self._matches and self._source_query == self._query_key():
            self.find_previous()
        else:
            self._run_search()

    def invalidate(self):
        """正文變了：位置全部作廢，但結果不清掉——停一下就在新的正文上重找（游標不動），
        下一個／上一個從游標的位置接著走。很慢的正則不自動重找，等按下一個／上一個再找。"""
        self._source_version = None
        self._on_matches_changed([], -1)          # the old positions would highlight the wrong text
        if not (self.isVisible() and self.find_input.text()) or self._waiting():
            return
        if self._too_slow():
            self._show_state()
            return
        self._edit_timer.start()

    def _too_slow(self) -> bool:
        """這個正則跑得慢：本文改過之後不自動重找。"""
        return self.regex_button.isChecked() and self._last_elapsed > _AUTO_RESEARCH_LIMIT

    def _research_after_edit(self):
        if self.isVisible() and self.find_input.text() and self._source_version != self._get_version():
            self._run_search(select=False)

    def _clear_results(self):
        self._research_timer.stop()            # 剛才排著要重找的不能把還沒執行的正則跑掉
        self._edit_timer.stop()
        self._matches = []
        self._current = -1
        self._truncated = self._timed_out = False
        self._source_query = None
        self._page_starts, self._page_bases = [0], [0]
        self._page_skips = [None]
        self._show_page(select=False)

    def _query_key(self):
        return self.find_input.text(), self.regex_button.isChecked()

    def _is_stale(self) -> bool:
        return self._source_version != self._get_version() or self._source_query != self._query_key()

    def _stale_message(self, action: str) -> str:
        if self._source_version != self._get_version():
            return f"本文已變更，搜尋結果已更新，請確認後再{action}"
        return f"搜尋字串已變更，已重新搜尋，請確認後再{action}"

    def _collect(self, pattern, content, start=0, skip=None):
        """從 start 開始逐筆取出命中，超過上限或時間就停下來。

        finditer 從中間開始找時，^ 仍然只認真正的行首，所以接著找下一頁的
        結果跟一次找完是一樣的。

        正則寫得不好時 finditer 本身可能就很慢，這裡擋得住「命中太多」與
        「整體太久」；單一次比對就卡住的極端情況由 safe_regex 的逾時中止
        （有裝 regex 套件時），已經找到的照樣列出。

        skip：上一頁最後一筆是空字串命中時，這一頁從同一個位置重找，第一筆
        會是它自己，略過。"""
        matches, deadline = [], time.monotonic() + SEARCH_DEADLINE
        try:
            for match in safe_regex.finditer(pattern, content, start, timeout=SEARCH_DEADLINE + 1.0):
                if skip is not None and not matches and match.span() == skip:
                    skip = None
                    continue
                matches.append(match)
                if len(matches) >= MAX_MATCHES:
                    return matches, True
                if not len(matches) % 512 and time.monotonic() > deadline:
                    return matches, True
        except safe_regex.RegexTimeout:
            self._timed_out = True
            return matches, True
        return matches, False

    @staticmethod
    def _after(match):
        """下一頁從哪裡接著找：（起點, 要略過的那一筆）。

        空字串的命中不能直接往後挪一格：同一個位置可能先有空字串命中、再有一筆
        非空的命中（例如 (?=a)|a），跳過就漏掉了。改成從同一個
        位置重找、略過重複的空字串那一筆，結果跟一次找完完全一樣。"""
        if match.end() > match.start():
            return match.end(), None
        return match.start(), match.span()

    def _load_first_page(self, pattern, content):
        self._page_starts, self._page_bases = [0], [0]
        self._page_skips = [None]
        self._matches, self._truncated = self._collect(pattern, content, 0)

    def _load_next_page(self, pattern, content) -> bool:
        """這一頁之後還有命中就載入下一頁；已經是最後一頁回傳 False。"""
        if not (self._truncated and self._matches):
            return False
        start, skip = self._after(self._matches[-1])
        if start > len(content):
            self._truncated = False
            return False
        matches, truncated = self._collect(pattern, content, start, skip)
        if not matches:
            self._truncated = False      # 剛好是 5000 的倍數，其實已經到底
            return False
        self._page_bases.append(self._page_bases[-1] + len(self._matches))
        self._page_starts.append(start)
        self._page_skips.append(skip)
        self._matches, self._truncated = matches, truncated
        return True

    def _load_previous_page(self, pattern, content) -> bool:
        if len(self._page_starts) < 2:
            return False
        self._page_starts.pop()
        self._page_bases.pop()
        self._page_skips.pop()
        self._matches, self._truncated = self._collect(pattern, content, self._page_starts[-1],
                                                       self._page_skips[-1])
        return True

    def _show_page(self, select: bool = True):
        """換頁之後：編號、結果清單、本文反白、選取目前這一筆全部重畫。"""
        self.results_list.set_matches(self._matches)
        self._show_state()
        self._on_matches_changed(self.spans(), self._current)
        if select:
            self._select_current()
        else:
            self.results_list.choose(self._current)

    def _cursor_start(self):
        cursor = self._get_cursor()
        return cursor[0] if cursor else None

    def _run_search(self, *, resume_at: int | None = None, select: bool = True, skip_empty: bool = False):
        """resume_at：從這個位置接著找（取代一筆之後、或游標的位置）；沒給就從游標開始。
        select=False：只更新結果與目前第幾筆，不移動本文的游標（正文改過後重找、切換主題）。
        只接受關鍵字參數，免得按鈕的 clicked(bool) 被當成位置傳進來。"""
        self._research_timer.stop()
        self._edit_timer.stop()
        if resume_at is None:
            resume_at = self._cursor_start()
        pattern = self._pattern()
        content = self._get_text()
        self._source_version = self._get_version()
        self._source_query = self._query_key()
        self._truncated = False
        self._timed_out = False
        if pattern is None or not content:
            self._matches = []
            self._current = -1
            self._page_starts, self._page_bases = [0], [0]
            self._page_skips = [None]
        else:
            started = time.monotonic()
            self._load_first_page(pattern, content)
            self._current = 0 if self._matches else -1
            if resume_at is not None and self._matches:
                # 取代完第 5 筆應該停在下一筆，不是跳回整份文字的第一筆——
                # 使用者刻意跳過的那幾筆又會被選到，一不注意就取代錯了。
                self._seek(pattern, content, resume_at, forward=True, skip_empty=skip_empty)
            self._last_elapsed = time.monotonic() - started
            if self._last_elapsed > _SLOW_SEARCH and not self._timed_out:
                self._on_message(f"搜尋花了 {self._last_elapsed:.1f} 秒")
        self._show_page(select)

    # ------------------------------------------------------------------ 狀態

    def _state(self) -> tuple:
        """（要不要提醒圖示, 文字, 滑鼠提示）。"""
        pattern, error = self._compiled()
        if error is not None:
            return True, "括號沒有成對，或寫法不完整", str(error)
        if self._waiting():
            if _RISKY_REGEX.search(self.find_input.text()):
                return True, "這個寫法在長文字上可能很慢", ""
            if not safe_regex.HAS_TIMEOUT:
                # 沒有 regex 套件就沒有逾時保護（打包版有附）：寫法不好的正則可能讓程式停住
                return True, "沒有安裝 regex 套件，太慢的寫法無法中途停止", "pip install regex"
            return False, "按 Enter 或「搜尋」執行", ""
        if self._timed_out:
            return True, f"搜尋逾時，只列出前 {self._page_bases[-1] + len(self._matches):,} 筆", ""
        if self._source_version != self._get_version() and self._too_slow():
            return True, "本文已變更，請重新搜尋", ""
        if not self._matches:
            return False, "找不到符合的文字", ""
        base = self._page_bases[-1]
        shown = f"{base + self._current + 1:,}" if self._current >= 0 else "–"
        return False, f"{shown} / {base + len(self._matches):,}{'+' if self._truncated else ''}", ""

    def _replace_problem(self) -> str:
        """取代文字哪裡寫錯了；沒有是空字串。"""
        if not (self.replace_open() and self.regex_button.isChecked() and self._matches):
            return ""
        replacement = self.replace_input.text()
        try:
            self._matches[0].expand(_dollar_groups(replacement))
            return ""
        except (IndexError, *safe_regex.errors):
            pattern = self._matches[0].re
            for found in _REFERENCE.finditer(replacement):
                name = next(filter(None, found.groupdict().values()))
                if int(name) > pattern.groups if name.isdigit() else name not in pattern.groupindex:
                    return f"取代文字的 {found.group()} 沒有對應的括號"
            return "取代文字的寫法不完整"

    def _show_state(self):
        typed, listed = bool(self.find_input.text()), bool(self._matches)
        warn, text, tip = self._state()
        self._state_row.setVisible(typed)
        self._write(self._state_icon, self.match_label, warn, text)
        self.match_label.setToolTip(escape(tip))
        self.search_button.setVisible(self.regex_button.isChecked())
        self.search_button.setEnabled(self._compiled()[1] is None)
        for button in (self.prev_button, self.next_button):
            button.setVisible(listed)
        problem = self._replace_failed or self._replace_problem()
        self._replace_row.setVisible(bool(problem))
        self._write(self._replace_icon, self.replace_label, True, problem)
        self.replace_all_button.setVisible(listed and self.replace_open())       # 底列一直在，三欄才連成一條
        self.replace_all_button.setEnabled(not problem or bool(self._replace_failed))
        i18n.set_text(self.replace_all_button, "全部取代" if self.replace_input.text() else "全部刪除")

    @staticmethod
    def _write(icon: QLabel, label: QLabel, warn: bool, text: str):
        icon.setVisible(warn)
        if warn:
            icon.setPixmap(icons.make_icon("triangle-alert", active_tokens().warn, ICON).pixmap(ICON, ICON))
        name = "stateWarn" if warn else "fileLabel"
        if label.objectName() != name:
            label.setObjectName(name)
            label.style().unpolish(label)
            label.style().polish(label)
        i18n.set_text(label, text)

    def refresh_theme(self):
        self._show_state()

    # ------------------------------------------------------------------ 上一個、下一個

    def _select_current(self):
        if 0 <= self._current < len(self._matches):
            match = self._matches[self._current]
            self._on_select(match.start(), match.end())
            self.results_list.choose(self._current)

    def _move_within_page(self):
        self._show_state()
        self._on_matches_changed(self.spans(), self._current)
        self._select_current()

    def _caret_away(self):
        """The caret isn't on the current match (the user clicked or typed elsewhere): its selection, else None."""
        cursor = self._get_cursor()
        if cursor is None:
            return None
        if 0 <= self._current < len(self._matches) and self._matches[self._current].span() == tuple(cursor):
            return None
        return cursor

    def _seek(self, pattern, content, position: int, forward: bool, skip_empty: bool = False):
        """Make the match nearest to `position` current: the first one starting at or after it (forward), or the
        last one starting before it; past either end, wrap around. The result list only holds one page, so first
        get to the page that covers `position` (the pages are consecutive and start at the document start)."""
        if self._page_starts[-1] > position:
            self._load_first_page(pattern, content)
        while self._truncated and self._matches and self._matches[-1].start() < position:
            if not self._load_next_page(pattern, content):
                break
        if forward:
            # skip_empty：剛取代的是空字串的命中（$、\b、(?=…)），取代後同一個位置還是同一個命中：
            # 略過它才會往下一筆走，不然每按一次都改在同一處。同位置有字的命中照樣算。
            index = next((i for i, match in enumerate(self._matches) if match.start() >= position
                          and not (skip_empty and match.start() == position == match.end())), None)
            if index is None:                       # after the last match: back to the first
                if len(self._page_starts) > 1:
                    self._load_first_page(pattern, content)
                index = 0
        else:
            index = next((i for i in range(len(self._matches) - 1, -1, -1)
                          if self._matches[i].start() < position), None)
            if index is None:
                if self._load_previous_page(pattern, content):
                    index = len(self._matches) - 1
                else:                               # before the first match: round to the very last one
                    for _ in range(MAX_WRAP_PAGES):
                        if not self._load_next_page(pattern, content):
                            break
                    index = len(self._matches) - 1
        self._current = index if self._matches else -1

    def _go_from_caret(self, forward: bool) -> bool:
        """下一個／上一個從游標的位置開始（正文改過就先在新的正文上重找）。有處理回傳 True。"""
        if self._source_version != self._get_version() and self.find_input.text():
            self._run_search(select=False)
        cursor = self._caret_away()
        if cursor is None or not self._matches:
            return False
        pattern, content = self._pattern(), self._get_text()
        if pattern is None:
            return False
        self._seek(pattern, content, cursor[0], forward)
        self._show_page()
        return True

    def find_next(self):
        if self._go_from_caret(True) or not self._matches:
            return
        if self._current + 1 < len(self._matches):
            self._current += 1
            self._move_within_page()
            return
        # 這一頁的最後一筆：後面還有就載入下一頁，真的到底了才繞回第一筆。
        pattern, content = self._pattern(), self._get_text()
        if pattern is None:
            return
        if not self._load_next_page(pattern, content) and len(self._page_starts) > 1:
            self._load_first_page(pattern, content)
        self._current = 0 if self._matches else -1
        self._show_page()

    def find_previous(self):
        if self._go_from_caret(False) or not self._matches:
            return
        if self._current > 0:
            self._current -= 1
            self._move_within_page()
            return
        pattern, content = self._pattern(), self._get_text()
        if pattern is None:
            return
        if not self._load_previous_page(pattern, content):
            # 第一筆再往前：繞到整份文字的最後一筆，中間的頁一路載過去。
            for _ in range(MAX_WRAP_PAGES):
                if not self._load_next_page(pattern, content):
                    break
        self._current = len(self._matches) - 1 if self._matches else -1
        self._show_page()

    def _go_to(self, row: int):
        """點了清單、用方向鍵走到第 row 筆。本文剛改過的話位置對不上：重找，停在它後面最近的一筆。"""
        if self._is_stale():
            self._run_search(resume_at=self._matches[row].start())
            return
        self._current = row
        self._move_within_page()

    # ------------------------------------------------------------------ 取代

    def _expand(self, match) -> str | None:
        """算出這一筆要換成什麼。正則模式支援 \\1、\\g<name> 這類群組代入；
        純文字模式原樣取代，反斜線不特別處理。寫法有錯是 None（_replace_problem 會說）。"""
        replacement = self.replace_input.text()
        if not self.regex_button.isChecked():
            return replacement
        try:
            return match.expand(_dollar_groups(replacement))
        except (IndexError, *safe_regex.errors):
            return None

    def replace_one(self):
        """選取列的「只取代這筆」、取代欄的 Enter：換掉目前這一筆，接著到下一筆。"""
        if self._is_stale():
            message = self._stale_message("取代")
            self._run_search()
            self._on_message(message)
            return
        if not (0 <= self._current < len(self._matches)):
            return
        match = self._matches[self._current]
        replacement = self._expand(match)
        if replacement is None:
            return
        # 這一筆前面的文字沒動過，所以取代後的位置直接用舊位置加上新字串長度。
        resume_at = match.start() + len(replacement)
        self._on_replace_one(match.start(), match.end(), replacement)
        self._run_search(resume_at=resume_at, skip_empty=match.start() == match.end())

    def _on_replace_all_clicked(self):
        if self._is_stale():
            message = self._stale_message("全部取代")
            self._run_search()
            self._on_message(message)
            return
        pattern = self._pattern()
        content = self._get_text()
        if pattern is None or not content:
            return
        replacement = self.replace_input.text()
        try:
            # 直接在整份文字上取代：結果清單有筆數上限，不能拿來當取代依據，
            # 否則「全部取代」會變成「取代前面幾筆」。
            if self.regex_button.isChecked():
                new_content, count = safe_regex.subn(pattern, _dollar_groups(replacement), content)
                rows = self._replaced_rows(pattern, content, new_content)
            else:
                new_content, count = pattern.subn(lambda _m: replacement, content)
                rows = range(content.count("\n") + 1)           # 兩格都打不出換行：一行還是一行
        except safe_regex.RegexTimeout:
            self._replace_failed = "取代逾時，本文沒有變更"
            self._show_state()
            return
        except (IndexError, *safe_regex.errors):
            self._show_state()                 # _replace_problem 會說哪裡寫錯
            return
        if not count:
            return
        self._on_replace_all_text(new_content, count, rows)
        self._run_search()

    def _replaced_rows(self, pattern, content: str, new_content: str):
        """正則的全部取代：新的每一行原本是第幾行（可能接行、拆行）；找太久是 None，由本文自己比對。"""
        if new_content.count("\n") == content.count("\n") and not _MAY_CROSS_LINES.search(pattern.pattern):
            return range(content.count("\n") + 1)
        breaking = _MAY_BREAK_LINE.search(_dollar_groups(self.replace_input.text()))
        edits, deadline = [], time.monotonic() + SEARCH_DEADLINE
        try:
            for number, match in enumerate(safe_regex.finditer(pattern, content, timeout=SEARCH_DEADLINE + 1.0)):
                if breaking or "\n" in match.group():
                    edits.append((*match.span(), (self._expand(match) or "").count("\n")))
                if not number % 512 and time.monotonic() > deadline:
                    return None
        except safe_regex.RegexTimeout:
            return None
        return replaced_rows(content, edits)
