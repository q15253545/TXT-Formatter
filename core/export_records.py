"""這份本文在磁碟上有哪幾份：開啟的原檔、每一次匯出。關閉、換檔之前靠它決定要不要先問，問錯了使用者會弄丟修改。

- 一個檔案只算最後寫進去的那一次：匯出蓋掉原檔、移到資源回收筒之後，原本那一份就不在了，復原回到那一版也要問。
- 沒有章節標記的（移除過標記、每章一個檔、EPUB）另外記：文字在，手動調整過的目錄不在。
- 先比本文版本號，不一樣才比內容的雜湊：復原、一鍵排版沒有改到字時，版本號變了、內容一樣。大檔算一次要幾十毫秒，
  沒改過的時候不用算。"""

import os
from dataclasses import dataclass

FULL = "full"            # 完整的：原檔、保留章節標記的 TXT
MARKS = "marks"          # 移除過章節標記的 TXT
SPLIT = "split"          # 每章一個檔
EPUB = "epub"
CHANGED = "changed"      # 哪一份都不是現在這樣


def _same_file(first: str, second: str) -> bool:
    if os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second)):
        return True
    try:
        return os.path.samefile(first, second)      # 網路磁碟機代號、捷徑資料夾：同一個檔案有兩種路徑
    except OSError:
        return False


@dataclass
class _Copy:
    path: str
    kind: str
    version: int
    digest: int


class ExportRecords:
    def __init__(self):
        self._copies: list[_Copy] = []

    def clear(self):
        self._copies = []

    def is_empty(self) -> bool:
        """從來沒有存在磁碟上（未命名、合併出來的，還沒匯出）。"""
        return not self._copies

    def add(self, path: str, kind: str, version: int, text: str):
        """text：那時的整份本文（不是寫出去的內容；移除標記的寫出去跟本文不一樣）。"""
        self.drop(self.copies_at(path))
        self._copies.append(_Copy(path, kind, version, hash(text)))

    def copies_at(self, path: str) -> list:
        """這個檔案上的那幾份。移走之前先問：移走之後就問不出是不是同一個檔案了。"""
        return [copy for copy in self._copies if _same_file(copy.path, path)]

    def drop(self, copies: list):
        """這幾份被蓋掉、移走了。"""
        self._copies = [copy for copy in self._copies if not any(copy is gone for gone in copies)]

    def forget_in(self, folder: str, names):
        """folder 裡的這些檔名被蓋掉了（一次上千個，不逐一問系統是不是同一個檔案）。"""
        names = {os.path.normcase(name) for name in names}
        self._copies = [copy for copy in self._copies if not (
            os.path.normcase(os.path.basename(copy.path)) in names
            and _same_file(os.path.dirname(os.path.abspath(copy.path)), folder))]

    def _matching(self, version: int, text_of) -> list:
        found = [copy for copy in self._copies if copy.version == version]
        if any(copy.kind == FULL for copy in found) or len(found) == len(self._copies):
            return found
        digest = hash(text_of())
        return [copy for copy in self._copies if copy.version == version or copy.digest == digest]

    def status(self, version: int, text_of) -> str:
        """現在的本文存成了什麼樣子。text_of：要比內容時才叫它拿整份本文。
        有完整的就是 FULL；其次是移除過標記的 TXT（至少有一份完整的文字）；再來是最近一次匯出的那一種。"""
        kinds = [copy.kind for copy in self._matching(version, text_of)]
        if not kinds:
            return CHANGED
        return next((kind for kind in (FULL, MARKS) if kind in kinds), kinds[-1])

    def full_path(self, version: int, text_of) -> str:
        """內容跟現在一樣、完整的那一份在哪裡；沒有是空字串。"""
        return next((copy.path for copy in reversed(self._matching(version, text_of)) if copy.kind == FULL), "")
