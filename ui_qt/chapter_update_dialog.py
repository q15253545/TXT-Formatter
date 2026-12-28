"""接續更新章節（開啟檔案旁邊的箭頭、或把檔案拖到「接續更新章節」那一區）：新檔的每一章照比對的結果分組，勾選的才加入本文。

分組的判斷在 core/chapter_update.py。模式視窗：按下之後整份本文一次改好（一步復原）。"""

import re
from dataclasses import dataclass

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMenu, QPushButton, QStackedLayout, QVBoxLayout, QWidget

from core.chapter_update import LONGER, MISSING, NEW, SAME

from . import i18n
from .finding_list import TEXT_LEFT, FindingList, Group, row_font
from .theme import FS, ROW, S8, S12, S16, active_tokens
from .widgets import MiddleElidedLabel, ToggleSwitch
from .window_frame import PaperPreview, PreviewSplitter, WindowSize, add_button, dialog_frame

# 使用者按了哪一個
APPLY, APPEND_ALL, OTHER_FILE = "apply", "append_all", "other_file"
REMOVED = "removed"                    # 本文沒有、也沒有章號（簡介、感言）：多半是整理時刪掉的
_GROUPS = ((NEW, "新章節", "接在最後"), (MISSING, "本文缺少", "補回原本的位置"), (LONGER, "新檔較長", "換成新檔的正文"),
           (REMOVED, "可能是整理時刪掉的", "補回原本的位置"), (SAME, "本文已有", "不變"))
_OPEN_FIRST = {MISSING, LONGER}        # 一打開就展開的：要一章一章看的
_COUNT_W, _PLACE_SHARE = 156, 0.27     # 字數、補在哪裡這兩欄多寬
_SHORT_TITLE = re.compile(r"^第\s*[^\s第]{1,12}?\s*[章回節节話话折幕集]")


@dataclass(eq=False)
class ChapterRow:
    index: int                         # 新檔的第幾項
    group: str
    title: str
    after: str | None                  # 補在本文哪一章後面（只有「補回原本的位置」的有；None＝最前面）
    old: int | None                    # 本文、新檔各幾個字
    new: int

    def count_text(self) -> str:
        changed = self.old is not None and self.old != self.new and self.group != NEW
        return (f"{self.old:,} → " if changed else "") + f"{self.new:,} {i18n.T('字')}"

    def place_text(self) -> str:
        """「第36章後面」；沒有章號的寫整個標題。"""
        if self.group not in (MISSING, REMOVED):
            return ""
        if self.after is None:
            return i18n.T("最前面")
        short = _SHORT_TITLE.match(self.after)
        return i18n.T("{}後面").format(short.group() if short else f"「{self.after}」")


def group_of(item: dict) -> str:
    """plan_update 的一筆屬於哪一組。"""
    return REMOVED if item["status"] == MISSING and not item["suggested"] else item["status"]


class ChapterList(FindingList):
    """一章一列：標題、補在哪裡、字數。"""

    ITEM_H = BOX_H = ROW

    def header_note(self, group: Group) -> str:
        what = next(what for key, _name, what in _GROUPS if key == group.key)
        return i18n.T(f"{len(group.items):,} 章，{what}")

    def _paint_text(self, painter, item, top: int, current: bool):
        tokens = active_tokens()
        right = self.viewport().width() - S16
        place = right - _COUNT_W - round(right * _PLACE_SHARE)
        painter.setFont(row_font(self, FS))
        quiet = item.group == SAME
        count = QRect(right - _COUNT_W, top, _COUNT_W, ROW)
        for text, box, align, color in (
                (item.title, QRect(TEXT_LEFT, top, (place if item.place_text() else count.left()) - S8 - TEXT_LEFT, ROW),
                 Qt.AlignmentFlag.AlignLeft, tokens.sub if quiet else tokens.ink),
                (item.place_text(), QRect(place, top, count.left() - S8 - place, ROW), Qt.AlignmentFlag.AlignLeft, tokens.sub),
                (item.count_text(), count, Qt.AlignmentFlag.AlignRight, tokens.sub if quiet else tokens.ink)):
            painter.setPen(QColor(color))
            painter.drawText(box, align | Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, box.width()))


class ChapterUpdateDialog(QDialog):
    def __init__(self, file_name: str, plan: list, new_lines: list, new_rows: list, convert_label: str | None, parent=None):
        """new_rows：新檔每一項標題的行號（跟 plan 的 index 對應），下面預覽那一章的開頭。
        convert_label：新檔跟本文繁簡不同時開關的文字，相同就是 None。"""
        super().__init__(parent)
        self.setWindowTitle("接續更新章節")
        self.choice = None
        self._new_lines, self._new_rows = new_lines, new_rows
        self.rows = [ChapterRow(item["index"], group_of(item), item["title"], item["after"], item["body_count"], item["new_count"])
                     for item in plan]
        self._checked = {item["index"] for item in plan if item["suggested"]}
        has = {row.group for row in self.rows}
        first = _OPEN_FIRST & has or {next((key for key, _name, _what in _GROUPS if key in has), NEW)}
        self._folded = {key for key, _name, _what in _GROUPS} - first

        root, footer = dialog_frame(self, margins=(0, 0, 0, 0))
        root.setSpacing(0)
        file_row = QHBoxLayout()
        file_row.setContentsMargins(S16, S12, S16, S12)
        file_row.setSpacing(S8)
        self.file_label = MiddleElidedLabel(file_name)
        i18n.skip(self.file_label)
        file_row.addWidget(self.file_label)
        self.other_button = QPushButton("換一個檔案…")
        self.other_button.setProperty("ctl", "sm")
        self.other_button.clicked.connect(lambda: self._finish(OTHER_FILE))
        file_row.addWidget(self.other_button)
        file_row.addStretch(1)
        root.addLayout(file_row)

        self.list = ChapterList(self)
        self.list.setAccessibleName("新檔的章節")
        self.list.setMinimumHeight(2 * ROW)
        self.preview = PaperPreview("新檔這一章的開頭")
        self.splitter = PreviewSplitter(self.list, self.preview)
        holder = QWidget()
        self._pages = QStackedLayout(holder)
        self._pages.addWidget(self.splitter)
        self._pages.addWidget(self._build_empty())
        root.addWidget(holder, 1)
        self.convert_toggle = None
        if convert_label:
            self.convert_toggle = ToggleSwitch(convert_label)
            self.convert_toggle.setChecked(True)
            row = QHBoxLayout()
            row.setContentsMargins(S16, S8, S16, S8)
            row.addWidget(self.convert_toggle)
            root.addLayout(row)

        # 認不出章節、或想自己整理時的退路：新檔整份接到最後
        self.append_all_button = add_button(footer, "整份接到最後", lambda: self._finish(APPEND_ALL))
        footer.addStretch(1)
        self.apply_button = add_button(footer, "加入", lambda: self._finish(APPLY), "primary")
        add_button(footer, "取消", self.reject)

        self.list.moved.connect(lambda _item: self._show_preview())
        self.list.tick_requested.connect(self.toggle)
        self.list.group_tick_requested.connect(self.toggle_group)
        self.list.fold_requested.connect(self._on_fold)
        self.list.menu_requested.connect(self._show_menu)
        self._pages.setCurrentIndex(0 if self.rows else 1)
        self._fill(next((row for group in self._groups() if not group.folded for row in group.items), None))
        self._show_preview()
        self._update_button()
        self._size = WindowSize(self, "update", 760, 640)

    @staticmethod
    def _build_empty() -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(S8)
        layout.addStretch(1)
        for text, name in (("新檔案認不出章節", "sectionTitle"), ("可整份接到最後", "stateText")):
            label = QLabel(text)
            label.setObjectName(name)
            layout.addWidget(label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)
        return page

    # ------------------------------------------------------------------ 結果

    def checked(self) -> set:
        return set(self._checked)

    def convert_enabled(self) -> bool:
        return self.convert_toggle is not None and self.convert_toggle.isChecked()

    def _finish(self, choice: str):
        if choice == APPLY and not self._checked:
            return
        self.choice = choice
        self.accept()

    # ------------------------------------------------------------------ 清單

    def _groups(self) -> list:
        """沒有章的組不列。"""
        found = {key: [row for row in self.rows if row.group == key] for key, _name, _what in _GROUPS}
        return [Group(key, name, found[key], key in self._folded) for key, name, _what in _GROUPS if found[key]]

    def _fill(self, current=None, group: str | None = None):
        self.list.set_groups(self._groups(), current, group, self.list.picked() if self.list.many() else ())

    def _on_fold(self, key: str, fold: bool, jump: bool):
        (self._folded.add if fold else self._folded.discard)(key)
        self._fill(self.list.current(), self.list.current_group())
        self.list.reveal_group(key, jump)

    def toggle(self, rows: list):
        """勾選、取消這幾章：有一章沒勾就全部勾起來。"""
        rows = {row.index for row in rows if self.can_tick(row)}
        self._set_ticks(rows, not rows <= self._checked)

    def toggle_group(self, key: str):
        self.toggle([row for row in self.rows if row.group == key])

    def _set_ticks(self, indices, on: bool):
        self._checked = self._checked | set(indices) if on else self._checked - set(indices)
        self.list.refresh_rows()
        self._update_button()

    def _update_button(self):
        """「加入 2 章、更新 1 章」。"""
        longer = sum(1 for row in self.rows if row.index in self._checked and row.group == LONGER)
        added = len(self._checked) - longer
        parts = ([f"加入 {added:,} 章"] if added else []) + ([f"更新 {longer:,} 章"] if longer else [])
        i18n.set_text(self.apply_button, "、".join(parts) or ("尚未勾選" if self.rows else "加入"))
        self.apply_button.setEnabled(bool(parts))

    def _show_preview(self):
        """選到的那一章在新檔裡的開頭；停在分組標題上時是那一組的第一章。"""
        key = self.list.current_group()
        row = self.list.current() if key is None else next(row for row in self.rows if row.group == key)
        if row is None:
            row = self.rows[0] if self.rows else None
        if row is None:
            return
        start = self._new_rows[row.index]
        end = min((each for each in self._new_rows if each > start), default=len(self._new_lines))
        self.preview.show_text(row.title, self._new_lines[start + 1:min(end, start + 1 + 3 * PaperPreview.LINES)])

    def _show_menu(self, key: str, spot):
        """右鍵：勾選、取消勾選選到的那幾章，或整組。"""
        rows = [row for row in (self.rows if key else self.list.picked()) if self.can_tick(row) and (not key or row.group == key)]
        menu = QMenu(self)
        if rows:
            what = "整組" if key else f"選取的 {len(rows):,} 章"
            for name, on in ((f"勾選{what}", True), (f"取消勾選{what}", False)):
                menu.addAction(i18n.T(name)).triggered.connect(
                    lambda _checked=False, on=on: self._set_ticks([row.index for row in rows], on))
        if key:
            folded = key in self._folded
            menu.addAction(i18n.T("展開" if folded else "收合")).triggered.connect(lambda: self._on_fold(key, not folded, False))
        if not menu.isEmpty():
            menu.exec(spot)

    # ------------------------------------------------------------------ 清單來問的

    def can_tick(self, row) -> bool:
        return row.group != SAME

    has_box = can_tick

    def is_ticked(self, row) -> bool:
        return row.index in self._checked

    def group_counts(self, group) -> tuple:
        if group.key == SAME:
            return 0, 0
        return len(group.items), sum(1 for row in group.items if row.index in self._checked)

    def row_pieces(self, row) -> list:
        return [(row.title, "")]

    def row_meta(self, row) -> str:
        return "，".join(part for part in (row.place_text(), row.count_text()) if part)

    def row_tip(self, row) -> str:
        return row.title if row.after is None else row.title + "\n" + i18n.T("補在「{}」後面").format(row.after)

    def wants_tip(self, row) -> bool:
        return row.after is not None

    def row_action(self, _row) -> str:
        return ""

    def row_more(self, _row) -> bool:
        return False

    def item_detail(self, _row):
        return None
