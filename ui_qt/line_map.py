"""本文改過之後，原本的第幾行現在在第幾行。

檢查結果記的是掃描當時的行號；重新檢查好之前，紅筆標記要跟著字走，清單點了也要跳到對的地方。只記「哪幾段整段平移」：
打字、換行、整份替換（處理、復原…）都換算成平移，動到的行就當作不見了。行的內容有沒有變不在這裡看，
要用的人自己拿那一行的字比對。"""

from bisect import bisect_right

_ENDLESS = 1 << 60


class LineMap:
    def __init__(self):
        self._runs = [(0, 0, _ENDLESS)]          # （原本從哪一行, 現在從哪一行, 幾行），兩邊都由小到大
        self._index()

    def _index(self):
        self._old = [run[0] for run in self._runs]
        self._new = [run[1] for run in self._runs]

    def changed(self) -> bool:
        """多過、少過行。"""
        return self._runs != [(0, 0, _ENDLESS)]

    def now(self, row: int) -> int | None:
        """原本的第 row 行現在是第幾行；不見了是 None。"""
        index = bisect_right(self._old, row) - 1
        if index < 0:
            return None
        old, new, size = self._runs[index]
        return new + row - old if row - old < size else None

    def then(self, row: int) -> int | None:
        """現在的第 row 行原本是第幾行；新的一行是 None。"""
        index = bisect_right(self._new, row) - 1
        if index < 0:
            return None
        old, new, size = self._runs[index]
        return old + row - new if row - new < size else None

    def origin(self, row: int) -> tuple:
        """現在的第 row 行是原本哪幾行來的：（第一行, 最後一行）。改過的行跟它前後一起改過的算一整塊；
        憑空多出來的一行，最後一行會比第一行小。"""
        found = self.then(row)
        if found is not None:
            return found, found
        index = bisect_right(self._new, row) - 1
        first = self._runs[index][0] + self._runs[index][2] if index >= 0 else 0
        last = self._runs[index + 1][0] - 1 if index + 1 < len(self._runs) else _ENDLESS
        return first, last

    def near(self, row: int) -> int:
        """跟 now 一樣，不見了就給它前面最近的那一行。"""
        found = self.now(row)
        if found is not None:
            return found
        index = bisect_right(self._old, row) - 1
        if index < 0:
            return self._runs[0][1] if self._runs else row
        _old, new, size = self._runs[index]
        return new + size - 1

    def edit(self, first: int, removed: int, added: int):
        """現在的第 first 行起，removed 行換成了 added 行。"""
        last, shift = first + removed, added - removed
        start = max(0, bisect_right(self._new, first) - 1)
        kept = self._runs[:start]
        for old, new, size in self._runs[start:]:
            before = min(size, first - new)
            if before > 0:
                _add(kept, old, new, before)
            skip = max(0, last - new)
            if skip < size:
                _add(kept, old + skip, new + skip + shift, size - skip)
        self._runs = kept
        self._index()

    def replace(self, runs):
        """整份換掉了：runs 是沒有變的那幾段（換之前從哪一行, 換之後從哪一行, 幾行）；None＝對不起來，全部當作不見了。"""
        if not self.changed():                   # 還沒動過：照單全收，不用一段一段對
            self._runs = []
            for old, new, size in runs or ():
                _add(self._runs, old, new, size)
            self._index()
            return
        kept, mine, theirs = [], self._runs, list(runs or ())
        i = j = 0
        while i < len(mine) and j < len(theirs):
            old, new, size = mine[i]
            before, after, length = theirs[j]
            start, end = max(new, before), min(new + size, before + length)
            if start < end:
                _add(kept, old + start - new, after + start - before, end - start)
            if new + size < before + length:
                i += 1
            else:
                j += 1
        self._runs = kept
        self._index()


def _add(runs: list, old: int, new: int, size: int):
    if runs and runs[-1][0] + runs[-1][2] == old and runs[-1][1] + runs[-1][2] == new:
        runs[-1] = (runs[-1][0], runs[-1][1], runs[-1][2] + size)
    else:
        runs.append((old, new, size))
