"""主視窗各部分（main_window 與 window_* mixin）共用的常數與小工具：行號換算、目錄標籤、
版面監看。"""

import bisect
import difflib
import os
import re

from PySide6.QtCore import QEvent, QObject, QRegularExpression
from PySide6.QtGui import QTextCursor

from core.chapter_parse import CN_NUM_FLOAT_PATTERN, compact_toc_label

from .theme import BODY_PX

MAX_HISTORY_STEPS = 30
# 復原歷史每步都保存一份完整正文，必須設上限才不會把記憶體吃光。
MAX_HISTORY_CHARS = 30_000_000
# 但無論文件多大，至少保留這麼多步，否則「復原」會形同失效。
MIN_HISTORY_STEPS = 3
# 輸入時多久沒有新的按鍵才視為一次「停頓」、存成一個復原步驟；
# 不是每個按鍵都存一份，那樣復原歷史會被打字過程灌爆。
TYPING_CHECKPOINT_DELAY_MS = 450
AUTO_TOC_REFRESH_SECONDS = 0.15   # 重建目錄在這之內的書，打字停下來就自動更新目錄

DEFAULT_STRUCTURE_MODE = "自動判斷"

# 能開的檔案：TXT，和只取文字的 Word（.docx）、EPUB、PDF；存檔一律是 TXT（或匯出 EPUB）
OPENABLE_EXTENSIONS = (".txt", ".docx", ".epub", ".pdf")
OPEN_FILE_FILTER = "文字檔 (*.txt *.docx *.epub *.pdf);;所有檔案 (*)"
OPENABLE_NAMES = "TXT、Word（.docx）、EPUB、PDF"
WORD_ENCODING = "docx"        # detected_encoding 的值：Word 檔沒有文字編碼
EPUB_ENCODING = "epub"        # EPUB 也一樣（裡面的 XHTML 自己宣告編碼）
PDF_ENCODING = "pdf"          # PDF 也是（字是照字型對照表取出來的）
# 讀取編碼的選單：名稱 → Python 的編碼名稱；「自動」是重新偵測
ENCODING_CODECS = {"UTF-8": "utf-8", "UTF-16": "utf-16", "Big5": "big5", "GB18030": "gb18030"}
ENCODING_CHOICES = ["自動", *ENCODING_CODECS]


def encoding_label(codec: str) -> str:
    """編碼在畫面上的名稱：選單上有的照選單寫（big5 → Big5）。"""
    return next((name for name, value in ENCODING_CODECS.items() if value == codec), codec.upper())


_PACKAGED_ENCODINGS = {".docx": WORD_ENCODING, ".epub": EPUB_ENCODING, ".pdf": PDF_ENCODING}


def openable(path: str) -> bool:
    return bool(path) and path.lower().endswith(OPENABLE_EXTENSIONS)


def packaged_encoding(path: str) -> str | None:
    """Word、EPUB、PDF 讀出來就是 Unicode，沒有文字編碼可偵測、可選：回傳代替編碼名稱的值；TXT 回傳 None。"""
    return _PACKAGED_ENCODINGS.get(os.path.splitext(path)[1].lower())

EDITOR_BASE_FONT_PX = BODY_PX      # 本文縮放 100% 的字級
EDITOR_ZOOM_MIN = 50
EDITOR_ZOOM_MAX = 300

# 本文裡最多同時畫幾個搜尋反白；超過就只畫目前這一筆。
MAX_HIGHLIGHT_SPANS = 800

# 四種行尾標記的意義。說明框要列給使用者看，所以文字放在這裡集中管理，
# 不要散在各個提示字串裡（core/title_markers.py 是判讀它們的地方）。
MARKER_GUIDE = [
    ("[::]", "手動加入目錄，這一行是章節標題"),
    ("[::X]", "保留正文，手動排除於目錄"),
    ("[::W]", "手動設為作品標題（多作品合集的各部作品）"),
    ("[::T]", "手動設為特殊標題（序章、後記這類沒有編號的標題）"),
]

# 章節問題「選項」的預覽開關：狀態文字的結尾
_PREVIEW_NOTE = "（預覽：一鍵排版時一起寫進本文，也可以先在目錄上方按「套用到本文」）"


# 視窗預設大小的上限；實際大小還會被螢幕可用區域夾住（見 _fit_to_screen）。
DEFAULT_WINDOW_SIZE = (1360, 860)
WARM_START_DELAY_MS = 500
WARM_CHUNK_LINES = 600
# Lines still to warm that are simply warmed on the spot when a scan window opens (about 0.3 s)
WARM_NOW_LINES = 20000
PATCH_LIMIT = 20000             # 整份改本文只動到這麼多處以內：只換那幾行（main_window._patch_text），更多就整份換
PENDING_LINE_MAP_LIMIT = 32     # 行號位移累積幾次就折成一張表（見 _push_line_map）
MERGE_WARN_BYTES = 30_000_000   # 合併的檔合計超過這麼大先問（合成一份後排版、檢查都很慢）


# 行尾持久標記（連同前面的空白），畫面上要隱藏；規則與 core.title_markers 一致。
_MARKER_REGEX = QRegularExpression(r"\s*\[::[XxWwTt]?\]\s*$")

# 「第十二章」「第3.5回」「第二卷」這類編號開頭。
_HEADING_NUMBER_REGEX = re.compile(r"^第\s*" + CN_NUM_FLOAT_PATTERN + r"\s*[章回節节折幕卷集篇部]")


_KEEP_OPCODES = 6
_known_opcodes: dict = {}          # 最近幾次的比對：復原、重做會再比一次同樣的兩份（方向相反）


def _opcodes_key(old: list, new: list) -> tuple:
    return len(old), len(new), hash(tuple(old)), hash(tuple(new))


def _keep_opcodes(key: tuple, opcodes: list):
    _known_opcodes.pop(key, None)
    _known_opcodes[key] = opcodes
    while len(_known_opcodes) > _KEEP_OPCODES:
        del _known_opcodes[next(iter(_known_opcodes))]


def _line_opcodes(old: list, new: list) -> list:
    """difflib 的 opcodes，但先跳過頭尾相同的行：打字、刪幾行廣告通常只動到中間一小段，
    整份十幾萬行交給 SequenceMatcher 要 0.15 秒，停下來存一步復原時會頓一下。
    autojunk 要開著（預設）：小說大量空行會讓比對退化成平方時間。"""
    key = _opcodes_key(old, new)
    known = _known_opcodes.get(key)
    if known is not None:
        return known
    limit = min(len(old), len(new))
    start = 0
    while start < limit and old[start] == new[start]:
        start += 1
    end_old, end_new = len(old), len(new)
    while end_old > start and end_new > start and old[end_old - 1] == new[end_new - 1]:
        end_old -= 1
        end_new -= 1
    opcodes = [("equal", 0, start, 0, start)] if start else []
    middle = difflib.SequenceMatcher(None, old[start:end_old], new[start:end_new]).get_opcodes()
    opcodes += [(tag, a + start, b + start, c + start, d + start) for tag, a, b, c, d in middle]
    if end_old < len(old):
        opcodes.append(("equal", end_old, len(old), end_new, len(new)))
    _keep_opcodes(key, opcodes)
    return opcodes


def in_order(rows: list) -> bool:
    """rows（新的每一行原本是第幾行）由小到大：沒有整段搬過位置。"""
    return rows == sorted(rows)


_BACKWARDS = {"equal": "equal", "replace": "replace", "delete": "insert", "insert": "delete"}


def remember_line_rows(old: list, new: list, rows: list):
    """改本文的函式知道新的每一行原本是第幾行（rows，由小到大；一行拆成好幾行時重複）：先記下來，接著的
    _line_opcodes(old, new) 就不用比對。刪了上萬處的大檔，difflib 要七、八秒，而且相鄰兩行一樣時分不出刪的是哪一行。
    反過來的（復原）一起記。整段搬過位置的（rows 不是由小到大）當成一處刪掉、一處新增。"""
    if not in_order(rows):
        rows = _staying_rows(rows)
    opcodes, row, position = [], 0, 0
    while position < len(new):
        origin = rows[position]
        if origin > row:
            opcodes.append(("delete", row, origin, position, position))
            row = origin
        start, first = position, row
        if origin < row:                                       # 拆出來的第二段以後
            while position < len(new) and rows[position] < row:
                position += 1
            opcodes.append(("insert", row, row, start, position))
        elif old[row] != new[position]:
            opcodes.append(("replace", row, row + 1, position, position + 1))
            row, position = row + 1, position + 1
        else:
            while position < len(new) and rows[position] == row and old[row] == new[position]:
                row, position = row + 1, position + 1
            opcodes.append(("equal", first, row, start, position))
    if row < len(old):
        opcodes.append(("delete", row, len(old), len(new), len(new)))
    _keep_opcodes(_opcodes_key(new, old), [(_BACKWARDS[tag], c, d, a, b) for tag, a, b, c, d in opcodes])
    _keep_opcodes(_opcodes_key(old, new), opcodes)


def _staying_rows(rows: list) -> list:
    """搬動之後的 rows 裡，留在原地的照舊（由小到大），搬走的改成前一行的號碼＝新加的。留在原地的取行數最多的那一種看法。"""
    runs, start = [], 0                    # 一段一段連著的：（從第幾個, 到第幾個）
    for position in range(1, len(rows) + 1):
        if position == len(rows) or not 0 <= rows[position] - rows[position - 1] <= 1:
            runs.append((start, position))
            start = position
    order = {row: index for index, row in enumerate(sorted({rows[first] for first, _stop in runs}), 1)}
    best = [(0, -1)] * (len(order) + 1)    # 樹狀陣列：開頭不超過第幾名的，最多留得住幾行、最後一段是哪一段
    before = []
    for index, (first, stop) in enumerate(runs):
        rank, most = order[rows[first]] - 1, (0, -1)
        while rank:
            most = max(most, best[rank])
            rank &= rank - 1
        before.append(most[1])
        total, rank = (most[0] + stop - first, index), order[rows[first]]
        while rank < len(best):
            best[rank] = max(best[rank], total)
            rank += rank & -rank
    staying, index, rank, most = set(), -1, len(order), (0, -1)
    while rank:
        most = max(most, best[rank])
        rank &= rank - 1
    index = most[1]
    while index >= 0:
        staying.add(index)
        index = before[index]
    result, last = [], -1
    for index, (first, stop) in enumerate(runs):
        if index in staying:
            result += rows[first:stop]
            last = rows[stop - 1]
        else:
            result += [last] * (stop - first)
    return result


def _diff_line_mapper(opcodes):
    """由 difflib 的比對結果產生「舊行號 → 新行號」的換算函式。

    沒變的行照位移換算；被刪掉或整段改寫的行，對應到那段改動之前的最後
    一行——目錄選取回復時就會自然落在前一個章節。"""
    starts = [opcode[1] for opcode in opcodes]

    def map_line(index: int) -> int:
        position = bisect.bisect_right(starts, index) - 1
        if position < 0 or index >= opcodes[position][2]:
            return index
        tag, a, b, c, d = opcodes[position]
        return c + (index - a) if tag == "equal" or (tag == "replace" and b - a == d - c) else c - 1
    return map_line


def kept_rows(opcodes, rows) -> dict:
    """rows（舊行號）裡一字不變留下來的：舊行號 → 新行號。"""
    starts = [opcode[1] for opcode in opcodes]
    kept = {}
    for row in rows:
        position = bisect.bisect_right(starts, row) - 1
        if position >= 0:
            tag, a, b, c, _d = opcodes[position]
            if tag == "equal" and row < b:
                kept[row] = c + row - a
    return kept


def followed_rows(opcodes, old: list, new: list, rows) -> dict:
    """rows（舊行號）裡看得出現在在哪一行的：舊行號 → 新行號；人工設定的層級、移出目錄照這個搬。"""
    starts = [opcode[1] for opcode in opcodes]
    found = {}
    for row in rows:
        position = bisect.bisect_right(starts, row) - 1
        if position < 0 or row >= opcodes[position][2]:
            continue
        tag, a, b, c, d = opcodes[position]
        there = c + row - a
        if tag == "equal":
            found[row] = there
        elif tag == "replace" and b - a == d - c == 1:
            # 只改了一行（例如章名改一個字）：位置明確，強制層級、移出目錄
            # 這些人工設定跟著這一行走。改成空行就不算了。
            if new[c].strip():
                found[row] = c
        elif tag == "replace" and b - a == d - c and old[row] == new[there]:
            # 等長改寫：只有「內容完全一樣」的行才對應得起來。重複行多的
            # 文件（大量空行、重複台詞）只改一行也會被整段判成 replace，
            # 中間沒動過的章節標記就這樣被丟掉。
            found[row] = there
    return found


def same_row(row: int) -> int:
    """整份替換、但行數和順序都沒變（繁簡轉換）：第幾行還是第幾行。"""
    return row


def _select_line(cursor: QTextCursor, row: int, last: int | None = None) -> bool:
    """選取第 row 行（到第 last 行）的字，不含行尾的換行；沒有這一行回傳 False。"""
    document = cursor.document()
    block, end = document.findBlockByNumber(row), document.findBlockByNumber(row if last is None else last)
    if not block.isValid() or not end.isValid():
        return False
    # 用 block.length()-1 而不是 len(block.text())：長度是 Qt 的單位，
    # 行裡有 emoji 或擴充漢字時兩者不一樣，行尾會切在字的中間。
    cursor.setPosition(block.position())
    cursor.setPosition(end.position() + end.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    return True


def _put_lines(cursor: QTextCursor, first: int, last: int, lines: list, char_format):
    """第 first 行到第 last 行（不含）換成 lines；lines 空的就是刪掉，first＝last 是插入。"""
    document, text = cursor.document(), "\n".join(lines)
    if first == last:
        if first:                              # 接在前一行後面：原本那一行還是同一個段落
            _select_line(cursor, first - 1)
            cursor.setPosition(cursor.selectionEnd())
            cursor.insertText("\n" + text, char_format)
        else:
            cursor.setPosition(0)
            cursor.insertText(text + "\n", char_format)
    elif lines:
        _select_line(cursor, first, last - 1)
        cursor.insertText(text, char_format)
    else:
        following = document.findBlockByNumber(last)
        if following.isValid():
            cursor.setPosition(document.findBlockByNumber(first).position())
            cursor.setPosition(following.position(), QTextCursor.MoveMode.KeepAnchor)
        else:                                  # 刪到最後一行：連前一行行尾的換行一起
            before = document.findBlockByNumber(max(0, first - 1))
            cursor.setPosition(before.position() + (before.length() - 1 if first else 0))
            cursor.setPosition(document.characterCount() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()


def _chapter_line_mapper(old_to_new: dict):
    """排版後整份文字重排，只能靠「每個章節標題從哪一行搬到哪一行」換算；
    其他行對應到它前面最近的章節標題。"""
    keys = sorted(old_to_new)

    def map_line(index: int) -> int:
        if index in old_to_new:
            return old_to_new[index]
        position = bisect.bisect_right(keys, index) - 1
        return old_to_new[keys[position]] if position >= 0 else index
    return map_line


def _format_line_mapper(old_lines: list, new_lines: list, old_to_new: dict):
    """排版前後的行號換算（游標、畫面用）：先對到同一章的標題，再數「這一章裡第幾個
    非空行」——排版主要是增減空行與縮排，非空行的順序不變（整理段落換行會接行，就停在
    接過去的那一行附近）。"""
    keys = sorted(old_to_new)
    new_titles = sorted(old_to_new.values())

    def map_line(index: int) -> int:
        position = bisect.bisect_right(keys, index) - 1
        if position < 0:
            return min(index, len(new_lines) - 1)
        old_title = keys[position]
        target = sum(1 for row in range(old_title + 1, min(index, len(old_lines) - 1) + 1) if old_lines[row].strip())
        row = old_to_new[old_title]
        following = bisect.bisect_right(new_titles, row)
        end = new_titles[following] if following < len(new_titles) else len(new_lines)
        while target and row + 1 < end:
            row += 1
            if new_lines[row].strip():
                target -= 1
        return row
    return map_line


def short_toc_label(full_label: str) -> str:
    """目錄「簡稱」模式的顯示文字：只留章號，例如「第7章 收获的季节」→「第7章」。

    core.compact_toc_label 只會拿掉章號前面重複的書名／卷名；一般單本小說
    的目錄本來就沒有那段前綴，切換後什麼都不會變。所以簡稱模式再進一步
    只保留章號——一眼看出編號是否連續、有沒有重複的章節。抓不到章號的
    標題（序章、番外、後記…）維持原樣。
    """
    compact = compact_toc_label(full_label)
    match = _HEADING_NUMBER_REGEX.match(compact)
    return re.sub(r"\s+", "", match.group(0)) if match else compact


class _ToolDialogWatcher(QObject):
    """工具對話框被切回來（重新成為作用中視窗）時，請主視窗檢查本文有沒有
    改過；改過就讓對話框用新的本文重算。"""

    def __init__(self, window):
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.WindowActivate:
            self._window._refresh_tool_dialog(watched)
        return False


def _tree_depth(item) -> int:
    """目錄節點的深度：最上層是 0。"""
    depth = 0
    while item.parent() is not None:
        item = item.parent()
        depth += 1
    return depth
