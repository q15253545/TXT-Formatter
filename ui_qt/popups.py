"""選單、下拉清單、滑鼠提示的外框：圓角、框、陰影都交給 Windows 11 畫。

Qt 替彈出視窗要的是 Windows 舊式陰影，永遠是方的，跟圓角對不起來，右下角會露出一條硬邊。
系統自己畫的前提是視窗不透明、沒有遮罩、沒有自己的框，所以這時樣式表不畫圓角和框（theme.build_stylesheet 的 system_corners）。
做不到的（Windows 10、離屏）改成半透明底、樣式表自己畫圓角框、沒有陰影。

每一個彈出視窗都由 widgets.AppWidgetPolisher 叫 prepare（套樣式時）和 dress（顯示時），新的選單不用另外處理。"""

import ctypes
import functools
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QMenu, QWidget

from .theme import active_tokens

_WINDOWS_11 = 22000                    # 從這個組建開始可以指定圓角和框色
_CORNER, _BORDER = 33, 34              # DWMWA_WINDOW_CORNER_PREFERENCE、DWMWA_BORDER_COLOR
_ROUND, _ROUND_SMALL = 2, 3            # 大圓角（選單、下拉清單）、小圓角（滑鼠提示）
_NO_BORDER = 0xFFFFFFFE


@functools.lru_cache(maxsize=None)
def system_corners() -> bool:
    """圓角、框、陰影由系統畫。"""
    return (QGuiApplication.platformName() == "windows"
            and sys.getwindowsversion().build >= _WINDOWS_11)


def _is_tip(widget) -> bool:
    return widget.inherits("QTipLabel")


def is_popup(widget) -> bool:
    return isinstance(widget, QMenu) or widget.inherits("QComboBoxPrivateContainer") or _is_tip(widget)


def prepare(widget: QWidget):
    """視窗建立之前：不要 Windows 舊式的陰影。"""
    wanted = Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
    if widget.windowFlags() & wanted != wanted:
        widget.setWindowFlags(widget.windowFlags() | wanted)
    if not system_corners():
        widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)


def _fit_width(popup: QWidget):
    """下拉清單跟按鈕一樣寬，按鈕比選項窄時選項會被截掉：放寬到每一項都完整（還沒畫出來，不會閃）。"""
    view = popup.findChild(QAbstractItemView)
    if view is None:
        return
    missing = view.sizeHintForColumn(0) - view.viewport().width()
    if missing > 0:
        screen = popup.screen().availableGeometry()
        width = min(popup.width() + missing, screen.width())
        popup.setGeometry(min(popup.x(), screen.x() + screen.width() - width), popup.y(), width, popup.height())


def dress(widget: QWidget):
    """每次顯示：Qt 照樣式表的圓角設的遮罩拿掉（有遮罩系統就不給圓角，自己畫的圓角也會變鋸齒），框色照現在的主題。"""
    if widget.inherits("QComboBoxPrivateContainer"):
        _fit_width(widget)
    widget.clearMask()
    if not system_corners():
        return
    tip = _is_tip(widget)
    red, green, blue = (int(active_tokens().edge[index:index + 2], 16) for index in (1, 3, 5))
    window = int(widget.winId())
    for attribute, value in ((_CORNER, _ROUND_SMALL if tip else _ROUND),
                             (_BORDER, _NO_BORDER if tip else blue << 16 | green << 8 | red)):
        value = ctypes.c_uint(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(window), ctypes.c_uint(attribute), ctypes.byref(value), ctypes.sizeof(value))
