"""Windows 登出、關機時擋下來的原因：寫在「這個應用程式正在防止關機」那一頁上。其他系統、離屏測試什麼都不做。"""

import ctypes
import sys

from PySide6.QtGui import QGuiApplication


def _call(name: str, window, *arguments):
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    ctypes.windll.user32[name](ctypes.c_void_p(int(window.winId())), *arguments)


def block_shutdown(window, reason: str):
    _call("ShutdownBlockReasonCreate", window, ctypes.c_wchar_p(reason))


def allow_shutdown(window):
    _call("ShutdownBlockReasonDestroy", window)
