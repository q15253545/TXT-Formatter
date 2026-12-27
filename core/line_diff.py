"""新舊兩份本文逐行比對，回傳跟 difflib 同一種格式的 opcodes：（equal／replace／delete／insert, 舊的從第幾行, 到第幾行, 新的從第幾行, 到第幾行）。

difflib 每找到一段相同的，就把剩下的整份再找一次：改到的地方多，時間跟行數的平方成長（二十萬行、兩千處要一分半）。
這裡的時間只跟行數成正比：
- 知道新的每一行是從哪一行來的（排版、取代、清單處理）：opcodes_from_rows，不用比。
- 不知道的：line_opcodes 先用「兩邊都只出現一次的行」對齊，夾在中間的再各自對一次；剩下的小段才逐行細比，
  細比的總量有上限，超過的整段當成改寫。"""

from bisect import bisect_left
from difflib import SequenceMatcher

# 整段不大時直接交給 difflib（打字、刪幾行）：這麼小怎麼比都快，結果也最細
_SMALL = 300 * 300
_ROUNDS = 12                    # 夾在中間的一段最多再對幾次
# 細比的總量。difflib 最差要「行數的三次方」的十分之一步（每次只對上最前面一行），另外每叫一次有固定的花費；一步約 0.1 微秒
_FINE_STEPS = 4_000_000
_CALL_STEPS = 250


def line_opcodes(old: list, new: list) -> list:
    """不知道每一行從哪裡來時的比對。"""
    limit = min(len(old), len(new))
    start = 0
    while start < limit and old[start] == new[start]:
        start += 1
    end_old, end_new = len(old), len(new)
    while end_old > start and end_new > start and old[end_old - 1] == new[end_new - 1]:
        end_old -= 1
        end_new -= 1
    if (end_old - start) * (end_new - start) <= _SMALL:
        runs = _fine_runs(old, new, (start, end_old, start, end_new), True)
    else:
        runs = _aligned_runs(old, new, (start, end_old, start, end_new))
    return _opcodes([(0, 0, start), *runs, (end_old, end_new, len(old) - end_old)], len(old), len(new))


def _opcodes(runs: list, old_size: int, new_size: int) -> list:
    """相同的那幾段（舊的從哪一行, 新的從哪一行, 幾行；由前到後）→ opcodes。"""
    found, a, c = [], 0, 0
    for old_row, new_row, size in [*runs, (old_size, new_size, 0)]:
        if a < old_row or c < new_row:
            found.append(("replace" if a < old_row and c < new_row else "delete" if a < old_row else "insert",
                          a, old_row, c, new_row))
        if size:
            if found and found[-1][0] == "equal":            # 緊接著的兩段接成一段
                _tag, first, _last, there, _end = found.pop()
                found.append(("equal", first, old_row + size, there, new_row + size))
            else:
                found.append(("equal", old_row, old_row + size, new_row, new_row + size))
        a, c = old_row + size, new_row + size
    return found


def _fine_runs(old: list, new: list, gap: tuple, autojunk: bool = False) -> list:
    a, b, c, d = gap
    return [(a + match.a, c + match.b, match.size)
            for match in SequenceMatcher(None, old[a:b], new[c:d], autojunk).get_matching_blocks() if match.size]


def _aligned_runs(old: list, new: list, whole: tuple) -> list:
    runs, small = [], []                       # small：對不下去、還沒細比的（要幾步, 哪一段）
    waiting = [(whole, 0)]
    while waiting:
        gap, rounds = waiting.pop()
        a, b, c, d = gap
        same = 0                               # 頭尾相同的先拿掉
        while a + same < b and c + same < d and old[a + same] == new[c + same]:
            same += 1
        if same:
            runs.append((a, c, same))
            a, c = a + same, c + same
        same = 0
        while b - same > a and d - same > c and old[b - same - 1] == new[d - same - 1]:
            same += 1
        if same:
            b, d = b - same, d - same
            runs.append((b, d, same))
        if a == b or c == d or b - a == d - c == 1:
            continue
        steps = _CALL_STEPS + (b - a) * (d - c) * min(b - a, d - c) // 10
        pairs = [] if rounds >= _ROUNDS or (rounds and steps <= 2 * _CALL_STEPS) else _anchors(old, new, a, b, c, d)
        if not pairs:
            small.append((steps, (a, b, c, d)))
            continue
        for row, there in [*pairs, (b, d)]:
            if a < row or c < there:
                waiting.append(((a, row, c, there), rounds + 1))
            if row < b:
                runs.append((row, there, 1))
            a, c = row + 1, there + 1
    left = _FINE_STEPS
    for steps, gap in sorted(small):           # 從小的開始：上限用在最多地方
        left -= steps
        runs += _fine_runs(old, new, gap) if left >= 0 else _same_places(old, new, gap)
    return sorted(runs)


def _same_places(old: list, new: list, gap: tuple) -> list:
    """不細比的一段：行數一樣就一行對一行，看哪幾行沒有變；行數不同的整段當成改寫。"""
    a, b, c, d = gap
    if b - a != d - c:
        return []
    return [(row, there, 1) for row, there in zip(range(a, b), range(c, d)) if old[row] == new[there]]


def _anchors(old: list, new: list, a: int, b: int, c: int, d: int) -> list:
    """這一段裡兩邊對得起來的行（舊的第幾行, 新的第幾行），由前到後：先看兩邊都只有一次的行；一行都沒有
    （整本貼了兩次）再看兩邊次數一樣多的，第幾次出現就對第幾次。空行到處都是，不能拿來對齊。"""
    before, after = {}, {}
    for row in range(a, b):
        line = old[row]
        before[line] = -1 if line in before else row
    for row in range(c, d):
        line = new[row]
        if line in before:
            after[line] = -1 if line in after else row
    pairs = [(before[line], row) for line, row in after.items() if row >= 0 and before[line] >= 0 and line.strip()]
    if not pairs:
        times_old, times_new = {}, {}
        for row in range(a, b):
            if old[row] in after and old[row].strip():
                times_old.setdefault(old[row], []).append(row)
        for row in range(c, d):
            if new[row] in times_old:
                times_new.setdefault(new[row], []).append(row)
        for line, rows in times_new.items():
            if len(rows) == len(times_old[line]):
                pairs += zip(times_old[line], rows)
    pairs.sort()
    return _longest_rising(pairs)


def _longest_rising(pairs: list) -> list:
    """（舊, 新）照舊的排好；留下新的也由小到大的最多幾個（搬走的行不算）。"""
    tails, tops, before = [], [], []           # tops[k]：排成 k+1 個的，最後一個是第幾個 pair
    for index, (_row, there) in enumerate(pairs):
        size = bisect_left(tails, there)
        before.append(tops[size - 1] if size else -1)
        if size == len(tails):
            tails.append(there)
            tops.append(index)
        else:
            tails[size], tops[size] = there, index
    chosen, index = [], tops[-1] if tops else -1
    while index >= 0:
        chosen.append(pairs[index])
        index = before[index]
    chosen.reverse()
    return chosen


# ---------------------------------------------------------------- 知道每一行從哪裡來

def in_order(rows) -> bool:
    """rows（新的每一行原本是第幾行）由小到大：沒有整段搬過位置。"""
    return isinstance(rows, range) or list(rows) == sorted(rows)


def opcodes_from_rows(old: list, new: list, rows) -> list:
    """rows：新的每一行原本是第幾行；一行拆成好幾行時重複，加在最前面、沒有來源的寫 -1。
    整段搬過位置的（不是由小到大）當成一處刪掉、一處新增。
    一行一行對得很清楚：連著改過的兩行是兩個 replace，不會併成一個，章節的人工設定才跟得上。"""
    if not in_order(rows):
        rows = _staying_rows(list(rows))
    opcodes, row, position = [], 0, 0
    while position < len(new):
        origin = rows[position]
        if origin > row:
            opcodes.append(("delete", row, origin, position, position))
            row = origin
        start, first = position, row
        if origin < row:                                       # 拆出來的第二段以後
            while position < len(new) and rows[position] < row:
                position += 1
            opcodes.append(("insert", row, row, start, position))
        elif old[row] != new[position]:
            opcodes.append(("replace", row, row + 1, position, position + 1))
            row, position = row + 1, position + 1
        else:
            while position < len(new) and rows[position] == row and old[row] == new[position]:
                row, position = row + 1, position + 1
            opcodes.append(("equal", first, row, start, position))
    if row < len(old):
        opcodes.append(("delete", row, len(old), len(new), len(new)))
    return opcodes


_BACKWARDS = {"equal": "equal", "replace": "replace", "delete": "insert", "insert": "delete"}


def backwards(opcodes: list) -> list:
    """反過來比（復原）：新的變回舊的。"""
    return [(_BACKWARDS[tag], c, d, a, b) for tag, a, b, c, d in opcodes]


def _staying_rows(rows: list) -> list:
    """搬動之後的 rows 裡，留在原地的照舊（由小到大），搬走的改成前一行的號碼＝新加的。留在原地的取行數最多的那一種看法。"""
    runs, start = [], 0                    # 一段一段連著的：（從第幾個, 到第幾個）
    for position in range(1, len(rows) + 1):
        if position == len(rows) or not 0 <= rows[position] - rows[position - 1] <= 1:
            runs.append((start, position))
            start = position
    order = {row: index for index, row in enumerate(sorted({rows[first] for first, _stop in runs}), 1)}
    best = [(0, -1)] * (len(order) + 1)    # 樹狀陣列：開頭不超過第幾名的，最多留得住幾行、最後一段是哪一段
    before = []
    for index, (first, stop) in enumerate(runs):
        rank, most = order[rows[first]] - 1, (0, -1)
        while rank:
            most = max(most, best[rank])
            rank &= rank - 1
        before.append(most[1])
        total, rank = (most[0] + stop - first, index), order[rows[first]]
        while rank < len(best):
            best[rank] = max(best[rank], total)
            rank += rank & -rank
    staying, index, rank, most = set(), -1, len(order), (0, -1)
    while rank:
        most = max(most, best[rank])
        rank &= rank - 1
    index = most[1]
    while index >= 0:
        staying.add(index)
        index = before[index]
    result, last = [], -1
    for index, (first, stop) in enumerate(runs):
        if index in staying:
            result += rows[first:stop]
            last = rows[stop - 1]
        else:
            result += [last] * (stop - first)
    return result


def replaced_rows(text: str, edits) -> list:
    """整份取代之後，新的每一行原本是第幾行。edits：動到換行的那幾處（從第幾個字, 到第幾個字, 換成的字裡有幾個換行），由前到後；
    其他的取代不會多出、少掉行。"""
    rows, row, position = [0], 0, 0
    empty = True                               # 新的這一行到目前為止還沒有字
    for start, end, breaks in edits:
        if start > position:
            empty = text[start - 1] == "\n"
        between = text.count("\n", position, start)
        rows += range(row + 1, row + between + 1)
        row += between
        crossed = text.count("\n", start, end)
        if breaks:                             # 最後一段接著的是後面那一行剩下的字
            rows += [row] * (breaks - 1)
            rows.append(row + crossed)
            empty = True
        elif crossed and empty:
            rows[-1] = row + crossed           # 從行首吃到後面某一行：留下來的是那一行
        row += crossed
        position = end
    rows += range(row + 1, row + text.count("\n", position) + 1)
    return rows
