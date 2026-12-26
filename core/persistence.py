"""章節規則（辨識章節的組合、自己寫的規則）與視窗狀態的檔案存取。

讀不到分三種：檔案不存在（第一次用、還原預設之後）就用預設值，照常存；檔案在、但讀不到（被別的程式佔用）
原檔還是好的，不能用預設值蓋掉；內容壞掉的，蓋掉之前先留一份副本。"""

import os
import re
import json
import shutil
import time
from pathlib import Path

from . import safe_regex

# 設定檔放在使用者的應用程式資料夾。TXT_FORMATTER_DATA_DIR 可以把它改到別處——
# 測試都用這個指到暫存資料夾，才不會蓋掉使用者真正的規則與介面設定。
_CONFIG_ROOT = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
APP_DATA_DIR = (Path(os.environ["TXT_FORMATTER_DATA_DIR"]) if os.environ.get("TXT_FORMATTER_DATA_DIR")
                else _CONFIG_ROOT / "TXTFormatter")
RULES_FILE = APP_DATA_DIR / "chapter_rules.json"
WINDOW_FILE = APP_DATA_DIR / "window.json"
UI_STATE_FILE = APP_DATA_DIR / "ui_state.json"

_unread: set = set()        # 檔案在、但開程式時讀不到的
_damaged: set = set()       # 讀得到、內容壞掉的
# 防毒、同步軟體常常只佔用一下：讀不到先重試。所有設定檔合計這麼多秒，啟動才不會變慢
_retry_left = 0.5
_RETRY_STEP = 0.05


def _read_json(path):
    global _retry_left
    while True:
        try:
            with open(path, "r", encoding="utf-8") as source:
                return json.load(source)
        except FileNotFoundError:
            raise
        except OSError:
            if _retry_left <= 0:
                raise
            time.sleep(_RETRY_STEP)
            _retry_left -= _RETRY_STEP


def _load_json(path, fallback, kind):
    """kind：內容該是哪一種（dict、list），不是就算壞掉。"""
    _unread.discard(path)
    _damaged.discard(path)
    try:
        value = _read_json(path)
    except FileNotFoundError:
        return fallback
    except OSError:
        _unread.add(path)
        return fallback
    except (ValueError, TypeError, RecursionError):
        value = None
    if isinstance(value, kind):
        return value
    _damaged.add(path)
    return fallback


def _keep_damaged_copy(path):
    """壞掉的設定檔留一份副本（只留最近一份）：裡面可能還有救得回來的規則、詞表。"""
    if path.exists() and path.stat().st_size:
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    _damaged.discard(path)


def _save_json(path, value):
    try:
        if path in _unread and path.exists():
            return False
        if path in _damaged:
            _keep_damaged_copy(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        with open(temporary, "w", encoding="utf-8") as target:
            json.dump(value, target, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
        return True
    except OSError:
        return False


def ui_state_unread() -> bool:
    """介面狀態沒讀到、這次不會存（各視窗關閉時會把預設值一起記下來，分不出哪些是使用者改的，不併回原檔）。"""
    return UI_STATE_FILE in _unread


def settings_problem() -> str:
    """設定沒有讀成時要告訴使用者的一句話；沒事是空字串。"""
    if UI_STATE_FILE in _unread:
        return "無法讀取設定檔，這次使用預設設定，變更不會儲存"
    if RULES_FILE in _unread:
        return "無法讀取章節規則，這次沒有套用，原有規則會保留"
    if UI_STATE_FILE in _damaged or RULES_FILE in _damaged:
        return "設定檔已損壞，改用預設設定；原檔會另存副本"
    return ""


def save_user_chapter_rules(rules: list):
    """存章節規則，回傳存好的規則；存不進去回傳 None。

    開程式時沒讀到原檔的話，使用者看到的是空的清單，不是刪掉了原有的規則：存之前再讀一次，把原有的併回來
    （同一個寫法用這次的設定）；還是讀不到就不存。"""
    was_unread = RULES_FILE in _unread
    if was_unread:
        existing = load_user_chapter_rules()
        if RULES_FILE in _unread:
            return None
        current = {(rule["pattern"], rule.get("level", 2)): rule for rule in rules}
        rules = ([current.pop((rule["pattern"], rule["level"]), rule) for rule in existing]
                 + list(current.values()))
    if _save_json(RULES_FILE, rules):
        return rules
    if was_unread:
        _unread.add(RULES_FILE)     # 讀到了但寫不進去：使用者的清單裡還是沒有原有的規則，下次存要再併一次
    return None


def load_user_chapter_rules():
    valid = []
    for rule in _load_json(RULES_FILE, [], list):
        if not isinstance(rule, dict):
            continue
        name = str(rule.get("name", "")).strip()
        pattern = str(rule.get("pattern", "")).strip()
        try:
            level = int(rule.get("level", 2))
            # 跟存的時候（辨識章節視窗）、實際比對用同一套：用 re 檢查的話，regex 才有的寫法
            # （\p{Han}、(?>…)、a++）存得進去、下次開程式卻整條不見
            safe_regex.compile(pattern, re.IGNORECASE)
        except (ValueError, TypeError, OverflowError, *safe_regex.errors):
            continue
        if name and pattern and level in (1, 2):
            item = {"name": name, "pattern": pattern, "level": level,
                    "enabled": bool(rule.get("enabled", True))}
            from .title_blocks import refresh_block_rule
            special = rule.get("special")
            if isinstance(special, str) and special.strip():
                # 自訂特殊標題：照那個字重新產生正則（寫法跟著程式更新）
                from .user_rules import special_word_rule
                valid.append(special_word_rule(special, level, bool(rule.get("enabled", True))))
                continue
            if isinstance(rule.get("blocks"), dict):
                # 「辨識章節」的組合：照積木重新產生正則（寫法跟著程式更新）；積木壞掉就當一般規則
                refreshed = refresh_block_rule({**rule, "level": level})
                if refreshed is not None:
                    item = refreshed
                valid.append(item)
                continue
            if isinstance(rule.get("preset"), str):
                # 常用格式（「名稱＋篇」）：寫法跟著程式更新，照代號換成現在的；不認得的代號當一般的自訂規則
                from .user_rules import PRESET_RULES
                current = next((preset for preset in PRESET_RULES if preset["preset"] == rule["preset"]), None)
                if current is not None:
                    item["preset"] = rule["preset"]
                    item["pattern"] = current["pattern"]
            valid.append(item)
    return valid


def load_window_state():
    """上次關閉時的視窗大小與位置；沒有或壞掉就回傳 None（用預設值）。"""
    state = _load_json(WINDOW_FILE, {}, dict)
    try:
        geometry = [int(state[key]) for key in ("x", "y", "width", "height")]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if geometry[2] < 200 or geometry[3] < 150:
        return None
    return {"x": geometry[0], "y": geometry[1], "width": geometry[2], "height": geometry[3],
            "maximized": bool(state.get("maximized"))}


def load_ui_state() -> dict:
    """上次關閉時的介面狀態（主題、各種勾選…）；沒有或壞掉就是空的。各欄位的型別由讀的地方檢查。"""
    state = _load_json(UI_STATE_FILE, {}, dict)
    # 清單裡只會有字串、數字；混進清單或物件（檔案被改壞）的話，讀的地方轉成集合會出錯、程式開不起來
    return {key: [item for item in value if not isinstance(item, (list, dict))] if isinstance(value, list) else value
            for key, value in state.items()}


def save_ui_state(state: dict) -> bool:
    return _save_json(UI_STATE_FILE, state)


def save_window_state(x: int, y: int, width: int, height: int, maximized: bool) -> bool:
    return _save_json(WINDOW_FILE, {"x": int(x), "y": int(y), "width": int(width),
                                     "height": int(height), "maximized": bool(maximized)})
