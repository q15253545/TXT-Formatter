"""背景工作：整本的長掃描放到另一條執行緒，打字、捲動、開視窗照樣順，關檔、關程式時馬上停得下來。

Python 同一時間只有一條執行緒能動（GIL）。背景在算的時候：
- 執行權的切換間隔縮短：畫面要動時，不到一毫秒就拿得到（預設 5 ms，在 Windows 上會變成約 15 ms）；
- 使用者一按鍵、捲動、拖曳（note_input），或畫面在做重的事（app_log.timed 的那幾個），背景工作走到下一個讓路點
  （core/pacing.py）就整個停下來，結束之後才繼續；
- cancel() 之後走到下一個讓路點就離開。stop() 會等它真的結束：背景執行緒還在跑就把 Qt 拆掉，程式會崩潰。"""

import atexit
import sys
import threading
import time
import weakref

import shiboken6
from PySide6.QtCore import QObject, QTimer, Signal

from core.pacing import Cancelled, foreground_busy, pace_with

from .app_log import log

SWITCH_INTERVAL = 0.0005          # 低於 1 ms，Windows 的計時器才不會進位成一格（約 15 ms）
QUIET_SECONDS = 0.2               # 使用者停手多久，背景才繼續
_FOREGROUND_MS = 500
_NAP = 0.01

_last_input = 0.0


def note_input():
    """使用者正在操作（按鍵、滾輪、拖曳）：背景工作先讓開。"""
    global _last_input
    _last_input = time.perf_counter()


def since_input() -> float:
    """使用者停手幾秒了。"""
    return time.perf_counter() - _last_input


# ---------------------------------------------------------------- 切換間隔
_holders = 0
_normal_interval = None
_interval_lock = threading.Lock()


def _hold_interval():
    global _holders, _normal_interval
    with _interval_lock:
        if not _holders:
            _normal_interval = sys.getswitchinterval()
            sys.setswitchinterval(SWITCH_INTERVAL)
        _holders += 1


def _release_interval():
    global _holders
    with _interval_lock:
        _holders -= 1
        if not _holders:
            sys.setswitchinterval(_normal_interval)


_foreground = False


def prefer_foreground():
    """建、畫視窗時 Qt 會反覆呼叫 Python（事件過濾器等），每次都要跟背景執行緒搶執行權：這一小段先縮短切換間隔。"""
    global _foreground
    if not _foreground:
        _foreground = True
        _hold_interval()
        QTimer.singleShot(_FOREGROUND_MS, _end_foreground)


def _end_foreground():
    global _foreground
    if _foreground:
        _foreground = False
        _release_interval()


# ---------------------------------------------------------------- 工作
class Job:
    """一件背景工作。cancel() 之後不會再通知結果。"""

    def __init__(self, name: str, work, done):
        self.name, self.done, self._work = name, done, work
        self.cancelled = False
        self.thread = None

    def cancel(self):
        self.cancelled = True

    def _pause(self):
        while not self.cancelled and (since_input() < QUIET_SECONDS or foreground_busy()):
            time.sleep(_NAP)
        if self.cancelled:
            raise Cancelled

    def run(self):
        """回傳 work() 的結果；中途停掉或出錯是 None。"""
        pace_with(self._pause)
        try:
            self._pause()
            return self._work()
        except Cancelled:
            return None
        except Exception:                  # 背景執行緒的例外不會出現在畫面上
            log.exception("背景工作失敗：%s", self.name)
            return None
        finally:
            pace_with(None)


class BackgroundJobs(QObject):
    """start(名稱, 要做的事, 做完呼叫誰)：要做的事在背景執行緒跑，不能碰任何 Qt 物件；
    結果回到主執行緒交給 done（出錯是 None；被停掉的不會通知）。"""

    _finished = Signal(object, object)          # 工作、結果（跨執行緒會自動排隊）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: list = []
        self._finished.connect(self._on_finished)
        _runners.add(self)

    def start(self, name: str, work, done) -> Job:
        job = Job(name, work, done)

        def body():
            try:
                result = job.run()
            finally:
                _release_interval()
            # 視窗可能已經關掉（stop() 沒有等到的極端情況）：沒有人可以通知
            if not job.cancelled and shiboken6.isValid(self):
                self._finished.emit(job, result)

        job.thread = threading.Thread(target=body, name=name, daemon=True)
        self._jobs = [old for old in self._jobs if old.thread.is_alive()] + [job]
        _hold_interval()
        job.thread.start()
        return job

    def _on_finished(self, job: Job, result):
        if not job.cancelled:
            job.done(result)

    def stop(self):
        """全部停掉並等它們結束（一個讓路點以內，幾毫秒到幾十毫秒）。"""
        for job in self._jobs:
            job.cancel()
        for job in self._jobs:
            job.thread.join(5)
        self._jobs = []


_runners: "weakref.WeakSet[BackgroundJobs]" = weakref.WeakSet()


@atexit.register
def _stop_all():
    """沒有經過關閉視窗就結束程式（例外、sys.exit）時的保險。"""
    for runner in list(_runners):
        BackgroundJobs.stop(runner)
