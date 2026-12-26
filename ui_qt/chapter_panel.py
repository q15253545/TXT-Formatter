"""「章節問題」清單：缺章、重複章節、放錯位置、字數異常，和三種「可能」（漏掉的標題、章號打錯、不是章節，一開始收合）。

跟非正文、標點不同的地方：
- 一筆可以動到好幾個地方：重複章節是一整組，選到時下面逐章選「保留／刪去」；缺章找到好幾行相似的，逐行選要不要加入。
  都選好「不動」時沒有東西可以處理，勾選框停用。
- 標記畫在章節標題上，理由寫在標題旁邊；本文的字不劃線的（移到別處、沒有正文…）只有旁註。
- 會刪掉或搬動整章，所以內容不同的重複章一律先全部保留，使用者自己選了「刪去」才算勾選。"""

from collections import Counter

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from core.chapter_fixes import fix_chapters
from core.chapter_parse import parse_lv2
from core.duplicate_chapters import RELATION_LABELS, merges_titles
from core.title_markers import strip_persistent_title_marker

from . import checks, i18n
from .finding_panel import FindingPanel
from .proof_marks import Mark
from .theme import CTL_SM, CTL_XS, ICON, S4, S8, S16
from .widgets import ElidedLabel, MenuButton, Segmented, menu_heading
from .window_common import short_toc_label

GAP, DUPLICATE, MISPLACED, WORDS, MISSED, TYPO, STRAY = (key for key, _name in checks.CHAPTER_GROUPS)
TYPES = tuple(key for key, _name in checks.CHAPTER_GROUPS)
_NAMES = dict(checks.CHAPTER_GROUPS)
MISSING_CHECK_MODES = ("僅檢查中間缺口", "每卷從第1章起算", "同作品跨卷接續")
_NO_RULE = "weak:odd_number"               # 章號不是數字的寫法（「第A章」）：做不成辨識規則
_CONFIDENCE_CHOICES = (("只勾高信心", "高"), ("勾高、中信心", "高中"), ("全部勾選", "高中低"), ("全部取消", ""))
_TITLE_CHARS = 60
_MOST_ROWS, _MOST_IN_MENU = 300, 20        # 展開的內容、右鍵選單最多列幾行：缺了上千章、整段是另一種寫法時，逐行選沒有意義


class _RowLabel(ElidedLabel):
    """展開的內容裡每一行前面的字：點了本文跳到那一章。"""

    clicked = Signal()

    def __init__(self, text: str, tip: str):
        self._tip = tip
        super().__init__(text)
        self.setObjectName("choiceLabel")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        i18n.skip(self)

    def _apply_elide(self):
        super()._apply_elide()
        self.setToolTip(self._tip)

    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


class _Detail(QWidget):
    """目前這一筆下面展開的內容：每一份一行（名稱＋二選一），最後是「以後都辨識這種寫法…」。

    rows：[(文字, 滑鼠提示, 按了文字做什麼)]；options：二選一的（代號, 名稱），前面那個是 True。"""

    chosen = Signal(int, bool)             # 第幾份選了哪一個

    def __init__(self, rows, options, learn, more: int = 0):
        """more：太多、沒有列出來的還有幾行（照預設處理）。"""
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, S8, S8)
        layout.setSpacing(S4)
        self.labels, self.switches = [], []
        self._keys = [key for key, _name in options]
        for index, (text, tip, go) in enumerate(rows):
            line = QHBoxLayout()
            line.setSpacing(S8)
            label = _RowLabel(text, tip)
            label.clicked.connect(go)
            switch = Segmented(options, in_row=True)
            switch.setAccessibleName(text)
            switch.changed.connect(lambda key, index=index: self.chosen.emit(index, key == options[0][0]))
            line.addWidget(label, 1)
            line.addWidget(switch)
            layout.addLayout(line)
            self.labels.append(label)
            self.switches.append(switch)
        height = len(rows) * (CTL_SM + S4)
        if more:
            left = QLabel(f"還有 {more:,} 行")
            left.setObjectName("fileLabel")
            left.setFixedHeight(CTL_XS)
            layout.addWidget(left)
            height += CTL_XS + S4
        self.learn_button = None
        if learn is not None:
            self.learn_button = QPushButton("以後都辨識這種寫法…")
            self.learn_button.setProperty("ctl", "xs")
            self.learn_button.setObjectName("rowAction")
            self.learn_button.clicked.connect(learn)
            layout.addWidget(self.learn_button, 0, Qt.AlignmentFlag.AlignLeft)
            height += CTL_XS + S4
        self.setFixedHeight(height - S4 + S8)

    def show_choices(self, choices: list, blocked: str | None, reason: str = ""):
        """blocked：只剩一份選前面那個時，那一份不能再改成這一個。"""
        only = sum(choices) == 1
        for switch, on in zip(self.switches, choices):
            switch.set_value(self._keys[0] if on else self._keys[1], animate=switch.isVisible())
            switch.set_blocked(blocked if only and on else None, reason)


class ChapterPanel(FindingPanel):
    KIND = checks.CHAPTER
    TITLE = "章節問題"
    UNIT = "處"
    NOTHING = "章節沒有問題"
    MAIN_DONE = "主要問題已處理完"
    FOLDED = frozenset({MISSED, TYPO, STRAY})
    SCOPED = False

    recognition_requested = Signal()       # 辨識章節…
    learn_requested = Signal(object)       # 以後都辨識這種寫法：core.collection.scan_chapter_candidates 的一筆
    place_requested = Signal(int)          # 本文跳到這一行（現在的行號），這張清單選到的不變
    merge_titles_toggled = Signal(bool)
    infer_volumes_toggled = Signal(bool)
    missing_mode_changed = Signal()

    def __init__(self, parent=None):
        self.types = set(TYPES)
        self.merge_titles = self.infer_volumes = False
        self._mode = MISSING_CHECK_MODES[0]
        self._format: str | None = None    # 「可能漏掉」只看哪一種寫法；不記住
        self._choices: dict = {}           # 重複章節：每一章要不要留；缺章：找到的每一行要不要加入
        self._chosen: set = set()          # 使用者自己選過的那幾筆
        self._past: dict = {}              # （行號, 那一行的字）… → 選過的：處理掉又復原回來時照舊
        self._kept_together: set = set()   # 使用者決定要一起留著的（標題）：之後不再先勾好要刪哪一個
        super().__init__(parent)
        self._condition = self._build_condition()

    def header_buttons(self) -> list:
        self.recognition_button = QPushButton("辨識章節…")
        self.recognition_button.setProperty("ctl", "sm")
        self.recognition_button.clicked.connect(self.recognition_requested.emit)
        return [self.recognition_button]

    def _build_condition(self) -> QWidget:
        """「可能漏掉」標題下面：只看一種寫法、依信心勾選。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(S16 + ICON + S8, 0, S8, 0)
        layout.setSpacing(S8)
        self.format_combo = QComboBox()
        self.format_combo.setProperty("ctl", "sm")
        self.format_combo.setAccessibleName("格式")
        i18n.skip(self.format_combo)           # 選項是算出來的，重寫時自己轉繁簡
        self.format_combo.activated.connect(lambda index: self.show_format(self.format_combo.itemData(index)))
        layout.addWidget(self.format_combo, 1)
        self.confidence_button = MenuButton("依信心勾選")
        self.confidence_button.setProperty("ctl", "sm")
        menu = QMenu(self.confidence_button)
        self._confidence_actions = {}
        for name, levels in _CONFIDENCE_CHOICES:
            if not levels:
                menu.addSeparator()
            action = self._confidence_actions[name] = menu.addAction(i18n.T(name))
            action.triggered.connect(lambda _checked=False, levels=levels: self.tick_confidence(levels))
        self.confidence_button.setMenu(menu)
        layout.addWidget(self.confidence_button)
        return row

    # ------------------------------------------------------------------ 設定（存在設定檔）

    def set_settings(self, types):
        """程式帶入設定，不送出 settings_changed。"""
        self.types = set(types) & set(TYPES)

    def set_merge_titles(self, on: bool):
        self.merge_titles = bool(on)

    def set_infer_volumes(self, on: bool):
        self.infer_volumes = bool(on)

    def missing_mode(self) -> str:
        return self._mode

    def set_missing_mode(self, mode: str):
        """還原上次的設定，不送出訊號；認不得的不理。"""
        if mode in MISSING_CHECK_MODES:
            self._mode = mode

    def _set_types(self, types: set):
        self.types = set(types)
        self._show_filters()
        self.settings_changed.emit()

    def _flip(self, name: str, signal, on: bool):
        setattr(self, name, on)
        signal.emit(on)

    def _choose_mode(self, mode: str):
        if mode != self._mode:
            self._mode = mode
            self.missing_mode_changed.emit()

    def fill_options(self, menu):
        for name, text, signal in (("merge_titles", "自動合併標題", self.merge_titles_toggled),
                                   ("infer_volumes", "自動補齊卷號與卷名", self.infer_volumes_toggled)):
            action = menu.addAction(i18n.T(text))
            action.setCheckable(True)
            action.setChecked(getattr(self, name))
            action.triggered.connect(lambda on, name=name, signal=signal: self._flip(name, signal, on))
        menu.addSeparator()
        menu_heading(menu, i18n.T("章號檢查"))
        self.add_choices(menu, [(mode, mode) for mode in MISSING_CHECK_MODES], lambda: self._mode, self._choose_mode)
        menu.addSeparator()
        menu_heading(menu, i18n.T("類型"))
        self.add_types(menu, [(key, _NAMES[key], "") for key in TYPES], lambda: self.types, self._set_types)

    def filters(self) -> list:
        off = [key for key in TYPES if key not in self.types]
        shown = [(f"不含{_NAMES[key]}", lambda key=key: self._set_types(self.types | {key})) for key in off]
        if len(off) > 3:
            shown = [(f"不含 {len(off)} 種類型", self._all_types)]
        if self._format is not None and self._result is not None:
            shown.append((f"只看「{self._format_names().get(self._format, '')}」", lambda: self.show_format(None)))
        return shown

    def _all_types(self):
        self._set_types(set(TYPES))

    # ------------------------------------------------------------------ 可能漏掉：只看一種寫法、依信心勾選

    def _missed(self) -> list:
        return [item for item in self._whole if item.group == MISSED]

    def _format_names(self) -> dict:
        return {item.data["format"]: item.data["label"] for item in self._missed()}

    def show_format(self, form: str | None):
        """只看某一種寫法（core 的 format 代號），None＝全部；看不到的不會被處理。"""
        self._format = form
        if form is not None and MISSED in self._folded:
            self._folded.discard(MISSED)
            self._folded_by_user.discard(MISSED)
        if self._result is not None:
            self.show_result(self._result, self._scope)

    def reveal_missed(self):
        if any(group.key == MISSED for group in self.list.groups):
            self.list.reveal_group(MISSED, True)

    def _in_scope(self) -> list:
        items = super()._in_scope()
        if self._format is None:
            return items
        if not any(item.data["format"] == self._format for item in items if item.group == MISSED):
            self._format = None                # 那種寫法處理完了
            return items
        return [item for item in items if item.group != MISSED or item.data["format"] == self._format]

    def _fill_formats(self):
        combo = self.format_combo
        if combo.view().isVisible():           # 正拉開在選：不能在手底下換掉
            return
        counts, names = Counter(item.data["format"] for item in self._missed()), self._format_names()
        wanted = [(i18n.T(f"全部格式（{sum(counts.values()):,}）"), None)]
        wanted += [(i18n.T(f"{names[form]}（{count:,}）"), form) for form, count in counts.items()]
        if wanted != [(combo.itemText(index), combo.itemData(index)) for index in range(combo.count())]:
            combo.clear()
            for text, form in wanted:
                combo.addItem(text, form)
        combo.setCurrentIndex(next((index for index, (_text, form) in enumerate(wanted) if form == self._format), 0))

    def tick_confidence(self, levels: str):
        """「可能漏掉」列出來的只勾這幾種信心的，其餘取消；被篩掉的不動。"""
        items = [item for item in self._items if item.group == MISSED]
        self.ticks.on.difference_update(items)
        self.ticks.on.update(item for item in items if item.confidence in levels)
        self._recount()

    def choose_gap(self, start: int, end: int, unit: str, row: int) -> bool:
        """選到「缺第 start～end 章」那一筆（row：缺口標在現在的哪一行）；清單上沒有（還沒算好、被篩掉）回傳 False。"""
        item = next((item for item in self._items if item.group == GAP and self.row_now(item) == row
                     and (item.data["start"], item.data["end"], item.data["unit"]) == (start, end, unit)), None)
        if item is not None:
            self.choose(item)
        return item is not None

    def group_extra(self, key: str) -> QWidget | None:
        return self._condition if key == MISSED else None

    # ------------------------------------------------------------------ 每一章要保留還是刪去、每一行要不要加入

    def choices(self, item) -> list:
        """重複章節：每一章要不要保留；缺章：本文裡相似的每一行要不要加入目錄。"""
        found = self._choices.get(item)
        if found is None:
            if item.group == DUPLICATE:
                together = tuple(item.data["titles"]) in self._kept_together
                found = [True] * len(item.data["rows"]) if together else list(item.data["default_keep"])
            else:                              # 同一章有好幾行相似的：先選第一行
                seen: set = set()
                found = [number not in seen and not seen.add(number) for number, _row, _reason in item.data["found"]]
            self._choices[item] = found
        return found

    def choose_part(self, item, index: int, on: bool):
        """使用者選了第 index 份：保留（True）／刪去，加入（True）／略過。選了要動的就勾起來，都不動就取消。"""
        chosen = list(self.choices(item))
        chosen[index] = on
        if item.group == DUPLICATE and not any(chosen):
            return                             # 至少保留一章
        self._choices[item] = chosen
        self._chosen.add(item)
        if not self.can_tick(item):
            self.ticks.on.discard(item)
        elif on != (item.group == DUPLICATE):
            self.ticks.on.add(item)
        if item is self.list.current():
            self._show_choices(item)
        self._recount()

    def dropped(self, item) -> list:
        """重複章節沒有保留的是第幾章。"""
        return [index for index, kept in enumerate(self.choices(item)) if not kept]

    def show_result(self, result, scope=None):
        remembered = self._carry_choices(result) if result is not self._result else {}
        super().show_result(result, scope)
        if remembered:
            for item, ticked in remembered.items():
                (self.ticks.on.add if ticked and self.can_tick(item) else self.ticks.on.discard)(item)
            self._recount()

    def _carry_choices(self, result) -> dict:
        """重新檢查之後，使用者自己選過的照標題和位置對回去（內容比對的結果變了也一樣）。回傳 {新的一筆: 原本勾了沒有}。"""
        moved = {}
        for item in self._chosen:
            choices = self._choices[item]
            self._past[tuple(item.places.items())] = choices
            place = tuple((self._result.moves.now(row), line) for row, line in item.places.items())
            moved[place] = choices, item in self.ticks.on
        self._choices, self._chosen, ticked = {}, set(), {}
        if moved or self._past:
            for item in result.found:
                if item.group not in (DUPLICATE, GAP):
                    continue
                place = tuple(item.places.items())
                choices, on = moved.get(place, (self._past.get(place), None))
                if choices is not None and len(choices) == len(self.choices(item)):
                    self._choices[item] = choices
                    self._chosen.add(item)
                    if on is not None:
                        ticked[item] = on
        return ticked

    def clear(self):
        self._choices, self._chosen, self._past, self._kept_together, self._format = {}, set(), {}, set(), None
        super().clear()

    # ------------------------------------------------------------------ 每一筆

    def ticked_at_first(self, item) -> bool:
        return item.group == MISPLACED or item.group == DUPLICATE and self.can_tick(item)

    def can_tick(self, item) -> bool:
        if item.group == DUPLICATE:
            return not all(self.choices(item))
        if item.group == GAP:
            return item.auto and any(self.choices(item))
        return item.auto

    def has_box(self, item) -> bool:
        return item.auto

    def row_pieces(self, item) -> list:
        if item.group in (MISSED, STRAY):
            title, _marker = strip_persistent_title_marker(item.text.strip())
            return [(" ".join(title.split())[:_TITLE_CHARS * 3], "")]
        if item.group == WORDS and item.label == item.data["note"]:        # 沒有章號的（序章、後記）：寫標題
            return [(f"「{item.data['title'][:_TITLE_CHARS]}」" + i18n.T(item.label), "")]
        if item.group == DUPLICATE:            # 標題是書的字，不轉繁簡
            return [(item.lead + i18n.T(item.label[len(item.lead):]), "")]
        return [(i18n.T(item.label), "")]

    def row_meta(self, item) -> str:
        parts = [short_toc_label(item.where)] if item.where else []
        if item.group == MISSED:
            parts += [i18n.T(f"{item.confidence}信心"), i18n.T("加入後是卷") if item.data["level"] == 1 else "",
                      i18n.T(item.label), self.chapter_at(self.row_near(item))]
        elif item.group == GAP and item.auto:
            _number, row, reason = item.data["found"][0]
            parts += [i18n.T("本文有") + f"「{item.places[row].strip()[:30]}」", i18n.T(reason)]
        else:
            parts.append(i18n.T(item.note))
        return "，".join(part for part in parts if part)

    def row_tip(self, item) -> str:
        if item.group == DUPLICATE:
            return "\n".join(item.data["titles"])
        if item.group == GAP:
            return "\n".join(self._found_line(item, index)[1] for index in range(len(item.data["found"])))
        return item.text.strip()

    def wants_tip(self, item) -> bool:
        return item.group in (DUPLICATE, GAP)

    def row_action(self, item) -> str:
        if not self.can_tick(item):
            return ""
        if item.group == DUPLICATE:
            return "刪除重複的標題" if merges_titles(item.data) else f"刪除沒保留的 {len(self.dropped(item)):,} 章"
        return f"移到{item.data['to']}" if item.group == MISPLACED else "加入目錄"

    def run_label(self, items) -> str:
        return f"處理 {len(items):,} 處"

    # ------------------------------------------------------------------ 目前這一筆展開的內容、右鍵

    def item_detail(self, item) -> QWidget | None:
        rows, options = [], ()
        if item.group == DUPLICATE:
            options = (("keep", "保留"), ("drop", "刪去"))
            rows = [(*self._copy_line(item, index), lambda row=row: self._go_to_row(row))
                    for index, row in enumerate(item.data["rows"])]
        elif item.group == GAP and len(item.data["found"]) > 1:
            options = (("add", "加入"), ("skip", "略過"))
            rows = [(*self._found_line(item, index), lambda row=row: self._go_to_row(row))
                    for index, (_number, row, _reason) in enumerate(item.data["found"])]
        learn = self._learnable(item)
        if not rows and learn is None:
            return None
        detail = _Detail(rows[:_MOST_ROWS], options, None if learn is None else lambda: self.learn_requested.emit(learn),
                         max(0, len(rows) - _MOST_ROWS))
        detail.chosen.connect(lambda index, on: self._on_part_chosen(item, index, on))
        self._show_choices(item, detail)
        i18n.retranslate(detail)
        return detail

    def _show_choices(self, item, detail=None):
        detail = detail if detail is not None else self.list.detail()
        if isinstance(detail, _Detail) and detail.switches:
            only = item.group == DUPLICATE
            detail.show_choices(self.choices(item), "drop" if only else None, "至少保留一章")

    def _on_part_chosen(self, item, index: int, on: bool):
        self.choose_part(item, index, on)
        rows = item.data["rows"] if item.group == DUPLICATE else [found[1] for found in item.data["found"]]
        self._go_to_row(rows[index])

    def _go_to_row(self, row: int):
        if self._result is not None:
            self.place_requested.emit(self._result.moves.near(row))

    @staticmethod
    def _copy_line(item, index: int) -> tuple:
        """重複章節的一章：（字, 滑鼠提示）。標題不一樣的寫標題，一樣的寫第幾個。"""
        group = item.data
        title, count = group["titles"][index], i18n.T(f"{group['counts'][index]:,} 字")
        name = checks.chapter_name(title)
        if merges_titles(group):
            parsed = parse_lv2(title)
            shown = parsed and parsed[5].strip() or title
        elif len(set(map(checks.chapter_name, group["titles"]))) > 1:
            shown = f"{name}，{count}"
        else:
            shown = i18n.T(f"第 {index + 1} 個") + f"，{count}"
        same = group.get("notes", [""] * len(group["rows"]))[index] or i18n.T(RELATION_LABELS.get(group["relations"][index], ""))
        return shown, "\n".join(part for part in (f"{title}，{count}", same) if part)

    @staticmethod
    def _found_line(item, index: int) -> tuple:
        number, row, reason = item.data["found"][index]
        line = item.places[row].strip()
        return (i18n.T(f"第 {number} {item.data['unit']}") + f"「{line[:_TITLE_CHARS]}」",
                i18n.T(f"第 {row + 1:,} 行") + f"「{line[:_TITLE_CHARS * 2]}」\n" + i18n.T(reason))

    def _learnable(self, item) -> dict | None:
        """做得成辨識規則的寫法：scan_chapter_candidates 的那一筆。"""
        if item.group == MISSED:
            found = item.data
        elif item.group == GAP and item.auto:
            found = item.data["candidates"].get(self.note_row(item))
        else:
            return None
        return found if found is not None and found["format"] != _NO_RULE else None

    def _fill_item_menu(self, menu: QMenu, items: list):
        super()._fill_item_menu(menu, items)
        if len(items) != 1:
            return
        item, first = items[0], menu.actions()[0]
        added = []
        choices = self.choices(item) if item.group in (DUPLICATE, GAP) and item.auto else ()
        if 1 < len(choices) <= _MOST_IN_MENU:
            lines = [self._copy_line(item, index)[0] if item.group == DUPLICATE else self._found_line(item, index)[0]
                     for index in range(len(choices))]
            added.append(menu_heading(menu, i18n.T("保留" if item.group == DUPLICATE else "加入目錄")))
            for index, (line, on) in enumerate(zip(lines, choices)):
                action = menu.addAction(line)
                action.setCheckable(True)
                action.setChecked(on)
                action.setEnabled(not (item.group == DUPLICATE and on and sum(choices) == 1))
                action.triggered.connect(lambda on, index=index: self._on_part_chosen(item, index, on))
                added.append(action)
        learn = self._learnable(item)
        if learn is not None:
            action = menu.addAction("以後都辨識這種寫法…")
            action.triggered.connect(lambda: self.learn_requested.emit(learn))
            added.append(action)
        if added:
            place = next((action for action in menu.actions() if action.text().startswith("到本文這一行")), first)
            for action in added:
                menu.removeAction(action)
                menu.insertAction(place, action)
            menu.insertSeparator(place)

    # ------------------------------------------------------------------ 本文上的標記：畫在標題上，理由寫在旁邊

    def marked_rows(self, item):
        return item.places

    def note_row(self, item) -> int:
        if item.group == DUPLICATE:
            return item.data["rows"][next(iter(self.dropped(item)), 0)]
        if item.group == GAP and item.auto:
            return next((found[1] for found, on in zip(item.data["found"], self.choices(item)) if on), item.data["found"][0][1])
        return item.row

    def marks_on(self, row: int) -> list:
        marks = super().marks_on(row)
        # 同一行在「缺章」和「可能漏掉」都有：勾了一筆就會加入，另一筆的虛線不用再畫
        if any(mark.style == Mark.WAVE for mark in marks):
            marks = [mark for mark in marks if mark.style != Mark.MAYBE or mark.current]
        return marks

    def _mark(self, item, row: int) -> Mark | None:
        ticked, current = item in self.ticks.on and self.can_tick(item), item is self.list.current()
        style, on, text, button, stamp = self._mark_parts(item, row, ticked, current)
        if style is None:
            return None
        return Mark(self, item, item.places[row], style, (), on, current, text, button, stamp)

    def _mark_parts(self, item, row: int, ticked: bool, current: bool) -> tuple:
        """（怎麼畫, 會不會處理或要使用者看, 旁註, 按鈕, 紅章）；不用標的第一個是 None。"""
        add = (Mark.WAVE if ticked else Mark.MAYBE, ticked, "漏掉的標題")
        if item.group == MISSED:
            return *add, "加入", "漏"
        if item.group == GAP:
            found = item.data["found"]
            index = next((index for index, line in enumerate(found) if line[1] == row), None)
            if index is None:                  # 缺的地方後面那一章；找到的行補得滿整個缺口就不用寫
                if len({number for number, _row, _reason in found}) > item.data["end"] - item.data["start"]:
                    return None, False, "", "", ""
                side = "前面" if item.data["before"] else "後面"
                return Mark.NOTE, True, side + item.label, "", "查"
            wanted = self.choices(item)[index]
            if not wanted:
                return Mark.MAYBE, False, "", "", ""
            return *add, "加入" if row == self.note_row(item) else "", "漏"
        if item.group == DUPLICATE:
            index = item.data["rows"].index(row)
            if self.choices(item)[index]:
                return (Mark.NOTE if current else None), False, "重複，保留這章", "", "查"
            merges = merges_titles(item.data)
            button = "" if row != self.note_row(item) else "刪除" if merges else f"刪除 {len(self.dropped(item)):,} 章"
            return Mark.CUT if ticked else Mark.MAYBE, ticked, "標題重複，刪去這一行" if merges else "重複，刪去這章", button, "刪"
        if item.group == MISPLACED:
            return Mark.NOTE, ticked, f"移到{item.data['to']}", "移動", "移"
        if item.group == WORDS:
            count = item.data["count"]
            return Mark.NOTE, True, item.data["note"] + (f"，{count:,} 字" if count else ""), "", "查"
        return Mark.WAVE if item.group == STRAY else Mark.NOTE, True, _NAMES[item.group], "", "查"

    # ------------------------------------------------------------------ 說明行、空的狀態

    def _numbered(self) -> bool:
        return bool(self._result.extra.get("numbered"))

    def message(self) -> tuple | None:
        main = set(checks.MAIN_CHAPTER_GROUPS)
        if not self._numbered():
            return "circle-alert", "warn", "目錄沒有編號的章，未檢查缺章", "", lambda: None
        if main <= self.types and not any(item.group in main for item in self._whole):
            return self._with_next("check", "ok", self.MAIN_DONE)
        return None

    def empty_state(self) -> tuple:
        if not self.types:
            return "circle-alert", "warn", "沒有選擇類型", "選擇全部類型", self._all_types
        if not self._numbered():
            return (*self._with_next("", "ink", "沒有可以檢查的章節"), "番外、小數章不列入缺章檢查")
        if self.types != set(TYPES):
            return "check", "ok", "選取的類型沒有要處理的", "顯示全部類型", self._all_types
        return super().empty_state()

    def _rebuild(self, current=None, picked=()):
        super()._rebuild(current, picked)
        if self._result is not None:
            self._fill_formats()

    # ------------------------------------------------------------------ 處理

    def process(self, lines: list, items: list) -> tuple:
        """勾選的一次做完：加入目錄、刪掉沒保留的、搬回該在的位置（core/chapter_fixes.py）。"""
        adds = {item.data["index"] for item in items if item.group == MISSED}
        for item in items:
            if item.group == GAP:
                adds.update(found[1] for found, on in zip(item.data["found"], self.choices(item)) if on)
            elif item.group == DUPLICATE:
                kept = [title for title, keep in zip(item.data["titles"], self.choices(item)) if keep]
                if len(kept) > 1:
                    self._kept_together.add(tuple(kept))
        done = fix_chapters(lines, self._result.extra["titles"], adds,
                            [(item.data, self.choices(item)) for item in items if item.group == DUPLICATE],
                            [item.data for item in items if item.group == MISPLACED])
        parts = [text.format(f"{len(rows):,}") for rows, text in (
            (done.added, "加入目錄 {} 行"), (done.removed, "刪除 {} 章"), (done.joined, "刪除重複的標題 {} 行"),
            (done.moved, "移動 {} 章")) if rows]
        return done.lines, done.rows, f"已處理 {len(items) - done.skipped:,} 處章節問題" + ("：" + "、".join(parts) if parts else "")

    def new_volumes(self, items):
        return {item.data["index"] for item in items if item.group == MISSED and item.data["level"] == 1}

    def refresh_language(self):
        for name, action in self._confidence_actions.items():
            action.setText(i18n.T(name))
        self.format_combo.clear()
        super().refresh_language()
        self._fill_formats()
