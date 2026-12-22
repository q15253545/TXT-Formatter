"""PDF 的純文字：只取文字層，一行一行照頁面順序接起來。

PDF 存的是「字畫在哪裡」，不是段落：取出來每行都照版面寬度斷開，頁與頁之間也沒有段落的意思。
所以這裡不猜段落——頁跟頁直接換行相接，斷開的句子交給排版的「整理段落換行」接回去。
掃描的 PDF（整頁是圖片）沒有文字層，讀不到字；不做文字辨識（OCR）。

取出來的文字另外整理三件事，都是「整份看起來確實如此」才動手，一般的 PDF 一行都不會少：
1. 部首字元換回一般漢字（core/unified_ideographs.py）：一對一換字，不影響其他內容。
2. 每一頁都有的同一行（浮水印、頁首頁尾的書名）、頁碼：超過六成的頁都出現才拿掉。
3. 注音用的拼音行（每行中文下面跟一行「shān lù」）：帶聲調的拼音行夠多才拿掉，
   只有幾行英文、數字、「……」的書不受影響。

用 pypdf 讀（純 Python、BSD 授權）；加密的 PDF 還需要 cryptography。兩個都在用到時才 import：
沒裝也不影響開 TXT、Word、EPUB，開 PDF 時才說缺什麼。
"""

import re
from collections import Counter

from .unified_ideographs import fix_radicals


class PdfError(Exception):
    """不是 PDF、檔案壞了、沒有文字層、或缺套件。"""


class PdfPasswordError(PdfError):
    """要密碼才能開（沒給，或給錯了）。"""


def is_pdf(path: str) -> bool:
    return path.lower().endswith(".pdf")


_CJK = re.compile(r"[㐀-䶿一-鿿]")
_TONE_MARKS = "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜńňǹḿ"
_PINYIN_LINE = re.compile(rf"[A-Za-zü{_TONE_MARKS}\s'’]+")
_HAS_TONE = re.compile(f"[{_TONE_MARKS}]")
# 「3 / 48」「- 3 -」「第 3 頁」「3」
_PAGE_NUMBER = re.compile(r"(?:\d+\s*/\s*\d+|[-–—\s]*\d+[-–—\s]*|第\s*\d+\s*[頁页])")
# 超過這個比例的頁都有，才當成每頁重複的東西（浮水印、頁碼）
_REPEAT_RATIO = 0.6
_MIN_REPEAT_PAGES = 3
# 浮水印、頁首頁尾都很短；整行本文剛好每頁重複的機會很小，但還是不碰長的
_MAX_REPEAT_LENGTH = 40
_MIN_PINYIN_LINES = 5
_PINYIN_RATIO = 0.2


def clean_pages(pages: list) -> str:
    """每一頁取出來的原始文字 → 整份本文（行與行之間 \\n）。"""
    page_lines = [[line.strip() for line in fix_radicals(page).splitlines() if line.strip()] for page in pages]
    page_lines = _drop_repeated_lines(page_lines)
    page_lines = _drop_page_numbers(page_lines)
    lines = [line for page in page_lines for line in page]
    return "\n".join(_drop_pinyin(lines))


def _enough_pages(count: int, total: int) -> bool:
    return count >= _MIN_REPEAT_PAGES and count >= total * _REPEAT_RATIO


def _drop_repeated_lines(page_lines: list) -> list:
    """一字不差、在大部分的頁都出現的短行。章名每頁不同（章號不一樣），不會被當成重複。"""
    seen = Counter(line for page in page_lines for line in set(page) if len(line) <= _MAX_REPEAT_LENGTH)
    repeated = {line for line, count in seen.items() if _enough_pages(count, len(page_lines))}
    if not repeated:
        return page_lines
    return [[line for line in page if line not in repeated] for page in page_lines]


def _drop_page_numbers(page_lines: list) -> list:
    """頁碼只會在一頁的頭或尾：大部分的頁頭（或頁尾）都是頁碼的樣子才拿掉，本文裡單獨一行的數字不動。"""
    for edge in (0, -1):
        numbered = sum(1 for page in page_lines if page and _PAGE_NUMBER.fullmatch(page[edge]))
        if _enough_pages(numbered, len(page_lines)):
            page_lines = [(page[1:] if edge == 0 else page[:-1])
                          if page and _PAGE_NUMBER.fullmatch(page[edge]) else page
                          for page in page_lines]
    return page_lines


def _drop_pinyin(lines: list) -> list:
    pinyin = [bool(_PINYIN_LINE.fullmatch(line)) for line in lines]
    toned = sum(1 for line, is_pinyin in zip(lines, pinyin) if is_pinyin and _HAS_TONE.search(line))
    chinese = sum(1 for line in lines if _CJK.search(line))
    if toned < _MIN_PINYIN_LINES or toned < chinese * _PINYIN_RATIO:
        return lines
    return [line for line, is_pinyin in zip(lines, pinyin) if not is_pinyin]


def read_pdf_text(path: str, password: str = "", progress=None):
    """整份 PDF 的文字。progress(讀完的頁數, 總頁數) 每頁叫一次，回傳 True 表示使用者取消（這時回傳 None）。

    加密的 PDF 先用給的密碼試（預設空字串：只限制列印、複製的 PDF 都是空密碼）；解不開丟 PdfPasswordError。
    找不到檔、沒有權限（OSError）交給呼叫端。"""
    try:
        import pypdf
        from pypdf.errors import DependencyError, PyPdfError
    except ImportError as error:
        raise PdfError("開啟 PDF 需要 pypdf 套件，這台電腦還沒有安裝。\n"
                       "請執行：python -m pip install pypdf cryptography") from error
    try:
        reader = pypdf.PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(password):
            raise PdfPasswordError("密碼不對，請再試一次。" if password else "這個 PDF 需要密碼才能開啟。")
        total = len(reader.pages)
        pages = []
        for index, page in enumerate(reader.pages):
            pages.append(page.extract_text() or "")
            if progress is not None and progress(index + 1, total):
                return None
    except (PdfError, OSError):
        raise
    except DependencyError as error:
        raise PdfError("這個 PDF 有加密，解開需要 cryptography 套件，這台電腦還沒有安裝。\n"
                       "請執行：python -m pip install cryptography") from error
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError,
            AssertionError, NotImplementedError, OverflowError, UnicodeError, MemoryError) as error:
        # 壞掉的 PDF 在 pypdf 裡什麼例外都丟得出來（缺物件、型別不對、迴圈參照…）
        raise PdfError("檔案已損壞，或不是真正的 PDF。") from error
    text = clean_pages(pages)
    if not text.strip():
        raise PdfError("這個 PDF 裡沒有可以取出的文字，可能每一頁都是掃描的圖片。\n"
                       "本程式不做文字辨識（OCR），請先用其他工具轉成文字。")
    return text
