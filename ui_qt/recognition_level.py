"""辨識章節的「章的寫法」「卷的寫法」：左邊是寫法清單（最上面是內建的，接著是積木組合、自己寫的規則），
右邊是選到的那一種：怎麼調整、本文符合哪幾行。"""

import re

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QVBoxLayout, QWidget,
)

from core import safe_regex
from core.chapter_parse import SPECIAL_LEVELS, heading_word
from core.title_blocks import (
    COLUMNS, auto_name, block_rule, blocks_from_sample, confidence, options, template, templates_by_confidence,
)
from core.title_markers import strip_persistent_title_marker
from core.user_rules import is_risky_pattern, literal_rule, match_user_chapter_rule, rule_from_sample

from . import i18n
from .finding_list import row_font
from .preview_table import PreviewTable
from .theme import CTL_SM, FS_SM, ROW, ROW_2, S4, S8, S12, S16, SWITCH_W, active_tokens
from .widgets import (
    ContextPreview, ElidedLabel, GripSplitter, IconTextButton, MenuButton, SearchInput, ToggleSwitch, flow_container, menu_heading,
    restyle,
)
from .window_frame import FitScroll, PreviewSplitter

CHAPTER, VOLUME = 2, 1
_COLUMN_NAMES = {"frame": "外框", "prefix": "前綴", "number": "數字", "unit": "單位", "sep": "分隔", "title": "章名"}
# 內建的寫法＝自動辨識：前綴、數字…都固定，只有單位可以開關（對到「關掉的字」）
BUILTIN_UNITS = {CHAPTER: ("章", "回", "節", "折", "幕"), VOLUME: ("卷", "部", "篇", "集", "季")}
_NUMBER_SAMPLES = {"一二三": "十二", "123": "12", "全形１２": "１２", "壹貳參": "拾貳"}
_SEP_SHOWN = {"無": "", "空格": " ", ".": ". ", "-": " - "}
_LINES_SHOWN = 300
_LEFT_WIDTH, _LEFT_MIN, _RIGHT_MIN = 270, 220, 300
_LABEL_W = 76                 # 「名稱」「外框」這一欄的寬
_NOTE_W = 96                  # 「會加入目錄」
# 自己寫規則的常用片段：（名稱, 插入的正則, 說明）。說明是給不懂正則的人看的，不解釋語法
_SNIPPETS = (
    ("章號", r"(?P<number>[0-9０-９]{1,8})", "數字章號，用於缺章檢查與連續編號"),
    ("中文章號", r"(?P<number>[一二兩两三四五六七八九十百千零〇]{1,8})", "中文數字章號"),
    ("章名", r"(?P<title>\S.*?)", "章號後面的標題文字"),
    ("任意文字", ".*", "任何字都可以，長度不限"),
    ("空白", r"\s*", "可有可無的空白"),
    ("行首", "^", "從這一行的開頭開始比對"),
    ("行尾", "$", "比對到這一行結束"),
)


def is_written_rule(rule) -> bool:
    """清單上的一項是自己寫的正則規則（不是內建、不是積木組合）。"""
    return rule is not None and not rule.get("blocks")


def pattern_problem(pattern: str) -> str:
    """正則不能用時的一句說明（空白、寫錯）；可以用就是空字串。"""
    if not pattern.strip():
        return "規則是空的"
    try:
        safe_regex.compile(pattern, re.IGNORECASE)
    except safe_regex.errors as error:
        return f"規則寫法有誤：{error}"
    return ""


def _builtin_blocks(level: int, units) -> dict:
    return {"frame": list(options("frame", level)), "prefix": ["第"], "number": ["一二三", "123", "全形１２"],
            "unit": list(units), "sep": list(options("sep", level)), "title": "可有可無"}


def _shown_option(blocks: dict, column: str, last: dict) -> str:
    """範例裡這一欄寫哪個選項：最後點的那個，沒有就用最常見的。"""
    chosen = [blocks[column]] if column == "title" else blocks[column]
    if last.get(column) in chosen:
        return last[column]
    if column == "sep" and "空格" in chosen:
        return "空格"
    return chosen[0] if chosen else ""


def example_line(blocks: dict, last: dict | None = None) -> str:
    """照積木寫一行範例：「第十二章 過河」。"""
    shown = {column: _shown_option(blocks, column, last or {}) for column in COLUMNS}
    opening, closing = shown["frame"].split() if shown["frame"] not in ("無", "") else ("", "")
    prefix = {"無": "", "N-": "2-"}.get(shown["prefix"], shown["prefix"])          # 卷號-章號：「2-12 過河」
    spacer = " " if prefix.isascii() and prefix.rstrip(".").isalpha() else ""
    unit = "" if shown["unit"] == "無" else shown["unit"]
    head = f"{opening}{prefix}{spacer}{_NUMBER_SAMPLES.get(shown['number'], '')}{unit}{closing}"
    if shown["title"] == "沒有":
        return head + (shown["sep"] if shown["sep"] not in ("無", "空格") else "")
    return head + _SEP_SHOWN.get(shown["sep"], shown["sep"]) + "過河"


def _style_of(sample: str, level: int) -> tuple:
    """這一行照這個層級的積木組起來，有多像：（積木, 認得出的前綴和單位有幾個）；組不出來是（None, -1）。"""
    blocks = blocks_from_sample(sample, level)
    if blocks is None or match_user_chapter_rule(sample, [block_rule(blocks, level)]) is None:
        return None, -1
    return blocks, (blocks["prefix"] != ["無"]) + (blocks["unit"] != ["無"])


class _RuleList(QListWidget):
    """寫法清單：剛好放得下每一種，地方不夠才捲動。空白鍵開關選到的那一種。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("comboList")
        self.setAccessibleName("寫法")
        policy = self.sizePolicy()
        policy.setVerticalPolicy(policy.Policy.Maximum)
        self.setSizePolicy(policy)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setProperty("gutterReserved", True)           # 選取列要跟上面的輸入欄對齊，不留捲軸的位置

    def sizeHint(self):
        return QSize(_LEFT_MIN, self.count() * ROW_2)

    def minimumSizeHint(self):
        return QSize(0, ROW_2)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and self.currentItem() is not None:
            self.itemWidget(self.currentItem()).toggle.click()
            return
        super().keyPressEvent(event)


class _RuleRow(QWidget):
    """清單的一列：範例（或自己取的名稱）、種類與行數、開關。"""

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(S8, S4, S8, S4)
        layout.setSpacing(S8)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.name_label = ElidedLabel("")
        self.info_label = ElidedLabel("")
        self.info_label.setObjectName("fileLabel")
        for label in (self.name_label, self.info_label):
            i18n.skip(label)
            text.addWidget(label)
        layout.addLayout(text, 1)
        self.toggle = ToggleSwitch("", fill=False)
        self.toggle.setFixedWidth(SWITCH_W)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # 用鍵盤時在清單上按空白鍵
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignTop)


class LevelPage(QWidget):
    """章或卷的一頁。dialog 記著所有規則（combos、_plain、disabled），這裡直接改。"""

    def __init__(self, dialog, level: int):
        super().__init__()
        self._dialog = dialog
        self.level = level
        self._last: dict = {}             # 每一欄最後點的選項：標題的範例照這個顯示
        self._updating = False
        self._line_rows: list = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # 左右之間可以拖；兩邊本來就分得清楚，滑鼠移上去才畫線
        self.splitter = GripSplitter(Qt.Orientation.Horizontal, quiet=True)
        self.splitter.setHandleWidth(S8)
        self.splitter.addWidget(self._build_list())
        self.splitter.addWidget(self._build_detail())
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([_LEFT_WIDTH, 10000])
        layout.addWidget(self.splitter)

    # ------------------------------------------------------------------ 版面

    def _build_list(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(_LEFT_MIN)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(S8, S12, 0, S12)
        layout.setSpacing(S8)
        entry = QVBoxLayout()
        entry.setContentsMargins(S8, 0, S8, 0)
        entry.setSpacing(S4)
        self.sample_input = SearchInput("貼上未辨識的標題")
        self.sample_input.returnPressed.connect(self._add_from_sample)
        self.sample_button = QPushButton("新增")
        self.sample_button.setProperty("ctl", "xs")
        self.sample_button.clicked.connect(lambda: self._add_from_sample())
        self.sample_input.add_button(self.sample_button)
        entry.addWidget(self.sample_input)
        self.sample_message = QLabel("")
        self.sample_message.setObjectName("fileLabel")
        self.sample_message.setWordWrap(True)
        self.sample_message.hide()
        entry.addWidget(self.sample_message)
        layout.addLayout(entry)
        self.combo_list = _RuleList()
        self.combo_list.currentRowChanged.connect(self._on_row_changed)
        layout.addWidget(self.combo_list)
        self.add_button = MenuButton("＋ 常用寫法")
        self.add_button.setAccessibleName("從常用寫法新增")
        menu = QMenu(self.add_button)
        for index, (grade, items) in enumerate(templates_by_confidence(self.level)):
            if index:
                menu.addSeparator()
            menu_heading(menu, f"{grade}信心")
            for key, label in items:
                menu.addAction(label, lambda key=key: self._add_template(key))
        menu.addSeparator()
        menu.addAction("空白組合", self._add_blank)
        menu.addAction("自己寫的規則", self._add_written)
        self.add_button.setMenu(menu)
        under = QHBoxLayout()
        under.setContentsMargins(S8, 0, S8, 0)
        under.addWidget(self.add_button)
        under.addStretch(1)
        layout.addLayout(under)
        layout.addStretch(1)
        return host

    def _build_detail(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(_RIGHT_MIN)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, S12, 0, 0)
        layout.setSpacing(S8)
        head = QHBoxLayout()
        head.setContentsMargins(S8, 0, S16, 0)
        head.setSpacing(S8)
        self.title_label = ElidedLabel("")
        self.title_label.setObjectName("dialogHeadline")
        i18n.skip(self.title_label)
        head.addWidget(self.title_label, 1)
        self.delete_button = QPushButton("刪除")
        self.delete_button.setProperty("ctl", "sm")
        self.delete_button.clicked.connect(lambda: self._delete_current())
        head.addWidget(self.delete_button)
        self.adjust_button = IconTextButton("chevron-down", "調整寫法", checkable=True)
        self.adjust_button.setObjectName("barToggle")
        self.adjust_button.toggled.connect(self._show_blocks)
        head.addWidget(self.adjust_button)
        layout.addLayout(head)

        self._scroll = FitScroll(least=ROW_2)
        body = QVBoxLayout(self._scroll.content)
        body.setContentsMargins(S8, 0, S4, 0)
        body.setSpacing(S8)
        self.summary_label = QLabel("")
        self.summary_label.setObjectName("fileLabel")
        self.summary_label.setWordWrap(True)
        i18n.skip(self.summary_label)
        body.addWidget(self.summary_label)
        self.name_input = QLineEdit()
        self.name_input.setAccessibleName("名稱")
        self.name_input.textEdited.connect(self._on_name_edited)
        self._name_row = self._field("名稱", self.name_input)
        body.addWidget(self._name_row)
        self._blocks_host = self._build_blocks()
        body.addWidget(self._blocks_host)
        self._written_host = self._build_written_editor()
        body.addWidget(self._written_host)
        layout.addWidget(self._scroll)

        found = QHBoxLayout()
        found.setContentsMargins(S8, S4, S16, 0)
        found.setSpacing(S12)
        self.count_label = QLabel("")
        self.count_label.setObjectName("smallTitle")
        self.pending_label = QLabel("")
        self.pending_label.setObjectName("fileLabel")
        found.addWidget(self.count_label)
        found.addWidget(self.pending_label)
        found.addStretch(1)
        layout.addLayout(found)
        self.empty_label = QLabel("")
        self.empty_label.setObjectName("stateText")
        self.empty_label.setContentsMargins(S8, S4, S16, 0)
        layout.addWidget(self.empty_label)
        self.lines_table = PreviewTable(2, "本文符合的行", "inline")
        header = self.lines_table.horizontalHeader()
        header.hide()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.lines_table.setColumnWidth(1, _NOTE_W)
        self.lines_table.setMinimumHeight(ROW)
        self.lines_table.click_again_closes = True
        self.lines_table.itemSelectionChanged.connect(self._on_line_selected)
        # 選到一行：本文跳過去，這裡也列出前後文（視窗可能蓋住本文的那一行）
        self.lines_preview = ContextPreview()
        self.lines_preview.setObjectName("paperPreview")
        self.lines_preview.setAccessibleName("前後文")
        self.lines_box = PreviewSplitter(self.lines_table, self.lines_preview)
        layout.addWidget(self.lines_box, 1)
        layout.addStretch(0)
        self._show_blocks(False)
        return host

    @staticmethod
    def _field(name: str, control: QWidget, top: bool = False) -> QWidget:
        """一列：名稱＋控制項。top：控制項會換行，名稱對齊第一列。"""
        host = QWidget()
        row = QGridLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(S8)
        row.setColumnMinimumWidth(0, _LABEL_W)
        row.setColumnStretch(1, 1)
        label = QLabel(name)
        label.setBuddy(control)
        if top:
            label.setFixedHeight(CTL_SM)
        row.addWidget(label, 0, 0, Qt.AlignmentFlag.AlignTop if top else Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(control, 0, 1)
        return host

    def _build_blocks(self) -> QWidget:
        """積木：一欄一列，選項可以複選，至少留一個。"""
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        self.chips: dict = {}
        self._chip_rows: dict = {}
        for column in COLUMNS:
            box, flow = flow_container(h_spacing=S4, v_spacing=S4)
            box.setAccessibleName(_COLUMN_NAMES[column])
            self.chips[column] = {}
            for option in options(column, self.level):
                chip = QPushButton(option)
                chip.setObjectName("blockChip")
                chip.setCheckable(True)
                chip.clicked.connect(lambda _checked=False, column=column, option=option: self._on_chip(column, option))
                self.chips[column][option] = chip
                flow.addWidget(chip)
            self._chip_rows[column] = self._field(_COLUMN_NAMES[column], box, top=True)
            layout.addWidget(self._chip_rows[column])
        return host

    def _build_written_editor(self) -> QWidget:
        """自己寫的規則：從範例產生、規則、常用片段（點了插入到游標位置）、片段說明或哪裡寫錯。"""
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        self.written_sample = SearchInput("貼上一行章節標題")
        self.written_sample.returnPressed.connect(self._written_from_sample)
        generate = QPushButton("產生")
        generate.setProperty("ctl", "xs")
        generate.clicked.connect(lambda: self._written_from_sample())
        self.written_sample.add_button(generate)
        layout.addWidget(self._field("範例", self.written_sample))
        self.pattern_input = QLineEdit()
        self.pattern_input.setAccessibleName("規則")
        self.pattern_input.textEdited.connect(self._on_pattern_edited)
        layout.addWidget(self._field("規則", self.pattern_input))
        box, flow = flow_container(h_spacing=S4, v_spacing=S4)
        self.snippet_chips = []
        for name, text, hint in _SNIPPETS:
            chip = QPushButton(f"＋ {name}")
            chip.setObjectName("tagChip")
            chip.clicked.connect(lambda _checked=False, text=text, hint=hint, name=name:
                                 self._insert_snippet(name, text, hint))
            self.snippet_chips.append(chip)
            flow.addWidget(chip)
        layout.addWidget(self._field("插入", box, top=True))
        self.written_message = QLabel("")
        self.written_message.setObjectName("fileLabel")
        self.written_message.setWordWrap(True)
        layout.addWidget(self.written_message)
        return host

    # ------------------------------------------------------------------ 寫法清單

    def entries(self) -> list:
        """清單上的每一項：內建（None）、積木組合、這一層的自己寫的規則。"""
        written = [rule for rule in self._dialog._plain if rule.get("level", CHAPTER) == self.level]
        return [None] + self._dialog.combos[self.level] + written

    def current_rule(self):
        row = self.combo_list.currentRow()
        entries = self.entries()
        return entries[row] if 0 <= row < len(entries) else None

    def blocks(self, rule=None) -> dict:
        if rule is None:
            return _builtin_blocks(self.level, [unit for unit in BUILTIN_UNITS[self.level] if unit not in self._dialog.disabled])
        return rule["blocks"]

    def shown_name(self, rule, last: dict | None = None) -> str:
        """清單和標題寫的字：自己取的名稱，沒有取就寫一行範例。"""
        if rule is None:
            blocks = self.blocks()
            return example_line(blocks if blocks["unit"] else _builtin_blocks(self.level, BUILTIN_UNITS[self.level]), last)
        if is_written_rule(rule) or rule.get("named"):
            return rule["name"]
        return example_line(rule["blocks"], last)

    def rebuild_list(self, select: int = 0):
        self._updating = True
        self.combo_list.clear()
        for index, _rule in enumerate(self.entries()):
            item = QListWidgetItem()
            row = _RuleRow()
            row.toggle.clicked.connect(lambda checked, index=index: self._on_entry_toggled(index, checked))
            item.setSizeHint(QSize(0, ROW_2))
            self.combo_list.addItem(item)
            self.combo_list.setItemWidget(item, row)
        self.combo_list.updateGeometry()
        self._updating = False
        self.combo_list.setCurrentRow(max(0, min(select, self.combo_list.count() - 1)))
        self._on_row_changed()

    def _rebuild_selecting(self, rule):
        """清單順序是內建＋積木組合＋自己寫的規則：新組合不在最後一列，要照物件找它在哪。"""
        self.rebuild_list(next(i for i, entry in enumerate(self.entries()) if entry is rule))
        self.combo_list.scrollToItem(self.combo_list.currentItem())

    def select_rule(self, rule, message: str = ""):
        """選到這一條，message 寫在「貼上未辨識的標題」下面。"""
        self._rebuild_selecting(rule)
        self.say(message)

    def say(self, message: str):
        i18n.set_text(self.sample_message, message)
        self.sample_message.setVisible(bool(message))

    def _entry_enabled(self, rule) -> bool:
        if rule is None:
            return any(unit not in self._dialog.disabled for unit in BUILTIN_UNITS[self.level])
        return bool(rule.get("enabled", True))

    def count_key(self, rule) -> tuple:
        """這一種寫法、照目前的共用設定，算出來的行數記在哪個代號下。"""
        if rule is None:
            return "builtin", self.level, tuple(self.blocks()["unit"])
        return (rule["pattern"],) if is_written_rule(rule) else (rule["pattern"], self._dialog.check_key())

    def matches(self, rule) -> list | None:
        """本文符合的行；還沒算好是 None。寫錯的規則一行都不算。"""
        if rule is None:
            if self._dialog.heading_rows is None:
                return None
            units = set(self.blocks()["unit"])
            return [(row, clean, known) for row, known, clean in self._dialog.heading_rows if heading_word(clean) in units]
        if is_written_rule(rule) and pattern_problem(rule["pattern"]):
            return []
        return self._dialog.counts.rows(self.count_key(rule))

    def count_jobs(self) -> list:
        """要在空檔算的：選到的那一種先算。"""
        current = self.current_rule()
        rules = [rule for rule in self.entries()
                 if rule is not None and not (is_written_rule(rule) and pattern_problem(rule["pattern"]))]
        rules.sort(key=lambda rule: rule is not current)
        # 自己寫的規則不受標題長度、章名結尾限制（那只擋自動辨識）
        return [(self.count_key(rule), rule, None if is_written_rule(rule) else self._dialog.title_check()) for rule in rules]

    def refresh_rows(self):
        """每一列的名稱、行數、開關。"""
        current = self.combo_list.currentRow()
        for index, rule in enumerate(self.entries()):
            row = self.combo_list.itemWidget(self.combo_list.item(index)) if index < self.combo_list.count() else None
            if row is None:
                continue
            name = self.shown_name(rule)
            kind = "內建" if rule is None else "自己寫的規則" if is_written_rule(rule) else f"{confidence(rule['blocks'])}信心"
            found = self.matches(rule)
            info = i18n.T(f"{kind}，{'…' if found is None else format(len(found), ',')} 行")
            row.name_label.setText(name)
            restyle(row.name_label, marked=index == current)
            row.info_label.setText(info)
            self.combo_list.item(index).setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}，{info}")
            row.toggle.setAccessibleName(i18n.T("辨識這種寫法"))
            row.toggle.blockSignals(True)
            row.toggle.setChecked(self._entry_enabled(rule))
            row.toggle.blockSignals(False)

    def _on_entry_toggled(self, index: int, checked: bool):
        rule = self.entries()[index]
        if rule is None:
            units = set(BUILTIN_UNITS[self.level])
            if checked:
                self._dialog.disabled -= units
            else:
                self._dialog.disabled |= units
        else:
            rule["enabled"] = checked
        self._dialog.forgive()
        self.show_current()

    def _on_row_changed(self, *_args):
        """換了一種寫法：收起調整的地方、範例回到最常見的寫法。"""
        if self._updating:
            return
        self._last = {}
        self.written_sample.clear()
        self.adjust_button.setChecked(False)
        self.show_current()

    # ------------------------------------------------------------------ 新增、刪除

    def _add_rule(self, blocks: dict) -> dict:
        """新增一種組合；已經有一樣的就選到它。"""
        rule = block_rule(blocks, self.level)
        same = next((each for each in self._dialog.combos[self.level] if each["pattern"] == rule["pattern"]), None)
        if same is None:
            self._dialog.combos[self.level].append(rule)
        else:
            rule = same
        self._rebuild_selecting(rule)
        return rule

    def _add_blank(self):
        self._add_rule({"frame": ["無"], "prefix": ["無"], "number": ["123"], "unit": ["無"], "sep": ["空格"], "title": "要有"})
        self.say("")
        self.adjust_button.setChecked(True)
        self.name_input.setFocus()

    def _add_template(self, key: str):
        _level, blocks = template(key)
        self._add_rule(blocks)
        self.say("")

    def recognizes(self, rule, sample: str) -> bool:
        """這一種寫法認得這一行（不管有沒有打開）。"""
        if rule is None:
            return heading_word(sample) in BUILTIN_UNITS[self.level]
        return match_user_chapter_rule(sample, [dict(rule, enabled=True)]) is not None

    def _add_from_sample(self):
        """貼一行標題：認得出來的就選到那一種；認不出來的建一種寫法，一定比對得到這一行。
        是另一層的寫法就加到那一頁；積木組不出來就建成自己寫的規則。"""
        sample = strip_persistent_title_marker(self.sample_input.text().strip())[0]
        if not sample:
            self.say("先貼上一行標題")
            return
        word = heading_word(sample)
        if word in SPECIAL_LEVELS:
            self.say(f"「{word}」在「特殊標題」")
            return
        other = self._dialog.pages[VOLUME if self.level == CHAPTER else CHAPTER]
        for page in (self, other):
            known = next((rule for rule in page.entries() if page.recognizes(rule, sample)), _MISSING)
            if known is not _MISSING:
                on = page._entry_enabled(known) and (known is not None or word not in self._dialog.disabled)
                self._go_to(page, known, "已經認得出來" if on else "目前關閉")
                return
        styles = {page: _style_of(sample, page.level) for page in (self, other)}
        page = max((self, other), key=lambda each: styles[each][1])           # 一樣像的加在這一頁
        blocks = styles[page][0]
        if blocks is None:
            self._add_written_for(sample)
            return
        self.sample_input.clear()
        rule = block_rule(blocks, page.level)
        self._dialog.combos[page.level].append(rule)
        fits = match_user_chapter_rule(sample, [rule], self._dialog.title_check()) is not None
        self._go_to(page, rule, "已新增" if fits else "已新增；這一行太長，或結尾的標點沒有打開，見「共用設定」")

    def _go_to(self, page, rule, state: str):
        """選到某一頁的這一種寫法、說明是新增的還是本來就有；不在這一頁時換過去。"""
        kind = "這種寫法"
        if page is not self:
            kind = "這是卷的寫法，" if page.level == VOLUME else "這是章的寫法，"
            self._dialog.show_page(page)
        page.select_rule(rule, kind + state)
        page.sample_input.setFocus()

    def _add_written_for(self, sample: str):
        rule = rule_from_sample(sample)
        if rule is not None and match_user_chapter_rule(sample, [rule]) is None:
            rule = literal_rule(sample)
        if rule is None:
            self.say("找不到編號，可以改用「特殊標題」")
            return
        self.sample_input.clear()
        self._add_written(dict(rule, name=sample[:20]))
        self.say("已建成自己寫的規則")
        self.sample_input.setFocus()

    def _add_written(self, rule=None):
        """新增一條自己寫的規則（從範例產生的，或空白的讓使用者自己寫），放在這一層的最後面。"""
        existing = {item["name"] for item in self._dialog._plain}
        number = len(self._dialog._plain) + 1
        while f"自訂規則 {number}" in existing:
            number += 1
        rule = dict(rule or {"pattern": ""}, level=self.level, enabled=True)
        rule["name"] = rule.get("name") or f"自訂規則 {number}"
        self._dialog._plain.append(rule)
        self._rebuild_selecting(rule)
        if not rule["pattern"]:
            self.say("")
            self.pattern_input.setFocus()

    def _delete_current(self):
        row = self.combo_list.currentRow()
        rule = self.current_rule()
        if row <= 0 or rule is None:
            return
        if is_written_rule(rule):
            self._dialog._plain = [item for item in self._dialog._plain if item is not rule]
        else:
            self._dialog.combos[self.level] = [item for item in self._dialog.combos[self.level] if item is not rule]
        self._dialog.forgive()
        self.say("")
        self.rebuild_list(row - 1)
        self.combo_list.setFocus()

    # ------------------------------------------------------------------ 調整

    def _show_blocks(self, shown: bool):
        self.adjust_button.set_icon_name("chevron-up" if shown else "chevron-down")
        self._fit_editor()

    def _fit_editor(self):
        """選到的是哪一種、有沒有展開調整的地方：右上那一塊要放哪幾樣。"""
        rule = self.current_rule()
        written, open_ = is_written_rule(rule), self.adjust_button.isChecked()
        self.adjust_button.setVisible(not written)
        self.delete_button.setVisible(rule is not None)
        self.summary_label.setVisible(not written and not open_)
        self._name_row.setVisible(written or (open_ and rule is not None))
        self._blocks_host.setVisible(not written and open_)
        self._written_host.setVisible(written)
        for column, row in self._chip_rows.items():
            row.setVisible(rule is not None or column == "unit")
        for option, chip in self.chips["unit"].items():
            chip.setVisible(rule is not None or option in BUILTIN_UNITS[self.level])

    def _on_name_edited(self, text: str):
        rule = self.current_rule()
        if rule is None:
            return
        name = text.strip()
        if is_written_rule(rule):
            rule["name"] = name or rule["name"]
        else:
            rule["name"] = name or auto_name(rule["blocks"])
            if name:
                rule["named"] = True
            else:
                rule.pop("named", None)
        self.title_label.setText(self.shown_name(rule, self._last))
        self.refresh_rows()

    def _on_chip(self, column: str, option: str):
        rule = self.current_rule()
        if rule is None:
            if column == "unit" and option in BUILTIN_UNITS[self.level]:
                self._dialog.disabled ^= {option}
                self._last[column] = option if option not in self._dialog.disabled else None
            self.show_current()
            return
        blocks = rule["blocks"]
        if column == "title":
            blocks["title"] = self._last[column] = option
        else:
            chosen = set(blocks[column])
            if option in chosen:
                if len(chosen) == 1:           # 每一欄至少要選一個
                    self.show_current()
                    return
                chosen.discard(option)
                self._last[column] = None
            else:
                chosen.add(option)
                self._last[column] = option
            blocks[column] = [item for item in options(column, self.level) if item in chosen]
        refreshed = block_rule(blocks, self.level, rule["name"] if rule.get("named") else "", rule.get("enabled", True))
        rule.clear()
        rule.update(refreshed)
        self.show_current()

    def _written_from_sample(self):
        rule = self.current_rule()
        sample = self.written_sample.text().strip()
        if not is_written_rule(rule) or not sample:
            return
        generated = rule_from_sample(sample)
        if generated is None:
            self._note_rule("這一行找不到章號", True)
            return
        self.pattern_input.setText(generated["pattern"])
        self._on_pattern_edited(generated["pattern"])

    def _insert_snippet(self, name: str, text: str, hint: str):
        if not is_written_rule(self.current_rule()):
            return
        self.pattern_input.insert(text)
        self.pattern_input.setFocus()
        self._on_pattern_edited(self.pattern_input.text())
        if not self.written_message.property("problem"):
            self._note_rule(f"{name}：{hint}", False)

    def _note_rule(self, text: str, problem: bool):
        i18n.set_text(self.written_message, text)
        self.written_message.setVisible(bool(text))
        restyle(self.written_message, problem=problem)

    def _on_pattern_edited(self, text: str):
        """打字就更新規則、重算本文有幾行符合。"""
        rule = self.current_rule()
        if not is_written_rule(rule):
            return
        rule["pattern"] = text.strip()
        self._dialog.forgive()
        self._check_pattern(rule)
        self._show_matches()
        self._dialog.recount()

    def _check_pattern(self, rule):
        problem = pattern_problem(rule["pattern"])
        if not problem and is_risky_pattern(rule["pattern"]):
            problem = "括號裡外都有 + 或 *，在長段落上可能很慢"
        self._note_rule(problem, bool(problem))

    # ------------------------------------------------------------------ 顯示選到的那一種

    def show_current(self):
        """右邊照選到的那一種重寫一遍，行數重算。"""
        if self._updating:
            return
        rule = self.current_rule()
        self.title_label.setText(self.shown_name(rule, self._last))
        self._fit_editor()
        if is_written_rule(rule):
            self.name_input.setText(rule["name"])
            self.name_input.setPlaceholderText("")
            if self.pattern_input.text().strip() != rule["pattern"]:
                self.pattern_input.setText(rule["pattern"])
            self._check_pattern(rule)
        else:
            blocks = self.blocks(rule)
            if rule is not None:
                self.name_input.setText(rule["name"] if rule.get("named") else "")
                self.name_input.setPlaceholderText(example_line(blocks, self._last))
            self.summary_label.setText(self._summary(rule, blocks))
            for column, chips in self.chips.items():
                for option, chip in chips.items():
                    chip.setChecked(option == blocks[column] if column == "title" else option in blocks[column])
        self._show_matches()
        self._dialog.recount()

    def _summary(self, rule, blocks: dict) -> str:
        """「單位 章、回、節」：選了什麼的一行摘要；自己取過名稱的，前面加範例。"""
        parts = [i18n.T("範例") + " " + example_line(blocks)] if rule is not None and rule.get("named") else []
        for column in COLUMNS if rule is not None else ("unit",):
            chosen = [blocks[column]] if column == "title" else [option for option in blocks[column] if option != "無"]
            if chosen and chosen != ["要有"]:
                parts.append(i18n.T(_COLUMN_NAMES[column]) + " " + "、".join(i18n.T(option) for option in chosen))
        return "　".join(parts) or i18n.T("單位都已關閉")

    # ------------------------------------------------------------------ 本文符合的行

    def follow_counts(self):
        """又算好一種：更新清單的行數；算好的是選到的那一種時，下面也換上去。"""
        self.refresh_rows()
        self._show_matches()

    def _show_matches(self):
        self.refresh_rows()
        rule = self.current_rule()
        rows = self.matches(rule)
        broken = is_written_rule(rule) and bool(pattern_problem(rule["pattern"]))
        count = "…" if rows is None else f"{len(rows):,}"
        i18n.set_text(self.count_label, f"本文符合 {count} 行")
        pending = sum(1 for _row, _clean, known in rows or () if not known)
        i18n.set_text(self.pending_label, f"其中 {pending:,} 行還不在目錄" if pending else "")
        note = "規則還不能用" if broken else "本文沒有這種寫法" if rows == [] else "計算中" if rows is None else ""
        i18n.set_text(self.empty_label, note)
        self.empty_label.setVisible(bool(note))
        self.lines_box.setVisible(not note)
        self.layout().activate()
        if rows is not None and rows != self._line_rows:
            self._line_rows = rows
            self._fill_lines()

    def _fill_lines(self):
        """還不在目錄的排前面。"""
        rows = sorted(self._line_rows, key=lambda item: (item[2], item[0]))
        more = len(rows) - _LINES_SHOWN
        table = self.lines_table
        small, quiet = row_font(table, FS_SM), QColor(active_tokens().sub)
        table.clearSelection()
        table.setRowCount(min(len(rows), _LINES_SHOWN) + (more > 0))
        for index, (row, clean, known) in enumerate(rows[:_LINES_SHOWN]):
            table.set_cell(index, 0, clean).setData(Qt.ItemDataRole.UserRole, row)
            note = table.set_cell(index, 1, "" if known else i18n.T("會加入目錄"))
            note.setFont(small)
            note.setForeground(quiet)
        if more > 0:
            for column, text in enumerate((i18n.T(f"另有 {more:,} 行"), "")):
                table.set_cell(_LINES_SHOWN, column, text).setFlags(Qt.ItemFlag.NoItemFlags)
        table.scrollToTop()

    def _on_line_selected(self):
        chosen = self.lines_table.selected_row()
        if chosen < 0:
            self.lines_preview.hide()
            return
        row = self.lines_table.item(chosen, 0).data(Qt.ItemDataRole.UserRole)
        self.lines_preview.show_rows(self._dialog._lines, row, row, "ink")
        self._dialog.candidateHighlighted.emit(row, row)


_MISSING = object()
