"""辨識章節：每一種寫法在本文符合哪幾行。

整本要逐行比對，大檔一種寫法就要零點幾秒：切成一小段一小段，趁畫面有空時算，每算好一種就通知一次。"""

import time

from PySide6.QtCore import QObject, QTimer, Signal

from core.title_markers import strip_persistent_title_marker
from core.user_rules import match_user_chapter_rule

_SLICE = 0.008              # 一次最多算幾秒，畫面才不會頓
_STEP = 64                  # 每比對幾行看一次時間
_LONGEST = 220              # 更長的行不會是標題
_DONE = object()


class RuleCounts(QObject):
    """工作是（代號, 規則, 標題限制）；代號一樣就是同一個結果，算過的不再算。"""

    counted = Signal(object)            # 這個代號算好了

    def __init__(self, parent):
        super().__init__(parent)
        self._lines: list = []
        self._known: set = set()
        self._ready: list | None = None        # 要比對的行：（行號, 去掉章節標記的字, 在不在目錄）
        self._found: dict = {}
        self._queue: list = []
        self._running = None
        self._first = None                     # 比哪一種寫法之前要先做的（generator）
        self._timer = QTimer(self)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._work_a_while)

    def set_lines(self, lines: list, known: set, first=None):
        """本文換了：全部重算。first：最先要做的（generator），也在空檔分段做。"""
        self._lines, self._known, self._first = lines, known, first
        self._ready = None
        self._found.clear()
        self.want([])

    def rows(self, key) -> list | None:
        """符合的行：[(行號, 文字, 在不在目錄)]；還沒算好是 None。"""
        return self._found.get(key)

    def want(self, jobs: list):
        """接下來要算這些（照順序）；沒有要的不算了，結果也不留著（打字改規則時每一下都是一種寫法）。"""
        wanted = {job[0] for job in jobs}
        self._found = {key: rows for key, rows in self._found.items() if key in wanted}
        self._queue = [job for job in jobs if job[0] not in self._found]
        self._running = self._work() if self._queue else None
        if self._queue or self._first is not None:
            self._timer.start()
        else:
            self._timer.stop()

    def finish(self):
        """不等空檔，馬上全部算完。"""
        while self._first is not None or self._running is not None:
            self._advance()

    def _work_a_while(self):
        until = time.perf_counter() + _SLICE
        while (self._first is not None or self._running is not None) and time.perf_counter() < until:
            self._advance()

    def _advance(self):
        if self._first is not None:
            first = self._first
            if next(first, _DONE) is _DONE and self._first is first:
                self._first = None
                if self._running is None:
                    self._timer.stop()
            return
        running = self._running
        try:
            next(running)
        except StopIteration:
            if self._running is running:           # 收到通知的人可能又排了新的
                self._running = None
                self._timer.stop()

    def _work(self):
        for key, rule, check in list(self._queue):
            if self._ready is None:
                yield from self._prepare()
            found, test = [], [dict(rule, enabled=True)]
            for position, line in enumerate(self._ready):
                if match_user_chapter_rule(line[1], test, check):
                    found.append(line)
                if position % _STEP == 0:
                    yield
            self._found[key] = found
            self.counted.emit(key)
            yield

    def _prepare(self):
        """要比對的行：不太長、不是空行、沒有手動排除。"""
        ready = []
        for row, line in enumerate(self._lines):
            if row % _STEP == 0:
                yield
            if not line or len(line) > _LONGEST:
                continue
            clean, marker = strip_persistent_title_marker(line.strip())
            if clean and marker != "exclude":
                ready.append((row, clean, row in self._known))
        self._ready = ready
