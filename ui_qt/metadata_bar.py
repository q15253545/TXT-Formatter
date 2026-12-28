"""上方的「書籍資料」那一組：書名、作者、狀態、最新卷、最新章，直接可以改（底線＝可以改）。

開檔時自動帶入；最新卷、最新章照目錄填，使用者改過就不再覆蓋（set_last_found）。原始檔名滑過書名看得到。
自己排位置：輸入欄寬度跟著內容，書名、作者放不下時才縮（top_bar.py 先把整組換到自己的一列），縮了的寫「…」。"""

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QSizePolicy, QStyle, QStyleOptionFrame, QWidget

from . import i18n
from .theme import CTL, S4, S8
from .widgets import fit_combo

STATUS_CHOICES = ["未指定", "未完結", "已完結"]
_TEXT_INSET = 2                   # QLineEdit 自己在文字左右留的
_FIELD_EXTRA = 2 * (S8 + _TEXT_INSET) + 2         # 文字左右的內距、留白，加上游標
_TITLE_MIN, _AUTHOR_MIN = 72, 56


class BookField(QLineEdit):
    """書籍資料的一欄：寬度跟著內容；Esc 放棄這次的修改，回到本文。"""

    left = Signal()                # 編輯完離開這一欄
    given_up = Signal()

    def __init__(self, name: str, minimum: int, maximum: int = 0, object_name: str = "bookField", parent=None):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setPlaceholderText(name)
        self.setAccessibleName(name)
        self._limits = minimum, maximum
        self._before = ""

    def wanted_width(self) -> int:
        """完整放得下內容的寬度（空的時候照提示字）。"""
        minimum, maximum = self._limits
        width = QFontMetrics(self.font()).horizontalAdvance(self.text() or self.placeholderText()) + _FIELD_EXTRA
        width = max(minimum, width)
        return min(width, maximum) if maximum else width

    def is_cut(self) -> bool:
        return self.width() < QFontMetrics(self.font()).horizontalAdvance(self.text()) + _FIELD_EXTRA

    def paintEvent(self, event):
        """放不下、又不是在編輯：寫到「…」為止。Qt 的輸入欄只會從中間切斷，看不出後面還有字。"""
        if self.hasFocus() or not self.is_cut():
            super().paintEvent(event)
            return
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_PanelLineEdit, option, painter, self)
        room = self.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, self).adjusted(_TEXT_INSET, 0, -_TEXT_INSET, 0)
        painter.setPen(option.palette.color(self.foregroundRole()))
        painter.drawText(room, self.alignment() | Qt.AlignmentFlag.AlignVCenter,
                         self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, room.width()))
        painter.end()

    def fill(self, text: str):
        """程式帶入內容：放不下時看得到的是開頭，不是結尾。"""
        self.setText(text)
        self.setCursorPosition(0)

    def focusInEvent(self, event):
        if event.reason() not in (Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason):
            self._before = self.text()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self.setCursorPosition(0)
            self.left.emit()

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()                 # 不讓視窗的 Esc（收起清單…）先處理
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setText(self._before)
            self.given_up.emit()
            return
        super().keyPressEvent(event)


class MetadataBar(QWidget):
    changed = Signal()             # 任何一欄變了：匯出檔名要更新
    resized = Signal()             # 需要的寬度變了：上方要重新排
    given_up = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.filename = ""         # 原始檔名（合併的是「合併 3 個檔案」）；沒開檔是空的
        self.size_text = ""
        self.title_input = BookField("書名", _TITLE_MIN, object_name="bookTitle", parent=self)
        self.author_label = QLabel("作者", self)
        self.author_label.setObjectName("fileLabel")
        self.author_label.hide()
        self.author_input = BookField("作者", _AUTHOR_MIN, parent=self)
        self.author_input.setProperty("role", "author")
        self.status_combo = QComboBox(self)
        self.status_combo.addItems(STATUS_CHOICES)
        self.status_combo.setAccessibleName("狀態")
        # 最新卷／最新章由目錄辨識結果自動填入，但可以改：例如不想讓檔名
        # 帶卷數，直接把「最新卷」清空即可。自動填入的規則見 set_last_found。
        self._auto_last = {}
        self.last_vol_label = BookField("最新卷", 52, 176, parent=self)
        self.last_ch_label = BookField("最新章", 52, 176, parent=self)
        self._fields = (self.title_input, self.author_input, self.last_vol_label, self.last_ch_label)
        for field in self._fields:
            field.textChanged.connect(self._on_text_changed)
            field.left.connect(self._on_left)
            field.given_up.connect(self.given_up.emit)
        self.status_combo.currentIndexChanged.connect(lambda _index: self.changed.emit())
        self.set_document(False)

    # ------------------------------------------------------------------ 排版

    def is_editing(self) -> bool:
        return any(field.hasFocus() for field in self._fields)

    def _parts(self) -> list:
        """由左到右：（元件, 跟左邊的距離, 需要的寬度）。"""
        parts = [(self.title_input, 0, self.title_input.wanted_width())]
        gap = S8 + S4
        if not self.author_label.isHidden():
            parts.append((self.author_label, gap, self.author_label.sizeHint().width()))
            gap = 0
        parts.append((self.author_input, gap, self.author_input.wanted_width()))
        parts.append((self.status_combo, S8, self.status_combo.minimumWidth()))
        parts.append((self.last_vol_label, S8, self.last_vol_label.wanted_width()))
        parts.append((self.last_ch_label, S4, self.last_ch_label.wanted_width()))
        return parts

    def wanted_width(self) -> int:
        """每一欄都不切字需要的寬度。"""
        return sum(gap + width for _widget, gap, width in self._parts())

    def sizeHint(self):
        return QSize(self.wanted_width(), CTL)

    def _arrange(self):
        # 放不下：只縮書名和作者，狀態和卷、章不動。作者至少分到三分之一，書名用不完的也給它，短的那一欄就不會被長的拖累
        title, author = self.title_input.wanted_width(), self.author_input.wanted_width()
        room = self.width() - self.wanted_width() + title + author
        shares = {self.author_input: min(author, max(_AUTHOR_MIN, room // 3, room - title))}
        shares[self.title_input] = min(title, max(_TITLE_MIN, room - shares[self.author_input]))
        x = 0
        for widget, gap, width in self._parts():
            width = shares.get(widget, width)
            x += gap
            widget.setGeometry(x, 0, width, self.height())
            x += width
        self._update_tips()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refit()

    def showEvent(self, event):
        super().showEvent(event)
        self._refit()

    def _refit(self):
        """字型、樣式、介面語言換了：下拉框重新量寬度。"""
        self.status_combo.ensurePolished()
        fit_combo(self.status_combo)
        self._arrange()
        self.resized.emit()

    def _on_text_changed(self, _text):
        self._show_author_label()
        self._arrange()
        self.resized.emit()
        self.changed.emit()

    def _on_left(self):
        self._show_author_label()
        self._arrange()
        self.resized.emit()

    def _show_author_label(self):
        """空的時候由提示字代替；打字途中不出現，欄位才不會往右跳。"""
        if not self.author_input.hasFocus():
            self.author_label.setVisible(bool(self.author_input.text()))

    def _update_tips(self):
        """滑過書名：原始檔名；哪一欄被切到就先寫完整的內容。"""
        for field in self._fields:
            lines = [field.text()] if field.is_cut() else []
            if field is self.title_input and self.filename:
                size = f"（{self.size_text}）" if self.size_text else ""
                lines.append(i18n.T("原始檔名：") + self.filename + size)
            field.setToolTip("\n".join(lines))

    # ------------------------------------------------------------------ 內容

    def set_document(self, is_open: bool):
        """沒開檔時不能填：填了也沒有對象，開檔就會被蓋掉。"""
        for widget in (*self._fields, self.status_combo):
            widget.setEnabled(is_open)

    def set_filename(self, text: str, size_text: str = ""):
        self.filename, self.size_text = text, size_text
        self._update_tips()

    def refresh_language(self):
        self._refit()

    def book_title(self) -> str:
        return self.title_input.text().strip()

    def author(self) -> str:
        return self.author_input.text().strip()

    def status(self) -> str:
        return i18n.combo_value(self.status_combo)

    def last_vol_text(self) -> str:
        return self.last_vol_label.text().strip()

    def last_ch_text(self) -> str:
        return self.last_ch_label.text().strip()

    def set_title_if_empty(self, value: str):
        if not self.book_title() and value:
            self.title_input.fill(value)

    def set_author_if_empty(self, value: str):
        if not self.author() and value:
            self.author_input.fill(value)

    def set_status(self, value: str):
        if value in STATUS_CHOICES:
            i18n.set_combo_value(self.status_combo, value)

    def set_last_found(self, vol: str, ch: str, *, force: bool = False):
        """填入目錄辨識到的最新卷／章。

        force（開檔、按重新整理目錄）一律覆蓋；其他會重建目錄的操作（排版、
        合併、復原…）只在使用者沒改過這一欄時才更新——不然剛清空的卷數，
        按一次一鍵排版又跑回來。"""
        for field, value in ((self.last_vol_label, vol), (self.last_ch_label, ch)):
            previous_auto = self._auto_last.get(field)
            if (force or previous_auto is None or field.text() == previous_auto) and field.text() != value:
                field.fill(value)
            self._auto_last[field] = value

    def reset(self):
        for field in self._fields:
            field.clear()
        i18n.set_combo_value(self.status_combo, "未指定")
        self._auto_last = {}
        self.set_filename("")
