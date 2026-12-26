"""「排版設定」清單（功能列「排版」）：段落、章節標題、標點與數字三組設定，最下面是繁簡轉換。

這裡就是一鍵排版的設定：改了自動記住（changed），一鍵排版、目錄右鍵「套用格式」用 current_options() 讀，所以沒有套用、
保存按鈕。跟內建的常用組合不一樣的那幾項前面加點、下拉加框，底列寫改了幾項、可以全部還原。
「自動合併標題」在章節（預覽＋套用到本文），不在這裡；只排選取的章在目錄右鍵。
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.format_options import KEEP_ORIGINAL, FormatOptions
from core.paragraph_split import SPLIT_CHOICES, SPLIT_HIGH, SPLIT_MEDIUM, SPLIT_OFF
from core.text_format import QUOTE_KEEP, QUOTE_STYLES
from . import i18n
from .theme import CTL_SM, ROW, S4, S8, S12, S16, SETTING_W
from .widgets import MarkedLabel, PanelScroll, ToggleSwitch, fit_combo, make_column_foot, make_column_header

_CHECKBOX_FIELDS = [
    ("reflow_paragraphs", "整理段落換行"),
    ("remove_extra_spaces", "刪除多餘空格"),
]

# 開關不放滑鼠提示：切換之後在本文下緣的狀態文字說一句這個開關會做什麼。
OPTION_STATUS = {
    "reflow_paragraphs": "排版時把固定字數斷開的段落接回同一行",
    "remove_extra_spaces": "排版時刪掉行尾與中文字之間的空白，中英數之間的空格保留",
}

# 空行、縮排用下拉直接寫出結果：分成幾個開關的話，有些組合會互相打架（兩種縮排同時開、
# 段落間空行卻沒刪掉原本的空行），也看不出幾個開關合起來是什麼樣子。
# 選項 → 要打開的排版欄位（沒列的都是關）；第一個是「不改」。
PARAGRAPH_CHOICES = {"保留原樣": {}, "不空行": {"remove_extra_empty": True},
                     "空一行": {"remove_extra_empty": True, "add_paragraph_empty": True}}
TITLE_SPACING_CHOICES = {"不另加": {}, "前後各一行": {"format_title": True},
                         "前兩行、後一行": {"add_empty": True, "format_title": True}}
INDENT_CHOICES = {"保留原樣": {}, "兩個全形空格": {"auto_indent": True},
                  "四個半形空格": {"auto_indent": True, "halfwidth_indent": True}, "不縮排": {"remove_indent": True}}


def paragraph_choice(options: FormatOptions) -> str:
    return "空一行" if options.add_paragraph_empty else "不空行" if options.remove_extra_empty else "保留原樣"


def title_spacing_choice(options: FormatOptions) -> str:
    return "前兩行、後一行" if options.add_empty else "前後各一行" if options.format_title else "不另加"


def indent_choice(options: FormatOptions) -> str:
    if options.auto_indent:
        return "四個半形空格" if options.halfwidth_indent else "兩個全形空格"
    return "不縮排" if options.remove_indent else "保留原樣"


NUM_STYLE_CHOICES = [KEEP_ORIGINAL, "中文數字", "阿拉伯數字"]
SEP_STYLE_CHOICES = [KEEP_ORIGINAL, "半形空格", "全形空格", "冒號"]
# 以前存下來的選項名稱 → 現在的（第 109 輪改了用詞；設定檔裡存的是選項的字）
LEGACY_CHOICES = {"保留原文": KEEP_ORIGINAL, "只拆高信心": SPLIT_HIGH, "拆高、中信心": SPLIT_MEDIUM}
PUNCT_CHOICES = ["不轉換", "轉全形", "轉半形"]
DIGIT_CHOICES = ["不轉換", "轉全形", "轉半形"]


# 三組下拉，照畫面的順序：（標題, ((存檔的代號, 名稱, 選項), …)）。名稱最多四個字：清單拉到最窄時還放得下
SECTIONS = (
    ("段落", (("paragraph", "段落之間", list(PARAGRAPH_CHOICES)), ("indent", "段首縮排", list(INDENT_CHOICES)),
            ("long_paragraph", "長段落", list(SPLIT_CHOICES)))),
    # 章節編號、編號間隔有一個不是保留原樣，標題就照設定重寫，前面的 Markdown 記號（#）一起拿掉
    ("章節標題", (("title_spacing", "標題前後", list(TITLE_SPACING_CHOICES)), ("num_style", "章節編號", NUM_STYLE_CHOICES),
              ("sep_style", "編號間隔", SEP_STYLE_CHOICES))),
    # 對話引號：有方向的引號照原本的內外層對應，一行一行轉（core/text_format.convert_quotes）
    ("標點與數字", (("quote_style", "對話引號", list(QUOTE_STYLES)), ("punct", "標點符號", PUNCT_CHOICES), ("digit", "數字", DIGIT_CHOICES))),
)


def default_options() -> FormatOptions:
    """還沒改過設定時的常用組合：段落之間不空行、標題前兩行後一行、段首兩個全形空格、編號間隔用半形空格。"""
    return FormatOptions(remove_extra_empty=True, add_empty=True, auto_indent=True, format_title=True, sep_style="半形空格")


def _width_choice(full: bool, half: bool) -> str:
    return "轉全形" if full else "轉半形" if half else "不轉換"


def options_as_state(options: FormatOptions) -> dict:
    """一組排版設定在面板上是什麼樣子（跟 OptionsPanel.options_state 同一種寫法）。"""
    return {
        "checks": {field: bool(getattr(options, field)) for field, _label in _CHECKBOX_FIELDS},
        "paragraph": paragraph_choice(options),
        "title_spacing": title_spacing_choice(options),
        "indent": indent_choice(options),
        "long_paragraph": options.long_paragraph if options.long_paragraph in SPLIT_CHOICES else SPLIT_OFF,
        "quote_style": options.quote_style,
        "num_style": options.num_style,
        "sep_style": options.sep_style,
        "punct": _width_choice(options.normalize_punct, options.halfwidth_punct),
        "digit": _width_choice(options.fullwidth_digits, options.halfwidth_digits),
    }


def describe_options(options: FormatOptions) -> list:
    """目前會生效的排版項目，用來寫在確認視窗裡。

    從目錄右鍵「套用格式到這幾章」時不一定看得到排版設定，
    所以要把即將套用的項目列出來，不能只說「要套用格式嗎」。"""
    items = [label for field, label in _CHECKBOX_FIELDS if getattr(options, field)]
    for label, choice, unchanged in (("段落之間", paragraph_choice(options), "保留原樣"),
                                     ("標題前後", title_spacing_choice(options), "不另加"),
                                     ("段首縮排", indent_choice(options), "保留原樣")):
        if choice != unchanged:
            items.append(f"{label}：{choice}")
    if options.long_paragraph in SPLIT_CHOICES and options.long_paragraph != SPLIT_OFF:
        items.append(f"長段落：{options.long_paragraph}")
    if options.quote_style != QUOTE_KEEP:
        items.append(f"對話引號：{options.quote_style}")
    if options.num_style != KEEP_ORIGINAL:
        items.append(f"章節編號：{options.num_style}")
    if options.sep_style != KEEP_ORIGINAL:
        items.append(f"編號間隔：{options.sep_style}")
    if options.normalize_punct:
        items.append("標點符號：轉全形")
    elif options.halfwidth_punct:
        items.append("標點符號：轉半形")
    if options.fullwidth_digits:
        items.append("數字：轉全形")
    elif options.halfwidth_digits:
        items.append("數字：轉半形")
    return items


class OptionsPanel(QWidget):
    # 使用者切換了某個開關：（開關名稱, 開或關, 一句說明）→ 主視窗寫在狀態文字
    option_toggled = Signal(str, bool, str)
    # 使用者換了某個下拉：（標籤, 選到的值）
    choice_changed = Signal(str, str)
    # 使用者改了任何一項（開關或下拉）：主視窗存成一鍵排版的設定
    changed = Signal()
    # 按了「還原排版設定」：還原之前的樣子（options_state），主視窗附「復原」
    was_reset = Signal(dict)
    script_convert_requested = Signal()

    def __init__(self, initial: FormatOptions, parent=None):
        super().__init__(parent)
        self._defaults = options_as_state(default_options())
        self._checkboxes: dict[str, QCheckBox] = {}
        self.combos: dict[str, QComboBox] = {}
        self._labels: dict[str, MarkedLabel] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        header, _header_layout = make_column_header("排版設定")
        root.addWidget(header)
        scroll = self._scroll = PanelScroll()
        root.addWidget(scroll, 1)

        body = QVBoxLayout(scroll.content)
        body.setContentsMargins(S16, 0, S4, S12)       # 右邊捲軸的位置已經留了 12
        body.setSpacing(0)
        for index, (title, settings) in enumerate(SECTIONS):
            self._add_heading(body, title, first=index == 0)
            for key, label, choices in settings:
                self._add_combo(body, key, label, choices)
            if index == 0:                             # 整理段落換行、刪除多餘空格也是段落的設定
                for field, label in _CHECKBOX_FIELDS:
                    self._add_switch(body, field, label)
        self._add_heading(body, "轉換")
        self.convert_button = QPushButton("繁簡轉換…")
        self.convert_button.clicked.connect(self.script_convert_requested.emit)
        body.addSpacing(S4)
        body.addWidget(self.convert_button, 0, Qt.AlignmentFlag.AlignLeft)
        body.addStretch(1)

        self.paragraph_combo, self.indent_combo = self.combos["paragraph"], self.combos["indent"]
        self.long_combo, self.title_spacing_combo = self.combos["long_paragraph"], self.combos["title_spacing"]
        self.num_style_combo, self.sep_style_combo = self.combos["num_style"], self.combos["sep_style"]
        self.quote_combo, self.punct_combo = self.combos["quote_style"], self.combos["punct"]
        self.digit_combo = self.combos["digit"]

        self.foot, foot_layout = make_column_foot()
        self.changed_label = MarkedLabel("")
        self.changed_label.setObjectName("footerLabel")
        self.changed_label.set_marked(True)
        foot_layout.addWidget(self.changed_label)
        foot_layout.addStretch(1)
        self.reset_button = QPushButton("還原排版設定")
        self.reset_button.setProperty("ctl", "sm")
        self.reset_button.clicked.connect(self._reset)
        foot_layout.addWidget(self.reset_button)
        root.addWidget(self.foot)
        self.set_options(initial)
        self._show_changes()

    # ------------------------------------------------------------------ 組成

    def _add_heading(self, body: QVBoxLayout, title: str, first: bool = False):
        if not first:
            body.addSpacing(S12)
        label = QLabel(title)
        label.setObjectName("blockHead")
        label.setFixedHeight(ROW)
        body.addWidget(label)

    def _add_combo(self, body: QVBoxLayout, key: str, label_text: str, choices: list):
        row = QHBoxLayout()
        row.setContentsMargins(0, S4, 0, S4)
        row.setSpacing(S8)
        label = self._labels[key] = MarkedLabel(label_text)
        combo = self.combos[key] = QComboBox()
        combo.setObjectName("settingCombo")
        combo.setAccessibleName(label_text)
        combo.addItems(choices)
        # activated 只在使用者自己選的時候送出；程式帶入設定不算
        combo.activated.connect(lambda _index: self._on_combo_activated(label_text, combo))
        combo.currentIndexChanged.connect(self._show_changes)
        row.addWidget(label, 1)
        row.addWidget(combo)
        body.addLayout(row)

    def _add_switch(self, body: QVBoxLayout, field: str, label: str):
        checkbox = self._checkboxes[field] = ToggleSwitch(label)
        checkbox.setFixedHeight(CTL_SM + S8)           # 跟下拉的那幾列同高
        # clicked 只在使用者自己切換時送出；還原設定、一鍵排版後歸零不會洗掉狀態文字
        checkbox.clicked.connect(lambda on: self.option_toggled.emit(label, on, OPTION_STATUS[field]))
        checkbox.clicked.connect(lambda _on: self.changed.emit())
        checkbox.toggled.connect(self._show_changes)
        body.addWidget(checkbox)

    def show_option(self, field: str):
        """捲到那個開關、焦點放上去（提示列的「整理段落換行」）。"""
        checkbox = self._checkboxes[field]
        self._scroll.ensureWidgetVisible(checkbox)
        checkbox.setFocus()

    def focus_target(self) -> QWidget:
        """打開清單、按 F6 時焦點放哪裡。"""
        return self._scroll

    def _on_combo_activated(self, label_text: str, combo: QComboBox):
        self.choice_changed.emit(label_text, i18n.combo_value(combo))
        self.changed.emit()

    def fit_combos(self):
        """下拉同寬、至少放得下最長的選項，不截字。套用主題、切換繁簡之後由主視窗呼叫。"""
        for combo in self.combos.values():
            combo.ensurePolished()
            fit_combo(combo)
        width = max(SETTING_W, *(combo.minimumWidth() for combo in self.combos.values()))
        for combo in self.combos.values():
            combo.setFixedWidth(width)

    # ------------------------------------------------------------------ 改過的項目

    def _show_changes(self, *_args):
        """跟常用組合不一樣的標出來。"""
        if not hasattr(self, "reset_button"):
            return                                     # 還在組裝
        state, count = self.options_state(), 0
        for key, combo in self.combos.items():
            different = state[key] != self._defaults[key]
            count += different
            self._labels[key].set_marked(different)
            if combo.property("changed") != different:
                combo.setProperty("changed", different)
                combo.style().unpolish(combo)
                combo.style().polish(combo)
        for field, checkbox in self._checkboxes.items():
            different = state["checks"][field] != self._defaults["checks"][field]
            count += different
            checkbox.set_marked(different)
        i18n.set_text(self.changed_label, f"已改 {count} 項")
        for widget in (self.changed_label, self.reset_button):       # 底列一直在，三欄才連成一條
            widget.setVisible(count > 0)

    def _reset(self):
        before = self.options_state()
        self._scroll.setFocus()                        # 按鈕接著就收起來，焦點不能不見
        self.restore_options_state(self._defaults)
        self.changed.emit()
        self.was_reset.emit(before)

    # ------------------------------------------------------------------ 讀寫

    def current_options(self, structure_mode: str) -> FormatOptions:
        state = self.options_state()
        values = dict(state["checks"])
        for key, choices in (("paragraph", PARAGRAPH_CHOICES), ("title_spacing", TITLE_SPACING_CHOICES),
                             ("indent", INDENT_CHOICES)):
            values.update(choices.get(state[key], {}))
        return FormatOptions(
            **values,
            normalize_punct=state["punct"] == "轉全形",
            halfwidth_punct=state["punct"] == "轉半形",
            fullwidth_digits=state["digit"] == "轉全形",
            halfwidth_digits=state["digit"] == "轉半形",
            long_paragraph=state["long_paragraph"],
            quote_style=state["quote_style"],
            num_style=state["num_style"],
            sep_style=state["sep_style"],
            structure=structure_mode,
        )

    def options_state(self) -> dict:
        """目前的勾選與下拉，存成可以寫進 JSON 的樣子（下次開程式時還原）。"""
        return {"checks": {field: checkbox.isChecked() for field, checkbox in self._checkboxes.items()},
                **{key: i18n.combo_value(combo) for key, combo in self.combos.items()}}

    def restore_options_state(self, state: dict):
        """還原 options_state() 存下來的值；認不得的欄位直接略過。"""
        checks = state.get("checks") if isinstance(state.get("checks"), dict) else {}
        for field, checked in checks.items():
            if field in self._checkboxes:
                self._checkboxes[field].setChecked(bool(checked))
        for key, combo in self.combos.items():
            value = state.get(key)
            if isinstance(value, str):
                i18n.set_combo_value(combo, LEGACY_CHOICES.get(value, value))

    def set_options(self, options: FormatOptions):
        """照一組排版設定擺好開關與下拉（沒存過設定時的常用組合）。"""
        self.restore_options_state(options_as_state(options))
