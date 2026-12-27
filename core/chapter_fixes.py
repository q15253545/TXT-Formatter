"""章節問題一次處理好幾種：加入目錄、重複章節留下選好的、放錯位置的整章搬回去。

三種動到同一段本文時，結果要跟「一種一種做、每做完一種重新辨識」一樣，所以先算好每一章到哪裡結束，再一次改：

- 加入目錄的那一行從此是新的一章：前一章到它前面為止（刪掉、搬走前一章時，它後面的字不會一起走）。
- 重貼標題併成一章的那幾段算一整塊：要搬就一起搬，別的章不會插進它們中間。中間剛好有一行要加入目錄時
  （併起來會接錯章）那一組先不處理，下次檢查會再列出來。
- 搬到「某一章後面」，而那一章在這一次刪掉了：放在它留下來的那一份後面。
"""

import bisect
from dataclasses import dataclass, field

from .collection import moved_rows
from .duplicate_chapters import keep_choice_edits, merges_titles, rows_after_delete
from .title_markers import strip_persistent_title_marker


@dataclass
class ChapterFixes:
    lines: list                        # 新的整份本文
    rows: list                         # 新的每一行原本是第幾行；搬過的章在這裡看得出來（不是由小到大）
    added: list = field(default_factory=list)          # 加入目錄的行（原本的行號）
    removed: list = field(default_factory=list)        # 整章刪掉的標題
    joined: list = field(default_factory=list)         # 只刪標題、正文併進同一章的標題
    moved: list = field(default_factory=list)          # 搬走的章的標題
    skipped: int = 0                   # 有幾組重複章節這次先不處理


def marked_title(line: str) -> str:
    """手動加入目錄：行尾換成 [::]（原本有別的標記就換掉），行首的空白照舊。"""
    clean, _marker = strip_persistent_title_marker(line.rstrip())
    return clean + "[::]"


def fix_chapters(lines, title_rows, adds=(), keeps=(), moves=()) -> ChapterFixes:
    """title_rows：目錄上所有標題的行號（含卷、特殊標題）。
    adds：要加入目錄的行號；keeps：[(重複章節的一組, 每一章要不要留)]，見 duplicate_chapters；
    moves：[{"start": 標題行號, "number": 章號, "where": "after"／"before", "target": 哪一章（標題行號）}]。"""
    text = list(lines)
    adds = sorted({row for row in adds if 0 <= row < len(text) and text[row].strip()})
    for row in adds:
        text[row] = marked_title(text[row])
    titles = sorted(set(title_rows) | set(adds))

    def end_of(row: int) -> int:
        after = bisect.bisect_right(titles, row)
        return titles[after] if after < len(titles) else len(text)

    chosen = []
    for group, keep in keeps:
        rows = group["rows"]
        if merges_titles(group) and any(rows[0] < row < rows[-1] for row in adds):
            continue
        chosen.append(({**group, "ends": [end_of(row) for row in rows]}, keep))
    replace, delete, dropped = keep_choice_edits(text, chosen)
    for row, line in replace.items():
        text[row] = line

    # 併成一章的那幾段：裡面任何一行 → （從哪一行, 到哪一行）
    blocks, twins = {}, {}
    for (group, _keep), gone in zip(chosen, dropped):
        rows = group["rows"]
        if merges_titles(group) and gone:
            blocks.update(dict.fromkeys(rows, (rows[0], end_of(rows[-1]))))
        elif group.get("adjacent", True):
            left = [row for row in rows if row not in delete]
            for row in gone:
                if left:
                    twins[row] = left

    def block_of(row: int) -> tuple:
        return blocks.get(row, (row, end_of(row)))

    plans, moving = [], set()
    for move in moves:
        start, end = block_of(move["start"])
        if start in moving or move["start"] in delete and move["start"] not in blocks:
            continue                       # 併在一起的已經搬了、整章刪掉的不用搬
        left = twins.get(move["target"])
        target = move["target"] if left is None else max(left) if move["where"] == "after" else min(left)
        first, last = block_of(target)
        moving.add(start)
        plans.append((last if move["where"] == "after" else first, move["number"], start, end))
    plans.sort(key=lambda plan: plan[:2])

    survivors = rows_after_delete(text, delete)
    rows = moved_rows(text, survivors, [(start, end, destination) for destination, _number, start, end in plans])
    whole = [row for (group, _keep), gone in zip(chosen, dropped) if not merges_titles(group) for row in gone]
    merged = [row for (group, _keep), gone in zip(chosen, dropped) if merges_titles(group) for row in gone]
    return ChapterFixes([text[row] if row >= 0 else "" for row in rows], _origins(rows), adds, sorted(set(whole)),
                        sorted(set(merged)), [start for _destination, _number, start, _end in plans],
                        len(keeps) - len(chosen))


def _origins(rows: list) -> list:
    """補上去的空行（-1）算是前一行來的。"""
    if -1 not in rows:
        return rows
    origins, previous = [], 0
    for row in rows:
        previous = row if row >= 0 else previous
        origins.append(previous)
    return origins
