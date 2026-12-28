"""PySide6 主視窗：目錄樹、排版、搜尋取代、復原重做。開檔、匯出、換檔前的詢問在 window_files，畫面的組成與寬窄切換在
window_layout，工具視窗、右鍵操作、介面狀態在 window_tools／window_toc_edit／window_state（都是 mixin）。

章節辨識與排版邏輯完全交給 core.structure_builder，這裡只負責畫面與把使用者
的操作轉成呼叫 core 純函式的參數。

復原／重做刻意不用 QPlainTextEdit 內建的 QTextDocument undo：忽略集合、
強制卷／章層級、自動標題快取這些「章節結構」狀態跟正文是綁在一起的，
只復原文字、不復原這些狀態，會讓目錄跟正文對不起來（點右鍵選單的操作
之後按 Ctrl+Z，文字復原了但目錄還停在操作後的樣子）。所以是
整份文字＋結構狀態一起存成快照（見 _checkpoint_document／
_restore_document_step），輸入文字時用計時器合併成一步，不是每個按鍵
存一份。
"""

import bisect
import os
import re
import sys
import time
from collections import Counter

from PySide6.QtCore import QItemSelectionModel, QPoint, QProcess, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication, QMainWindow, QTextEdit, QTreeWidget, QTreeWidgetItem

from core.chapter_parse import DEFAULT_TITLE_TAIL_ALLOWED, MAX_TITLE_LENGTH, build_title_check
from core.user_rules import pop_timed_out_rules
from core.collection import (
    chapter_gap_report, group_formal_chapters, missed_middle_chapters, missed_tail_chapters, missed_volumes,
    scan_chapter_candidates,
)
from core.export_records import ExportRecords
from core.reflow import looks_hard_wrapped
from core.filename_meta import DEFAULT_COMPLETED_TEMPLATE, DEFAULT_ONGOING_TEMPLATE
from core.format_options import FormatOptions
from core.script_convert import SCRIPT_SIMP, SCRIPT_TRAD, convert_script
from core.scan_cache import WARM_PHASES, clear_line_caches, freeze_line_caches
from core.structure_builder import BuildContext, build_document_structure
from core.persistence import (
    APP_DATA_DIR, RULES_FILE, UI_STATE_FILE, WINDOW_FILE, load_ui_state, load_user_chapter_rules,
    save_ui_state, save_user_chapter_rules, save_window_state, settings_problem,
)
from core.title_blocks import TEMPLATE_LABELS, TEMPLATES, block_rule, template

from . import app_log, checks, dialogs, i18n, icons, popups, toc_ops
from .app_log import action, timed
from .background import BackgroundJobs, menu_open
from .help_dialog import HelpDialog
from .notices import DONE, HINT, fill
from .options_panel import describe_options
from .text_positions import PositionMap
from .theme import (
    BODY_FONTS, BODY_STRONG, DEFAULT_THEME, IMAGE_PX, STYLESHEET_IMAGES, THEMES, TITLE_SCALE, VOLUME_SCALE, build_stylesheet,
    font_css, set_active_tokens, theme_tokens,
)
from .toc_tree import TocTree
from .widgets import AppWidgetPolisher, refresh_theme
from .window_common import (
    AUTO_TOC_REFRESH_SECONDS, DEFAULT_STRUCTURE_MODE, EDITOR_BASE_FONT_PX, EDITOR_ZOOM_MAX, EDITOR_ZOOM_MIN,
    MARKER_GUIDE, MAX_HIGHLIGHT_SPANS, MAX_HISTORY_CHARS, MAX_HISTORY_STEPS, MIN_HISTORY_STEPS, PATCH_LIMIT, PENDING_LINE_MAP_LIMIT,
    TYPING_CHECKPOINT_DELAY_MS, WARM_CHUNK_LINES, WARM_NOW_LINES, WARM_START_DELAY_MS, _MARKER_REGEX,
    _ToolDialogWatcher, _chapter_line_mapper, _diff_line_mapper, _format_line_mapper, _line_opcodes, _put_lines,
    _select_line, _tree_depth, encoding_label, followed_rows, forget_line_rows, kept_rows, remember_line_rows, same_row,
    short_toc_label,
)
from .window_checks import CHECK_DELAY_MS, ChecksMixin
from .window_files import QUIT, RESTORE, FilesMixin
from .window_findings import FindingsMixin
from .window_layout import WindowLayoutMixin
from .window_place import PlaceMixin
from .window_reading import ReadingMixin
from .window_state import WindowStateMixin
from .window_tools import ToolWindowsMixin
from .window_toc_edit import TocEditMixin


# 本文上方跟檔案有關的提醒（notices 的代號；FILE_NOTICE 也是設定檔裡「不再提示」記錄的一部分，不能改）
FILE_NOTICE, WRAP_NOTICE = "file", "wrap"
_GAPS_SPELLED = 5           # 一鍵排版的提示：缺口在這之內就寫出是哪幾章，再多只寫幾章


_OWN_NUMBERS = re.compile(r"（([^（）]+)）$")      # group_formal_chapters 替自己一組編號的節、特殊標題加的名稱


class MainWindow(PlaceMixin, ReadingMixin, ChecksMixin, FindingsMixin, FilesMixin, WindowLayoutMixin, WindowStateMixin,
                 ToolWindowsMixin, TocEditMixin, QMainWindow):
    @property
    def tokens(self):
        """目前主題的配色。"""
        return theme_tokens(self.theme_name)

    def __init__(self):
        super().__init__()
        # 英文名稱：繁簡切換時不用跟著換（設定檔資料夾也叫 TXTFormatter）
        self.setWindowTitle("TXT Formatter")
        self.setWindowIcon(icons.make_app_icon())
        # 視窗大小依螢幕決定，不寫死：直立螢幕在 200% 縮放下，
        # 程式看到的可用寬度只有 720，硬塞 1360 會有一半在畫面外。
        self._restore_window_geometry()

        self.input_file = ""
        self.detected_encoding = "utf-8"
        self._epub_info = None
        self.export_format = "TXT"      # 匯出設定的「匯出格式」：TXT／EPUB
        self.export_split = False       # 匯出設定的「匯出方式」：每章一個檔（只有 TXT）
        self.raw_lines: list[str] = []
        self.user_chapter_rules: list = load_user_chapter_rules()
        self.auto_titles: dict = {}
        self.force_lv1_chapters: set = set()
        self.force_lv2_chapters: set = set()
        self.structure_mode = DEFAULT_STRUCTURE_MODE
        # 標題結尾允許字元（辨識章節的「章名結尾可以是」）
        self.title_tail_allowed = DEFAULT_TITLE_TAIL_ALLOWED
        self.title_tail_custom = ""     # 使用者在「標題結尾」分頁自己加的標點
        self.disabled_words = frozenset()           # 「辨識章節」關掉的章節單位、特殊標題
        self._cut_tail_read = False                 # 這次讀檔去掉了結尾不成字的位元組
        self._read_picked = self._encoding_picked = False      # 編碼是使用者選的：剛讀的那個檔、開著的這一份
        self.special_levels = {}                    # 「辨識章節」改成卷或章的特殊標題（只記跟預設不同的）
        self.max_title_length = MAX_TITLE_LENGTH    # 「辨識格式 → 標題長度」
        self.filename_ongoing = DEFAULT_ONGOING_TEMPLATE     # 匯出檔名格式（連載中／未指定）
        self.filename_completed = DEFAULT_COMPLETED_TEMPLATE  # 匯出檔名格式（已完結）
        self.filename_script = SCRIPT_TRAD                    # 匯出檔名轉繁體／簡體；跟著介面繁簡切換
        self._filename_script_chosen = False                  # 在匯出設定自己選過：不再跟著介面換
        self.absorbed_titles: dict = {}             # 重複標題的預覽：重複那一行 → 保留的標題行
        self.absorbed_title_items: set = set()
        self._infer_volumes = False     # 章節問題「選項」的「自動補齊卷號與卷名」
        self._merge_titles = False      # 「自動合併標題」：下行章名＋重複標題（預覽，套用到本文才寫進去）
        # 預覽列按了「取消預覽」：只有這本書先不預覽，記下原本的開關（合併標題, 補齊卷），換書時恢復
        self._suspended_previews = None
        # 合併下行標題的預覽：標題行號 → (章名所在行號, 章名)；目錄上對應的項目
        self.merged_titles: dict = {}
        self.merged_title_items: set = set()
        self.format_options = FormatOptions(structure=DEFAULT_STRUCTURE_MODE)

        # 目錄項目（QTreeWidgetItem 物件本身當 key）→ 原始行號（0 起算）／
        # 顯示行號（1 起算）。目錄每次重建都是新的物件，舊的 key 就作廢。
        self.chapter_raw_map: dict = {}
        self.chapter_index_map: dict = {}
        self.chapter_records: dict = {}
        self.toc_boundary_map: dict = {}
        # 開著的工具對話框（標點校對、重複章節、辨識章節…）：非模式，
        # 開著時也能編輯本文。同一種只開一個。
        self._tool_dialogs: dict = {}
        self._tool_dialog_watcher = _ToolDialogWatcher(self)

        # 目錄顯示切換：完整標題／簡稱各自快取一份，切換時不必重新計算。
        self.toc_compact_mode = False
        self.toc_full_labels: dict = {}
        self.toc_compact_labels: dict = {}
        self._place_rows: list = []         # 目錄每一項的顯示行號（排好序）、那一行的項目、游標現在在哪一項
        self._place_items: list = []
        self._place_current = None          # 目前位置（window_place）
        self._jumping_from_toc = False      # 正在從目錄跳到本文：目錄不用跟著捲、選取不動
        self._place_paused = False          # 正在重建目錄
        self._selection_follows = True      # 重建目錄之前，選取是不是就是目前位置
        self._seen_revision = 0             # 處理過的最後一次本文變動（QTextDocument.revision）
        self.gap_items: dict = {}           # 缺章列 → （從第幾章, 到第幾章, 單位）
        self.gap_rows: dict = {}            # 缺章列 → 缺口標在本文哪一章的標題（行號）
        self.toc_shows_words = False        # 目錄「顯示」的每章字數
        self._word_labels: dict = {}        # 上一次的每章字數（標題路徑 → 字數）：目錄重建後先填回去
        self._word_summary = None
        self._chapter_numbers: dict = {}    # 章的項目 → 全書第幾章（本文上緣的「第幾／共幾章」）
        self._toc_serial = 0                # 目錄每重建一次加一；照目錄算的東西（檔名的缺章…）憑它快取
        self._name_parts_cache = (None, ("", 0, 0))
        self._missing_cache = (None, [])
        # 上次畫目錄之後，正文行號經過的每一次位移（換算函式，依序套用）；
        # 重畫目錄時用來把原本選取的章節對到新位置。
        self._pending_line_maps: list = []

        # 復原／重做：整份文字＋結構狀態的快照陣列，見模組開頭說明。
        self._history: list[tuple] = []
        self._history_position = -1
        self._restoring_history = False
        self._typing_checkpoint_timer = QTimer(self)
        self._typing_checkpoint_timer.setSingleShot(True)
        self._typing_checkpoint_timer.timeout.connect(self._checkpoint_document)
        self._typing_checkpoint_timer.timeout.connect(self._refresh_toc_after_typing)
        self._toc_rebuild_seconds = float("inf")      # 上一次重建目錄花了多久（打字停下來時要不要順便更新）
        # 連續轉滑鼠滾輪縮放時，標題格式只在停下來之後重套一次。
        self._format_refresh_timer = QTimer(self)
        self._format_refresh_timer.setSingleShot(True)
        self._format_refresh_timer.setInterval(120)
        self._format_refresh_timer.timeout.connect(self._refresh_title_formats)

        # 主題：選過的記在 ui_state.json；第一次開啟用簡約藍，不跟系統設定走。
        self.theme_name = DEFAULT_THEME
        self._editor_zoom = 100
        # 標題加粗／隱藏標記只改字元格式，Qt 一樣會發 textChanged；這段期間
        # 不能當成「使用者在打字」，否則「復原」按鈕會亮起來。
        self._applying_formats = False
        # 章節標記平常藏起來，在本文上緣的「顯示」打開才顯示（只影響顯示）。
        self._show_title_markers = False
        # 匯出時要不要移除標記：只看章節標記說明裡的勾選，跟「顯示章節標記」無關。
        self._strip_markers_on_export = True
        self._ask_old_files_on_export = True
        # 按「重新整理目錄」時，最新卷／最新章無條件重新填入。
        self._force_last_found = False
        # 推定卷（本文沒有卷標題、由卷結尾行推得的卷）：目錄項目 → 資訊
        self.virtual_volume_items: dict = {}
        self.split_volume_items: set = set()   # 從每章標題拆出來、本文還沒有卷標題的卷
        self.part_separator_items: set = set()  # 三層的書裡畫成分隔列的「第N部」（toc_ops.part_separator_items）
        self.part_volume_items: set = set()     # 同一本書裡直接收章的「第N部」：照部的樣子畫（toc_ops.part_volume_items）
        self._restoring_tree = False
        # 已剪下、等著貼上的章節（照檔案總管的做法：按貼上才真的搬動）。
        self._cut_state: dict | None = None
        # 正文的版本號：每次正文真的變動就加一（純顯示的格式變更不算）。
        # 目錄、搜尋結果、raw_lines 各自記下自己是在哪一版算出來的，過期的
        # 位置就不能再拿去改文字。
        self._text_version = 0
        # 目錄認出的標題行每變一次就加一（改辨識規則、結構時本文版本不變）：檢查結果是照當時的標題行排除的，
        # 標題行變了就作廢，免得新認成標題的行還被當成廣告刪掉
        self._outline_generation = 0
        self._warm_lines = None
        self._warm_position = 0
        self._warm_phase = 0                # index into WARM_PHASES; phase 0 is what the scan windows need
        self._hint_after_warm = False       # the TOC hint's whole-book scan is waiting for the warming to finish
        self._warm_timer = QTimer(self)
        self._warm_timer.setSingleShot(True)
        self._warm_timer.timeout.connect(self._warm_step)
        self._background = BackgroundJobs(self)
        self._build_checks()
        self._toc_build_running = False
        self._toc_waiters: list = []       # 等目錄跟上本文的工具視窗（_when_toc_current）
        self._toc_text_version = -1
        self._synced_text_version = -1
        self._synced_text = ""
        self._position_map = PositionMap("")
        self._position_map_version = -1
        # 本文上的標題格式：（哪一版本文, 什麼配色與字級, 行號 → 那一行畫成什麼）；對不上就整份洗掉重畫
        self._title_looks = (None, None, {})
        # 剛就地改好、逐字核對過的那一份：（哪一版, 文字, 每一行, 改之前的每一行, 新舊比對）
        self._placed = None
        self._done_step = None              # 本文上方「復原」對應的那一步
        self._undo_reset = None             # 剛還原排版設定：怎麼換回來
        # 這份本文在磁碟上有哪幾份：沒有跟現在一樣的完整一份，換檔案、關視窗前要先問（window_files）
        self.export_records = ExportRecords()
        self.progress = None               # 正在讀檔、轉換（progress.Progress）：這段期間不能關閉、不收拖進來的檔案
        self._restarting = False           # 還原預設：正在重新開啟程式
        self._settings_reset = False       # 還原預設後沒能自己重開
        self._mismatched = ("", "")        # 整頁的「編碼不符」是哪一個檔、用哪一種編碼讀的
        # 有一份文件在整理：開了檔、合併了檔，或在空白的本文區打字、貼上（未命名的新文件）
        self._document_open = False

        app_log.set_error_callback(self._show_unhandled_error)
        QApplication.instance().commitDataRequest.connect(self._on_session_ending)

        self._widget_polisher = AppWidgetPolisher(self)
        QApplication.instance().installEventFilter(self._widget_polisher)

        # 上次關閉時的介面狀態（深色模式、各種勾選…），畫面建好之後還原。
        self._ui_state = load_ui_state()
        self._pending_side_panel = None

        self._build_ui()
        self._apply_theme()
        self._set_document_actions_enabled(False)
        self.setAcceptDrops(True)
        self._restore_ui_state()
        # 設定沒讀成：開程式時說一次，第一次開檔再說一次（雙擊檔案開程式時，前一句馬上被開檔的訊息蓋掉）
        self._settings_notice = settings_problem()
        # 檔名轉繁簡的字典第一次用才載入（約 35 ms）：趁空檔先載好，不要算在開檔裡
        QTimer.singleShot(300, self, lambda: convert_script("檔名", self.filename_script))
        if self._settings_notice:
            self._show_status(self._settings_notice)
            self.state_page.show_notice(self._settings_notice)
        self.editor.setFocus()                  # 一打開就可以貼上、打字

    # ------------------------------------------------------------------
    # 主題
    # ------------------------------------------------------------------

    @action
    def set_theme(self, name: str):
        """換成指定的主題（主題選單）。"""
        if name not in THEMES:
            return
        self.theme_name = name
        self._apply_theme()

    def _apply_theme(self):
        tokens = self.tokens
        set_active_tokens(tokens)
        icons.clear_icon_cache()
        images = {name: icons.icon_file_path(icon, getattr(tokens, color), IMAGE_PX)
                  for name, (icon, color) in STYLESHEET_IMAGES.items()}
        QApplication.instance().setStyleSheet(build_stylesheet(tokens, images, popups.system_corners()))
        # 自己取色的元件（圖示、自繪、預覽）：主視窗和開著的工具視窗（非模式，換主題時可能開著）
        for window in (self, *getattr(self, "_tool_dialogs", {}).values()):
            refresh_theme(window)
        self._apply_editor_style()
        self.theme_actions[self.theme_name].setChecked(True)
        # 目錄裡自己上色的項目（推定卷、已剪下）要照新主題重算。
        self._style_virtual_volumes()
        self._style_cut_items()
        # 章名顏色與顯示中的章節標記是畫在本文上的格式，也要照新主題重畫；
        # 目錄不是最新的話，下次重建目錄時就會畫，這裡不必為此重建。
        if hasattr(self, "_toc_text_version") and self._toc_text_version == self._text_version:
            self._apply_title_formats()
        self.options_panel.fit_combos()          # 樣式表會影響下拉框需要的寬度
        # 只有尋找列開著時才重搜（反白顏色要跟著主題換）；關著時重搜會把
        # 已經清掉的搜尋反白又畫回本文上。
        if self._find_open():
            self.find_bar.refresh()

    # ------------------------------------------------------------------
    # 關閉
    # ------------------------------------------------------------------

    def closeEvent(self, event):
        # 讀檔、繁簡轉換為了更新進度會讓 Qt 處理事件，這時關閉會在做到一半時把視窗拆掉：能取消的先停下來再關
        if self.progress is not None:
            event.ignore()
            if self.progress.cancellable:
                self.progress.cancel()
                QTimer.singleShot(50, self, self.close)
            else:
                self._show_status("轉換進行中，完成後再關閉")
            return
        if self._restarting:
            self._background.stop()
            event.accept()
            return
        if not self._confirm_discard_changes(QUIT):
            event.ignore()
            return
        if self._settings_reset:        # 不寫回舊設定
            self._background.stop()
            event.accept()
            return
        self._close_tool_dialogs()      # 工具視窗的勾選在它關閉時才記下來
        self._save_settings()
        self._warm_timer.stop()
        self.checks.clear()
        self._background.stop()        # 正在算的停掉、等它離開：還在跑就把視窗拆掉會崩潰
        event.accept()

    def _save_settings(self):
        geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
        save_window_state(geometry.x(), geometry.y(), geometry.width(), geometry.height(),
                          self.isMaximized())
        save_ui_state(self._collect_ui_state())

    def _warm_scan_caches(self):
        """利用空檔分批先算好各種掃描的逐行判斷（core/scan_cache.py），第一次檢查才不會卡。
        不用背景執行緒：跟畫面搶 Python 的執行權，開檔後第一次畫面反而會慢一秒多。
        每批幾毫秒、開檔後等一下才開始；換了檔案就從新的檔案重來。"""
        self._warm_lines = list(self.raw_lines)
        self._warm_position = 0
        self._warm_phase = 0
        self._warm_timer.start(WARM_START_DELAY_MS)

    def _drop_line_caches(self):
        self._warm_timer.stop()
        self._warm_lines = None
        self._hint_after_warm = False
        clear_line_caches()
        forget_line_rows()

    def _caches_cold(self, phase: int = 0) -> bool:
        """Are the scan windows' caches (WARM_PHASES up to `phase`: 0 for the ad / note scans, 1 for the punctuation
        check) still far from warm? A little left (a small file, or warming almost done) is just finished now — well
        under half a second — so only a large file makes a scan wait."""
        lines = self._warm_lines
        if lines is None or self._warm_phase > phase:
            return False
        if (phase - self._warm_phase + 1) * len(lines) - self._warm_position > WARM_NOW_LINES:
            return True
        while self._warm_lines is not None and self._warm_phase <= phase:
            WARM_PHASES[self._warm_phase](lines[self._warm_position:])
            self._warm_position = len(lines)
            self._warm_step()       # moves on to the next phase and runs anything waiting
        return False

    def _warm_step(self):
        lines = self._warm_lines
        if lines is None:
            return
        if self._warm_position >= len(lines):
            self._warm_phase += 1
            self._warm_position = 0
            self.checks.wake()               # 背景檢查等的就是這幾批（check_ready）
            if self._warm_phase >= len(WARM_PHASES):
                self._warm_lines = None
                freeze_line_caches()
                if self._hint_after_warm:
                    self._hint_after_warm = False
                    self._toc_hint_timer.start()
                return
        warm = WARM_PHASES[self._warm_phase]
        end = self._warm_position + WARM_CHUNK_LINES
        warm(lines[self._warm_position:end])
        self._warm_position = end
        self._warm_timer.start(0)

    def _set_structure(self, value: str):
        """這本書的結構（單本、合集）；換書、關檔回到自動判斷，開著的辨識章節視窗也跟著改。"""
        self.structure_mode = self.format_options.structure = value
        dialog = self._tool_dialogs.get("recognition")
        if dialog is not None:
            dialog.set_structure(value)

    @timed
    def _set_editor_text(self, text: str, map_row=None):
        """換掉整份內容。

        map_row：舊行號 → 新行號。有給就把游標與畫面最上面那一行放回原本的內容上，
        不然整份替換後游標會跑到最後一行；"diff" 表示比對新舊兩版自己算。
        檢查結果的行號也照比對的結果搬；對不起來的（排版、搬動章節）等重新檢查。"""
        if map_row is not None and self._typing_checkpoint_timer.isActive() and not self._restoring_history:
            # 剛打的字還沒存成一步：先存起來，這次整份替換（全部取代、工具視窗…）才是獨立的一步，
            # 復原時不會連打的字一起退掉。
            self._checkpoint_document()
        view = old_lines = None
        if map_row is not None and self.editor.document().characterCount() > 1:
            view = self._capture_view()
            if map_row == "diff":
                old_lines = (self.raw_lines if self._synced_text_version == self._text_version
                             else self.editor.toPlainText().split("\n"))
                new_lines = text.split("\n")
                opcodes = _line_opcodes(old_lines, new_lines)
        if old_lines is None or not self._patch_text(text, old_lines, new_lines, opcodes):
            self._replace_whole_text(text)
        runs = None
        if view is not None and map_row == "diff":
            map_row = _diff_line_mapper(opcodes)
            runs = [(a, c, b - a) for tag, a, b, c, _d in opcodes if tag == "equal"]
        elif map_row is same_row:
            runs = [(0, 0, self.editor.document().blockCount())]
        self.checks.lines_replaced(runs)
        if view is not None:
            self._restore_view(view, map_row)

    def _replace_whole_text(self, text: str):
        self._placed = None
        cursor = self.editor.textCursor()
        self._replacing_text = True
        try:
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text, QTextCharFormat())      # 給一般格式，不然整份會沿用原本第一個字的（標題）
            cursor.endEditBlock()
        finally:
            self._replacing_text = False
        self._title_looks = self._text_version, None, {}

    def _patch_text(self, text: str, old_lines: list, new_lines: list, opcodes: list) -> bool:
        """整份改本文只動到幾行：只換那幾行，其他的字、標題格式都不碰（24MB 整份換要三、四百毫秒）。
        換完跟 text 逐字核對，不一樣就回傳 False，由呼叫的人整份換——行號、比對哪裡想錯了，也不會多字少字。"""
        self._placed = None
        changes = [opcode for opcode in opcodes if opcode[0] != "equal"]
        document = self.editor.document()
        if (len(changes) > PATCH_LIMIT or document.blockCount() != len(old_lines)
                or self.editor.has_title_preview()):         # 預覽記在段落上（藏起來的行、接上去的章名）
            return False
        version, look, rows = self._title_looks
        looks = (look, {there: rows[row] for row, there in kept_rows(opcodes, rows).items()}) \
            if version == self._text_version else None
        if changes:
            plain = QTextCharFormat()
            cursor = QTextCursor(document)
            self._replacing_text = True
            cursor.beginEditBlock()
            try:
                for _tag, first, last, start, stop in reversed(changes):      # 從後面改起，前面的行號不會動
                    _put_lines(cursor, first, last, new_lines[start:stop], plain)
            finally:
                cursor.endEditBlock()
                self._replacing_text = False
        else:
            self._on_editor_text_changed()          # 只有章節層級不同的一步：照樣當成換過一次
        if self.editor.toPlainText() != text:
            return False
        self._title_looks = (self._text_version, *looks) if looks is not None else (None, None, {})
        self._placed = self._text_version, text, new_lines, old_lines, opcodes
        return True

    def _capture_view(self) -> tuple:
        cursor = self.editor.textCursor()
        return cursor.blockNumber(), cursor.positionInBlock(), self.editor.firstVisibleBlock().blockNumber()

    def _restore_view(self, view: tuple, map_row):
        """游標放回對應的那一行（同一欄，行變短就放行尾），畫面最上面也對回原本那一行。"""
        row, column, top = view
        document = self.editor.document()
        last = document.blockCount() - 1
        top_block = document.findBlockByNumber(max(0, min(last, map_row(top))))
        block = document.findBlockByNumber(max(0, min(last, map_row(row))))
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + max(0, min(column, block.length() - 1)))
        self.editor.setTextCursor(cursor)
        self.editor.verticalScrollBar().setValue(top_block.firstLineNumber())

    # ------------------------------------------------------------------
    # 復原／重做：整份文字＋章節結構狀態的快照
    # ------------------------------------------------------------------

    def _on_editor_text_changed(self):
        """打字時每個按鍵都會觸發；用計時器合併成「停頓 450ms 才存一步」，
        不然復原歷史會被逐字灌爆。結構性操作（合併／整理／連續編號…）自己
        會在動作結束時立刻呼叫 _checkpoint_document，不用等這個計時器。"""
        self._seen_revision = self.editor.document().revision()
        if self._applying_formats:
            return          # 只是套標題粗體／隱藏標記，正文一個字都沒變
        self._text_version += 1
        self.export_name.set_dirty(True)              # 跟匯出過的一樣的話，停下來存成一步時收起來（_checkpoint_document）
        self.checks.schedule(CHECK_DELAY_MS)
        self._expire_edit_notices()
        if not self._document_open:
            self._fit_state_page()
        if not self._document_open and not self._restoring_history:
            # 等這次輸入結束再建立：建目錄會套標題格式，不能在文字變動的通知裡改文件
            QTimer.singleShot(0, self._start_untitled_document)
        if self._find_open():
            # 搜尋結果記的是字元位置，正文一變就全部作廢，不能再拿去取代。
            self.find_bar.invalidate()
        if self._restoring_history:
            return
        self._typing_checkpoint_timer.start(TYPING_CHECKPOINT_DELAY_MS)
        self._update_history_buttons()

    @timed
    def _checkpoint_document(self):
        """把目前的正文與章節結構存成一步；跟最新一步完全相同就不重複存。"""
        if self._restoring_history:
            return
        # 這一步已經包含還沒被計時器存起來的輸入，計時器不用再跑。
        self._typing_checkpoint_timer.stop()
        # 先把「記在第幾行」的章節狀態對到目前的文字，否則快照會是「新的文字
        # 配舊的行號」，復原之後強制層級、自動標題記錄會落在別行。
        state = self._document_state()
        self._show_unexported(state[0])
        if self._history_position >= 0 and self._history[self._history_position] == state:
            self._update_history_buttons()
            return
        del self._history[self._history_position + 1:]
        self._history.append(state)
        self._trim_history()
        self._history_position = len(self._history) - 1
        self._update_history_buttons()

    def _document_state(self) -> tuple:
        """目前的正文與章節結構（復原歷史的一步）。"""
        self._sync_raw_lines()
        text = (self._synced_text if self._synced_text_version == self._text_version
                and self._synced_text is not None else self.editor.toPlainText())
        return (
            text,
            frozenset(self.force_lv1_chapters),
            frozenset(self.force_lv2_chapters),
            dict(self.auto_titles),
        )

    def _trim_history(self):
        """同時套用步數上限與記憶體預算，從最舊的步驟開始丟棄。"""
        if len(self._history) > MAX_HISTORY_STEPS:
            del self._history[:len(self._history) - MAX_HISTORY_STEPS]
        while len(self._history) > MIN_HISTORY_STEPS:
            total = sum(len(step[0]) for step in self._history)
            if total <= MAX_HISTORY_CHARS:
                break
            del self._history[0]

    @action
    def _undo(self):
        if self._undo_reset is not None and self.body_notices.has(DONE):       # 剛做的是還原排版設定
            self._undo_reset()
            return
        self._restore_document_step(-1)

    @action
    def _redo(self):
        self._restore_document_step(1)

    def _restore_state(self, state: tuple):
        """換回 _document_state() 存下的一份正文與章節結構（不記成新的一步）。"""
        self._restoring_history = True
        try:
            self._set_editor_text(state[0], "diff")
            # 先記下行號位移（目錄選取要用），再用快照整組覆蓋章節狀態。
            if not self._adopt_placed(remap_state=False):
                self._adopt_lines(state[0].split("\n"), remap_state=False)
            self.force_lv1_chapters = set(state[1])
            self.force_lv2_chapters = set(state[2])
            self.auto_titles = dict(state[3])
            self._rebuild_toc()
        finally:
            self._restoring_history = False

    @timed
    def _restore_document_step(self, direction: int):
        self._typing_checkpoint_timer.stop()
        # 復原／重做前先把「正在輸入到一半、還沒被計時器存檔」的內容存起來，
        # 不然這段修改會直接消失，也跳不回來。
        self._checkpoint_document()
        target = self._history_position + direction
        if not 0 <= target < len(self._history):
            self._show_status("沒有可以復原的步驟" if direction < 0 else "沒有可以重做的步驟")
            return
        self._restore_state(self._history[target])
        self._history_position = target
        self._show_unexported(self._history[target][0])
        self._update_history_buttons()
        self._show_status("已復原" if direction < 0 else "已重做")

    def _on_editor_zoom(self, step: int):
        """Ctrl＋滾輪：本文字級每格 10%，範圍 50%～300%；只影響顯示。"""
        zoom = 100 if step == 0 else min(EDITOR_ZOOM_MAX, max(EDITOR_ZOOM_MIN, self._editor_zoom + step * 10))
        if zoom == self._editor_zoom:
            return
        self._set_zoom(zoom)
        self._format_refresh_timer.start()

    def _set_zoom(self, zoom: int):
        self._editor_zoom = zoom
        self._apply_editor_style()
        if self._reading:
            self.editor.fit_reading()
            self._fit_body(self.body_column.width())
        self.zoom_stepper.set_value(zoom, EDITOR_ZOOM_MIN, EDITOR_ZOOM_MAX)

    def _update_selection_label(self):
        """選取的字數：用位置相減、扣掉跨過的換行，不把選取的文字整段複製出來（整本全選的大檔也不卡）。"""
        cursor = self.editor.textCursor()
        if not cursor.hasSelection():
            self.selection_label.hide()
            return
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        document = self.editor.document()
        breaks = document.findBlock(end).blockNumber() - document.findBlock(start).blockNumber()
        self.selection_label.setText(i18n.T("已選取 {count} 字").format(count=f"{end - start - breaks:,}"))
        self.selection_label.show()

    def _apply_editor_style(self):
        """本文的字型、字級與文字選取色。

        字級是整份樣式表的 * 規則給的，對元件呼叫 setFont／zoomIn 會被樣式表
        蓋掉；只有元件自己的樣式表比全域的優先，所以用這個方式改。

        文字反白一律是搜尋「目前這一筆」的顏色：搜尋、從對話框跳到某一行、
        平常用滑鼠選字，看起來都是同一種反白。"""
        tokens = self.tokens
        # 限定在本文自己身上：沒有選擇器的規則會傳給右鍵選單、捲軸這些子元件
        self.editor.setStyleSheet(
            "QPlainTextEdit#bodyText {"
            f"font-family: {font_css(BODY_FONTS)}; "
            f"font-size: {round(EDITOR_BASE_FONT_PX * self._editor_zoom / 100)}px; "
            f"selection-background-color: {tokens.find_now}; selection-color: {tokens.ink};"
            "}")

    def _positions(self) -> PositionMap:
        """目前正文的「Python 位置 ↔ Qt 位置」換算表（依文字版本快取）。"""
        if self._position_map_version != self._text_version:
            self._position_map = PositionMap(self.editor.toPlainText())
            self._position_map_version = self._text_version
        return self._position_map

    def _text_version_now(self) -> int:
        return self._text_version

    def _ensure_toc_current(self):
        """正文行數變過之後，目錄記的行號就指到別行了；先重建目錄再動手。

        重建時會依行號位移把原本選取的章節對到新節點（見 _capture_tree_view），
        所以使用者的選取不會跑掉。"""
        if self._toc_text_version != self._text_version:
            self._rebuild_toc()

    def _update_cursor_position_label(self):
        cursor = self.editor.textCursor()
        self.cursor_position_label.setText(i18n.T("第 {line} 行，第 {column} 欄").format(
            line=f"{cursor.blockNumber() + 1:,}", column=f"{cursor.positionInBlock() + 1:,}"))
        self._update_place(cursor.blockNumber())

    @action
    def _on_whitespace_toggled(self, enabled: bool):
        """本文上緣「顯示」的內文空格；說明只在使用者自己切換時寫在狀態文字（triggered）。"""
        self.editor.set_show_whitespace(enabled and not self._reading)

    def _on_format_option_toggled(self, label: str, on: bool, description: str):
        """排版設定的開關：切換之後說一句它會做什麼（開關本身不放滑鼠提示）。"""
        if on:
            message = i18n.T(f"已開啟「{label}」：{description}")
        else:
            message = i18n.T(f"已關閉「{label}」")
        self._show_status(message, translated=True)

    def _on_format_choice_changed(self, label: str, value: str):
        """排版設定的下拉：換了之後說一句現在是什麼、什麼時候用。"""
        self._show_status(i18n.T(f"{label}改成「{value}」"),
                          translated=True)

    # ------------------------------------------------------------------
    # 介面繁／簡
    # ------------------------------------------------------------------

    @property
    def simplified(self) -> bool:
        """介面文字是不是簡體。"""
        return self.language_actions[True].isChecked()

    @action
    def set_language(self, simplified: bool):
        """只換介面文字，不動本文與目錄；匯出檔名的繁簡預設跟著換，仍可在匯出設定裡另外指定。"""
        self.language_actions[simplified].setChecked(True)
        i18n.set_simplified(simplified)
        i18n.install_qt_translation(QApplication.instance())
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() or widget is self:
                i18n.retranslate(widget)
        if not self._filename_script_chosen:
            self.filename_script = SCRIPT_SIMP if simplified else SCRIPT_TRAD
        self.metadata_bar.refresh_language()
        self.index_tabs.refresh_language()
        self.chapter_panel.refresh_language()
        self.encoding_button.refresh_language()
        self.options_panel.fit_combos()
        self._update_cursor_position_label()
        self._update_toc_count()
        self._retranslate_gap_rows()
        self.body_notices.refresh_language()
        self.state_page.refresh_language()
        for panel in self.finding_panels.values():
            panel.refresh_language()
        self._style_virtual_volumes()
        self._refresh_export_name()
        self._show_status("介面已切換為簡體" if simplified else "介面已切換為繁體")

    def open_log_folder(self):
        """Ctrl+Shift+L：打開記錄檔資料夾（回報問題時附上 app.log、faults.log）。"""
        app_log.LOG_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_log.LOG_DIR)))

    def _show_unhandled_error(self, summary: str):
        """程式內部錯誤：記錄檔已經寫好了，這裡只告訴使用者去哪裡找。"""
        if self.progress is not None:
            self.progress.pause()             # 不然它會擋住這個視窗
        if dialogs.crashed(QApplication.activeModalWidget() or self, summary):
            self.open_log_folder()

    def _show_status(self, message: str, *, translated: bool = False):
        """本文下緣的狀態文字，一律經過這裡才會跟著介面切換繁簡。新的一句蓋掉舊的，太長的截掉、完整的在滑鼠提示。"""
        self.status_label.setText(message if translated else i18n.T(message))

    # ------------------------------------------------------------------
    # 目錄樹
    # ------------------------------------------------------------------

    @action
    def rescan_toc(self):
        """依目前編輯器內容重新辨識章節（含重新學習文件規律）。"""
        if not self.editor.toPlainText().strip():
            return
        self._sync_raw_lines()
        self._force_last_found = True
        try:
            self._rebuild_toc()
        finally:
            self._force_last_found = False
        self._show_status("已重新掃描目錄")

    def _title_check(self):
        return build_title_check(self.title_tail_allowed, self.title_tail_custom, self.max_title_length)

    def _build_context(self) -> BuildContext:
        return BuildContext(
            raw_lines=self.raw_lines,
            options=self.format_options,
            user_chapter_rules=self.user_chapter_rules,
            auto_titles=self.auto_titles,
            force_lv1_chapters=self.force_lv1_chapters,
            force_lv2_chapters=self.force_lv2_chapters,
            invalid_tail_regex=self._title_check(),
            infer_volumes=self._infer_volumes,
            merge_titles=self._merge_titles,
            disabled_words=self.disabled_words,
            special_levels=self.special_levels,
            skip_duplicate_titles=self._merge_titles,
        )

    @timed
    def _rebuild_toc(self):
        started = time.perf_counter()
        ctx = self._build_context()
        result = build_document_structure(ctx, write_text=False, toc_only=True)
        self._populate_tree(result)
        self._toc_rebuild_seconds = time.perf_counter() - started
        self._warn_timed_out_rules()

    def _refresh_toc_after_typing(self):
        """打字停下來：重建目錄夠快的書順便更新目錄，打了新的標題不用按重新掃描。
        重建要比較久的大檔照舊等用到目錄時才重建（_ensure_toc_current），打字才不會一停就卡一下。"""
        if (self._toc_text_version != self._text_version and not self._restoring_history
                and self._toc_rebuild_seconds <= AUTO_TOC_REFRESH_SECONDS):
            if menu_open():            # 右鍵選單記著按到的那一章：關掉選單再換
                QTimer.singleShot(50, self, self._refresh_toc_after_typing)
                return
            self._rebuild_toc()

    def _warn_timed_out_rules(self):
        """自訂規則的正則在期限內跑不完：這次開啟期間已停用，告訴使用者是哪一條。"""
        names = pop_timed_out_rules()
        if names:
            self._show_status(f"自己寫的規則「{'、'.join(names)}」執行太久，已暫停使用；可在「辨識章節」修改")

    def _label_path(self, item) -> tuple:
        path = []
        while item is not None:
            path.append(self.toc_full_labels.get(item, item.text(0)))
            item = item.parent()
        return tuple(reversed(path))

    def _capture_tree_view(self):
        """重畫目錄前記下畫面狀態：哪些節點展開、選了哪些章節、捲到哪裡。

        選取用「正文行號」記（再經過這段期間的行號位移換算），不是用節點
        物件——重畫後節點全是新的。展開狀態用「標題路徑」記，行號位移不影響。
        """
        expanded = {self._label_path(item): item.isExpanded()
                    for item in self.toc_full_labels if item.childCount() or item in self.part_separator_items}
        # 同一行可能同時是卷和章（「第一卷 山河 第1章 開始」），只記行號的話
        # 還原時分不出是哪一個。另外記節點在目錄裡的深度。
        def key(item):
            return self._map_tree_line(self.chapter_raw_map[item]), _tree_depth(item)

        current = self.tree.currentItem()
        return {
            "expanded": expanded,
            "current": key(current) if current in self.chapter_raw_map else None,
            "selected": [key(item) for item in self.tree.selectedItems() if item in self.chapter_raw_map],
            "scroll": self.tree.verticalScrollBar().value(),
        }

    def _restore_tree_view(self, view):
        for item in self.toc_full_labels:
            if item.childCount() or item in self.part_separator_items:
                state = view["expanded"].get(self._label_path(item))
                if state is not None:
                    item.setExpanded(state)
        if not view["selected"] and view["current"] is None:
            return
        ordered = sorted(self.chapter_raw_map.items(), key=lambda pair: pair[1])
        rows = [row for _item, row in ordered]
        by_row: dict = {}
        for item, row in self.chapter_raw_map.items():
            by_row.setdefault(row, []).append(item)

        def nearest(key):
            # 章節還在就選回同一個（同一行有卷有章時選深度一樣的）；
            # 被刪掉了就選它前面最近的那一個。
            line, level = key
            same_row = by_row.get(line)
            if same_row:
                return min(same_row, key=lambda item: abs(_tree_depth(item) - level))
            position = bisect.bisect_right(rows, line) - 1
            return ordered[max(position, 0)][0] if ordered else None

        current = nearest(view["current"]) if view["current"] is not None else None
        # 設定目前項目時 Qt 會自動捲過去，捲的時候順便把收合的上層展開——
        # 使用者收起的卷就被打開了。還原期間先關掉自動捲動。
        # 摺起來的部也一樣：選回藏在裡面的章不要把部打開
        self.tree.setAutoScroll(False)
        self._restoring_tree = True
        try:
            if current is not None:
                # 只設成「目前項目」、不順便選起來：選取的由下面照原樣還原（原本可能只選了別的那一章）
                self.tree.setCurrentItem(current, 0, QItemSelectionModel.SelectionFlag.NoUpdate)
            for line in view["selected"]:
                item = nearest(line)
                if item is not None:
                    item.setSelected(True)
        finally:
            self.tree.setAutoScroll(True)
            self._restoring_tree = False
        self.tree.verticalScrollBar().setValue(view["scroll"])
        # scrollToItem 會把收合的上層自動展開，使用者收起的卷就被打開了；
        # 選到的章節藏在收合的卷底下時，只還原捲動位置就好。
        parent = current.parent() if current is not None else None
        while parent is not None and parent.isExpanded():
            parent = parent.parent()
        if current is not None and parent is None:
            self.tree.scrollToItem(current, QTreeWidget.ScrollHint.EnsureVisible)

    @timed
    def _populate_tree(self, result):
        self._toc_fold_timer.start()
        old_title_rows = set(self.chapter_raw_map.values())
        self._pause_place()
        view = self._capture_tree_view() if self.toc_full_labels else None
        self._drop_toc_items()
        self.tree.clear()
        self.tree.set_empty_text("目錄沒有章節")
        node_map = {}

        def populate(src_parent, dst_parent):
            for child in result.tree.get_children(src_parent):
                item = QTreeWidgetItem([result.tree.item(child, "text")])
                if dst_parent is None:
                    self.tree.addTopLevelItem(item)
                else:
                    dst_parent.addChild(item)
                node_map[child] = item
                populate(child, item)
                if item.childCount():
                    item.setExpanded(True)         # 卷一開始都展開；使用者收起來的由 _restore_tree_view 還原

        populate("", None)
        self.virtual_volume_items = {node_map[n]: dict(info) for n, info in result.virtual_volumes.items()}
        # 拆出來的卷：目錄上照常是卷，但本文還沒有卷標題 → 跟推定卷一樣用非原文色
        self.split_volume_items = {node_map[n] for n in result.split_volumes if n in node_map}
        self.part_separator_items = set(toc_ops.part_separator_items(self.tree))
        self.part_volume_items = set(toc_ops.part_volume_items(self.tree, self.part_separator_items))
        for item in self.part_separator_items:
            # 沒有子項目也畫展開箭頭：摺起來時藏住這一部的卷（只是畫面，目錄資料還是兩層）
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
            item.setData(0, TocTree.FOLD_ROLE, True)
            item.setExpanded(True)
        self.chapter_raw_map = {node_map[n]: row for n, row in result.chapter_raw_map.items()}
        # 合併下行標題（預覽）：目錄上的標題已經接上章名，本文還沒有 → 也用非原文色
        self.merged_titles = dict(result.merged_titles)
        self.merged_title_items = {item for item, row in self.chapter_raw_map.items() if row in self.merged_titles}
        self.absorbed_titles = dict(result.absorbed_titles)
        kept_rows = set(self.absorbed_titles.values())
        self.absorbed_title_items = {item for item, row in self.chapter_raw_map.items() if row in kept_rows}
        self.chapter_index_map = {node_map[n]: row for n, row in result.chapter_index_map.items()}
        self.chapter_records = {node_map[n]: dict(record) for n, record in result.chapter_records.items()}
        for item, record in self.chapter_records.items():
            if record.get("kind") == "volume":
                item.setData(0, TocTree.VOLUME_ROLE, True)
        self.toc_boundary_map = dict(self.chapter_index_map)

        self._toc_text_version = self._text_version
        if set(self.chapter_raw_map.values()) != old_title_rows:
            self._outline_generation += 1
        # 本文上緣的卷章要靠「行號 → 章節」查表；先排好序，游標移動時就只要二分搜尋，
        # 不必每次掃過全部章節。
        self._place_rows = sorted(self.chapter_index_map.values())
        rows_to_item: dict = {}
        for item, row in self.chapter_index_map.items():
            # 同一行有卷有章時用最深的那個（章）：上層的卷本來就會帶出來。
            current = rows_to_item.get(row)
            if current is None or _tree_depth(item) > _tree_depth(current):
                rows_to_item[row] = item
        self._place_items = [rows_to_item[row] for row in self._place_rows]
        self._place_current = None
        self.place_bar.set_place([], "")
        chapters = sorted((row, index, item) for index, (item, row) in enumerate(self.chapter_index_map.items())
                          if self.chapter_records.get(item, {}).get("kind") == "chapter")
        self._chapter_numbers = {item: number for number, (_row, _index, item) in enumerate(chapters, 1)}
        self._toc_serial += 1
        self._update_toc_count()
        self.toc_full_labels = {item: item.text(0) for item in node_map.values()}
        self.toc_compact_labels = {item: short_toc_label(label) for item, label in self.toc_full_labels.items()}
        self._apply_toc_label_mode()
        self._pending_line_maps = []
        self._refresh_gap_rows()
        self._show_word_counts()
        if view is not None:
            self._restore_tree_view(view)
        self._apply_title_formats()
        self._apply_merge_preview()
        self._style_virtual_volumes()
        self._style_cut_items()
        self.metadata_bar.set_last_found(result.last_found_vol, result.last_found_ch,
                                         force=self._force_last_found)
        # 目錄剛重建，行號跟本文一致；本文上緣照游標現在的位置重新顯示一次，
        # 不然改了章名、刪了章節之後還是舊的字，要移動游標才會更新。
        self._update_place(self._reading_row(), rebuilt=True)
        self._checks_follow_toc()
        self._export_name_timer.start()
        self._toc_hint_timer.start()

    def _drop_toc_items(self):
        """目錄要清掉了：所有記著目錄項目的地方先清空。清空之後項目就是已經刪掉的 Qt 物件，這中間送出的訊號、
        重畫誰去碰都會出錯。新增記著項目的屬性時一起加進來。"""
        self.chapter_raw_map = {}
        self.chapter_index_map = {}
        self.chapter_records = {}
        self.toc_boundary_map = {}
        self.toc_full_labels = {}
        self.toc_compact_labels = {}
        self.virtual_volume_items = {}
        self.split_volume_items = set()
        self.part_separator_items = set()
        self.part_volume_items = set()
        self.merged_title_items = set()
        self.absorbed_title_items = set()
        self.gap_items = {}
        self.gap_rows = {}
        self._place_rows = []
        self._place_items = []
        self._place_current = None
        self._chapter_numbers = {}
        self._missing_cache = (None, [])

    def _update_toc_hint(self):
        """目錄上方的提示，按一下把漏掉的章節收進來：
        目錄沒有卷——本文有連號的「卷一 卷名」（不帶「第」），加成組合；
        目錄是空的或太稀——本文裡最多的一種常用寫法（高信心的「可能漏掉」至少 3 行、目錄章數的五倍），
        加成辨識章節的組合；
        後半本換了寫法——最後一章之後的常用寫法章號接著往下數，一樣加成組合；接不上號、但後面還有
        一大段、裡面有同一種寫法（「2-1」這種沒有內建組合的），打開章節問題的「可能漏掉」；
        書中間換了寫法——目錄章號缺的那一段在本文是另一種常用寫法，加成組合。"""
        self._toc_hint_template = None
        self._toc_hint_format = None
        if not any(line.strip() for line in self.raw_lines):
            self.body_notices.drop(FILE_NOTICE)
            self.body_notices.drop(WRAP_NOTICE)
            for bar in (self.preview_bar, self.toc_hint):
                bar.hide()
            return
        self._update_preview_bar()
        # 行數、目錄項數、辨識規則都沒變（打字、改字）：沿用上次的判斷，不用再掃
        key = (self.input_file, len(self.raw_lines), len(self.chapter_raw_map), self.max_title_length,
               tuple(rule.get("pattern") for rule in self.user_chapter_rules))
        if key != self._toc_hint_key:
            if self._toc_looks_sparse(self._handled_title_rows()) and self._caches_cold(1):
                # 要整本掃一次的判斷等背景的逐行快取算好再做（_warm_step 做完會再叫一次）：
                # 大檔剛開檔就掃會卡三四倍久
                self._hint_after_warm = True
                self.toc_hint.hide()
                return
            self._toc_hint_key, self._toc_hint_result = key, self._find_toc_hint()
        text, self._toc_hint_template, self._toc_hint_format = self._toc_hint_result
        if self._toc_hint_template and self._has_template_rule(self._toc_hint_template):
            # 已經加過、還是收不進目錄（標題結尾、長度擋掉的）：再加一次也沒有用，改成帶使用者去看是哪幾行
            self._toc_hint_template, self._toc_hint_format = None, f"preset:{self._toc_hint_template}"
        self._toc_hint_notice = f"{self._book_key()}|hint|{self._toc_hint_template or self._toc_hint_format}"
        if text is None or self._toc_notice_dismissed(self._toc_hint_notice):
            self.toc_hint.hide()
            return
        i18n.set_text(self.toc_hint_label, text)
        i18n.set_text(self.toc_hint_button, "查看" if self._toc_hint_format else "加入辨識章節")
        self.toc_hint.show()

    def _update_preview_bar(self):
        """章節問題「選項」的預覽開關開著：目錄上方寫出預覽了什麼，套用到本文、取消預覽都在這裡。"""
        names = [name for on, name in ((self._merge_titles, "自動合併標題"),
                                       (self._infer_volumes, "自動補齊卷號與卷名")) if on]
        # 這本書沒有要改的地方就不出現：出現了使用者會順手按「取消預覽」，開關跟著關掉，提醒反而沒了
        preview = self._toc_preview_lines() if names else None
        if not preview:
            self.preview_bar.hide()
            return
        i18n.set_text(self.preview_bar.label, "預覽中：" + "、".join(names) + f"（{'、'.join(preview[1])}）")
        self.preview_bar.show()

    def cancel_toc_preview(self):
        """預覽列的「取消預覽」：這本書先不預覽，目錄回到本文原本的樣子。開關只是暫時關掉：
        開下一本書時恢復成原本的設定（開關是整個程式的設定，不該因為一本書不適合就一直關著）。"""
        if self._suspended_previews is None:
            self._suspended_previews = (self._merge_titles, self._infer_volumes)
        self.chapter_panel.set_merge_titles(False)
        self.chapter_panel.set_infer_volumes(False)
        self._merge_titles = self._infer_volumes = False
        self._rebuild_preview_toc()
        self._show_status("已取消預覽（只限這本書）")

    def _resume_previews(self):
        """換書：取消預覽時暫時關掉的開關恢復（不重建目錄：開檔接著就會建）。"""
        if self._suspended_previews is None:
            return
        self._merge_titles, self._infer_volumes = self._suspended_previews
        self._suspended_previews = None
        self.chapter_panel.set_merge_titles(self._merge_titles)
        self.chapter_panel.set_infer_volumes(self._infer_volumes)

    def _book_key(self) -> str:
        """「這本書不再提示」記在哪本書名下：有書名用書名（接續更新後檔名會換），沒有就用檔名。"""
        return self.metadata_bar.title_input.text().strip() or os.path.basename(self.input_file or "")

    def _wrap_worth_fixing(self) -> bool:
        """每一行都照固定寬度斷開，而且一鍵排版沒有開「整理段落換行」。"""
        return (not self.options_panel.current_options(self.structure_mode).reflow_paragraphs
                and looks_hard_wrapped(self.raw_lines))

    def _show_file_notices(self, *, damaged: int = 0, cut_tail: bool = False, garbled: bool = False,
                           hard_wrapped: bool = False):
        """開檔後的提醒（沒有就收起來）。按 ✕ 之後同一本書、同樣的提醒不再顯示：記的是 mark 那一串，
        跟畫面上的字分開，改了用詞也不會把已經略過的又叫出來。"""
        codec = self.detected_encoding
        found = []                     # （記錄用的字, 畫面上的字）
        if damaged:
            found.append((f"有 {damaged} 個字元無法以 {codec.upper()} 解碼（顯示為 �），存檔會永久遺失。",
                          f"有 {damaged:,} 個字無法以 {encoding_label(codec)} 讀取，顯示為 �，匯出後無法復原"))
        if cut_tail:
            found.append(("檔案結尾的最後一個字不完整，已略過；檔案可能沒有下載完整。",
                          "檔案結尾不完整，可能沒有下載完；已略過最後一個字"))
        if garbled:
            found.append(("文字看起來像亂碼：編碼可能不對，在本文下方的編碼選單換一種。", "疑似亂碼，請確認編碼"))
        self._post_book_notice(FILE_NOTICE, "|".join(mark for mark, _text in found),
                               "；".join(text for _mark, text in found),
                               ("換編碼…", self._show_encoding_menu) if damaged or garbled else None)
        self._post_book_notice(WRAP_NOTICE, "hard-wrapped" if hard_wrapped else "",
                               "本文每行在固定字數換行，段落被切斷", ("整理段落換行", self._show_reflow_option))

    def _post_book_notice(self, key: str, mark: str, text: str, action):
        """本文上方跟檔案有關的提醒：✕＝這本書不再提示。mark 是空的＝沒有這個問題。"""
        record = f"{self._book_key()}|{key}|{mark}"
        if not mark or self._toc_notice_dismissed(record):
            self.body_notices.drop(key)
            return
        self.body_notices.post(key, text, action=action, warn=True, close_tip="這本書不再提示",
                               on_close=lambda: self._dismiss_toc_notice(record))

    def _show_encoding_menu(self):
        button = self.encoding_button
        menu = button.menu()
        menu.popup(button.mapToGlobal(QPoint(0, -menu.sizeHint().height())))

    def _show_reflow_option(self):
        """提醒的「整理段落換行」：打開排版設定，焦點放在那個開關上。"""
        self._open_panel("options")
        self.options_panel.show_option("reflow_paragraphs")

    def _notify_done(self, text: str, *fields, undo: bool = True, action: tuple | None = None, more: tuple | None = None):
        """做完一個動作：本文上方說改了什麼、附「復原」，狀態文字也寫一份。要在存好復原步驟之後呼叫。
        text 裡的 {} 依序填 fields（章名這類書的內容，不轉繁簡）；action＝（按鈕文字, 做什麼）可以換掉「復原」，
        more 是放在它前面的另一顆（「查看」「開啟資料夾」）。
        「復原」只退這一步：本文或目錄之後又變過，提示就收起來（_expire_edit_notices）。"""
        self._undo_reset = None
        self.body_notices.drop(HINT)
        self._done_step = self._history[self._history_position] if undo and self._history_position > 0 else None
        if action is None and self._done_step is not None:
            action = ("復原", self._undo_done_step)
        self.body_notices.post(DONE, text, action=action, more=more, fields=fields)
        self._show_status(fill(text, fields), translated=True)

    def _hint(self, text: str, *fields, action: tuple | None = None):
        """現在做不到、要先做別的（沒選章節、排版設定都沒開…）：寫在本文上方，不擋操作。做了別的事就收起來。"""
        self.body_notices.post(HINT, text, action=action, warn=True, fields=fields)
        self._show_status(fill(text, fields), translated=True)

    def _undo_done_step(self):
        step, self._done_step = self._done_step, None
        self.body_notices.drop(DONE)
        # 本文沒變、只有章節層級變過的操作不會讓提示過期：確認現在還停在那一步
        if step is not None and self._history_position > 0 and self._history[self._history_position] is step \
                and not self._typing_checkpoint_timer.isActive():
            self._undo()

    def _expire_edit_notices(self):
        """本文又改過：做完的提示收起來（它的「復原」退的會是別的步驟），剪下的範圍也對不上了。"""
        self.body_notices.drop(DONE)
        self.body_notices.drop(HINT)
        if self._cut_state is not None:
            self._cut_state = None
            self._cut_expired = True
            self._cut_timer.start()

    def _toc_notice_dismissed(self, key: str) -> bool:
        return key in self._ui_state.get("dismissed_toc_notices", [])

    def _dismiss_toc_notice(self, key):
        if not key:
            return
        kept = [item for item in self._ui_state.get("dismissed_toc_notices", []) if item != key]
        self._ui_state["dismissed_toc_notices"] = (kept + [key])[-200:]
        self._show_status("這本書不再顯示這個提示")

    def _handled_title_rows(self) -> set:
        """目錄裡的標題，加上「自動合併標題」預覽合併掉的那幾行：找「像標題卻不在目錄」的行（可能漏掉、
        缺章報告的「沒被認成章節」、目錄上方的提示）時都不算，不然合併掉的網站編號「第40章」會被當成漏掉的章。"""
        return set(self.chapter_raw_map.values()) | set(self.absorbed_titles)

    def _toc_looks_sparse(self, known) -> bool:
        return len(known) <= 5 or len(self.raw_lines) > 400 * len(known)

    def _find_toc_hint(self):
        """（提示文字, 要加的內建組合, 要在「可能漏掉」看的寫法）；沒有要提示的回傳 (None, None, None)。"""
        known = self._handled_title_rows()
        kinds = Counter(record.get("kind") for record in self.chapter_records.values())
        # 目錄是空的或太稀（只認到零星幾個「第N章」，整本其實是另一種寫法）：看整本最多的常用寫法。
        # 平常的書每章幾十到一兩百行，不用整本掃（開檔時快取還沒算好，整本掃會卡）
        if self._toc_looks_sparse(known):
            counts = Counter(candidate["format"] for candidate in
                             scan_chapter_candidates(self.raw_lines, known, self.max_title_length)
                             if candidate["confidence"] == "高" and candidate["format"].startswith("preset:"))
            template_ids = {key for key, level, _blocks in TEMPLATES if level == 2}
            found = next(((fmt.split(":", 1)[1], count) for fmt, count in counts.most_common()
                          if fmt.split(":", 1)[1] in template_ids
                          and count >= max(3, 5 * kinds.get("chapter", 0))), None)
            if found is not None:
                return f"本文有 {found[1]} 行是「{TEMPLATE_LABELS[found[0]]}」這種寫法", found[0], None
        # 章都收到了再看卷：目錄一個卷都沒有，本文卻有「卷一 卷名」這種不帶「第」的卷，卷號連號
        if not kinds.get("volume"):
            count = missed_volumes(self.raw_lines, known)
            if count:
                return (f"本文有 {count} 行是「{TEMPLATE_LABELS['leading_unit_volume']}」這種寫法",
                        "leading_unit_volume", None)
        if self.chapter_raw_map:
            hint = self._toc_tail_hint()
            if hint[0] is None:
                hint = self._toc_middle_hint()
            return hint
        return None, None, None

    def _toc_middle_hint(self):
        """目錄中間缺的章是另一種寫法（core.collection.missed_middle_chapters）。"""
        chapters = sorted((row, self.chapter_records.get(item, {}).get("number"))
                          for item, row in self.chapter_raw_map.items()
                          if self.chapter_records.get(item, {}).get("kind") == "chapter")
        missed = missed_middle_chapters(self.raw_lines, chapters, self.max_title_length)
        if missed is None:
            return None, None, None
        after = missed["after"]
        name = f"第{int(after) if float(after).is_integer() else after}章"
        return (f"目錄在{name}之後少的 {missed['count']} 章是「{TEMPLATE_LABELS[missed['key']]}」這種寫法",
                missed["key"], None)

    def _toc_tail_hint(self):
        """最後一個目錄項目之後漏掉的章節（core.collection.missed_tail_chapters）。"""
        last_row = max(self.chapter_raw_map.values())
        chapters = sorted((row, self.chapter_records.get(item, {}).get("number"))
                          for item, row in self.chapter_raw_map.items()
                          if self.chapter_records.get(item, {}).get("kind") == "chapter")
        missed = missed_tail_chapters(self.raw_lines, chapters, last_row, self.max_title_length)
        if missed is None:
            return None, None, None
        last_number = chapters[-1][1]
        name = (f"第{int(last_number) if float(last_number).is_integer() else last_number}章"
                if isinstance(last_number, (int, float)) else "最後一章")
        if missed["kind"] == "template":
            return (f"目錄到{name}為止，後面有 {missed['count']} 行是「{TEMPLATE_LABELS[missed['key']]}」這種寫法",
                    missed["key"], None)
        return f"目錄到{name}為止，後面還有 {missed['count']} 行像章節標題", None, missed["format"]

    def _has_template_rule(self, template_id: str) -> bool:
        level, blocks = template(template_id)
        pattern = block_rule(blocks, level)["pattern"]
        return any(rule.get("pattern") == pattern and rule.get("enabled", True) for rule in self.user_chapter_rules)

    @action
    def _accept_toc_hint(self):
        if self._toc_hint_format:
            self.show_missed_titles(self._toc_hint_format)
            return
        if not self._toc_hint_template:
            return
        template_id = self._toc_hint_template
        level, blocks = template(template_id)
        rule = block_rule(blocks, level)
        # 同一個組合已經在清單裡但沒勾（使用者關掉過）：打開它，不然按了什麼都沒變、提示又跳回來
        rules = [dict(existing, enabled=True) if existing.get("pattern") == rule["pattern"] else existing
                 for existing in self.user_chapter_rules]
        if all(existing.get("pattern") != rule["pattern"] for existing in rules):
            rules.append(rule)
        if rules != self.user_chapter_rules:
            self.user_chapter_rules = save_user_chapter_rules(rules) or rules      # 存不進去：只在這次有效
        # 辨識的設定變了：排版時記下的自動標題照新的設定重新辨識（作品名稱照舊）
        self.auto_titles = {row: record for row, record in self.auto_titles.items() if record.get("kind") == "work"}
        before = len(self.chapter_raw_map)
        self.toc_hint.hide()
        self.rescan_toc()
        if len(self.chapter_raw_map) > before:
            self._show_status(f"已加入寫法「{rule['name']}」，目錄共 {len(self.chapter_raw_map):,} 項")
            return
        # 組合加了目錄還是沒變（那幾行被 [::X]、標題結尾或長度限制擋掉）：直接給使用者看是哪幾行
        self._show_status(f"已加入寫法「{rule['name']}」，目錄沒有增加；未加入的行列在章節問題的「可能漏掉」")
        self.show_missed_titles(f"preset:{template_id}")

    def _style_virtual_volumes(self):
        """推定卷用斜體＋「非原文色」（跟顯示中的章節標記同色）：本文裡沒有這個卷標題，
        是推算出來的（藍筆＝程式加上去的，見 DESIGN.md）。"""
        tokens = self.tokens
        tooltip = i18n.T("推算的卷（預覽），本文沒有這個標題；按「套用到本文」寫入")
        for item in list(self.virtual_volume_items) + list(self.split_volume_items):
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.pencil))
            item.setToolTip(0, tooltip)
        merged_tip = i18n.T("接上下一行的章名（預覽）；按「套用到本文」寫入")
        for item in self.absorbed_title_items:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.pencil))
            item.setToolTip(0, i18n.T("併入後面重複的標題（預覽）；按「套用到本文」寫入"))
        for item in self.merged_title_items:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.pencil))
            item.setToolTip(0, merged_tip)
        # 部／卷／章三層：底下沒有章的「第N部」是分隔列，直接收章的部字也一樣（換主題時也走這裡重畫）
        for item in self.part_separator_items | self.part_volume_items:
            item.setForeground(0, QColor(tokens.sub))
            item.setData(0, TocTree.PART_ROLE, True)
        for item in self.part_separator_items:
            item.setToolTip(0, i18n.T("點左邊的箭頭摺起或展開這一部的卷"))

    def _apply_merge_preview(self):
        """本文上的合併預覽：章名用非原文色畫在標題後面，原本的章名行（和中間的空行）先藏起來。"""
        appended, hidden = {}, set()
        for row, (subtitle_row, subtitle) in self.merged_titles.items():
            appended[row] = subtitle
            hidden.update(range(row + 1, subtitle_row + 1))
        self.editor.set_title_preview(appended, hidden)

    def _refresh_title_formats(self):
        """重畫標題粗體與標記樣式；正文行數變過就先重建目錄（重建時會順便重畫）。

        粗體與隱藏標記都是照「目錄記的行號」畫的。使用者打字多了幾行之後
        直接重畫，粗體會落在錯的行——實測在開頭多打兩行再縮放字級，粗體跑到
        新打的第一行和一行正文上，真正的章節標題反而變細；隱藏的 [::] 也會
        因此露出來。還沒有本文時沒有標題可畫，也不重建：空目錄寫的是「開啟檔案後顯示章節」。"""
        if self._on_page():
            return
        if self._toc_text_version != self._text_version:
            self._sync_raw_lines()
            self._rebuild_toc()
        else:
            self._apply_title_formats()

    @timed
    def _apply_title_formats(self):
        """把章節標題那幾行加粗放大，本文區塊才看得出層次。

        純粹是顯示用的字元格式，不動到任何一個字：復原快照比對的是文字與
        章節狀態，格式改變不會多存一步歷史。知道哪幾行畫成什麼時（_title_looks）只改不一樣的；
        打過字、換過配色或字級就先把整份格式清乾淨再重畫，否則使用者把標題改成內文後，那行還會繼續粗體。
        """
        document = self.editor.document()
        tokens = self.tokens
        title_format = QTextCharFormat()
        title_format.setFontWeight(BODY_STRONG)
        title_format.setForeground(QColor(tokens.ink))
        # 樣式表用 px 指定字級，這時 pointSizeF() 是 -1；要照字型實際用的單位放大。
        base_font = self.editor.font()
        if base_font.pixelSize() > 0:
            title_format.setProperty(QTextFormat.Property.FontPixelSize, round(base_font.pixelSize() * TITLE_SCALE))
        else:
            title_format.setFontPointSize(base_font.pointSizeF() * TITLE_SCALE)

        plain_format = QTextCharFormat()
        cursor = QTextCursor(document)
        # 用 try/finally：套格式中途若出錯，旗標留在 True 的話之後打字都不會
        # 再建立復原快照，而且完全沒有跡象。
        previous_flag = self._applying_formats
        self._applying_formats = True
        volumes = self._volume_title_rows()
        volume_format = self._volume_title_format(title_format, base_font)
        titles = set(self.chapter_raw_map.values())
        marked = {row for row, line in enumerate(self.raw_lines) if "[::" in line}      # 通常只有幾十行
        wanted = {row: (row in titles, row in volumes, row in self.absorbed_titles, row in marked)
                  for row in titles | marked | set(self.absorbed_titles)}
        look = (tokens.name, base_font.pixelSize(), base_font.pointSizeF(), self._show_title_markers)
        version, drawn_look, drawn = self._title_looks
        self._title_looks = (None, None, {})        # 中途出錯的話，下次整份重畫
        if version != self._text_version or (drawn and drawn_look != look):
            drawn = None
        stale = [] if drawn is None else [row for row, kind in drawn.items() if wanted.get(row) != kind]
        fresh = wanted if drawn is None else {row for row, kind in wanted.items() if drawn.get(row) != kind}
        cursor.beginEditBlock()
        try:
            if drawn is None:
                cursor.select(QTextCursor.SelectionType.Document)
                cursor.setCharFormat(plain_format)
            for row in stale:
                if _select_line(cursor, row):
                    cursor.setCharFormat(plain_format)
            for raw_index in sorted(titles & fresh if drawn is not None else titles):
                block = document.findBlockByNumber(raw_index)
                if not _select_line(cursor, raw_index):
                    continue
                cursor.setCharFormat(volume_format if raw_index in volumes else title_format)
                # 標題的下一行通常是空行，空行沒有文字、格式是跟著前一行繼承的：
                # 不把它壓回一般字重，使用者在標題底下打字會打出一整行粗體。
                following = block.next()
                if following.isValid():
                    cursor.setPosition(following.position())
                    cursor.setBlockCharFormat(plain_format)
            self._strike_absorbed_titles(cursor, [row for row in self.absorbed_titles if row in fresh])
            self._hide_title_markers(cursor, [row for row in sorted(marked) if row in fresh])
        finally:
            cursor.endEditBlock()
            self._applying_formats = previous_flag
        self._title_looks = self._text_version, look, wanted

    def _volume_title_rows(self) -> set:
        """只有卷、部標題的行；卷和章寫在同一行的算章。"""
        kinds: dict = {}
        for item, row in self.chapter_raw_map.items():
            kinds.setdefault(row, set()).add(self.chapter_records.get(item, {}).get("kind"))
        return {row for row, found in kinds.items() if found == {"volume"}}

    def _volume_title_format(self, title_format, base_font) -> QTextCharFormat:
        """本文裡的卷、部標題：比章名小、顏色淡一階。"""
        volume_format = QTextCharFormat(title_format)
        volume_format.setForeground(QColor(self.tokens.sub))
        if base_font.pixelSize() > 0:
            volume_format.setProperty(QTextFormat.Property.FontPixelSize, round(base_font.pixelSize() * VOLUME_SCALE))
        else:
            volume_format.setFontPointSize(base_font.pointSizeF() * VOLUME_SCALE)
        return volume_format

    def _strike_absorbed_titles(self, cursor: QTextCursor, rows: list):
        """自動合併標題（重複標題）的預覽：會被刪掉的那一行畫刪除線、用非原文色（本文不改）。"""
        if not rows:
            return
        strike = QTextCharFormat()
        strike.setFontStrikeOut(True)
        strike.setForeground(QColor(self.tokens.pencil))
        for row in rows:
            if _select_line(cursor, row):
                cursor.mergeCharFormat(strike)

    def _on_markers_toggled(self, shown: bool):
        """切換只影響顯示，一個字都不會動到。"""
        self._show_title_markers = shown and not self._reading
        self._refresh_title_formats()
        self._show_status("已顯示章節標記（章節標記定義見說明）" if shown else "已隱藏章節標記")

    def restore_defaults(self, parent=None):
        """說明視窗的「還原預設」：刪掉設定檔（組合規則、介面狀態、視窗大小），重新開啟程式；
        開著的檔案一起帶過去。一項一項改回預設很容易漏，重開最保險。"""
        parent = parent or self
        if not dialogs.ask(parent, "還原預設", "所有設定回到預設值，並重新開啟程式",
                           "包括辨識章節的寫法、排版設定、篩選與顯示、視窗大小，無法復原。"
                           "目前的檔案會重新開啟；有修改沒有匯出時會先詢問。",
                           buttons=[("restore", "還原並重新開啟")], safe=True):
            return
        if not self._confirm_discard_changes(RESTORE, parent):
            return
        for path in (RULES_FILE, UI_STATE_FILE, WINDOW_FILE):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                app_log.log.warning("還原預設：刪不掉 %s", path, exc_info=True)
        if getattr(sys, "frozen", False):
            program, arguments = sys.executable, []
        else:
            program, arguments = sys.executable, ["-m", "ui_qt"]
        # 剛匯出成別的檔名的話，重新開的是那一份，不是改之前的原檔
        current = self.export_records.full_path(self._text_version, self.editor.toPlainText) or self.input_file
        if current:
            arguments.append(current)
        started, _pid = QProcess.startDetached(program, arguments, os.getcwd())
        if not started:
            # 視窗留著讓使用者存檔：關閉時照樣問要不要匯出，但不把舊設定寫回去
            self._settings_reset = True
            app_log.log.warning("還原預設：無法重新開啟 %s %s", program, arguments)
            if dialogs.ask(parent, "還原預設", "設定已還原，程式沒有重新開啟", "請關閉程式後重新開啟。",
                           buttons=[("quit", "關閉程式")], cancel="稍後"):
                if parent is not self:
                    parent.reject()
                self.close()
            return
        # 關閉時不再把目前的設定寫回去（剛刪掉的檔案會又出現）
        self._restarting = True
        if parent is not self:
            parent.reject()
        self.close()

    def open_help(self):
        """「更多」的說明（F1）：快捷鍵、標記與顏色、設定檔。"""
        dialog = HelpDialog(MARKER_GUIDE, APP_DATA_DIR, self, on_restore=self.restore_defaults, open_logs=self.open_log_folder)
        dialogs.run(dialog)
        dialog.deleteLater()

    def _hide_title_markers(self, cursor: QTextCursor, rows: list):
        """行尾的 [::]／[::X]／[::W]／[::T] 標記只給程式辨識用，閱讀時是雜訊：
        預設縮成 1px 並設成透明，畫面上等於看不到，但字還在文字裡——存檔、
        復原、章節辨識都照舊。

        打開「章節標記」之後改成用藍筆畫出來，一眼就看得出
        「這是工具加的，不是作者寫的」。rows：有標記的是哪幾行。"""
        hidden = QTextCharFormat()
        if self._show_title_markers:
            tokens = self.tokens
            hidden.setForeground(QColor(tokens.pencil))
        else:
            hidden.setForeground(QColor(0, 0, 0, 0))
            hidden.setProperty(QTextFormat.Property.FontPixelSize, 1)
        document = self.editor.document()
        for row in rows:
            block = document.findBlockByNumber(row)
            if not block.isValid():
                continue
            match = _MARKER_REGEX.match(block.text())
            if not match.hasMatch():
                continue
            cursor.setPosition(block.position() + match.capturedStart())
            cursor.setPosition(block.position() + match.capturedEnd(), QTextCursor.MoveMode.KeepAnchor)
            # 顯示時用 merge：保留該行原本的字級與字重，標記才會跟著標題
            # 一起放大，不會變成擠在標題旁邊的一小截。
            if self._show_title_markers:
                cursor.mergeCharFormat(hidden)
            else:
                cursor.setCharFormat(hidden)

    def _apply_toc_label_mode(self):
        labels = self.toc_compact_labels if self.toc_compact_mode else self.toc_full_labels
        for item, label in labels.items():
            item.setText(0, label)

    def _on_toc_compact_chosen(self, on: bool):
        """目錄「顯示」選單：只顯示章號／顯示完整標題。"""
        self.toc_compact_mode = on
        self._apply_toc_label_mode()
        self._show_status("目錄只顯示章號" if on else "目錄顯示完整標題")

    # ------------------------------------------------------------------
    # 缺章檢查
    # ------------------------------------------------------------------

    def _find_collection_missing_from_toc(self) -> list:
        """缺章、重複、放錯位置：單本與合集共用已確認章節資料，作品間不互相延續編號。只看目錄，所以目錄沒重建、
        檢查方式沒換就用上一次的（檔名、目錄上方的提示、檢查結果都要用，每次重建目錄只算一次）。"""
        key = (self._toc_serial, self.chapter_panel.missing_mode())
        if self._missing_cache[0] != key:
            self._missing_cache = (key, self._collect_missing(key[1]))
        return self._missing_cache[1]

    def _collect_missing(self, mode: str) -> list:
        groups = group_formal_chapters(
            self.chapter_records, lambda node: node.parent(),
            lambda node: self.toc_full_labels.get(node, node.text(0)))
        results, previous = [], {}
        for group in groups:
            report = chapter_gap_report(group["numbers"], group["label"], mode, previous.get(group["work"]),
                                        group["titles"])
            report["nodes"] = sorted(
                ((self.chapter_raw_map.get(node, 0), int(self.chapter_records[node]["number"]), node)
                 for node in group["nodes"]), key=lambda entry: entry[0])
            report["anomaly_rows"] = [(self.chapter_raw_map.get(group["nodes"][index], 0), number, kind, guess)
                                      for index, number, kind, guess in report["anomalies"]]
            report["misplaced_moves"] = self._misplaced_moves(group, report["misplaced"])
            report["group"] = group
            # 章底下另外分的節、自訂的特殊標題（續章1、續章2…）各自一組編號：說缺哪一章時要分得出來
            suffix = _OWN_NUMBERS.search(group["label"])
            report["unit"] = "章" if suffix is None else "節" if suffix[1] == "節" else f"章{suffix[0]}"
            results.append(report)
            previous[group["work"]] = report["last"]
        return results

    def _misplaced_moves(self, group, misplaced) -> list:
        """放錯位置的章：每一章在哪裡、該放到哪一章的前面或後面（章節問題清單、core/chapter_fixes.py 用）。"""
        if not misplaced:
            return []
        title_rows = sorted(set(self.chapter_raw_map.values()))

        def chapter_end(row):
            later = title_rows[bisect.bisect_right(title_rows, row):]
            return later[0] if later else len(self.raw_lines)

        nodes, numbers = group["nodes"], group["numbers"]
        moves = []
        for index, number, where, target in misplaced:
            start = self.chapter_raw_map.get(nodes[index])
            target_row = self.chapter_raw_map.get(nodes[target])
            if start is None or target_row is None:
                continue
            now = f"第 {numbers[index - 1]} 章後面" if index else "最前面"
            if where == "after":
                destination, to = chapter_end(target_row), f"第 {numbers[target]} 章後面"
            else:
                destination, to = target_row, f"第 {numbers[target]} 章前面"
            moves.append({"title": self.toc_full_labels.get(nodes[index], nodes[index].text(0)),
                          "number": number, "row": start, "start": start, "end": chapter_end(start),
                          "where": where, "target": target_row, "destination": destination, "now": now, "to": to})
        return moves

    def _gap_reports_from_structure(self, result) -> list:
        """直接用 core 的結構結果算缺章、重複、放錯位置，不需要先把目錄畫出來。"""
        tree = result.tree
        groups = group_formal_chapters(
            result.chapter_records, lambda node: tree.parent(node) or None,
            lambda node: tree.item(node, "text"))
        mode = self.chapter_panel.missing_mode()
        results, previous = [], {}
        for group in groups:
            report = chapter_gap_report(group["numbers"], group["label"], mode, previous.get(group["work"]),
                                        group["titles"])
            results.append(report)
            previous[group["work"]] = report["last"]
        return results

    def _on_missing_mode_changed(self):
        """章號檢查方式換了：檢查結果、目錄的缺章列重算，匯出檔名的缺章也跟著換。"""
        self._refresh_gap_rows()
        self._checks_follow_toc()
        self._export_name_timer.start()

    def _on_toc_folded(self, item, expanded: bool):
        if item in self.part_separator_items:
            for member in toc_ops.part_members(self.tree, item):
                member.setHidden(not expanded)
        self._toc_fold_timer.start()
        self._place_timer.start()        # 目前這一章收起來了：改標在看得到的那一卷

    def _reveal_folded_part(self, current, _previous):
        """跳到摺起來的部裡面的章（檢查結果、游標所在章…）：先把那一部展開，不能停在看不見的地方。"""
        if current is None or self._restoring_tree:
            return
        while current.parent() is not None:
            current = current.parent()
        if current.isHidden():
            part = toc_ops.part_of(self.tree, current, self.part_separator_items)
            if part is not None:
                part.setExpanded(True)

    def _toc_fully_expanded(self) -> bool:
        """有子項目的節點（卷）都展開著：沒有卷的目錄算展開（按了也沒東西可摺）。"""
        if any(not item.isExpanded() for item in self.part_separator_items):
            return False
        stack = [self.tree.topLevelItem(index) for index in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.childCount():
                if not item.isExpanded():
                    return False
                stack.extend(item.child(index) for index in range(item.childCount()))
        return True

    def _toggle_toc_folding(self):
        if self._toc_fully_expanded():
            self.tree.collapseAll()
        else:
            self.tree.expandAll()
        # 部一律展開：全部摺疊是摺到卷，部也摺起來就只剩幾條分隔列。expandAll／collapseAll 不送
        # 展開訊號，藏起來的卷要自己顯示回來
        for item in self.part_separator_items:
            item.setExpanded(True)
            for member in toc_ops.part_members(self.tree, item):
                member.setHidden(False)
        self._update_toc_fold_button()

    def _update_toc_fold_button(self):
        expanded = self._toc_fully_expanded()
        self.toc_fold_button.set_icon_name("fold-vertical" if expanded else "unfold-vertical")
        self.toc_fold_button.setToolTip("全部摺疊" if expanded else "全部展開")

    # ------------------------------------------------------------------
    # 格式選項／一鍵排版
    # ------------------------------------------------------------------

    @action
    def one_click_format(self):
        """一鍵排版：照排版設定目前的樣子排整份（那裡就是一鍵排版的設定，改了自動記住；
        第一次用是內建的常用組合，見 options_panel.default_options）。章節問題「選項」的預覽開關
        （自動合併標題、自動補齊卷號與卷名）開著時，目錄上看到的預覽先寫進本文，跟排版算同一步。

        直接做、附「復原」；本文還有缺章、重複、放錯位置的章，或高信心的非正文內容時，寫在做完的提示裡。"""
        if not self.editor.toPlainText().strip():
            return
        options = self.options_panel.current_options(self.structure_mode)
        applies_preview = self._merge_titles or self._infer_volumes
        if not describe_options(options) and not applies_preview:
            self._hint_no_options()
            return
        self._sync_raw_lines()
        ads = self._high_confidence_ads()
        # 選項的預覽先寫進本文，跟排版算同一步
        before = self.raw_lines
        preview = self._toc_preview_lines() if applies_preview else None
        message = "已套用一鍵排版"
        if preview is not None:
            remember_line_rows(before, preview[0], preview[2])
            self._set_editor_text("\n".join(preview[0]), "diff")
            # the replacement restarts the typing timer: stopped here, the sync below would save the
            # preview as a step of its own (typed text was already saved by _set_editor_text)
            self._typing_checkpoint_timer.stop()
            self._sync_raw_lines()
            self._ensure_toc_current()
            message = "已套用一鍵排版（" + "、".join(preview[1]) + "）"
        self._apply_format_options(options, message, ads=ads, preview=(before, preview[2]) if preview is not None else None)

    def _hint_no_options(self):
        self._hint("排版設定沒有開啟任何項目", action=("排版設定", lambda: self._open_next_panel("options")))

    def _save_one_click_settings(self):
        """排版設定改了任何一項：記下來（關程式前也會再存一次，見 _collect_ui_state）。"""
        self._ui_state["one_click_format"] = self.options_panel.options_state()
        if self._undo_reset is not None:         # 還原之後又改過：「復原」會蓋掉剛改的
            self._undo_reset = None
            self.body_notices.drop(DONE)

    def _on_options_reset(self, before: dict):
        """「還原排版設定」：設定不在本文的復原步驟裡，提示列的「復原」、緊接著按 Ctrl+Z 都換回 before。"""
        def undo():
            self._undo_reset = None
            self.body_notices.drop(DONE)
            self.options_panel.restore_options_state(before)
            self._save_one_click_settings()
            self._show_status("已復原排版設定")
        self._notify_done("已還原排版設定", undo=False, action=("復原", undo))
        self._undo_reset = undo

    def _format_remarks(self, result, ads: int) -> tuple:
        """排版之後還要使用者確認的：（接在提示後面的字, 「查看」打開哪一張清單）；沒有是 ("", None)。
        result 是排版那一次的辨識結果，直接拿來算缺章，不另外再建一次結構（大檔每次要好幾秒）。"""
        reports = self._gap_reports_from_structure(result)
        gaps = [pair for report in reports for pair in report["missing_ranges"]]
        remarks = []
        if gaps:
            one_series = sum(bool(report["missing_ranges"]) for report in reports) == 1
            if one_series and len(gaps) <= _GAPS_SPELLED:
                remarks.append("缺第 " + "、".join(str(a) if a == b else f"{a}–{b}" for a, b in gaps) + " 章")
            else:
                remarks.append(f"缺 {sum(b - a + 1 for a, b in gaps):,} 章")
        for key, what in (("duplicates", "重複"), ("misplaced", "放錯位置")):
            count = sum(len(report.get(key) or ()) for report in reports)
            if count:
                remarks.append(f"{count:,} 章{what}")
        panel = "chapter" if remarks else "ad" if ads else None
        if ads:                      # 不寫幾筆：這是排版之前數的，排版後標籤上的可能不一樣
            remarks.append("高信心非正文內容")
        return ("；待確認：" + "、".join(remarks) if remarks else ""), panel

    def _high_confidence_ads(self) -> int:
        """現在這一版本文有幾筆高信心的非正文內容；還沒檢查好就不算（大檔要好幾秒，標籤上的筆數馬上會有）。"""
        result = self.checks.result(checks.AD)
        return result.count if result is not None else 0

    @timed
    def _apply_format_options(self, options: FormatOptions, message: str, *, ads: int = 0, preview: tuple | None = None):
        """一鍵排版。preview：預覽的內容剛寫進本文，還沒存成一步（寫進去之前的每一行, 現在的每一行原本是其中的第幾行）。"""
        self.format_options = options
        ctx = self._build_context()
        result = build_document_structure(ctx, apply_format=True, write_text=True)
        remarks, panel = self._format_remarks(result, ads)
        more = ("查看", lambda: self._open_next_panel(panel)) if panel else None

        generated = "\n".join(result.processed_render_lines)
        if preview is None and generated == "\n".join(self.raw_lines):       # 沒有改到字：不多存一步，也不算修改
            self._notify_done("本文已符合排版設定" + remarks, undo=False, action=more)
            return
        auto_titles = {
            result.chapter_index_map[node] - 1: dict(record)
            for node, record in result.chapter_records.items()
        }
        for attribute in ("force_lv1_chapters", "force_lv2_chapters"):
            old = getattr(self, attribute)
            setattr(self, attribute, {
                result.chapter_index_map[node] - 1
                for node, row in result.chapter_raw_map.items() if row in old
            })
        self.auto_titles = auto_titles
        moved_titles = {row: result.chapter_index_map[node] - 1 for node, row in result.chapter_raw_map.items()}
        self._push_line_map(_chapter_line_mapper(moved_titles))
        self._remap_scopes(moved_titles)
        old_lines = self.raw_lines
        self.raw_lines = generated.split("\n")
        # 復原、重做不用比對：整份的縮排、標點都變了，比也比不出誰是誰
        before, rows = preview or (old_lines, range(len(old_lines)))
        remember_line_rows(before, self.raw_lines, [rows[row] if row >= 0 else -1 for row in result.render_rows])

        self._set_editor_text(generated, _format_line_mapper(old_lines, self.raw_lines, moved_titles))
        self._mark_synced(generated)
        # 排版後的行號跟排版前完全不同：不能直接拿排版結果畫目錄（那份結果
        # 的原始行號指的是排版「前」的文字，標題粗體會落在錯的行），要用
        # 新文字重新辨識一次。
        self._rebuild_toc()
        self._checkpoint_document()
        self._notify_done(message + remarks, more=more)

    @action
    def format_selected_chapters(self):
        """只對目錄選取的章節套用目前的格式選項。

        每一段自己跑一次 build_document_structure，再把結果接回原文；段落
        邊界一律切在章節標題上，所以不會排版到沒選的章。行號對照用每個
        章節標題「從哪一行搬到哪一行」精確算出來，不靠 difflib 猜，
        強制層級與自動標題記錄才不會跑掉（跟剪下／貼上同一套作法）。"""
        if not self.raw_lines:
            return
        self._sync_raw_lines()
        self._ensure_toc_current()
        spans = self._selected_section_spans()
        if not spans:
            self._hint("沒有選取章節：先在目錄選取要排版的章節")
            return
        options = self.options_panel.current_options(self.structure_mode)
        items = describe_options(options)
        if not items:
            self._hint_no_options()
            return
        chapter_count = self._selected_chapter_count()
        self.format_options = options
        new_lines, moved_titles, rows = self._format_spans(spans, options)
        generated = "\n".join(new_lines)
        self._push_line_map(_chapter_line_mapper(moved_titles))
        self._remap_chapter_state(moved_titles)
        old_lines = self.raw_lines
        self.raw_lines = list(new_lines)
        remember_line_rows(old_lines, self.raw_lines, rows)
        self._set_editor_text(generated, _format_line_mapper(old_lines, self.raw_lines, moved_titles))
        self._mark_synced(generated)
        self._rebuild_toc()
        self._checkpoint_document()
        what = "、".join(items[:3]) + (f"等 {len(items)} 項" if len(items) > 3 else "")
        self._notify_done(f"已套用格式到 {chapter_count:,} 章：{what}")

    def _format_spans(self, spans, options):
        """逐段排版並接回原文，回傳（新的整份行, 章節標題的新舊行號對照, 新的每一行原本是第幾行）。"""
        new_lines: list = []
        moved_titles: dict = {}
        rows: list = []
        cursor_row = 0
        # 先算好一次：它是每次呼叫都重建的集合，放進迴圈裡等於每一行都掃一遍全部章節。
        title_rows = self._title_rows
        for start, end in spans:
            # 沒選到的部分原樣搬過去，順便記下這段裡的章節標題位移。
            for old_row in range(cursor_row, start):
                if old_row in title_rows:
                    moved_titles[old_row] = len(new_lines) + (old_row - cursor_row)
            new_lines.extend(self.raw_lines[cursor_row:start])
            rows.extend(range(cursor_row, start))

            segment_start = len(new_lines)
            result = build_document_structure(
                self._segment_context(start, end, options), apply_format=True, write_text=True)
            new_lines.extend(result.processed_render_lines)
            rows.extend(start + row for row in result.render_rows)
            for node, local_old in result.chapter_raw_map.items():
                moved_titles[start + local_old] = segment_start + result.chapter_index_map[node] - 1
            cursor_row = end

        for old_row in range(cursor_row, len(self.raw_lines)):
            if old_row in title_rows:
                moved_titles[old_row] = len(new_lines) + (old_row - cursor_row)
        new_lines.extend(self.raw_lines[cursor_row:])
        rows.extend(range(cursor_row, len(self.raw_lines)))
        return new_lines, moved_titles, rows

    def _segment_context(self, start: int, end: int, options) -> BuildContext:
        """把整份文件的章節狀態裁成這一段的區域座標。"""
        def shift(rows):
            return {row - start for row in rows if start <= row < end}

        return BuildContext(
            raw_lines=self.raw_lines[start:end],
            options=options,
            user_chapter_rules=self.user_chapter_rules,
            auto_titles={row - start: record for row, record in self.auto_titles.items()
                         if start <= row < end},
            force_lv1_chapters=shift(self.force_lv1_chapters),
            force_lv2_chapters=shift(self.force_lv2_chapters),
            invalid_tail_regex=self._title_check(),
            infer_volumes=self._infer_volumes,
            disabled_words=self.disabled_words,
            special_levels=self.special_levels,
        )

    @property
    def _title_rows(self) -> set:
        """目前所有章節標題所在的行（0 起算）。"""
        return {row - 1 for row in self.chapter_index_map.values()}

    def _remap_chapter_state(self, moved_titles: dict):
        """排版後行號全變了，把以行號為鍵的章節狀態搬到新行號。"""
        for attribute in ("force_lv1_chapters", "force_lv2_chapters"):
            old = getattr(self, attribute)
            setattr(self, attribute, {moved_titles[row] for row in old if row in moved_titles})
        self.auto_titles = {moved_titles[row]: record
                            for row, record in self.auto_titles.items() if row in moved_titles}
        self._remap_scopes(moved_titles)

    # ------------------------------------------------------------------
    # 尋找／取代
    # ------------------------------------------------------------------

    # 尋找列算出來的是 Python 字元位置，游標吃的是 Qt（UTF-16）位置：
    # 本文只要出現過一個 emoji 或擴充漢字，後面每個位置就會差一格，取代會
    # 改到前一個字。所有進出游標的位置都經過這裡換算。

    def _find_cursor(self):
        cursor = self.editor.textCursor()
        positions = self._positions()
        return positions.to_python(cursor.selectionStart()), positions.to_python(cursor.selectionEnd())

    def _find_chapter_at(self, start: int) -> str:
        """第 start 個字在哪一章（完整的標題）。"""
        return self._chapter_title_at(self.editor.document().findBlock(self._positions().to_qt(start)).blockNumber())

    def _find_on_select(self, start: int, end: int):
        positions = self._positions()
        cursor = self.editor.textCursor()
        cursor.setPosition(positions.to_qt(start))
        cursor.setPosition(positions.to_qt(end), QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.editor.ensureCursorVisible()

    def _find_on_replace_one(self, start: int, end: int, new_text: str):
        positions = self._positions()
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(positions.to_qt(start))
        cursor.setPosition(positions.to_qt(end), QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(new_text)
        cursor.endEditBlock()

    @action
    def _find_on_replace_all_text(self, new_content: str, count: int, rows=None):
        """全部取代直接換掉整份文字：結果清單有筆數上限，逐筆套用會變成「只取代前面幾筆」。
        rows：新的每一行原本是第幾行，尋找列算得出來就給，不用比對。"""
        self._sync_raw_lines()
        if rows is not None:
            remember_line_rows(self.raw_lines, new_content.split("\n"), rows)
        self._set_editor_text(new_content, "diff")
        self._sync_raw_lines()
        self._rebuild_toc()
        self._checkpoint_document()
        self._notify_done(f"已取代 {count:,} 處")

    def _find_on_matches_changed(self, spans: list[tuple[int, int]], current_index: int):
        if not spans:
            # nothing to convert: don't build the whole-document position map (it happens on every keystroke
            # while the find panel is open)
            self.editor.setExtraSelections([])
            return
        tokens = self.tokens
        document = self.editor.document()
        positions = self._positions()
        # 命中太多時只畫目前這一筆：每一筆都是一個 ExtraSelection，上萬筆
        # 會讓每次重繪都很慢。
        if len(spans) > MAX_HIGHLIGHT_SPANS:
            spans = [spans[current_index]] if 0 <= current_index < len(spans) else []
            current_index = 0
        selections = []
        for index, (start, end) in enumerate(spans):
            selection = QTextEdit.ExtraSelection()
            cursor = QTextCursor(document)
            cursor.setPosition(positions.to_qt(start))
            cursor.setPosition(positions.to_qt(end), QTextCursor.MoveMode.KeepAnchor)
            selection.cursor = cursor
            char_format = selection.format
            char_format.setBackground(QColor(
                tokens.find_now if index == current_index else tokens.find))
            char_format.setForeground(QColor(tokens.ink))
            selection.format = char_format
            selections.append(selection)
        self.editor.setExtraSelections(selections)

    # ------------------------------------------------------------------
    # 本文與行號：工作版本（raw_lines）、整份替換後的行號換算
    # ------------------------------------------------------------------

    def _sync_raw_lines(self):
        """把編輯器目前的內容設為新的工作版本（raw_lines）。

        同一個版本只做一次：比對整份文字並不便宜，而點目錄、右鍵操作可能
        連續呼叫好幾次。"""
        if self._synced_text_version == self._text_version:
            return
        if self._typing_checkpoint_timer.isActive() and not self._restoring_history:
            # 剛打的字還沒被計時器存成一步，就要開始做別的操作（排版、設層級…）：
            # 先把打字存成獨立的一步，復原時才不會連打的字一起退掉。
            # _checkpoint_document 會停掉計時器並同步，不會再回到這裡。
            self._checkpoint_document()
            return
        if self._adopt_placed():
            return
        # 留著這份字串：快照要用同一份，不必再把整份文字複製一次。
        text = self.editor.toPlainText()
        self._adopt_lines(text.split("\n"))
        self._mark_synced(text)

    def _mark_synced(self, text: str | None):
        """記下「raw_lines 對應的是哪一版文字」，以及那份文字本身。

        text 傳 None 代表「已經同步，但手上沒有現成的字串」，之後要用的時候
        再跟編輯器要一次——不能把舊的字串留著，快照會存到錯的內容。"""
        self._synced_text = text
        self._synced_text_version = self._text_version
        self._placed = None

    def _adopt_placed(self, *, remap_state: bool = True) -> bool:
        """本文剛就地改好（_patch_text）：文字、每一行、新舊比對都是現成的，不用再拿一次整份本文。
        那之後又變過、或改之前的不是現在的 raw_lines 就回傳 False。"""
        placed, self._placed = self._placed, None
        if placed is None or placed[0] != self._text_version or placed[3] is not self.raw_lines:
            return False
        _version, text, lines, _old, opcodes = placed
        self._adopt_lines(lines, remap_state=remap_state, opcodes=opcodes)
        self._mark_synced(text)
        return True

    @timed
    def _adopt_lines(self, new_lines: list, *, remap_state: bool = True, opcodes: list | None = None):
        """換成新的 raw_lines，並把所有「以行號為 key」的章節狀態搬到新行號。

        忽略／強制層級集合、自動標題快取，全都是記「第幾行」。正文只要多一行
        或少一行（手動編輯、刪廣告、插入標題、合併章節…），舊行號就會指到
        別的行：本來是正文的行被當成標題、真正的標題反而消失，而且重新掃描
        也救不回來，因為重掃用的還是這些過期行號。所以每次接手新內容都先
        比對新舊兩版，把行號搬過去。

        remap_state=False 只記錄行號位移（重畫目錄時對回原本的選取用），不動
        任何章節狀態：復原／重做時這些狀態會直接用快照整組覆蓋。opcodes：已經比對好的話就給。
        """
        old_lines = self.raw_lines
        self.raw_lines = new_lines
        self._synced_text = None
        self._synced_text_version = self._text_version
        if new_lines == old_lines:
            return
        if opcodes is None:
            opcodes = _line_opcodes(old_lines, new_lines)
        mapping = followed_rows(opcodes, old_lines, new_lines, set().union(
            self.auto_titles, self.force_lv1_chapters, self.force_lv2_chapters, *self._scoped.values()))
        self._push_line_map(_diff_line_mapper(opcodes))
        self._remap_scopes(mapping)
        if not remap_state:
            return
        for attribute in ("force_lv1_chapters", "force_lv2_chapters"):
            setattr(self, attribute, {mapping[i] for i in getattr(self, attribute) if i in mapping})
        self.auto_titles = {mapping[i]: value for i, value in self.auto_titles.items()
                            if i in mapping and old_lines[i] == new_lines[mapping[i]]}

    def _map_tree_line(self, index: int) -> int:
        """目錄節點記的行號（chapter_raw_map 的值）換算到目前的正文；只給這些行號用。"""
        for map_line in self._pending_line_maps:
            index = map_line(index)
        return index

    def _push_line_map(self, map_line):
        """記下一次行號位移。一直打字、沒重建目錄時會一直累積：超過一定數量就先把目錄節點的
        行號算好、折成一張表，跳章時才不用一次跑幾千個換算。"""
        self._pending_line_maps.append(map_line)
        if len(self._pending_line_maps) > PENDING_LINE_MAP_LIMIT:
            rows = {row: self._map_tree_line(row) for row in set(self.chapter_raw_map.values())}
            self._pending_line_maps = [lambda index, rows=rows: rows.get(index, index)]

    def _replace_line(self, cursor: QTextCursor, raw_idx: int, new_text: str):
        """把第 raw_idx 行（0-based）整行內容換成 new_text；呼叫端負責用同一個
        cursor 把多次替換包進同一個 beginEditBlock/endEditBlock，變成一次復原。"""
        block = self.editor.document().findBlockByNumber(raw_idx)
        if not block.isValid():
            return
        cursor.setPosition(block.position())
        # 用 block.length()-1 而不是 len(block.text())：長度是 Qt 的單位，
        # 行裡有 emoji 或擴充漢字時兩者不一樣，行尾會切在字的中間。
        cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(new_text)


app_log.guard_overrides()       # 所有元件的模組到這裡都載入了
