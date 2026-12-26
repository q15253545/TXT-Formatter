"""「非正文」清單：廣告、作者感言、網頁字元碼、重複段落。高、中、低信心各一組，重複段落自成一組（條件在它的標題下面）。

三種處理方式：刪整行、只刪句子裡的一段、換成原本的字。"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from core.ad_scan import (
    AD_CATEGORY_LABELS, AD_ONLY_CATEGORIES, NOTE_CATEGORIES, REPEAT_MIN_COUNT, REPEAT_MIN_LENGTH, process_candidates,
)

from . import checks, i18n
from .finding_panel import ConditionSpin, FindingPanel
from .theme import ICON, S4, S8, S16
from .widgets import menu_heading

REPEAT = "repeat"
AD_TYPES = tuple(key for key in AD_ONLY_CATEGORIES if key != REPEAT)        # 廣告與網頁字元
TYPES = tuple(key for key in AD_CATEGORY_LABELS if key != REPEAT) + (REPEAT,)
REPEAT_LENGTH_RANGE, REPEAT_COUNT_RANGE = (2, 60), (2, 50)
_NAMES = {**AD_CATEGORY_LABELS, REPEAT: "重複段落"}
_CONDITION_DELAY_MS = 150              # 按住數字框的箭頭：停一下再重新檢查

# 只有需要解釋的類型才寫提示；其餘看名字就懂
_HINTS = {
    "meta": "作者、字數、發表日期與平台、整行的裝飾分隔線。\n單獨一行的日期列為中信心，預設不勾選。",
    "entity": "網頁轉存時沒轉回來的字元碼（&#29368;、&nbsp;、&amp;）、HTML 標籤（<br>、<b>），\n"
              "以及論壇的 BBCode（[b]…[/b]、[url=…]…[/url]，同一行開、關都有才算）。\n"
              "換回原本的字、拿掉標記，不刪整行（章節標題裡的也會換）。",
    "lost": "行首的 ??、單獨一行的 ??。\n拿掉問號，正文留著。",
}


class AdPanel(FindingPanel):
    KIND = checks.AD
    TITLE = "非正文內容"
    UNIT = "筆"
    NOTHING = "沒有非正文內容"
    MAIN_DONE = "高信心已處理完"
    FOLDED = frozenset({"mid", "low", REPEAT})
    SORTS = (("text", "本文順序"), ("type", "類型"), ("count", "重複次數"))

    def __init__(self, parent=None):
        self.types = set(TYPES)
        self.repeat = (REPEAT_MIN_LENGTH, REPEAT_MIN_COUNT)
        super().__init__(parent)
        self._condition = self._build_condition()

    def _build_condition(self) -> QWidget:
        """重複段落的條件：最短幾字、至少幾次。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(S16 + ICON + S8, 0, S4, 0)
        layout.setSpacing(S4)
        self.length_spin = ConditionSpin("重複段落最短幾字", *REPEAT_LENGTH_RANGE)
        self.count_spin = ConditionSpin("重複段落至少幾次", *REPEAT_COUNT_RANGE)
        for before, spin, after in (("最短", self.length_spin, "字"), ("至少", self.count_spin, "次")):
            for widget in (QLabel(before), spin, QLabel(after)):
                if widget is not spin:
                    widget.setObjectName("fileLabel")
                layout.addWidget(widget)
            layout.addSpacing(S8)
            spin.valueChanged.connect(self._on_condition)
            spin.finished.connect(lambda: self.list.setFocus())
        layout.addStretch(1)
        self._condition_timer = QTimer(row)
        self._condition_timer.setSingleShot(True)
        self._condition_timer.setInterval(_CONDITION_DELAY_MS)
        self._condition_timer.timeout.connect(self.settings_changed.emit)
        return row

    # ------------------------------------------------------------------ 設定（存在設定檔）

    def group_extra(self, key: str) -> QWidget | None:
        return self._condition if key == REPEAT else None

    def keeps_header(self, key: str) -> bool:
        return key == REPEAT and REPEAT in self.types

    def set_settings(self, types: set, repeat: tuple):
        """程式帶入設定，不送出 settings_changed。"""
        self.types, self.repeat = set(types), repeat
        for spin, value in ((self.length_spin, repeat[0]), (self.count_spin, repeat[1])):
            blocked = spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(blocked)

    def _on_condition(self):
        self.repeat = self.length_spin.value(), self.count_spin.value()
        self._condition_timer.start()

    def _set_types(self, types: set):
        self.types = set(types)
        self._show_filters()
        self.settings_changed.emit()

    def fill_options(self, menu):
        menu.addSeparator()
        menu_heading(menu, i18n.T("類型"))
        self.add_types(menu, [(key, _NAMES[key], _HINTS.get(key, "")) for key in TYPES], lambda: self.types, self._set_types)

    def filters(self) -> list:
        off = [key for key in TYPES if key not in self.types]
        if len(off) > 3:
            return [(f"不含 {len(off)} 種類型", lambda: self._set_types(set(TYPES)))]
        return [(f"不含{checks.AD_SHORT[key]}", lambda key=key: self._set_types(self.types | {key})) for key in off]

    # ------------------------------------------------------------------ 每一筆

    def ticked_at_first(self, item) -> bool:
        return item.group == "high"

    def clip(self, items, spans) -> list:
        return checks.clip_ads(items, spans)

    def sort_key(self, item):
        if self._sort == "count":
            return -item.data.get("repeat_count", 0)
        return TYPES.index(item.types[0])

    def row_action(self, item) -> str:
        return {checks.DELETE: "只刪這筆", checks.CUT: "只刪這段", checks.REPLACE: "只修這筆"}[item.how]

    def run_label(self, items) -> str:
        verb = "刪除" if all(item.how == checks.DELETE for item in items) else "處理"
        return f"{verb} {len(items):,} 筆"

    def note(self, item) -> tuple:
        kind = checks.AD_SHORT[item.types[0]]
        if item.how == checks.REPLACE:
            return f"{kind}，改成 {item.fix.strip()}", "修正", "改"
        if item.how == checks.CUT:
            return f"{kind}，刪去這一段", "刪除", "刪"
        lines = item.end - item.row + 1
        return f"{kind}，刪去" + (f"（{lines:,}\u00a0行）" if lines > 1 else ""), "刪除", "刪"

    def message(self):
        return super().message() if self.types != {REPEAT} else None

    def empty_state(self) -> tuple:
        if not self.types:
            return "circle-alert", "warn", "沒有選擇類型", "選擇全部類型", lambda: self._set_types(set(TYPES))
        if self.scope() is not None:
            return super().empty_state()
        if self.types == {REPEAT}:
            return "check", "ok", "沒有符合條件的重複段落", "", lambda: None
        if self.types != set(TYPES):
            return "check", "ok", "選取的類型沒有要處理的", "顯示全部類型", lambda: self._set_types(set(TYPES))
        return super().empty_state()

    # ------------------------------------------------------------------ 處理

    @staticmethod
    def process(lines: list, items: list) -> tuple:
        """回傳（新的整份行, 新的每一行原本是第幾行, 做完的提示）。同一行在兩組都勾了只會處理一次。"""
        result, rows, removed = process_candidates(lines, [item.data for item in items])
        parts = []
        if removed:
            parts.append(f"刪除 {removed:,} 行")
        for how, text in ((checks.CUT, "句中 {:,} 段"), (checks.REPLACE, "換字 {:,} 處")):
            count = len({item.row for item in items if item.how == how})
            if count:
                parts.append(text.format(count))
        return result, rows, "非正文內容：" + "、".join(parts)


def types_of(saved_ads: set, saved_notes: set, repeat: bool) -> set:
    """設定檔分開記的三樣 → 「選項」勾的類型。"""
    return set(saved_ads) | set(saved_notes) | ({REPEAT} if repeat else set())


def split_types(types: set) -> tuple:
    """types_of 的反過來：（廣告與網頁字元, 作者感言與作品資訊, 有沒有重複段落）。"""
    return types & set(AD_TYPES), types & set(NOTE_CATEGORIES), REPEAT in types
