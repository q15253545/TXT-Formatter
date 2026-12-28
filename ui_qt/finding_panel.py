"""一張檢查清單（左欄）：標題列與「選項」、只檢查選取的章、說明行、列表、底列的動作與上一筆／下一筆，還有哪幾筆勾著。

各種檢查共用（非正文 ad_panel.AdPanel、標點 punct_panel.PunctPanel…）：每一種只寫自己的分類、每一列寫什麼、怎麼處理。
檢查結果由主視窗（window_findings.py）從 self.checks 拿來給 show_result；這裡不改本文，要處理哪幾筆用 process_requested 送出去。

本文上的標記（proof_marks.ProofMarks）也問這裡：marks_on(行號)。"""

from bisect import bisect_left, bisect_right

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QSpinBox, QVBoxLayout, QWidget

from . import checks, i18n, icons
from .finding_list import CUT, NEW, FindingList, Group
from .proof_marks import Mark
from .theme import CTL_SM, ICON, S4, S8, S12, S16, S24, active_tokens
from .widgets import (
    FlowLayout, IconButton, MenuButton, Spinner, StayOpenMenu, make_column_foot, make_column_header, menu_heading,
)

_LINE_CHARS = 200          # 一列最多畫幾個字；再長也放不下
_NEAR, _BEFORE = 9, 6      # 改動的地方離行首超過 9 個字：從它前面 6 個字開始寫


class Ticks:
    """哪幾筆勾著（on：Finding 的集合）。重新檢查之後照內容和位置對回去，勾選不會變多：

    - 同樣的字、還在原本那個位置（本文改過就換算）：照舊；
    - 剛才處理掉又復原回來的：照處理之前；
    - 其他同樣的字：看過的每一筆都勾著才勾；
    - 沒看過的：照這一種檢查一開始的規則。但是同一行有一筆同組的沒勾（那一行因為別的修正變了）、整組都取消過的，還是不勾。"""

    def __init__(self):
        self.on: set = set()
        self._gone_places: dict = {}
        self._gone: dict = {}

    def drop(self, items):
        """處理掉、不見了的那幾筆：記下當時勾了沒有，復原回來才對得上。"""
        seen: dict = {}
        for item in items:
            ticked = item in self.on
            self._gone_places[item.content, item.row, item.span] = ticked
            seen[item.content] = seen.get(item.content, True) and ticked
        self._gone.update(seen)
        self.on.difference_update(items)

    def carry(self, old, moves, new, at_first) -> dict:
        """清單從 old 換成 new；moves：old 的行號現在在哪裡；at_first(一筆, 到目前為止勾著的)：沒看過的要不要勾。
        回傳 {舊的一筆: 新的同一筆}。"""
        same = set(new)                    # 只是換了篩選：還是同一批
        pairs = {item: item for item in old if item in same}
        places: dict = {}                  # 同樣的字、同一行可能不只一筆：一筆對一筆，不能後面的蓋掉前面的
        for item in new:
            if item not in pairs:
                places.setdefault((item.content, item.row, item.span), []).append(item)
        lost, seen = [], {}
        for item in old:
            if item in pairs:
                continue
            place = item.content, moves.now(item.row), item.span
            matches = places.get(place)
            if matches is None:
                lost.append(item)
            else:
                pairs[item] = matches.pop(0)
                if not matches:
                    del places[place]
        if places:
            for item in old:
                seen[item.content] = seen.get(item.content, True) and item in self.on
        on = {match for item, match in pairs.items() if item in self.on}
        refused = self._refused(old, moves) if places else None
        for place, item in [(place, item) for place, items in places.items() for item in items]:
            known = self._gone_places.get(place)
            if known is None:
                known = seen.get(item.content, self._gone.get(item.content))
            if at_first(item, on) and not refused(item) if known is None else known:
                on.add(item)
        self.drop(lost)
        self.on = on
        return pairs

    def _refused(self, old, moves):
        """回傳「這一筆是不是使用者不要的」：原本那幾行有同組的沒勾，或那一組一筆都沒勾。"""
        rows, wanted = {}, set()           # 組 → 沒勾的在第幾行（掃描時的）；有勾的組
        for item in old:
            if item in self.on:
                wanted.add(item.group)
            else:
                rows.setdefault(item.group, []).append(item.row)
        for each in rows.values():
            each.sort()

        def refused(item) -> bool:
            unticked = rows.get(item.group)
            if unticked is None:
                return False
            first, last = moves.origin(item.row)
            index = bisect_left(unticked, first)
            return item.group not in wanted or index < len(unticked) and unticked[index] <= last
        return refused


class ConditionSpin(QSpinBox):
    """分類標題下面的數字框：Enter 套用、Esc 放棄，都回到清單。"""

    finished = Signal()

    def __init__(self, name: str, least: int, most: int, parent=None):
        super().__init__(parent)
        self.setRange(least, most)
        self.setKeyboardTracking(False)          # 打完才算，打到一半的數字不套用
        self.setProperty("ctl", "sm")
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setFixedWidth(S24 + CTL_SM + S4)
        self.setAccessibleName(name)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()                       # 不讓視窗的 Esc 先處理
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.lineEdit().setText(self.textFromValue(self.value()))
        else:
            super().keyPressEvent(event)
            if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return
        event.accept()                           # Qt 的數字框不收 Enter：會再傳給清單，變成「到本文」
        self.finished.emit()


class _MessageLayout(FlowLayout):
    """說明行：一句話、一顆按鈕。放得下時按鈕靠右；清單窄、放不下就換到下一行，對齊那句話的字。"""

    def _do_layout(self, rect, test_only: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        said, *button = self._visible_items()
        size = said.sizeHint().boundedTo(QSize(area.width(), said.sizeHint().height()))
        height = size.height()
        places = [(said, QRect(area.topLeft(), size))]
        if button:
            own = button[0].sizeHint()
            if size.width() + S8 + own.width() <= area.width():
                height = max(height, own.height())
                places = [(said, QRect(area.x(), area.y() + (height - size.height()) // 2, size.width(), size.height())),
                          (button[0], QRect(QPoint(area.x() + area.width() - own.width(), area.y() + (height - own.height()) // 2), own))]
            else:
                places.append((button[0], QRect(QPoint(area.x() + ICON + S8, area.y() + height + S4), own)))
                height += S4 + own.height()
        if not test_only:
            for item, place in places:
                item.setGeometry(place)
        return margins.top() + height + margins.bottom()


class _ScopeChip(MenuButton):
    """只檢查選取的章，點了取消：帶選單的按鈕那個樣子，箭頭換成 ✕。"""

    _ARROW = "x"

    def __init__(self, text: str):
        super().__init__(text)
        self.setProperty("ctl", "xs")


class FindingPanel(QWidget):
    """子類別要給的：下面幾個大寫的，和「每一種清單自己寫的」那一段的函式。"""

    KIND = ""                          # checks 的種類
    TITLE = ""
    UNIT = "筆"
    NOTHING = ""                       # 一筆都沒有時寫什麼
    MAIN_DONE = ""                     # 主要的處理完、只剩其他組時寫什麼
    FOLDED = frozenset()               # 一開始收合的組
    SORTS = (("text", "本文順序"),)
    SCOPED = True                      # 選項有沒有「只檢查選取的 N 章」

    shown = Signal(object)             # 目前這一筆換了，本文跳過去；None＝沒有
    text_requested = Signal()          # Enter、點兩下：焦點到本文
    process_requested = Signal(list)   # 處理這幾筆
    marks_changed = Signal()           # 本文上的標記要重畫
    settings_changed = Signal()        # 檢查的類型、條件變了：要重新檢查
    scope_requested = Signal(bool)     # 只檢查選取的章：開、關
    skip_requested = Signal(list)      # 這本書不再提示這幾筆
    unskip_requested = Signal()
    next_requested = Signal(str)       # 下一項：打開哪一張清單

    def __init__(self, parent=None):
        super().__init__(parent)
        # 主視窗給的：第幾行在哪一章、目錄選了幾章、下一項是（代號, 名稱）
        self.chapter_at = lambda _row: ""
        self.selected_chapters = lambda: 0
        self.next_panel = lambda: ("", "")
        self.ticks = Ticks()
        self.failed = False
        self._result = None            # 列著的是哪一份結果（可能剛過期）
        self._whole: list = []         # 這份結果還在的每一筆（處理掉的已經拿掉）
        self._cut: dict = {}           # 跨出範圍、切過的 → 原本那一筆
        self._displaced: list = []     # 沒勾、但是那一行因為別筆的處理變了：重新檢查好之前不列，那時也不能變成勾好
        self._items: list = []         # 列在清單上的
        self._by_row: dict | None = None         # 掃描時的行號 → 那一行的幾筆；用到才建
        self._counts: dict = {}        # 組 → （有勾選框的, 勾了的）
        self._scope = None             # （行的範圍, 幾章）；None＝整本
        self._pairs: dict = {}         # 上一份結果的一筆 → 現在的同一筆
        self._folded = set(self.FOLDED)
        self._folded_by_user: set = set()        # 使用者自己收合的：上一筆／下一筆跳過
        self._sort = self.SORTS[0][0]
        self._menu = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header, header_layout = make_column_header(self.TITLE)
        self.options_button = MenuButton("選項")
        self.options_button.setProperty("ctl", "sm")
        self._options_menu = StayOpenMenu(self.options_button)
        self._options_menu.setToolTipsVisible(True)
        self._options_menu.aboutToShow.connect(self._fill_options)
        self.options_button.setMenu(self._options_menu)
        for button in self.header_buttons():
            header_layout.addWidget(button)
        header_layout.addWidget(self.options_button)
        outer.addWidget(header)

        # 只檢查選取的章時寫在標題下面，點了取消。類型、排序這些設定只在「選項」前面加點
        self._scope_row = QWidget()
        scope_row = QHBoxLayout(self._scope_row)
        scope_row.setContentsMargins(S12, 0, S12, S8)
        self.scope_chip = _ScopeChip("")
        self.scope_chip.clicked.connect(lambda: self.scope_requested.emit(False))
        scope_row.addWidget(self.scope_chip)
        scope_row.addStretch(1)
        outer.addWidget(self._scope_row)

        self._message = QWidget()
        policy = self._message.sizePolicy()
        policy.setHeightForWidth(True)
        self._message.setSizePolicy(policy)
        line = _MessageLayout(self._message)
        line.setContentsMargins(S16, 0, S12, S8)
        said = QWidget()
        row = QHBoxLayout(said)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(S8)
        self._spinner = Spinner()
        self._message_icon = QLabel()
        self._message_label = QLabel()
        self._message_button = QPushButton()
        self._message_button.setProperty("ctl", "xs")
        self._message_button.clicked.connect(lambda: self._message_action())
        row.addWidget(self._spinner)
        row.addWidget(self._message_icon)
        row.addWidget(self._message_label, 1)
        line.addWidget(said)
        line.addWidget(self._message_button)
        outer.addWidget(self._message)
        self._message_action = lambda: None

        self._empty = QWidget()
        box = QVBoxLayout(self._empty)
        box.setContentsMargins(S24, S24, S24, S24)
        box.setSpacing(S12)
        line = QHBoxLayout()
        line.setSpacing(S8)
        line.addStretch(1)
        self._empty_icon = QLabel()
        line.addWidget(self._empty_icon)
        self._empty_label = QLabel()
        line.addWidget(self._empty_label)
        line.addStretch(1)
        box.addLayout(line)
        self._empty_note = QLabel()
        self._empty_note.setObjectName("fileLabel")
        self._empty_note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(self._empty_note)
        self._empty_button = QPushButton()
        self._empty_button.clicked.connect(lambda: self._empty_action())
        box.addWidget(self._empty_button, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addWidget(self._empty)
        self._empty_action = lambda: None

        self.list = FindingList(self)
        self.list.setAccessibleName(self.TITLE)
        self.list.moved.connect(self._on_moved)
        self.list.opened.connect(self.text_requested.emit)
        self.list.tick_requested.connect(self.toggle)
        self.list.group_tick_requested.connect(self.toggle_group)
        self.list.fold_requested.connect(self._on_fold)
        self.list.act_requested.connect(lambda item: self.process_requested.emit([item]))
        self.list.more_requested.connect(self._show_more)
        self.list.delete_requested.connect(self._on_delete_key)
        self.list.menu_requested.connect(self._show_menu)
        outer.addWidget(self.list, 1)

        self.foot, foot = make_column_foot()
        self.run_button = QPushButton()
        self.run_button.setObjectName("strong")
        self.run_button.setProperty("ctl", "sm")
        self.run_button.clicked.connect(lambda: self.process_requested.emit(self.ticked()))
        foot.addWidget(self.run_button, 1)
        self._steps = QWidget()
        steps = QHBoxLayout(self._steps)
        steps.setContentsMargins(0, 0, 0, 0)
        steps.setSpacing(0)
        self.previous_button = IconButton("chevron-left", f"上一{self.UNIT}（Shift+F8）", ctl="sm")
        self.previous_button.clicked.connect(lambda: self.step(-1))
        self.next_button = IconButton("chevron-right", f"下一{self.UNIT}（F8）", ctl="sm")
        self.next_button.clicked.connect(lambda: self.step(1))
        self.position_label = QLabel()
        self.position_label.setObjectName("footerLabel")
        self.position_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.position_label.setMinimumWidth(CTL_SM + S16)
        i18n.skip(self.position_label)
        for widget in (self.previous_button, self.position_label, self.next_button):
            steps.addWidget(widget)
        foot.addWidget(self._steps, 0, Qt.AlignmentFlag.AlignRight)       # 沒有主要按鈕時照樣靠右
        outer.addWidget(self.foot)
        self._rebuild()

    # ------------------------------------------------------------------ 每一種清單自己寫的

    def header_buttons(self) -> list:
        """標題列上「選項」左邊的按鈕。"""
        return []

    def ticked_at_first(self, item) -> bool:
        """第一次看到的一筆要不要先勾好。"""
        return False

    def can_tick(self, item) -> bool:
        """程式能自己處理的才有勾選框。"""
        return item.auto

    def has_box(self, item) -> bool:
        """有沒有勾選框；有、但現在不能勾的（can_tick 是 False）畫成停用。"""
        return self.can_tick(item)

    def item_detail(self, item) -> QWidget | None:
        """目前這一筆下面展開的內容（高度固定的元件）。每次換到這一筆都重新做一個，清單會負責丟掉。"""
        return None

    def clip(self, items, spans) -> list:
        """只檢查選取的章：spans（排好、不重疊）裡的留下（同一個物件），跨出去的切成新的。"""
        starts = [start for start, _end in spans]
        return [item for item in items if (index := bisect_right(starts, item.row) - 1) >= 0 and item.end < spans[index][1]]

    def sort_key(self, item):
        """「選項」的排序不是本文順序時，照什麼排（同樣的再照本文順序）。"""
        return 0

    def group_extra(self, key: str) -> QWidget | None:
        """某一組標題下面的條件列。"""
        return None

    def keeps_header(self, key: str) -> bool:
        """0 筆時標題也要在的組：條件在它下面，標題不見就改不回來。"""
        return False

    def row_action(self, item) -> str:
        """選取列上的小按鈕。"""
        return ""

    def row_more(self, item) -> bool:
        """小按鈕旁邊要不要箭頭：這一筆還有別的做法（fill_more）。"""
        return False

    def fill_more(self, menu: QMenu, item):
        """箭頭的選單裡，小按鈕那個動作和「這本書不再提示」中間的。"""

    def run_label(self, items: list) -> str:
        """底列的主要按鈕。"""
        return f"處理 {len(items):,} {self.UNIT}"

    def note(self, item) -> tuple:
        """（旁註的字, 旁註按鈕的字, 紅章的一個字）。"""
        return item.label, "", ""

    def note_row(self, item) -> int:
        """旁註寫在哪一行，選到這一筆時本文也跳到這一行（掃描時的行號）。"""
        return item.row

    def marked_rows(self, item):
        """本文上要標哪幾行（掃描時的行號）。"""
        return range(item.row, item.end + 1)

    def new_volumes(self, items):
        """處理之後目錄上要當成卷的是哪幾行（掃描時的行號）。"""
        return ()

    def mark_style(self, item) -> str:
        """勾選的那一筆在本文上怎麼畫（proof_marks 的樣式）。"""
        return Mark.CUT

    def mark_spans(self, item) -> tuple:
        """標在那一行的哪幾段（起, 迄）；空的是整行。"""
        return (item.span,) if item.span else ()

    def narrowed(self) -> bool:
        """「選項」裡有會讓清單少列的設定（關掉幾種類型…）：按鈕前面加點。"""
        return False

    def fill_options(self, menu: QMenu):
        """「選項」選單裡，範圍和排序以外的。"""

    def message(self) -> tuple | None:
        """清單最上面的說明行：（圖示, 顏色 token, 文字, 按鈕, 按了做什麼）；沒有是 None。"""
        if self.MAIN_DONE and not any(item.group in checks.COUNTED[self.KIND] for item in self._whole):
            return self._with_next("check", "ok", self.MAIN_DONE)
        return None

    def empty_state(self) -> tuple:
        """一筆都沒有時：同 message()，圖示可以是空的；第六個是下面一行說明，可以不給。"""
        if self._scope is not None:
            return "check", "ok", f"選取的 {self._scope[1]:,} 章沒有要處理的", "檢查全書", lambda: self.scope_requested.emit(False)
        return self._with_next("check", "ok", self.NOTHING)

    def _with_next(self, icon: str, color: str, text: str) -> tuple:
        key, name = self.next_panel()
        return icon, color, text, f"下一項：{name}" if key else "", lambda: self.next_requested.emit(key)

    # ------------------------------------------------------------------ 換結果

    def focus_target(self) -> QWidget:
        """打開清單、按 F6 時焦點放哪裡。"""
        return self.list

    def show_result(self, result, scope: tuple | None = None):
        """換成這份結果、這個範圍（scope：（行的範圍, 幾章），None＝整本）；勾選、選到的那一筆、捲到的位置都對回去。"""
        old = self._whole + list(self._cut) + self._displaced
        moves = (self._result or result).moves
        if result is not self._result:
            self._displaced = []
        self._result, self._scope, self.failed = result, scope, False
        self._whole, self._cut = result.items, {}
        if result.moves.changed():         # 已經過期的（剛改過不再提示的）：處理掉的不能又冒出來
            self._whole = [item for item in self._whole if self._still_there(item)]
        self._items = self._in_scope()
        cut = self._cut
        self._pairs = pairs = self.ticks.carry(old, moves, self._whole + list(cut), lambda item, on: (
            cut[item] in on if item in cut else self.ticked_at_first(item)))
        self._rebuild(pairs.get(self.list.current()), [pairs[item] for item in self._picked_now() if item in pairs])

    def _picked_now(self) -> list:
        return self.list.picked() if self.list.many() else []

    def _in_scope(self) -> list:
        """這份結果裡列在清單上的；跨出範圍的切過，記在 _cut。"""
        if self._scope is None:
            return list(self._whole)
        kept = self.clip(self._whole, self._scope[0])
        known = set(self._whole)
        if any(item not in known for item in kept):
            by_row = {}
            for item in self._whole:
                by_row.setdefault(item.group, []).append(item)
            for item in kept:
                if item not in known:
                    self._cut[item] = next(whole for whole in by_row[item.group]
                                           if whole.row <= item.row and item.end <= whole.end)
        return kept

    def result(self):
        """列著的是哪一份結果；還沒有是 None。"""
        return self._result

    def scope(self) -> tuple | None:
        return self._scope

    def clear(self):
        """關檔、換書：上一本的都不要了。"""
        self.ticks = Ticks()
        self._result, self._scope, self.failed = None, None, False
        self._whole, self._cut, self._items, self._pairs, self._displaced = [], {}, [], {}, []
        self._rebuild()

    def show_failed(self):
        self.clear()
        self.failed = True
        self._show_texts()

    def take_out(self, items):
        """剛處理掉的：先從清單拿掉，不等重新檢查；選到原本位置的下一筆。同一行在別組的那一筆也一起不見。"""
        order = [item for group in self.list.groups if not group.folded for item in group.items]
        done = set(items)
        done.update(self._cut[item] for item in items if item in self._cut)
        gone = [item for item in self._whole + list(self._cut) if item in done or not self._still_there(item)]
        first = next((index for index, item in enumerate(order) if item in done), 0)
        self._displaced += [item for item in gone if item not in done and item not in self.ticks.on]
        self.ticks.drop(gone)
        lost = set(gone)
        self._whole = [item for item in self._whole if item not in lost]
        self._cut = {item: whole for item, whole in self._cut.items() if item not in lost}
        self._items = [item for item in self._items if item not in lost]
        after = next((item for item in order[first:] if item not in lost), None)
        if after is None:
            after = next((item for item in reversed(order[:first]) if item not in lost), None)
        self._rebuild(after)
        if after is not None:
            self.list.choose(after)
        self.shown.emit(after)

    def _still_there(self, item) -> bool:
        """本文換過之後，這一筆的每一行都還在、還連在一起。"""
        first = self.row_now(item)
        return first is not None and self._result.moves.now(item.end) == first + item.end - item.row

    def same_now(self, items) -> list:
        """上一份結果的這幾筆，在現在這一份是哪幾筆；對不上的不算。"""
        return [self._pairs[item] for item in items if item in self._pairs]

    def row_now(self, item) -> int | None:
        """這一筆現在在第幾行（掃描之後本文可能改過）；那一行不見了是 None。"""
        return self._result.moves.now(item.row)

    def row_near(self, item) -> int:
        """這一筆現在在本文的哪一行（note_row）；那一行不見了就是前面最近的。"""
        return self._result.moves.near(self.note_row(item))

    # ------------------------------------------------------------------ 分組、筆數

    def _rebuild(self, current=None, picked=()):
        by_group: dict = {}
        for item in self._items:
            by_group.setdefault(item.group, []).append(item)
        if self._sort != self.SORTS[0][0]:
            for items in by_group.values():
                items.sort(key=lambda item: (self.sort_key(item), item.row, item.end))
        groups = [Group(key, name, by_group.get(key, []), key in self._folded, self.group_extra(key))
                  for key, name in checks.GROUPS[self.KIND] if key in by_group or self.keeps_header(key)] if self._result else []
        self.list.set_groups(groups, current, self.list.current_group(), picked)
        self._by_row = None
        self._recount()

    def _recount(self):
        """勾選變了：各組的數字、按鈕、說明。"""
        self._counts = {}
        ticked = 0
        for group in self.list.groups:
            on = sum(item in self.ticks.on and self.can_tick(item) for item in group.items)
            self._counts[group.key] = sum(map(self.has_box, group.items)), on
            ticked += on
        items = self.ticked() if ticked else []
        able = any(count for count, _on in self._counts.values())
        i18n.set_text(self.run_button, self.run_label(items) if items else "尚未勾選")
        self.run_button.setEnabled(bool(items))
        self.run_button.setVisible(able)
        self._show_position()
        self._show_texts()
        self.list.refresh_rows()
        self.marks_changed.emit()

    def group_counts(self, group) -> tuple:
        return self._counts.get(group.key, (0, 0))

    def _every(self) -> list:
        """上一筆／下一筆算進去的：要處理的那幾組，加上展開來看的其他組。"""
        counted = checks.COUNTED[self.KIND]
        return [item for group in self.list.groups if group.key in counted or not group.folded for item in group.items]

    def _show_position(self):
        every = self._every()
        current = self.list.current()
        at = every.index(current) + 1 if current in every else 0
        self.position_label.setText(f"{at:,} / {len(every):,}" if at else f"– / {len(every):,}")
        self._steps.setVisible(bool(every))

    # ------------------------------------------------------------------ 勾選

    def is_ticked(self, item) -> bool:
        return item in self.ticks.on

    def ticked(self) -> list:
        """會被處理的：列在清單上（收合的組也算）、勾著的。被類型、範圍篩掉的不在這裡。"""
        return [item for item in self._items if item in self.ticks.on and self.can_tick(item)]

    def set_ticked(self, items, on: bool):
        if on:
            self.ticks.on.update(item for item in items if self.can_tick(item))
        else:
            self.ticks.on.difference_update(items)
        self._recount()

    def toggle(self, items):
        """空白鍵、點勾選框：全部都勾著就取消，不然全部勾起來。"""
        if items:
            self.set_ticked(items, not all(item in self.ticks.on for item in items))

    def toggle_group(self, key: str):
        able = [item for item in self.list.groups[self.list.group_index(key)].items if self.can_tick(item)]
        self.toggle(able)

    # ------------------------------------------------------------------ 目前這一筆

    def current(self):
        return self.list.current()

    def _on_moved(self, item):
        self._show_position()
        self.shown.emit(item)
        self.marks_changed.emit()

    def choose(self, item):
        """選到這一筆：收合的組打開，列表捲過去，本文也過去。"""
        if item.group in self._folded:
            self._fold(item.group, False)
        self.list.choose(item)
        self._on_moved(item)

    def let_go(self) -> bool:
        """Esc：先清掉多選、再清掉目前這一筆；都沒有回傳 False。"""
        if self.list.many():
            self.list.drop_picks()
            return True
        if self.list.current() is not None:
            self.list.choose(None)
            self._on_moved(None)
            return True
        return False

    def step(self, direction: int, reading_row: int | None = None) -> bool:
        """下一筆（1）、上一筆（-1），到底繞回；還沒選過時從 reading_row（本文正在看的那一行）往後、往前找。
        使用者自己收合的組跳過，一開始就收合的會走進去並展開。沒有下一筆回傳 False。"""
        every = self._every()
        walk = [item for item in every if item.group not in self._folded_by_user] or every
        if not walk:
            return False
        group, current = self.list.current_group(), self.list.current()
        order = [key for key, _name in checks.GROUPS[self.KIND]]
        if group is not None:              # 停在分類標題上：下一筆是那一組的第一筆，上一筆是前一組的最後一筆
            here = order.index(group)
            index = (next((i for i, item in enumerate(walk) if order.index(item.group) >= here), 0) if direction > 0
                     else next((i for i in range(len(walk) - 1, -1, -1) if order.index(walk[i].group) < here), len(walk) - 1))
        elif current in walk:
            index = (walk.index(current) + direction) % len(walk)
        else:
            row = reading_row if reading_row is not None else 0
            index = (next((i for i, item in enumerate(walk) if self.row_near(item) >= row), 0) if direction > 0
                     else next((i for i in range(len(walk) - 1, -1, -1) if self.row_near(walk[i]) <= row), len(walk) - 1))
        self.choose(walk[index])
        return True

    def _on_delete_key(self):
        items = [item for item in self.list.picked() if self.can_tick(item)]
        if items:
            self.process_requested.emit(items)

    # ------------------------------------------------------------------ 收合、排序（記住）

    def _fold(self, key: str, fold: bool):
        for known in (self._folded, self._folded_by_user):
            known.add(key) if fold else known.discard(key)
        self._rebuild(self.list.current(), self._picked_now())

    def _on_fold(self, key: str, fold: bool, jump: bool):
        self._fold(key, fold)
        if any(group.key == key for group in self.list.groups):        # 類型剛關掉、還沒重新檢查好時，標題可能就此拿掉
            self.list.reveal_group(key, jump)

    def set_sort(self, sort: str):
        self._sort = sort
        self._rebuild(self.list.current(), self._picked_now())

    def state(self) -> dict:
        """要記住的：收合、排序。"""
        return {"folded": sorted(self._folded), "folded_by_user": sorted(self._folded_by_user), "sort": self._sort}

    def restore(self, state):
        if not isinstance(state, dict):
            return
        known = {key for key, _name in checks.GROUPS[self.KIND]}
        for name, target in (("folded", self._folded), ("folded_by_user", self._folded_by_user)):
            if isinstance(state.get(name), list):
                target.clear()
                target.update(key for key in state[name] if key in known)
        if state.get("sort") in dict(self.SORTS):
            self._sort = state["sort"]
        self._rebuild(self.list.current())

    # ------------------------------------------------------------------ 說明行、空的狀態、選項的點

    def _show_texts(self):
        busy = self._result is None and not self.failed
        state = message = None
        if self.failed and self._result is None:
            state = "triangle-alert", "warn", "檢查沒有完成", "", lambda: None
        elif not busy:
            if self._items:
                message = self.message()
            else:
                state = self.empty_state()
        self._spinner.setVisible(busy)
        self._message.setVisible(busy or message is not None)
        self._message_icon.setVisible(message is not None)
        if busy:
            self._write(self._message_label, "檢查中", "fileLabel")
            self._message_button.hide()
        if message is not None:
            self._message_action = self._fill_line(message, self._message_icon, self._message_label, self._message_button)
        self._empty.setVisible(state is not None)
        if state is not None:
            self._empty_action = self._fill_line(state[:5], self._empty_icon, self._empty_label, self._empty_button)
            i18n.set_text(self._empty_note, state[5] if len(state) > 5 else "")
            self._empty_note.setVisible(len(state) > 5)
        self._show_settings()

    @staticmethod
    def _write(label: QLabel, text: str, name: str):
        i18n.set_text(label, text)
        if label.objectName() != name:
            label.setObjectName(name)
            label.style().unpolish(label)
            label.style().polish(label)

    @classmethod
    def _fill_line(cls, content: tuple, icon: QLabel, label: QLabel, button: QPushButton):
        name, color, text, action, slot = content
        if name:
            icon.setPixmap(icons.make_icon(name, getattr(active_tokens(), color), ICON).pixmap(ICON, ICON))
        icon.setVisible(bool(name))
        cls._write(label, text, {"ok": "okLabel", "warn": "warnLabel", "ink": "columnTitle"}[color])
        i18n.set_text(button, action)
        button.setVisible(bool(action))
        return slot

    def _show_settings(self):
        """選項不是預設的加點；只檢查選取的章時寫出來（不記住、忘了關會漏看很多，所以不只是一個點）。"""
        self.options_button.set_marked(self.narrowed() or self._sort != self.SORTS[0][0])
        self._scope_row.setVisible(self._scope is not None)
        if self._scope is not None:
            i18n.set_text(self.scope_chip, f"只檢查 {self._scope[1]:,} 章")
            self.scope_chip.setAccessibleName(i18n.T(f"取消：只檢查 {self._scope[1]:,} 章"))

    # ------------------------------------------------------------------ 選項、右鍵

    def _fill_options(self):
        """每次打開重新建：選了幾章、類型都是當下的。"""
        menu = self._options_menu
        menu.clear()
        if self.SCOPED:
            chapters = self._scope[1] if self._scope is not None else self.selected_chapters()
            scope = menu.addAction(i18n.T(f"只檢查選取的 {chapters:,} 章"))
            scope.setCheckable(True)
            scope.setChecked(self._scope is not None)
            scope.setEnabled(self._scope is not None or chapters > 0)
            scope.triggered.connect(lambda on: self.scope_requested.emit(on))
            menu.addSeparator()
        self.fill_options(menu)
        if len(self.SORTS) > 1:
            menu.addSeparator()
            menu_heading(menu, i18n.T("排序"))
            self.add_choices(menu, self.SORTS, lambda: self._sort, self.set_sort)
        skipped = len(self._result.found) - len(self._result.items) if self._result is not None else 0
        if skipped:
            menu.addSeparator()
            menu.addAction(i18n.T(f"重新列出不再提示的 {skipped:,} {self.UNIT}")).triggered.connect(lambda: self.unskip_requested.emit())

    @staticmethod
    def add_choices(menu: QMenu, choices, current, choose) -> list:
        """只能選一個的一組：選了別的，打勾跟著換（選單不關）。回傳那幾個項目。"""
        actions = {}

        def pick(key):
            choose(key)
            for each, action in actions.items():
                action.setChecked(each == current())

        for key, name in choices:
            action = menu.addAction(i18n.T(name))
            action.setCheckable(True)
            action.setChecked(key == current())
            action.triggered.connect(lambda _checked=False, key=key: pick(key))
            actions[key] = action
        return list(actions.values())

    @staticmethod
    def add_types(menu: QMenu, choices, checked, changed):
        """可以勾好幾個的類型，最上面「全部」一次全選或全不選。choices：（代號, 名稱, 說明），只給字的是中間的小標題；
        checked()：勾了哪幾個；changed(集合)：使用者改了。"""
        actions = {}
        everything = menu.addAction(i18n.T("全部"))
        everything.setCheckable(True)

        def show():
            on = checked()
            for key, action in actions.items():
                action.setChecked(key in on)
            everything.setChecked(len(on) == len(actions))

        def flip(key=None):
            on = set(checked())
            if key is None:
                on = set() if len(on) == len(actions) else set(actions)
            else:
                on ^= {key}
            changed(on)
            show()

        everything.triggered.connect(lambda: flip())
        for choice in choices:
            if isinstance(choice, str):
                menu_heading(menu, i18n.T(choice))
                continue
            key, name, hint = choice
            action = menu.addAction(i18n.T(name))
            action.setCheckable(True)
            action.setToolTip(i18n.T(hint))
            action.triggered.connect(lambda _checked=False, key=key: flip(key))
            actions[key] = action
        show()

    def menu_shown(self) -> bool:
        """右鍵選單開著：它記著按到的那幾筆，清單先不換。"""
        return self._menu is not None

    def _show_menu(self, key: str, spot):
        menu = QMenu(self)
        self._menu = menu
        menu.aboutToHide.connect(self._on_menu_hidden)
        if key:
            group = self.list.groups[self.list.group_index(key)]
            if self._counts[key][0]:
                menu.addAction("勾選整組").triggered.connect(lambda: self.set_ticked(group.items, True))
                menu.addAction("取消勾選整組").triggered.connect(lambda: self.set_ticked(group.items, False))
                menu.addSeparator()
            menu.addAction("展開\t→" if group.folded else "收合\t←").triggered.connect(
                lambda: self._on_fold(key, not group.folded, False))
        else:
            self._fill_item_menu(menu, self.list.picked())
        i18n.retranslate(menu)
        menu.popup(spot)

    def _fill_item_menu(self, menu: QMenu, items: list):
        able = [item for item in items if self.can_tick(item)]
        if able:
            count = f"{len(able):,} {self.UNIT}"
            menu.addAction(f"勾選選取的 {count}").triggered.connect(lambda: self.set_ticked(able, True))
            menu.addAction(f"取消勾選選取的 {count}").triggered.connect(lambda: self.set_ticked(able, False))
            menu.addSeparator()
        if len(items) == 1 and self.row_action(items[0]):
            menu.addAction(self.row_action(items[0])).triggered.connect(lambda: self.process_requested.emit(items))
            menu.addSeparator()
        menu.addAction("到本文這一行\tEnter").triggered.connect(self.text_requested.emit)
        menu.addAction("這本書不再提示" if len(items) == 1 else f"這本書不再提示這 {len(items):,} {self.UNIT}").triggered.connect(
            lambda: self.skip_requested.emit([self._cut.get(item, item) for item in items]))

    def _show_more(self, item):
        """小按鈕旁邊的箭頭。"""
        self._menu = menu = QMenu(self)
        menu.aboutToHide.connect(self._on_menu_hidden)
        menu.addAction(self.row_action(item)).triggered.connect(lambda: self.process_requested.emit([item]))
        self.fill_more(menu, item)
        menu.addSeparator()
        menu.addAction("這本書不再提示").triggered.connect(lambda: self.skip_requested.emit([self._cut.get(item, item)]))
        i18n.retranslate(menu)
        menu.popup(self.list.more_spot())

    def _on_menu_hidden(self):
        menu, self._menu = self._menu, None
        if menu is not None:
            menu.deleteLater()             # 按下去的動作在這之後才送出，deleteLater 會等它做完

    # ------------------------------------------------------------------ 每一列寫什麼（FindingList 來問）

    def row_pieces(self, item) -> list:
        """內容那一行：整行要刪的照原文；刪一段、換字的劃出那一段，從改動的附近開始寫。"""
        if item.span is None:
            line = next((line for line in item.text.split("\n") if line.strip()), item.text)
            return [(" ".join(line.split())[:_LINE_CHARS], "")]
        return self.near(item.text, *item.span, (item.text[slice(*item.span)][:_LINE_CHARS], CUT), (item.fix or "", NEW))

    @classmethod
    def near(cls, line: str, start: int, end: int, *changed) -> list:
        """行裡 start～end 換成 changed 那幾段；改動離行首太遠時前面截掉。"""
        return cls.near_all(line, [(start, end, changed)])

    @staticmethod
    def near_all(line: str, places: list) -> list:
        """行裡好幾處一起寫：places 是 [(起, 迄, 換成哪幾段)]，由左到右。只有第一處前面會截掉。"""
        start = places[0][0]
        lead = min(start, len(line) - len(line.lstrip()))
        first = start - _BEFORE if start > lead + _NEAR else lead
        pieces, cursor = [("…", "")] if first > lead else [], first
        for start, end, changed in places:
            if start > first + _LINE_CHARS:
                break
            pieces += [(line[cursor:start], ""), *changed]
            cursor = end
        pieces.append((line[cursor:cursor + _LINE_CHARS], ""))
        if pieces[0] == ("…", ""):
            pieces[:2] = [("…" + pieces[1][0], "")]
        return [(text.replace("\n", " ↵ ").replace("\t", " "), kind) for text, kind in pieces if text] or [("", "")]

    def row_meta(self, item) -> str:
        """第二行：種類、幾行、補充、在哪一章。"""
        lines = item.end - item.row + 1
        parts = [i18n.T(item.label), i18n.T(f"{lines:,} 行") if lines > 1 else "", i18n.T(item.note),
                 self.chapter_at(self.row_near(item))]
        return "，".join(part for part in parts if part)

    def row_tip(self, item) -> str:
        return item.text.strip()

    def wants_tip(self, item) -> bool:
        """第一行沒有截掉也要滑鼠提示的（第二行放不下的說明）。"""
        return False

    # ------------------------------------------------------------------ 本文上的標記（ProofMarks 來問）

    def has_marks(self) -> bool:
        """本文右側要不要讓出旁註欄：還沒算好時先留著，算好才知道一筆都沒有。勾選、收合不影響，不然本文會一直重新折行。"""
        return bool(self._whole) or self._result is None and not self.failed

    def marks_on(self, row: int) -> list:
        """本文現在的第 row 行（0 起算）有哪幾筆；重新檢查好之前跟著原本的行走。"""
        if self._result is None or not self._items:
            return []
        if self._by_row is None:
            self._by_row = {}
            for item in self._items:
                for each in self.marked_rows(item):
                    self._by_row.setdefault(each, []).append(item)
        then = self._result.moves.then(row)
        return [mark for item in self._by_row.get(then, ()) if (mark := self._mark(item, then)) is not None]

    def _mark(self, item, row: int) -> Mark | None:
        """這一筆在第 row 行（掃描時的行號）怎麼標；那一行不用標是 None。"""
        on = item in self.ticks.on or not self.can_tick(item)
        text, button, stamp = self.note(item) if row == self.note_row(item) else ("", "", "")
        return Mark(self, item, item.text.split("\n")[row - item.row], self.mark_style(item) if on else Mark.MAYBE,
                    self.mark_spans(item), on, item is self.list.current(), text, button, stamp)

    # ------------------------------------------------------------------ 主題、繁簡

    def refresh_texts(self):
        """說明行、空的狀態（「下一項」跟著其他檢查的筆數走）。"""
        self._show_texts()

    def refresh_theme(self):
        self._show_texts()

    def refresh_language(self):
        """列表是自己畫的、數字會變的文字：切換繁簡時重寫。"""
        for group in self.list.groups:
            if group.extra is not None:
                i18n.retranslate(group.extra)
        self.list.drop_detail()
        self._recount()
