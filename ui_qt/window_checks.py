"""主視窗：背景檢查要的資料、標籤上的筆數、目錄的缺章列與字數。

檢查結果本身在 self.checks（checks.py）；這裡只回答「現在照什麼算、能不能開始算」，和把結果畫到標籤、目錄。
MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

import bisect
from functools import partial

from PySide6.QtCore import Qt, QTimer

from core.ad_scan import AD_ONLY_CATEGORIES, NOTE_CATEGORIES
from core.quote_check import PROBLEM_LABELS

from . import checks, i18n
from .background import menu_open
from .punct_panel import DEFAULT_OFF
from .toc_tree import TocTree

CHECK_DELAY_MS = 800           # 本文停止變動多久才重算
CHECK_SOON_MS = 150            # 目錄剛重建（開檔、工具改完本文）：等畫面先畫出來
_BUSY_AFTER_MS = 300           # 重算超過這麼久才轉圈：小書改一個字就閃一下很煩


class ChecksMixin:
    def _build_checks(self):
        self.checks = checks.Checks(self._background, self, self)
        self.checks.changed.connect(self._show_check_state)
        self._checks_wait_toc = False
        self._busy_timer = QTimer(self)
        self._busy_timer.setSingleShot(True)
        self._busy_timer.setInterval(_BUSY_AFTER_MS)
        self._busy_timer.timeout.connect(self._show_busy_checks)

    # ------------------------------------------------------------------ checks.Checks 來問的

    def check_stamp(self, kind: str):
        if not self._document_open or not self._has_document():
            return None
        if kind == checks.CHAPTER:
            return (self._text_version, self._toc_serial, self.chapter_panel.missing_mode(), self.max_title_length,
                    frozenset(self.chapter_panel.types))
        base = (self._text_version, self._outline_generation)
        if kind == checks.AD:
            return (*base, frozenset(self._saved_ad_categories()), frozenset(self._saved_note_categories()),
                    self._saved_repeat_shown() and self._saved_repeat_settings())
        return (*base, frozenset(self._saved_quote_kinds()), self.punct_panel.separator)

    def check_ready(self, kind: str) -> bool:
        """目錄要跟上本文（大檔在背景辨識），逐行快取要先利用空檔算好（_warm_step）：整本冷著掃，背景也會拖慢畫面。"""
        if self._checks_wait_toc:
            return False
        if self._toc_text_version != self._text_version and menu_open():       # 右鍵選單記著按到的那一章，先不換目錄
            QTimer.singleShot(50, self, self.checks.wake)
            return False
        if self._toc_behind():
            self._checks_wait_toc = True
            self._busy_timer.start()
            self._when_toc_current(self._on_checks_toc_ready)
            return False
        return self._warm_lines is None or self._warm_phase > (0 if kind == checks.AD else 1)

    def _on_checks_toc_ready(self):
        self._checks_wait_toc = False
        self.checks.wake()

    def check_partial(self, kind: str) -> bool:
        """0 筆時能不能說「完成」：有類型關掉、目錄沒有編號的章可以檢查，都不算。"""
        if kind == checks.CHAPTER:
            return not self._find_collection_missing_from_toc() or len(self.chapter_panel.types) < len(checks.CHAPTER_GROUPS)
        if kind == checks.AD:
            return (self._saved_ad_categories() | self._saved_note_categories()
                    != {key for key in (*AD_ONLY_CATEGORIES, *NOTE_CATEGORIES) if key != "repeat"})
        return kind == checks.PUNCT and not self._saved_quote_kinds() >= set(PROBLEM_LABELS) - DEFAULT_OFF

    def check_work(self, kind: str):
        lines, title_rows = list(self.raw_lines), set(self.chapter_raw_map.values())
        if kind == checks.AD:
            return partial(checks.find_ads, lines, title_rows, self._saved_ad_categories(),
                           self._saved_note_categories(),
                           self._saved_repeat_settings() if self._saved_repeat_shown() else None)
        if kind == checks.PUNCT:
            return partial(checks.find_punctuation, lines, title_rows, self._saved_quote_kinds(), self.punct_panel.separator)
        # 只帶一般的值進背景：nodes、group 裡有目錄項目（Qt 物件），不能在別的執行緒用、也不能在那裡釋放
        reports = [{**{key: value for key, value in report.items() if key != "group"},
                    "nodes": [node[:2] for node in report["nodes"]]}
                   for report in self._find_collection_missing_from_toc()]
        return partial(checks.find_chapter_problems, checks.ChapterInput(
            lines, title_rows, self._handled_title_rows(), reports, self._word_sections(), self._title_check(),
            self._chapters_by_rule(), list(self.user_chapter_rules), self.max_title_length,
            frozenset(self.chapter_panel.types)))

    def _chapters_by_rule(self) -> bool:
        return any(record.get("source") == "rule" for record in self.chapter_records.values())

    def _word_sections(self) -> list:
        """目錄裡沒有子項目的（章、序章、番外…）各算一段：（標題行號, 下一個目錄項目的行號, 標題, 所屬的卷）。
        部的分隔列底下本來就沒有字，不算。"""
        title_rows = sorted(set(self.chapter_raw_map.values()))
        sections = []
        for item, row in sorted(self.chapter_raw_map.items(), key=lambda pair: pair[1]):
            if item.childCount() or item in self.part_separator_items:
                continue
            position = bisect.bisect_right(title_rows, row)
            end = title_rows[position] if position < len(title_rows) else len(self.raw_lines)
            parent = item.parent()
            volume = self.toc_full_labels.get(parent, parent.text(0)) if parent is not None else ""
            sections.append((row, end, self.toc_full_labels.get(item, item.text(0)), volume))
        return sections

    def _forget_checks(self):
        """關檔、換書：上一本的結果、字數都不要了。"""
        self.checks.clear()
        self._busy_timer.stop()
        self._checks_wait_toc = False
        self._word_labels, self._word_summary = {}, None
        self._forget_findings()

    # ------------------------------------------------------------------ 標籤上的筆數

    def _show_check_state(self, kind: str):
        """沒有本文、算不出來：什麼都不顯示；算好：筆數，0 筆打勾（有類型被關掉時不打勾，沒檢查到不等於沒有）；
        剛開檔：轉圈；改過本文重算：先留著舊的筆數，算得久才轉圈。"""
        tabs, result = self.index_tabs, self.checks.result(kind)
        if self.check_stamp(kind) is None or self.checks.failed(kind):
            tabs.set_state(kind)
        elif result is not None:
            tabs.set_state(kind, count=result.count or None, done=not result.count and not result.partial)
            if kind == checks.CHAPTER:
                self._show_word_counts()
        elif self.checks.last(kind) is None:
            tabs.set_state(kind, busy=True)
        elif not self._busy_timer.isActive():
            self._busy_timer.start()

    def _show_busy_checks(self):
        if self.checks.running() is None and not self._checks_wait_toc:
            return                     # 還在等使用者停手，沒有在算
        for kind in checks.ORDER:
            if self.check_stamp(kind) is not None and self.checks.result(kind) is None and not self.checks.failed(kind):
                self.index_tabs.set_state(kind, busy=True)

    def _checks_follow_toc(self):
        """目錄剛重建：照新的目錄重算；清單上寫的章號先照新的目錄。"""
        self.checks.schedule(CHECK_SOON_MS)
        for kind in checks.ORDER:
            self._show_check_state(kind)
        for panel in self.finding_panels.values():
            panel.list.refresh_rows()

    def _checks_follow_settings(self):
        """檢查的類型、重複段落的條件改了：只有受影響的那一種過期，其他的不用重算。"""
        self.checks.schedule(0)
        for kind in checks.ORDER:
            self._show_check_state(kind)

    # ------------------------------------------------------------------ 目錄的缺章列

    def _refresh_gap_rows(self):
        """在缺的位置各插一列「缺第 37 章」。只是提醒，不算目錄項目：不在 chapter_raw_map、toc_full_labels 裡。"""
        tree = self.tree
        tree.remove_gaps(self.gap_items)
        self.gap_items, self.gap_rows = {}, {}
        if not self.chapter_records:
            return
        for report in self._find_collection_missing_from_toc():
            after = {}                 # 同一章後面接了幾列
            place = checks.gap_finder(report)
            for start, end in report["missing_ranges"]:
                anchor = place(start)
                node = report["nodes"][anchor or 0][2]
                parent = node.parent()
                position = parent.indexOfChild(node) if parent is not None else tree.indexOfTopLevelItem(node)
                if anchor is not None:
                    after[anchor] = after.get(anchor, 0) + 1
                    position += after[anchor]
                item = tree.add_gap(parent, position, i18n.T(checks.gap_text(start, end, report["unit"])))
                item.setHidden(node.isHidden())
                self.gap_items[item] = (start, end, report["unit"])
                self.gap_rows[item] = checks.gap_row(report, anchor)[0]

    def _retranslate_gap_rows(self):
        for item, gap in self.gap_items.items():
            item.setText(0, i18n.T(checks.gap_text(*gap)))

    def _open_gap(self, item):
        """點了缺章列：打開章節清單、選到那一筆。清單還沒有的（剛開檔、剛換檢查方式）等算好再選。"""
        gap = (*self.gap_items[item], self.gap_rows[item]) if item in self.gap_items else None
        self._open_panel("chapter")
        self.chapter_panel.focus_target().setFocus(Qt.FocusReason.OtherFocusReason)
        self._queued_gap = None
        if gap is not None and not self.chapter_panel.choose_gap(*gap) and self.checks.result(checks.CHAPTER) is None:
            self._queued_gap = gap, self._capture_view()

    def _show_queued_gap(self):
        """等的時候使用者已經看到別的地方去了：不把本文拉回來。"""
        queued, self._queued_gap = self._queued_gap, None
        if queued is not None and queued[1] == self._capture_view():
            self.chapter_panel.choose_gap(*queued[0])

    # ------------------------------------------------------------------ 目錄的字數

    def _on_toc_words_chosen(self, on: bool):
        self.toc_shows_words = on
        self._show_word_counts()
        self._show_status("目錄顯示每章字數" if on else "目錄不顯示字數")

    def _show_word_counts(self):
        """每章的字數寫在目錄右邊，全書的寫在下緣。數字跟章節檢查一起在背景算；正在重算時先留著舊的。"""
        result = self.checks.result(checks.CHAPTER) if self.toc_shows_words else None
        if self.toc_shows_words and result is None:
            if self._word_labels:
                self._fill_word_counts({item: self._word_labels.get(self._label_path(item))
                                        for item in self.chapter_raw_map})
            return
        words = result.extra["words"] if result is not None else {}
        counts = {item: words.get(row) if not item.childCount() else None
                  for item, row in self.chapter_raw_map.items()}
        self._word_labels = {self._label_path(item): count for item, count in counts.items() if count is not None}
        self._word_summary = result.extra["summary"] if result is not None else None
        self._fill_word_counts(counts)
        self._update_toc_count()

    def _fill_word_counts(self, counts: dict):
        self.tree.setUpdatesEnabled(False)
        try:
            for item, count in counts.items():
                text = f"{count:,}" if count is not None else None
                if item.data(0, TocTree.COUNT_ROLE) != text:
                    item.setData(0, TocTree.COUNT_ROLE, text)
        finally:
            self.tree.setUpdatesEnabled(True)

    def _update_toc_count(self):
        """目錄下緣的章數（卷不算）；目錄顯示字數時加上全書幾個字，完整的數字和平均在滑鼠提示。"""
        label, summary = self.toc_count_label, self._word_summary if self.toc_shows_words else None
        if not self._document_open:
            label.setText("")
            label.setToolTip("")
            return
        text = f"{len(self._chapter_numbers):,} 章"
        if summary is not None:
            text += f"，{_short_count(summary['total'])}"
        label.setText(i18n.T(text))
        label.setToolTip(i18n.T(f"共 {summary['total']:,} 字，平均每章 {summary['average']:,} 字") if summary else "")


def _short_count(total: int) -> str:
    if total < 10_000:
        return f"{total:,} 字"
    if total < 100_000:
        return f"{total / 10_000:.1f} 萬字"
    return f"{round(total / 10_000):,} 萬字"
