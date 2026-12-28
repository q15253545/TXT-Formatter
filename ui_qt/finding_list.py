"""檢查清單的列表：分類標題（固定在上下緣）＋每一筆兩行，全部自己畫，只畫看得到的，幾萬筆也一樣快。

只管「怎麼顯示、怎麼操作」：哪幾組、哪幾筆由 set_groups 給，每一列寫什麼、勾了沒有問 source（FindingPanel），
使用者做了什麼用訊號送出去。繼承 QListView 是為了螢幕報讀：列、勾選、選取由 Qt 照 model 回報；排版、畫、滑鼠、鍵盤都不用它的。

分類標題的固定：捲過去的疊在上緣、還沒到的疊在下緣；全部加起來超過一半高度時只固定目前和下一個。

目前這一筆下面可以展開一塊內容（source.item_detail 給的元件，例如重複章節每一章要保留還是刪去）：那一筆多出一段高度，
後面的往下讓。換到別筆就收起來，同時只有一塊。"""

from bisect import bisect_right
from dataclasses import dataclass

from PySide6.QtCore import (
    QAbstractListModel, QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QPoint, QRect, QRectF, Qt, QTimer, Signal,
)
from PySide6.QtGui import QColor, QContextMenuEvent, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFrame, QListView, QScrollBar, QToolTip, QWidget

from . import fonts, i18n, icons
from .theme import (
    CTL_SM, CTL_XS, FOCUS, FS, FS_SM, ICON, IMAGE_PX, LH, LINE, R_IN, R_SM, ROW, ROW_2, S4, S8, S12, S16, UI_STRONG, active_tokens,
)
from .widgets import qcolor

CUT, NEW, HIT = "cut", "new", "hit"    # 內容那一行的字：劃掉的舊字、新字（紅色粗體）、尋找命中的（加底色）；其他是 ""

TEXT_LEFT = S16 + ICON + S8           # 字從哪裡開始（勾選框右邊）
LINE_1, LINE_2 = S4, S4 + LH + S4      # 兩行字的上緣（ROW_2 就是照這個算的）
_EXTRA_H = CTL_SM + S12                # 標題下面的條件列
_MOVES = {Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Home, Qt.Key.Key_End}
_TIP_CHARS = 400
_NONE = Qt.KeyboardModifier.NoModifier


# ---------------------------------------------------------------- 兩行的列怎麼畫（尋找結果 find_bar.HitList 也用）

def row_font(widget, px: int, weight=QFont.Weight.Normal) -> QFont:
    font = QFont(widget.font())
    font.setPixelSize(px)
    font.setWeight(weight)
    font.setHintingPreference(fonts.hinting())
    return font


def paint_pieces(painter, widget, pieces, rect: QRect, on: bool):
    """內容那一行：舊字劃掉、新字紅色粗體、命中的字加底色，放不下的截掉。on：選到的那一列，字半粗。"""
    tokens = active_tokens()
    x, right = rect.left(), rect.right() + 1
    for text, kind in pieces:
        font = row_font(widget, FS, QFont.Weight(UI_STRONG) if on or kind == NEW else QFont.Weight.Normal)
        metrics = QFontMetrics(font)
        shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, right - x)
        wide = metrics.horizontalAdvance(shown)
        if kind == HIT:
            painter.fillRect(x, rect.top(), wide, rect.height(), QColor(tokens.find))
        painter.setFont(font)
        painter.setPen(QColor((tokens.mark_on_sel if on else tokens.mark) if kind == NEW else tokens.ink))
        baseline = rect.top() + (rect.height() + metrics.ascent() - metrics.descent()) // 2
        painter.drawText(x, baseline, shown)
        if kind == CUT:
            painter.fillRect(x, baseline - metrics.strikeOutPos(), wide, LINE, QColor(tokens.mark))
            wide += R_IN
        x += wide
        if shown != text:
            break


def action_rect(widget, width: int, top: int, text: str) -> QRect:
    """選取列上的單筆小按鈕：第二行的最右邊、跟那一行置中。width：看得到的寬度；top：那一列的上緣。"""
    wide = QFontMetrics(row_font(widget, FS_SM)).horizontalAdvance(i18n.T(text)) + 2 * S8
    return QRect(width - S8 - wide, top + LINE_2 + (LH - CTL_XS) // 2, wide, CTL_XS)


def _button_shape(rect: QRect, *, left: bool, right: bool) -> QPainterPath:
    """小按鈕的底：left、right 是那一邊有沒有圓角（兩顆併在一起時，相鄰的那一邊是直角）。"""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    path.addRoundedRect(QRectF(rect), R_SM, R_SM)
    if not left:
        path.addRect(QRectF(rect.left(), rect.top(), R_SM, rect.height()))
    if not right:
        path.addRect(QRectF(rect.right() + 1 - R_SM, rect.top(), R_SM, rect.height()))
    return path


def paint_action(painter, widget, rect: QRect, text: str, over: bool, joined: bool = False):
    """joined：右邊接著另一顆（paint_more）。"""
    tokens = active_tokens()
    painter.fillPath(_button_shape(rect, left=True, right=not joined), QColor(tokens.row_button(over)))
    painter.setPen(QColor(tokens.ink))
    painter.setFont(row_font(widget, FS_SM))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, i18n.T(text))


def paint_more(painter, rect: QRect, over: bool):
    """小按鈕右邊的箭頭：這一筆的其他做法。"""
    tokens = active_tokens()
    painter.fillPath(_button_shape(rect, left=False, right=True), QColor(tokens.row_button(over)))
    spot = QRect(rect.x() + (rect.width() - IMAGE_PX) // 2, rect.y() + (rect.height() - IMAGE_PX) // 2, IMAGE_PX, IMAGE_PX)
    icons.make_icon("chevron-down", tokens.ink, IMAGE_PX).paint(painter, spot)


def paint_meta(painter, widget, text: str, rect: QRect):
    painter.setFont(row_font(widget, FS_SM))
    painter.setPen(QColor(active_tokens().sub))
    painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter,
                     painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))


@dataclass
class Group:
    key: str
    name: str
    items: list
    folded: bool = False
    extra: QWidget | None = None       # 條件列（重複段落的字數、次數），展開才看得到


class _Rows(QAbstractListModel):
    """一列＝一個分類標題或一筆；給 Qt 的選取和螢幕報讀用。"""

    def __init__(self, view):
        super().__init__(view)
        self._view = view

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self._view.row_count()

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemNeverHasChildren
        _group, item = self._view.at_row(index.row())
        if item is not None:
            flags |= Qt.ItemFlag.ItemIsSelectable
        return flags | Qt.ItemFlag.ItemIsUserCheckable if self._view.check_state(index.row()) is not None else flags

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return self._view.spoken(index.row())
        if role == Qt.ItemDataRole.CheckStateRole:
            return self._view.check_state(index.row())
        return None


class BandBar(QScrollBar):
    """捲軸後面接著畫分類標題的底：標題才會貼齊清單兩側，不會在捲軸前面斷掉。"""

    def __init__(self, view):
        super().__init__(Qt.Orientation.Vertical, view)
        self._view = view

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.translate(-self.mapTo(self._view, QPoint(0, 0)).x(), 0)
        for index, top in self._view.header_tops():
            self._view.paint_band(painter, index, top)
        painter.end()
        super().paintEvent(event)


class FindingList(QListView):
    """source 要有：row_pieces(item) → [(字, ""／CUT／NEW)]、row_meta(item)、row_tip(item)、wants_tip(item)（第一行沒截掉也要提示）、
    row_action(item)（單筆小按鈕的字，沒有就空的）、row_more(item)（旁邊要不要箭頭）、can_tick(item)、has_box(item)（現在不能勾的也畫出停用的勾選框）、is_ticked(item)、
    item_detail(item)（目前這一筆展開的內容，高度固定的元件；沒有是 None）。
    一筆只有一行、自己分欄的（接續更新章節）：子類別改 ITEM_H、BOX_H，覆寫 header_note()、_paint_text()。"""

    ITEM_H = ROW_2                     # 一筆多高
    BOX_H = LINE_2                     # 勾選框那一行多高：點在這個高度裡算點勾選框

    moved = Signal(object)             # 使用者移到這一筆；停在分類標題、清掉選取時是 None
    opened = Signal()                  # Enter、點兩下：到本文
    tick_requested = Signal(list)      # 空白鍵、點勾選框：這幾筆切換勾選
    group_tick_requested = Signal(str)
    fold_requested = Signal(str, bool, bool)       # 哪一組、收合還是展開、要不要捲過去
    act_requested = Signal(object)     # 按了單筆的小按鈕
    more_requested = Signal(object)    # 按了小按鈕旁邊的箭頭
    delete_requested = Signal()
    menu_requested = Signal(str, QPoint)           # 右鍵：分類標題的代號（按在一筆上是空的）、選單放哪裡

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self._source = source
        self.groups: list[Group] = []
        self._first: list[int] = []        # 每一組的標題是第幾列
        self._tops: list[int] = []         # 每一組的標題原本的位置（捲動之前）
        self._height = 0
        self._where: dict = {}             # 一筆 → （第幾組, 第幾筆）
        self._current = None               # 目前這一筆
        self._group: str | None = None     # 停在哪個分類標題上；停在標題上時目前這一筆只剩淡底
        self._picked: set = set()          # Ctrl、Shift 多選的；沒有多選時是空的
        self._anchor = None                # Shift 從哪一筆算起
        self._detail: QWidget | None = None          # 目前這一筆下面展開的內容
        self._detail_of = None                       # 是哪一筆的
        self._detail_at = -1, -1                     # 那一筆在第幾組、第幾筆
        self._detail_h = 0
        self._hover = None                 # 滑鼠底下：（什麼, 第幾組, 哪一筆）
        self._pressed = None
        self._by_key = False               # 最後一次操作是鍵盤：停在標題上時要框出來
        self.setObjectName("findingList")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBar(BandBar(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAutoScroll(False)
        self.setMouseTracking(True)
        i18n.skip(self)                    # 內容是書的字；程式的字在畫的時候轉
        self._rows = _Rows(self)
        self.setModel(self._rows)

    # ------------------------------------------------------------------ 內容

    def set_groups(self, groups: list, current=None, group: str | None = None, picked=()):
        """換一批內容；捲到的位置不變。current、group、picked 是新內容裡的。"""
        self._rows.beginResetModel()
        for old in self.groups:
            if old.extra is not None and all(old.extra is not new.extra for new in groups):
                old.extra.hide()
        self.groups = list(groups)
        self._first, row = [], 0
        for each in self.groups:
            self._first.append(row)
            row += 1 + (0 if each.folded else len(each.items))
        self._where = {item: (g, i) for g, each in enumerate(self.groups) for i, item in enumerate(each.items)}
        self._rows.endResetModel()
        self._current = current if current in self._where else None
        self._group = group if any(each.key == group for each in self.groups) else None
        self._picked = {item for item in picked if item in self._where and self._row_of(item) >= 0}
        if self._anchor not in self._where:
            self._anchor = self._current
        self._hover = None
        self._swap_detail()
        self._lay_out()
        self._sync_model()
        self._refresh()

    def _lay_out(self):
        """每一組的位置和總高度。"""
        self._tops, y = [], 0
        for g, each in enumerate(self.groups):
            self._tops.append(y)
            y += ROW + self._body_height(g)
        self._height = y
        self.updateGeometries()

    def _body_height(self, g: int) -> int:
        """第 g 組展開的內容多高：條件列、每一筆、目前這一筆多出來的，前後各留一點。"""
        group = self.groups[g]
        if group.folded:
            return 0
        return (_EXTRA_H if group.extra is not None else S4 if group.items else 0) \
            + (len(group.items) * self.ITEM_H + S4 if group.items else 0) + (self._detail_h if self._detail_at[0] == g else 0)

    def _item_top(self, g: int, i: int) -> int:
        group = self.groups[g]
        below = self._detail_at[0] == g and i > self._detail_at[1]
        return self._tops[g] + ROW + (_EXTRA_H if group.extra is not None else S4) + i * self.ITEM_H + (self._detail_h if below else 0)

    def _item_height(self, item) -> int:
        return self.ITEM_H + (self._detail_h if item is self._detail_of else 0)

    def _item_at(self, g: int, y: int) -> int:
        """第 g 組裡，位置 y（捲動之前）是第幾筆；展開的內容算它自己那一筆的。可能超出範圍。"""
        first = self._item_top(g, 0)
        i = (y - first) // self.ITEM_H
        if self._detail_at[0] == g and i > self._detail_at[1]:
            i = max(self._detail_at[1], (y - first - self._detail_h) // self.ITEM_H)
        return i

    # ------------------------------------------------------------------ 目前這一筆展開的內容

    def detail(self) -> QWidget | None:
        return self._detail

    def _swap_detail(self) -> bool:
        """展開的內容換成目前這一筆的；停在分類標題上、那一組收合時沒有。回傳高度或位置有沒有變。"""
        item = self._current
        if self._group is not None or item not in self._where or self._row_of(item) < 0:
            item = None
        before = self._detail_at, self._detail_h
        if item is not self._detail_of or item is None:
            old, self._detail_of = self._detail, item
            self._detail = self._source.item_detail(item) if item is not None else None
            if old is not None:
                if old.isAncestorOf(QApplication.focusWidget() or self):
                    self.setFocus(Qt.FocusReason.OtherFocusReason)
                old.hide()
                old.deleteLater()              # 可能正在它自己的按鈕裡
        self._detail_h = self._detail.height() if self._detail is not None else 0
        self._detail_at = self._where[item] if self._detail is not None else (-1, -1)
        return before != (self._detail_at, self._detail_h)

    def _fit_detail(self):
        """目前這一筆換了：上一筆的內容收起來時，後面的會往上跳，捲回去讓目前這一筆留在原本的地方。"""
        shown = self._current if self._current in self._where and self._row_of(self._current) >= 0 else None
        before = self._item_top(*self._where[shown]) if shown is not None else 0
        if not self._swap_detail():
            return
        self._lay_out()
        if shown is not None:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + self._item_top(*self._where[shown]) - before)

    def drop_detail(self):
        """展開的內容要重新做一份（換了繁簡）。"""
        self._detail_of = None if self._detail is not None else self._detail_of
        self._swap_detail()
        self._lay_out()
        self._refresh()

    def refresh_rows(self):
        """勾選變了、換了繁簡：內容一樣，重畫就好。"""
        self._refresh()

    def _refresh(self):
        self._place_extras()
        self.viewport().update()
        self.verticalScrollBar().update()

    # ------------------------------------------------------------------ 列（給 model）

    def row_count(self) -> int:
        return self._first[-1] + 1 + (0 if self.groups[-1].folded else len(self.groups[-1].items)) if self.groups else 0

    def at_row(self, row: int) -> tuple:
        """第 row 列：（第幾組, 哪一筆），標題的後者是 None。"""
        g = bisect_right(self._first, row) - 1
        i = row - self._first[g] - 1
        return g, self.groups[g].items[i] if i >= 0 else None

    def _row_of(self, item) -> int:
        g, i = self._where[item]
        return -1 if self.groups[g].folded else self._first[g] + 1 + i

    def check_state(self, row: int):
        g, item = self.at_row(row)
        if item is not None:
            if not self._source.can_tick(item):
                return None
            return Qt.CheckState.Checked if self._source.is_ticked(item) else Qt.CheckState.Unchecked
        able, ticked = self._counts(g)
        if not able:
            return None
        return (Qt.CheckState.Checked if ticked == able else
                Qt.CheckState.PartiallyChecked if ticked else Qt.CheckState.Unchecked)

    def _counts(self, g: int) -> tuple:
        """（有勾選框的, 勾了的）幾筆。"""
        return self._source.group_counts(self.groups[g])

    def header_note(self, group: Group) -> str:
        """分類標題名稱後面的次要字。"""
        return f"{len(group.items):,}"

    def spoken(self, row: int) -> str:
        g, item = self.at_row(row)
        if item is None:
            group = self.groups[g]
            return i18n.T(f"{group.name}，{len(group.items):,}，{'已收合' if group.folded else '已展開'}")
        text = "".join(piece for piece, kind in self._source.row_pieces(item) if kind != CUT)
        return f"{text}，{self._source.row_meta(item)}"

    # ------------------------------------------------------------------ 目前這一筆、多選

    def current(self):
        return self._current

    def current_group(self) -> str | None:
        """停在哪個分類標題上；停在某一筆上時是 None。"""
        return self._group

    def many(self) -> bool:
        return bool(self._picked)

    def picked(self) -> list:
        """選到的：多選的那幾筆（照清單順序），沒有多選就是目前這一筆。"""
        if self._picked:
            return [item for group in self.groups if not group.folded for item in group.items if item in self._picked]
        return [self._current] if self._current is not None and self._group is None else []

    def choose(self, item, *, reveal: bool = True):
        """程式選到這一筆（F8、點了旁註）：清掉多選，捲到看得見。"""
        self._current, self._group, self._anchor = item, None, item
        self._picked.clear()
        self._fit_detail()
        self._sync_model()
        if reveal and item is not None:
            self.reveal(item)
        self._refresh()

    def choose_group(self, key: str):
        self._group = key
        self._picked.clear()
        self._fit_detail()
        self._sync_model()
        self._refresh()

    def drop_picks(self):
        self._picked.clear()
        self._sync_model()
        self._refresh()

    def _sync_model(self):
        """目前、選取交給 Qt 一份（螢幕報讀讀的是它）。"""
        model, selection = self.selectionModel(), QItemSelection()
        rows = sorted(row for item in self.picked() if (row := self._row_of(item)) >= 0)
        start = 0
        for position, row in enumerate(rows):
            if position + 1 == len(rows) or rows[position + 1] != row + 1:
                selection.select(self._rows.index(rows[start]), self._rows.index(row))
                start = position + 1
        model.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if self._group is not None:
            row = self._first[self.group_index(self._group)]
        else:
            row = self._row_of(self._current) if self._current is not None else -1
        model.setCurrentIndex(self._rows.index(row) if row >= 0 else QModelIndex(), QItemSelectionModel.SelectionFlag.NoUpdate)

    def group_index(self, key: str) -> int:
        """這個分類是 groups 的第幾個。"""
        return next(g for g, group in enumerate(self.groups) if group.key == key)

    # ------------------------------------------------------------------ 位置

    def _scroll(self) -> int:
        return self.verticalScrollBar().value()

    def _all_pinned(self) -> bool:
        return len(self.groups) * ROW <= self.viewport().height() / 2

    def _insets(self, g: int) -> tuple:
        """第 g 組的內容上、下緣各被固定的標題蓋住多少。"""
        last = len(self.groups) - 1
        if self._all_pinned():
            return (g + 1) * ROW, (last - g) * ROW
        return ROW, ROW if g < last else 0

    def header_tops(self) -> list:
        """現在要畫的分類標題：（第幾組, 上緣），後面的畫在上面。"""
        height, scroll, last = self.viewport().height(), self._scroll(), len(self.groups) - 1
        if self._all_pinned():
            return [(g, max(g * ROW, min(top - scroll, height - (last + 1 - g) * ROW))) for g, top in enumerate(self._tops)]
        now = max(0, bisect_right(self._tops, scroll + LINE) - 1)          # 目前捲到哪一組
        after = [(g, min(top - scroll, height - ROW)) for g, top in enumerate(self._tops) if g > now]
        near = [pair for index, pair in enumerate(after) if index == 0 or pair[1] < height - ROW]
        return [(now, max(0, self._tops[now] - scroll))] + near[::-1] if self.groups else []

    def _content_seen(self, g: int) -> bool:
        """這一組的內容（收合的是標題自己）現在看得到嗎；看不到的，標題的箭頭改成往上、往下。"""
        group, scroll, height = self.groups[g], self._scroll(), self.viewport().height()
        top, (above, below) = self._tops[g], self._insets(g)
        if group.folded or not self._body_height(g):
            return top >= scroll + above - ROW - 1 and top + ROW <= scroll + height - below + 1
        end = top + ROW + self._body_height(g)
        return min(end, scroll + height - below) - max(top + ROW, scroll + above) > S12

    def reveal(self, item):
        """捲到看得見，不能被固定的標題蓋住。"""
        g, i = self._where[item]
        if self.groups[g].folded:
            return
        self.updateGeometries()
        top, height, scroll = self._item_top(g, i), self.viewport().height(), self._scroll()
        above, below = self._insets(g)
        need = self._item_height(item)
        if top < scroll + above or top + need > scroll + height - below:
            room = max(0, min((height - above - below) // 4, height - above - below - need))
            self.verticalScrollBar().setValue(top - above - min(self.ITEM_H, room))

    def reveal_group(self, key: str, jump: bool = False):
        """標題捲到看得見、展開的至少看得到第一筆；jump：一定捲到最上面。"""
        self.updateGeometries()
        g = self.group_index(key)
        top = self._tops[g]
        (above, below), scroll, height = self._insets(g), self._scroll(), self.viewport().height()
        need = min(ROW + self._body_height(g), ROW + _EXTRA_H + self.ITEM_H)
        if jump or top < scroll + above - ROW:
            self.verticalScrollBar().setValue(top - above + ROW)
        elif top + need > scroll + height - below:
            self.verticalScrollBar().setValue(top + need - height + below)

    def _place_extras(self):
        """條件列、展開的內容是真的元件：跟著捲，被固定的標題蓋住的部分用遮罩切掉。"""
        scroll, width = self._scroll(), self.viewport().width()
        for g, group in enumerate(self.groups):
            if group.extra is not None:
                self._place(group.extra, g, QRect(0, self._tops[g] + ROW - scroll, width, _EXTRA_H), not group.folded)
        if self._detail is not None:
            g, i = self._detail_at
            self._place(self._detail, g, QRect(TEXT_LEFT, self._item_top(g, i) + self.ITEM_H - scroll, width - S8 - TEXT_LEFT, self._detail_h), True)

    def _place(self, widget, g: int, box: QRect, wanted: bool):
        above, below = self._insets(g)
        free = box.intersected(QRect(0, above, self.viewport().width(), self.viewport().height() - above - below))
        shown = wanted and not free.isEmpty()
        if shown:
            if widget.parentWidget() is not self.viewport():
                widget.setParent(self.viewport())
            widget.setGeometry(box)
            if free == box:
                widget.clearMask()
            else:
                widget.setMask(QRegion(free.translated(-box.topLeft())))
        if widget.isHidden() == shown:
            widget.setVisible(shown)

    # ------------------------------------------------------------------ QListView 會來問、來叫的

    def doItemsLayout(self):
        self.updateGeometries()

    def updateGeometries(self):
        bar, height = self.verticalScrollBar(), self.viewport().height()
        bar.setPageStep(max(1, height - ROW * 2))
        bar.setSingleStep(ROW)
        bar.setRange(0, max(0, self._height - height))

    def visualRect(self, index):
        if not index.isValid() or index.row() >= self.row_count():
            return QRect()
        g, item = self.at_row(index.row())
        width = self.viewport().width()
        if item is None:
            top = next((top for shown, top in self.header_tops() if shown == g), self._tops[g] - self._scroll())
            return QRect(0, top, width, ROW)
        return QRect(0, self._item_top(*self._where[item]) - self._scroll(), width, self.ITEM_H)

    def indexAt(self, point):
        what, g, item = self._hit(point)
        if what is None:
            return QModelIndex()
        return self._rows.index(self._first[g] if item is None else self._row_of(item))

    def scrollTo(self, index, _hint=QAbstractItemView.ScrollHint.EnsureVisible):
        if index.isValid() and index.row() < self.row_count():
            g, item = self.at_row(index.row())
            if item is not None:
                self.reveal(item)
            else:
                self.reveal_group(self.groups[g].key)

    def moveCursor(self, _action, _modifiers):
        return self.currentIndex()

    def setSelection(self, _rect, _command):
        pass

    def visualRegionForSelection(self, _selection):
        return QRegion(self.viewport().rect())

    def isIndexHidden(self, _index):
        return False

    def horizontalOffset(self):
        return 0

    def verticalOffset(self):
        return self._scroll()

    def scrollContentsBy(self, _dx, _dy):
        self._hover = None
        self._refresh()

    def resizeEvent(self, _event):
        self.updateGeometries()
        self._refresh()

    # ------------------------------------------------------------------ 畫

    def paintEvent(self, _event):
        if not self.groups:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scroll, height = self._scroll(), self.viewport().height()
        for g, group in enumerate(self.groups):
            if group.folded or not group.items or self._tops[g] > scroll + height:
                continue
            for i in range(max(0, self._item_at(g, scroll)), min(len(group.items), self._item_at(g, scroll + height) + 1)):
                self._paint_item(painter, group.items[i], self._item_top(g, i) - scroll)
        for g, top in self.header_tops():
            self._paint_header(painter, g, top)
        painter.end()

    def _header_fill(self, g: int) -> str:
        tokens = active_tokens()
        over = self._hover is not None and self._hover[0] in ("header", "group-box") and self._hover[1] == g
        return tokens.band(over)

    def paint_band(self, painter, g: int, top: int):
        """分類標題的底：不透明的淡底，上緣一條線；用鍵盤停在上面時框起來。寬度算到捲軸右邊。"""
        tokens, rect = active_tokens(), QRect(0, top, self.width(), ROW)
        painter.fillRect(rect, QColor(self._header_fill(g)))
        painter.fillRect(0, top, rect.width(), LINE, QColor(tokens.line))
        if self._group == self.groups[g].key and self._by_key and self.hasFocus():
            painter.setPen(QPen(QColor(tokens.key), FOCUS))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(rect).adjusted(LINE, LINE, -LINE, -LINE))

    def _paint_header(self, painter, g: int, top: int):
        tokens, group, width = active_tokens(), self.groups[g], self.viewport().width()
        self.paint_band(painter, g, top)
        able, ticked = self._counts(g)
        if able:
            state = Qt.CheckState.Checked if ticked == able else Qt.CheckState.PartiallyChecked if ticked else Qt.CheckState.Unchecked
            self._paint_box(painter, QPoint(S16, top + (ROW - ICON) // 2), state,
                            self._hover is not None and self._hover[:2] == ("group-box", g))
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.setFont(row_font(self, FS, QFont.Weight(UI_STRONG)))
        painter.setPen(QColor(tokens.ink))
        name = i18n.T(group.name)
        painter.drawText(QRect(TEXT_LEFT, top, width, ROW), middle, name)
        x = TEXT_LEFT + painter.fontMetrics().horizontalAdvance(name) + S8
        painter.setFont(row_font(self, FS))
        painter.setPen(QColor(tokens.sub))
        painter.drawText(QRect(x, top, width, ROW), middle, self.header_note(group))
        seen = self._content_seen(g)
        size = IMAGE_PX if seen or group.folded else IMAGE_PX + 2 * LINE
        arrow = QRect(width - S4 - IMAGE_PX - (size - IMAGE_PX) // 2, top + (ROW - size) // 2, size, size)
        if group.folded:
            name = "chevron-right"
        elif seen:
            name = "chevron-down"
        else:
            name = "arrow-up-to-line" if self._tops[g] < self._scroll() + self._insets(g)[0] else "arrow-down-to-line"
        icons.make_icon(name, tokens.ink if seen or group.folded else tokens.sub, size).paint(painter, arrow)
        if ticked and ticked < len(group.items):
            painter.setFont(row_font(self, FS_SM))
            painter.drawText(QRect(0, top, arrow.left() - S8, ROW), middle | Qt.AlignmentFlag.AlignRight,
                             i18n.T(f"已勾 {ticked:,}"))

    @staticmethod
    def _paint_box(painter, spot: QPoint, state, hovered: bool = False):
        """勾選框：樣子跟樣式表的 QCheckBox::indicator 一樣。state 是 None＝停用（現在沒有東西可以處理）。"""
        tokens = active_tokens()
        if state is None:
            painter.setPen(QPen(QColor(tokens.faint), LINE))
            painter.setBrush(qcolor(tokens.control_off))
            painter.drawRoundedRect(QRectF(spot.x(), spot.y(), ICON, ICON).adjusted(LINE / 2, LINE / 2, -LINE / 2, -LINE / 2), R_IN, R_IN)
            return
        on = state != Qt.CheckState.Unchecked
        painter.setPen(QPen(QColor(tokens.key if on or hovered else tokens.edge), LINE))
        painter.setBrush(QColor(tokens.key if on else tokens.strong_hover if hovered else tokens.paper))
        half = LINE / 2
        painter.drawRoundedRect(QRectF(spot.x(), spot.y(), ICON, ICON).adjusted(half, half, -half, -half), R_IN, R_IN)
        if on:
            inset = (ICON - IMAGE_PX) // 2
            icons.make_icon("check" if state == Qt.CheckState.Checked else "minus", tokens.key_text, IMAGE_PX).paint(
                painter, QRect(spot.x() + inset, spot.y() + inset, IMAGE_PX, IMAGE_PX))

    def _action_rect(self, item, top: int) -> QRect:
        """單筆小按鈕：只有目前這一筆有。"""
        if item is not self._current or self._group is not None:
            return QRect()
        text = self._source.row_action(item)
        if not text:
            return QRect()
        rect = action_rect(self, self.viewport().width(), top, text)
        return rect.translated(-CTL_XS - LINE, 0) if self._source.row_more(item) else rect

    def _more_rect(self, item, top: int) -> QRect:
        """接在小按鈕右邊的箭頭；沒有其他做法的沒有。"""
        action = self._action_rect(item, top)
        return QRect(action.right() + 1 + LINE, action.top(), CTL_XS, CTL_XS) if not action.isEmpty() and self._source.row_more(item) else QRect()

    def more_spot(self) -> QPoint:
        """箭頭的選單放在哪裡（螢幕座標）：箭頭的左下角。"""
        rect = self._more_rect(self._current, self._item_top(*self._where[self._current]) - self._scroll())
        return self.viewport().mapToGlobal(rect.bottomLeft() + QPoint(0, LINE))

    def _paint_item(self, painter, item, top: int):
        self._paint_fill(painter, item, top)
        source, over = self._source, self._hover is not None and self._hover[2] is item
        spot = QPoint(S16, top + (LINE_1 if self.ITEM_H == ROW_2 else (self.ITEM_H - LH) // 2) + (LH - ICON) // 2)
        if source.can_tick(item):
            state = Qt.CheckState.Checked if source.is_ticked(item) else Qt.CheckState.Unchecked
            self._paint_box(painter, spot, state, over and self._hover[0] == "box")
        elif source.has_box(item):
            self._paint_box(painter, spot, None)
        self._paint_text(painter, item, top, item is self._current)

    def _paint_fill(self, painter, item, top: int):
        """選到的、滑過的那一列的底色。"""
        tokens, current = active_tokens(), item is self._current
        box = QRectF(S8, top, self.viewport().width() - S8, self._item_height(item))
        over = self._hover is not None and self._hover[2] is item
        fill = None
        if item in self._picked:
            fill = tokens.control_hover
        elif current:
            fill = tokens.sel_soft if self._group is not None else tokens.sel
        elif over:
            fill = tokens.control
        if fill is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(fill))
            painter.drawRoundedRect(box, R_SM, R_SM)

    def _paint_text(self, painter, item, top: int, current: bool):
        """勾選框右邊的字。"""
        source = self._source
        right = self.viewport().width() - S8
        paint_pieces(painter, self, source.row_pieces(item), QRect(TEXT_LEFT, top + LINE_1, right - TEXT_LEFT, LH), current)
        action = self._action_rect(item, top)
        if not action.isEmpty():
            over, more = self._hover[0] if self._hover is not None else "", self._more_rect(item, top)
            paint_action(painter, self, action, source.row_action(item), over == "action", not more.isEmpty())
            if not more.isEmpty():
                paint_more(painter, more, over == "more")
            right = action.left() - S8
        paint_meta(painter, self, source.row_meta(item), QRect(TEXT_LEFT, top + LINE_2, right - TEXT_LEFT, LH))

    # ------------------------------------------------------------------ 滑鼠

    def _hit(self, spot: QPoint) -> tuple:
        """滑鼠指著什麼：（"header"／"group-box"／"item"／"box"／"action"／"more", 第幾組, 哪一筆）；都不是是 (None, -1, None)。"""
        near_box = S16 - S4 <= spot.x() < TEXT_LEFT - S4
        for g, top in reversed(self.header_tops()):
            if top <= spot.y() < top + ROW:
                return ("group-box" if near_box and self._counts(g)[0] else "header"), g, None
        y = spot.y() + self._scroll()
        g = bisect_right(self._tops, y) - 1
        if g < 0 or self.groups[g].folded:
            return None, -1, None
        i = self._item_at(g, y)
        if not 0 <= i < len(self.groups[g].items):
            return None, -1, None
        item, top = self.groups[g].items[i], self._item_top(g, i) - self._scroll()
        if self._action_rect(item, top).contains(spot):
            return "action", g, item
        if self._more_rect(item, top).contains(spot):
            return "more", g, item
        if near_box and top + FOCUS <= spot.y() < top + self.BOX_H and self._source.can_tick(item):
            return "box", g, item
        return "item", g, item

    def _set_hover(self, hover):
        if hover is not None and hover[0] is None:
            hover = None
        if hover != self._hover:
            self._hover = hover
            hand = hover is not None and hover[0] != "item"
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if hand else Qt.CursorShape.ArrowCursor)
            self.viewport().update()
            self.verticalScrollBar().update()

    def mouseMoveEvent(self, event):
        self._set_hover(self._hit(event.position().toPoint()))

    def mousePressEvent(self, event):
        self._by_key = False
        spot = self._hit(event.position().toPoint())
        self._pressed = spot
        what, _g, item = spot
        if item is None or what in ("box", "action", "more"):
            return
        if event.button() == Qt.MouseButton.RightButton:
            if item not in self._picked:
                self._pick_one(item)
        elif event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self._pick_range(item)
            elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self._pick_toggle(item)
            else:
                self._pick_one(item)
                self._shield_detail()

    def _shield_detail(self):
        """剛用滑鼠選到的：展開的內容可能剛好跑到滑鼠底下，連點兩下的第二下不能按到裡面的按鈕（保留／刪去）。"""
        detail = self._detail
        if detail is not None and not detail.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            QTimer.singleShot(QApplication.doubleClickInterval(), detail,
                              lambda: detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False))

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, None
        spot = self._hit(event.position().toPoint())
        if event.button() != Qt.MouseButton.LeftButton or pressed != spot:
            return
        what, g, item = spot
        if what == "box":
            self.tick_requested.emit([item])
        elif what == "action":
            self.act_requested.emit(item)
        elif what == "more":
            self.more_requested.emit(item)
        elif what == "group-box":
            self.choose_group(self.groups[g].key)
            self.group_tick_requested.emit(self.groups[g].key)
        elif what == "header":
            group = self.groups[g]
            self.choose_group(group.key)
            if self._content_seen(g):
                self.fold_requested.emit(group.key, not group.folded, False)
            else:
                self.fold_requested.emit(group.key, False, True)

    def mouseDoubleClickEvent(self, event):
        spot = self._hit(event.position().toPoint())
        if spot[0] == "item" and event.button() == Qt.MouseButton.LeftButton:
            self.opened.emit()
        else:                              # 連點勾選框、標題：每一下都算
            self.mousePressEvent(event)

    def contextMenuEvent(self, event):
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            if self._group is None and self._current is None:
                first = next((group.items[0] for group in self.groups if group.items and not group.folded), None)
                if first is None:
                    return
                self._pick_one(first)
            row = self._first[self.group_index(self._group)] if self._group is not None else self._row_of(self._current)
            if row < 0:
                return
            rect = self.visualRect(self._rows.index(row))
            self.menu_requested.emit(self._group or "", self.viewport().mapToGlobal(QPoint(TEXT_LEFT, rect.bottom() - S4)))
            return
        what, g, item = self._hit(self.viewport().mapFromGlobal(event.globalPos()))
        if what is None:
            return
        if item is None:
            self.choose_group(self.groups[g].key)
        elif item not in self._picked and (item is not self._current or self._group is not None):
            self._pick_one(item)
        self.menu_requested.emit(self.groups[g].key if item is None else "", event.globalPos())

    def viewportEvent(self, event):
        kind = event.type()
        if kind == QEvent.Type.Leave:
            self._set_hover(None)
        elif kind == QEvent.Type.ToolTip:
            item = self._hit(event.pos())[2]
            tip = self._source.row_tip(item) if item is not None else ""
            if tip and (self._source.wants_tip(item) or self._text_cut(item)):
                QToolTip.showText(event.globalPos(), tip[:_TIP_CHARS], self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def _text_cut(self, item) -> bool:
        metrics = QFontMetrics(row_font(self, FS, QFont.Weight(UI_STRONG) if item is self._current else QFont.Weight.Normal))
        pieces = self._source.row_pieces(item)
        wide = sum(metrics.horizontalAdvance(text) for text, _kind in pieces)
        return wide > self.viewport().width() - S8 - TEXT_LEFT or pieces[0][0].startswith("…")

    # ------------------------------------------------------------------ 選取

    def _pick_one(self, item):
        self._picked.clear()
        self._current, self._group, self._anchor = item, None, item
        self._after_pick(item)

    def _pick_toggle(self, item):
        """Ctrl＋點：原本那一筆也算進來。"""
        if not self._picked and self._current is not None and self._group is None:
            self._picked.add(self._current)
        if item in self._picked:
            self._picked.discard(item)
            shown = self.picked() if self._picked else []
            self._current = shown[-1] if shown else item
        else:
            self._picked.add(item)
            self._current = item
        self._group, self._anchor = None, item
        self._after_pick(self._current)

    def _pick_range(self, item):
        """Shift：從起點到這一筆，可以縮回。"""
        anchor = next((each for each in (self._anchor, self._current) if each in self._where and self._row_of(each) >= 0), item)
        first, last = sorted((self._row_of(anchor), self._row_of(item)))
        self._picked = {found for row in range(first, last + 1) if (found := self.at_row(row)[1]) is not None}
        self._current, self._group, self._anchor = item, None, anchor
        self._after_pick(item)

    def pick_all(self):
        """Ctrl+A：展開的每一筆。"""
        self._picked = {item for group in self.groups if not group.folded for item in group.items}
        self._sync_model()
        self._refresh()

    def _after_pick(self, item):
        self._fit_detail()
        self.reveal(item)
        self._sync_model()
        self._refresh()
        self.moved.emit(item)

    # ------------------------------------------------------------------ 鍵盤

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        self._by_key = True
        if key == Qt.Key.Key_A and mods == Qt.KeyboardModifier.ControlModifier:
            self.pick_all()
        elif key in _MOVES and mods in (_NONE, Qt.KeyboardModifier.ShiftModifier):
            self._step_rows(key, mods != _NONE)
        elif mods != _NONE:
            event.ignore()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.opened.emit()
        elif key == Qt.Key.Key_Space:
            if self._group is not None:
                self.group_tick_requested.emit(self._group)
            else:
                self.tick_requested.emit([item for item in self.picked() if self._source.can_tick(item)])
        elif key == Qt.Key.Key_Delete:
            if self._group is None and self.picked():
                self.delete_requested.emit()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self._fold_by_key(key == Qt.Key.Key_Left)
        else:
            event.ignore()

    def _fold_by_key(self, fold: bool):
        """← 收合目前這一組（停在標題上）、→ 展開。"""
        key = self._group
        if key is None:
            if self._current is None:
                return
            key = self.groups[self._where[self._current][0]].key
        if fold:
            self.choose_group(key)
        self.fold_requested.emit(key, fold, False)

    def _step_rows(self, key, extend: bool):
        count = self.row_count()
        if not count:
            return
        if self._group is not None:
            row = self._first[self.group_index(self._group)]
        else:
            row = self._row_of(self._current) if self._current is not None else -1
        page = max(1, self.viewport().height() // self.ITEM_H - 1)
        target = {Qt.Key.Key_Down: row + 1, Qt.Key.Key_Up: row - 1, Qt.Key.Key_Home: 0, Qt.Key.Key_End: count - 1,
                  Qt.Key.Key_PageDown: row + page, Qt.Key.Key_PageUp: row - page}[key]
        target = max(0, min(count - 1, target))
        if extend:                         # 連續選取跳過標題
            step = -1 if key in (Qt.Key.Key_Up, Qt.Key.Key_Home, Qt.Key.Key_PageUp) else 1
            for way in (step, -step):
                found = target
                while 0 <= found < count and self.at_row(found)[1] is None:
                    found += way
                if 0 <= found < count:
                    self._pick_range(self.at_row(found)[1])
                    return
            return
        g, item = self.at_row(target)
        if item is not None:
            self._pick_one(item)
        else:
            self.choose_group(self.groups[g].key)
            self.reveal_group(self.groups[g].key)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._refresh()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._refresh()

    def focus_rect(self) -> QRect:
        """焦點框畫在清單上面一層：捲軸後面有分類標題的底，畫在清單裡會被它蓋住。"""
        return self.rect()

    def refresh_theme(self):
        self._refresh()
