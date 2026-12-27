"""視窗共用的樣子與行為：內容＋底部按鈕列、Enter 做什麼、放在哪裡、多大、記住大小；還有只有視窗裡才用的零件。

標題列用系統的，內容第一行直接是功能（不重複標題、不寫說明行）。按鈕列左邊放次要動作或說明，右邊「主要、次要、取消」。
開模式視窗一律用 dialogs.run()，底下才會變暗。"""

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QPainter, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from .theme import BAR, FOCUS, LINE, S4, S8, S12, S16, UI_STRONG, active_tokens
from .widgets import Divider, GripHandle, GripSplitter, PanelScroll

# 使用者拉過的視窗大小：視窗代號 → [寬, 高]。主視窗開程式時從設定檔放進來，關閉時存回去
sizes: dict = {}
_TITLE_BAR = 32            # 還不知道這台電腦的標題列多高時先當成這麼高
_LEAST = 160               # 螢幕再矮，視窗也至少這麼高（內容自己捲動）
PREVIEW_LINE = 23         # 預覽文字的行高


# ---------------------------------------------------------------- 按鈕列

def dialog_frame(dialog, margins=(S16, S12, S16, S16), enter_submits: bool = False):
    """上面放內容，最下面一條貫穿整個視窗的分隔線，線下面是按鈕列。回傳（內容用的 QVBoxLayout, 按鈕列用的 QHBoxLayout）。

    enter_submits：只有簡單的確認視窗（新增章節、匯出設定…）在輸入框按 Enter 等於按主要按鈕；
    工具視窗的 Enter 只做那一欄的事。主要按鈕的 objectName 設成 primary 就會是預設按鈕（見 _DialogEnterKey）。"""
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    body_host = QWidget()
    dialog.installEventFilter(_DialogEnterKey(dialog, body_host, enter_submits))
    body = QVBoxLayout(body_host)
    body.setContentsMargins(*margins)
    body.setSpacing(S12)
    outer.addWidget(body_host, 1)
    outer.addWidget(Divider())
    footer_host = QWidget()
    footer_host.setObjectName("dialogFooter")
    footer_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    footer = QHBoxLayout(footer_host)
    footer.setContentsMargins(S16, S8, S16, S8)
    footer.setSpacing(S8)
    outer.addWidget(footer_host)
    return body, footer


def add_button(footer, text: str, slot, name: str = "") -> QPushButton:
    """按鈕列加一顆；name 是 primary（一個視窗一顆）、risk 或空的。"""
    button = QPushButton(text)
    if name:
        button.setObjectName(name)
    button.clicked.connect(lambda _checked=False: slot())
    footer.addWidget(button)
    return button


class _DialogEnterKey(QObject):
    """視窗裡按 Enter 做什麼，由 dialog_frame 統一裝上，每個視窗不用（也不要）自己 setDefault。

    1. 主要按鈕（objectName 是 primary）就是預設按鈕，在視窗顯示時才設定：按鈕還沒放進視窗就 setDefault 的話，
       QDialog 不知道有這顆預設按鈕，顯示時會改挑 Tab 順序的第一顆，按 Enter 就變成「取消」。
       做了退不回來的視窗把 default_button 設成取消那一顆。
    2. 工具視窗（enter_submits=False）：輸入框、數字框、表格裡按 Enter 只做那一欄自己的事（加標點、從範例產生…）。
       沒被吃掉的 Enter 會一路傳到對話框，按下主要按鈕，視窗就關了或內容被改了。
       焦點在按鈕上時按 Enter 照常按那顆按鈕（按鈕自己會處理，不會傳到這裡）。
    3. 工具視窗一打開，焦點不能停在主要按鈕上：Tab 順序的第一個是按鈕（加入檔案、換一個檔案…）時，QDialog 會把
       焦點改給預設按鈕，選檔時多按到的一下 Enter 就直接合併、加入了。改放在表格、清單上。"""

    def __init__(self, dialog, body_host, enter_submits: bool):
        super().__init__(dialog)
        self._body_host = body_host
        self._enter_submits = enter_submits

    def eventFilter(self, dialog, event):
        if event.type() == QEvent.Type.Show and not event.spontaneous():
            # 只看按鈕列的：內容裡也可能有一顆實心按鈕，它只管那一頁
            primary = getattr(dialog, "default_button", None) or next(
                (button for button in dialog.findChildren(QPushButton, "primary")
                 if not self._body_host.isAncestorOf(button)), None)
            if primary is not None:
                primary.setDefault(False)      # 已經標成預設的話，再設一次 Qt 會直接略過
                primary.setDefault(True)
            if not self._enter_submits and dialog.focusWidget() is None:
                self._focus_content(dialog)
        return (not self._enter_submits and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier))

    @staticmethod
    def _focus_content(dialog):
        stops, widget = [], dialog.nextInFocusChain()
        while widget is not dialog:
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isEnabled() and widget.isVisibleTo(dialog):
                stops.append(widget)
            widget = widget.nextInFocusChain()
        if stops and isinstance(stops[0], QPushButton):
            target = next((stop for stop in stops if isinstance(stop, QAbstractItemView)), None)
            if target is not None:
                target.setFocus()


# ---------------------------------------------------------------- 放在哪裡、多大

def _frame_extra(window) -> QSize:
    """外框（標題列、邊線）比內容多多少；視窗還沒顯示時問不出來，照底下那個視窗的算。"""
    for each in (window, window.parentWidget().window() if window.parentWidget() is not None else None):
        if each is not None and each.isVisible() and each.windowHandle() is not None:
            margins = each.windowHandle().frameMargins()
            if margins.top():
                return QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
    return QSize(0, _TITLE_BAR)


def _screen_area(window):
    """視窗要出現的那個螢幕可以用的範圍；還沒顯示時照底下那個視窗在哪個螢幕。"""
    parent = window.parentWidget()
    screen = (parent.window().screen() if parent is not None and not window.isVisible() else None) or window.screen() \
        or QGuiApplication.primaryScreen()
    return screen.availableGeometry()


def largest_size(window) -> QSize:
    """這個螢幕放得下的最大的內容大小。"""
    return _screen_area(window).size() - _frame_extra(window)


def fit_window_to_screen(window):
    """把視窗的大小與位置夾回它現在所在的螢幕的可用範圍（含標題列）。"""
    area, extra = _screen_area(window), _frame_extra(window)
    width = max(window.minimumWidth(), min(window.width(), area.width() - extra.width()))
    height = max(window.minimumHeight(), min(window.height(), area.height() - extra.height()))
    if (width, height) != (window.width(), window.height()):
        window.resize(width, height)
    left, top = window.x(), window.y()
    x = min(max(left, area.left()), max(area.left(), area.right() - width - extra.width() + 1))
    y = min(max(top, area.top()), max(area.top(), area.bottom() - height - extra.height() + 1))
    if (x, y) != (left, top):
        window.move(x, y)


def place_near_top(dialog):
    """放在底下那個視窗的上緣中間：下面的本文、清單還看得到。要在顯示之前叫，視窗才不會先出現在別處再跳過來。"""
    parent = dialog.parentWidget()
    if parent is None:
        return
    window = parent.window()
    corner = window.mapToGlobal(window.rect().topLeft())
    dialog.move(corner.x() + (window.width() - dialog.width()) // 2, corner.y() + BAR)
    fit_window_to_screen(dialog)


class WindowSize(QObject):
    """一個視窗多大、放在哪裡；使用者拉過就記住。

    key：記在 sizes 的代號。height：高度；給函式的話是「寬度這麼多時內容剛好多高」，內容變多變少之後叫 refit()，
    使用者另外拉高的那一截留著。螢幕放不下就縮小，內容自己捲動，按鈕列一定看得到。"""

    def __init__(self, dialog, key: str, width: int, height):
        super().__init__(dialog)
        self._dialog, self._key, self._width, self._height = dialog, key, width, height
        self._extra = 0            # 比剛好放得下的高度多拉了多少
        self._ours = None          # 程式設的大小；關掉時跟它不一樣就是使用者拉過
        dialog.installEventFilter(self)
        # 用 finished，不等隱藏的事件：視窗整個被銷毀時也會送隱藏，那時候已經不能問它多大
        dialog.finished.connect(lambda _result: self._note())

    def _natural(self, width: int) -> int:
        return self._height(width) if callable(self._height) else self._height

    def _settle_layouts(self):
        """由裡到外排好：還沒套樣式、裡面剛展開的時候，最外層量到的是舊的高度。"""
        widgets = self._dialog.findChildren(QWidget)
        for widget in widgets:
            widget.ensurePolished()
        for widget in reversed(widgets):
            if widget.layout() is not None:
                widget.layout().activate()

    def _open(self):
        saved = sizes.get(self._key)
        width, height = self._width, None
        if isinstance(saved, (list, tuple)) and len(saved) == 2 and all(isinstance(each, int) and each >= 0 for each in saved):
            width, height = max(saved[0], self._dialog.minimumWidth()), saved[1]
        most = largest_size(self._dialog)
        width = min(width, most.width())
        if callable(self._height):
            self._settle_layouts()
            self._extra = height or 0
            height = self._natural(width) + self._extra
        self._set(width, height or self._height)
        place_near_top(self._dialog)

    def _set(self, width: int, height: int):
        most = largest_size(self._dialog)
        size = QSize(min(width, most.width()), max(_LEAST, min(height, most.height())))
        self._dialog.resize(size)
        self._ours = self._dialog.size()

    def refit(self):
        """內容展開、收起：高度跟著變，寬度不動。"""
        if not self._dialog.isVisible():
            return
        self._settle_layouts()
        self._note()
        self._set(self._dialog.width(), self._natural(self._dialog.width()) + self._extra)
        fit_window_to_screen(self._dialog)
        self._ours = self._dialog.size()

    def _note(self):
        """使用者拉過大小就記下來。"""
        size = self._dialog.size()
        if self._ours is None or size == self._ours or self._dialog.isMaximized():
            return
        height = size.height()
        if callable(self._height):
            height = self._extra = max(0, height - self._natural(size.width()))
        sizes[self._key] = [size.width(), height]
        self._ours = size

    def eventFilter(self, dialog, event):
        if event.type() == QEvent.Type.Show and not event.spontaneous():
            self._open()
            # 標題列實際多高顯示之後才知道：放不下時再夾一次。綁在視窗上，馬上被關掉時 Qt 會取消
            QTimer.singleShot(0, dialog, self._settle)
        return False

    def _settle(self):
        if self._dialog.isVisible():
            before = self._dialog.size()
            fit_window_to_screen(self._dialog)
            if self._ours == before:
                self._ours = self._dialog.size()


# ---------------------------------------------------------------- 零件

class FitScroll(PanelScroll):
    """內容多高就佔多高，地方不夠時自己捲動。內容放在 content 裡。"""

    def __init__(self, least: int = 2 * BAR, parent=None):
        super().__init__(parent)
        self._least = least
        policy = self.sizePolicy()
        policy.setVerticalPolicy(policy.Policy.Maximum)
        self.setSizePolicy(policy)
        self.content.installEventFilter(self)
        self.verticalScrollBar().rangeChanged.connect(self._on_range)
        self._on_range(0, 0)

    def _on_range(self, least: int, most: int):
        """放得下就不用捲動，Tab 不必多停一次。"""
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus if most > least else Qt.FocusPolicy.NoFocus)

    def natural_height(self, width: int | None = None) -> int:
        """寬度這麼多（含捲軸的位置）時，內容剛好多高。"""
        layout = self.content.layout()
        if layout is None:
            return 0
        inner = (self.width() if width is None else width) - self.verticalScrollBar().sizeHint().width()
        return layout.totalHeightForWidth(inner) if layout.hasHeightForWidth() else layout.totalSizeHint().height()

    def sizeHint(self):
        return QSize(super().sizeHint().width(), self.natural_height())

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), min(self._least, self.natural_height()))

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()


class PreviewSplitter(GripSplitter):
    """清單在上、稿紙色的預覽在下，中間那條線可以拖。"""

    def __init__(self, above, below):
        super().__init__()
        self.setHandleWidth(S8)
        self.addWidget(above)
        self.addWidget(below)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 0)

    def createHandle(self):
        return _EdgeHandle(self.orientation(), self)


class _EdgeHandle(GripHandle):
    """線畫在最下面，貼著預覽的上緣。"""

    def paintEvent(self, _event):
        tokens = active_tokens()
        thick = FOCUS if self.underMouse() else LINE
        painter = QPainter(self)
        painter.fillRect(0, self.height() - thick, self.width(), thick, QColor(tokens.key if self.underMouse() else tokens.line))
        painter.end()


class PaperPreview(QTextEdit):
    """視窗裡預覽一小段文字：稿紙色、貼齊兩側，標題半粗，下面是接著的幾行。可以選取、複製、捲動。"""

    LINES = 20

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setObjectName("paperPreview")
        self.setAccessibleName(name)
        self.setReadOnly(True)
        self.setTabChangesFocus(True)
        self.setMinimumHeight(BAR)
        self.document().setDocumentMargin(0)
        self.setViewportMargins(S16, S12, S4, S12)
        self._shown = ("", [])

    def sizeHint(self):
        return QSize(super().sizeHint().width(), 2 * BAR)

    def show_text(self, title: str, lines):
        """空行不列。"""
        self._shown = (title, [line for line in lines if line.strip()][:self.LINES])
        self._write()

    def text(self) -> str:
        return self.toPlainText()

    def _write(self):
        title, lines = self._shown
        self.clear()
        cursor = QTextCursor(self.document())
        block = QTextBlockFormat()
        block.setLineHeight(PREVIEW_LINE, QTextBlockFormat.LineHeightTypes.MinimumHeight.value)
        head, plain = QTextCharFormat(), QTextCharFormat()
        for form in (head, plain):
            form.setForeground(QBrush(QColor(active_tokens().ink)))
        head.setFontWeight(UI_STRONG)
        cursor.setBlockFormat(block)
        for index, line in enumerate([title, *lines]):
            if index:
                cursor.insertBlock(block)
            cursor.insertText(line, plain if index else head)
        self.moveCursor(QTextCursor.MoveOperation.Start)

    def refresh_theme(self):
        self._write()


def setting_row(layout, text: str, control: QWidget, note: str = "") -> QHBoxLayout:
    """視窗裡的一項設定：名稱在左、控制項貼右邊。note 是名稱後面的小字。"""
    row = QHBoxLayout()
    row.setSpacing(S8)
    label = QLabel(text)
    row.addWidget(label)
    if note:
        hint = QLabel(note)
        hint.setObjectName("fileLabel")
        row.addWidget(hint)
    row.addStretch(1)
    row.addWidget(control)
    layout.addLayout(row)
    label.setBuddy(control)
    return row


def natural_height(dialog, scroll: FitScroll):
    """內容全放在 scroll 裡的視窗，給 WindowSize 用的：寬度這麼多時剛好放得下多高。"""
    footer = dialog.layout().itemAt(2).widget()
    return lambda width: scroll.natural_height(width) + LINE + footer.sizeHint().height()

