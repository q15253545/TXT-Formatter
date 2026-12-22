"""章節規則（辨識章節的組合、自己寫的規則）與視窗狀態的檔案存取。"""

import os
import re
import json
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



def _load_json(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as source:
            return json.load(source)
    except (OSError, ValueError, TypeError, RecursionError):
        return fallback


def _save_json(path, value):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        with open(temporary, "w", encoding="utf-8") as target:
            json.dump(value, target, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
        return True
    except OSError:
        return False


def load_user_chapter_rules():
    rules = _load_json(RULES_FILE, [])
    valid = []
    for rule in rules if isinstance(rules, list) else []:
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
    state = _load_json(WINDOW_FILE, None)
    if not isinstance(state, dict):
        return None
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
    state = _load_json(UI_STATE_FILE, {})
    if not isinstance(state, dict):
        return {}
    # 清單裡只會有字串、數字；混進清單或物件（檔案被改壞）的話，讀的地方轉成集合會出錯、程式開不起來
    return {key: [item for item in value if not isinstance(item, (list, dict))] if isinstance(value, list) else value
            for key, value in state.items()}


def save_ui_state(state: dict) -> bool:
    return _save_json(UI_STATE_FILE, state)


def save_window_state(x: int, y: int, width: int, height: int, maximized: bool) -> bool:
    return _save_json(WINDOW_FILE, {"x": int(x), "y": int(y), "width": int(width),
                                     "height": int(height), "maximized": bool(maximized)})
