"""「辨識章節」（章節問題清單右上角、目錄上方的提示）：哪些寫法算章、卷，特殊標題算什麼，所有自動辨識共用的設定。

章、卷各一頁（recognition_level.py），特殊標題一頁（recognition_special.py），共用設定一頁。積木組合存成規則（多一個 blocks 欄位，
見 core/title_blocks.py）；自己寫的規則沒有 blocks，照清單順序排在組合前面比對。改了什麼都要按「儲存並重新掃描」才生效。
非模式：開著時目錄和本文照樣能用（window_tools 把其他地方鎖住），可以從本文複製一行標題貼進來。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QTabWidget, QVBoxLayout,
)

from core.chapter_parse import (
    DEFAULT_TITLE_TAIL_ALLOWED, MAX_TITLE_LENGTH, build_title_check, heading_word, looks_like_heading, may_have_heading_word, title_tail_groups,
    weak_candidate_to_user_rule,
)
from core.persistence import save_user_chapter_rules
from core.title_blocks import block_rule, template
from core.title_markers import strip_persistent_title_marker
from core.user_rules import is_risky_pattern, preset_rule, special_word_rule

from . import dialogs, i18n
from .recognition_counts import RuleCounts
from .recognition_level import CHAPTER, VOLUME, LevelPage, pattern_problem
from .recognition_special import SPECIAL_ROWS, TOGGLE_PRESETS, SpecialPage
from .theme import S4, S8, S12, S16, SETTING_W
from .widgets import ConditionNote, PanelScroll, flow_container
from .window_frame import WindowSize, add_button, dialog_frame, setting_row

STRUCTURE_CHOICES = ["自動判斷", "單本小說", "多作品合集"]
_LENGTHS = 10, 200             # 標題最長可以設幾個字
_SPIN_W, _TAIL_W = 80, 84
_AT_ONCE, _PORTION = 40_000, 512       # 本文超過幾行就在空檔分段看；一段幾行


def managed_rule(rule: dict) -> bool:
    """積木組合、名稱＋篇、自訂特殊標題（其餘是自己寫的正則規則）。"""
    return bool(rule.get("blocks")) or rule.get("preset") in TOGGLE_PRESETS or bool(rule.get("special"))


class CommonPage(PanelScroll):
    """共用設定：結構、標題最長、章名結尾可用的標點。"""

    changed = Signal()             # 會影響哪幾行算標題的設定變了

    def __init__(self, structure: str, max_length: int, allowed: str, custom: str):
        super().__init__()
        self.custom = "".join(dict.fromkeys(custom or ""))
        self._on = {symbol: any(char in allowed for char in chars) for symbol, chars, _name in title_tail_groups(self.custom)}
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(S16, S12, S4, S16)
        layout.setSpacing(S8)
        # 結構是這本書的事，不是設定：換書回到自動判斷（主視窗負責），不寫進設定檔
        self.structure_combo = QComboBox()
        self.structure_combo.setObjectName("settingCombo")
        self.structure_combo.addItems(STRUCTURE_CHOICES)
        self.structure_combo.setFixedWidth(SETTING_W)
        i18n.set_combo_value(self.structure_combo, structure)
        setting_row(layout, "結構", self.structure_combo)
        self.length_spin = QSpinBox()
        self.length_spin.setProperty("ctl", "sm")
        self.length_spin.setRange(*_LENGTHS)
        self.length_spin.setValue(int(max_length))
        self.length_spin.setSuffix(i18n.T(" 字"))
        self.length_spin.setFixedWidth(_SPIN_W)
        self.length_spin.valueChanged.connect(lambda _value: self.changed.emit())
        setting_row(layout, "標題最長", self.length_spin)
        layout.addSpacing(S4)
        layout.addWidget(QLabel("章名結尾可用的標點"))
        box, self._flow = flow_container(h_spacing=S4, v_spacing=S4)
        layout.addWidget(box)
        self.chips: dict = {}
        self.tail_input = QLineEdit()
        self.tail_input.setPlaceholderText("＋ 標點")
        self.tail_input.setAccessibleName("新增標點")
        self.tail_input.setMaxLength(8)
        self.tail_input.setProperty("ctl", "sm")          # 跟同一列的標點選項同高
        self.tail_input.setFixedWidth(_TAIL_W)
        self.tail_input.returnPressed.connect(self.add_tail)
        self.tail_message = QLabel("")
        self.tail_message.setObjectName("fileLabel")
        self.tail_message.setWordWrap(True)
        self.tail_message.hide()
        layout.addWidget(self.tail_message)
        layout.addStretch(1)
        self._rebuild_chips()

    def _rebuild_chips(self):
        for symbol, chip in self.chips.items():
            self._on[symbol] = chip.isChecked()
        while self._flow.count():
            widget = self._flow.takeAt(0).widget()
            if widget is not None and widget is not self.tail_input:
                widget.hide()
                widget.deleteLater()
        self.chips = {}
        for symbol, _chars, name in title_tail_groups(self.custom):
            chip = QPushButton(symbol)
            chip.setObjectName("blockChip")
            chip.setCheckable(True)
            chip.setChecked(self._on.get(symbol, False))
            chip.setMinimumWidth(chip.fontMetrics().horizontalAdvance("＿") + S16)
            chip.clicked.connect(lambda _checked=False: self.changed.emit())
            if name == "自訂":
                chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                chip.customContextMenuRequested.connect(lambda pos, chip=chip: self._chip_menu(chip, pos))
            self.chips[symbol] = chip
            self._flow.addWidget(chip)
        self._flow.addWidget(self.tail_input)

    def _chip_menu(self, chip, pos):
        menu = QMenu(self)
        menu.addAction(i18n.T("移除"), lambda: self.remove_tail(chip.text()))
        menu.exec(chip.mapToGlobal(pos))

    def add_tail(self):
        """新增的字：不能是文字、數字、空白，已經在清單上（含全形半形同一組）的不重複加。
        新增的一開始關著（清單外的標點本來就不擋，加進來就是為了擋它）。"""
        listed = "".join(chars for _symbol, chars, _name in title_tail_groups(self.custom))
        added, skipped = [], []
        for char in dict.fromkeys(self.tail_input.text()):
            if char.isspace():
                continue
            if char.isalnum() or char in listed:
                skipped.append(char)
                continue
            self.custom += char
            listed += char
            self._on[char] = False
            added.append(char)
        self.tail_input.clear()
        if added:
            self._rebuild_chips()
            self.tail_input.setFocus()
        self._say(f"「{''.join(skipped)}」已經在清單裡，或不是標點" if skipped else "按右鍵可以移除自己加的標點" if added else "")

    def remove_tail(self, char: str):
        self.custom = self.custom.replace(char, "")
        self._on.pop(char, None)
        self.chips.pop(char, None).deleteLater()
        self._rebuild_chips()
        self.changed.emit()

    def _say(self, message: str):
        i18n.set_text(self.tail_message, message)
        self.tail_message.setVisible(bool(message))

    def allowed(self) -> str:
        return "".join(chars for symbol, chars, _name in title_tail_groups(self.custom) if self.chips[symbol].isChecked())


class RecognitionDialog(QDialog):
    """按「儲存並重新掃描」之後結果在 result_rules（整份自訂規則清單：自己寫的正則在前、組合在後）、
    result_disabled_words、result_special_levels、result_max_title_length、result_title_tail、
    result_title_tail_custom、result_structure（只用在這本書，不記住）。"""

    candidateHighlighted = Signal(int, int)

    def __init__(self, rules: list, get_document_lines, parent=None, known_rows=None,
                 title_tail_allowed: str = DEFAULT_TITLE_TAIL_ALLOWED, title_tail_custom: str = "",
                 disabled_words=frozenset(), max_title_length: int = MAX_TITLE_LENGTH, special_levels=None,
                 structure: str = STRUCTURE_CHOICES[0]):
        super().__init__(parent)
        self.setWindowTitle("辨識章節")
        self._plain = [dict(rule) for rule in rules if not managed_rule(rule)]
        self.combos = {CHAPTER: [], VOLUME: []}
        self.toggle_presets = dict.fromkeys(TOGGLE_PRESETS)
        for rule in rules:
            if rule.get("blocks"):
                self.combos[VOLUME if rule.get("level") == VOLUME else CHAPTER].append(dict(rule, blocks=dict(rule["blocks"])))
            elif rule.get("preset") in TOGGLE_PRESETS:
                self.toggle_presets[rule["preset"]] = dict(rule)
        self.custom_specials = [dict(rule) for rule in rules if rule.get("special")]
        self.disabled = set(disabled_words or ())
        self.special_levels = dict(special_levels or {})
        self.result_rules = self.result_disabled_words = self.result_special_levels = None
        self.result_max_title_length = self.result_title_tail = self.result_title_tail_custom = self.result_structure = None
        self._warned = False               # 說過有規則可能很慢了：再按一次就存
        self._building = True
        self.counts = RuleCounts(self)
        self.common = CommonPage(structure, max_title_length, title_tail_allowed, title_tail_custom)
        self._analyze(get_document_lines(), known_rows)

        root, footer = dialog_frame(self, margins=(0, S4, 0, 0))
        self.tabs = QTabWidget()
        self.pages = {CHAPTER: LevelPage(self, CHAPTER), VOLUME: LevelPage(self, VOLUME)}
        self.special = SpecialPage(self)
        self.tabs.addTab(self.pages[CHAPTER], "章的寫法")
        self.tabs.addTab(self.pages[VOLUME], "卷的寫法")
        self.tabs.addTab(self.special, "特殊標題")
        self.tabs.addTab(self.common, "共用設定")
        root.addWidget(self.tabs, 1)
        self.slow_note = ConditionNote("")
        self.slow_note.label.setWordWrap(False)
        footer.addWidget(self.slow_note)
        footer.addStretch(1)
        self.commit_button = add_button(footer, "儲存並重新掃描", self._commit, "primary")
        add_button(footer, "取消", self.reject)

        self.common.changed.connect(self._on_common_changed)
        self.counts.counted.connect(lambda _key: self._follow_counts())
        for page in self.pages.values():
            page.rebuild_list()
        self._building = False
        self.recount()
        self._size = WindowSize(self, "recognition", 820, 600)
        self.pages[CHAPTER].sample_input.setFocus()

    # ------------------------------------------------------------------ 本文

    def _analyze(self, lines, known_rows):
        """目錄裡的行，和本文裡像標題但沒進目錄的行：[(行號, 在不在目錄, 文字, 照哪個字算標題)]。內建的寫法、特殊標題的行數
        都從這份清單算，整份本文只看一次；其他寫法由 counts 在空檔算。"""
        self._lines = list(lines)
        self._known_rows = set(known_rows or ())
        self.heading_rows = None               # 還沒看完是 None
        headings = self._find_headings()
        if len(self._lines) <= _AT_ONCE:       # 小檔馬上看完，一打開就有數字
            for _ in headings:
                pass
            headings = None
        self.counts.set_lines(self._lines, self._known_rows, headings)

    def _find_headings(self):
        limit = self.common.length_spin.value()
        longest, found = limit + 40, []
        for start in range(0, len(self._lines), _PORTION):
            part = self._lines[start:start + _PORTION]
            for row, line in enumerate(part, start):
                known = row in self._known_rows
                if not known and (len(line) > longest or not may_have_heading_word(line)):
                    continue
                clean, marker = strip_persistent_title_marker(line.strip())
                if clean and marker != "exclude" and (known or looks_like_heading(clean, limit)):
                    found.append((row, known, clean, heading_word(clean)))
            yield
        self.heading_rows = found
        if not self._building:
            self.special.refresh()
            self._follow_counts()

    def reload(self, lines, known_rows=None):
        """開著時本文被改過：換成新的一份重算。"""
        self._analyze(lines, known_rows)
        for page in self.pages.values():
            page.show_current()
        self.special.refresh()
        self.recount()

    def recount(self):
        """寫法或設定變了：還沒算過的排進去算，看得到的那一頁先算。"""
        if self._building:
            return
        pages = sorted(self.pages.values(), key=lambda page: page is not self.tabs.currentWidget())
        self.counts.want([job for page in pages for job in page.count_jobs()] + self.special.count_jobs())

    def _follow_counts(self):
        for page in self.pages.values():
            page.follow_counts()
        self.special.follow_counts()

    def finish_counts(self):
        """不等空檔，馬上算完。"""
        self.counts.finish()

    # ------------------------------------------------------------------ 共用設定

    def title_check(self):
        return build_title_check(self.common.allowed(), self.common.custom, self.common.length_spin.value())

    def check_key(self) -> tuple:
        return self.common.allowed(), self.common.custom, self.common.length_spin.value()

    def _on_common_changed(self):
        for page in self.pages.values():
            page.show_current()
        self.special.follow_counts()

    def set_structure(self, value: str):
        i18n.set_combo_value(self.common.structure_combo, value)

    # ------------------------------------------------------------------ 規則

    def show_page(self, page):
        self.tabs.setCurrentWidget(page)

    def turn_on_preset(self, key: str) -> dict:
        """名稱＋篇、上中下部：打開它的規則（沒有就建一條）。"""
        if self.toggle_presets[key] is None:
            self.toggle_presets[key] = preset_rule(key)
        self.toggle_presets[key]["enabled"] = True
        return self.toggle_presets[key]

    def snapshot(self) -> tuple:
        """現在有哪些規則、各是什麼樣子（貼一行標題的「復原」用）。"""
        rules = {level: list(rules) for level, rules in self.combos.items()}, list(self._plain)
        return set(self.disabled), rules, [(rule, dict(rule)) for rule in rules[0][CHAPTER] + rules[0][VOLUME] + rules[1]]

    def restore(self, before: tuple):
        disabled, (combos, plain), looks = before
        self.disabled, self.combos, self._plain = set(disabled), {level: list(rules) for level, rules in combos.items()}, list(plain)
        for rule, look in looks:
            rule.clear()
            rule.update(look)
        self.forgive()

    def managed_rules(self) -> list:
        rules = [dict(rule) for level in (CHAPTER, VOLUME) for rule in self.combos[level]]
        rules += [dict(rule) for rule in self.toggle_presets.values() if rule is not None]
        # 自訂特殊標題放最前面：「書名 續章3」這種行不要先被別的組合收走
        return [special_word_rule(rule["special"], rule["level"], rule.get("enabled", True))
                for rule in self.custom_specials] + rules

    def learn(self, candidate: dict):
        """「以後都辨識這種寫法…」：常用寫法加成組合（已經有一樣的就打開它），其他寫法加成自己寫的規則，選到那一條。
        candidate：scan_chapter_candidates 的一筆。"""
        fmt = candidate["format"]
        if fmt.startswith("preset:"):
            preset_id = fmt.split(":", 1)[1]
            if preset_id in TOGGLE_PRESETS:
                self.turn_on_preset(preset_id)
                self.show_page(self.special)
                self.special.refresh()
                self.special.rows[preset_id].combo.setFocus()
                self.special.say(f"已開啟「{dict(SPECIAL_ROWS)[preset_id].split('（')[0]}」，儲存後生效")
                return
            level, blocks = template(preset_id)
            rule, others = block_rule(blocks, level), self.combos[level]
        else:
            rule, others = dict(weak_candidate_to_user_rule(candidate), name=candidate["label"]), self._plain
            level = VOLUME if rule.get("level") == VOLUME else CHAPTER
        existing = next((each for each in others if each.get("pattern") == rule["pattern"]), None)
        if existing is None:
            others.append(rule)
        else:
            existing["enabled"] = True
            rule = existing
        self.show_page(self.pages[level])
        self.pages[level].select_rule(rule, "已新增這種寫法，儲存後生效")

    # ------------------------------------------------------------------ 儲存

    def forgive(self):
        """規則又改過：可能很慢的提醒要重新來過。"""
        self._warned = False
        self.slow_note.hide()

    def _check_written_rules(self) -> bool:
        """自己寫的規則：寫錯、空白的不能存（切到那一條、說明哪裡錯）；可能很慢的說一次，再按一次才存。"""
        slow = None
        for rule in self._plain:
            if pattern_problem(rule.get("pattern", "")):
                page = self._show_rule(rule)
                page.pattern_input.setFocus()
                return False
            if slow is None and is_risky_pattern(rule["pattern"]):
                slow = rule
        if slow is None or self._warned:
            return True
        self._show_rule(slow)
        self._warned = True
        i18n.set_text(self.slow_note.label, i18n.T("「{}」可能很慢，再按一次儲存").format(slow["name"]))
        self.slow_note.show()
        return False

    def _show_rule(self, rule: dict):
        page = self.pages[VOLUME if rule.get("level") == VOLUME else CHAPTER]
        self.show_page(page)
        page.select_rule(rule)
        return page

    def _commit(self):
        if not self._check_written_rules():
            return
        while (rules := save_user_chapter_rules([dict(rule) for rule in self._plain] + self.managed_rules())) is None:
            if dialogs.ask(self, "辨識章節", "無法儲存章節規則", "設定檔可能正被其他程式使用，或是沒有權限。原有的規則沒有更動。",
                           buttons=[(dialogs.RETRY, "再試一次")]) != dialogs.RETRY:
                return
        self.result_rules = rules
        self.result_disabled_words = frozenset(self.disabled)
        self.result_special_levels = dict(self.special_levels)
        self.result_max_title_length = self.common.length_spin.value()
        self.result_title_tail = self.common.allowed()
        self.result_title_tail_custom = self.common.custom
        self.result_structure = i18n.combo_value(self.common.structure_combo)
        self.accept()
