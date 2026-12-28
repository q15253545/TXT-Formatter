"""三欄：清單、目錄、本文，和本文欄自己的零件（目前在哪一章、編碼選單、縮放）。

欄與欄之間只有一條細線，拖那條線改左邊那一欄的寬度，多出來、少掉的都由本文吸收；點兩下還原預設。
窄視窗清單和目錄共用一欄，寬度另外記。"""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QActionGroup, QColor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QSplitter, QSplitterHandle, QWidget

from . import i18n
from .theme import (
    BODY_MARGINS, CTL_SM, FOCUS, LINE, LIST_MIN, LIST_WIDE, LIST_WIDE_FROM, LIST_WIDTH, NOTE_COLUMN, PAPER_MIN, S4, S8, S12, S16, TOC_MIN,
    TOC_WIDTH, active_tokens,
)
from .widgets import ElidedLabel, IconButton, MenuButton, menu_heading

LIST, TOC, NARROW = "list", "toc", "narrow"          # 記寬度用的代號：清單、目錄、窄視窗共用的那一欄


class Column(QFrame):
    """一欄。face="paper" 是本文（最亮），其他是校對單的底色。"""

    resized = Signal(int)

    def __init__(self, face: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("column")
        self.setProperty("face", face)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.resized.emit(event.size().width())


class ColumnHandle(QSplitterHandle):
    """欄與欄之間的線：畫 1px，左右各多 GRAB 可以抓；滑過、拖著時變主色。"""

    GRAB = S4

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setContentsMargins(self.GRAB, 0, self.GRAB, 0)
        self._start = None               # 拖著時：（按下的位置, 那時的欄寬）

    def resizeEvent(self, event):
        """不叫 Qt 的版本：它會把 1px 的分隔線蓋上遮罩，只剩 5px 抓得到。"""

    def paintEvent(self, _event):
        tokens = active_tokens()
        hot = self._start is not None or self.underMouse()
        painter = QPainter(self)
        painter.fillRect(self.GRAB, 0, FOCUS if hot else LINE, self.height(), QColor(tokens.key if hot else tokens.line))
        painter.end()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().x(), self.splitter().width_left_of(self)

    def mouseMoveEvent(self, event):
        if self._start is not None:
            moved = round(event.globalPosition().x() - self._start[0])
            if moved:
                self.splitter().set_width_left_of(self, self._start[1] + moved)

    def mouseReleaseEvent(self, _event):
        self._start = None
        self.update()

    def mouseDoubleClickEvent(self, _event):
        self._start = None
        self.splitter().set_width_left_of(self, 0)


class Columns(QSplitter):
    """widths：使用者拖過的寬度（0＝沒拖過，用預設）。width_of() 是照視窗大小算出來、實際要用的寬度。"""

    def __init__(self, listing: Column, toc: Column, paper: Column, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(LINE)
        self.listing, self.toc, self.paper = listing, toc, paper
        for column, least in ((listing, LIST_MIN), (toc, TOC_MIN), (paper, PAPER_MIN)):
            column.setMinimumWidth(least)
            self.addWidget(column)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 0)
        self.setStretchFactor(2, 1)
        self.widths = {LIST: 0, TOC: 0, NARROW: 0}
        self.narrow = False

    def createHandle(self):
        return ColumnHandle(self.orientation(), self)

    def show_columns(self, *, listing: bool, toc: bool, narrow: bool):
        """要看得到哪幾欄；本文永遠在。藏起來的那一欄捲動位置不變。"""
        self.narrow = narrow
        self.listing.setMinimumWidth(LIST_MIN)
        self.toc.setMinimumWidth(LIST_MIN if narrow else TOC_MIN)
        for column, shown in ((self.listing, listing), (self.toc, toc)):
            if column.isHidden() == shown:
                column.setVisible(shown)
        self.fit()

    # ------------------------------------------------------------------ 寬度

    def default_width(self, name: str) -> int:
        window = self.window().width()
        if name == TOC:
            return max(TOC_MIN, min(TOC_WIDTH, window // 6))
        return LIST_WIDE if name == LIST and window >= LIST_WIDE_FROM else LIST_WIDTH

    def _room(self) -> int:
        """左邊幾欄加起來最多能用多寬。"""
        shown = sum(not column.isHidden() for column in (self.listing, self.toc))
        return self.width() - PAPER_MIN - shown * LINE

    def width_of(self, name: str) -> int:
        """那一欄現在該有的寬度：放不下時先縮清單、再縮目錄，記住的寬度不變，視窗變寬就恢復。"""
        room = self._room()
        if name == NARROW:
            return max(LIST_MIN, min(self.widths[NARROW] or self.default_width(NARROW), room))
        toc = 0
        if not self.toc.isHidden():
            least = 0 if self.listing.isHidden() else LIST_MIN
            toc = max(TOC_MIN, min(self.widths[TOC] or self.default_width(TOC), room - least))
        if name == TOC:
            return toc
        return max(LIST_MIN, min(self.widths[LIST] or self.default_width(LIST), room - toc))

    def fit(self):
        """照該有的寬度排好，其餘都給本文。"""
        if self.narrow:
            shared = self.width_of(NARROW)
            sizes = [0 if column.isHidden() else shared for column in (self.listing, self.toc)]
        else:
            sizes = [0 if self.listing.isHidden() else self.width_of(LIST), self.width_of(TOC)]
        used = sum(sizes) + LINE * sum(not column.isHidden() for column in (self.listing, self.toc))
        sizes.append(max(PAPER_MIN, self.width() - used))
        if [column.width() for column, size in zip((self.listing, self.toc, self.paper), sizes) if size] \
                != [size for size in sizes if size]:
            self.setSizes(sizes)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    # ------------------------------------------------------------------ 拖曳

    def _name_left_of(self, handle) -> str:
        if self.narrow:
            return NARROW
        return LIST if self.indexOf(handle) == 1 else TOC

    def width_left_of(self, handle) -> int:
        return self.width_of(self._name_left_of(handle))

    def set_width_left_of(self, handle, width: int):
        """使用者拖出來的寬度（0＝還原預設）。"""
        self.set_width(self._name_left_of(handle), width)

    def set_width(self, name: str, width: int):
        if width:
            # 只跟本文換寬度：最寬到本文剩 PAPER_MIN，旁邊那一欄不動
            other = {LIST: TOC, TOC: LIST}.get(name)
            shown = other is not None and not (self.listing if other == LIST else self.toc).isHidden()
            most = self._room() - (self.width_of(other) if shown else 0)
            width = max(TOC_MIN if name == TOC else LIST_MIN, min(width, most))
        self.widths[name] = width
        self.fit()


class PlaceBar(QWidget):
    """本文上緣：卷名、章名、第幾／共幾章、「在目錄中顯示」（目錄上看不到這一章時才出現，位置一直留著）。

    放不下時先截卷名、再收掉卷名，章名最後才截。"""

    locate_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.volume_label = ElidedLabel(parent=self)
        self.volume_label.setObjectName("fileLabel")
        self.chapter_label = ElidedLabel(parent=self)
        self.chapter_label.setObjectName("placeChapter")
        self.count_label = QLabel(self)
        self.count_label.setObjectName("fileLabel")
        for label in (self.volume_label, self.chapter_label, self.count_label):
            i18n.skip(label)                  # 卷名、章名是書的內容
        self.locate_button = IconButton("locate", "在目錄中顯示", ctl="sm", parent=self)
        self.locate_button.clicked.connect(self.locate_requested.emit)
        self.locate_button.hide()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.set_place([], "")

    def set_place(self, names: list, count: str):
        """names：從最上層到目前這一章的標題；空的＝游標不在任何一章裡。"""
        self.volume_label.setText(" / ".join(names[:-1]))
        self.chapter_label.setText(names[-1] if names else "")
        self.count_label.setText(count)
        self.setAccessibleName(" / ".join(names))
        self._arrange()

    def _arrange(self):
        volume, chapter = self.volume_label.text_width(), self.chapter_label.text_width()
        count = self.count_label.sizeHint().width() if self.count_label.text() else 0
        locate = self.locate_button.width()
        room = self.width() - locate - S12 - (count + S12 if count else 0)
        if not self.volume_label.text() or room - chapter - S12 < min(volume, 4 * S12):
            volume = 0                        # 剩不到幾個字就不要卷名
        else:
            volume = min(volume, room - chapter - S12)
        x = 0
        for label, width in ((self.volume_label, volume), (self.chapter_label, min(chapter, max(0, room))),
                             (self.count_label, count)):
            label.setVisible(width > 0)
            if width > 0:
                label.setGeometry(x, 0, width, self.height())
                x += width + S12
        self.locate_button.move(x, (self.height() - self.locate_button.height()) // 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._arrange()


class EncodingButton(MenuButton):
    """本文下緣的讀取編碼：寫「UTF-8，CRLF」，點開換一種編碼重新讀檔。打勾的是使用者選的那一項：
    自動判斷的勾在「自動（UTF-8）」，不會跳到判斷出來的那一種。沒有文字編碼可以換的（Word、EPUB、PDF、未命名文件）停用，只寫現在是什麼。"""

    chosen = Signal(str)

    def __init__(self, choices, parent=None):
        super().__init__(parent=parent)
        self.setProperty("ctl", "sm")
        self.setAccessibleName("讀取編碼")
        menu = QMenu(self)
        menu_heading(menu, "讀取編碼")
        group = QActionGroup(menu)
        self._actions = {}
        for name in choices:
            action = menu.addAction(name)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, name=name: self.chosen.emit(name))
            group.addAction(action)
            self._actions[name] = action
        self.setMenu(menu)
        self._shown = ("", "")
        self._reason = ""              # 不能換的原因，寫在滑鼠提示
        self._brief = False
        self._wanted = True            # 閱讀版面不顯示
        self._automatic = choices[0]
        self.set_choice(choices[0])

    def choice(self) -> str:
        return next(name for name, action in self._actions.items() if action.isChecked())

    def set_choice(self, name: str):
        """程式設定目前是哪一種，不送出 chosen。"""
        self._actions.get(name, self._actions[self._automatic]).setChecked(True)
        found = self._shown[0] if self.choice() == self._automatic else ""
        i18n.set_text(self._actions[self._automatic], f"{self._automatic}（{found}）" if found else self._automatic)

    def show_encoding(self, encoding: str, line_ending: str, *, changeable: bool, reason: str = ""):
        self._shown = (encoding, line_ending)
        self._reason = "" if changeable else reason
        self.setEnabled(changeable)
        self.refresh_language()
        self.setVisible(self._wanted and bool(encoding))
        self._write()

    def set_wanted(self, wanted: bool):
        self._wanted = wanted
        self.setVisible(wanted and bool(self._shown[0]))

    def refresh_language(self):
        self.setToolTip(i18n.T(self._reason))

    def set_brief(self, brief: bool):
        """欄窄的時候只寫編碼，不寫換行字元。"""
        if brief != self._brief:
            self._brief = brief
            self._write()

    def _write(self):
        encoding, line_ending = self._shown
        self.setText(encoding if self._brief or not line_ending else f"{encoding}，{line_ending}")


class ZoomStepper(QFrame):
    """縮放：－、百分比（點了回到 100%）、＋，併成一組。"""

    stepped = Signal(int)              # -1、+1；0＝回到 100%

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("stepper")
        self.setFixedHeight(CTL_SM)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.out_button = IconButton("minus", "縮小（Ctrl+滾輪）", ctl="sm")
        self.value_button = QPushButton("100%")
        self.value_button.setObjectName("stepValue")
        self.value_button.setToolTip("回到 100%（Ctrl+0）")
        self.in_button = IconButton("plus", "放大（Ctrl+滾輪）", ctl="sm")
        for button, step in ((self.out_button, -1), (self.value_button, 0), (self.in_button, 1)):
            button.setProperty("filled", False)
            button.clicked.connect(lambda _checked=False, step=step: self.stepped.emit(step))
            layout.addWidget(button)
        self._fit()

    def _fit(self):
        """百分比照最寬的那一個留，換級距時旁邊的東西不會動。"""
        self.value_button.ensurePolished()
        self.value_button.setFixedWidth(self.value_button.fontMetrics().horizontalAdvance("300%") + S8)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:
            self._fit()

    def set_value(self, percent: int, least: int, most: int):
        self.value_button.setText(f"{percent}%")
        self.out_button.setEnabled(percent > least)
        self.in_button.setEnabled(percent < most)


def body_margins(width: int, notes: bool) -> tuple:
    """本文欄這麼寬時，文字左右各留多少。notes＝右側有旁註：夠寬就讓出一整欄，窄的只多留一個記號的寬度。"""
    index, margin = next((index, margin) for index, (least, margin) in enumerate(BODY_MARGINS) if width >= least)
    return margin, margin if not notes else margin + S16 if index else NOTE_COLUMN + S16
