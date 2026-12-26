"""「標點校對」清單：標點和可疑字詞，能自動改的一種一組、一開始就勾好；看不出正確寫法的都在「需手動處理」，沒有勾選框。

四種畫法：換掉或刪掉幾個字（一行可能好幾處）、接回上一行、分成好幾段、只標出可疑的地方。"""

from dataclasses import replace

from PySide6.QtCore import Signal

from core.quote_check import QUOTE_PROBLEM_LABELS, SEPARATOR_LENGTH, WORD_PROBLEM_LABELS, apply_fixes

from . import checks, i18n
from .finding_list import CUT, NEW
from .finding_panel import FindingPanel
from .proof_marks import Mark
from .widgets import menu_heading

# 「分隔線不一致」不是可以勾的類型：選了「分隔線統一成」才會有
SEPARATOR_KIND = "separator_style"
PUNCTUATION = tuple(key for key in QUOTE_PROBLEM_LABELS if key != SEPARATOR_KIND)
TYPES = PUNCTUATION + tuple(WORD_PROBLEM_LABELS)
DEFAULT_OFF = frozenset({"masked"})      # 預設不檢查：只能列出，書裡常有上百處；關著不算篩選
_NAMES = {**QUOTE_PROBLEM_LABELS, **WORD_PROBLEM_LABELS}
NO_UNIFY = "不統一"

_HINTS = {
    "unclosed": "開引號到行尾都沒有收尾，多半是一段對話被斷成兩行。",
    "unpaired": "收尾引號找不到對應的開引號，或巢狀順序錯亂。",
    "leading_punct": "行首是逗號、句號這類標點，上一行被截斷了。",
    "missing_separator": "上一句的收尾引號後面直接接下一句的開引號，兩個人的對話黏在同一行。",
    "separator_line": "整行都是同一個符號的分隔線（----、*****、====…）。\n保留原本的符號，縮成三個。",
    "repeated_punct": "連續的句號、太長的刪節號、中文裡的半形點，改成「……」。\n網址、英文裡的點不變。",
    "dash_run": "段落裡太長或半形的破折號改成「——」，連續的波浪號改成一個「～」。\n整行的分隔線、英文與網址裡的不變。",
    "empty_quote": "引號裡沒有字，可能是原文掉了字，也可能是作者故意留的。\n只列出來，不修正。",
    "masked": "中文字旁邊的一到四個星號（**），多半是被遮掉的字。\n只列出來，不修正。",
    "homoglyph": "英文字裡混著長得像英文字母的西里爾、希臘字母，改回英文字母。",
    "noise_dot": "中文字之間、章號裡的句點（大.走一步、第.1808章），拿掉。",
}


class PunctPanel(FindingPanel):
    KIND = checks.PUNCT
    TITLE = "標點校對"
    UNIT = "處"
    NOTHING = "沒有標點問題"
    SORTS = (("text", "本文順序"), ("type", "類型"))

    reflow_requested = Signal()        # 固定斷行的書：先整理段落換行

    def __init__(self, parent=None):
        self.types = set(TYPES) - DEFAULT_OFF
        self.separator: str | None = None        # 分隔線統一成哪個符號；只管這本書，不記住
        super().__init__(parent)

    # ------------------------------------------------------------------ 設定

    def set_settings(self, types: set):
        """程式帶入設定，不送出 settings_changed。"""
        self.types = set(types) & set(TYPES)

    def _set_types(self, types: set):
        self.types = set(types)
        self._show_filters()
        self.settings_changed.emit()

    def _set_separator(self, separator: str | None):
        self.separator = separator
        self._show_filters()
        self.settings_changed.emit()

    def _separators(self) -> dict:
        """這本書有哪幾種分隔線：{符號: 幾行}。"""
        return self._result.extra.get("separators", {}) if self._result is not None else {}

    def fill_options(self, menu):
        menu.addSeparator()
        menu_heading(menu, i18n.T("標點"))
        self.add_types(menu, [*((key, _NAMES[key], _HINTS[key]) for key in PUNCTUATION), "可疑字詞",
                              *((key, _NAMES[key], _HINTS[key]) for key in WORD_PROBLEM_LABELS)],
                       lambda: self.types, self._set_types)
        menu.addSeparator()
        menu_heading(menu, i18n.T("分隔線統一成"))
        styles = self._separators()
        actions = self.add_choices(menu, [(None, NO_UNIFY), *((key, f"{key * SEPARATOR_LENGTH}（{count:,} 行）") for key, count in styles.items())],
                                   lambda: self.separator, self._set_separator)
        if len(styles) < 2 and self.separator is None:         # 只有一種：沒有可以統一的
            for action in actions:
                action.setEnabled(False)

    def filters(self) -> list:
        off = [key for key in TYPES if key not in self.types and key not in DEFAULT_OFF]
        shown = [(f"不含{_NAMES[key]}", lambda key=key: self._set_types(self.types | {key})) for key in off]
        if len(off) > 3:
            shown = [(f"不含 {len(off)} 種類型", self._all_types)]
        if self.separator is not None:
            shown.append((f"分隔線統一成 {self.separator * SEPARATOR_LENGTH}", lambda: self._set_separator(None)))
        return shown

    def _all_types(self):
        self._set_types(set(TYPES) - DEFAULT_OFF | self.types)

    def show_result(self, result, scope=None):
        super().show_result(result, scope)
        if self.separator is not None and self.separator not in self._separators():        # 那種分隔線改到一行都不剩
            self._set_separator(None)

    # ------------------------------------------------------------------ 每一筆

    def ticked_at_first(self, item) -> bool:
        return item.auto

    def sort_key(self, item):
        return TYPES.index(item.types[0]) if item.types[0] in TYPES else -1

    def row_action(self, item) -> str:
        return "只修這處" if item.auto else ""

    def run_label(self, items) -> str:
        return f"修正 {len(items):,} 處"

    def row_pieces(self, item) -> list:
        if item.how == checks.JOIN:
            first, second = (line.strip() for line in item.text.split("\n", 1))
            return self.near(first + second, len(first), len(first), ("⌒", NEW))
        if item.how == checks.SPLIT:
            return self.near_all(item.text, [(start, start, [("⏎", NEW)]) for start, _end, _new in item.parts])
        if not item.auto:
            return self.near_all(item.text, [(start, end, [(item.text[start:end], NEW)]) for start, end, _new in item.parts])
        return self.near_all(item.text, [(start, end, [(item.text[start:end], CUT), (new, NEW)]) for start, end, new in item.parts])

    def row_meta(self, item) -> str:
        """換字、刪字看第一行就知道；接行、分段、需手動處理的寫出來。"""
        what = self._what(item) if item.how in (checks.JOIN, checks.SPLIT) else "" if item.auto else item.label
        return "，".join(part for part in (i18n.T(what), self.chapter_at(self.row_near(item))) if part)

    @staticmethod
    def _what(item) -> str:
        if not item.auto:
            return f"{item.label}，手動處理"
        if item.how == checks.JOIN:
            return "接回上一行"
        if item.how == checks.SPLIT:
            return "從這裡分成兩段" if len(item.parts) == 1 else f"從這裡分成 {len(item.parts) + 1} 段"
        changed = dict.fromkeys(new for start, end, new in item.parts if new and end > start)
        added = dict.fromkeys(new for start, end, new in item.parts if end == start)
        said = ([f"改成 {'、'.join(changed)}"] if changed else []) + ([f"補上 {'、'.join(added)}"] if added else [])
        return "，".join(said) or "刪去"

    def note(self, item) -> tuple:
        stamp = {checks.JOIN: "接", checks.SPLIT: "分", checks.CUT: "刪", checks.REPLACE: "改"}.get(item.how, "查")
        return self._what(item), "修正" if item.auto else "", stamp

    def note_row(self, item) -> int:
        return item.end                    # 接行的寫在被接上去的那一行

    def mark_style(self, item) -> str:
        return Mark.CUT if item.how in (checks.CUT, checks.REPLACE) else Mark.WAVE

    def mark_spans(self, item) -> tuple:
        return tuple((start, end) for start, end, _new in item.parts)

    def _mark(self, item, row: int) -> Mark | None:
        mark = super()._mark(item, row)
        if row == item.end:
            return mark
        return replace(mark, style=Mark.JOIN, spans=(), current=False) if mark.on else None        # 上一行的行尾

    # ------------------------------------------------------------------ 說明行、空的狀態

    def message(self):
        wrapped = self._result.extra.get("wrapped", 0)
        if not wrapped:
            return None
        # 一段話分成好幾行、不是照字數切的書，「整理段落換行」接不回去：只說有幾段沒列
        able = self._result.extra.get("hard_wrapped")
        return "triangle-alert", "warn", f"{wrapped:,} 段跨行引號未列出", "整理段落換行" if able else "", self.reflow_requested.emit

    def empty_state(self) -> tuple:
        if not self.types and self.separator is None:
            return "circle-alert", "warn", "沒有選擇類型", "選擇全部類型", self._all_types
        if self.scope() is not None:
            return super().empty_state()
        if self.message() is not None:
            return self.message()
        if not self.types >= set(TYPES) - DEFAULT_OFF:
            return "check", "ok", "選取的類型沒有要處理的", "顯示全部類型", self._all_types
        return super().empty_state()

    # ------------------------------------------------------------------ 處理

    @staticmethod
    def process(lines: list, items: list) -> tuple:
        """回傳（新的整份行, 新的每一行原本是第幾行, 做完的提示）。"""
        result, rows, count = apply_fixes(lines, [item.data["fix"] for item in items if item.auto])
        return result, rows, f"已修正 {count:,} 處標點"
