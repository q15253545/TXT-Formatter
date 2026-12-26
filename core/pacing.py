"""長掃描的讓路點：在背景執行緒掃整本時，中途停下來看看該不該讓路、該不該停掉。

Python 同一時間只有一條執行緒能動，背景掃描一路跑到底的話，打字、捲動會跟著頓；關檔、換書、關程式時也要能馬上停。
核心的長迴圈用 paced() 包起來（或自己每隔幾百行呼叫 checkpoint()）；要做什麼由背景工作決定（ui_qt/background.py，
用 pace_with() 登記，只對那一條執行緒有效）。主執行緒直接呼叫掃描時沒有登記，paced() 原封不動還回去，不多花時間。"""

import threading

STEP = 256
_local = threading.local()


_foreground = 0


class foreground:
    """with foreground()：畫面正在做重的事（重建目錄、套格式…），背景走到讓路點就停下來等。
    不停的話兩邊輪流動，畫面那一段會變成兩三倍久。只在主執行緒用。"""

    def __enter__(self):
        global _foreground
        _foreground += 1

    def __exit__(self, *_error):
        global _foreground
        _foreground -= 1


def foreground_busy() -> bool:
    return _foreground > 0


class Cancelled(Exception):
    """背景工作被停掉（關檔、本文改了…）：由讓路點丟出，一路離開掃描。"""


def pace_with(hook):
    """這條執行緒的讓路點要做的事；None＝不做事。"""
    _local.hook = hook


def pace_hook():
    return getattr(_local, "hook", None)


def checkpoint():
    hook = getattr(_local, "hook", None)
    if hook is not None:
        hook()


def paced(items, step: int = STEP):
    """逐個走過 items，每 step 個經過一次讓路點。"""
    hook = getattr(_local, "hook", None)
    return items if hook is None else _paced(items, hook, step)


def _paced(items, hook, step):
    left = step
    for item in items:
        left -= 1
        if not left:
            hook()
            left = step
        yield item
