"""辨識章節的「章的寫法」「卷的寫法」：左邊列出全部的寫法，右邊是選到的那一種：怎麼調整、本文符合哪幾行。

看得到的開關就是全部，沒有藏在別處的第二層：
- 基本寫法＝自動辨識的「第N章」：一個單位一顆，直接開關（對到「關掉的字」）；
- 常用寫法＝core.title_blocks 的 TEMPLATES，全部列出來。沒有開過的只是列著，打開才存成規則；調整之後就變成自訂寫法；
- 自訂寫法＝選項組合，或自己寫的正則；同一條可以在右邊切換。"""

import re
from collections import Counter

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from core import safe_regex
from core.chapter_parse import SPECIAL_LEVELS, heading_word
from core.title_blocks import (
    COLUMNS, TEMPLATES, auto_name, block_rule, blocks_from_sample, compile_blocks, confidence, options,
)
from core.title_markers import strip_persistent_title_marker
from core.user_rules import is_risky_pattern, literal_rule, match_user_chapter_rule, rule_from_sample

from . import i18n
from .finding_list import BandBar, row_font
from .preview_table import PreviewTable
from .theme import CTL_SM, FS_SM, LINE, ROW, S4, S8, S12, S16, SWITCH_W, active_tokens
from .widgets import ContextPreview, ElidedLabel, IconTextButton, SearchInput, Segmented, ToggleSwitch, flow_container, restyle
from .window_frame import FitScroll, PreviewSplitter

CHAPTER, VOLUME = 2, 1
_COLUMN_NAMES = {"frame": "外框", "prefix": "前綴", "number": "數字", "unit": "單位", "sep": "分隔", "title": "章名"}
# 基本寫法＝自動辨識的「第N章」：前綴、數字…都固定，只有單位可以開關（對到「關掉的字」）
BUILTIN_UNITS = {CHAPTER: ("章", "回", "節", "折", "幕"), VOLUME: ("卷", "部", "篇", "集", "季")}
_NUMBER_SAMPLES = {"一二三": "十二", "123": "12", "全形１２": "１２", "壹貳參": "拾貳"}
_SEP_SHOWN = {"無": "", "空格": " ", ".": ". ", "-": " - "}
_LINES_SHOWN = 300
_LEFT_W, _RIGHT_MIN = 308, 300
_LABEL_W = 76                 # 「名稱」「外框」這一欄的寬
_NOTE_W = 96                  # 「會加入目錄」
_SAID_CHARS = 12              # 說明和自動取的名稱裡，貼上的標題最多寫幾個字
_BLOCKS, _WRITTEN = "blocks", "written"          # 自訂寫法怎麼填：選項、正則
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


class _Section(QWidget):
    """分段的標題：樣子跟檢查清單的分類標題一樣，底由清單畫（貼齊兩側，包括捲軸後面）。"""

    def __init__(self, name: str, button: QPushButton | None = None):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(S8, 0, S4, 0)
        label = QLabel(name)
        label.setObjectName("columnTitle")
        layout.addWidget(label, 1)
        if button is not None:
            layout.addWidget(button)


class _RuleList(QListWidget):
    """全部的寫法。分段標題不能選，方向鍵會跳過；空白鍵開關選到的那一種。每一列左邊的 8 在樣式表。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("comboList")
        self.setAccessibleName("寫法")
        self.setVerticalScrollBar(BandBar(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.touched = False               # 使用者捲過、點過：不再自動換順序

    def minimumSizeHint(self):
        return QSize(0, 2 * ROW)

    def add(self, widget: QWidget, height: int, flags=Qt.ItemFlag.NoItemFlags) -> QListWidgetItem:
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, height))
        item.setFlags(flags)
        self.addItem(item)
        self.setItemWidget(item, widget)
        return item

    # BandBar 要的：標題在哪裡、怎麼畫
    def header_tops(self) -> list:
        return [(row, self.visualItemRect(self.item(row)).top()) for row in range(self.count())
                if isinstance(self.itemWidget(self.item(row)), _Section)]

    def paint_band(self, painter, _row: int, top: int):
        tokens = active_tokens()
        painter.fillRect(0, top, self.width(), ROW, QColor(tokens.band(False)))
        painter.fillRect(0, top, self.width(), LINE, QColor(tokens.line))

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        for row, top in self.header_tops():
            self.paint_band(painter, row, top)
        painter.end()
        super().paintEvent(event)

    def keyPressEvent(self, event):
        self.touched = True
        if event.key() == Qt.Key.Key_Space and self.currentItem() is not None:
            self.itemWidget(self.currentItem()).press()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self.touched = True
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        self.touched = True
        super().wheelEvent(event)


class _UnitRow(QWidget):
    """基本寫法：一個單位一顆，寫本文有幾行；按了就開關。"""

    def __init__(self, units, toggle):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(S8, S4, S4, S4)
        box, self._flow = flow_container(h_spacing=S4, v_spacing=S4)
        self.chips = {}
        for unit in units:
            chip = self.chips[unit] = QPushButton()
            chip.setObjectName("blockChip")
            chip.setCheckable(True)
            chip.clicked.connect(lambda _checked=False, unit=unit: toggle(unit))
            self._flow.addWidget(chip)
        layout.addWidget(box)

    def height_for(self, width: int) -> int:
        """這麼寬時多高；照現在的字直接算，不等版面更新（清單馬上要捲到某一條）。"""
        margins = self.layout().contentsMargins()
        return self._flow.heightForWidth(width - margins.left() - margins.right()) + margins.top() + margins.bottom()

    def press(self):
        """空白鍵：到第一顆，用 Tab 走到要的那一顆。"""
        next(iter(self.chips.values())).setFocus(Qt.FocusReason.TabFocusReason)

    def show_units(self, counts: dict, on):
        for unit, chip in self.chips.items():
            count = counts.get(unit, 0)
            chip.ensurePolished()              # 還沒套樣式時量到的寬度不對，會少算一行
            i18n.set_text(chip, f"第N{unit}　{count:,} 行" if count else f"第N{unit}")
            chip.setChecked(unit in on)


class _RuleRow(QWidget):
    """清單的一列：範例（或自己取的名稱）、信心、幾行、開關。"""

    def __init__(self, switch):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(S8, 0, S4, 0)
        layout.setSpacing(S8)
        self.name_label = ElidedLabel("")
        self.kind_label = QLabel("")
        self.count_label = QLabel("")
        for label in (self.name_label, self.kind_label, self.count_label):
            i18n.skip(label)
        for label in (self.kind_label, self.count_label):
            label.setObjectName("fileLabel")
        layout.addWidget(self.name_label, 1)
        layout.addWidget(self.kind_label)
        layout.addWidget(self.count_label)
        self.toggle = ToggleSwitch("", fill=False)
        self.toggle.setFixedWidth(SWITCH_W)
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # 用鍵盤時在清單上按空白鍵
        self.toggle.clicked.connect(switch)
        layout.addWidget(self.toggle)

    def press(self):
        self.toggle.click()


class LevelPage(QWidget):
    """章或卷的一頁。dialog 記著所有規則（combos、_plain、disabled），這裡直接改。"""

    def __init__(self, dialog, level: int):
        super().__init__()
        self._dialog = dialog
        self.level = level
        self._last: dict = {}             # 每一欄最後點的選項：標題的範例照這個顯示
        self._updating = False
        self._line_rows = [], True        # 列著的行、這種寫法開著沒有
        # 還沒打開過的常用寫法：只是列著，打開時才複製一份放進 dialog.combos
        self._spares = [block_rule(blocks, level, enabled=False) for _key, own, blocks in TEMPLATES if own == level]
        self._sorted = False              # 本文有的已經排到前面
        self._custom: list = []           # 正在調整、新增的：就算剛好跟常用寫法一樣，也留在自訂寫法
        self._forms: dict = {}            # 自訂寫法切換選項與正則時，另一邊原本的樣子：id(規則) → dict
        self._undo = None                 # 貼一行標題之前的樣子
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_list())
        layout.addWidget(self._build_detail(), 1)

    # ------------------------------------------------------------------ 版面

    def _build_list(self) -> QWidget:
        host = QFrame()
        host.setObjectName("ruleColumn")
        host.setFixedWidth(_LEFT_W)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, S12, 0, 0)
        layout.setSpacing(S8)
        entry = QVBoxLayout()
        entry.setContentsMargins(S16, 0, S16, 0)
        entry.setSpacing(S4)
        self.sample_input = SearchInput("貼上一行標題")
        self.sample_input.returnPressed.connect(self._add_from_sample)
        self.sample_button = QPushButton("加入")
        self.sample_button.setProperty("ctl", "xs")
        self.sample_button.clicked.connect(lambda: self._add_from_sample())
        self.sample_input.add_button(self.sample_button)
        entry.addWidget(self.sample_input)
        self._said = QWidget()
        said = QHBoxLayout(self._said)
        said.setContentsMargins(0, 0, 0, 0)
        said.setSpacing(S8)
        self.sample_message = QLabel("")
        self.sample_message.setObjectName("fileLabel")
        self.sample_message.setWordWrap(True)
        said.addWidget(self.sample_message, 1)
        self.undo_button = QPushButton("復原")
        self.undo_button.setProperty("ctl", "xs")
        self.undo_button.clicked.connect(lambda: self._undo_sample())
        said.addWidget(self.undo_button, 0, Qt.AlignmentFlag.AlignTop)
        self._said.hide()
        entry.addWidget(self._said)
        layout.addLayout(entry)
        self.combo_list = _RuleList()
        self.combo_list.currentRowChanged.connect(self._on_row_changed)
        layout.addWidget(self.combo_list, 1)
        return host

    def _build_detail(self) -> QWidget:
        host = QWidget()
        host.setMinimumWidth(_RIGHT_MIN)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(S8, S12, 0, 0)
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

        # 自訂寫法：同一條可以用選項，也可以改用正則
        self.mode = Segmented([(_BLOCKS, "選項"), (_WRITTEN, "正則")])
        self.mode.setAccessibleName("填寫方式")
        self.mode.changed.connect(self._change_mode)
        self._mode_row = QWidget()
        mode_row = QHBoxLayout(self._mode_row)
        mode_row.setContentsMargins(S8, 0, S16, 0)
        mode_row.addWidget(self.mode)
        mode_row.addStretch(1)
        layout.addWidget(self._mode_row)

        self._scroll = FitScroll(least=2 * ROW)
        body = QVBoxLayout(self._scroll.content)
        body.setContentsMargins(S8, 0, S4, 0)
        body.setSpacing(S8)
        self.name_input = QLineEdit()
        self.name_input.setAccessibleName("名稱")
        self.name_input.textEdited.connect(self._on_name_edited)
        self._name_row = self._field("名稱", self.name_input)
        body.addWidget(self._name_row)
        self._blocks_host = self._build_blocks()
        body.addWidget(self._blocks_host)
        self._copy_note = QLabel("調整後存成自訂寫法")
        self._copy_note.setObjectName("fileLabel")
        body.addWidget(self._copy_note)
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

    # ------------------------------------------------------------------ 有哪些寫法

    def common(self) -> list:
        """常用寫法，一種一項：打開過的是 dialog.combos 裡的那一條，沒有的是列著用的。"""
        known = {rule["pattern"]: rule for rule in reversed(self._dialog.combos[self.level]) if not self._is_in(rule, self._custom)}
        return [known.get(spare["pattern"], spare) for spare in self._spares]

    def own(self) -> list:
        """自訂寫法：選項組合，然後是自己寫的規則。"""
        common = self.common()
        return ([rule for rule in self._dialog.combos[self.level] if not self._is_in(rule, common)]
                + [rule for rule in self._dialog._plain if rule.get("level", CHAPTER) == self.level])

    def entries(self) -> list:
        """清單上的每一種寫法：基本寫法（None）、常用寫法、自訂寫法。"""
        return [None] + self.common() + self.own()

    @staticmethod
    def _is_in(rule, rules) -> bool:
        return any(rule is each for each in rules)

    def current_rule(self):
        """右邊寫的是哪一種；None＝基本寫法。"""
        item = self.combo_list.currentItem()
        return self._rules.get(self.combo_list.row(item)) if item is not None else None

    def row_of(self, rule) -> int:
        """這一種寫法在清單的第幾列。"""
        return next(row for row, each in self._rules.items() if each is rule)

    def _units_on(self) -> list:
        return [unit for unit in BUILTIN_UNITS[self.level] if unit not in self._dialog.disabled]

    def shown_name(self, rule, last: dict | None = None) -> str:
        """清單和標題寫的字：自己取的名稱，沒有取就寫一行範例；基本寫法列出打開的單位。"""
        if rule is None:
            return "、".join(f"第N{i18n.T(unit)}" for unit in self._units_on()) or i18n.T("基本寫法都已關閉")
        if is_written_rule(rule) or rule.get("named"):
            return rule["name"]
        return example_line(rule["blocks"], last)

    def rebuild_list(self, select=None):
        """清單重排；select：選到哪一種（None＝基本寫法）。捲到的位置不變。"""
        place = self.combo_list.verticalScrollBar().value()
        self._updating = True
        self.combo_list.clear()
        self._rules: dict = {}                 # 第幾列 → 哪一種寫法
        self.new_button = QPushButton("新增")
        self.new_button.setProperty("ctl", "xs")
        self.new_button.setAccessibleName("新增自訂寫法")
        self.new_button.clicked.connect(lambda: self._add_blank())
        self._units = _UnitRow(BUILTIN_UNITS[self.level], self._toggle_unit)
        own = self.own()
        self._add_section(_Section("基本寫法"))
        self._add_entry(None, self._units, self._units.sizeHint().height())
        self._add_section(_Section("常用寫法"))
        for rule in self.common():
            self._add_entry(rule, _RuleRow(lambda checked, rule=rule: self._switch(rule, checked)), ROW)
        self._add_section(_Section("自訂寫法", self.new_button))
        for rule in own:
            self._add_entry(rule, _RuleRow(lambda checked, rule=rule: self._switch(rule, checked)), ROW)
        if not own:
            empty = QLabel("沒有自訂寫法")
            empty.setObjectName("fileLabel")
            empty.setContentsMargins(S8, 0, 0, 0)
            self.combo_list.add(empty, ROW)
        i18n.retranslate(self.combo_list)
        self.combo_list.doItemsLayout()          # 馬上排好，捲到的位置才放得回去
        self._updating = False
        self.combo_list.setCurrentRow(self.row_of(select))
        self.combo_list.verticalScrollBar().setValue(place)
        self._on_row_changed()

    def _add_section(self, section: QWidget):
        """標題的上下各留 4，跟檢查清單一樣。"""
        if self.combo_list.count():
            self._add_gap()
        self.combo_list.add(section, ROW)
        self._add_gap()

    def _add_gap(self):
        self.combo_list.add(QWidget(), S4)

    def _add_entry(self, rule, widget: QWidget, height: int):
        # 基本寫法沒有選取的底色：反白的話，關著的單位會比開著的還明顯
        flags = Qt.ItemFlag.ItemIsEnabled if rule is None else Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        item = self.combo_list.add(widget, height, flags)
        self._rules[self.combo_list.row(item)] = rule

    def _rebuild_selecting(self, rule):
        self.rebuild_list(rule)
        self.combo_list.doItemsLayout()          # 寫上行數之後基本寫法那一列可能變高
        self.combo_list.scrollToItem(self.combo_list.currentItem())

    def select_rule(self, rule, message: str = ""):
        """選到這一條，message 寫在「貼上一行標題」下面。"""
        self._rebuild_selecting(rule)
        self.say(message)

    def say(self, message: str, *, good: bool = False, problem: bool = False, undo=None):
        """「貼上一行標題」下面那一行。undo：按「復原」要退回的樣子（dialog.snapshot()）。"""
        i18n.set_text(self.sample_message, message)
        restyle(self.sample_message, good=good, problem=problem)
        self._undo = undo
        self.undo_button.setVisible(undo is not None)
        self._said.setVisible(bool(message))

    def _entry_enabled(self, rule) -> bool:
        return bool(self._units_on()) if rule is None else bool(rule.get("enabled", True))

    def count_key(self, rule) -> tuple:
        """這一種寫法、照目前的共用設定，算出來的行數記在哪個代號下。"""
        if rule is None:
            return "builtin", self.level, tuple(self._units_on())
        return (rule["pattern"],) if is_written_rule(rule) else (rule["pattern"], self._dialog.check_key())

    def matches(self, rule) -> list | None:
        """本文符合的行；還沒算好是 None。寫錯的規則一行都不算。"""
        if rule is None:
            if self._dialog.heading_rows is None:
                return None
            units = set(self._units_on())
            return [(row, clean, known) for row, known, clean, word in self._dialog.heading_rows if word in units]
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
        current = self.current_rule()
        for index, rule in self._rules.items():
            row, item = self.combo_list.itemWidget(self.combo_list.item(index)), self.combo_list.item(index)
            if rule is None:
                counts = Counter(word for _row, _known, _clean, word in self._dialog.heading_rows or ())
                row.show_units(counts, self._units_on())
                item.setData(Qt.ItemDataRole.AccessibleTextRole, i18n.T("基本寫法，") + self.shown_name(None))
                item.setSizeHint(QSize(0, row.height_for(self.combo_list.viewport().width() - S8)))
                continue
            name, found = self.shown_name(rule), self.matches(rule)
            grade = "" if is_written_rule(rule) else confidence(rule["blocks"])
            kind = "正則" if not grade else "" if grade == "高" else f"{grade}信心"        # 高信心的不寫，要留意的才寫
            count = i18n.T(f"{'…' if found is None else format(len(found), ',')} 行")
            row.name_label.setText(name)
            restyle(row.name_label, marked=rule is current)
            row.kind_label.setText(i18n.T(kind))
            row.kind_label.setVisible(bool(kind))
            row.count_label.setText(count)
            restyle(row.count_label, found=bool(found))
            on = self._entry_enabled(rule)
            state = i18n.T("已開啟" if on else "已關閉")
            item.setData(Qt.ItemDataRole.AccessibleTextRole, "，".join(text for text in (name, i18n.T(kind), count, state) if text))
            row.toggle.setAccessibleName(i18n.T("辨識這種寫法"))
            row.toggle.blockSignals(True)
            row.toggle.setChecked(on)
            row.toggle.blockSignals(False)

    def _sort_common(self):
        """第一次全部算好：本文有的常用寫法排到前面。使用者已經在看清單就不動。"""
        if self._sorted:
            return
        found = {rule["pattern"]: self.matches(rule) for rule in self._spares}
        if None in found.values():
            return
        self._sorted = True
        if self.combo_list.touched or not any(found.values()):
            return
        self._spares.sort(key=lambda rule: not found[rule["pattern"]])
        self.rebuild_list(self.current_rule())

    def _toggle_unit(self, unit: str):
        self._dialog.disabled ^= {unit}
        self._changed(None)

    def _switch(self, rule, checked: bool):
        if self._is_in(rule, self._spares):              # 常用寫法第一次打開
            rule = dict(rule, blocks={column: list(value) if isinstance(value, list) else value for column, value in rule["blocks"].items()})
            self._dialog.combos[self.level].append(rule)
        rule["enabled"] = checked
        self._changed(rule)

    def _changed(self, rule):
        """開關過：選到那一種，上一次貼上的說明和復原收起來。"""
        self._dialog.forgive()
        self.say("")
        self.rebuild_list(rule)

    def _on_row_changed(self, *_args):
        """換了一種寫法：收起調整的地方、範例回到最常見的寫法。"""
        if self._updating:
            return
        self._last = {}
        self.written_sample.clear()
        self.adjust_button.setChecked(False)
        self.show_current()

    # ------------------------------------------------------------------ 新增、刪除

    def _add_blank(self):
        """新增一條自訂寫法：從最簡單的組合開始。"""
        rule = block_rule({"frame": ["無"], "prefix": ["無"], "number": ["123"], "unit": ["無"], "sep": ["空格"], "title": "要有"}, self.level)
        self._dialog.combos[self.level].append(rule)
        self._custom.append(rule)
        self.say("")
        self._rebuild_selecting(rule)
        self.name_input.setFocus()

    def recognizes(self, rule, sample: str) -> bool:
        """這一種寫法認得這一行（不管有沒有打開）。"""
        if rule is None:
            return heading_word(sample) in BUILTIN_UNITS[self.level]
        return match_user_chapter_rule(sample, [dict(rule, enabled=True)]) is not None

    def _recognizing(self, sample: str, on: bool):
        """認得這一行的第一種寫法（on：打開的，不然是關著的）；沒有是 _MISSING。"""
        for rule in self.entries():
            if self.recognizes(rule, sample):
                enabled = heading_word(sample) not in self._dialog.disabled if rule is None else self._entry_enabled(rule)
                if enabled == on:
                    return rule
        return _MISSING

    def _add_from_sample(self):
        """貼一行標題＝要辨識這種寫法：關著的直接打開，都認不出來的建一條，一定比對得到這一行。
        是另一層的寫法就加到那一頁；選項組不出來就建成正則。"""
        sample = strip_persistent_title_marker(self.sample_input.text().strip())[0]
        if not sample:
            self.say("先貼上一行標題", problem=True)
            return
        word = heading_word(sample)
        if word in SPECIAL_LEVELS:
            self.say(f"「{word}」在「特殊標題」", problem=True)
            return
        pages = self, self._dialog.pages[VOLUME if self.level == CHAPTER else CHAPTER]
        for page in pages:
            rule = page._recognizing(sample, True)
            if rule is not _MISSING:
                self._go_to(page, rule, f"「{sample[:_SAID_CHARS]}」已可辨識")
                return
        before = self._dialog.snapshot()
        page = next((page for page in pages if word in BUILTIN_UNITS[page.level]), None)
        if page is not None:
            self._dialog.disabled.discard(word)
            self._go_to(page, None, page._opened(f"第N{word}", None, word), before)
            return
        styles = {page: _style_of(sample, page.level) for page in pages}
        page = max(pages, key=lambda each: styles[each][1])                    # 一樣像的加在這一頁
        rule = page._recognizing(sample, False)
        if rule is _MISSING and styles[page][0] is None:
            page = pages[1]
            rule = page._recognizing(sample, False)
        if rule is not _MISSING:
            page._switch(rule, True)
            rule = page.current_rule()
        elif styles[pages[0]][0] is None and styles[pages[1]][0] is None:
            self._add_written_for(sample, before)
            return
        else:
            page = max(pages, key=lambda each: styles[each][1])
            rule = block_rule(styles[page][0], page.level)
            self._dialog.combos[page.level].append(rule)
        fits = match_user_chapter_rule(sample, [rule], self._dialog.title_check()) is not None
        self._go_to(page, rule, page._opened(page.shown_name(rule), rule) if fits
                    else "已開啟；這一行太長，或結尾的標點沒有開啟，見「共用設定」", before)

    def _opened(self, name: str, rule, word: str = "") -> str:
        """「已開啟「第N篇」，本文 3 行」；行數還沒算好就不寫。"""
        rows = self.matches(rule)
        if rule is None:
            rows = rows and [row for row in rows if heading_word(row[1]) == word]
        return f"已開啟「{name}」" + (f"，本文 {len(rows):,} 行" if rows is not None else "")

    def _go_to(self, page, rule, state: str, undo=None):
        """選到某一頁的這一種寫法、說明做了什麼；不在這一頁時換過去。"""
        self.sample_input.clear()
        if page is not self:
            state = ("這是卷的寫法，" if page.level == VOLUME else "這是章的寫法，") + state
            self.say("")
            self._dialog.show_page(page)
        page._rebuild_selecting(rule)
        page.say(state, good=True, undo=undo and (undo, self))
        page.sample_input.setFocus()

    def _undo_sample(self):
        """退回貼上之前的樣子，回到貼的那一頁。"""
        if self._undo is None:
            return
        before, page = self._undo
        self._dialog.restore(before)
        for each in (self, page):
            each.say("")
            each.rebuild_list()
        self._dialog.show_page(page)
        page.sample_input.setFocus()

    def _add_written_for(self, sample: str, before):
        rule = rule_from_sample(sample)
        if rule is not None and match_user_chapter_rule(sample, [rule]) is None:
            rule = literal_rule(sample)
        if rule is None:
            self.say("找不到編號，可以改用「特殊標題」", problem=True)
            return
        rule = dict(rule, name=sample[:_SAID_CHARS], level=self.level, enabled=True)
        self._dialog._plain.append(rule)
        self._go_to(self, rule, "已建成自訂寫法", before)

    def _delete_current(self):
        rule = self.current_rule()
        own = self.own()
        if not self._is_in(rule, own):
            return
        place = next(index for index, each in enumerate(own) if each is rule)
        self._dialog._plain = [item for item in self._dialog._plain if item is not rule]
        self._dialog.combos[self.level] = [item for item in self._dialog.combos[self.level] if item is not rule]
        self._dialog.forgive()
        self.say("")
        left = self.own()
        self._rebuild_selecting(left[min(place, len(left) - 1)] if left else None)
        self.combo_list.setFocus()

    # ------------------------------------------------------------------ 調整

    def _show_blocks(self, shown: bool):
        self.adjust_button.set_icon_name("chevron-up" if shown else "chevron-down")
        self._fit_editor()

    def _fit_editor(self):
        """選到的是哪一種、有沒有展開調整的地方：右上那一塊要放哪幾樣。"""
        rule = self.current_rule()
        own, written = self._is_in(rule, self.own()), is_written_rule(rule)
        blocks = not written and (own or rule is not None and self.adjust_button.isChecked())
        self.adjust_button.setVisible(rule is not None and not own)
        self.delete_button.setVisible(own)
        self._mode_row.setVisible(own)
        self._scroll.setVisible(own or blocks)
        if own:
            self.mode.set_value(_WRITTEN if written else _BLOCKS)
            self.mode.set_blocked(_BLOCKS if written and _BLOCKS not in self._forms.get(id(rule), {}) else None, "這條規則沒有對應的選項")
        self._name_row.setVisible(own)
        self._blocks_host.setVisible(blocks)
        self._copy_note.setVisible(blocks and not own)
        self._written_host.setVisible(written)

    def _change_mode(self, mode: str):
        """自訂寫法在選項與正則之間換：正則先帶入選項組好的，換回選項就回到換過去之前的選項。"""
        rule = self.current_rule()
        forms, name = self._forms.setdefault(id(rule), {"rule": rule}), self.shown_name(rule)          # 連規則一起記，id 才不會被別條拿去用
        enabled = rule.get("enabled", True)
        combos, plain = self._dialog.combos[self.level], self._dialog._plain
        if mode == _WRITTEN:
            blocks = rule["blocks"]
            kept = forms.get(_WRITTEN)
            pattern = kept[1] if kept is not None and kept[0] == blocks else compile_blocks(blocks)
            forms[_BLOCKS] = blocks, rule["name"] if rule.get("named") else ""
            self._dialog.combos[self.level] = [each for each in combos if each is not rule]
            plain.append(rule)
            fresh = {"name": name, "pattern": pattern, "level": self.level, "enabled": enabled}
        else:
            blocks, named = forms[_BLOCKS]
            forms[_WRITTEN] = blocks, rule["pattern"]
            self._dialog._plain = [each for each in plain if each is not rule]
            combos.append(rule)
            self._custom.append(rule)
            fresh = block_rule(blocks, self.level, named, enabled)
        rule.clear()
        rule.update(fresh)
        self._dialog.forgive()
        self.say("")
        self._rebuild_selecting(rule)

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
        blocks, last = dict(rule["blocks"]), None
        if column == "title":
            blocks["title"] = last = option
        else:
            chosen = set(blocks[column]) ^ {option}
            if chosen:                         # 每一欄至少要選一個
                blocks[column] = [item for item in options(column, self.level) if item in chosen]
                last = option if option in chosen else None
        if blocks == rule["blocks"]:
            self.show_current()
            return
        if not self._is_in(rule, self.own()):      # 調整常用寫法：變成自訂的，常用寫法那一項回到沒有打開的樣子
            if self._is_in(rule, self._spares):
                rule = dict(rule)
                self._dialog.combos[self.level].append(rule)
            rule["enabled"] = True
            self._custom.append(rule)
        elif not self._is_in(rule, self._custom):
            self._custom.append(rule)
        refreshed = block_rule(blocks, self.level, rule["name"] if rule.get("named") else "", rule.get("enabled", True))
        rule.clear()
        rule.update(refreshed)
        shown = dict(self._last, **{column: last})
        self.say("")
        self._rebuild_selecting(rule)
        self._last = shown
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
                self.pattern_input.setCursorPosition(0)
            self._check_pattern(rule)
        elif rule is not None:
            blocks = rule["blocks"]
            self.name_input.setText(rule["name"] if rule.get("named") else "")
            self.name_input.setPlaceholderText(example_line(blocks, self._last))
            for column, chips in self.chips.items():
                for option, chip in chips.items():
                    chip.setChecked(option == blocks[column] if column == "title" else option in blocks[column])
        self._show_matches()
        self._dialog.recount()

    # ------------------------------------------------------------------ 本文符合的行

    def follow_counts(self):
        """又算好一種：更新清單的行數；算好的是選到的那一種時，下面也換上去。"""
        self._sort_common()
        self._show_matches()

    def _show_matches(self):
        self.refresh_rows()
        rule = self.current_rule()
        rows = self.matches(rule)
        broken = is_written_rule(rule) and bool(pattern_problem(rule["pattern"]))
        count = "…" if rows is None else f"{len(rows):,}"
        i18n.set_text(self.count_label, f"本文符合 {count} 行")
        on = self._entry_enabled(rule)
        pending = sum(1 for _row, _clean, known in rows or () if not known) if on else 0
        i18n.set_text(self.pending_label, f"其中 {pending:,} 行還不在目錄" if pending else "")
        note = "規則還不能用" if broken else "本文沒有這種寫法" if rows == [] else "計算中" if rows is None else ""
        i18n.set_text(self.empty_label, note)
        self.empty_label.setVisible(bool(note))
        self.lines_box.setVisible(not note)
        self.layout().activate()
        if rows is not None and (rows, on) != self._line_rows:
            self._line_rows = rows, on
            self._fill_lines()

    def _fill_lines(self):
        """還不在目錄的排前面。"""
        lines, on = self._line_rows
        rows = sorted(lines, key=lambda item: (item[2], item[0]))
        more = len(rows) - _LINES_SHOWN
        table = self.lines_table
        small, quiet = row_font(table, FS_SM), QColor(active_tokens().sub)
        table.clearSelection()
        table.setRowCount(min(len(rows), _LINES_SHOWN) + (more > 0))
        for index, (row, clean, known) in enumerate(rows[:_LINES_SHOWN]):
            table.set_cell(index, 0, clean).setData(Qt.ItemDataRole.UserRole, row)
            note = table.set_cell(index, 1, "" if known else i18n.T("會加入目錄" if on else "未開啟"))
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
