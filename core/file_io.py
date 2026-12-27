"""TXT 檔案的讀寫：寫入用原子替換，讀取先嚴格解碼。

寫入先寫進同一個資料夾裡的暫存檔，完整寫完（含 fsync）才用 os.replace 換掉目標檔：
直接 open(path, "w") 會先清空原檔，中途失敗就只剩半截。一次寫很多個檔案的（每章一個檔）全部寫好才一起換上去，
換到一半失敗就全部換回來。

讀取預設 errors="strict"：編碼猜錯時要讓呼叫端知道，不能默默把解不開的位元組換成 U+FFFD
再存回去。確定要容錯開啟時才呼叫 read_text_lossy。
"""

import codecs
import errno
import io
import os
import shutil
import tempfile

from .encoding import common_chars, utf16_without_bom

_TEMPORARY = ".txt-formatter-"


def _write_whole(target, text: str):
    # 文字模式（newline 用預設值）：Windows 上換行仍然輸出成 CRLF，跟一般用 open(path, "w") 寫出來的檔案一樣。
    with target:
        target.write(text)
        target.flush()
        os.fsync(target.fileno())


def write_text_atomic(path: str, text: str, encoding: str = "utf-8"):
    """寫入暫存檔後原子替換；失敗時拋出例外，且目標檔維持原狀。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=_TEMPORARY, suffix=".tmp")
    try:
        _write_whole(os.fdopen(handle, "w", encoding=encoding), text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_files_atomic(folder: str, files: list, encoding: str = "utf-8", progress=None) -> bool:
    """把 files（[(檔名, 內容)]）一起放進 folder，同名的取代掉。全部先寫在暫存資料夾，都寫好了才換上去；中途失敗拋出例外、
    取消（progress(寫好幾個, 共幾個) 回傳 True）回傳 False，兩種都跟沒做過一樣。

    換回來時又失敗（剛好被別的程式佔用）的原檔留在暫存資料夾裡，例外的 kept 是那個資料夾，要告訴使用者。"""
    folder = os.path.abspath(folder)
    created = not os.path.isdir(folder)
    staging = tempfile.mkdtemp(dir=os.path.dirname(folder) if created else folder, prefix=_TEMPORARY)
    fresh, kept = os.path.join(staging, "new"), os.path.join(staging, "old")
    try:
        os.mkdir(fresh)
        os.mkdir(kept)
        for index, (name, text) in enumerate(files, 1):
            _write_whole(open(os.path.join(fresh, name), "w", encoding=encoding), text)
            if progress is not None and progress(index, len(files)):
                return False
        if created:
            os.makedirs(folder)
        try:
            _swap_in(fresh, folder, kept, [name for name, _text in files])
        except BaseException as error:
            if os.listdir(kept):
                error.kept = kept
            elif created:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        shutil.rmtree(kept, ignore_errors=True)         # 使用者同意取代的原檔
        return True
    finally:
        if not (os.path.isdir(kept) and os.listdir(kept)):
            shutil.rmtree(staging, ignore_errors=True)


def _swap_in(fresh: str, folder: str, kept: str, names: list):
    """fresh 裡的檔案逐一換到 folder，原本的先移到 kept；有一個不行就全部換回來。"""
    moved, placed = [], []
    try:
        for name in names:
            target = os.path.join(folder, name)
            if os.path.lexists(target):
                os.replace(target, os.path.join(kept, name))
                moved.append(name)
            os.replace(os.path.join(fresh, name), target)
            placed.append(name)
    except BaseException:
        for name in placed:
            _try_replace(os.path.join(folder, name), os.path.join(fresh, name))
        for name in moved:
            _try_replace(os.path.join(kept, name), os.path.join(folder, name))
        raise


def _try_replace(source: str, target: str):
    try:
        os.replace(source, target)
    except OSError:
        pass                      # 換不回去的留在 kept，由 write_files_atomic 說在哪裡


# Windows 存的 Big5 其實是 cp950：多了「裏、恒、銹、碁、粧、嫺、墻」和一些框線字，標準 big5 解不開。
# 不直接整個換成 cp950：兩者有 11 個符號對應不同（「／」「＼」「•」…），會改到現在讀得好好的書；
# 所以先照 big5 讀，解不開才換 cp950。
_WIDER_CODECS = {"big5": "cp950"}


def _utf16_order(path: str) -> str | None:
    """檔案開頭沒有 BOM 的 UTF-16，Python 不肯用 "utf-16" 讀：回傳看得出來的位元組順序，看不出來是空字串；有 BOM 是 None。"""
    with open(path, "rb") as source:
        head = source.read(128 * 1024)
    return None if head[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE) else utf16_without_bom(head) or ""


def read_text(path: str, encoding: str) -> str:
    """嚴格解碼；編碼不符時拋出 UnicodeError。"""
    if encoding.lower() == "utf-16":
        encoding = _utf16_order(path) or encoding
    try:
        with open(path, "r", encoding=encoding, errors="strict") as source:
            return source.read()
    except UnicodeError:
        wider = _WIDER_CODECS.get(encoding.lower())
        if wider is None:
            raise
    with open(path, "r", encoding=wider, errors="strict") as source:
        return source.read()


def read_text_cut_tail(path: str, encoding: str):
    """檔案最後一個字只有一半（下載、複製到一半就斷了）：去掉結尾那幾個位元組（最多 3 個）之後整份嚴格解得開，
    回傳（內容, 去掉的位元組數）；不是這種情況回傳 None。那半個字本來就救不回來，不必為它整份改用容錯開啟。"""
    with open(path, "rb") as source:
        raw = source.read()
    for codec in dict.fromkeys((encoding, _WIDER_CODECS.get(encoding.lower(), encoding))):
        for cut in (1, 2, 3):
            if cut >= len(raw):
                break
            try:
                # 跟 open(path, "r") 一樣把 \r\n 換成 \n
                return io.TextIOWrapper(io.BytesIO(raw[:-cut]), encoding=codec, errors="strict").read(), cut
            except UnicodeError:
                continue
    return None


def read_text_lossy(path: str, encoding: str) -> tuple[str, int]:
    """容錯解碼，回傳（內容, 解不開而被替換掉的字元數）。走到這裡表示嚴格解碼（含 cp950）都失敗了：
    Big5 直接用 cp950，少掉幾個字算幾個。沒有 BOM 的 UTF-16 兩種位元組順序都試，取比較像中文的。"""
    choices = [_WIDER_CODECS.get(encoding.lower(), encoding)]
    if encoding.lower() == "utf-16":
        order = _utf16_order(path)
        choices = [encoding] if order is None else [order] if order else ["utf-16-le", "utf-16-be"]
    found = []
    for codec in choices:
        with open(path, "r", encoding=codec, errors="replace") as source:
            content = source.read()
        found.append((content, content.count("�")))
    return max(found, key=lambda one: common_chars(one[0][:20000]))


def disk_full(error: Exception) -> bool:
    return isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112))


def can_retry(error: Exception) -> bool:
    """同一個檔案再試一次有沒有用：被佔用、沒有權限、磁碟機沒接好的有；檔案不見、磁碟滿、內容存不進去的沒有。"""
    return (isinstance(error, OSError) and not isinstance(error, (FileNotFoundError, IsADirectoryError))
            and not disk_full(error))


def describe_file_error(error: Exception, writing: bool = False) -> str:
    """把讀寫檔的例外換成白話的原因和下一步（對話框用；原始例外由呼叫端寫進 app.log）。"""
    if isinstance(error, PermissionError):
        if writing:
            return "檔案可能正被其他程式使用，或是唯讀、沒有權限。"
        return "檔案可能正被其他程式使用，或沒有讀取權限。請關閉使用這個檔案的程式，再試一次。"
    if isinstance(error, FileNotFoundError):
        if writing:
            return "找不到要存放的資料夾，可能已被移動或刪除。"
        return "找不到這個檔案，可能已被移動、改名或刪除。"
    if isinstance(error, IsADirectoryError):
        return "這個名稱是資料夾，不是檔案。"
    if isinstance(error, UnicodeError):
        return "本文裡有無法存成 UTF-8 的字元（通常是亂碼），刪掉後才能匯出。"
    if disk_full(error):
        return "磁碟空間不足。"
    if writing:
        return "無法寫入這個位置，磁碟機或隨身碟可能沒有接好。"
    return "無法讀取這個檔案，磁碟機或隨身碟可能沒有接好。請確認之後再試一次。"
