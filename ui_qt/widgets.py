"""共用元件：按鈕、開關、切換、卡片、提示列、焦點框，和攔截 Ctrl+Z／Ctrl+Shift+Z 交給自訂復原系統的編輯器。

哪一種情況用哪一個元件見 DESIGN.md 的對照表。顏色在畫的時候才從 active_tokens() 取；換主題時
refresh_theme(視窗) 會叫裡面每個有 refresh_theme 方法的元件重畫，元件不用自己記顏色。"""

import difflib

from PySide6.QtCore import (
    Property, QEasingCurve, QEvent, QModelIndex, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QTextBlockFormat,
    QTextCharFormat, QTextCursor, QTextLayout,
)
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractScrollArea, QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QSplitterHandle, QStyle, QStyleOptionButton, QStyleOptionViewItem, QStylePainter, QTabBar, QTextEdit, QSlider, QSpinBox, QStyledItemDelegate, QToolButton, QVBoxLayout,
    QTreeWidget, QWidget,
)

from core.encoding import strip_invisible_chars
from core.title_markers import EXPORT_MARKER_REGEX

from . import i18n, icons
from .text_positions import PositionMap
from .theme import (
    BAR, CTL, CTL_SM, CTL_XS, FOCUS, FS_SM, ICON, ICON_LG, IMAGE_PX, LINE, R_IN, R_SM, S4, S8, S12, S16, S24, SWITCH_H, SWITCH_W,
    active_tokens,
)


def qcolor(value: str) -> QColor:
    """token 的顏色（#RRGGBB 或 rgba(r, g, b, a)）轉成 QColor。"""
    if value.startswith("rgba("):
        return QColor(*(int(part) for part in value[5:-1].split(",")))
    return QColor(value)


def refresh_theme(root: QWidget):
    """換主題：root 裡自己取色的元件（圖示、自繪、預覽）照新主題重畫。"""
    for widget in root.findChildren(QWidget):
        refresh = getattr(widget, "refresh_theme", None)
        if refresh is not None:
            refresh()


class FocusRing(QWidget):
    """鍵盤焦點框：整個程式只有這一個，跟著焦點移到那個控制項外面 1px（貼著邊放不下時畫在裡面）。

    樣式表的 :focus 做不到：框線畫在控制項裡面，實心按鈕上看不見，也沒辦法只在用鍵盤時出現。
    用滑鼠點過的控制項不畫；輸入欄用自己的底線表示焦點（theme.py）。
    自繪元件想指定框住哪一塊，提供 focus_rect()（自己座標的 QRect）。"""

    _KEYS = {Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right,
             Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown, Qt.Key.Key_Space, Qt.Key.Key_F6}

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.target = None
        self._inside = False
        self.hide()

    @staticmethod
    def rect_for(widget):
        """（要框住的範圍, 一定畫在裡面）；不用框的元件回傳 None。"""
        if widget is None or widget.window().windowType() == Qt.WindowType.Popup:
            return None
        custom = getattr(widget, "focus_rect", None)
        if custom is not None:
            return custom(), False
        if isinstance(widget, QAbstractItemView):
            return widget.rect(), True
        if isinstance(widget, QTabBar):
            return widget.tabRect(widget.currentIndex()), True
        if isinstance(widget, QCheckBox):
            option = QStyleOptionButton()
            widget.initStyleOption(option)
            return widget.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, widget), False
        if isinstance(widget, (QAbstractButton, QComboBox, QSlider)):
            return widget.rect(), False
        return None

    def show_for(self, widget):
        """widget 是 None 或不用框的元件：收起來。"""
        if self.target is not None and isValid(self.target):
            self.target.removeEventFilter(self)
        found = self.rect_for(widget)
        self.target = widget if found else None
        if not found:
            self.hide()
            return
        # 清單的框是它自己的子元件；其他的跟控制項同一層，捲動時一起動、一起被切掉。
        # QSplitter 會把加進來的子元件當成一格，也改掛在控制項自己身上
        parent = widget.parentWidget()
        if found[1] or parent is None or isinstance(parent, QSplitter):
            parent = widget
        if self.parentWidget() is not parent:
            self.setParent(parent)
        widget.installEventFilter(self)
        self.place()
        self.show()
        self.raise_()

    def place(self):
        if self.target is None or not isValid(self.target):
            return
        rect, inside = self.rect_for(self.target)
        if self.parentWidget() is not self.target:
            rect = QRect(self.target.mapToParent(rect.topLeft()), rect.size())
            room = LINE + FOCUS
            outer = rect.adjusted(-room, -room, room, room)
            inside = inside or not self.parentWidget().rect().contains(outer)
            rect = rect if inside else outer
        else:
            inside = True
        self._inside = inside
        self.setGeometry(rect)
        self.update()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Move, QEvent.Type.Resize):
            self.place()
        elif kind == QEvent.Type.KeyPress and isinstance(watched, QTabBar):
            QTimer.singleShot(0, self, self.place)       # 左右鍵換分頁：換完才知道框哪一頁
        elif kind == QEvent.Type.Hide:
            self.hide()
        return False

    def paintEvent(self, _event):
        tokens = active_tokens()
        filled = self._inside and self.target is not None and self.target.objectName() == "primary"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(tokens.key_text if filled else tokens.key), FOCUS))
        half = FOCUS / 2
        radius = R_SM if self._inside else R_SM + LINE + half
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), radius, radius)
        painter.end()


_TOGGLE_GAP = S12


class ToggleSwitch(QCheckBox):
    """開關樣式的勾選框：文字在左、開關在右，圓鈕滑動有動畫。

    用在「設定」類的選項（排版設定、只檢查選取的章節…）；多選清單（表格裡的
    勾選、常用格式、檢查項目）維持一般勾選框。繼承 QCheckBox，isChecked／
    setChecked／toggled 都照舊。

    fill=True：撐滿整列，開關貼齊右邊（排版設定面板）；
    fill=False：只佔「文字＋開關」的寬度，放在寬對話框裡不會被拉到最右邊。"""

    def __init__(self, text="", parent=None, fill=True):
        super().__init__(text, parent)
        self._offset = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(150)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._set_offset)
        self.toggled.connect(self._animate)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        horizontal = QSizePolicy.Policy.Expanding if fill else QSizePolicy.Policy.Fixed
        self.setSizePolicy(horizontal, QSizePolicy.Policy.Fixed)

    def _set_offset(self, value):
        self._offset = float(value)
        self.update()

    def _get_offset(self) -> float:
        return self._offset

    offset = Property(float, _get_offset, _set_offset)   # 0＝關、1＝開

    def setChecked(self, checked: bool):
        super().setChecked(checked)
        if self.signalsBlocked():
            # 程式自己設定（例如載入設定時擋住訊號）：toggled 不會送出，直接到位。
            self._animation.stop()
            self._set_offset(1.0 if checked else 0.0)

    def showEvent(self, event):
        self._animation.stop()
        self._set_offset(1.0 if self.isChecked() else 0.0)
        super().showEvent(event)

    def _animate(self, checked: bool):
        target = 1.0 if checked else 0.0
        if not self.isVisible():
            self._set_offset(target)
            return
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(target)
        self._animation.start()

    def sizeHint(self):
        metrics = self.fontMetrics()
        gap = _TOGGLE_GAP if self.text() else 0
        return QSize(metrics.horizontalAdvance(self.text()) + gap + SWITCH_W, max(metrics.height(), SWITCH_H) + S8)

    def minimumSizeHint(self):
        return self.sizeHint()

    def hitButton(self, pos):
        return self.rect().contains(pos)      # 整列都可以點，不只開關本身

    def _track(self) -> QRect:
        return QRect(self.width() - SWITCH_W, (self.height() - SWITCH_H) // 2, SWITCH_W, SWITCH_H)

    def focus_rect(self) -> QRect:
        return self._track()

    def paintEvent(self, _event):
        tokens = active_tokens()
        enabled = self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(self._track())
        painter.setPen(QColor(tokens.ink if enabled else tokens.faint))
        painter.setFont(self.font())
        text_rect = QRectF(0, 0, max(0.0, track.left() - _TOGGLE_GAP), self.height())
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        if not enabled:
            painter.setOpacity(0.5)
        # 軌道：關＝淡底、開＝主色；圓鈕：關＝稿紙色加看得清楚的邊、開＝主色上的字色。滑動時漸變
        t = self._offset
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_mix(qcolor(tokens.control_hover), QColor(tokens.key), t))
        painter.drawRoundedRect(track, SWITCH_H / 2, SWITCH_H / 2)
        knob = SWITCH_H - 2 * R_IN - LINE
        margin = (SWITCH_H - knob) / 2
        x = track.left() + margin + (SWITCH_W - 2 * margin - knob) * t
        painter.setPen(QPen(_mix(QColor(tokens.edge), QColor(tokens.key_text), t), LINE))
        painter.setBrush(_mix(QColor(tokens.paper), QColor(tokens.key_text), t))
        painter.drawEllipse(QRectF(x, track.top() + margin, knob, knob))
        painter.end()


def _mix(first: QColor, second: QColor, amount: float) -> QColor:
    """兩色之間的漸變（含透明度）；amount 0＝first、1＝second。"""
    return QColor(*(round(a + (b - a) * amount) for a, b in zip(first.getRgb(), second.getRgb())))


class CompactToggle(ToggleSwitch):
    """放在寬對話框裡的開關：只佔文字＋開關的寬度。"""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent, fill=False)


class ScopeToggle(CompactToggle):
    """工具視窗最上面的「只○○選取的 N 章」（掃描、校對、繁簡轉換共用）。

    每次打開都是關著（整本）：目錄的選取多半只是跳到那幾章看內容，預設只處理選取的章節，
    找不到東西會讓人以為整本都沒問題。使用者自己打開才只處理選取的。"""

    def __init__(self, verb: str, count: int = 0, parent=None):
        super().__init__("", parent)
        self._verb = verb
        self.set_count(count)
        self.setChecked(False)

    def set_count(self, count: int):
        """count＝0：目錄沒有選取，不能開。"""
        i18n.set_text(self, f"只{self._verb}選取的 {count} 章" if count
                      else f"只{self._verb}選取的章節（先在目錄選取章節）")
        self.setEnabled(bool(count))
        if not count:
            self.setChecked(False)


class ThemeButton(QToolButton):
    """工具列的主題按鈕：按鈕上畫目前主題的雙色圓點（左半桌面色、右半主色），
    點了跳出主題選單。選單依序列出淺色系、分隔線、深色系，目前的主題打勾。"""

    themeSelected = Signal(str)

    def __init__(self, themes, tooltip: str, parent=None):
        super().__init__(parent)
        self._themes = list(themes)
        self._current = None
        self.setObjectName("toolbarButton")
        self.setProperty("filled", True)
        self.setFixedSize(CTL, CTL)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(ICON_LG, ICON_LG))
        self.clicked.connect(self._show_menu)

    def set_current(self, name: str):
        self._current = name
        tokens = next((t for t in self._themes if t.name == name), self._themes[0])
        self.setIcon(icons.make_swatch_icon(tokens.desk, tokens.key, ICON_LG))

    def build_menu(self) -> QMenu:
        """組出選單（不 exec，方便測試）。"""
        menu = QMenu(self)
        previous_dark = None
        for tokens in self._themes:
            if previous_dark is not None and tokens.is_dark != previous_dark:
                menu.addSeparator()
            previous_dark = tokens.is_dark
            # 「\t」後面的字會靠右顯示（選單的快速鍵欄位），拿來放目前主題的打勾。
            label = i18n.T(tokens.label) + ("\t✓" if tokens.name == self._current else "")
            action = menu.addAction(icons.make_swatch_icon(tokens.desk, tokens.key, ICON), label)
            action.setIconVisibleInMenu(True)
            action.setData(tokens.name)
            action.triggered.connect(lambda _checked=False, name=tokens.name: self.themeSelected.emit(name))
        return menu

    def _show_menu(self):
        menu = self.build_menu()
        menu.exec(self.mapToGlobal(QPoint(0, self.height() + S4)))
        menu.deleteLater()


class FlowLayout(QLayout):
    """由左到右排，排不下就換行。

    固定格線（例如一列 4 個）在寬視窗會在右邊留一大塊空白、在窄視窗又會
    撐出邊界；這個版面照實際寬度決定一列放幾個。uniform=True 時每一格都用
    最寬那一項的寬度，排出來仍然像對齊的表格，只是欄數會跟著寬度變。"""

    def __init__(self, parent=None, h_spacing: int = S16, v_spacing: int = S8, uniform: bool = False):
        super().__init__(parent)
        self._items: list = []
        self._h_spacing = h_spacing
        self._v_spacing = v_spacing
        self._uniform = uniform
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._visible_items():
            size = size.expandedTo(item.minimumSize())
        if self._uniform:
            size.setWidth(max(size.width(), self._cell_width()))
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _visible_items(self):
        return [item for item in self._items if not item.isEmpty()]

    def _cell_width(self) -> int:
        return max((item.sizeHint().width() for item in self._visible_items()), default=0)

    def _do_layout(self, rect, test_only: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y, line_height = area.x(), area.y(), 0
        cell = self._cell_width() if self._uniform else 0
        for item in self._visible_items():
            hint = item.sizeHint()
            width = cell or hint.width()
            if line_height and x + width > area.right() + 1:
                x = area.x()
                y += line_height + self._v_spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(width, hint.height())))
            x += width + self._h_spacing
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


def flow_container(uniform: bool = False, h_spacing: int = S16, v_spacing: int = S8):
    """回傳（放在一般版面裡的 QWidget, 往裡面加元件用的 FlowLayout）。

    包一層 QWidget 是為了讓外層的 QVBoxLayout 照「這個寬度需要幾列」給高度。"""
    widget = QWidget()
    layout = FlowLayout(widget, h_spacing=h_spacing, v_spacing=v_spacing, uniform=uniform)
    policy = widget.sizePolicy()
    policy.setHeightForWidth(True)
    widget.setSizePolicy(policy)
    return widget, layout


def fit_window_to_screen(window):
    """把視窗的大小與位置夾回它「現在所在的螢幕」的可用範圍（含標題列）。"""
    screen = window.screen() or QGuiApplication.primaryScreen()
    if screen is None:
        return
    available = screen.availableGeometry()
    frame = window.frameGeometry()
    extra_width = frame.width() - window.width()
    extra_height = frame.height() - window.height()
    width = max(window.minimumWidth(), min(window.width(), available.width() - extra_width))
    height = max(window.minimumHeight(), min(window.height(), available.height() - extra_height))
    if (width, height) != (window.width(), window.height()):
        window.resize(width, height)
        frame = window.frameGeometry()
    x = min(max(frame.x(), available.left()), max(available.left(), available.right() - frame.width() + 1))
    y = min(max(frame.y(), available.top()), max(available.top(), available.bottom() - frame.height() + 1))
    if (x, y) != (frame.x(), frame.y()):
        window.move(x, y)


class _KeepOnScreen(QObject):
    """對話框顯示出來之後，照它實際所在的螢幕再夾一次。

    對話框還沒顯示時，Qt 回報的螢幕是「主螢幕」，不是主視窗所在的那一台；
    主視窗在直立螢幕上時，照主螢幕算出來的大小會整個超出去（實際發生過）。
    所以一定要等顯示之後、位置確定了再量一次。"""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show:
            # 綁在 watched 上：零延遲之前視窗就被刪掉（關得很快）時 Qt 會取消這次呼叫，不會碰到已刪除的物件。
            QTimer.singleShot(0, watched, lambda: fit_window_to_screen(watched))
        return False


def keep_on_screen(dialog):
    guard = _KeepOnScreen(dialog)
    dialog.installEventFilter(guard)
    dialog._keep_on_screen = guard     # 留住參照，免得被回收


def size_dialog(dialog, width: int, height: int):
    """依對話框想要的大小開，但不超過螢幕可用範圍的九成。

    螢幕用「主視窗所在的那一台」算（對話框自己還沒顯示，問不準）；顯示之後
    再照實際位置夾一次（keep_on_screen）。直立或小螢幕上，寫死的 900×640
    會有一截在畫面外，而且對話框沒有工作列可以把它拖回來。"""
    parent = dialog.parentWidget()
    screen = (parent.window().screen() if parent is not None else None) or dialog.screen() \
        or QGuiApplication.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        width = min(width, int(available.width() * 0.9))
        height = min(height, int(available.height() * 0.9))
    dialog.resize(width, height)
    keep_on_screen(dialog)


def slider_with_spin(layout, label_text, value_range, value, suffix):
    """數值設定：標籤＋拉桿＋數字框（單位寫在數字框裡），拉桿與數字框互相同步；回傳（拉桿, 數字框）。"""
    label = QLabel(label_text)
    label.setObjectName("fileLabel")
    layout.addWidget(label)
    value = max(value_range[0], min(value_range[1], int(value)))
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(*value_range)
    slider.setValue(value)
    slider.setMinimumWidth(72)
    layout.addWidget(slider, 1)
    spin = QSpinBox()
    spin.setRange(*value_range)
    spin.setValue(value)
    spin.setSuffix(i18n.T(suffix))
    spin.setMinimumWidth(104)          # 兩位數＋單位＋上下箭頭
    layout.addWidget(spin)
    spin.valueChanged.connect(slider.setValue)

    def follow(new_value):
        if spin.value() != new_value:
            spin.blockSignals(True)
            spin.setValue(new_value)
            spin.blockSignals(False)
    slider.valueChanged.connect(follow)
    return slider, spin


class PanelScroll(QScrollArea):
    """側邊卡片的內容區：視窗矮時整段捲動，不會把按鈕壓扁、也不會把視窗的最小高度撐高。
    內容放在 content 裡。

    捲動區預設不會把內容的最小寬度往上回報，卡片就能被拉得比內容還窄，
    下拉框、按鈕直接超出卡片邊界。這裡把「內容最小寬度＋捲軸寬度」當成
    自己的最小寬度，卡片最窄就只到剛好裝得下內容。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panelScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content = QWidget()
        self.content.setObjectName("panelScrollContent")
        self.setWidget(self.content)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        width = (self.content.minimumSizeHint().width() + self.verticalScrollBar().sizeHint().width()
                 + 2 * self.frameWidth())
        return QSize(max(hint.width(), width), hint.height())


class Card(QFrame):
    """帶圓角、細邊框的卡片容器，取代明顯的分隔線。

    刻意不用 QGraphicsDropShadowEffect：那會把卡片整個子樹（含裡面的文字）
    丟進離屏緩衝區做合成，圓角外側沒蓋到的方形區域會被當成不透明範圍去
    投影，變成圓角後面露出方形陰影；文字也會因為多一層合成而變得毛邊。
    只靠背景色深淺加一條極淡的邊框，就足夠跟底色分出層次了。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)


class AppWidgetPolisher(QObject):
    """裝在 QApplication 上，每個元件套完樣式表（Polish 事件）之後補兩件事。
    整個程式（含之後才開的對話框、右鍵選單、下拉選單）都要處理，所以用
    全域事件過濾器，不必在每個建立元件的地方各改一次。

    1. 字型完整微調（hinting）：中文字筆畫才會對齊像素、不糊。只在程式
       啟動時設定 app 字型不夠——樣式表在 Polish 之後還會再發一次字型變更、
       重新計算字型，這個設定就被丟掉，選單、下拉清單、狀態列會退回模糊的
       預設值（實機逐一追過事件）。所以 FontChange 也要攔：只在不是完整
       微調時才補設，補設後的那次 FontChange 就不會再動作，不會無限循環。
    2. 下拉框改用 QStyledItemDelegate：預設的 delegate 會忽略樣式表的
       ::item 規則（列高、圓角、hover 底色都吃不到），選單就只剩系統原生
       那種擠在一起、目前項目外面套一個黑框的樣子。
    3. 下拉框的最小寬度不再由最長的選項決定：否則卡片拉到最窄時，下拉框
       撐不下去就會連同整個面板內容一起超出卡片邊界。放不下時 Qt 會自動
       截斷顯示中的文字，展開的清單仍然完整。
    5. 按鈕不接受滑鼠點擊取得焦點（只接受 Tab）：「產生」這類一次動作的
       按鈕按完會一直掛著焦點框，看起來像還開著。按鈕行為的規則見 UI_RULES.md。
    6. 捲動區一律預留直向捲軸的位置（見 reserve_scrollbar_gutter）。
    7. 點得下去的元件用手指游標。
    8. 選單不畫 Qt 自己帶的圖示（右鍵選單的剪下、貼上…）：那些圖示的顏色跟著 Windows 的深淺色走，
       不跟本程式的主題，淺色主題會變成白底白圖示。要畫的（主題色塊）自己設 setIconVisibleInMenu。
    9. 鍵盤焦點框（FocusRing）：最後一次操作是鍵盤才畫，用滑鼠就收起來。
    10. 進度條只有一條細線，數字寫在它上面的文字裡。"""

    _HINTING = QFont.HintingPreference.PreferFullHinting

    _KINDS = {QEvent.Type.Polish, QEvent.Type.FontChange, QEvent.Type.Show, QEvent.Type.KeyPress,
              QEvent.Type.MouseButtonPress}

    def __init__(self, parent=None):
        super().__init__(parent)
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus)
        self._keyboard = False
        self._ring = None
        QApplication.instance().focusChanged.connect(self._on_focus_changed)

    def focus_ring(self) -> FocusRing:
        # 框掛在別人的視窗裡，那個視窗關掉時會一起被刪掉
        if self._ring is None or not isValid(self._ring):
            self._ring = FocusRing()
        return self._ring

    def _on_focus_changed(self, _old, new):
        if self._keyboard and new is not None:
            self.focus_ring().show_for(new)
        elif self._ring is not None and isValid(self._ring):
            self._ring.show_for(None)

    def _track_input(self, kind, event):
        if kind == QEvent.Type.MouseButtonPress:
            if self._keyboard:
                self._keyboard = False
                self._on_focus_changed(None, None)
        elif not self._keyboard and event.key() in FocusRing._KEYS:
            self._keyboard = True
            self._on_focus_changed(None, QApplication.focusWidget())

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind not in self._KINDS:              # 每個事件都會經過這裡，不處理的盡早離開
            return False
        if kind in (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress):
            self._track_input(kind, event)
            return False
        if not isinstance(watched, QWidget):
            return False
        # 4. 介面切成簡體時，之後才打開的對話框、右鍵選單在顯示前轉換文字。
        if kind == QEvent.Type.Show:
            if i18n.is_simplified() and watched.isWindow():
                i18n.retranslate(watched)
            return False
        font = watched.font()
        if font.hintingPreference() != self._HINTING:
            font.setHintingPreference(self._HINTING)
            watched.setFont(font)
        if kind == QEvent.Type.Polish:
            self._polish(watched)
        return False

    @staticmethod
    def _polish(watched):
        if (isinstance(watched, (QPushButton, QToolButton))
                and watched.focusPolicy() in (Qt.FocusPolicy.StrongFocus, Qt.FocusPolicy.ClickFocus)):
            watched.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if isinstance(watched, QComboBox) and not watched.property("styledPopup"):
            watched.setProperty("styledPopup", True)
            watched.setItemDelegate(QStyledItemDelegate(watched))
            watched.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            watched.setMinimumContentsLength(3)
        if isinstance(watched, QAbstractScrollArea):
            reserve_scrollbar_gutter(watched)
        if isinstance(watched, QProgressBar):
            watched.setTextVisible(False)
        # 7. 點得下去的一律是手指游標（按鈕、勾選框、開關、分頁、下拉框），在這裡統一套，
        #    新元件不用各自設定；輸入框、本文是文字游標，表格、目錄這種選取清單維持箭頭。
        if isinstance(watched, _CLICKABLE) and not watched.testAttribute(Qt.WidgetAttribute.WA_SetCursor):
            watched.setCursor(Qt.CursorShape.PointingHandCursor)


_CLICKABLE = (QAbstractButton, QComboBox, QTabBar)


def reserve_scrollbar_gutter(area):
    """直向捲軸一直佔著位置，不需要捲動時畫成透明：視窗變矮、捲軸冒出來時，
    內容寬度不會突然變窄、整個版面往左跳一下。下拉清單、補全這類彈出的清單不處理。"""
    if area.property("gutterReserved") or area.window().windowType() == Qt.WindowType.Popup:
        return
    area.setProperty("gutterReserved", True)
    if area.verticalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAsNeeded:
        return
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    bar = area.verticalScrollBar()

    def mark_idle(minimum, maximum):
        idle = maximum <= minimum
        if bar.property("idle") != idle:
            bar.setProperty("idle", idle)
            bar.style().unpolish(bar)
            bar.style().polish(bar)
            bar.update()

    bar.rangeChanged.connect(mark_idle)
    mark_idle(bar.minimum(), bar.maximum())


def make_card_header(title_text: str, with_stretch: bool = True):
    """回傳（標題列 widget, 可以繼續往右塞按鈕的 layout）。

    with_stretch=False 是給「自己要放一個會撐滿剩餘空間的元件」的呼叫端用的
    （本文卡片的麵包屑）：留著這裡的彈簧的話，兩者會平分空間。"""
    header = QWidget()
    header.setObjectName("cardHeader")
    header.setFixedHeight(BAR)
    layout = QHBoxLayout(header)
    layout.setContentsMargins(S16, 0, S8, 0)
    layout.setSpacing(S4)
    title = QLabel(title_text)
    title.setObjectName("cardTitle")
    layout.addWidget(title)
    if with_stretch:
        layout.addStretch(1)
    return header, layout


class ElidedLabel(QLabel):
    """長文字用「…」截掉，而且絕對不會把版面撐寬。

    本文卡片的麵包屑會放整條「卷 / 章」路徑，遇到很長的標題時，一般的
    QLabel 會把這串文字的寬度回報成自己的最小寬度，整張卡片跟著被撐開、
    擠掉旁邊的目錄；切到別章時卡片寬度還會跳來跳去。這裡把水平尺寸策略
    設成 Ignored（完全不理會文字寬度），文字則照目前實際寬度截斷。"""

    clicked = Signal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def setText(self, text: str):
        self._full_text = text
        self.setToolTip(text)
        self._apply_elide()

    def text(self) -> str:
        return self._full_text

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_elide()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    _ELIDE = Qt.TextElideMode.ElideRight

    def _apply_elide(self):
        metrics = self.fontMetrics()
        super().setText(metrics.elidedText(self._full_text, self._ELIDE, max(0, self.contentsRect().width())))

    def is_elided(self) -> bool:
        return QLabel.text(self) != self._full_text


class MiddleElidedLabel(ElidedLabel):
    """檔名：頭尾都重要（書名在前、作者跟副檔名在後）。夠寬時照全文；不夠時中間用「…」省略，
    最小寬度固定（MIN_WIDTH），很長的檔名不會把右邊的大小、編碼、關閉檔案擠掉，也不會把視窗最小寬度撐到螢幕外。
    text() 照樣是完整的檔名，滑鼠移上去也看得到完整的。"""

    MIN_WIDTH = 160
    _ELIDE = Qt.TextElideMode.ElideMiddle

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full_text) + 4, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(min(self.MIN_WIDTH, self.sizeHint().width()), super().minimumSizeHint().height())

    def setText(self, text: str):
        super().setText(text)
        self.updateGeometry()


class VDivider(QFrame):
    """直的 1px 分隔線（工具列上分開兩組按鈕），顏色同 Divider。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("divider")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(LINE)
        self.setFixedHeight(S24)


class _DialogEnterKey(QObject):
    """視窗裡按 Enter 做什麼，由 dialog_frame 統一裝上，每個視窗不用（也不要）自己 setDefault。

    1. 主要按鈕（objectName 是 primary）就是預設按鈕，在視窗顯示時才設定：按鈕還沒放進視窗就 setDefault 的話，
       QDialog 不知道有這顆預設按鈕，顯示時會改挑 Tab 順序的第一顆，按 Enter 就變成「取消」。
       套了樣式表時按鈕列會重排 Tab 順序，Windows 上剛好挑對，所以不能靠試跑一次沒事就當作沒問題。
    2. 工具視窗（enter_submits=False）：輸入框、數字框、表格裡按 Enter 只做那一欄自己的事（加標點、從範例產生…）。
       沒被吃掉的 Enter 會一路傳到對話框，按下主要按鈕（保存並重掃、刪除已勾選項目），視窗就關了或內容被改了。
       焦點在按鈕上時按 Enter 照常按那顆按鈕（按鈕自己會處理，不會傳到這裡）。
    3. 工具視窗一打開，焦點不能停在主要按鈕上：Tab 順序的第一個是按鈕（上移、換一個檔案…）時，QDialog 會把
       焦點改給預設按鈕，選檔時多按到的一下 Enter 就直接合併、加入了。改放在表格上。"""

    def __init__(self, dialog, body_host, enter_submits: bool):
        super().__init__(dialog)
        self._body_host = body_host
        self._enter_submits = enter_submits

    def eventFilter(self, dialog, event):
        if event.type() == QEvent.Type.Show and not event.spontaneous():
            # 只看按鈕列的：內容裡也可能有一顆實心按鈕（可疑章節的「加入已勾選項目」），它只管那一頁
            primary = next((button for button in dialog.findChildren(QPushButton, "primary")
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


def dialog_frame(dialog, margins=(S16, S16, S16, S12), enter_submits: bool = False, intro: str = ""):
    """功能視窗的版面：上面放內容，最下面一條貫穿整個視窗的分隔線，線下面是按鈕列（底列的底色）。
    回傳（內容用的 QVBoxLayout, 按鈕列用的 QHBoxLayout）。

    enter_submits：只有簡單的確認視窗（新增章節、匯出設定…）在輸入框按 Enter 等於按主要按鈕；
    工具視窗的 Enter 只做那一欄的事。主要按鈕的 objectName 設成 primary 就會是預設按鈕（見 _DialogEnterKey）。
    intro：內容最上面一行灰字，一句話說明這個視窗做什麼（不重複視窗標題）。"""
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    body_host = QWidget()
    dialog.installEventFilter(_DialogEnterKey(dialog, body_host, enter_submits))
    body = QVBoxLayout(body_host)
    left, top, right, bottom = margins
    body.setContentsMargins(left, top, right, bottom)
    body.setSpacing(S12)
    if intro:
        label = QLabel(intro)
        label.setObjectName("dialogIntro")
        label.setWordWrap(True)
        body.addWidget(label)
    outer.addWidget(body_host, 1)
    outer.addWidget(Divider())
    footer_host = QWidget()
    footer_host.setObjectName("dialogFooter")
    footer_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    footer = QHBoxLayout(footer_host)
    footer.setContentsMargins(left, S8, right, S8)
    footer.setSpacing(S8)
    outer.addWidget(footer_host)
    return body, footer


def pinned_section(dialog, margins=(S16, S12, S16, S12)) -> QVBoxLayout:
    """dialog_frame 的按鈕列上面再加一段固定在底部的設定（每個分頁都用得到的，例如辨識章節的標題最長）：
    跟按鈕列一樣用貫穿整個視窗的分隔線隔開，不隨內容捲走。回傳放設定用的 QVBoxLayout。"""
    outer = dialog.layout()
    host = QWidget()
    section = QVBoxLayout(host)
    section.setContentsMargins(*margins)
    section.setSpacing(S12)
    index = outer.count() - 2          # 按鈕列那條分隔線的位置
    outer.insertWidget(index, host)
    outer.insertWidget(index, Divider())
    return section


class GripSplitter(QSplitter):
    """工具視窗裡上下兩區中間可以拖的分隔：中間畫一條 1px 的線，跟 Divider 同色、同粗細（樣式表畫的漸層線
    在 150% 縮放下會變成兩三個像素、跟旁邊的分隔線粗細不一），滑鼠移上去變粗、變主色，游標變成上下箭頭。"""

    def __init__(self, orientation=Qt.Orientation.Vertical, parent=None):
        super().__init__(orientation, parent)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(S12)

    def createHandle(self):
        return _GripHandle(self.orientation(), self)


class _GripHandle(QSplitterHandle):
    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def paintEvent(self, event):
        if not self.isEnabled():
            return                      # 停用（旁邊那區收起來、沒有東西可以調）：不畫線
        tokens = active_tokens()
        color, thick = (tokens.key, FOCUS) if self.underMouse() else (tokens.line, LINE)
        painter = QPainter(self)
        if self.orientation() == Qt.Orientation.Vertical:
            painter.fillRect(0, self.height() // 2, self.width(), thick, QColor(color))
        else:
            painter.fillRect(self.width() // 2, 0, thick, self.height(), QColor(color))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange:
            vertical = self.orientation() == Qt.Orientation.Vertical
            self.setCursor(Qt.CursorShape.ArrowCursor if not self.isEnabled()
                           else Qt.CursorShape.SplitVCursor if vertical else Qt.CursorShape.SplitHCursor)
            self.update()
        super().changeEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class ConditionNote(QWidget):
    """設定「現在沒作用」時寫在它底下的原因：圓圈驚嘆號＋一句話（只在沒作用時出現，
    一般開關的說明照舊寫在狀態列，不每個都掛一行）。"""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        self.icon = QLabel()
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.label = QLabel(text)
        self.label.setObjectName("fileLabel")
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        self.refresh_theme()
        self.hide()

    def refresh_theme(self):
        self.icon.setPixmap(icons.make_icon("circle-alert", active_tokens().warn, ICON).pixmap(ICON, ICON))
        self.icon.setFixedSize(ICON, max(ICON, self.label.fontMetrics().height()))


class TocDelegate(QStyledItemDelegate):
    """目錄每一列的字：部（ROLE）小一級、卷半粗。"""

    ROLE = Qt.ItemDataRole.UserRole + 41

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        part = bool(index.data(self.ROLE))
        if part or index.model().hasChildren(index):
            font = QFont(option.font)
            if part:
                font.setPixelSize(FS_SM)
            else:
                font.setWeight(QFont.Weight.DemiBold)
            option.font = font
            option.fontMetrics = QFontMetrics(font)


class TocTree(QTreeWidget):
    """目錄樹，一列自己畫：底色（選取、滑過）從縮排一路鋪到底，是完整的一塊；箭頭用圖示畫。
    樣式表做不到：縮排和標題會各自上色、中間有一道縫，::branch 的圖片會被拉大、有鋸齒，
    部的分隔列（FOLD_ROLE）沒有子項目，Qt 也不會替它畫箭頭。"""

    FOLD_ROLE = Qt.ItemDataRole.UserRole + 42

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = QModelIndex()
        self.setMouseTracking(True)

    def _set_hover(self, index):
        if index != self._hover:
            self._hover = index
            self.viewport().update()

    def mouseMoveEvent(self, event):
        self._set_hover(self.indexAt(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Leave:
            self._set_hover(QModelIndex())
        return super().viewportEvent(event)

    def drawRow(self, painter, option, index):
        tokens = active_tokens()
        selected = self.selectionModel().isSelected(index)
        if selected or index == self._hover:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor(tokens.sel if selected else tokens.control))
            painter.drawRoundedRect(QRectF(option.rect), R_SM, R_SM)
            painter.restore()
        cell = self.visualRect(index)
        self.drawBranches(painter, QRect(0, cell.top(), cell.left(), cell.height()), index)
        item = QStyleOptionViewItem(option)
        item.rect = cell
        item.widget = self
        item.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver
                        | QStyle.StateFlag.State_HasFocus)
        if selected:
            font = QFont(item.font)
            font.setWeight(QFont.Weight.DemiBold)
            item.font = font
        self.itemDelegate().paint(painter, item, index)

    def drawBranches(self, painter, rect, index):
        if index.data(self.FOLD_ROLE) or index.model().hasChildren(index):
            name = "chevron-down" if self.isExpanded(index) else "chevron-right"
            cell = QRect(rect.right() - self.indentation() + 1, rect.top(), self.indentation(), rect.height())
            icons.make_icon(name, active_tokens().ink, IMAGE_PX).paint(painter, cell)


class Divider(QFrame):
    """1px 分隔線，顏色吃主題的 line token。

    不用 QFrame 的 HLine：HLine 是 Qt 自己用調色盤畫的陰影線，樣式表
    改不到它的顏色，畫出來會比卡片邊框、標題列底線深一截。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("divider")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(LINE)


class ClickableLabel(QLabel):
    """點得下去的標籤（例如本文右下角的縮放比例：點一下回到 100%）。"""

    clicked = Signal()
    double_clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _ThemedIcon:
    """按鈕上的圖示：跟按鈕的字同色（主要按鈕是主色上的字、strong 是主色、risk 是提醒色），停用時變淡。
    滑過、開啟中只換底色，圖示不換色。"""

    _ROLES = {"primary": "key_text", "strong": "key", "risk": "warn"}

    _icon_gap = 0             # 圖示跟文字之間，除了 Qt 固定的 4px 再多留幾 px

    def _init_icon(self, icon_name: str, size: int = ICON, gap: int = 0):
        self._icon_name, self._icon_px, self._icon_gap = icon_name, size, gap
        self.refresh_theme()

    def set_icon_name(self, icon_name: str):
        self._icon_name = icon_name
        self.refresh_theme()

    def icon_color(self) -> str:
        role = self._ROLES.get(self.objectName(), "ink") if self.isEnabled() else "faint"
        return getattr(active_tokens(), role)

    def refresh_theme(self):
        self.setIconSize(QSize(self._icon_px + self._icon_gap, self._icon_px))
        self.setIcon(icons.make_icon(self._icon_name, self.icon_color(), self._icon_px, self._icon_gap))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.EnabledChange:
            self.refresh_theme()
        super().changeEvent(event)


# 大家都認得的標準圖示可以沒有底；其他只有圖示的按鈕要有淡底，靜止時就看得出能按
_BARE_ICONS = {"undo-2", "redo-2", "refresh-cw", "fold-vertical", "unfold-vertical", "arrow-up-to-line",
               "arrow-down-to-line", "chevron-left", "chevron-right", "ellipsis", "locate", "x"}


class IconButton(_ThemedIcon, QToolButton):
    """只有圖示的按鈕（一定要給滑鼠提示），正方形。ctl：""＝32、"sm"＝28、"xs"＝24。"""

    _SIDES = {"": CTL, "sm": CTL_SM, "xs": CTL_XS}

    def __init__(self, icon_name: str, tooltip: str, *, ctl: str = "", parent=None):
        super().__init__(parent)
        self._init_icon(icon_name)
        self.setFixedSize(self._SIDES[ctl], self._SIDES[ctl])     # 樣式表的最小寬高會再被加上原生的 3px
        self.setProperty("filled", icon_name not in _BARE_ICONS)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)


class IconTextButton(_ThemedIcon, QPushButton):
    """圖示＋文字的按鈕（工具列的動作等），支援 checkable 的「開啟中」樣式。

    用 QPushButton 而不是 QToolButton：QToolButton 的「文字在圖示旁」模式
    會把圖示＋文字靠左排，按鈕比內容寬時右邊空一截；QPushButton 會把
    整組內容水平、垂直都置中。不接受鍵盤焦點：點工具列按鈕不該把焦點
    從本文搶走，也不會因為取得焦點而多出一圈焦點框。"""

    def __init__(self, icon_name: str, text: str, *, checkable: bool = False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("toolbarButton")
        # 視窗太窄時只顯示圖示（見 set_compact）。文字仍然記在 _label 裡，
        # text() 回傳的一律是完整文字，繁簡切換才有東西可以轉。
        self._label = text
        self._compact = False
        self._init_icon(icon_name, gap=S4 if text else 0)
        self.setCheckable(checkable)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def setText(self, text: str):
        self._label = text
        super().setText("" if self._compact else text)

    def text(self) -> str:
        return self._label

    def set_compact(self, compact: bool):
        """只顯示圖示／圖示加文字。功能與提示文字都不變。"""
        if compact == self._compact:
            return
        self._compact = compact
        self._icon_gap = 0 if compact or not self._label else S4
        self.refresh_theme()
        super().setText("" if compact else self._label)


class CardButton(_ThemedIcon, QPushButton):
    """卡片裡的一般按鈕（掃描非正文內容、辨識章節…）：圖示、文字靠左，上下好幾顆時圖示才對得齊。"""

    def __init__(self, icon_name: str, text: str, *, parent=None):
        super().__init__(text, parent)
        self.setObjectName("cardButton")
        self._init_icon(icon_name, gap=S4)


class MenuButton(QPushButton):
    """按了跳出選單的按鈕：文字靠左、箭頭固定在右邊。
    箭頭自己畫：樣式表的 ::menu-indicator 一設，靠左的文字就會貼到按鈕最左邊。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("menuButton")

    def paintEvent(self, _event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        tokens = active_tokens()
        color = tokens.ink if self.isEnabled() else tokens.faint
        arrow = QRect(self.width() - S8 - IMAGE_PX, (self.height() - IMAGE_PX) // 2, IMAGE_PX, IMAGE_PX)
        icons.make_icon("chevron-down", color, IMAGE_PX).paint(painter, arrow)
        painter.end()


class RailButton(_ThemedIcon, QToolButton):
    """左側圖示列的一格：圖示在上、兩個字的名稱在下，名稱一直顯示（不靠滑鼠提示）。
    不接受焦點，點了焦點留在本文。"""

    def __init__(self, icon_name: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("railButton")
        self.setText(text)
        self.setCheckable(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self._init_icon(icon_name, ICON_LG)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def nextCheckState(self):
        # 按下去開關哪張卡片由圖示列決定（一次只開一張），按鈕自己不切換
        pass


class SideRail(QFrame):
    """最左邊直立的圖示列：一格一張功能卡片，按一下打開、再按一下收起，一次只開一張。
    貼在卡片旁邊，不用把滑鼠移到上方的工具列。items：[(代號, 圖示, 名稱)]。"""

    toggled = Signal(str)      # 按了哪一格（代號）

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(S4, S4, S4, S4)
        layout.setSpacing(S4)
        self.buttons: dict[str, RailButton] = {}
        for key, icon_name, text in items:
            button = RailButton(icon_name, text)
            button.clicked.connect(lambda _checked=False, key=key: self.toggled.emit(key))
            self.buttons[key] = button
            layout.addWidget(button)
        layout.addStretch(1)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

    def set_active(self, key: str | None):
        for name, button in self.buttons.items():
            button.setChecked(name == key)


class Editor(QPlainTextEdit):
    """章節結構（force_lv1/2、忽略集合…）跟正文綁在一起，Qt 內建的
    QTextDocument undo 只認得文字、不認得這些——所以 Ctrl+Z／Ctrl+Shift+Z
    在這裡整組攔截下來，交給 MainWindow 自己的快照式復原系統處理，
    不落回 QPlainTextEdit 內建（只復原文字、會讓結構跟正文脫節）的版本。"""

    undo_requested = Signal()
    redo_requested = Signal()
    # Ctrl＋滾輪調整預覽字級：+1 放大、-1 縮小；Ctrl+0 送 0 代表回到 100%。
    zoom_requested = Signal(int)
    # 把 TXT 檔拖進本文：交給主視窗開檔，而不是把檔案路徑當文字插進本文。
    file_dropped = Signal(list)         # 拖進來的檔案（一次拖好幾個檔時是合併）
    file_drag_entered = Signal()        # 拖著檔案進到本文：開著檔案時主視窗會蓋上放置區

    def __init__(self, parent=None):
        super().__init__(parent)
        # 復原走 MainWindow 的快照系統；Qt 自己的復原堆疊開著的話，每次套標題格式都會存一份，
        # 大檔累積上百萬步。
        self.setUndoRedoEnabled(False)
        self._wheel_accum = 0
        self._show_whitespace = False
        # 合併下行標題的預覽：接上章名的標題段落、暫時藏起來的行
        self._preview_blocks: list = []
        self._hidden_blocks: list = []
        self._read_colors()
        self.cursorPositionChanged.connect(self._reveal_cursor_block)

    # --- 拖曳開檔 -------------------------------------------------------

    def dragEnterEvent(self, event):
        if dropped_paths(event):
            event.acceptProposedAction()
            self.file_drag_entered.emit()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if dropped_paths(event):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        files = dropped_paths(event)
        if files:
            event.acceptProposedAction()
            self.file_dropped.emit(files)
            return
        super().dropEvent(event)

    def insertFromMimeData(self, source):
        """貼上、拖進來的文字跟開檔一樣清理（strip_invisible_chars）：網頁複製的文字常帶 U+2028、
        U+2029，留在本文裡 block 數會跟 raw_lines 的行數對不上，之後刪章、設層級會動到別的行。"""
        if not source.hasText():
            super().insertFromMimeData(source)
            return
        text = strip_invisible_chars(source.text())[0]
        if text:
            self.textCursor().insertText(text)
            self.ensureCursorVisible()

    # --- 顯示空格 -------------------------------------------------------

    def set_show_whitespace(self, enabled: bool):
        self._show_whitespace = enabled
        self.viewport().update()

    def _read_colors(self):
        tokens = active_tokens()
        self._whitespace_color = QColor(tokens.faint)
        self._trailing_color = QColor(tokens.mark)
        self._trailing_color.setAlpha(60 if tokens.is_dark else 38)
        self._preview_color = QColor(tokens.pencil)

    def refresh_theme(self):
        self._read_colors()
        if self._preview_blocks:
            self._color_title_preview()
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._show_whitespace:
            self._paint_whitespace(event.rect())

    # --- 合併下行標題的預覽 ---------------------------------------------

    def set_title_preview(self, appended: dict, hidden_rows):
        """「自動合併標題」開著時：本文一個字都不改，只在畫面上把章名接在標題後面
        （藍筆），原本放章名的那幾行先藏起來。appended 是 行號 → 要接上去的章名。

        章名放在那一段排版用的「預編輯區」（輸入法組字用的同一套）：會跟著換行、撐高那一段，
        窄視窗也看得到整個章名（原本畫在標題後面，太長就被視窗截掉）；字型沿用標題本身。
        記在段落（QTextBlock）的排版上，使用者在前面打字、行號位移時預覽還是跟著原本那一行。"""
        document = self.document()
        for block in self._preview_blocks:
            if block.isValid():
                block.layout().setPreeditArea(-1, "")
                block.layout().setFormats([])
                document.markContentsDirty(block.position(), block.length())
        for block in self._hidden_blocks:
            if block.isValid() and not block.isVisible():
                block.setVisible(True)
                document.markContentsDirty(block.position(), block.length())
        self._preview_blocks, self._hidden_blocks = [], []
        for row, text in sorted(appended.items()):
            block = document.findBlockByNumber(row)
            if block.isValid():
                # 插在行尾隱藏標記（[::] 是 1px 的字）前面，章名才會沿用標題的字型
                marker = EXPORT_MARKER_REGEX.search(block.text())
                position = marker.start() if marker else len(block.text())
                block.layout().setPreeditArea(position, " " + text)
                self._preview_blocks.append(block)
        self._color_title_preview()
        for row in sorted(hidden_rows):
            block = document.findBlockByNumber(row)
            if block.isValid() and block.isVisible():
                block.setVisible(False)
                document.markContentsDirty(block.position(), block.length())
                self._hidden_blocks.append(block)
        self.viewport().update()

    def preview_texts(self) -> list:
        """目前接在標題後面的章名（依行序）。"""
        return [block.layout().preeditAreaText()[1:] for block in self._preview_blocks
                if block.isValid() and block.layout().preeditAreaText()]

    def _color_title_preview(self):
        document = self.document()
        preview_format = QTextCharFormat()
        preview_format.setForeground(self._preview_color)
        for block in self._preview_blocks:
            if not block.isValid():
                continue
            layout = block.layout()
            preview = QTextLayout.FormatRange()
            preview.start, preview.length = layout.preeditAreaPosition(), len(layout.preeditAreaText())
            preview.format = preview_format
            layout.setFormats([preview])
            document.markContentsDirty(block.position(), block.length())

    def _reveal_cursor_block(self):
        """游標跑進被預覽藏起來的行（尋找、方向鍵、點目錄）：那一行顯示回來，不能停在看不見的地方。"""
        block = self.textCursor().block()
        if not block.isVisible():
            block.setVisible(True)
            self.document().markContentsDirty(block.position(), block.length())
            self.viewport().update()

    def _paint_whitespace(self, clip):
        """把空白字元畫出來：半形空格「·」、全形空格「□」、Tab「→」，行尾
        多餘的空白再鋪一層淡紅底。Qt 內建的 ShowTabsAndSpaces 看不到全形
        空格，而小說縮排幾乎都是全形空格，所以自己畫；只畫畫面上看得到的
        幾行，檔案再大也不影響捲動速度。"""
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(self._whitespace_color)
        pen.setWidthF(1.0)
        offset = self.contentOffset()
        block = self.firstVisibleBlock()
        bottom = clip.bottom()
        while block.isValid():
            geometry = self.blockBoundingGeometry(block).translated(offset)
            if geometry.top() > bottom:
                break
            if block.isVisible() and geometry.bottom() >= clip.top():
                self._paint_block_whitespace(painter, pen, block, geometry.topLeft(), clip)
            block = block.next()
        painter.end()

    def _paint_block_whitespace(self, painter, pen, block, origin, clip):
        """一個段落可能折成很多視覺行；只處理跟畫面相交的那幾行。

        整段掃描在正常小說看不出差別，但硬換行整理後常出現好幾萬字的單一
        段落，那時每次重繪都要掃完整段（還要問 Qt 每個空白的座標）。"""
        text = block.text()
        if not text or not any(ch in text for ch in " \t\u3000\u00a0"):
            return
        layout = block.layout()
        stripped = len(text.rstrip(" \t\u3000\u00a0"))
        # 視覺行的起點、長度是 Qt 的位置（emoji、擴充漢字算 2），text 是 Python 字串：
        # 要換算，不然空白會畫錯位置。每個段落建一次，多行共用。
        positions = PositionMap(text)
        for line_index in range(layout.lineCount()):
            line = layout.lineAt(line_index)
            top = origin.y() + line.y()
            if top + line.height() < clip.top():
                continue
            if top > clip.bottom():
                break
            self._paint_line_whitespace(painter, pen, line, text, stripped, origin, positions)

    def _paint_line_whitespace(self, painter, pen, line, text, stripped, origin, positions):
        first = positions.to_python(line.textStart())
        last = min(len(text), positions.to_python(line.textStart() + line.textLength()))
        for index in range(first, last):
            char = text[index]
            if char not in " \t\u3000\u00a0":
                continue
            left = line.cursorToX(positions.to_qt(index))[0]
            right = line.cursorToX(positions.to_qt(index + 1))[0]
            width = right - left
            # 行尾隱藏標記前面的空白被縮成 1px，畫出來只會是雜訊。
            if width < 3:
                continue
            top = origin.y() + line.y()
            height = line.height()
            rect = QRectF(origin.x() + left, top, width, height)
            if index >= stripped:
                painter.fillRect(rect, self._trailing_color)
            center = QPointF(rect.center().x(), top + line.ascent() - line.ascent() * 0.36)
            painter.setPen(pen)
            if char == "\u3000":
                side = min(width * 0.5, line.ascent() * 0.5)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(QRectF(center.x() - side / 2, center.y() - side / 2, side, side), 1.5, 1.5)
            elif char == "\t":
                arrow = QPainterPath()
                arrow.moveTo(rect.left() + 3, center.y())
                arrow.lineTo(rect.right() - 3, center.y())
                arrow.moveTo(rect.right() - 7, center.y() - 3.5)
                arrow.lineTo(rect.right() - 3, center.y())
                arrow.lineTo(rect.right() - 7, center.y() + 3.5)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(arrow)
            else:
                painter.setBrush(self._whitespace_color)
                painter.drawEllipse(center, 1.4, 1.4)

    def wheelEvent(self, event):
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(event)
            return
        # 觸控板一次只送一小段角度，累積到一格（120）才算一步，
        # 不然輕輕一滑就會跳好幾級。
        self._wheel_accum += event.angleDelta().y()
        while abs(self._wheel_accum) >= 120:
            step = 1 if self._wheel_accum > 0 else -1
            self._wheel_accum -= 120 * step
            self.zoom_requested.emit(step)
        event.accept()

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key.Key_0
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.zoom_requested.emit(0)
            return
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo_requested.emit()
            return
        if event.matches(QKeySequence.StandardKey.Redo):
            self.redo_requested.emit()
            return
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            # Qt 的 Shift+Enter 插入 U+2028（block 裡的換行），raw_lines 會多切出一行：當一般換行
            self.textCursor().insertBlock()
            self.ensureCursorVisible()
            return
        super().keyPressEvent(event)


class Segmented(QWidget):
    """切換：底槽＋浮起的一格，選項少、只能選一個、值得直接攤開時用。options：[(代號, 名稱)]。

    整條是一個 Tab 站，左右鍵換；changed 只在使用者自己換的時候送出，程式設定用 set_value。"""

    changed = Signal(str)
    _INSET = 2                       # 底槽到浮起那一格的距離

    def __init__(self, options, *, height: int = CTL_SM, pad: int = S8, parent=None):
        super().__init__(parent)
        self._options = list(options)
        self._value = self._options[0][0]
        self._position = 0.0         # 浮起的那一格現在畫在第幾格（動畫途中是小數）
        self._hover_index = None
        self._height, self._pad = height, pad
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(160)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._move_to)
        self._fit()

    def label(self, name: str) -> str:
        return i18n.T(name)

    def value(self) -> str:
        return self._value

    def _index(self, key=None) -> int:
        return [option for option, _name in self._options].index(self._value if key is None else key)

    def set_value(self, key: str, *, animate: bool = False):
        self._animation.stop()
        self._value = key
        target = float(self._index())
        if animate and self.isVisible():
            self._animation.setStartValue(self._position)
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self._move_to(target)

    def _move_to(self, position):
        self._position = float(position)
        self.update()

    def _choose(self, index: int):
        index = max(0, min(len(self._options) - 1, index))
        key = self._options[index][0]
        if key != self._value and self.isEnabled():
            self.set_value(key, animate=True)
            self.changed.emit(key)

    # ---- 版面：每一格同寬，浮起的一格滑過去時大小不變
    def _fit(self):
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        self._cell = max(metrics.horizontalAdvance(self.label(name)) for _key, name in self._options) + 2 * self._pad
        self.setFixedSize(self._cell * len(self._options) + 2 * self._INSET, self._height)

    def _cell_rect(self, position: float) -> QRectF:
        return QRectF(self._INSET + self._cell * position, self._INSET, self._cell, self.height() - 2 * self._INSET)

    def _index_at(self, pos) -> int:
        return max(0, min(len(self._options) - 1, int((pos.x() - self._INSET) // self._cell)))

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()
        super().changeEvent(event)

    def refresh_theme(self):
        self._fit()
        self.update()

    # ---- 操作
    def mouseMoveEvent(self, event):
        index = self._index_at(event.position())
        if index != self._hover_index:
            self._hover_index = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_index = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._choose(self._index_at(event.position()))
            event.accept()

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Up: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Down: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
        else:
            self._choose(self._index() + step)

    def paintEvent(self, _event):
        tokens = active_tokens()
        enabled = self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor(tokens.control if enabled else tokens.control_off))
        painter.drawRoundedRect(QRectF(self.rect()), R_SM, R_SM)
        if self._hover_index not in (None, self._index()) and enabled:
            painter.setBrush(qcolor(tokens.control))
            painter.drawRoundedRect(self._cell_rect(self._hover_index), R_IN, R_IN)
        half = LINE / 2
        painter.setPen(QPen(QColor(tokens.edge if enabled else tokens.line), LINE))
        painter.setBrush(QColor(tokens.at) if enabled else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(self._cell_rect(self._position).adjusted(half, half, -half, -half), R_IN, R_IN)
        painter.setPen(QColor(tokens.ink if enabled else tokens.faint))
        for index, (key, name) in enumerate(self._options):
            font = QFont(self.font())
            font.setWeight(QFont.Weight.DemiBold if key == self._value else QFont.Weight.Normal)
            painter.setFont(font)
            painter.drawText(self._cell_rect(index), Qt.AlignmentFlag.AlignCenter, self.label(name))
        painter.end()


class LanguageToggle(Segmented):
    """介面文字「繁／简」切換。兩個字本身就是選項，不跟著介面轉換。"""

    toggled = Signal(bool)   # True＝簡體

    def __init__(self, parent=None):
        super().__init__([("t", "繁"), ("s", "简")], height=CTL, pad=S12, parent=parent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # 跟工具列其他按鈕一樣，不把焦點從本文搶走
        self.changed.connect(lambda key: self.toggled.emit(key == "s"))

    def label(self, name: str) -> str:
        return name

    def is_simplified(self) -> bool:
        return self.value() == "s"

    def set_simplified(self, value: bool, *, animate: bool = False):
        self.set_value("s" if value else "t", animate=animate)


DIFF_LIMIT = 400        # 前後相同的部分去掉後，中間超過這麼多字就不細比


def char_opcodes(old: str, new: str, limit: int = DIFF_LIMIT) -> list:
    """逐字比對的 difflib opcodes，但先去掉頭尾相同的部分（線性），只細比中間；
    中間還是超過 limit 字就整段當成 replace。整段交給 SequenceMatcher 在上萬個
    重複字的段落要好幾秒（C-16）；粗一點的標示只會涵蓋真的有改的中間那段。"""
    shorter = min(len(old), len(new))
    prefix = 0
    while prefix < shorter and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < shorter - prefix and old[len(old) - 1 - suffix] == new[len(new) - 1 - suffix]:
        suffix += 1
    end_old, end_new = len(old) - suffix, len(new) - suffix
    opcodes = [("equal", 0, prefix, 0, prefix)] if prefix else []
    if end_old - prefix > limit or end_new - prefix > limit:
        opcodes.append(("replace", prefix, end_old, prefix, end_new))
    elif end_old > prefix or end_new > prefix:
        middle = difflib.SequenceMatcher(None, old[prefix:end_old], new[prefix:end_new], autojunk=False)
        opcodes += [(tag, a + prefix, b + prefix, c + prefix, d + prefix)
                    for tag, a, b, c, d in middle.get_opcodes()]
    if suffix:
        opcodes.append(("equal", end_old, len(old), end_new, len(new)))
    return opcodes


class ContextPreview(QTextEdit):
    """工具視窗表格下面的「前後文」：選到的那幾行加上前後幾行。選到的那段加淡底色，
    找到的部分照本文的字色標出來；可以修正的（標點校對）直接在同一行標出改動。沒有選取時藏起來。

    選到的那段一律放在第二行：上面露出前一段的最後一行，往上捲還看得到更前面的內容
    （從最上面開始顯示的話，前面幾段很長時選到的那段會被擠到最下面、甚至看不到）。"""

    CONTEXT = 3           # 前後各幾行（空行不算）
    MAX_BODY = 20         # 選到的段落太長時只列頭尾

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("contextPreview")
        self.setReadOnly(True)
        self.setMinimumHeight(90)
        self._anchor = -1         # 選到的那段是第幾個段落（捲動定位用）
        self._last_call = None    # 最後一次 show_rows／show_fix：換主題時照新顏色重畫
        self.hide()

    def refresh_theme(self):
        """字色是寫死在 QTextCharFormat 裡的，樣式表換了也不會跟著變：照最後一次的內容重畫，捲動位置不動。"""
        if self._last_call is None or not self.isVisible():
            return
        method, args = self._last_call
        position = self.verticalScrollBar().value()
        method(*args)
        QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(position))

    def stacked_under(self, table, click_again_closes: bool = True) -> QWidget:
        """表格在上、預覽在下，中間的分隔可以拖動調整高度。click_again_closes：再點一次選到的那一列就收起預覽
        （選取只是為了看內容的表格；選取另有用途的——合併多個檔案要靠它上移、下移——傳 False）。"""
        if hasattr(table, "click_again_closes"):
            table.click_again_closes = click_again_closes
        splitter = GripSplitter()
        splitter.addWidget(table)
        splitter.addWidget(self)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        return splitter

    def _context(self, lines, start: int, end: int):
        def neighbours(rows):
            found = []
            for row in rows:
                if lines[row].strip():
                    found.append(row)
                    if len(found) == self.CONTEXT:
                        break
            return found

        return neighbours(range(start - 1, -1, -1))[::-1], neighbours(range(end + 1, len(lines)))

    def _formats(self, color: str = ""):
        """color 是 token 的名字（"mark"、"ink"…）：換主題時 refresh_theme 才換得到新主題的顏色。"""
        tokens = active_tokens()
        plain, marked, faint = QTextCharFormat(), QTextCharFormat(), QTextCharFormat()
        plain.setForeground(QColor(tokens.ink))
        marked.setForeground(QColor(getattr(tokens, color or "ink")))
        faint.setForeground(QColor(tokens.sub))
        target = QTextBlockFormat()
        target.setBackground(QColor(tokens.hit))
        return plain, marked, faint, target

    def _begin(self):
        self.clear()
        self._cursor = QTextCursor(self.document())
        self._first_block = True

    def _block(self, block_format=None):
        if not self._first_block:
            self._cursor.insertBlock(block_format or QTextBlockFormat())
        else:
            self._cursor.setBlockFormat(block_format or QTextBlockFormat())
        self._first_block = False

    def _finish(self):
        self.show()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        QTimer.singleShot(0, self._scroll_to_anchor)

    def _scroll_to_anchor(self):
        """前一段的最後一行放在最上面，選到的那段就在第二行。後面的內容不多時也要捲得到那裡：
        底下留一段跟預覽一樣高的空白。"""
        document = self.document()
        root = document.rootFrame()
        frame_format = root.frameFormat()
        if frame_format.bottomMargin() != self.viewport().height():
            frame_format.setBottomMargin(self.viewport().height())
            root.setFrameFormat(frame_format)
        block = document.findBlockByNumber(self._anchor)
        if self._anchor <= 0 or not block.isValid():
            self.verticalScrollBar().setValue(0)
            return
        previous = block.previous()
        layout = previous.layout()
        top = document.documentLayout().blockBoundingRect(previous).top()
        if layout is not None and layout.lineCount():
            top += layout.lineAt(layout.lineCount() - 1).y()
        self.verticalScrollBar().setValue(int(top))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._anchor >= 0 and self.isVisible():
            QTimer.singleShot(0, self._scroll_to_anchor)

    def show_rows(self, lines, start: int, end: int, color: str, spans=None):
        """lines 的 start～end 行（含）加淡底色、字用 color，前後各帶 CONTEXT 行。
        spans＝{行號: (起, 迄)}：那一行只有這一段用 color（網址片段、網頁字元碼），其餘照正文。"""
        self._last_call = (self.show_rows, (lines, start, end, color, spans))
        start, end = max(0, start), min(len(lines) - 1, end)
        if start > end:
            self.hide()
            return
        spans = spans or {}
        before, after = self._context(lines, start, end)
        body = list(range(start, end + 1))
        skipped = 0
        if len(body) > self.MAX_BODY:
            skipped = len(body) - self.MAX_BODY
            body = body[:self.MAX_BODY - 5] + [None] + body[-5:]
        plain, marked, faint, target = self._formats(color)
        self._begin()
        for row in before:
            self._block()
            self._cursor.insertText(lines[row], plain)
        self._anchor = len(before)
        for row in body:
            self._block(target)
            if row is None:
                self._cursor.insertText(i18n.T(f"……（中間 {skipped} 行）……"), faint)
            elif row in spans:
                left, right = spans[row]
                text = lines[row]
                self._cursor.insertText(text[:left], plain)
                self._cursor.insertText(text[left:right], marked)
                self._cursor.insertText(text[right:], plain)
            else:
                self._cursor.insertText(lines[row], marked)
        for row in after:
            self._block()
            self._cursor.insertText(lines[row], plain)
        self._finish()

    def show_fix(self, lines, start: int, end: int, after_lines: list, changed_color: str):
        """可以修正的問題：start～end 行（含）換成修正後的樣子，同一行標出改動——刪掉的字灰色加刪除線、
        補上的字用 changed_color；接起來的兩行在接縫畫一個刪掉的「↵」。前後各帶 CONTEXT 行。"""
        self._last_call = (self.show_fix, (lines, start, end, after_lines, changed_color))
        start, end = max(0, start), min(len(lines) - 1, end)
        before, after = self._context(lines, start, end)
        plain, changed, faint, target = self._formats(changed_color)
        changed.setFontWeight(QFont.Weight.Bold)
        removed = QTextCharFormat(faint)
        removed.setFontStrikeOut(True)
        old, new = "\n".join(lines[start:end + 1]), "\n".join(after_lines)
        self._begin()
        for row in before:
            self._block()
            self._cursor.insertText(lines[row], plain)
        self._anchor = len(before)
        self._block(target)

        def put(text, char_format, deleted=False):
            for index, part in enumerate(text.split("\n")):
                if index:
                    if deleted:
                        self._cursor.insertText("↵", char_format)
                    else:
                        self._block(target)
                if part:
                    self._cursor.insertText(part, char_format)

        for tag, i1, i2, j1, j2 in char_opcodes(old, new):
            if tag == "equal":
                put(new[j1:j2], plain)
                continue
            if i2 > i1:
                put(old[i1:i2], removed, deleted=True)
            if j2 > j1:
                put(new[j1:j2], changed)
        for row in after:
            self._block()
            self._cursor.insertText(lines[row], plain)
        self._finish()
        self.show()
        # 捲到選到的那幾行
        block = self.document().findBlockByNumber(len(before))
        self.setTextCursor(QTextCursor(block))
        self.ensureCursorVisible()


# ---------------------------------------------------------------- "+" snippet menus (find & replace, custom rules)
# groups: (heading, ((label, text, hint), ...)). In the text, "‸" is where the caret ends up (a selection is wrapped
# there) and «X» is a placeholder that gets selected, ready to be typed over.
_CARET, _PLACEHOLDER = "‸", ("«", "»")


def insert_snippet(line_edit: QLineEdit, template: str):
    """Insert a snippet at the caret (replacing the selection, or wrapping it at "‸")."""
    selected = line_edit.selectedText()
    text = template.replace(_CARET, selected) if _CARET in template else template
    placeholder = None
    if _PLACEHOLDER[0] in text:
        before, rest = text.split(_PLACEHOLDER[0], 1)
        inside, after = rest.split(_PLACEHOLDER[1], 1)
        placeholder = (len(before), len(inside))
        text = before + inside + after
    line_edit.insert(text)
    start = line_edit.cursorPosition() - len(text)
    if placeholder is not None:
        line_edit.setSelection(start + placeholder[0], placeholder[1])
    elif _CARET in template:
        line_edit.setCursorPosition(start + template.index(_CARET) + len(selected))
    line_edit.setFocus()


class _SnippetMenu(QMenu):
    """Clicking an item inserts it and keeps the menu open, so several pieces can be put together in one go."""

    def mouseReleaseEvent(self, event):
        action = self.activeAction()
        if action is not None and action.isEnabled() and action.data() is not None:
            action.trigger()
            return
        super().mouseReleaseEvent(event)


def snippet_menu(parent, line_edit: QLineEdit, groups) -> QMenu:
    menu = _SnippetMenu(parent)
    menu.setToolTipsVisible(True)
    for position, (heading, items) in enumerate(groups):
        if position:
            menu.addSeparator()
        header = menu.addAction(i18n.T(heading))
        header.setEnabled(False)
        for label, template, hint in items:
            shown = template.replace(_CARET, "").replace(_PLACEHOLDER[0], "").replace(_PLACEHOLDER[1], "")
            action = menu.addAction(f"　{i18n.T(label)}\t{shown}")
            action.setData(template)
            action.setToolTip(i18n.T(hint))
            action.triggered.connect(lambda _checked=False, t=template: insert_snippet(line_edit, t))
    return menu


def snippet_button(parent, line_edit, groups, tooltip: str) -> IconButton:
    """The small "+" next to an input: a menu of building blocks inserted at the caret."""
    button = IconButton("plus", tooltip)
    menu = snippet_menu(parent, line_edit, groups)
    # popup, not exec: nothing waits on the menu (it stays open while snippets are picked)
    button.clicked.connect(lambda: menu.popup(button.mapToGlobal(button.rect().bottomLeft())))
    return button


def dropped_paths(event) -> list:
    """拖進來的本機檔案路徑（拖的是文字不是檔案就是空的）。"""
    mime = event.mimeData()
    if not mime.hasUrls():
        return []
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]


class DropOverlay(QWidget):
    """拖檔案進視窗時蓋在上面的放置區：每一區一個動作，放在哪一區就做哪一件，不用再跳一個詢問視窗。
    拖出視窗（或按 Esc 取消拖曳）就收起來。zones：[(代號, 標題, 說明)]，由左到右排。"""

    dropped = Signal(str, list)       # 放在哪一區（代號）、檔案路徑（一次拖好幾個檔時不只一個）

    def __init__(self, zones, parent=None):
        super().__init__(parent)
        self.setObjectName("dropOverlay")
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(S24, S24, S24, S24)
        layout.setSpacing(S16)
        self._zones = {}
        for key, title, text in zones:
            zone = QFrame()
            zone.setObjectName("dropZone")
            zone_layout = QVBoxLayout(zone)
            zone_layout.addStretch(1)
            for label_text, name in ((title, "dropZoneTitle"), (text, "dropZoneText")):
                label = QLabel(label_text)
                label.setObjectName(name)
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                label.setWordWrap(True)
                zone_layout.addWidget(label)
            zone_layout.addStretch(1)
            layout.addWidget(zone, 1)
            self._zones[key] = zone
        self._hot = None
        self.hide()

    def cover(self):
        """蓋滿父元件、放到最上面。"""
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()

    def zone_at(self, pos) -> str | None:
        for key, zone in self._zones.items():
            if zone.geometry().contains(pos):
                return key
        return None

    def _set_hot(self, key):
        if key == self._hot:
            return
        self._hot = key
        for zone_key, zone in self._zones.items():
            zone.setProperty("hot", zone_key == key)
            zone.style().unpolish(zone)
            zone.style().polish(zone)

    def dragEnterEvent(self, event):
        if dropped_paths(event):
            event.acceptProposedAction()
            self._set_hot(self.zone_at(event.position().toPoint()))

    def dragMoveEvent(self, event):
        if dropped_paths(event):
            key = self.zone_at(event.position().toPoint())
            self._set_hot(key)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._set_hot(None)
        self.hide()

    def dropEvent(self, event):
        paths = dropped_paths(event)
        key = self.zone_at(event.position().toPoint())
        self._set_hot(None)
        self.hide()
        if paths and key:
            event.acceptProposedAction()
            self.dropped.emit(key, paths)


class StayOpenMenu(QMenu):
    """勾選式的選單：點一個選項只切換勾選、選單不關，可以一次勾好幾個（點選單外面才關）。"""

    def mouseReleaseEvent(self, event):
        action = self.activeAction()
        if action is not None and action.isEnabled() and action.isCheckable():
            action.trigger()
            return
        super().mouseReleaseEvent(event)


class ChoiceMenuButton(MenuButton):
    """一組多選（偵測類型、檢查項目）收成一顆下拉按鈕：按鈕寫「全部 8 項」「6／8 項」，
    點開是一排可以連續勾的選項，最上面「全部」一次全選或全不選（不攤開一整片勾選框，表格多出高度）。
    items：[(代號, 名稱, 說明)]；說明放在選項的滑鼠提示（選單裡的文字只放名稱）。"""

    changed = Signal()

    def __init__(self, items, checked=None, parent=None):
        super().__init__(parent=parent)
        self._menu = StayOpenMenu(self)
        self._menu.setToolTipsVisible(True)
        self._all = self._menu.addAction(i18n.T("全部"))
        self._all.setCheckable(True)
        self._all.triggered.connect(self._on_all)
        self._menu.addSeparator()
        self._actions = {}
        for key, label, hint in items:
            action = self._menu.addAction(i18n.T(label))
            action.setCheckable(True)
            action.setChecked(checked is None or key in checked)
            if hint:
                action.setToolTip(i18n.T(hint))
            action.triggered.connect(self._on_item)
            self._actions[key] = action
        self.setMenu(self._menu)
        self._refresh()

    def checked(self) -> set:
        return {key for key, action in self._actions.items() if action.isChecked()}

    def _on_all(self):
        everything = len(self.checked()) < len(self._actions)
        for action in self._actions.values():
            action.setChecked(everything)
        self._refresh()
        self.changed.emit()

    def _on_item(self):
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        count, total = len(self.checked()), len(self._actions)
        self._all.setChecked(count == total)
        text = f"全部 {total} 項" if count == total else ("未選" if not count else f"{count}／{total} 項")
        i18n.set_text(self, text)


class NoticeBar(QFrame):
    """目錄上方的提示列（漏掉的章節寫法、章號順序錯亂、預覽中）：一句話＋按鈕，
    closable 時右上角有 ✕（「這本書不再提示」，由呼叫端記住）。
    那句話在按鈕左邊放得下（折行也不比按鈕高）時按鈕放同一行，放不下才換到下一行：
    好幾條同時出現時才不會把目錄擠掉一大塊。"""

    dismissed = Signal()

    def __init__(self, closable: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("tocHint")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(S12, S8, S8 if closable else S12, S8)
        layout.setSpacing(S8)
        self._top = QHBoxLayout()
        self._top.setSpacing(S8)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self._top.addWidget(self.label, 1)
        self._button_host = QWidget()
        self._buttons = QHBoxLayout(self._button_host)
        self._buttons.setContentsMargins(0, 0, 0, 0)
        self._buttons.setSpacing(S8)
        self._top.addWidget(self._button_host, 0, Qt.AlignmentFlag.AlignVCenter)
        self._inline = True
        self.close_button = None
        if closable:
            self.close_button = IconButton("x", "這本書不再提示", ctl="sm")
            self.close_button.clicked.connect(self._dismiss)
            self._top.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self._top)
        self._below = QHBoxLayout()
        self._below.setSpacing(S8)
        self._below.addStretch(1)
        layout.addLayout(self._below)
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(0)
        self._relayout_timer.timeout.connect(self._relayout)
        self.hide()

    def add_button(self, text: str) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("ctl", "sm")
        self._buttons.addWidget(button)
        self._relayout_timer.start()
        return button

    def _fits_inline(self) -> bool:
        margins = self.layout().contentsMargins()
        room = self.width() - margins.left() - margins.right() - self._top.spacing() * 2
        if self.close_button is not None:
            room -= self.close_button.sizeHint().width()
        room -= self._button_host.sizeHint().width()
        # 那句話折成幾行也沒關係，只要不比按鈕高（放同一行不會多佔高度）
        return bool(self.label.text()) and room >= 80 and self.label.heightForWidth(room) <= self._button_host.sizeHint().height() + 4

    def _relayout(self):
        inline = self._fits_inline()
        if inline == self._inline:
            return
        self._inline = inline
        (self._top if not inline else self._below).removeWidget(self._button_host)
        if inline:
            self._top.insertWidget(1, self._button_host, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            self._below.insertWidget(0, self._button_host)

    def event(self, event):
        # 字換了（label 要求重新排版）、寬度變了、剛顯示：看按鈕放不放得進同一行
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize, QEvent.Type.Show):
            self._relayout_timer.start()
        return super().event(event)

    def _dismiss(self):
        self.hide()
        self.dismissed.emit()


class ScrollEndButtons(QFrame):
    """捲動區右下角浮著的「到最前面／到最後面」兩顆小按鈕：內容長到需要捲動時才出現，
    不佔卡片標題列的位置。按下去做什麼由呼叫端決定（top／bottom 訊號）。"""

    top_clicked = Signal()
    bottom_clicked = Signal()

    MARGIN = S12

    def __init__(self, area: QAbstractScrollArea):
        # 掛在捲動區本身、不是 viewport 上：清單捲動時 viewport 會把自己的子元件一起捲走
        super().__init__(area)
        self.setObjectName("scrollEnds")
        self._area = area
        layout = QVBoxLayout(self)
        layout.setContentsMargins(S4, S4, S4, S4)
        layout.setSpacing(0)
        self.top_button = IconButton("arrow-up-to-line", "到最前面", ctl="sm")
        self.bottom_button = IconButton("arrow-down-to-line", "到最後面", ctl="sm")
        self.top_button.clicked.connect(self.top_clicked.emit)
        self.bottom_button.clicked.connect(self.bottom_clicked.emit)
        layout.addWidget(self.top_button)
        layout.addWidget(self.bottom_button)
        area.viewport().installEventFilter(self)
        area.verticalScrollBar().rangeChanged.connect(lambda *_args: self._update())
        self._update()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._update()
        return False

    def _update(self):
        self.setVisible(self._area.verticalScrollBar().maximum() > 0)
        self.adjustSize()
        viewport = self._area.viewport().geometry()
        self.move(viewport.right() + 1 - self.width() - self.MARGIN,
                  viewport.bottom() + 1 - self.height() - self.MARGIN)
        self.raise_()
