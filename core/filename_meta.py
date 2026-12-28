"""從常見 TXT 檔名擷取書名、作者與連載狀態；也負責反過來組出建議匯出檔名。"""

import os
import re

from core.cn_numerals import chinese_to_arabic

_FILENAME_UNSAFE_REGEX = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


# 檔名裡的缺章註記：「缺3-12、15」「缺第2卷3-5等25章」
_MISSING_NOTE = re.compile(r"[、,，]?\s*缺\s*(?=[第\d])[第卷部篇集季\d\s\-–~～、,，]*\d(?:\s*等\s*\d+\s*章)?")


def extract_filename_metadata(filename):
    """從常見 TXT 檔名擷取書名、作者與連載狀態。"""
    # 只移除真正的 .txt／.docx／.epub／.pdf 副檔名。呼叫端可能已經去過一次副檔名，
    # 不能再用 splitext 把 [example.org]後半部誤當成副檔名。
    base = re.sub(r"(?i)\.(?:txt|docx|epub|pdf)$", "", os.path.basename(filename).strip()).strip()
    author_match = re.search(r"作者\s*[：:]\s*(.+?)(?=(?:[◎（(【\[]|$))", base)
    author = author_match.group(1).strip(" _-，,。") if author_match else ""

    if re.search(r"未\s*完[結结]|連載中|连载中|連載|连载", base, re.IGNORECASE):
        status = "未完結"
    elif re.search(r"已\s*完[結结]|完[結结]|完本", base, re.IGNORECASE):
        status = "已完結"
    elif re.search(r"更新[至到]", base):
        status = "未完結"            # 「【更新至第72章】」：還在更新，就是連載中
    else:
        status = "未指定"

    title = ""
    # 《《書名》》這種重複的書名號也要剝乾淨，不能留一個「《」在書名裡。
    book_match = re.search(r"《+\s*([^\n《》]+?)\s*》", base)
    if book_match:
        title = book_match.group(1).strip()
    else:
        bracket_match = re.search(r"【+\s*([^\n【】]+?)\s*】", base)
        if bracket_match:
            title = bracket_match.group(1).strip()

    if not title:
        cleaned = re.sub(r"\[[^\]]*\]|【[^】]*】|《[^》]*》", " ", base)
        cleaned = re.split(r"作者\s*[：:]", cleaned, maxsplit=1)[0]
        cleaned = _MISSING_NOTE.sub(" ", cleaned)
        # 不用 \b：中文字後面直接接數字（「山路1-90」）不算單字邊界
        cleaned = re.sub(r"第?\s*(?<![0-9０-９])\d+\s*[-~～—至]\s*\d+\s*(?:章|回)?", " ", cleaned)
        cleaned = re.sub(r"(?:未\s*完[結结]|已\s*完[結结]|完[結结]|完本|連載中|连载中|連載|连载)", " ", cleaned)
        cleaned = re.sub(r"[（(][\s、,，+]*[)）]", " ", cleaned)        # 拿掉狀態之後剩下的空括號
        title = re.sub(r"\s+", " ", cleaned).strip(" _-◎，,")
    return title, author, status


# 匯出檔名格式：{變數} 換成書籍資料；[ ] 括起來的是可省略的段落，裡面的變數有一個沒有值就整段不寫
# （例如沒有卷，「[第{volume}卷]」就不出現）。連載中（含未指定）與已完結各用一個格式。
FILENAME_VARIABLES = (("title", "書名"), ("author", "作者"), ("volume", "最新卷"), ("chapter", "最新章"),
                      ("missing", "缺章"), ("extra", "番外"), ("extra_count", "番外章數"), ("volume_count", "卷數"),
                      ("status", "連載狀態"))
# 整段【更新至…】也包在 [ ] 裡：目錄還沒有章節時不會寫出「【更新至第章】」
DEFAULT_ONGOING_TEMPLATE = "《{title}》[【更新至[第{volume}卷]第{chapter}章[（缺{missing}）][+{extra}]】]作者：{author}"
DEFAULT_COMPLETED_TEMPLATE = "《{title}》（完結[、缺{missing}][+{extra}]）作者：{author}"
# 加缺章變數之前的預設：設定檔裡存的還是這個（使用者沒改過）就換成新的預設
LEGACY_DEFAULT_TEMPLATES = {
    "《{title}》[【更新至[第{volume}卷]第{chapter}章[+{extra}]】]作者：{author}": DEFAULT_ONGOING_TEMPLATE,
    "《{title}》（完結[+{extra}]）作者：{author}": DEFAULT_COMPLETED_TEMPLATE,
}
MISSING_MAX_SEGMENTS = 3

_NUMBER_REGEX = re.compile(r"[0-9０-９]+(?:[.．][0-9０-９]+)?|[零〇一二兩两三四五六七八九十百千万萬億亿兆]+")
_TEMPLATE_TOKEN = re.compile(r"\{([A-Za-z_]+)\}|\[|\]")


def filename_number(text: str) -> str:
    """最新卷／章欄位裡的號碼：「第2卷」→「2」、「第一百二十章」→「120」。
    沒有號碼（例如「上卷」）就去掉前面的「第」與後面的單位，照原字寫。"""
    text = (text or "").strip()
    match = _NUMBER_REGEX.search(text)
    if match:
        value = chinese_to_arabic(match.group(0))
        if value > 0:
            return str(int(value)) if float(value).is_integer() else f"{value:g}"
    return re.sub(r"[卷部篇集季章回節节折幕]$", "", re.sub(r"^第", "", text)).strip()


def missing_text(groups) -> str:
    """檔名裡的缺章：groups 是 [(卷的寫法, [(起, 迄), …])]，照本文順序；卷的寫法是空字串就只寫章號
    （章號全書不重複）。「3-12、15」「第2卷3-5、第3卷8」；超過 MISSING_MAX_SEGMENTS 段只寫第一段：「3-12等25章」。"""
    segments, total = [], 0
    for volume, ranges in groups:
        for index, (first, last) in enumerate(ranges):
            total += last - first + 1
            segments.append((volume if index == 0 else "") + (str(first) if first == last else f"{first}-{last}"))
    if len(segments) > MISSING_MAX_SEGMENTS:
        return f"{segments[0]}等{total}章"
    return "、".join(segments)


def filename_fields(title, author, status, last_vol, last_ch, extra_count=0, volume_count=0, missing="") -> dict:
    """檔名變數的值；沒有值的是空字串（數量是 0 也算沒有值）。"""
    return {
        "title": (title or "").strip(),
        "author": (author or "").strip(),
        "volume": filename_number(last_vol),
        "chapter": filename_number(last_ch),
        "missing": missing or "",
        "extra": "番外" if extra_count else "",
        "extra_count": str(extra_count) if extra_count else "",
        "volume_count": str(volume_count) if volume_count else "",
        "status": {"已完結": "已完結", "未完結": "連載中"}.get(status, ""),
    }


def render_filename_template(template: str, fields: dict) -> str:
    """照格式代入變數。[ ] 可以一層包一層，各自判斷要不要寫；沒有配對的 [ ] 照原樣寫出，
    認不得的 {變數} 也照原樣留著，預覽時看得出打錯字。"""
    stack = [[[], False]]           # 每一層：（寫出的片段, 這一層有沒有空的變數）
    position = 0
    for match in _TEMPLATE_TOKEN.finditer(template or ""):
        stack[-1][0].append(template[position:match.start()])
        position = match.end()
        token = match.group(0)
        if token == "[":
            stack.append([[], False])
        elif token == "]":
            if len(stack) == 1:
                stack[-1][0].append(token)
            else:
                parts, empty = stack.pop()
                if not empty:
                    stack[-1][0].append("".join(parts))
        elif match.group(1) in fields:
            value = fields[match.group(1)]
            stack[-1][1] = stack[-1][1] or not value
            stack[-1][0].append(value)
        else:
            stack[-1][0].append(token)
    stack[-1][0].append((template or "")[position:])
    while len(stack) > 1:
        parts, _empty = stack.pop()
        stack[-1][0].append("[" + "".join(parts))
    return "".join(stack[0][0])


def filename_template_for(status: str, ongoing: str, completed: str) -> str:
    return (completed or DEFAULT_COMPLETED_TEMPLATE) if status == "已完結" else (ongoing or DEFAULT_ONGOING_TEMPLATE)


FILENAME_MAX_LENGTH = 200


def build_smart_filename(fields: dict, template: str) -> str:
    """組出建議的匯出檔名（含 .txt），並把檔名不能用的字元換成底線。
    簡繁轉換是另一件事，呼叫端自己決定要不要再套 core.script_convert.convert_script。"""
    def render(values):
        text = re.sub(r"\s+", " ", render_filename_template(template, values)).strip()
        return text or values.get("title") or "未命名"

    name = render(fields)
    # Windows allows 255 characters per name (leave room for "- 複製" and the like): shorten the longer of title and
    # author (nearly always the title), so the latest chapter and the short one stay whole
    kept = {key: fields.get(key) or "" for key in ("title", "author")}
    shown = dict(fields)
    while len(name) > FILENAME_MAX_LENGTH and max(map(len, kept.values())) > 1:
        shorter, longer = sorted(kept, key=lambda key: (len(kept[key]), key == "title"))
        size = len(kept[longer])
        kept[longer] = kept[longer][:max(1, size - (len(name) - FILENAME_MAX_LENGTH) - 1, min(len(kept[shorter]), size - 1))]
        shown[longer] = kept[longer] + "…"
        name = render(shown)
    return _FILENAME_UNSAFE_REGEX.sub("_", name[:FILENAME_MAX_LENGTH]) + ".txt"


def _book_key(text: str) -> str:
    """比對書名、作者用：去掉空白，繁簡一律轉成簡體（檔名可能轉過繁簡）。"""
    from core.script_convert import get_opencc_converter
    text = re.sub(r"\s+", "", text or "")
    converter = get_opencc_converter("t2s")
    return converter.convert(text) if converter is not None and text else text


def same_book_files(folder: str, title: str, author: str, exclude=()) -> list:
    """資料夾裡檔名是同一本書的 TXT／Word 檔：[(路徑, 作者也對得上)]。

    書名一樣才算；兩邊都有作者時作者也要一樣（同名的別本書）。有一邊沒寫作者的也列出來，
    但 same_author 是 False（呼叫端預設不勾）。exclude：不列的路徑（剛匯出的那個檔）。"""
    title_key = _book_key(title)
    if not title_key or not folder or not os.path.isdir(folder):
        return []
    author_key = _book_key(author)
    excluded = {os.path.normcase(os.path.abspath(path)) for path in exclude}
    found = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not name.lower().endswith((".txt", ".docx")) or not os.path.isfile(path):
            continue
        if os.path.normcase(os.path.abspath(path)) in excluded:
            continue
        other_title, other_author, _status = extract_filename_metadata(name)
        if _book_key(other_title) != title_key:
            continue
        other_key = _book_key(other_author)
        if author_key and other_key and other_key != author_key:
            continue
        found.append((path, bool(author_key and other_key)))
    return found
