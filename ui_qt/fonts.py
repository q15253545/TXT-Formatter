"""介面字型與字型微調（hinting：讓筆畫對齊像素格線）。字型名稱、字重在 theme.py。

Noto Sans TC 在 100%、150%、200% 都是關掉微調比較勻，一律關。電腦沒有裝時整個介面退回微軟正黑體：它在一般螢幕上
要開完整微調，不然筆畫落在半個像素上會糊；175% 以上微調會把橫筆畫湊成整數、比直筆畫粗一截，要關。
主視窗換到另一台螢幕時由 set_device_scale 換過來。"""

import functools

from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication

from . import theme

_SHARP_FROM = 1.75          # 顯示比例多少以上，正黑體不用微調

_scale: float | None = None


def set_device_scale(scale: float | None):
    """主視窗現在所在螢幕的顯示比例；None＝照主要螢幕。"""
    global _scale
    _scale = scale


@functools.lru_cache(maxsize=None)
def _installed(family: str) -> bool:
    return family in QFontDatabase.families()


def hinting() -> QFont.HintingPreference:
    if _installed(theme.UI_FONTS[0]):
        return QFont.HintingPreference.PreferNoHinting
    screen = QGuiApplication.primaryScreen()
    if (_scale or (screen.devicePixelRatio() if screen else 1.0)) >= _SHARP_FROM:
        return QFont.HintingPreference.PreferNoHinting
    return QFont.HintingPreference.PreferFullHinting


def ui_font() -> QFont:
    """整個程式的字型。樣式表只指定字型家族與大小，微調由每個元件繼承這一個。"""
    font = QFont()
    font.setFamilies(list(theme.UI_FONTS))
    font.setHintingPreference(hinting())
    return font
