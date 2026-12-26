"""檢查結果：章節問題、非正文、標點三種，在背景算好，標籤的筆數、清單、本文上的標記、F8 都讀同一份。

Checks 管什麼時候算：本文、目錄、設定任何一樣變了，舊結果馬上不能用（result() 回傳 None），停手之後才重算；
關檔、換書時正在算的停掉。要算什麼、現在能不能算，問 source（主視窗，見 window_checks.py）。
find_* 是真的在算的函式，不碰任何 Qt 物件，在背景執行緒跑；掃描規則都在 core/，跟工具視窗用同一套。"""

import bisect
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property

from PySide6.QtCore import QObject, QTimer, Signal

from core.ad_scan import AD_CATEGORY_LABELS, changed_span, clip_candidates, scan_ad_candidates
from core.collection import scan_chapter_candidates, uncollected_headings
from core.duplicate_chapters import REPOST, find_duplicate_groups, find_similar_groups, make_number_group
from core.pacing import checkpoint, paced
from core.quote_check import (
    PROBLEM_LABELS, changed_parts, doubtful_spans, scan_quote_problems, separator_styles, split_points,
)
from core.word_count import chapter_word_counts

from .line_map import LineMap

CHAPTER, AD, PUNCT = "chapter", "ad", "punct"
ORDER = (AD, CHAPTER, PUNCT)               # 計算的順序：非正文最先算得好

# 每一種檢查的分類標題（代號, 名稱），照清單上的順序
AD_GROUPS = (("high", "高信心"), ("mid", "中信心"), ("low", "低信心"), ("repeat", "重複段落"))
CHAPTER_GROUPS = (("gap", "缺章"), ("duplicate", "重複章節"), ("misplaced", "放錯位置"), ("words", "字數異常"),
                  ("missed", "可能漏掉"), ("typo", "章號可能打錯"), ("stray", "可能不是章節"))
# 標點：能自動改的一種一組；不能的（空引號、星號遮字、配不起來的引號…）都在最後一組
MANUAL = "manual"
PUNCT_GROUPS = (*((key, PROBLEM_LABELS[key]) for key in (
    "unclosed", "unpaired", "leading_punct", "missing_separator", "repeated_punct", "dash_run", "separator_line",
    "separator_style", "homoglyph", "noise_dot")), (MANUAL, "需手動處理"))
GROUPS = {CHAPTER: CHAPTER_GROUPS, AD: AD_GROUPS, PUNCT: PUNCT_GROUPS}
# 標籤上的筆數算哪幾組：非正文只算高信心（中、低信心多半是正常的內文），其他全部
COUNTED = {CHAPTER: {key for key, _name in CHAPTER_GROUPS}, AD: {"high"}, PUNCT: {key for key, _name in PUNCT_GROUPS}}
# 主要的章節問題；其餘三組是「可能」，清單上先摺疊
MAIN_CHAPTER_GROUPS = ("gap", "duplicate", "misplaced", "words")

# 處理方式（Finding.how）
DELETE = "delete"          # 刪掉整行（row～end）
CUT = "cut"                # 只刪掉行裡的一段（span）
REPLACE = "replace"        # 行裡的一段換成別的字
JOIN = "join"              # 接回上一行（兩行併成一行）
SPLIT = "split"            # 分成兩段
ADD = "add"                # 加入目錄
KEEP = "keep"              # 選要保留哪幾章
MOVE = "move"              # 整章搬到別處
NOTHING = "none"           # 只列出來，由使用者自己看

_CONFIDENCE_GROUP = {"高": "high", "中": "mid", "低": "low"}

# 清單、旁註寫的短名稱；選單裡的類型用 core 的全名（AD_CATEGORY_LABELS）
AD_SHORT = {"url": "網址", "publish": "發布頁", "qq": "QQ 群", "wechat": "微信", "source": "小說來源", "forum": "論壇轉貼",
            "meta": "作品資訊", "author_note": "作者感言", "entity": "網頁字元碼", "lost": "轉存遺失", "repeat": "重複段落"}


@dataclass(eq=False)                   # 同一筆就是同一個物件：清單拿它當勾選、選取的代號
class Finding:
    """一筆檢查結果。行號 0 起算，位置是 Python 字串的位置（放進 Qt 之前要換算，見 text_positions）。"""

    kind: str                          # CHAPTER／AD／PUNCT
    group: str                         # 哪一個分類標題底下（GROUPS 的代號）
    row: int                           # 第一行
    end: int                           # 最後一行（含）
    text: str                          # 找到的那幾行原文；書的內容，介面切成簡體時不轉
    label: str                         # 是什麼問題（「網址、發布頁」「缺第 37 章」）；程式的字
    note: str = ""                     # 補充說明（「目前在第 405 章後面」「412 字」）
    types: tuple = ()                  # 種類的代號，一筆可以同時是好幾種
    confidence: str = ""               # 高／中／低；沒有信心這回事的是空的
    how: str = NOTHING                 # 處理方式
    auto: bool = False                 # 程式能不能自己處理
    span: tuple | None = None          # CUT、REPLACE 動到這一行的哪一段（起, 迄）
    fix: str | None = None             # REPLACE 的新字；其他方式是 None
    parts: tuple = ()                  # 標點：動到、可疑的是哪幾段（起, 迄, 新字），一行可能好幾處；接行的是下一行的位置
    data: object = field(default=None, repr=False)     # core 掃描的原始結果，處理時交回給 core 的函式

    @cached_property
    def content(self) -> tuple:
        """重新檢查之後拿來對的內容：信心變了、換了位置都還是同一筆。"""
        group = self.group if self.kind != AD or self.group == "repeat" else ""
        return group, self.label if self.kind == CHAPTER else "", self.fix, self.text.strip()

    def skip_key(self) -> str:
        """「這本書不再提示」記的代號：同一種問題、同樣的字算同一筆。存進設定檔，所以不直接記書的內容。"""
        parts = (self.kind, *(self.types or (self.group,)), self.label if self.kind == CHAPTER else "", self.text.strip())
        return hashlib.sha1("|".join(parts).encode("utf-8", "surrogatepass")).hexdigest()[:16]


@dataclass
class CheckResult:
    kind: str
    stamp: object                      # 照哪一版本文、目錄、設定算的
    found: list                        # 找到的全部（Finding，照本文順序），包括「這本書不再提示」的
    partial: bool = False              # 有些沒有列出來（類型被關掉、固定斷行的書跨行的引號）：0 筆時不能說「完成」
    extra: dict = field(default_factory=dict)
    skipped: frozenset = frozenset()   # 不再提示的那幾筆（Finding.skip_key）
    moves: LineMap = field(default_factory=LineMap, repr=False)     # 算完之後本文又改過：當時的第幾行現在在第幾行

    def __post_init__(self):
        self.items = [item for item in self.found if item.skip_key() not in self.skipped] if self.skipped else self.found
        self._sizes = Counter(item.group for item in self.items)

    @property
    def count(self) -> int:
        """標籤上的筆數。"""
        return sum(size for group, size in self._sizes.items() if group in COUNTED[self.kind])

    def sizes(self) -> dict:
        """每個分類標題幾筆（0 筆的也在）。"""
        return {group: self._sizes[group] for group, _name in GROUPS[self.kind]}

    def of(self, group: str) -> list:
        return [item for item in self.items if item.group == group]


# ---------------------------------------------------------------- 非正文

def find_ads(lines, title_rows, ad_types, note_types, repeat) -> tuple:
    """廣告與作者感言分開掃（合在一起掃，相鄰的兩種會併成一大段），同一段兩邊都有的併成一筆、種類合在一起。
    repeat：重複段落的（最短幾字, 至少幾次），自成一組；None＝不找。"""
    merged = {}
    for types in (ad_types, note_types):
        for found in scan_ad_candidates(lines, types, None, title_rows) if types else ():
            key = found["start"], found["end"], found.get("fix")
            same = merged.get(key)
            if same is None:
                merged[key] = dict(found)
            else:
                same["types"] = same["types"] | found["types"]
                same["confidence"] = min(same["confidence"], found["confidence"], key="高中低".index)
    items = [_ad_item(lines, found, _CONFIDENCE_GROUP[found["confidence"]]) for found in merged.values()]
    if repeat is not None:
        items += [_ad_item(lines, found, "repeat") for found in scan_ad_candidates(
            lines, {"repeat"}, None, title_rows, repeat_min_length=repeat[0], repeat_min_count=repeat[1])]
    return _sorted(items), {}


def _ad_item(lines, found: dict, group: str) -> Finding:
    types = tuple(key for key in AD_CATEGORY_LABELS if key in found["types"])
    item = Finding(AD, group, found["start"], found["end"], found["preview"],
                   "、".join(AD_SHORT[key] for key in types), types=types,
                   confidence=found["confidence"], how=DELETE, auto=True, data=found)
    if group == "repeat":
        item.note = f"重複 {found.get('repeat_count', 0):,} 次"
    after = found.get("fix")
    if after is not None:
        item.span, item.how, item.fix = _inside_line(lines[found["start"]], after)
    return item


def clip_ads(items, spans) -> list:
    """只檢查選取的章：只留 spans（行的範圍，排好、不重疊）裡的；跨到外面的那幾行切掉，不能動到沒選的章。"""
    starts, kept = [start for start, _end in spans], []
    for item in items:
        index = bisect.bisect_right(starts, item.row) - 1
        if index >= 0 and item.end < spans[index][1]:
            kept.append(item)
        else:
            kept += [_ad_item((), found, item.group) for found in clip_candidates([item.data], spans)]
    return kept


def _inside_line(before: str, after: str) -> tuple:
    """只動到一行裡的一段：（那一段, 刪掉還是換字, 新字）。"""
    left, right = changed_span(before, after)
    new = after[left:len(after) - (len(before) - right)]
    return ((left, right), REPLACE, new) if new else ((left, right), CUT, None)


# ---------------------------------------------------------------- 標點

def find_punctuation(lines, title_rows, kinds, separator=None) -> tuple:
    """kinds：勾了哪幾種。不能自動改的都放在「需手動處理」。separator：分隔線統一成哪個符號；書裡沒有的不算。"""
    styles = separator_styles(lines, None, title_rows)
    problems = scan_quote_problems(lines, None, title_rows, separator if separator in styles else None)
    items, joins = [], set()
    for problem in paced(problems):
        if problem["kind"] not in kinds:
            continue
        item = _punct_item(lines, problem)
        if item.how == JOIN:             # 前一行少了收尾、後一行少了開頭是同一處斷行：接一次就好，只列一筆
            if (item.row, item.end) in joins:
                continue
            joins.add((item.row, item.end))
        items.append(item)
    return _sorted(items), {"wrapped": problems.wrapped, "hard_wrapped": problems.hard_wrapped, "separators": styles}


def _punct_item(lines, problem: dict) -> Finding:
    row, kind, plan = problem["line"] - 1, problem["kind"], problem["fix"]
    line = lines[row]
    item = Finding(PUNCT, kind if plan else MANUAL, row, row, line, problem["label"], types=(kind,), auto=bool(plan), data=problem)
    if not plan:
        item.parts = tuple((start, end, "") for start, end in doubtful_spans(line, kind))
    elif plan["end"] - plan["start"] > len(plan["after"]):
        item.row, item.end, item.how = plan["start"], plan["end"] - 1, JOIN
        item.text = "\n".join(lines[plan["start"]:plan["end"]])
        joined = lines[item.end]
        first = len(joined) - len(joined.lstrip())
        item.parts = ((first, first + 1, ""),)
    elif len(plan["after"]) > 1:
        item.how = SPLIT
        item.parts = tuple((point, point + 1, "") for point in split_points(line))
    else:
        item.parts = tuple(changed_parts(line, plan["after"][0], kind))
        item.span, item.fix = (item.parts[0][0], item.parts[-1][1]), "".join(new for _start, _end, new in item.parts)
        item.how = REPLACE if item.fix else CUT
    return item


# ---------------------------------------------------------------- 章節

@dataclass
class ChapterInput:
    """算章節問題要的東西，都是一般的值：目錄的項目是 Qt 物件，不能帶進背景執行緒。"""

    lines: list
    title_rows: set                    # 目錄標題的行號
    handled_rows: set                  # 加上「自動合併標題」合併掉的行
    reports: list                      # 每一卷的缺章報告：_find_collection_missing_from_toc，nodes 只留（行號, 章號）
    sections: list                     # 每一章的（標題行號, 結束行號, 標題, 卷）
    tail: object                       # 標題結尾檢查
    by_rule: bool                      # 目錄裡有常用格式、自訂規則認出來的章
    rules: list
    max_title_length: int


def find_chapter_problems(given: ChapterInput) -> tuple:
    lines = given.lines
    items = []
    missing = any(report["missing_ranges"] for report in given.reports)
    uncollected = (uncollected_headings(lines, given.handled_rows, given.tail, given.by_rule, given.rules)
                   if missing else {})
    for report in given.reports:
        for entry in report_entries(report, uncollected, given.title_rows, lines):
            items.append(_report_item(lines, entry))
    items = [item for item in items if item is not None]
    checkpoint()
    items += _duplicate_items(given)
    checkpoint()
    entries, summary = chapter_word_counts(lines, given.sections)
    typical = f"一般約 {summary['median']:,} 字"
    for entry in entries:
        if entry["note"]:
            items.append(Finding(CHAPTER, "words", entry["row"], entry["row"], entry["title"], entry["note"],
                                 "0 字" if not entry["count"] else f"{entry['count']:,} 字，{typical}", data=entry))
    for found in scan_chapter_candidates(lines, given.handled_rows, given.max_title_length):
        items.append(Finding(CHAPTER, "missed", found["index"], found["index"], found["text"], found["label"],
                             types=(found["format"],), confidence=found["confidence"], how=ADD, auto=True, data=found))
    words = {entry["row"]: entry["count"] for entry in entries}
    return _sorted(items), {"words": words, "summary": summary}


def gap_text(start: int, end: int, unit: str = "章") -> str:
    return f"缺第 {start} {unit}" if start == end else f"缺第 {start}–{end} {unit}"


def gap_anchor(report, start: int):
    """缺口接在哪一章後面（report["nodes"] 的索引）：號碼最接近的前一章；錯放在別處的章號不影響位置。
    前面沒有章（從第 1 章起算、跨卷接續時缺了最前面幾章）回傳 None＝這一卷的第一章前面。"""
    before = [(node[1], node[0], index) for index, node in enumerate(report["nodes"]) if node[1] < start]
    return max(before)[2] if before else None


def report_entries(report, uncollected, title_rows, lines) -> list:
    """一卷的缺章報告照本文順序攤成一筆一筆：缺口放在缺口後面那一章的位置，重複放在第二次出現的位置。
    缺的章在原文找得到（沒被認成章節）時，附上那幾行。"""
    nodes = report["nodes"]
    entries = []
    first_row = nodes[0][0] if nodes else 0
    last_row = 0
    if nodes:
        ordered = sorted(title_rows)
        after = bisect.bisect_right(ordered, nodes[-1][0])
        last_row = ordered[after] - 1 if after < len(ordered) else len(lines) - 1
    for start, end in report["missing_ranges"]:
        anchor = gap_anchor(report, start)
        row = nodes[anchor][0] if anchor is not None else first_row
        # 從找到的標題反查，不逐一列出缺的號碼（缺口可能差到上億）
        found = sorted((number, hit, reason) for number, hits in uncollected.items()
                       if start <= number <= end and float(number).is_integer()
                       for hit, reason in hits if first_row <= hit <= last_row)
        entries.append({"kind": "gap", "start": start, "end": end, "row": row + 0.5, "found": found,
                        "label": report["label"], "before": anchor is None})
    for number in report["duplicates"]:
        rows = [node[0] for node in nodes if node[1] == number]
        entries.append({"kind": "dup", "start": number, "end": number, "row": rows[1] if len(rows) > 1 else 0,
                        "found": []})
    for move in report.get("misplaced_moves", []):
        entries.append({"kind": "misplaced", "start": int(move["number"]), "end": int(move["number"]),
                        "row": move["row"], "found": [], "now": move["now"], "to": move["to"], "move": move})
    for row, number, kind, guess in report.get("anomaly_rows", []):
        entries.append({"kind": kind, "start": int(number), "end": guess, "row": row, "found": [],
                        "text": lines[row].strip()[:16] if 0 <= row < len(lines) else ""})
    return sorted(entries, key=lambda entry: entry["row"])


def _report_item(lines, entry: dict):
    kind, row = entry["kind"], int(entry["row"])
    text = lines[row].strip() if 0 <= row < len(lines) else ""
    if kind == "gap":
        found = entry["found"]
        note = "本文沒有相似的行"
        if found:
            note = f"本文有「{lines[found[0][1]].strip()[:30]}」，{found[0][2]}"
        return Finding(CHAPTER, "gap", row, row, text, gap_text(entry["start"], entry["end"]), note,
                       how=ADD if found else NOTHING, auto=bool(found), data=entry)
    if kind == "misplaced":
        return Finding(CHAPTER, "misplaced", row, row, text, f"第 {entry['start']} 章放錯位置",
                       f"目前在{entry['now']}", how=MOVE, auto=True, data=entry["move"])
    if kind == "typo":
        return Finding(CHAPTER, "typo", row, row, text, f"第 {entry['start']} 章應是第 {entry['end']} 章",
                       "依前後章判斷", data=entry)
    if kind == "stray":
        return Finding(CHAPTER, "stray", row, row, text, f"第 {entry['start']} 章", "章號跟前後章接不上", data=entry)
    return None                        # 重複的章由 _duplicate_items 一起列


def _duplicate_items(given: ChapterInput) -> list:
    """重複章節視窗的每一組，加上章號相同、中間隔著別章而視窗沒有列的（檢查章節的結果有寫）。"""
    lines, title_rows = given.lines, given.title_rows
    groups = find_duplicate_groups(lines, title_rows)
    groups += find_similar_groups(lines, title_rows, groups)
    listed = [set(group["rows"]) for group in groups]
    for report in given.reports:
        for number in report["duplicates"]:
            rows = {node[0] for node in report["nodes"] if node[1] == number}
            if len(rows) > 1 and not any(len(rows & known) > 1 for known in listed):
                groups.append({**make_number_group(lines, rows, title_rows), "number": number})
    items = []
    for group in groups:
        rows, chapters = group["rows"], len(group["rows"])
        reposted = REPOST in group["relations"]
        label = "重貼標題" if reposted else "內容重複" if group.get("notes") else "章號重複"
        items.append(Finding(CHAPTER, "duplicate", rows[1], rows[1], group["titles"][1], label, f"{chapters} 章",
                             how=KEEP, auto=not all(group["default_keep"]), data=group))
    return items


def _sorted(items: list) -> list:
    for item in paced(items):
        item.content                   # 先在背景算好：幾萬筆時清單換結果才不會頓
    return sorted(items, key=lambda item: (item.row, item.end))


# ---------------------------------------------------------------- 什麼時候算

class Checks(QObject):
    """source 要有：
    check_stamp(kind)：現在該照什麼算（本文、目錄、設定的版本）；沒有本文回傳 None。
    check_ready(kind)：現在能不能開始算；不能的話，能的時候 source 要呼叫 wake()。
    check_work(kind)：在背景跑的函式，回傳（Finding 的清單, 其他結果）。
    check_partial(kind)：有沒有類型被關掉。
    check_skipped(kind)：這本書不再提示的那幾筆（Finding.skip_key 的集合）。"""

    changed = Signal(str)              # 哪一種有變：算好、開始算、清掉、算不出來

    def __init__(self, jobs, source, parent=None):
        super().__init__(parent)
        self._jobs, self._source = jobs, source
        self._results: dict[str, CheckResult] = {}
        self._failed: dict = {}
        self._running = None           # （哪一種, 照什麼算的, 工作）
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.wake)

    # ---- 讀結果

    def result(self, kind: str) -> CheckResult | None:
        """現在這一版本文、目錄、設定的結果；還沒算好、已經過期都是 None。"""
        result = self._results.get(kind)
        return result if result is not None and result.stamp == self._source.check_stamp(kind) else None

    def last(self, kind: str) -> CheckResult | None:
        """最近一次的結果，可能已經過期：只能拿來顯示，不能照它的行號改本文。"""
        return self._results.get(kind)

    def running(self) -> str | None:
        return self._running[0] if self._running else None

    def failed(self, kind: str) -> bool:
        return kind in self._failed and self._failed[kind] == self._source.check_stamp(kind)

    def pending(self) -> bool:
        """還有沒算好的。"""
        return any(self._stale(kind) for kind in ORDER)

    # ---- 本文改了、不再提示的變了

    def lines_edited(self, first: int, removed: int, added: int):
        """本文的第 first 行起，removed 行換成了 added 行（打字、貼上）。"""
        for result in self._results.values():
            result.moves.edit(first, removed, added)

    def lines_replaced(self, runs):
        """整份換過了；runs：沒有變的那幾段（line_map.LineMap.replace），None＝對不起來。"""
        for result in self._results.values():
            result.moves.replace(runs)

    def refilter(self, kind: str):
        """「這本書不再提示」多了或少了幾筆：不用重算，重新挑一次就好。"""
        old = self._results.get(kind)
        if old is not None:
            self._results[kind] = CheckResult(kind, old.stamp, old.found, old.partial, old.extra,
                                              frozenset(self._source.check_skipped(kind)), old.moves)
            self.changed.emit(kind)

    # ---- 什麼時候算

    def schedule(self, delay_ms: int = 0):
        """本文、目錄或設定變了：正在算的作廢，delay_ms 之後重算過期的那幾種。"""
        if self._running and self._running[1] != self._source.check_stamp(self._running[0]):
            self._running[2].cancel()
            self._running = None
        self._timer.start(delay_ms)

    def clear(self):
        """關檔、換書：丟掉結果，正在算的停掉。"""
        self._timer.stop()
        if self._running:
            self._running[2].cancel()
            self._running = None
        self._results.clear()
        self._failed.clear()
        for kind in ORDER:
            self.changed.emit(kind)

    def _stale(self, kind: str) -> bool:
        stamp = self._source.check_stamp(kind)
        return stamp is not None and self.result(kind) is None and self._failed.get(kind) != stamp

    def wake(self):
        """一次算一種，算完接著下一種。"""
        if self._running or self._timer.isActive():
            return
        for kind in ORDER:
            if not self._stale(kind):
                continue
            if not self._source.check_ready(kind):
                return                 # 準備好會再叫一次；先不跳去算別的，順序才固定
            stamp, partial = self._source.check_stamp(kind), self._source.check_partial(kind)
            job = self._jobs.start(f"check-{kind}", self._source.check_work(kind),
                                   lambda found: self._on_done(kind, stamp, partial, found))
            self._running = (kind, stamp, job)
            self.changed.emit(kind)
            return

    def _on_done(self, kind: str, stamp, partial: bool, found):
        self._running = None
        if found is None:
            self._failed[kind] = stamp
        else:
            self._results[kind] = CheckResult(kind, stamp, found[0], partial or bool(found[1].get("wrapped")), found[1],
                                              frozenset(self._source.check_skipped(kind)))
        self.changed.emit(kind)
        self.wake()
