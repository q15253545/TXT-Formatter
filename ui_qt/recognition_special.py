"""辨識章節的「特殊標題」：序章、番外這些沒有「第N章」的標題要不要辨識、算章還是卷；上面可以加自己的字（續章…）。"""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.chapter_parse import SPECIAL_LEVELS, SPECIAL_WORDS, heading_word, word_key
from core.user_rules import SPECIAL_WORD_MAX, special_word_rule, special_word_variants

from . import i18n
from .theme import CTL_SM, ROW, S4, S8, S12, S16, S24
from .widgets import ElidedLabel, IconButton, PanelScroll, SearchInput

NAMED_VOLUME, PART_VOLUME = "named_volume", "part_volume"
TOGGLE_PRESETS = (NAMED_VOLUME, PART_VOLUME)      # 這兩種存成規則（preset），不是「關掉的字」；預設不辨識
SPECIAL_ROWS = ([(key, label) for key, label, _variants in SPECIAL_WORDS]
                + [("番外", "番外"), ("外傳", "外傳"), ("終章", "終章"), (NAMED_VOLUME, "名稱＋篇（青雲篇、上卷）"),
                   (PART_VOLUME, "上中下部／卷／集（上部）")])
_OFF = "不辨識"
_LEVELS = {_OFF: None, "章": 2, "卷": 1}
_CELL_MIN, _COMBO_W = 300, 92


class _Row(QWidget):
    """一種特殊標題：名稱、本文有幾行、辨識成什麼；自己加的多一顆移除。"""

    def __init__(self, name: str, choose, remove=None, own: bool = False):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        self.setFixedHeight(ROW)
        self.name_label = ElidedLabel(name)
        if own:
            i18n.skip(self.name_label)          # 使用者自己打的字，兩種寫法都列出來
        layout.addWidget(self.name_label, 1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("fileLabel")
        layout.addWidget(self.count_label)
        self.combo = QComboBox()
        self.combo.setObjectName("settingCombo")
        self.combo.addItems(list(_LEVELS))
        self.combo.setFixedWidth(_COMBO_W)
        self.combo.setAccessibleName(name)
        self.combo.activated.connect(lambda _index: choose(_LEVELS[i18n.combo_value(self.combo)]))
        layout.addWidget(self.combo)
        if remove is not None:
            button = IconButton("x", f"移除「{name}」", ctl="sm")
            button.clicked.connect(lambda: remove())
            layout.addWidget(button)
        else:
            layout.addSpacing(CTL_SM + S8)

    def show_level(self, level: int | None):
        i18n.set_combo_value(self.combo, next(name for name, value in _LEVELS.items() if value == level))

    def show_count(self, collected: int, pending: int):
        """本文沒有的不寫；還有沒收進目錄的另外寫幾行。"""
        total = collected + pending
        i18n.set_text(self.count_label, "" if not total else f"{total:,} 行" + (f"，{pending:,} 行不在目錄" if pending else ""))


class _Cells(QWidget):
    """寬的時候排兩欄，窄的時候一欄。"""

    def __init__(self):
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(S24)
        self._grid.setVerticalSpacing(S8)
        self._rows: list = []
        self._columns = 0

    def set_rows(self, rows: list):
        self._rows, self._columns = rows, 0
        self._arrange()

    def minimumSizeHint(self):
        return QSize(_CELL_MIN, super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self):
        columns = max(1, (self.width() + S24) // (_CELL_MIN + S24))
        if columns == self._columns:
            return
        self._columns = columns
        for row in self._rows:
            self._grid.removeWidget(row)
        for index, row in enumerate(self._rows):
            self._grid.addWidget(row, index // columns, index % columns)
            row.show()
        for column in range(self._grid.columnCount()):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)


class SpecialPage(PanelScroll):
    """dialog 記著每一種的設定（disabled、special_levels、toggle_presets、custom_specials），這裡直接改。"""

    def __init__(self, dialog):
        super().__init__()
        self._dialog = dialog
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(S16, S12, S4, S16)
        layout.setSpacing(S8)
        self.input = SearchInput("標題開頭的字，例如：續章")
        self.input.setMaxLength(SPECIAL_WORD_MAX)
        self.input.returnPressed.connect(self._add_custom)
        self.add_button = QPushButton("新增")
        self.add_button.setProperty("ctl", "xs")
        self.add_button.clicked.connect(lambda: self._add_custom())
        self.input.add_button(self.add_button)
        layout.addWidget(self.input)
        self.message = QLabel("")
        self.message.setObjectName("fileLabel")
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        self._cells = _Cells()
        layout.addWidget(self._cells)
        layout.addSpacing(S12)
        layout.addStretch(1)
        self.rows = {key: _Row(label, lambda level, key=key: self._on_level(key, level)) for key, label in SPECIAL_ROWS}
        self.custom_rows: list = []           # （規則, 那一列）
        self.rebuild()

    def rebuild(self):
        """自己加的排在前面，新加的最上面（比對的先後還是照加入的順序）。"""
        for _rule, row in self.custom_rows:
            row.hide()
            row.deleteLater()
        self.custom_rows = []
        for rule in reversed(self._dialog.custom_specials):
            word = rule["special"]
            # 比對時簡繁兩種寫法都算，列出來才看得出
            name = "／".join([word] + [each for each in special_word_variants(word) if each != word])
            row = _Row(name, lambda level, rule=rule: self._on_custom_level(rule, level),
                       lambda rule=rule: self._remove_custom(rule), own=True)
            row.show_level(rule["level"] if rule.get("enabled", True) else None)
            self.custom_rows.append((rule, row))
        self._cells.set_rows([row for _rule, row in self.custom_rows] + list(self.rows.values()))
        self.refresh()
        self._dialog.recount()

    def say(self, message: str):
        i18n.set_text(self.message, message)
        self.message.setVisible(bool(message))

    # ------------------------------------------------------------------ 設定

    def level_of(self, key: str) -> int | None:
        """這一種現在算章（2）、卷（1），還是不辨識（None）。"""
        if key in TOGGLE_PRESETS:
            rule = self._dialog.toggle_presets[key]
            return rule["level"] if rule is not None and rule.get("enabled", True) else None
        return None if key in self._dialog.disabled else self._dialog.special_levels.get(key, SPECIAL_LEVELS[key])

    def _on_level(self, key: str, level: int | None):
        dialog = self._dialog
        if key in TOGGLE_PRESETS:
            if level is not None:
                dialog.turn_on_preset(key)["level"] = level
            elif dialog.toggle_presets[key] is not None:
                dialog.toggle_presets[key]["enabled"] = False
        elif level is None:
            dialog.disabled.add(key)             # 原本算章還是卷留著，再打開時選哪個就是哪個
        else:
            dialog.disabled.discard(key)
            if level == SPECIAL_LEVELS[key]:
                dialog.special_levels.pop(key, None)
            else:
                dialog.special_levels[key] = level

    def _on_custom_level(self, rule: dict, level: int | None):
        rule["enabled"] = level is not None
        if level is not None:
            rule["level"] = level

    def _add_custom(self):
        word = self.input.text().strip()
        existing = {variant for rule in self._dialog.custom_specials for variant in special_word_variants(rule["special"])}
        if not word:
            self.say("先輸入標題開頭的字")
        elif any(char.isspace() for char in word) or not any(char.isalpha() for char in word):
            self.say("只能是文字，不能有空白")
        elif word_key(word) is not None or word in existing or any(word == label for _key, label in SPECIAL_ROWS):
            self.say(f"「{word}」已經在清單裡")
        else:
            self._dialog.custom_specials.append(special_word_rule(word))
            self.input.clear()
            self.say("")
            self.rebuild()

    def _remove_custom(self, rule: dict):
        self._dialog.custom_specials = [each for each in self._dialog.custom_specials if each is not rule]
        self.say("")
        self.rebuild()
        self.input.setFocus(Qt.FocusReason.OtherFocusReason)

    # ------------------------------------------------------------------ 本文有幾行

    def count_jobs(self) -> list:
        check = self._dialog.title_check()
        return [(self._count_key(rule), rule, check) for rule in self._dialog.custom_specials]

    def _count_key(self, rule: dict) -> tuple:
        return "special", rule["pattern"], self._dialog.check_key()

    def refresh(self):
        """每一種目前的設定與本文有幾行。"""
        counts: dict = {}
        for _row, known, clean in self._dialog.heading_rows or ():
            key = heading_word(clean)
            if key is not None:
                counts.setdefault(key, [0, 0])[0 if known else 1] += 1
        for key, row in self.rows.items():
            row.show_level(self.level_of(key))
            row.show_count(*counts.get(key, (0, 0)))
        self.follow_counts()

    def follow_counts(self):
        for rule, row in self.custom_rows:
            found = self._dialog.counts.rows(self._count_key(rule)) or []
            known = sum(1 for _row, _clean, collected in found if collected)
            row.show_count(known, len(found) - known)
