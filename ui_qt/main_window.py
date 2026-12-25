"""PySide6 主視窗：畫面、開檔／存檔、目錄樹、排版、搜尋取代、復原重做。工具視窗、右鍵操作、介面狀態
在 window_tools／window_toc_edit／window_state（mixin）。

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
import sys
import time
from collections import Counter

from PySide6.QtCore import QBuffer, QIODevice, QProcess, QRect, QTimer, Qt, QUrl
from PySide6.QtGui import (
    QAction, QColor, QDesktopServices, QFont, QImage, QKeySequence, QPainter, QShortcut, QTextBlockFormat,
    QTextCharFormat,
    QTextCursor, QTextFormat,
)
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressDialog, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from core.cn_numerals import chinese_to_arabic
from core.chapter_parse import (
    DEFAULT_TITLE_TAIL_ALLOWED, MAX_TITLE_LENGTH, build_title_check, heading_number, compact_number_ranges,
    extract_author_from_intro,
)
from core.ad_scan import AD_CATEGORY_LABELS, FIX_CATEGORIES, scan_ad_candidates
from core.user_rules import PRESET_RULES, pop_timed_out_rules, preset_match
from core.collection import (
    chapter_gap_report, group_formal_chapters, missed_middle_chapters, missed_tail_chapters, missed_volumes,
    move_chapter_blocks,
    scan_chapter_candidates,
)
from core.docx_reader import DocxError, is_docx, read_docx_text
from core.pdf_reader import PdfError, PdfPasswordError, is_pdf, read_pdf_text
from core.epub_reader import EpubError, is_epub, read_epub
from core.epub_writer import EpubSection, build_epub
from core.file_merge import merge_texts, natural_key
from core.file_split import section_filenames, split_sections
from core.chapter_update import dominant_script
from core.encoding import detect_line_ending, looks_misdecoded, smart_detect_encoding, strip_invisible_chars
from core.reflow import looks_hard_wrapped
from core.file_io import describe_file_error, read_text, read_text_cut_tail, read_text_lossy, write_text_atomic
from core.filename_meta import (
    DEFAULT_COMPLETED_TEMPLATE, DEFAULT_ONGOING_TEMPLATE, build_smart_filename, extract_filename_metadata,
    filename_fields, filename_number, filename_template_for, missing_text, same_book_files,
)
from core.format_options import FormatOptions
from core.script_convert import SCRIPT_SIMP, SCRIPT_TRAD, convert_script
from core.scan_cache import WARM_PHASES, clear_line_caches, freeze_line_caches
from core.structure_builder import BuildContext, build_document_structure
from core.persistence import (
    APP_DATA_DIR, RULES_FILE, UI_STATE_FILE, WINDOW_FILE, load_ui_state, load_user_chapter_rules,
    save_ui_state, save_user_chapter_rules, save_window_state, settings_problem,
)
from core.title_blocks import TEMPLATE_LABELS, TEMPLATES, block_rule, template
from core.title_markers import strip_export_markers, strip_persistent_title_marker

from . import app_log, dialogs, i18n, icons, toc_ops
from .app_log import action, log, native_dialog, timed
from .help_dialog import HelpDialog
from .content_panel import ContentPanel
from .chapter_panel import ChapterPanel
from .chapter_order_dialog import ChapterOrderDialog
from .merge_files_dialog import MergeFilesDialog
from .find_bar import FindBar
from .filename_dialog import FilenameDialog
from .metadata_bar import ENCODING_CODECS, MetadataBar
from . import old_files_dialog
from .old_files_dialog import OldFilesDialog
from .options_panel import OptionsPanel, describe_options
from .review_bar import ReviewBar
from .text_positions import PositionMap
from .theme import DEFAULT_THEME, THEMES, active_tokens, build_stylesheet, set_active_tokens, theme_tokens
from .widgets import (
    AppWidgetPolisher, Card, ClickableLabel, DropOverlay, Editor, IconButton, IconTextButton, LanguageToggle,
    ElidedLabel, GripSplitter, NoticeBar, ScrollEndButtons, SideRail, ThemeButton, TocSeparatorDelegate, TocTree, VDivider,
    dropped_paths, make_card_header, retheme_window,
)
from . import __version__
from .window_common import (
    DEFAULT_STRUCTURE_MODE, EDITOR_BASE_FONT_PX, EDITOR_ZOOM_MAX, EDITOR_ZOOM_MIN, MARKER_GUIDE,
    MARK_SCAN_DELAY_MS, MAX_HIGHLIGHT_SPANS, MAX_HISTORY_CHARS, MAX_HISTORY_STEPS, MIN_HISTORY_STEPS,
    CardSplitter, MERGE_WARN_BYTES, MIN_WINDOW_HEIGHT, MIN_WINDOW_WIDTH, OPEN_FILE_FILTER, PENDING_LINE_MAP_LIMIT, TYPING_CHECKPOINT_DELAY_MS, AUTO_TOC_REFRESH_SECONDS, SIDE_RAIL_GAP, TOC_DEFAULT_WIDTH, WARM_CHUNK_LINES, WARM_NOW_LINES,
    WARM_START_DELAY_MS, WARM_WAITING_SLICE, _LayoutWatcher, _MARKER_REGEX, _MarkScanSignals, _TocBuildSignals,
    _NUMBER_WITHOUT_UNIT, _ToolDialogWatcher, _chapter_line_mapper, _diff_line_mapper, _format_line_mapper,
    EPUB_ENCODING, NOT_OPENABLE_MESSAGE, PDF_ENCODING, WORD_ENCODING, _line_opcodes, _settle, _tree_depth, openable,
    packaged_encoding, short_toc_label,
)
from .window_state import WindowStateMixin
from .window_tools import ToolWindowsMixin
from .window_toc_edit import TocEditMixin


def _file_size(path: str) -> int:
    """檔案大小；檔案不見了、讀不到算 0（真的去讀的時候再說明原因）。"""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


class MainWindow(WindowStateMixin, ToolWindowsMixin, TocEditMixin, QMainWindow):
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
        self._toolbar_compact = False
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
        self.special_levels = {}                    # 「辨識章節」改成卷或章的特殊標題（只記跟預設不同的）
        self._side_width = 0                        # 功能卡片最後的寬度：關掉再打開時照這個寬度
        self._toc_width = 0                         # 使用者拖過的目錄寬度；0 是沒拖過，用預設寬度
        self.max_title_length = MAX_TITLE_LENGTH    # 「辨識格式 → 標題長度」
        self.filename_ongoing = DEFAULT_ONGOING_TEMPLATE     # 匯出檔名格式（連載中／未指定）
        self.filename_completed = DEFAULT_COMPLETED_TEMPLATE  # 匯出檔名格式（已完結）
        self.filename_script = SCRIPT_TRAD                    # 匯出檔名轉繁體／簡體；跟著介面繁簡切換
        self._filename_script_chosen = False                  # 在匯出設定自己選過：不再跟著介面換
        self.absorbed_titles: dict = {}             # 重複標題的預覽：重複那一行 → 保留的標題行
        self.absorbed_title_items: set = set()
        self._infer_volumes = False     # 章節管理的「自動補齊卷號與卷名」開關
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
        # 開著的工具對話框（標點校對、掃描非正文內容、辨識章節）：非模式，
        # 開著時也能編輯本文。同一種只開一個。
        self._tool_dialogs: dict = {}
        self._tool_dialog_watcher = _ToolDialogWatcher(self)

        # 目錄顯示切換：完整標題／簡稱各自快取一份，切換時不必重新計算。
        self.toc_compact_mode = False
        self.toc_full_labels: dict = {}
        self.toc_compact_labels: dict = {}
        self._breadcrumb_rows: list = []
        self._breadcrumb_items: list = []
        self._breadcrumb_current = None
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
        self._icon_buttons: list[IconButton] = []
        self._panel_toggle_buttons: list[IconTextButton] = []
        self._primary_buttons: list[IconTextButton] = []
        self._editor_zoom = 100
        # 標題加粗／隱藏標記只改字元格式，Qt 一樣會發 textChanged；這段期間
        # 不能當成「使用者在打字」，否則「上一步」按鈕會亮起來。
        self._applying_formats = False
        # 章節標記平常藏起來，按本文卡片上的切換鈕才顯示（只影響顯示）。
        self._show_title_markers = False
        # 匯出時要不要移除標記：只看章節標記說明裡的勾選，跟「顯示章節標記」無關。
        self._strip_markers_on_export = True
        self._ask_old_files_on_export = True
        # 檢查章節的結果：按過一次「檢查章節」之後，每次目錄重建都自動重算。
        self._missing_report_active = False
        self._missing_groups: list = []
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
        # 字色標示：掃描到的候選、照信心篩選後要上色的行（跟哪一版本文對應）、延遲重掃的計時器、背景掃描；
        # 內容檢查卡片的快速處理目前停在哪一筆、刪掉一筆之後重掃完要不要自動跳到下一筆
        self._mark_candidates = {"ad": [], "note": []}
        self._mark_rows = {"ad": set(), "note": set()}
        self._mark_rows_version = None
        # 目錄認出的標題行每變一次就加一（改辨識規則、結構時本文版本不變）：掃描結果是照當時的標題行排除的，
        # 標題行變了就作廢，免得新認成標題的行還被當成廣告刪掉
        self._outline_generation = 0
        self._mark_rows_generation = None
        self._mark_scan_generation = None
        self._mark_current = -1
        self._mark_advance_pending = False
        self._mark_pending_step = None       # 還在重掃時按的上一筆／下一筆（True＝下一筆）：掃好再跳
        self._mark_scan_running = False
        self._mark_scan_pending = False
        self._warm_lines = None
        self._warm_position = 0
        self._warm_phase = 0                # index into WARM_PHASES; phase 0 is what the scan windows need
        self._hint_after_warm = False       # the TOC hint's whole-book scan is waiting for the warming to finish
        self._warm_waiters: list = []      # run once phase 0 of the idle-time cache warming is done
        self._warm_timer = QTimer(self)
        self._warm_timer.setSingleShot(True)
        self._warm_timer.timeout.connect(self._warm_step)
        self._mark_timer = QTimer(self)
        self._mark_timer.setSingleShot(True)
        self._mark_timer.setInterval(MARK_SCAN_DELAY_MS)
        self._mark_timer.timeout.connect(self._start_mark_scan)
        self._mark_signals = _MarkScanSignals()
        self._mark_signals.finished.connect(self._on_mark_scan_finished)
        self._toc_signals = _TocBuildSignals()
        self._toc_signals.finished.connect(self._on_toc_build_finished)
        self._toc_build_running = False
        self._toc_waiters: list = []       # 等目錄跟上本文的工具視窗（_when_toc_current）
        self._toc_text_version = -1
        self._synced_text_version = -1
        self._synced_text = ""
        self._position_map = PositionMap("")
        self._position_map_version = -1
        self._ad_scan_cache: list = []
        self._ad_scan_version = -1
        # 正文改過、還沒匯出：換檔案或關視窗前要先問過使用者。
        # 旗標只代表「可能改過」，真正要問之前會再跟已存檔的內容比對一次，
        # 使用者把所有修改都復原掉時就不該再問。
        self._document_dirty = False
        self._saved_text_hash = None
        # 有一份文件在整理：開了檔、合併了檔，或在空白的本文區打字、貼上（未命名的新文件）
        self._document_open = False

        app_log.set_error_callback(self._show_unhandled_error)

        self._widget_polisher = AppWidgetPolisher(self)
        QApplication.instance().installEventFilter(self._widget_polisher)

        # 上次關閉時的介面狀態（深色模式、各種勾選…），畫面建好之後還原。
        self._ui_state = load_ui_state()
        self._pending_side_panel = None

        self._build_ui()
        # 右下角顯示版本（只在發布到 GitHub 時進版，見 ui_qt/__init__.py）。
        self.version_label = QLabel(f"v{__version__}")
        self.version_label.setObjectName("versionLabel")
        i18n.skip(self.version_label)
        self.statusBar().addPermanentWidget(self.version_label)
        self._apply_theme()
        self._set_document_actions_enabled(False)
        self.setAcceptDrops(True)
        self._restore_ui_state()
        # 設定沒讀成：開程式時說一次，第一次開檔再說一次（雙擊檔案開程式時，前一句馬上被開檔的訊息蓋掉）
        self._settings_notice = settings_problem()
        if self._settings_notice:
            self._show_status(self._settings_notice)

    # ------------------------------------------------------------------
    # UI 建構
    # ------------------------------------------------------------------

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("centralWidget")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header())

        self.metadata_bar = MetadataBar()
        self.metadata_bar.structure_changed.connect(self._on_structure_changed)
        self.metadata_bar.encoding_changed.connect(self._on_encoding_changed)
        self._panel_toggle_buttons.append(self.metadata_bar.toggle_button)
        self._panel_toggle_buttons.append(self.metadata_bar.close_file_button)
        self.metadata_bar.close_file_button.clicked.connect(self.clear_all)
        root.addWidget(self.metadata_bar)

        splitter = CardSplitter(Qt.Orientation.Horizontal)
        self.splitter = splitter
        splitter.setChildrenCollapsible(False)
        # 卡片之間留一小段距離就好：太寬會把畫面切得零碎，完全貼齊又分不出
        # 是三張不同的卡片。
        splitter.setHandleWidth(10)

        # 左側常駐一張卡片，裡面疊放幾個功能面板，一次只顯示一個，由最左邊的
        # 圖示列開關；預設全部收起，不需要的設定不用一直佔畫面。
        self.side_card = Card()
        side_layout = QVBoxLayout(self.side_card)
        side_layout.setContentsMargins(0, 0, 0, 0)
        self.options_panel = OptionsPanel(self.format_options)
        self.options_panel.option_toggled.connect(self._on_format_option_toggled)
        self.options_panel.choice_changed.connect(self._on_format_choice_changed)
        self.options_panel.changed.connect(self._save_one_click_settings)
        side_layout.addWidget(self.options_panel)
        self.options_panel.hide()

        # 內容檢查：掃描非正文內容、逐筆檢查、標點校對、繁簡轉換、顯示內文空格
        self.content_panel = ContentPanel()
        self.content_panel.ad_scan_requested.connect(self.open_ad_scan_dialog)
        self.content_panel.review_requested.connect(self.start_review)
        self.content_panel.quote_check_requested.connect(self.open_quote_check_dialog)
        self.content_panel.script_convert_requested.connect(self.open_script_convert_dialog)
        self.content_panel.show_whitespace_toggle.toggled.connect(self._on_whitespace_toggled)
        self.content_panel.show_whitespace_toggle.clicked.connect(
            lambda on: self._show_status("顯示內文空格：半形 ·、全形 □、Tab →，行尾多餘的空白標紅"
                                         if on else "不顯示內文空格"))
        side_layout.addWidget(self.content_panel)
        self.content_panel.hide()

        self.chapter_panel = ChapterPanel()
        self.chapter_panel.recognition_requested.connect(self.open_recognition_dialog)
        self.chapter_panel.check_missing_requested.connect(self.check_missing_chapters)
        self.chapter_panel.missing_mode_changed.connect(self._refresh_missing_report)
        self.chapter_panel.merge_titles_toggled.connect(self._on_merge_titles_toggled)
        self.chapter_panel.infer_volumes_toggled.connect(self._on_infer_volumes_toggled)
        self.chapter_panel.report_link_activated.connect(self._on_missing_report_link)
        self.chapter_panel.report_closed.connect(self._on_missing_report_closed)
        side_layout.addWidget(self.chapter_panel)
        self.chapter_panel.hide()

        # 尋找／取代也放進同一張卡片：本文不再被壓縮，搜尋結果也有完整高度。
        self.find_bar = FindBar()
        self.find_bar.bind(
            get_text=lambda: self.editor.toPlainText(),
            on_select=self._find_on_select,
            on_replace_one=self._find_on_replace_one,
            on_replace_all_text=self._find_on_replace_all_text,
            on_matches_changed=self._find_on_matches_changed,
            get_version=self._text_version_now,
            on_message=self._show_status,
            get_cursor=self._find_cursor,
        )
        side_layout.addWidget(self.find_bar)
        self.find_bar.hide()

        # 不寫死最小寬度：讓卡片最窄就是「剛好裝得下面板內容」，寫死的數字
        # 一旦比內容窄，拉到最小時下拉框、按鈕就會超出卡片。No maximum either: once the TOC card is at its
        # minimum, QSplitter keeps pushing and the text card gives up the width.
        self.side_card.hide()
        splitter.addWidget(self.side_card)

        self.tree_card = Card()
        tree_layout = QVBoxLayout(self.tree_card)
        tree_layout.setContentsMargins(0, 0, 0, 0)
        tree_layout.setSpacing(0)

        self.tree = TocTree()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.itemClicked.connect(self._on_tree_item_clicked)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_toc_context_menu)
        i18n.skip(self.tree)   # 目錄是書的內容，不跟著介面切換繁簡
        self.tree.setItemDelegate(TocSeparatorDelegate(self.tree))

        tree_header, tree_header_layout = make_card_header("目錄")
        button = IconButton("refresh-cw", "重新掃描目錄（F5）", size=16)
        button.clicked.connect(self.rescan_toc)
        self._icon_buttons.append(button)
        tree_header_layout.addWidget(button)
        # 全部展開、全部摺疊是互斥的兩件事，一顆按鈕照目前的狀態做另一件（圖示、提示跟著換）
        self.toc_fold_button = IconButton("unfold-vertical", "全部展開", size=16)
        self.toc_fold_button.clicked.connect(self._toggle_toc_folding)
        self._icon_buttons.append(self.toc_fold_button)
        tree_header_layout.addWidget(self.toc_fold_button)
        # 重建目錄時每個卷展開都會送一次訊號：併成一次再重算按鈕
        self._toc_fold_timer = QTimer(self)
        self._toc_fold_timer.setSingleShot(True)
        self._toc_fold_timer.setInterval(0)
        self._toc_fold_timer.timeout.connect(self._update_toc_fold_button)
        self.tree.itemExpanded.connect(lambda item: self._on_toc_folded(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._on_toc_folded(item, False))
        self.tree.currentItemChanged.connect(self._reveal_folded_part)
        # 目錄只顯示章號：開關型圖示，開著時用互動色
        self.toc_compact_button = IconButton("hash", "只顯示章號", size=16)
        self.toc_compact_button.setCheckable(True)
        self.toc_compact_button.clicked.connect(self._on_toc_compact_clicked)
        tree_header_layout.addWidget(self.toc_compact_button)
        tree_layout.addWidget(tree_header)

        tree_body = QVBoxLayout()
        tree_body.setContentsMargins(4, 8, 4, 8)
        tree_body.setSpacing(6)            # 提示列之間、提示列跟目錄之間留一點距離
        # 目錄上方的提示列（widgets.NoticeBar），由上到下：
        # 預覽中——章節管理的預覽開關開著：套用到本文、取消預覽都在這裡，跟預覽的目錄在一起；
        self.preview_bar = NoticeBar()
        self.preview_apply_button = self.preview_bar.add_button("套用到本文")
        self.preview_apply_button.clicked.connect(self.apply_toc_preview)
        self.preview_bar.add_button("取消預覽").clicked.connect(self.cancel_toc_preview)
        # 目錄是空的、本文卻有很多同一種常用寫法（1 標題、#1…）：提示一鍵加成辨識章節的組合；
        self.toc_hint = NoticeBar(closable=True)
        self.toc_hint_label = self.toc_hint.label
        self.toc_hint_button = self.toc_hint.add_button("加入辨識章節")
        self.toc_hint_button.clicked.connect(self._accept_toc_hint)
        self.toc_hint.dismissed.connect(lambda: self._dismiss_toc_notice(self._toc_hint_notice))
        # 有章放錯位置（章號跟前後接不上、搬到別處就連續）：一鍵依章號重排。
        # 後兩種可以按 ✕ 略過，這本書之後不再提示（同樣的內容才不提示，換了別的問題照樣提示）。
        self.order_hint = NoticeBar(closable=True)
        self.order_hint.add_button("依章號重排").clicked.connect(self.reorder_misplaced_chapters)
        self.order_hint.dismissed.connect(lambda: self._dismiss_toc_notice(self._order_hint_notice))
        # 這個檔讀出來有問題（有字解不開、看起來像亂碼）：存檔會掉字，不能只寫在狀態列。排在最上面
        self.file_notice = NoticeBar(closable=True)
        self.file_notice.dismissed.connect(lambda: self._dismiss_toc_notice(self._file_notice_key))
        self._file_notice_key = None
        self._toc_hint_notice = self._order_hint_notice = None
        self._toc_hint_template = None
        self._toc_hint_format = None
        self._toc_hint_key = self._toc_hint_result = None
        self._toc_hint_timer = QTimer(self)
        self._toc_hint_timer.setSingleShot(True)
        self._toc_hint_timer.setInterval(0)
        self._toc_hint_timer.timeout.connect(self._update_toc_hint)
        for bar in (self.file_notice, self.preview_bar, self.toc_hint, self.order_hint):
            tree_body.addWidget(bar)
        tree_body.addWidget(self.tree)
        # 目錄右下角：到最前面／到最後面，本文的游標一起到開頭／最後一個字
        self.toc_ends = ScrollEndButtons(self.tree)
        self.toc_ends.top_clicked.connect(lambda: self._jump_to_document_end(False))
        self.toc_ends.bottom_clicked.connect(lambda: self._jump_to_document_end(True))
        self._icon_buttons.extend(self.toc_ends.buttons())
        tree_layout.addLayout(tree_body, 1)
        splitter.addWidget(self.tree_card)

        self.editor_card = Card()
        editor_layout = QVBoxLayout(self.editor_card)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)

        # 麵包屑自己吃掉剩下的寬度（stretch=1），所以標題列不另外放彈簧：
        # 兩個都放的話會平分，麵包屑只剩一半寬度可用。章節名稱靠最右邊。
        editor_header, editor_header_layout = make_card_header("本文", with_stretch=False)
        self.breadcrumb_label = ElidedLabel("")
        self.breadcrumb_label.setObjectName("fileLabel")
        self.breadcrumb_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        i18n.skip(self.breadcrumb_label)
        # 點麵包屑：目錄選到這一章並捲過去（本文不動，還在看的地方）
        self.breadcrumb_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.breadcrumb_label.clicked.connect(self._reveal_current_chapter)
        editor_header_layout.addWidget(self.breadcrumb_label, 1)
        editor_header_layout.addSpacing(6)
        editor_layout.addWidget(editor_header)
        # 逐筆檢查列：開始逐筆檢查時出現在本文正上方，要看的內容就在旁邊（不用回左邊的卡片）
        self.review_bar = ReviewBar()
        self.review_bar.previous_requested.connect(lambda: self.goto_mark(False))
        self.review_bar.next_requested.connect(lambda: self.goto_mark(True))
        self.review_bar.delete_requested.connect(self.delete_current_mark)
        self.review_bar.close_requested.connect(self.stop_review)
        self.review_bar.types_changed.connect(self._on_review_types_changed)
        self.review_bar.confidence_changed.connect(self._on_mark_confidence_changed)
        editor_layout.addWidget(self.review_bar)
        # 章節標記平常藏起來（1px 透明字），但它們是真的寫在檔案裡的：顯示與否在「章節管理」卡片，
        # 匯出時要不要拿掉在匯出設定；說明按鈕在檔名列。
        self.marker_button = self.chapter_panel.show_markers_toggle
        self.marker_button.toggled.connect(self._on_markers_toggled)
        self.marker_help_button = self.metadata_bar.help_button
        self.marker_help_button.clicked.connect(self._show_marker_help)
        self._icon_buttons.append(self.marker_help_button)

        self.editor = Editor()
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.editor.setPlaceholderText("開啟或把 TXT 檔案拖曳到這裡，也可以直接貼上文字（Ctrl+O）")
        self.editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.editor.customContextMenuRequested.connect(self._show_editor_context_menu)
        self.editor.undo_requested.connect(self._undo)
        self.editor.redo_requested.connect(self._redo)
        self.editor.zoom_requested.connect(self._on_editor_zoom)
        self.editor.file_dropped.connect(self._open_dropped_file)
        self.editor.textChanged.connect(self._on_editor_text_changed)
        editor_layout.addWidget(self.editor, 1)

        # 游標位置與編碼放在本文卡片自己的底部列，而不是視窗最下面的狀態列：
        # 它們講的是「這份本文」的狀態，貼著本文看比較直覺，也讓狀態列專心
        # 顯示操作結果訊息。
        editor_footer = QWidget()
        editor_footer.setObjectName("cardFooter")
        footer_layout = QHBoxLayout(editor_footer)
        footer_layout.setContentsMargins(18, 8, 18, 8)
        self.cursor_position_label = QLabel("第 1 行 · 第 1 欄")
        self.cursor_position_label.setObjectName("footerLabel")
        # 每次移動游標都會重寫；切換繁簡時由 _update_cursor_position_label 自己重畫。
        i18n.skip(self.cursor_position_label)
        footer_layout.addWidget(self.cursor_position_label)
        footer_layout.addSpacing(14)
        # 選取文字時顯示幾個字（檢查廣告長度、抓一段的字數）；沒選取就不顯示
        self.selection_label = QLabel("")
        self.selection_label.setObjectName("footerLabel")
        i18n.skip(self.selection_label)
        self.selection_label.hide()
        footer_layout.addWidget(self.selection_label)
        footer_layout.addStretch(1)
        # 編碼·換行｜－ 縮放 ＋：沒開檔時編碼跟分隔線都不顯示，不會留下孤零零的符號
        self.encoding_footer_label = QLabel("")
        self.encoding_footer_label.setObjectName("footerLabel")
        self.encoding_footer_label.hide()
        footer_layout.addWidget(self.encoding_footer_label)
        footer_layout.addSpacing(10)
        self.footer_divider = VDivider()
        self.footer_divider.setFixedHeight(14)
        self.footer_divider.hide()
        footer_layout.addWidget(self.footer_divider)
        footer_layout.addSpacing(10)
        self.zoom_out_button = IconButton("minus", "縮小（Ctrl＋滾輪）", size=14)
        self.zoom_out_button.clicked.connect(lambda: self._on_editor_zoom(-1))
        footer_layout.addWidget(self.zoom_out_button)
        self.zoom_label = ClickableLabel("100%")
        self.zoom_label.setObjectName("footerLabel")
        # 點得下去的百分比要說明點了會怎樣（使用者要求；其他純顯示的小標籤照舊不放提示）
        self.zoom_label.setToolTip("點一下回到 100%")
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_label.setMinimumWidth(self.zoom_label.fontMetrics().horizontalAdvance("300%") + 12)
        self.zoom_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.zoom_label.clicked.connect(lambda: self._on_editor_zoom(0))
        self.zoom_label.double_clicked.connect(lambda: self._on_editor_zoom(0))
        footer_layout.addWidget(self.zoom_label)
        self.zoom_in_button = IconButton("plus", "放大（Ctrl＋滾輪）", size=14)
        self.zoom_in_button.clicked.connect(lambda: self._on_editor_zoom(1))
        footer_layout.addWidget(self.zoom_in_button)
        self._icon_buttons.extend((self.zoom_out_button, self.zoom_in_button))
        editor_layout.addWidget(editor_footer)
        splitter.addWidget(self.editor_card)
        # 卡片內容變寬（本文底部的編碼文字在開檔後才填上、換主題換字型…）就重算視窗最小寬度：
        # 只在開關卡片那一刻算，開檔時自動打開上次的功能卡片會量到還沒填字的本文卡片而偏窄。
        self._card_watcher = _LayoutWatcher(self._update_minimum_width, self)
        for card in (self.side_card, self.tree_card, self.editor_card):
            card.installEventFilter(self._card_watcher)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 0)
        splitter.setStretchFactor(2, 1)
        splitter.splitterMoved.connect(self._on_card_dragged)
        splitter.resized.connect(self._fit_toc_width)

        splitter_wrap = QWidget()
        splitter_wrap_layout = QHBoxLayout(splitter_wrap)
        splitter_wrap_layout.setContentsMargins(14, 8, 14, 14)
        splitter_wrap_layout.setSpacing(SIDE_RAIL_GAP)
        # 最左邊的圖示列：一格一張功能卡片，貼在卡片旁邊（名稱一直顯示，不靠滑鼠提示）
        self.side_rail = SideRail([
            ("options", "sliders-horizontal", "排版"),
            ("chapter", "list-tree", "章節"),
            ("content", "file-check", "內容"),
            ("find", "text-search", "尋找"),
        ])
        self.side_rail.toggled.connect(self._on_side_rail_toggled)
        splitter_wrap_layout.addWidget(self.side_rail)
        splitter_wrap_layout.addWidget(splitter)
        root.addWidget(splitter_wrap, 1)

        self.setCentralWidget(central)
        # 已經開著檔案時拖檔案進來：蓋一層放置區，放在哪一區就做哪一件
        self.drop_overlay = DropOverlay([
            ("open", "開啟新檔", "換成這個檔案"),
            ("update", "接續更新章節", "跟本文比對，只加入本文沒有的章節"),
        ], central)
        self.drop_overlay.dropped.connect(self._on_overlay_dropped)
        # 還沒開檔時只有一區：拖進來一樣看得到放置區，知道放下去會做什麼
        self.empty_drop_overlay = DropOverlay([
            ("open", "開啟檔案", "放一個檔直接開啟；一次放好幾個檔會合併成一份（每章一個檔時）"),
        ], central)
        self.empty_drop_overlay.dropped.connect(self._on_overlay_dropped)
        self.editor.file_drag_entered.connect(self._show_drop_overlay)
        # 工具列縮成只有圖示時，版面本身的最小寬度是 677；設成 680 剛好塞得進
        # 直立螢幕（200% 縮放下只有 720）。開著功能卡片時卡片要更寬，見 _update_minimum_width。
        self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        self.metadata_bar.details_height_changed.connect(self._update_minimum_height)
        self._show_status("準備就緒")
        self.editor.cursorPositionChanged.connect(self._update_cursor_position_label)
        self.editor.selectionChanged.connect(self._update_selection_label)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.toggle_find_bar)
        QShortcut(QKeySequence("Ctrl+H"), self, activated=self.open_replace)
        QShortcut(QKeySequence("F5"), self, activated=self.rescan_toc)
        # 視窗層級的快捷鍵：焦點在目錄樹（剛做完右鍵選單操作）時按 Ctrl+Z 也要
        # 能復原。焦點在本文時，本文編輯器會自己攔下這兩組按鍵（見
        # widgets.Editor），不會重複觸發。
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, activated=self._redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=self._redo)
        QShortcut(QKeySequence("Ctrl+Shift+L"), self, activated=self.open_log_folder)
        QShortcut(QKeySequence("Esc"), self, activated=self._on_escape)
        # 逐筆檢查：F8 下一筆（還沒開始就開始）、Shift+F8 上一筆
        QShortcut(QKeySequence("F8"), self, activated=lambda: self.goto_mark(True) if self.review_bar.is_active()
                  else self.start_review())
        QShortcut(QKeySequence("Shift+F8"), self, activated=lambda: self.goto_mark(False)
                  if self.review_bar.is_active() else self.start_review())

    def _build_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("headerBar")
        header.setFixedHeight(64)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 0, 20, 0)
        # 所有按鈕之間用同一個間距，不再分組各自加空白；左右兩群之間只靠
        # 中間的伸縮空間隔開。
        layout.setSpacing(8)

        # 開啟檔案旁邊的箭頭：開啟檔案、接續更新章節（跟匯出 TXT 的箭頭同一種，兩顆像同一顆分兩半）
        open_group = QHBoxLayout()
        open_group.setSpacing(2)
        self.open_button = self._add_text_button(
            open_group, "folder-open", "開啟檔案", "", self.open_file, "Ctrl+O")
        self.open_button.setProperty("split", "left")
        self.open_menu_button = self._add_text_button(
            open_group, "chevron-down", "", "開啟檔案、接續更新章節、合併多個檔案", self._show_open_menu, None)
        self.open_menu_button.setProperty("split", "right")
        layout.addLayout(open_group)
        self.open_menu = QMenu(self)
        self.open_file_action = self.open_menu.addAction("開啟檔案…")
        self.open_file_action.triggered.connect(lambda: self.open_file())
        self.update_chapters_action = self.open_menu.addAction("接續更新章節…")
        self.update_chapters_action.triggered.connect(lambda: self.import_chapter_update())
        self.merge_files_action = self.open_menu.addAction("合併多個檔案…")
        self.merge_files_action.triggered.connect(lambda: self.merge_files())
        self.one_click_button = self._add_text_button(
            layout, "wand-sparkles", "一鍵排版", "", self.one_click_format, None, primary=True)
        # 工具列只放動作；開關功能卡片在最左邊的圖示列（貼在卡片旁邊）
        layout.addStretch(1)

        # 只有圖示的按鈕放滑鼠提示（名稱＋快捷鍵）；有文字的按鈕不放，文字已經說了（UI_RULES.md）
        self.undo_button = self._add_header_button(layout, "undo-2", "上一步（Ctrl+Z）", self._undo, None)
        self.redo_button = self._add_header_button(layout, "redo-2", "下一步（Ctrl+Y）", self._redo, None)
        # 編輯動作（上一步、下一步）跟外觀設定（主題、繁簡）之間一條直線
        layout.addSpacing(4)
        layout.addWidget(VDivider())
        layout.addSpacing(4)
        self.theme_button = ThemeButton(THEMES.values(), "主題")
        self.theme_button.themeSelected.connect(self.set_theme)
        layout.addWidget(self.theme_button)
        self.language_toggle = LanguageToggle()
        if not i18n.available():
            self.language_toggle.setEnabled(False)
            self.language_toggle.setToolTip("需要安裝 OpenCC 才能切換簡體介面")
        self.language_toggle.toggled.connect(self._on_language_toggled)
        layout.addWidget(self.language_toggle)
        # 匯出 TXT 旁邊的箭頭打開匯出設定；兩顆靠在一起，像同一顆按鈕分成兩半
        save_group = QHBoxLayout()
        save_group.setSpacing(2)
        self.save_button = self._add_text_button(
            save_group, "download", "匯出 TXT", "", self.save_file_as, "Ctrl+S")
        self.save_button.setProperty("split", "left")
        self.filename_button = self._add_text_button(
            save_group, "chevron-down", "", "匯出設定", self.open_filename_dialog, None)
        self.filename_button.setProperty("split", "right")
        layout.addLayout(save_group)
        return header

    def _add_header_button(self, layout, icon_name, tooltip, slot, shortcut) -> IconButton:
        button = IconButton(icon_name, tooltip)
        button.setObjectName("toolbarButton")
        if slot is not None:
            button.clicked.connect(slot)
        if shortcut is not None:
            action = QAction(self)
            action.setShortcut(shortcut)
            if slot is not None:
                action.triggered.connect(slot)
            self.addAction(action)
        self._icon_buttons.append(button)
        layout.addWidget(button)
        return button

    def _add_text_button(self, layout, icon_name, text, tooltip, slot, shortcut,
                          *, primary: bool = False, checkable: bool = False) -> IconTextButton:
        button = IconTextButton(icon_name, text, checkable=checkable)
        button.setToolTip(tooltip)
        if primary:
            button.setObjectName("primary")
            self._primary_buttons.append(button)
        else:
            self._panel_toggle_buttons.append(button)
        if slot is not None:
            button.clicked.connect(slot)
        if shortcut is not None:
            action = QAction(self)
            action.setShortcut(shortcut)
            if slot is not None:
                action.triggered.connect(slot)
            self.addAction(action)
        layout.addWidget(button)
        return button

    def _set_document_actions_enabled(self, enabled: bool):
        for button in (self.one_click_button, self.save_button, self.filename_button,
                       *self.side_rail.buttons.values()):
            button.setEnabled(enabled)
        self.metadata_bar.close_file_button.setVisible(enabled)
        self.content_panel.set_actions_enabled(enabled)
        if not enabled:
            self._set_active_side_panel(None)
        self._update_history_buttons()

    def _update_history_buttons(self):
        """上一步／下一步按鈕：沒有可以退回或重做的步驟時變灰。打字到一半、
        還沒被計時器存成一步時，也算有「上一步」可退。"""
        typing = self._typing_checkpoint_timer.isActive()
        self.undo_button.setEnabled(self._history_position > 0 or typing)
        self.redo_button.setEnabled(not typing and self._history_position < len(self._history) - 1)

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
        old_tokens = active_tokens()
        set_active_tokens(tokens)
        icons.clear_icon_cache()
        chevron_closed = icons.icon_file_path("chevron-right", tokens.icon, 12)
        chevron_open = icons.icon_file_path("chevron-down", tokens.icon, 12)
        check_mark = icons.icon_file_path("check", tokens.accent_text, 13)
        chevron_up = icons.icon_file_path("chevron-up", tokens.icon, 12)
        minus_mark = icons.icon_file_path("minus", tokens.accent_text, 13)
        QApplication.instance().setStyleSheet(
            build_stylesheet(tokens, chevron_closed, chevron_open, check_mark, chevron_up, minus_mark))
        for button in self._icon_buttons:
            button.set_colors(tokens.icon, tokens.icon_hover, tokens.text_faint)
        # 滑鼠移上去時圖示跟文字（樣式表）一起變成 icon_hover；不能按的時候
        # 圖示跟文字一樣淡。
        for button in self._panel_toggle_buttons:
            button.set_colors(tokens.icon, tokens.icon_hover, tokens.checked_text, tokens.text_faint)
        # 主要按鈕是常駐彩色底，圖示固定用按鈕文字色，不跟著 hover 變色。
        for button in self._primary_buttons:
            button.set_colors(tokens.primary_text, tokens.primary_text, tokens.primary_text, tokens.text_faint)
        self.chapter_panel.set_icon_colors(tokens.icon, tokens.icon_hover, tokens.text_faint)
        self.toc_compact_button.set_colors(tokens.icon, tokens.icon_hover, tokens.text_faint, tokens.checked_text)
        self.chapter_panel.set_report_theme(tokens)
        self.content_panel.set_colors(tokens)
        self.review_bar.set_colors(tokens)
        self.find_bar.set_theme(tokens)
        self.side_rail.set_colors(tokens)
        for bar in (self.file_notice, self.preview_bar, self.toc_hint, self.order_hint):
            bar.set_colors(tokens)
        GripSplitter.set_theme_colors(tokens.border, tokens.icon_hover)
        self._apply_editor_style()
        trailing = QColor(tokens.warn_text)
        trailing.setAlpha(60 if tokens.is_dark else 38)
        self.editor.set_whitespace_colors(tokens.text_faint, trailing)
        self.editor.set_preview_color(tokens.marker_text)
        self.language_toggle.set_colors(tokens.toggle_track, tokens.toggle_knob, tokens.toggle_text,
                                        tokens.toggle_text_inactive, tokens.toggle_shadow, tokens.icon_hover)
        self.theme_button.set_current(self.theme_name)
        # 目錄裡自己上色的項目（推定卷、已剪下）要照新主題重算。
        self._style_virtual_volumes()
        self._style_cut_items()
        # 章名顏色與顯示中的章節標記是畫在本文上的格式，也要照新主題重畫；
        # 目錄不是最新的話，下次重建目錄時就會畫，這裡不必為此重建。
        if hasattr(self, "_toc_text_version") and self._toc_text_version == self._text_version:
            self._apply_title_formats()
        # 開著的工具視窗（非模式，換主題時可能開著）
        for dialog in getattr(self, "_tool_dialogs", {}).values():
            retheme_window(dialog, old_tokens, tokens)
        # 繁簡切換鈕跟旁邊的圖示按鈕一樣高（要等樣式表套上 padding 後才量得
        # 準），寬度沿用設計稿的比例（118×52）。
        # 工具列上所有控制項同一個高度（UI_RULES.md）：純圖示按鈕的 sizeHint 比有文字的
        # 按鈕高，「匯出 TXT」夾在圖示按鈕和繁簡切換旁邊就顯得矮一截。
        header_buttons = ([self.open_button, self.open_menu_button, self.one_click_button,
                           self.save_button, self.filename_button,
                           self.undo_button, self.redo_button, self.theme_button])
        for button in header_buttons:
            button.setMinimumHeight(0)
            button.setMaximumHeight(16777215)
            button.ensurePolished()
        button_height = max(button.sizeHint().height() for button in header_buttons)
        for button in header_buttons:
            button.setFixedHeight(button_height)
        self.language_toggle.setFixedSize(round(button_height * 118 / 52), button_height)
        self._sync_side_panel_widths()
        # 只有尋找列開著時才重搜（反白顏色要跟著主題換）；關著時重搜會把
        # 已經清掉的搜尋反白又畫回本文上。
        if self.find_bar.isVisible():
            self.find_bar.refresh()

    # ------------------------------------------------------------------
    # 關閉視窗、換檔前確認未匯出的修改
    # ------------------------------------------------------------------


    def _confirm_discard_changes(self) -> bool:
        """換掉目前這份正文之前先問過：可以先匯出、直接捨棄或取消。

        回傳 True 代表可以繼續（已匯出或使用者選擇捨棄）。只看正文有沒有
        改過；標題粗體這種純顯示的格式不算。"""
        if not self._document_dirty:
            return True
        if self._saved_text_hash is not None and hash(self.editor.toPlainText()) == self._saved_text_hash:
            self._document_dirty = False     # 改過又全部復原，等於沒改
            return True
        box = QMessageBox(QMessageBox.Icon.Warning, i18n.T("尚未匯出"),
                          i18n.T("目前的修改還沒有匯出，繼續下去會遺失。要先匯出嗎？"), parent=self)
        save_button = box.addButton(i18n.T(f"匯出 {self.export_format}"), QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton(i18n.T("不匯出，直接繼續"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(i18n.T("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_button:
            partial = self.export_format == "EPUB" or self.export_split
            if not self.save_file_as():
                return False                # 沒匯出（取消或失敗）：留在原地
            if not self._document_dirty:
                return True
            return self._confirm_stripped_export(partial)
        return clicked is discard_button

    def _confirm_stripped_export(self, partial: bool = False) -> bool:
        """匯出時移除了章節標記：寫出去的檔案重新開啟時沒有手動調整過的目錄，
        工作狀態其實沒有保存下來。不能直接放行（會把這些調整一起丟掉），
        讓使用者決定要不要另存一份保留標記的檔案。"""
        # partial：剛才匯出的是 EPUB 或每章一個檔，沒有一份完整的 TXT；另存時固定存成一個 TXT
        # （照匯出設定再匯出一次的話還是 EPUB，這個詢問永遠過不去）
        if partial:
            box = QMessageBox(QMessageBox.Icon.Warning, i18n.T("尚未存成 TXT"),
                              i18n.T("剛才匯出的不是完整的 TXT，之後要繼續整理需要另存一份。\n\n"
                                     "要另存一份 TXT（保留章節標記）嗎？"), parent=self)
        else:
            box = QMessageBox(QMessageBox.Icon.Warning, i18n.T("章節標記沒有保存"),
                              i18n.T("剛才匯出的檔案已移除章節標記，重新開啟時不會保留手動調整過的目錄。\n\n"
                                     "要另外存一份保留標記的檔案嗎？"), parent=self)
        keep_button = box.addButton(i18n.T("另存 TXT" if partial else "另存保留標記的檔案"),
                                    QMessageBox.ButtonRole.AcceptRole)
        discard_button = box.addButton(i18n.T("不保存，直接繼續"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(i18n.T("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep_button)
        box.exec()
        clicked = box.clickedButton()
        if clicked is keep_button:
            return bool(self.save_file_as(strip_markers=False, whole_txt=True)) and not self._document_dirty
        return clicked is discard_button

    def closeEvent(self, event):
        # 繁簡轉換為了更新進度會讓 Qt 處理事件，這時按右上角關閉會在轉換到
        # 一半跳出「尚未匯出」詢問；轉換期間直接擋掉，完成後再關。
        if getattr(self, "_long_task_running", False):
            event.ignore()
            self._show_status("轉換進行中，完成後再關閉")
            return
        if getattr(self, "_restarting", False):
            event.accept()
            return
        if not self._confirm_discard_changes():
            event.ignore()
            return
        if getattr(self, "_settings_reset", False):     # 還原預設後沒能自己重開：不寫回舊設定
            event.accept()
            return
        self._close_tool_dialogs()      # 工具視窗的勾選在它關閉時才記下來
        geometry = self.normalGeometry() if self.isMaximized() else self.geometry()
        save_window_state(geometry.x(), geometry.y(), geometry.width(), geometry.height(),
                          self.isMaximized())
        save_ui_state(self._collect_ui_state())
        event.accept()

    # ------------------------------------------------------------------
    # 開檔
    # ------------------------------------------------------------------


    @action
    def open_file(self):
        if not self._confirm_discard_changes():
            return
        with native_dialog():
            path, _ = QFileDialog.getOpenFileName(
                self, i18n.T("開啟 TXT 檔案"), self._remembered_dir("last_open_dir"), i18n.T(OPEN_FILE_FILTER))
        if not path:
            return
        self._ui_state["last_open_dir"] = os.path.dirname(path)
        self.load_file_path(path)

    def _remembered_dir(self, key: str) -> str:
        """上次開檔／匯出的資料夾；已經不在了（隨身碟拔掉、改名）就不用。"""
        folder = self._ui_state.get(key)
        return folder if isinstance(folder, str) and folder and os.path.isdir(folder) else ""

    @action
    def _open_dropped_file(self, paths: list):
        """拖曳到本文卡片（還沒開檔、放置區沒有出現時）：跟拖到視窗其他地方一樣。一次好幾個檔就是合併。"""
        usable = [path for path in paths if openable(path)]
        if not usable:
            dialogs.error(self, "無法載入", NOT_OPENABLE_MESSAGE)
            return
        if len(usable) > 1:
            self.merge_files(usable)
            return
        if self._confirm_discard_changes():
            self.load_file_path(usable[0])

    def _has_document(self) -> bool:
        return not self.editor.document().isEmpty()

    def _show_drop_overlay(self):
        """拖檔案進來：放置區蓋上來，接下來的拖曳都由它處理（沒開檔時只有「開啟檔案」一區）。"""
        (self.drop_overlay if self._has_document() else self.empty_drop_overlay).cover()

    @action
    def _on_overlay_dropped(self, zone: str, paths: list):
        usable = [path for path in paths if openable(path)]
        if not usable:
            dialogs.error(self, "無法載入", NOT_OPENABLE_MESSAGE)
        elif zone == "update":
            if len(usable) > 1:
                dialogs.info(self, "一次一個檔案", "接續更新章節一次比對一個檔案；好幾個章節檔請先合併成一份再比對。")
                return
            self.import_chapter_update(usable[0])
        elif len(usable) > 1:
            self.merge_files(usable)
        elif self._confirm_discard_changes():
            self.load_file_path(usable[0])

    @action
    def merge_files(self, paths: list | None = None):
        """合併多個檔案（每章一個檔）成一份新的本文：照檔名裡的數字排序，可以在視窗裡調整（core/file_merge.py）。"""
        if paths is None:
            with native_dialog():
                paths, _ = QFileDialog.getOpenFileNames(
                    self, i18n.T("合併多個檔案"), self._remembered_dir("last_open_dir"), i18n.T(OPEN_FILE_FILTER))
            if not paths:
                return
            self._ui_state["last_open_dir"] = os.path.dirname(paths[0])
        paths = sorted((path for path in paths if openable(path)), key=natural_key)
        if len(paths) < 2:
            if paths and self._confirm_discard_changes():
                self.load_file_path(paths[0])
            return
        # 合計很大時先問：合成一份之後排版、檢查都跟著變慢（24 MB 的書一鍵排版約 4 秒）
        total = sum(_file_size(path) for path in paths)
        if total > MERGE_WARN_BYTES and not dialogs.confirm(
                self, "檔案很大",
                f"這 {len(paths)} 個檔合計 {total / 1e6:.0f} MB。合併成一份之後，排版、檢查都會很慢，"
                "記憶體也會用很多。確定要合併嗎？"):
            return
        parts, skipped = self._read_merge_parts(paths)
        if parts is None:
            self._show_status("已取消合併")
            return
        if len(parts) < 2:
            names = "\n".join(f"{name}（{reason}）" for name, reason in skipped[:10])
            dialogs.error(self, "無法合併", f"只讀到 {len(parts)} 個檔，沒辦法合併：\n\n{names}")
            return
        dialog = MergeFilesDialog(parts, bool(self._ui_state.get("merge_title_from_name", True)), self, skipped)
        if dialog.exec() != QDialog.DialogCode.Accepted or not self._confirm_discard_changes():
            return
        self._ui_state["merge_title_from_name"] = dialog.result_title_from_name
        text = merge_texts(dialog.result_parts, dialog.result_title_from_name)
        folder = os.path.basename(os.path.dirname(os.path.abspath(dialog.result_parts[0][0])))
        title = extract_filename_metadata(folder)[0] if folder else ""
        self.load_file_path("", merged=(text, i18n.T(f"合併 {len(parts)} 個檔案"), title))

    def _read_merge_parts(self, paths):
        """一個一個讀要合併的檔，有進度條、可以取消（取消時回傳 (None, 略過的)）。讀不到的檔略過、記下原因，
        不整批放棄；編碼不符的詢問可以「後面的檔案也這樣處理」。回傳（[(路徑, 文字)], [(檔名, 原因)]）。"""
        parts, skipped = [], []
        remember: dict = {}
        progress = QProgressDialog(i18n.T("讀取檔案…"), i18n.T("取消"), 0, len(paths), self)
        progress.setWindowTitle(i18n.T("合併多個檔案"))
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)          # 很快讀完的（幾十個小檔）不閃一下進度條
        progress.setAutoClose(False)
        try:
            for index, path in enumerate(paths):
                name = os.path.basename(path)
                progress.setLabelText(i18n.T(f"讀取第 {index + 1}／{len(paths)} 個檔：") + name)
                progress.setValue(index)
                if progress.wasCanceled():
                    return None, skipped
                remember.pop("error", None)
                try:
                    encoding = packaged_encoding(path) or smart_detect_encoding(path)
                    content, _damaged, _encoding = self._read_document(path, encoding, remember)
                except OSError as error:
                    log.warning("開啟 %s 失敗：%r", path, error)
                    skipped.append((name, i18n.T("讀取失敗") + "：" + i18n.T(describe_file_error(error))))
                    continue
                if content is None:
                    # 原因只留第一句（完整的說明是給單獨開檔時的訊息框用的）
                    reason = (i18n.T("讀取失敗") + "：" + remember["error"].splitlines()[0]
                              if "error" in remember else i18n.T("編碼不符，已略過"))
                    skipped.append((name, reason))
                    continue
                content, _boms, _zero_width, _breaks = strip_invisible_chars(content)
                parts.append((path, content))
            progress.setValue(len(paths))
        finally:
            progress.close()
            progress.deleteLater()
        return parts, skipped

    def _show_open_menu(self):
        self.update_chapters_action.setEnabled(self._has_document())
        self.open_menu.popup(self.open_menu_button.mapToGlobal(self.open_menu_button.rect().bottomLeft()))

    def dragEnterEvent(self, event):
        if dropped_paths(event):
            event.acceptProposedAction()
            self._show_drop_overlay()

    def dropEvent(self, event):
        paths = dropped_paths(event)
        if paths:
            event.acceptProposedAction()
            self._open_dropped_file(paths)

    @action
    def load_file_path(self, path: str, encoding: str | None = None, merged: tuple | None = None):
        """merged＝（合併好的文字, 顯示的名稱, 書名）：合併多個檔案（merge_files），path 傳空字串。"""
        packaged = bool(packaged_encoding(path))       # 沒有文字編碼可選（讀出來就是 Unicode）
        if merged is not None:
            # 每個檔讀的時候已經各自解碼、移除過 BOM 與零寬字元
            content, damaged, encoding = merged[0], 0, "utf-8"
            removed_boms = removed_zero_width = line_breaks = 0
        else:
            encoding = packaged_encoding(path) or encoding or smart_detect_encoding(path)
            self._cut_tail_read = False
            try:
                content, damaged, encoding = self._read_document(path, encoding)
            except OSError as error:
                self._report_read_failure(path, error)
                return
            if content is None:
                return
            content, removed_boms, removed_zero_width, line_breaks = strip_invisible_chars(content)

        self.close_find_bar()
        self._drop_line_caches()
        self._resume_previews()
        self.input_file = path
        self.detected_encoding = encoding
        self.raw_lines = content.split("\n")
        self.auto_titles = {}
        self.force_lv1_chapters = set()
        self.force_lv2_chapters = set()
        self.structure_mode = DEFAULT_STRUCTURE_MODE
        self.format_options.structure = DEFAULT_STRUCTURE_MODE
        self.toc_full_labels = {}
        self.chapter_raw_map = {}
        self._pending_line_maps = []
        self._missing_report_active = False
        self._cut_state = None
        self.chapter_panel.clear_report()

        self.metadata_bar.reset()
        self.metadata_bar.set_structure(DEFAULT_STRUCTURE_MODE)
        encoding_choice = next((label for label, codec in ENCODING_CODECS.items() if codec == encoding), "自動")
        self.metadata_bar.set_encoding_choice(encoding_choice)
        # Word、EPUB、PDF 沒有文字編碼可選（讀出來就是 Unicode）
        self.metadata_bar.encoding_combo.setEnabled(not packaged)

        self._history = []
        self._history_position = -1
        self._document_open = True
        self._set_editor_text(content)
        # 換過整份內容之後游標會留在最後一行，剛開檔卻應該從頭看起。
        self.editor.moveCursor(QTextCursor.MoveOperation.Start)

        self._mark_synced(content)
        self._rebuild_toc()
        if merged is not None:
            self.metadata_bar.set_title_if_empty(merged[2])
        else:
            self._autofill_book_metadata()
        if is_epub(path):
            self._fill_epub_metadata()
        try:
            size_mb = os.path.getsize(path) / (1024 * 1024)
        except OSError:      # 讀完之後檔案被移走或改名（合併的沒有檔案）
            size_mb = len(content.encode("utf-8" if packaged else encoding, "replace")) / (1024 * 1024)
        display_name = merged[1] if merged is not None else os.path.basename(path)
        self.metadata_bar.set_filename(display_name, f"{size_mb:.2f} MB")
        self._set_footer_encoding(
            self.detected_encoding.upper() if packaged else
            f"{self.detected_encoding.upper()} · {'LF' if merged is not None else detect_line_ending(path)}")
        status = i18n.T("已載入：") + display_name
        if self._settings_notice:
            status += "；" + i18n.T(self._settings_notice)
            self._settings_notice = ""
        # 會掉字的問題放在目錄上方的提示列（狀態列一閃就過）；其餘只是告知做了什麼，留在狀態列
        warnings = []
        if damaged:
            warnings.append(f"有 {damaged} 個字元無法以 {encoding.upper()} 解碼（顯示為 �），存檔會永久遺失。")
        if merged is None and self._cut_tail_read:
            warnings.append("檔案結尾的最後一個字不完整，已略過；檔案可能沒有下載完整。")
        if not packaged and looks_misdecoded(content):
            warnings.append("文字看起來像亂碼：編碼可能不對，在書籍資料的「讀取編碼」換一種。")
        self._show_file_notice(warnings)
        if removed_boms:
            status += i18n.T(f"；已移除 {removed_boms} 個 BOM 字元")
        if removed_zero_width:
            status += i18n.T(f"；已移除 {removed_zero_width} 個零寬字元")
        if line_breaks:
            status += i18n.T(f"；已將 {line_breaks} 個特殊換行字元換成一般換行")
        if not self.options_panel.current_options(self.structure_mode).reflow_paragraphs \
                and looks_hard_wrapped(self.raw_lines):
            status += i18n.T("；每一行都照固定寬度斷開，排版設定打開「整理段落換行」可以接回完整的段落")
        self._show_status(status, translated=True)
        log.info("載入 %s：%.2f MB、編碼 %s、%d 行、目錄 %d 項（推定卷 %d）、移除 BOM %d 個、零寬字元 %d 個、換行字元 %d 個",
                 display_name, size_mb, encoding, len(self.raw_lines), len(self.chapter_raw_map),
                 len(self.virtual_volume_items), removed_boms, removed_zero_width, line_breaks)
        self._set_document_actions_enabled(True)
        if self._pending_side_panel:
            self._open_pending_side_panel()
        self._checkpoint_document()   # 建立復原歷史的第一步（載入後的初始狀態）
        # 合併出來的本文還沒有檔案：關閉前要提醒匯出
        self._document_dirty = merged is not None
        self._saved_text_hash = hash(content) if merged is None else None
        self._warm_scan_caches()

    def _warm_scan_caches(self):
        """利用空檔分批先算好各種掃描的逐行判斷（core/scan_cache.py），第一次開掃描視窗才不會卡。
        不用背景執行緒：跟畫面搶 Python 的執行權，開檔後第一次畫面反而會慢一秒多。
        每批幾毫秒、開檔後等一下才開始；換了檔案就從新的檔案重來。"""
        self._warm_lines = list(self.raw_lines)
        self._warm_position = 0
        self._warm_phase = 0
        self._warm_timer.start(WARM_START_DELAY_MS)

    def _drop_line_caches(self):
        self._warm_timer.stop()
        self._warm_lines = None
        self._warm_waiters.clear()
        self._hint_after_warm = False
        clear_line_caches()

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

    def _when_warm(self, callback):
        """Run callback once the scan windows' caches are warm; the warming continues right away in idle-time
        chunks, so the window stays usable meanwhile."""
        self._warm_waiters.append(callback)
        self._warm_timer.start(0)

    def _warm_step(self):
        lines = self._warm_lines
        if lines is None:
            return
        if self._warm_position >= len(lines):
            if self._warm_phase == 0:
                waiters, self._warm_waiters = self._warm_waiters, []
                for callback in waiters:
                    callback()
            self._warm_phase += 1
            self._warm_position = 0
            if self._warm_phase >= len(WARM_PHASES):
                self._warm_lines = None
                freeze_line_caches()
                if self._hint_after_warm:
                    self._hint_after_warm = False
                    self._toc_hint_timer.start()
                return
        warm = WARM_PHASES[self._warm_phase]
        # A scan window waiting gets bigger slices (one per 40 ms) so its results come sooner; the window still
        # gets a turn between slices.
        deadline = time.perf_counter() + (WARM_WAITING_SLICE if self._warm_waiters else 0)
        while True:
            end = self._warm_position + WARM_CHUNK_LINES
            warm(lines[self._warm_position:end])
            self._warm_position = end
            if self._warm_position >= len(lines) or time.perf_counter() >= deadline:
                break
        self._warm_timer.start(0)

    def _fill_epub_metadata(self):
        """EPUB 裡寫的書名、作者比檔名可靠：有寫就用它蓋掉從檔名猜的（狀態還是照檔名）。"""
        info = self._epub_info or {}
        if info.get("title"):
            self.metadata_bar.title_input.setText(info["title"])
        if info.get("author"):
            self.metadata_bar.author_input.setText(info["author"])

    def _report_read_failure(self, path: str, error: OSError):
        """讀不到檔（被別的程式佔用、沒有權限、檔案不見了）：說原因和下一步，目前的本文不動。"""
        log.warning("開啟 %s 失敗：%r", path, error)
        dialogs.error(self, "讀取失敗", f"無法開啟檔案：\n{path}\n\n{describe_file_error(error)}")

    def _read_document(self, path: str, encoding: str, remember: dict | None = None):
        """remember：合併好幾個檔時給一個 dict——讀不了的 EPUB、Word 不跳錯誤（記在 remember["error"]，
        呼叫端略過這個檔、最後一起列出），編碼不符的詢問可以「後面的檔案也這樣處理」。"""
        self._epub_info = None
        if is_pdf(path):
            return self._read_pdf_document(path, remember)
        if is_epub(path) or is_docx(path):
            kind = "EPUB" if is_epub(path) else "Word 檔"
            try:
                if is_epub(path):
                    text, self._epub_info = read_epub(path)
                    return text, 0, EPUB_ENCODING
                return read_docx_text(path), 0, WORD_ENCODING
            except (EpubError, DocxError) as error:
                log.warning("讀取%s失敗：%s（%r）", kind, error, error.__cause__)
                if remember is not None:
                    remember["error"] = str(error)
                else:
                    dialogs.error(self, "讀取失敗", f"無法讀取這個 {kind}：\n{path}\n\n{error}")
                return None, 0, encoding
        return self._read_text_document(path, encoding, remember)

    def _read_pdf_document(self, path: str, remember: dict | None = None):
        """要密碼的 PDF 跳輸入框，打錯可以再試。合併好幾個檔時不問密碼（一個一個問會打斷整批），
        記成讀不了、最後一起列出。"""
        password = ""
        while True:
            try:
                text = self._read_pdf_pages(path, password, with_progress=remember is None)
            except PdfPasswordError:
                if remember is not None:
                    remember["error"] = i18n.T("需要密碼，請先單獨開啟這個檔")
                    return None, 0, PDF_ENCODING
                password = dialogs.ask_password(self, os.path.basename(path), wrong=bool(password))
                if password is None:
                    self._show_status("已取消開啟：沒有輸入密碼")
                    return None, 0, PDF_ENCODING
                continue
            except PdfError as error:
                log.warning("讀取 PDF 失敗：%s（%r）", error, error.__cause__)
                if remember is not None:
                    remember["error"] = str(error)
                else:
                    dialogs.error(self, "讀取失敗", f"無法讀取這個 PDF：\n{path}\n\n{error}")
                return None, 0, PDF_ENCODING
            if text is None:
                self._show_status("已取消開啟")
            return text, 0, PDF_ENCODING

    def _read_pdf_pages(self, path: str, password: str, with_progress: bool):
        """PDF 一頁一頁取文字，慢（幾十頁就要幾秒）：有進度條、可以取消（取消回傳 None）。
        合併時外面已經有一個進度條，不再疊一個。"""
        if not with_progress:
            return read_pdf_text(path, password)
        progress = QProgressDialog(i18n.T("讀取 PDF…"), i18n.T("取消"), 0, 0, self)
        progress.setWindowTitle(i18n.T("開啟檔案"))
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)          # 很快讀完的不閃一下進度條
        progress.setAutoClose(False)

        def report(done: int, total: int) -> bool:
            progress.setMaximum(total)
            progress.setValue(done)
            return progress.wasCanceled()

        try:
            return read_pdf_text(path, password, report)
        finally:
            progress.close()
            progress.deleteLater()

    def _read_text_document(self, path: str, encoding: str, remember: dict | None = None):
        """先嚴格解碼；編碼不符時問過使用者才容錯開啟。

        不預設容錯：解不開的位元組會變成「�」，一旦照這樣編輯、匯出，原本
        的字就真的沒了，而且使用者不一定看得出來。回傳（內容, 壞掉的字元數），
        內容為 None 代表使用者選擇不開啟。回傳（內容, 壞字數, 實際用的編碼）：
        解碼失敗時可以直接換一種編碼重讀同一個檔。"""
        while True:
            try:
                return read_text(path, encoding), 0, encoding
            except (UnicodeError, LookupError) as error:
                log.warning("以 %s 嚴格解碼失敗：%s", encoding, error)
                cut_tail = None if isinstance(error, LookupError) else read_text_cut_tail(path, encoding)
            if cut_tail is not None:
                log.warning("檔案結尾有 %d 個位元組不成字，已略過", cut_tail[1])
                self._cut_tail_read = True
                return cut_tail[0], 0, encoding
            choices = [label for label, codec in ENCODING_CODECS.items() if codec != encoding]
            saved = remember.get("decode") if remember is not None else None
            if saved is not None and not (saved.get("action") == "retry"
                                          and ENCODING_CODECS.get(saved.get("label")) == encoding):
                choice, label = saved.get("action"), saved.get("label")      # 前面的檔勾了「後面也這樣處理」
            else:
                decided = {} if remember is not None else None
                choice, label = dialogs.decode_failure(self, os.path.basename(path), encoding, choices, decided)
                if decided:
                    remember["decode"] = decided
            if choice == "retry" and label in ENCODING_CODECS:
                encoding = ENCODING_CODECS[label]
                continue
            if choice != "lossy":
                self._show_status("已取消開啟：編碼可能不符")
                return None, 0, encoding
            try:
                content, damaged = read_text_lossy(path, encoding)
                return content, damaged, encoding
            except (UnicodeError, LookupError) as error:
                dialogs.error(self, "讀取失敗", f"無法以 {encoding.upper()} 讀取檔案：\n{error}")
                return None, 0, encoding

    def _autofill_book_metadata(self):
        """書名／作者／狀態只在還沒填過時才自動帶入，不覆蓋使用者已輸入的值。"""
        if self.metadata_bar.book_title():
            return
        filename_title, filename_author, filename_status = extract_filename_metadata(self.input_file)
        self.metadata_bar.set_title_if_empty(filename_title)
        self.metadata_bar.set_author_if_empty(filename_author)
        if not self.metadata_bar.author():
            intro_author = extract_author_from_intro(self.raw_lines)
            self.metadata_bar.set_author_if_empty(intro_author)
        self.metadata_bar.set_status(filename_status)

    @action
    def _on_structure_changed(self, value: str):
        if not (self.input_file or self._has_document()):    # 合併檔沒有原檔路徑，一樣要能換結構
            return
        self.structure_mode = value
        self.format_options.structure = value
        self.rescan_toc()

    @action
    def _on_encoding_changed(self, choice: str):
        """換編碼＝整份重新讀檔，會丟掉目前的修改，所以要先問過。"""
        if not self.input_file:
            return
        if self._confirm_discard_changes():
            encoding = smart_detect_encoding(self.input_file) if choice == "自動" else ENCODING_CODECS[choice]
            self.load_file_path(self.input_file, encoding=encoding)
        # 沒有換成（使用者取消、檔案讀不到、編碼不符選了不開）：下拉選單要轉回原本的編碼，
        # 不然顯示的跟實際讀的不一致。有換成時這裡得到的就是新的編碼。
        current = next((label for label, codec in ENCODING_CODECS.items()
                        if codec == self.detected_encoding), "自動")
        self.metadata_bar.set_encoding_choice(current)

    def _set_editor_text(self, text: str, map_row=None):
        """換掉整份內容（行距一起套，避免分兩階段變化）。

        map_row：舊行號 → 新行號。有給就把游標與畫面最上面那一行放回原本的內容上，
        不然整份替換後游標會跑到最後一行；"diff" 表示比對新舊兩版自己算。"""
        if map_row is not None and self._typing_checkpoint_timer.isActive() and not self._restoring_history:
            # 剛打的字還沒存成一步：先存起來，這次整份替換（全部取代、工具視窗…）才是獨立的一步，
            # 復原時不會連打的字一起退掉。
            self._checkpoint_document()
        view = old_lines = None
        if map_row is not None and self.editor.document().characterCount() > 1:
            view = self._capture_view()
            if map_row == "diff":
                old_lines = self.editor.toPlainText().split("\n")
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.select(QTextCursor.SelectionType.Document)
        block_format = QTextBlockFormat()
        block_format.setLineHeight(150, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.mergeBlockFormat(block_format)
        cursor.endEditBlock()
        if view is not None:
            if map_row == "diff":
                map_row = _diff_line_mapper(_line_opcodes(old_lines, text.split("\n")))
            self._restore_view(view, map_row)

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
        if self._applying_formats:
            return          # 只是套標題粗體／隱藏標記，正文一個字都沒變
        self._text_version += 1
        self._document_dirty = True
        if not self._document_open and not self._restoring_history:
            # 等這次輸入結束再建立：建目錄會套標題格式，不能在文字變動的通知裡改文件
            QTimer.singleShot(0, self._start_untitled_document)
        if self.find_bar.isVisible():
            # 搜尋結果記的是字元位置，正文一變就全部作廢，不能再拿去取代。
            self.find_bar.invalidate()
        if self.review_bar.marking():
            self._mark_timer.start(MARK_SCAN_DELAY_MS)   # 停一下才在背景重掃，不是每打一個字就掃
        if self._restoring_history:
            return
        self._typing_checkpoint_timer.start(TYPING_CHECKPOINT_DELAY_MS)
        self._update_history_buttons()

    def _start_untitled_document(self):
        """沒開檔時在本文區打字或貼上：當成未命名的新文件（跟記事本、Word 一樣），目錄、排版、匯出都能用。
        跟合併出來的本文一樣沒有原檔路徑，關閉前會提醒匯出。"""
        if self._document_open or not self._has_document():
            return
        self._document_open = True
        self.input_file = ""
        self.detected_encoding = "utf-8"
        self._epub_info = None
        self._cut_tail_read = False
        # 從網頁貼來的文字常帶 BOM、零寬字元：跟開檔一樣先拿掉
        text = self.editor.toPlainText()
        clean, removed_boms, removed_zero_width, _breaks = strip_invisible_chars(text)
        if clean != text:
            self._set_editor_text(clean)
            self.editor.moveCursor(QTextCursor.MoveOperation.End)
        self._sync_raw_lines()
        self._rebuild_toc()
        self._autofill_book_metadata()
        self.metadata_bar.set_filename(i18n.T("未命名"))
        self.metadata_bar.encoding_combo.setEnabled(False)     # 沒有檔案可以換編碼重讀
        self._set_footer_encoding("UTF-8 · LF")
        self._show_file_notice([])
        status = i18n.T("已建立新文件")
        if removed_boms:
            status += i18n.T(f"；已移除 {removed_boms} 個 BOM 字元")
        if removed_zero_width:
            status += i18n.T(f"；已移除 {removed_zero_width} 個零寬字元")
        self._show_status(status, translated=True)
        self._set_document_actions_enabled(True)
        if self._pending_side_panel:
            self._open_pending_side_panel()
        self._document_dirty = True
        self._saved_text_hash = None
        self._warm_scan_caches()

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
            self._show_status("沒有上一步了" if direction < 0 else "沒有下一步了")
            return
        self._restore_state(self._history[target])
        self._history_position = target
        self._update_history_buttons()
        self._show_status("已回到上一步" if direction < 0 else "已重做下一步")

    def _on_editor_zoom(self, step: int):
        """Ctrl＋滾輪：本文字級每格 10%，範圍 50%～300%；只影響顯示。"""
        zoom = 100 if step == 0 else min(EDITOR_ZOOM_MAX, max(EDITOR_ZOOM_MIN, self._editor_zoom + step * 10))
        if zoom == self._editor_zoom:
            return
        self._editor_zoom = zoom
        self._apply_editor_style()
        self.zoom_label.setText(f"{zoom}%")
        self._update_zoom_buttons()
        self._format_refresh_timer.start()

    def _update_zoom_buttons(self):
        self.zoom_out_button.setEnabled(self._editor_zoom > EDITOR_ZOOM_MIN)
        self.zoom_in_button.setEnabled(self._editor_zoom < EDITOR_ZOOM_MAX)

    def _set_footer_encoding(self, text: str):
        self.encoding_footer_label.setText(text)
        self.encoding_footer_label.setVisible(bool(text))
        self.footer_divider.setVisible(bool(text))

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
        """本文的字級與文字選取色。

        字級是整份樣式表的 * 規則給的，對元件呼叫 setFont／zoomIn 會被樣式表
        蓋掉；只有元件自己的樣式表比全域的優先，所以用這個方式改。

        文字反白一律是搜尋「目前這一筆」的橘色：搜尋、從對話框跳到某一行、
        平常用滑鼠選字，看起來都是同一種反白。"""
        tokens = self.tokens
        rules = [f"font-size: {round(EDITOR_BASE_FONT_PX * self._editor_zoom / 100)}px;",
                 f"selection-background-color: {tokens.find_current_bg};",
                 f"selection-color: {tokens.text};"]
        self.editor.setStyleSheet(" ".join(rules))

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
        self.cursor_position_label.setText(i18n.T("第 {line} 行 · 第 {column} 欄").format(
            line=cursor.blockNumber() + 1, column=cursor.positionInBlock() + 1))
        self._update_breadcrumb(cursor.blockNumber())

    @action
    def _on_whitespace_toggled(self, enabled: bool):
        """內容檢查卡片的「顯示內文空格」；狀態列說明只在使用者自己切換時顯示（clicked）。"""
        self.editor.set_show_whitespace(enabled)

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

    @action
    def _on_language_toggled(self, simplified: bool):
        """只換介面文字，不動本文與目錄；匯出檔名的繁簡預設跟著換，仍可在
        「書籍資料」裡另外指定。"""
        i18n.set_simplified(simplified)
        i18n.install_qt_translation(QApplication.instance())
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible() or widget is self:
                i18n.retranslate(widget)
        if not self._filename_script_chosen:
            self.filename_script = SCRIPT_SIMP if simplified else SCRIPT_TRAD
        self.metadata_bar.refresh_language()
        self.chapter_panel.refresh_language()
        self._update_cursor_position_label()
        self._style_virtual_volumes()
        self._show_status("介面已切換為簡體" if simplified else "介面已切換為繁體")

    def open_log_folder(self):
        """Ctrl+Shift+L：打開記錄檔資料夾（回報問題時附上 app.log、faults.log）。"""
        app_log.LOG_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_log.LOG_DIR)))

    def _show_unhandled_error(self, summary: str):
        """程式內部錯誤：記錄檔已經寫好了，這裡只告訴使用者去哪裡找。"""
        box = QMessageBox(QMessageBox.Icon.Critical, i18n.T("發生未預期的錯誤"),
                          i18n.T("剛才的操作沒有完成，詳細內容已寫入記錄檔：\n")
                          + f"{app_log.LOG_FILE}\n\n{summary}", parent=self)
        open_button = box.addButton(i18n.T("開啟記錄檔資料夾"), QMessageBox.ButtonRole.ActionRole)
        # 沒有「取消」類的按鈕時 Qt 不知道 Esc、✕ 要按哪一顆，兩個都會沒反應
        box.setEscapeButton(box.addButton(i18n.T("確定"), QMessageBox.ButtonRole.AcceptRole))
        box.exec()
        if box.clickedButton() is open_button:
            self.open_log_folder()

    def _show_status(self, message: str, *, translated: bool = False):
        """狀態列訊息一律經過這裡，才會跟著介面切換繁簡。"""
        self.statusBar().showMessage(message if translated else i18n.T(message))

    def _update_breadcrumb(self, line_number: int):
        """本文卡片標題列最右邊顯示游標目前落在哪一卷／哪一章。"""
        position = bisect.bisect_right(self._breadcrumb_rows, line_number + 1) - 1
        current = self._breadcrumb_items[position] if position >= 0 else None
        if current is self._breadcrumb_current:
            return          # 還在同一章，連文字都不用重設
        self._breadcrumb_current = current
        if current is None:
            self.breadcrumb_label.setText("")
            return
        names = []
        node = current
        while node is not None:
            names.insert(0, self.toc_full_labels.get(node, node.text(0)))
            node = node.parent()
        self.breadcrumb_label.setText(" / ".join(names))

    def _reveal_current_chapter(self):
        """目錄裡選到游標所在的那一章、捲到看得見；目錄過期就先重建。"""
        self._ensure_toc_current()
        self._breadcrumb_current = None
        self._update_breadcrumb(self.editor.textCursor().blockNumber())
        item = self._breadcrumb_current
        if item is None:
            return
        self.tree.clearSelection()
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item, QTreeWidget.ScrollHint.PositionAtCenter)
        self._show_status(i18n.T("目錄已選到：") + self.toc_full_labels.get(item, item.text(0)), translated=True)

    @action
    def save_file_as(self, *, strip_markers: bool | None = None, whole_txt: bool = False):
        """匯出 TXT（匯出設定選 EPUB 時匯出 EPUB）。strip_markers 為 None 時照「匯出時移除章節標記」的設定。
        只能用名稱傳：按鈕的 clicked 會帶一個 checked=False 進來，當成位置參數就蓋掉設定了。"""
        content = self.editor.toPlainText()
        if not content.strip():
            return False
        if self.export_format == "EPUB" and not whole_txt:
            return self._export_epub()
        if self.export_split and not whole_txt:
            return self._export_split(strip_markers)
        default_name = self._suggest_export_filename()
        # 上次匯出的資料夾；還沒匯出過就放在原檔旁邊
        folder = (self._remembered_dir("last_export_dir")
                  or (os.path.dirname(self.input_file) if self.input_file else "")
                  or self._remembered_dir("last_open_dir"))
        with native_dialog():
            path, _ = QFileDialog.getSaveFileName(self, i18n.T("另存新檔"),
                                                  os.path.join(folder, default_name) if folder else default_name,
                                                  i18n.T("文字檔 (*.txt)"))
        if not path:
            return False
        stripped = 0
        if self._strip_markers_on_export if strip_markers is None else strip_markers:
            content, stripped = strip_export_markers(content)
        try:
            # 寫暫存檔、成功才取代目標檔：中途失敗時原本的檔案不會被清空。
            # 加 BOM：沒有 BOM 的 UTF-8，Windows 檔案總管的預覽、舊版記事本會當成系統編碼（Big5）顯示成亂碼
            write_text_atomic(path, content, encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            log.warning("寫入 %s 失敗：%r", path, error)
            dialogs.error(self, "存檔失敗", f"無法寫入檔案：\n{path}\n\n"
                          f"{describe_file_error(error, writing=True)}\n\n原本的檔案沒有被更動。")
            return False
        self._ui_state["last_export_dir"] = os.path.dirname(path)
        if stripped:
            # 寫出去的內容跟編輯器裡的不一樣（少了標記），所以這次不算「已存檔」：
            # 關閉前還是會提醒一次，要留住目錄狀態的話可以再存一份沒移除的。
            note = i18n.T("（已移除 %d 個章節標記，這份檔案重新開啟時不會保留手動調整過的"
                          "目錄；本文仍算未存檔）")
            self._show_status(i18n.T("已匯出：") + path + note % stripped + self._offer_old_file_cleanup(path),
                              translated=True)
            return True
        self._document_dirty = False
        self._saved_text_hash = hash(content)
        self._show_status(i18n.T("已匯出：") + path + self._offer_old_file_cleanup(path), translated=True)
        return True

    def _set_export_format(self, export_format):
        """匯出設定的「匯出格式」；工具列的匯出按鈕跟著寫「匯出 TXT／匯出 EPUB」。"""
        self.export_format = export_format if export_format in ("TXT", "EPUB") else "TXT"
        if self.export_format != "TXT":
            self.export_split = False
        label = f"匯出 {self.export_format}"
        i18n.set_text(self.save_button, label)
        if self._toolbar_compact:
            self.save_button.setToolTip(self.save_button.text() + "（Ctrl+S）")

    def _epub_sections(self):
        """目錄的每一項一段：（EpubSection 清單, 第一個目錄項目之前的行）。卷底下的章縮一層。"""
        def depth_of(item):
            depth, parent = 0, item.parent()
            while parent is not None:
                depth += 1
                parent = parent.parent()
            return depth

        # 卷和它的第一章寫在同一行時兩個節點同一個行號：卷排前面、正文歸給章，
        # 標題各用目錄上的名稱（整行原文是「卷＋章」，兩段都寫它就重複了）
        entries = sorted(((row, depth_of(item), item) for item, row in self.chapter_raw_map.items()
                          if 0 <= row < len(self.raw_lines)), key=lambda entry: entry[:2])
        shared = {row for row, count in Counter(entry[0] for entry in entries).items() if count > 1}
        sections = []
        for position, (row, depth, item) in enumerate(entries):
            end = entries[position + 1][0] if position + 1 < len(entries) else len(self.raw_lines)
            title = "" if row in shared else strip_persistent_title_marker(self.raw_lines[row].strip())[0]
            body, _count = strip_export_markers("\n".join(self.raw_lines[row + 1:end]))
            sections.append(EpubSection(title or self.toc_full_labels.get(item, item.text(0)), depth,
                                        body.split("\n") if end > row else []))
        front_end = entries[0][0] if entries else len(self.raw_lines)
        front, _count = strip_export_markers("\n".join(self.raw_lines[:front_end]))
        return sections, front.split("\n")

    def _epub_cover_png(self, title: str, author: str) -> bytes:
        """沒有封面圖時的文字封面：書名、作者置中。"""
        image = QImage(900, 1200, QImage.Format.Format_RGB32)
        image.fill(QColor("#F4F4F2"))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        family = self.font().family()
        painter.setPen(QColor("#222222"))
        painter.setFont(QFont(family, 60, QFont.Weight.Bold))
        flags = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter) | int(Qt.TextFlag.TextWordWrap)
        painter.drawText(QRect(90, 260, 720, 460), flags, title)
        if author:
            painter.setPen(QColor("#555555"))
            painter.setFont(QFont(family, 30))
            painter.drawText(QRect(90, 780, 720, 160), flags, author)
        painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(buffer.data())

    def _export_epub(self) -> bool:
        """匯出 EPUB：目錄照本程式的目錄，書名、作者照書籍資料，封面是文字封面（core/epub_writer.py）。
        不算「已存檔」：本文還是 TXT 的形式，關閉前照常提醒。"""
        self._sync_raw_lines()
        self._ensure_toc_current()
        default_name = os.path.splitext(self._suggest_export_filename())[0] + ".epub"
        folder = (self._remembered_dir("last_export_dir")
                  or (os.path.dirname(self.input_file) if self.input_file else "")
                  or self._remembered_dir("last_open_dir"))
        with native_dialog():
            path, _ = QFileDialog.getSaveFileName(self, i18n.T("另存新檔"),
                                                  os.path.join(folder, default_name) if folder else default_name,
                                                  i18n.T("EPUB 電子書 (*.epub)"))
        if not path:
            return False
        if not path.lower().endswith(".epub"):
            path += ".epub"
        sections, front = self._epub_sections()
        title = self.metadata_bar.book_title() or os.path.splitext(os.path.basename(path))[0]
        author = self.metadata_bar.author()
        language = "zh-Hans" if dominant_script(self.raw_lines) == "simp" else "zh-Hant"
        try:
            build_epub(path, title, author, sections, front, self._epub_cover_png(title, author), language)
        except OSError as error:
            log.warning("寫入 %s 失敗：%r", path, error)
            dialogs.error(self, "存檔失敗", f"無法寫入檔案：\n{path}\n\n"
                          f"{describe_file_error(error, writing=True)}\n\n原本的檔案沒有被更動。")
            return False
        self._ui_state["last_export_dir"] = os.path.dirname(path)
        self._show_status(i18n.T("已匯出：") + path + i18n.T(f"（EPUB，目錄 {len(sections)} 項）"), translated=True)
        return True

    def _export_split(self, strip_markers: bool | None = None) -> bool:
        """匯出方式「每章一個檔」：目錄的每一項存成一個 TXT，放進一個以匯出檔名命名的資料夾
        （core/file_split.py）。不算「已存檔」，也不問要不要移除舊檔。"""
        self._sync_raw_lines()
        self._ensure_toc_current()
        start = (self._remembered_dir("last_export_dir")
                 or (os.path.dirname(self.input_file) if self.input_file else "")
                 or self._remembered_dir("last_open_dir"))
        with native_dialog():
            parent = QFileDialog.getExistingDirectory(self, i18n.T("選擇要放資料夾的位置"), start)
        if not parent:
            return False
        folder = os.path.join(parent, os.path.splitext(self._suggest_export_filename())[0])
        sections = split_sections(self.raw_lines, self.chapter_raw_map.values())
        names = section_filenames([title for title, _body in sections])
        existing = [name for name in names if os.path.exists(os.path.join(folder, name))]
        if existing and not dialogs.confirm(
                self, "資料夾裡已經有同名的檔案",
                f"「{os.path.basename(folder)}」裡已經有 {len(existing)} 個同名的檔案，要取代嗎？"):
            return False
        strip = self._strip_markers_on_export if strip_markers is None else strip_markers
        try:
            os.makedirs(folder, exist_ok=True)
            for name, (_title, body) in zip(names, sections):
                content = "\n".join(body)
                if strip:
                    content, _count = strip_export_markers(content)
                write_text_atomic(os.path.join(folder, name), content, encoding="utf-8-sig")
        except (OSError, UnicodeError) as error:
            log.warning("寫入 %s 失敗：%r", folder, error)
            dialogs.error(self, "存檔失敗", f"無法寫入檔案：\n{folder}\n\n{describe_file_error(error, writing=True)}")
            return False
        self._ui_state["last_export_dir"] = parent
        self._show_status(i18n.T(f"已匯出 {len(names)} 個檔案到：") + folder, translated=True)
        return True

    def _offer_old_file_cleanup(self, new_path: str) -> str:
        """匯出後：資料夾裡同一本書的舊檔（檔名的書名、作者一樣）、剛才開啟的檔案，問過才移到資源回收筒。
        回傳要接在狀態列後面的說明（沒做什麼就是空字串）。"""
        if not self._ask_old_files_on_export:
            return ""
        title, author, _status = extract_filename_metadata(new_path)
        title = self.metadata_bar.book_title() or title
        author = self.metadata_bar.author() or author
        opened = self.input_file if self.input_file and os.path.isfile(self.input_file) else None
        same_path = lambda a, b: os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
        files = []
        for path, same_author in same_book_files(os.path.dirname(new_path), title, author, exclude=[new_path]):
            is_opened = opened is not None and same_path(path, opened)
            files.append((path, "剛才開啟的檔案" if is_opened else "", same_author))
        # 只看匯出的資料夾：開的檔案在別的地方（下載資料夾的原檔）不問，不然每次匯出到別的資料夾都會跳出來
        if not files:
            return ""
        dialog = OldFilesDialog(os.path.basename(new_path), files, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return ""
        moved, failed = [], []
        for path in dialog.chosen():
            (moved if old_files_dialog.move_to_trash(path) else failed).append(path)
        if opened and any(same_path(path, opened) for path in moved):
            # 開的那個檔已經丟進資源回收筒：之後就當成開的是剛匯出的新檔
            self.input_file = new_path
            try:
                size_mb = os.path.getsize(new_path) / (1024 * 1024)
            except OSError:
                size_mb = 0.0
            self.metadata_bar.set_filename(os.path.basename(new_path), f"{size_mb:.2f} MB")
        if failed:
            dialogs.error(self, "無法移到資源回收筒", "這些檔案沒有移動：\n" + "\n".join(failed))
        return i18n.T(f"；已把 {len(moved)} 個舊檔移到資源回收筒") if moved else ""

    def _filename_fields(self) -> dict:
        """匯出檔名的變數：書籍資料的欄位，加上目錄裡的卷數與番外章數
        （章名有「番外」、或放在名稱有「番外」的卷底下的章都算）。"""
        self._current_toc()
        extra = volumes = 0
        for item, record in self.chapter_records.items():
            if record.get("kind") == "volume":
                volumes += 1
            elif record.get("kind") == "chapter":
                parent = item.parent()
                parent_title = self.chapter_records.get(parent, {}).get("title", "") if parent is not None else ""
                if record.get("prefix") == "番外" or "番外" in record.get("title", "") or "番外" in parent_title:
                    extra += 1
        bar = self.metadata_bar
        return filename_fields(bar.book_title(), bar.author(), bar.status(), bar.last_vol_text(),
                               bar.last_ch_text(), extra, volumes, self._filename_missing())

    def _filename_missing(self) -> str:
        """檔名的缺章：跟「檢查章節」同一份結果（照缺章檢查範圍）。合集不寫（分不清是哪一部）；
        節、自訂特殊標題各自的編號不算。每卷重新數的書帶卷號，章號全書不重複的只寫章號。"""
        groups = group_formal_chapters(
            self.chapter_records, lambda node: node.parent(),
            lambda node: self.toc_full_labels.get(node, node.text(0)))
        if any(group["work"] is not None for group in groups):
            return ""
        found, seen, repeated = [], set(), False
        for group, report in zip(groups, self._find_collection_missing_from_toc()):
            record = self.chapter_records[group["nodes"][0]]
            if record.get("special") or group["label"].endswith("（節）"):
                continue
            repeated = repeated or not seen.isdisjoint(group["numbers"])
            seen.update(group["numbers"])
            if report["missing_ranges"]:
                found.append((self._filename_volume(group), report["missing_ranges"]))
        return missing_text([(volume if repeated else "", ranges) for volume, ranges in found])

    @staticmethod
    def _filename_volume(group) -> str:
        """缺章前面的卷：「第二卷 山路」「卷二」都寫成「第2卷」（單位照原本的）；卷沒有號碼（上卷）就照原字寫。"""
        if group["label"] == "全書":
            return ""
        name = (group["label"].split(" / ")[-1].split() or [""])[0]
        number = filename_number(name)
        if not number.isdigit():
            return name
        return f"第{number}{next((char for char in name if char in '卷部篇集季'), '卷')}"

    def _suggest_export_filename(self) -> str:
        if not self.metadata_bar.book_title():
            if not self.input_file:
                return "未命名.txt"
            # 開的是 Word 檔也存成 TXT
            return os.path.splitext(os.path.basename(self.input_file))[0] + ".txt"
        template = filename_template_for(self.metadata_bar.status(), self.filename_ongoing, self.filename_completed)
        return convert_script(build_smart_filename(self._filename_fields(), template), self.filename_script)

    def _current_toc(self):
        """大檔打字後目錄不會自己更新：要拿目錄算東西（檔名的最新章、缺章）之前先更新。"""
        if self.raw_lines:
            self._sync_raw_lines()
            self._ensure_toc_current()

    @action
    def open_filename_dialog(self):
        dialog = FilenameDialog(self.filename_ongoing, self.filename_completed, self.filename_script,
                                self._filename_fields(), self.metadata_bar.status(), self,
                                strip_markers=self._strip_markers_on_export,
                                ask_old_files=self._ask_old_files_on_export, export_format=self.export_format,
                                split_chapters=self.export_split)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ask_old_files_on_export = dialog.result_ask_old_files
        self.filename_ongoing, self.filename_completed = dialog.result_ongoing, dialog.result_completed
        if dialog.result_script != self.filename_script:
            self.filename_script, self._filename_script_chosen = dialog.result_script, True
        self._strip_markers_on_export = dialog.result_strip_markers
        self._set_export_format(dialog.result_format)
        self.export_split = dialog.result_split
        name = self._suggest_export_filename()
        if self.export_format == "EPUB":
            name = os.path.splitext(name)[0] + ".epub"
        elif self.export_split:
            name = i18n.T("資料夾「") + os.path.splitext(name)[0] + i18n.T("」，每章一個檔")
        self._show_status(i18n.T(f"匯出格式：{self.export_format}；") + i18n.T("匯出檔名：") + name
                          + i18n.T("；匯出時移除章節標記" if self._strip_markers_on_export else "；匯出時保留章節標記"),
                          translated=True)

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

    @action
    def clear_all(self):
        """關閉檔案（檔名旁的「關閉檔案」）：清掉目前的本文與所有章節標記狀態，回到剛啟動時的樣子。

        復原歷史整個重設（不是疊加一筆「關閉後」的快照）：
        關閉之後沒有「上一步」可以復原，這是刻意的——關閉前的內容已經
        用「另存新檔」或原始檔案保住了，不需要靠復原堆疊撐著。
        """
        if not self._document_open and not self.editor.toPlainText().strip():
            return
        if self._document_dirty:
            if not self._confirm_discard_changes():
                return
        elif not dialogs.confirm(self, "關閉檔案", "確定要關閉目前的檔案嗎？本文與目錄都會清掉，不能用上一步復原。"):
            return
        self.close_find_bar()
        self.stop_review()
        self._drop_line_caches()
        self._document_open = False
        self.input_file = ""
        self.raw_lines = [""]
        self.chapter_index_map = {}
        self.chapter_raw_map = {}
        self.chapter_records = {}
        self.toc_boundary_map = {}
        self.auto_titles = {}
        self.force_lv1_chapters = set()
        self.force_lv2_chapters = set()
        self.tree.clear()
        self._cut_state = None
        self._breadcrumb_rows = []
        self._breadcrumb_items = []
        self._breadcrumb_current = None
        self._mark_synced("")
        self.virtual_volume_items = {}
        self.split_volume_items = set()
        self.part_separator_items = set()
        self.part_volume_items = set()
        self.merged_titles = {}
        self.merged_title_items = set()
        self.absorbed_titles = {}
        self.absorbed_title_items = set()
        self._missing_report_active = False
        self.chapter_panel.clear_report()
        self._set_editor_text("")
        self.toc_full_labels = {}
        self.toc_compact_labels = {}
        self._pending_line_maps = []
        self.metadata_bar.reset()
        self.breadcrumb_label.setText("")
        self._set_footer_encoding("")
        self._history = []
        self._history_position = -1
        self._checkpoint_document()
        self._document_dirty = False
        self._saved_text_hash = hash("")
        self._set_document_actions_enabled(False)
        self._show_status("已關閉檔案，可以重新開啟檔案")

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
        result = build_document_structure(ctx, apply_format=False, write_text=False)
        self._populate_tree(result)
        self._toc_rebuild_seconds = time.perf_counter() - started
        self._warn_timed_out_rules()

    def _refresh_toc_after_typing(self):
        """打字停下來：重建目錄夠快的書順便更新目錄，打了新的標題不用按重新掃描。
        重建要比較久的大檔照舊等用到目錄時才重建（_ensure_toc_current），打字才不會一停就卡一下。"""
        if (self._toc_text_version != self._text_version and not self._restoring_history
                and self._toc_rebuild_seconds <= AUTO_TOC_REFRESH_SECONDS):
            self._rebuild_toc()

    def _warn_timed_out_rules(self):
        """自訂規則的正則在期限內跑不完：這次開啟期間已停用，告訴使用者是哪一條。"""
        names = pop_timed_out_rules()
        if names:
            self._show_status(f"自己寫的章節規則「{'、'.join(names)}」執行太久，已暫停使用；"
                              "請到「辨識章節」修改寫法")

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
                self.tree.setCurrentItem(current)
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
    def _populate_tree(self, result, rescan_marks: bool = True):
        """rescan_marks=False：這份目錄是字色標示的背景掃描一起辨識的，掃描結果已經照它排除標題行。"""
        self._toc_fold_timer.start()
        old_title_rows = set(self.chapter_raw_map.values())
        view = self._capture_tree_view() if self.toc_full_labels else None
        self.tree.clear()
        node_map = {}

        def populate(src_parent, dst_parent):
            for child in result.tree.get_children(src_parent):
                item = QTreeWidgetItem([result.tree.item(child, "text")])
                if dst_parent is None:
                    self.tree.addTopLevelItem(item)
                else:
                    dst_parent.addChild(item)
                item.setExpanded(bool(result.tree.item(child, "open")))
                node_map[child] = item
                populate(child, item)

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
        self.toc_boundary_map = dict(self.chapter_index_map)

        self._toc_text_version = self._text_version
        if set(self.chapter_raw_map.values()) != old_title_rows:
            self._outline_generation += 1
            if rescan_marks and self.review_bar.marking():
                self._schedule_mark_scan(0)
        # 麵包屑要靠「行號 → 章節」查表；先排好序，游標移動時就只要二分搜尋，
        # 不必每次掃過全部章節。
        self._breadcrumb_rows = sorted(self.chapter_index_map.values())
        rows_to_item: dict = {}
        for item, row in self.chapter_index_map.items():
            # 同一行有卷有章時用最深的那個（章）：麵包屑本來就會帶出上層的卷。
            current = rows_to_item.get(row)
            if current is None or _tree_depth(item) > _tree_depth(current):
                rows_to_item[row] = item
        self._breadcrumb_items = [rows_to_item[row] for row in self._breadcrumb_rows]
        self._breadcrumb_current = None
        self.breadcrumb_label.setText("")
        self.toc_full_labels = {item: item.text(0) for item in node_map.values()}
        self.toc_compact_labels = {item: short_toc_label(label) for item, label in self.toc_full_labels.items()}
        self._apply_toc_label_mode()
        self._pending_line_maps = []
        if view is not None:
            self._restore_tree_view(view)
        self._apply_title_formats()
        self._apply_merge_preview()
        self._style_virtual_volumes()
        self._style_cut_items()
        self.metadata_bar.set_last_found(result.last_found_vol, result.last_found_ch,
                                         force=self._force_last_found)
        if self._missing_report_active:
            self._refresh_missing_report()
        # 目錄剛重建，行號跟本文一致；麵包屑照游標現在的位置重新顯示一次，
        # 不然改了章名、刪了章節之後還是舊的字，要移動游標才會更新。
        self._update_breadcrumb(self.editor.textCursor().blockNumber())
        self._toc_hint_timer.start()

    def _update_toc_hint(self):
        """目錄卡片上面的提示，按一下把漏掉的章節收進來：
        目錄沒有卷——本文有連號的「卷一 卷名」（不帶「第」），加成組合；
        目錄是空的或太稀——本文裡最多的一種常用寫法（高信心的可疑章節至少 3 行、目錄章數的五倍），
        加成辨識章節的組合；
        後半本換了寫法——最後一章之後的常用寫法章號接著往下數，一樣加成組合；接不上號、但後面還有
        一大段、裡面有同一種寫法的可疑章節（「2-1」這種沒有內建組合的），打開可疑章節；
        書中間換了寫法——目錄章號缺的那一段在本文是另一種常用寫法，加成組合。"""
        self._toc_hint_template = None
        self._toc_hint_format = None
        if not any(line.strip() for line in self.raw_lines):
            for bar in (self.file_notice, self.preview_bar, self.toc_hint, self.order_hint):
                bar.hide()
            return
        self._update_preview_bar()
        self._update_order_hint()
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
        self._toc_hint_notice = f"{self._book_key()}|hint|{self._toc_hint_template or self._toc_hint_format}"
        if text is None or self._toc_notice_dismissed(self._toc_hint_notice):
            self.toc_hint.hide()
            return
        i18n.set_text(self.toc_hint_label, text)
        i18n.set_text(self.toc_hint_button, "查看可疑章節" if self._toc_hint_format else "加入辨識章節")
        self.toc_hint.show()

    def _update_preview_bar(self):
        """章節管理的預覽開關開著：目錄上方寫出預覽了什麼，套用到本文、取消預覽都在這裡。"""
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
        self._show_status("已取消這本書的預覽；開下一本書時照原本的開關預覽")

    def _resume_previews(self):
        """換書：取消預覽時暫時關掉的開關恢復（不重建目錄：開檔接著就會建）。"""
        if self._suspended_previews is None:
            return
        self._merge_titles, self._infer_volumes = self._suspended_previews
        self._suspended_previews = None
        self.chapter_panel.set_merge_titles(self._merge_titles)
        self.chapter_panel.set_infer_volumes(self._infer_volumes)

    def _update_order_hint(self):
        """有章放錯位置時，目錄上方提示「依章號重排」（跟缺章檢查的「順序錯亂」同一套判斷）。"""
        numbers = sorted({move["number"] for result in self._find_collection_missing_from_toc()
                          for move in result["misplaced_moves"]}) if self.chapter_records else []
        self._order_hint_notice = f"{self._book_key()}|order|{','.join(map(str, numbers))}"
        if not numbers or self._toc_notice_dismissed(self._order_hint_notice):
            self.order_hint.hide()
            return
        shown = "、".join(map(str, numbers[:5]))
        text = (f"第 {shown} 章的位置跟章號對不上" if len(numbers) <= 5
                else f"第 {shown} 章等 {len(numbers)} 章的位置跟章號對不上")
        i18n.set_text(self.order_hint.label, text)
        self.order_hint.show()

    def _book_key(self) -> str:
        """「這本書不再提示」記在哪本書名下：有書名用書名（接續更新後檔名會換），沒有就用檔名。"""
        return self.metadata_bar.title_input.text().strip() or os.path.basename(self.input_file or "")

    def _show_file_notice(self, warnings: list):
        """開檔後的警告（沒有就收起來）。按 ✕ 之後同一本書、同樣的警告不再顯示。"""
        self._file_notice_key = f"{self._book_key()}|file|{'|'.join(warnings)}" if warnings else None
        if not warnings or self._toc_notice_dismissed(self._file_notice_key):
            self.file_notice.hide()
            return
        i18n.set_text(self.file_notice.label, "".join(warnings))
        self.file_notice.show()

    def _toc_notice_dismissed(self, key: str) -> bool:
        return key in self._ui_state.get("dismissed_toc_notices", [])

    def _dismiss_toc_notice(self, key):
        if not key:
            return
        kept = [item for item in self._ui_state.get("dismissed_toc_notices", []) if item != key]
        self._ui_state["dismissed_toc_notices"] = (kept + [key])[-200:]
        self._show_status("這本書不再顯示這個提示")

    def _handled_title_rows(self) -> set:
        """目錄裡的標題，加上「自動合併標題」預覽合併掉的那幾行：找「像標題卻不在目錄」的行（可疑章節、
        缺章報告的「沒被認成章節」、目錄上方的提示）時都不算，不然合併掉的網站編號「第40章」會被當成漏掉的章。"""
        return set(self.chapter_raw_map.values()) | set(self.absorbed_titles)

    def _toc_looks_sparse(self, known) -> bool:
        return len(known) <= 5 or len(self.raw_lines) > 400 * len(known)

    def _find_toc_hint(self):
        """（提示文字, 要加的內建組合, 要看的可疑章節格式）；沒有要提示的回傳 (None, None, None)。"""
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

    @action
    def _accept_toc_hint(self):
        if self._toc_hint_format:
            self.open_suspect_chapters(self._toc_hint_format)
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
            self._show_status(f"已加入辨識章節的組合「{rule['name']}」，目錄收進 {len(self.chapter_raw_map)} 項")
            return
        # 組合加了目錄還是沒變（那幾行被 [::X]、標題結尾或長度限制擋掉）：直接給使用者看是哪幾行
        self._show_status(f"已加入組合「{rule['name']}」，但目錄項目沒有增加；可在「可疑章節」查看未收錄的行")
        self.open_suspect_chapters(f"preset:{template_id}")

    def _style_virtual_volumes(self):
        """推定卷用斜體＋「非原文色」（跟顯示中的章節標記同色）：本文裡沒有這個卷標題，
        是推算出來的（UI_RULES.md）。"""
        tokens = self.tokens
        tooltip = i18n.T("推算出來的卷：本文沒有這個卷標題。\n"
                         "確認沒問題後，在目錄上方的預覽列按「套用到本文」寫進本文。")
        for item in list(self.virtual_volume_items) + list(self.split_volume_items):
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.marker_text))
            item.setToolTip(0, tooltip)
        merged_tip = i18n.T("接上了下一行的章名（預覽）：本文還沒改。\n"
                            "確認沒問題後，在目錄上方的預覽列按「套用到本文」寫進本文。")
        for item in self.absorbed_title_items:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.marker_text))
            item.setToolTip(0, i18n.T("後面重複的標題（預覽）會併進這一章；按「套用到本文」才刪掉那一行。"))
        for item in self.merged_title_items:
            font = item.font(0)
            font.setItalic(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(tokens.marker_text))
            item.setToolTip(0, merged_tip)
        # 部／卷／章三層：底下沒有章的「第N部」畫成分隔列，直接收章的部畫成一樣的帶子（換主題時也走這裡重畫）
        for item in self.part_separator_items | self.part_volume_items:
            item.setForeground(0, QColor(tokens.text_muted))
            item.setData(0, TocSeparatorDelegate.ROLE, True)
        for item in self.part_separator_items:
            item.setToolTip(0, i18n.T("點左邊的箭頭摺起或展開這一部的卷"))

    def _apply_merge_preview(self):
        """本文上的合併預覽：章名用非原文色畫在標題後面，原本的章名行（和中間的空行）先藏起來。"""
        appended, hidden = {}, set()
        for row, (subtitle_row, subtitle) in self.merged_titles.items():
            appended[row] = subtitle
            hidden.update(range(row + 1, subtitle_row + 1))
        self.editor.set_title_preview(appended, hidden, self.tokens.marker_text)

    def _refresh_title_formats(self):
        """重畫標題粗體與標記樣式；正文行數變過就先重建目錄（重建時會順便重畫）。

        粗體與隱藏標記都是照「目錄記的行號」畫的。使用者打字多了幾行之後
        直接重畫，粗體會落在錯的行——實測在開頭多打兩行再縮放字級，粗體跑到
        新打的第一行和一行正文上，真正的章節標題反而變細；隱藏的 [::] 也會
        因此露出來。"""
        if self._toc_text_version != self._text_version:
            self._sync_raw_lines()
            self._rebuild_toc()
        else:
            self._apply_title_formats()

    @timed
    def _apply_title_formats(self):
        """把章節標題那幾行加粗放大，本文區塊才看得出層次。

        純粹是顯示用的字元格式，不動到任何一個字：復原快照比對的是文字與
        章節狀態，格式改變不會多存一步歷史。先把整份格式清乾淨再重畫，
        否則使用者把標題改成內文後，那行還會繼續粗體。
        （150,000 行、1,000 章的檔案實測：清除 0.03 秒、重畫 0.01 秒。）
        """
        document = self.editor.document()
        title_format = QTextCharFormat()
        title_format.setFontWeight(QFont.Weight.Bold)
        # 章名不另外配色（所有主題統一）：跟主要文字同色，純黑主題稍微亮一點。
        title_format.setForeground(QColor(self.tokens.title_text))
        # 樣式表用 px 指定字級，這時 pointSizeF() 是 -1；要照字型實際用的單位放大。
        base_font = self.editor.font()
        if base_font.pixelSize() > 0:
            title_format.setProperty(QTextFormat.Property.FontPixelSize, round(base_font.pixelSize() * 1.25))
        else:
            title_format.setFontPointSize(base_font.pointSizeF() * 1.25)

        plain_format = QTextCharFormat()
        cursor = QTextCursor(document)
        # 用 try/finally：套格式中途若出錯，旗標留在 True 的話之後打字都不會
        # 再建立復原快照，而且完全沒有跡象。
        previous_flag = self._applying_formats
        self._applying_formats = True
        cursor.beginEditBlock()
        try:
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.setCharFormat(plain_format)
            for raw_index in sorted(set(self.chapter_raw_map.values())):
                block = document.findBlockByNumber(raw_index)
                if not block.isValid():
                    continue
                cursor.setPosition(block.position())
                cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                cursor.setCharFormat(title_format)
                # 標題的下一行通常是空行，空行沒有文字、格式是跟著前一行繼承的：
                # 不把它壓回一般字重，使用者在標題底下打字會打出一整行粗體。
                following = block.next()
                if following.isValid():
                    cursor.setPosition(following.position())
                    cursor.setBlockCharFormat(plain_format)
            self._apply_mark_colors(cursor)
            self._strike_absorbed_titles(cursor)
            self._hide_title_markers(cursor)
        finally:
            cursor.endEditBlock()
            self._applying_formats = previous_flag

    def _strike_absorbed_titles(self, cursor: QTextCursor):
        """自動合併標題（重複標題）的預覽：會被刪掉的那一行畫刪除線、用非原文色（本文不改）。"""
        if not self.absorbed_titles:
            return
        strike = QTextCharFormat()
        strike.setFontStrikeOut(True)
        strike.setForeground(QColor(self.tokens.marker_text))
        document = self.editor.document()
        for row in self.absorbed_titles:
            block = document.findBlockByNumber(row)
            if block.isValid():
                cursor.setPosition(block.position())
                cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(strike)

    def _on_markers_toggled(self, shown: bool):
        """切換只影響顯示，一個字都不會動到。"""
        self._show_title_markers = shown
        self._refresh_title_formats()
        self._show_status("已顯示章節標記（章節標記定義見說明）" if shown else "已隱藏章節標記")

    def restore_defaults(self, parent=None):
        """說明視窗的「還原預設」：刪掉設定檔（組合規則、介面狀態、視窗大小），重新開啟程式；
        開著的檔案一起帶過去。一項一項改回預設很容易漏，重開最保險。"""
        if not dialogs.confirm(parent or self, "還原預設",
                               "辨識章節的組合、排版設定、開關、視窗大小都會還原成預設，程式會重新開啟。"):
            return
        if not self._confirm_discard_changes():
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
        if self.input_file:
            arguments.append(self.input_file)
        started, _pid = QProcess.startDetached(program, arguments, os.getcwd())
        if not started:
            # 視窗留著讓使用者存檔：關閉時照樣問要不要存，但不把舊設定寫回去
            self._settings_reset = True
            app_log.log.warning("還原預設：無法重新開啟 %s %s", program, arguments)
            dialogs.error(parent or self, "還原預設",
                          "設定已還原成預設，但程式沒辦法自己重新開啟。\n請先存好檔案，關閉程式後再重新打開。")
            return
        # 關閉時不再把目前的設定寫回去（剛刪掉的檔案會又出現）
        self._restarting = True
        if parent is not None:
            parent.reject()
        self.close()

    def _show_marker_help(self):
        """檔名列的問號（說明）：章節標記、本文字色、自動補齊卷號與卷名、設定檔位置。"""
        dialog = HelpDialog(self.tokens, [(mark, i18n.T(detail)) for mark, detail in MARKER_GUIDE],
                            APP_DATA_DIR, self, on_restore=self.restore_defaults)
        dialog.exec()
        dialog.deleteLater()

    def _hide_title_markers(self, cursor: QTextCursor):
        """行尾的 [::]／[::X]／[::W]／[::T] 標記只給程式辨識用，閱讀時是雜訊：
        預設縮成 1px 並設成透明，畫面上等於看不到，但字還在文字裡——存檔、
        復原、章節辨識都照舊。

        按下「顯示章節標記」之後改成用強調色加淡底畫出來，一眼就看得出
        「這是工具加的，不是作者寫的」。

        先用 raw_lines 找出「哪幾行有標記」（純字串比對，很快），再只在那幾
        行上比對正則；原本是讓 QTextDocument 掃過整份文件，檔案愈大愈慢，
        而有標記的通常只有幾十行。"""
        hidden = QTextCharFormat()
        if self._show_title_markers:
            tokens = self.tokens
            hidden.setForeground(QColor(tokens.marker_text))
            hidden.setBackground(QColor(tokens.marker_bg))
        else:
            hidden.setForeground(QColor(0, 0, 0, 0))
            hidden.setProperty(QTextFormat.Property.FontPixelSize, 1)
        document = self.editor.document()
        for row, line in enumerate(self.raw_lines):
            if "[::" not in line:
                continue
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

    def _on_tree_item_clicked(self, item, _column):
        if item in self.virtual_volume_items and item.childCount():
            item = item.child(0)   # 推定卷本身沒有標題行，跳到卷內第一章
        row = self.chapter_index_map.get(item)
        if not row:
            return
        if self._toc_text_version != self._text_version:
            # 目錄建好之後正文行數變過：換算成目前的行號，不然會跳到別章。
            self._sync_raw_lines()
            row = self._map_tree_line(row - 1) + 1
        block = self.editor.document().findBlockByNumber(row - 1)
        if not block.isValid():
            return
        cursor = self.editor.textCursor()
        cursor.setPosition(block.position())
        self.editor.setTextCursor(cursor)
        self.editor.centerCursor()
        self.editor.setFocus()

    def _apply_toc_label_mode(self):
        labels = self.toc_compact_labels if self.toc_compact_mode else self.toc_full_labels
        for item, label in labels.items():
            item.setText(0, label)

    def _on_toc_compact_clicked(self, on: bool):
        """目錄卡片標題列的開關：目錄只顯示章號／顯示完整標題。"""
        self.toc_compact_mode = on
        self._apply_toc_label_mode()
        self._show_status("目錄只顯示章號" if on else "目錄顯示完整標題")

    # ------------------------------------------------------------------
    # 缺章檢查
    # ------------------------------------------------------------------

    def _find_collection_missing_from_toc(self):
        """單本與合集共用已確認章節資料，作品間不互相延續編號。"""
        mode = self.chapter_panel.missing_mode()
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
            results.append(report)
            previous[group["work"]] = report["last"]
        return results

    def _misplaced_moves(self, group, misplaced) -> list:
        """缺章檢查的「順序錯亂」：每一章從哪一行搬到哪一行（ChapterOrderDialog、move_chapter_blocks 用）。"""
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
                          "destination": destination, "now": now, "to": to})
        return moves

    @action
    def reorder_misplaced_chapters(self):
        """缺章檢查結果的「依章號重排」：勾選的章整章搬到章號該在的位置。"""
        self._sync_raw_lines()
        self._ensure_toc_current()
        moves = [move for result in self._find_collection_missing_from_toc() for move in result["misplaced_moves"]]
        if not moves:
            dialogs.info(self, "沒有放錯位置的章", "目前的目錄沒有章號放錯位置的章。")
            return
        moves.sort(key=lambda move: (move["destination"], move["number"]))
        dialog = ChapterOrderDialog(self.raw_lines, moves, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.checked_moves()
        if not chosen:
            return
        lines = move_chapter_blocks(self.raw_lines, [(move["start"], move["end"], move["destination"])
                                                     for move in chosen])
        self.editor.setExtraSelections([])
        self._replace_text_from_tool(lines)
        self._show_status(f"已依章號搬動 {len(chosen)} 章，可以按 Ctrl+Z 復原")

    def _missing_problems_from_structure(self, result) -> list:
        """直接用 core 的結構結果算缺章，不需要先把目錄畫出來。"""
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
        return self._missing_chapter_problems(results)

    @staticmethod
    def _missing_chapter_problems(results) -> list:
        problems = []
        for result in results:
            details = []
            if result["missing_ranges"]:
                # 寫成「缺第 89 章」：只寫「章號缺口 89」會被讀成少了 89 章
                details.append("缺第 " + "、".join(
                    str(a) if a == b else f"{a}–{b}" for a, b in result["missing_ranges"]) + " 章")
            if result["duplicates"]:
                details.append("第 " + compact_number_ranges(result["duplicates"]) + " 章重複")
            if result.get("misplaced"):
                details.append("第 " + compact_number_ranges(
                    sorted(int(number) for _index, number, _where, _target in result["misplaced"])) + " 章順序錯亂")
            if details:
                prefix = "" if result["label"] == "全書" else f"{result['label']}："
                problems.append(prefix + "、".join(details))
        return problems

    @action
    def check_missing_chapters(self):
        """結果顯示在章節管理的結果區；之後目錄每次重建都會自動重算。"""
        if not self.editor.toPlainText().strip():
            return
        self._missing_report_active = True
        self._refresh_missing_report()

    @timed
    def _refresh_missing_report(self):
        # 章節管理卡片收起來時不算（看不到）；再打開卡片時重算一次
        if not self._missing_report_active or not self.chapter_panel.isVisible():
            return
        self._sync_raw_lines()
        if self._toc_text_version != self._text_version:
            # 目錄落後本文時不顯示舊目錄算的結果（C-17）。重建完 _populate_tree 會再呼叫這裡；
            # 大檔在背景辨識，舊結果先收起來。
            if self._toc_behind():
                self.chapter_panel.clear_report()
                self._show_status("目錄更新中，完成後顯示檢查結果")
                self._when_toc_current(lambda: None)
            return
        results = self._find_collection_missing_from_toc()
        self._missing_groups = [result["nodes"] for result in results]
        uncollected = self._uncollected_headings() if any(r["missing_ranges"] for r in results) else {}
        self.chapter_panel.show_missing_report({
            "mode": self.chapter_panel.missing_mode(),
            "total": sum(result["count"] for result in results),
            "start_unverified": any(result["start_unverified"] for result in results),
            "groups": [{"label": result["label"], "entries": self._report_entries(result, uncollected)}
                       for result in results],
            "words": [entry for entry in self._word_counts()[0] if entry["note"]],
        })

    def _report_entries(self, result, uncollected) -> list:
        """缺口與重複照本文順序排：缺口放在缺口後面那一章的位置，重複放在第二次出現的位置。
        缺的章在原文找得到（沒被認成章節）時，附上那幾行。"""
        nodes = result["nodes"]
        entries = []
        first_row = nodes[0][0] if nodes else 0
        last_row = self._group_end_row(nodes)
        for start, end in result["missing_ranges"]:
            # 缺口接在「號碼最接近的前一章」後面；錯放在別處的章號不影響位置
            previous = max(((number, row) for row, number, _node in nodes if number < start), default=(0, first_row))
            # 從找到的標題反查，不逐一列出缺的號碼（缺口可能差到上億）
            found = sorted((number, row, reason) for number, hits in uncollected.items()
                           if start <= number <= end and float(number).is_integer()
                           for row, reason in hits if first_row <= row <= last_row)
            entries.append({"kind": "gap", "start": start, "end": end, "row": previous[1] + 0.5, "found": found})
        for number in result["duplicates"]:
            rows = [row for row, value, _node in nodes if value == number]
            entries.append({"kind": "dup", "start": number, "end": number, "row": rows[1] if len(rows) > 1 else 0,
                            "found": []})
        for move in result.get("misplaced_moves", []):
            entries.append({"kind": "misplaced", "start": int(move["number"]), "end": int(move["number"]),
                            "row": move["row"], "found": [], "now": move["now"], "to": move["to"]})
        for row, number, kind, guess in result.get("anomaly_rows", []):
            entries.append({"kind": kind, "start": int(number), "end": guess, "row": row, "found": [],
                            "text": self.raw_lines[row].strip()[:16] if 0 <= row < len(self.raw_lines) else ""})
        return sorted(entries, key=lambda entry: entry["row"])

    def _group_end_row(self, nodes) -> int:
        """這一組章節（同一卷）在本文裡延伸到哪一行：最後一章之後、下一個目錄項目之前。"""
        if not nodes:
            return 0
        last = nodes[-1][0]
        later = [row for row in self.chapter_raw_map.values() if row > last]
        return (min(later) - 1) if later else len(self.raw_lines) - 1

    def _uncollected_headings(self) -> dict:
        """原文裡有章號、但不在目錄的行：{章號: [(行號, 沒收錄的原因)]}。

        一般只看正式章號（第N章）。目錄裡有常用格式、自訂規則認出來的章（「72 標題」這種書）時，
        也看常用格式的寫法：同一本書常混著「71. 標題」「35 標題。」，沒收錄的原因多半是寫法或結尾標點。"""
        known = self._handled_title_rows()
        tail = self._title_check()
        by_rule = any(record.get("source") == "rule" for record in self.chapter_records.values())
        enabled = {rule["preset"] for rule in self.user_chapter_rules
                   if rule.get("preset") and rule.get("enabled", True)}
        names = {preset["preset"]: preset["name"] for preset in PRESET_RULES}
        found: dict = {}
        for row, line in enumerate(self.raw_lines):
            if row in known or (not by_rule and "第" not in line):
                continue
            text, marker = strip_persistent_title_marker(line.strip())
            number = heading_number(text) if text and "第" in text else None
            preset = None
            if number is None and by_rule and text:
                matched = preset_match(text)
                if matched is not None:
                    preset, number = matched[0], matched[1]["number"]
            if number is None and text and "第" in text:
                # 「第一百五十七　標題」少了「章」字
                bare = _NUMBER_WITHOUT_UNIT.match(text)
                if bare:
                    value = chinese_to_arabic(bare.group(1))
                    if value and float(value).is_integer():
                        found.setdefault(int(value), []).append((row, "少了「章」字"))
                continue
            if not number:
                continue
            if preset is not None and preset not in enabled and marker != "exclude":
                found.setdefault(number, []).append((row, f"寫法是「{names[preset]}」，這種常用格式沒打開"))
                continue
            if marker == "exclude":
                reason = "已移出目錄"
            elif tail is not None and tail.search(text):
                reason = f"標題以「{text[-1]}」結尾"
            else:
                reason = "沒被認成章節"
            found.setdefault(number, []).append((row, reason))
        return found

    def _on_missing_report_closed(self):
        self._missing_report_active = False

    def _on_missing_report_link(self, link: str):
        """點結果裡的缺口：跳到缺口前最後一章；點重複：跳到第二次出現的那一章。"""
        if link == "reorder":
            self.reorder_misplaced_chapters()
            return
        if link == "duplicates":
            self.open_duplicate_chapters_dialog()
            return
        if link == "words":
            self.open_word_count_dialog()
            return
        if link.startswith("line|"):
            self._jump_to_line_and_chapter(int(link.split("|")[1]) + 1)
            return
        try:
            group_index, number, kind = link.split("|")
            nodes = self._missing_groups[int(group_index)]
            number = int(number)
        except (ValueError, IndexError):
            return
        if kind == "dup":
            matches = [node for _row, value, node in nodes if value == number]
            target = matches[1] if len(matches) > 1 else (matches[0] if matches else None)
        else:
            before = [node for _row, value, node in nodes if value < number]
            target = before[-1] if before else (nodes[0][2] if nodes else None)
        if target is None:
            return
        self.tree.setCurrentItem(target)
        self.tree.scrollToItem(target)
        self._on_tree_item_clicked(target, 0)

    # ------------------------------------------------------------------
    # 側邊面板切換（格式選項／章節管理／內容清理）
    # ------------------------------------------------------------------

    def _set_active_side_panel(self, panel: QWidget | None):
        was_open = self.side_card.isVisible()
        sizes = self.splitter.sizes()
        for widget in (self.options_panel, self.chapter_panel, self.content_panel, self.find_bar):
            widget.setVisible(widget is panel)
        if panel is not self.find_bar:
            self.editor.setExtraSelections([])      # 關掉搜尋面板就把反白收掉
        self.side_rail.set_active({self.options_panel: "options", self.chapter_panel: "chapter",
                                   self.content_panel: "content", self.find_bar: "find"}.get(panel))
        self.side_card.setVisible(panel is not None)
        self._join_side_card(panel is not None)
        if panel is self.chapter_panel:
            self._refresh_missing_report()
        if was_open != (panel is not None):
            self._resize_cards_for_side_panel(sizes, opening=panel is not None)

    def _join_side_card(self, joined: bool):
        """功能卡片開著時，左側圖示列跟它合成一組：中間不留空隙、共用外圈的圓角（圖示列右側、卡片左側直角，
        中間只剩卡片的左框線當分隔），一眼看得出卡片是哪一排按鈕開的。收起時圖示列照舊是獨立的圓角小卡。"""
        self.side_rail.parentWidget().layout().setSpacing(0 if joined else SIDE_RAIL_GAP)
        for widget, name in ((self.side_rail, "joinedRight"), (self.side_card, "joinedLeft")):
            if widget.property(name) != joined:
                widget.setProperty(name, joined)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

    def _resize_cards_for_side_panel(self, sizes, opening: bool):
        """開、關功能卡片時目錄卡片維持原本的寬度，只由本文卡片讓出或拿回：
        關掉時目錄移到左邊那個位置，不是目錄變寬。"""
        side, _tree, editor = sizes
        tree = self._toc_target_width()
        handle = self.splitter.handleWidth()
        if not opening:
            self._side_width = side
            self._update_minimum_width(settle=True)
            self.splitter.setSizes([0, tree, max(0, self.splitter.width() - tree - handle)])
            return
        self._update_minimum_width(settle=True)
        side = max(self._side_width, self.side_card.minimumSizeHint().width())
        margins = self.splitter.parentWidget().layout().contentsMargins()
        rail = self.side_rail.sizeHint().width() + self.splitter.parentWidget().layout().spacing()
        available = max(self.splitter.width(), self.minimumWidth() - margins.left() - margins.right() - rail)
        editor = max(self.editor_card.minimumSizeHint().width(), available - side - tree - 2 * handle)
        tree = max(self.tree_card.minimumSizeHint().width(), available - side - editor - 2 * handle)
        self.splitter.setSizes([side, tree, editor])

    def _toc_target_width(self) -> int:
        """目錄該有的寬度：拖過就照拖的，沒拖過用預設；視窗窄的時候照比例縮，本文才不會太擠。"""
        total = self.splitter.width()
        if self._toc_width:
            return min(self._toc_width, total // 2)
        return min(TOC_DEFAULT_WIDTH, total // 4)

    def _fit_toc_width(self):
        """視窗大小改變後把目錄調回該有的寬度，其餘都給本文。"""
        side = self.side_card.width() if not self.side_card.isHidden() else 0
        handles = self.splitter.handleWidth() * (2 if side else 1)
        room = self.splitter.width() - side - handles
        tree = max(self.tree_card.minimumSizeHint().width(),
                   min(self._toc_target_width(), room - self.editor_card.minimumSizeHint().width()))
        if room > tree and self.tree_card.width() != tree:
            self.splitter.setSizes([side, tree, room - tree])

    def _on_card_dragged(self, _position: int, _handle: int):
        """記住使用者拖出來的目錄寬度（拖功能卡片右邊那條線時目錄也會變，一樣照畫面上的記）。"""
        self._toc_width = self.tree_card.width()

    def _update_minimum_width(self, settle: bool = False):
        """視窗最窄：工具列只剩圖示的寬度，跟目前顯示的卡片都完整放得下的寬度，取大的
        （拉窄視窗時卡片不會被壓到比內容窄、按鈕被切掉）。螢幕放不下時以螢幕為準。
        settle：剛打開卡片時先套好樣式再量（平常內容變了由 _card_watcher 呼叫，不必再整張檢查）。"""
        # 自己加總：剛打開的卡片，分隔條的最小寬度要等版面重排後才會算進去
        cards = [card for card in (self.side_card, self.tree_card, self.editor_card) if not card.isHidden()]
        if settle:
            for card in cards:
                _settle(card)
        margins = self.splitter.parentWidget().layout().contentsMargins()
        needed = (sum(max(card.minimumSizeHint().width(), card.minimumWidth()) for card in cards)
                  + self.splitter.handleWidth() * (len(cards) - 1) + margins.left() + margins.right()
                  + self.side_rail.sizeHint().width() + self.splitter.parentWidget().layout().spacing())
        screen = self.screen()
        if screen is not None:
            needed = min(needed, screen.availableGeometry().width())
        self.setMinimumWidth(max(MIN_WINDOW_WIDTH, needed))

    def _update_minimum_height(self):
        """書籍資料展開時，最矮的高度加上它的高度：欄位不會被壓扁，由下面的卡片讓出空間。"""
        details = self.metadata_bar.details
        needed = MIN_WINDOW_HEIGHT + (details.sizeHint().height() if not details.isHidden() else 0)
        screen = self.screen()
        if screen is not None:
            needed = min(needed, screen.availableGeometry().height())
        self.setMinimumHeight(needed)

    def _sync_side_panel_widths(self):
        """左側卡片裡的三個面板用同一個最小寬度（以最寬的那個為準）：
        不然切換「排版設定」「章節管理」時，卡片寬度會跟著跳。
        字型與樣式表會影響寬度，所以每次套用主題後重算。"""
        panels = (self.options_panel, self.chapter_panel, self.content_panel, self.find_bar)
        for panel in panels:
            panel.setMinimumWidth(0)
            _settle(panel)
        self.options_panel.fit_combos()
        _settle(self.options_panel)             # the combos' new minimum reaches the panel's size hint
        width = max(panel.minimumSizeHint().width() for panel in panels)
        for panel in panels:
            panel.setMinimumWidth(width)
        self._update_minimum_width(settle=True)

    def _on_toc_folded(self, item, expanded: bool):
        if item in self.part_separator_items:
            for member in toc_ops.part_members(self.tree, item):
                member.setHidden(not expanded)
        self._toc_fold_timer.start()

    def _reveal_folded_part(self, current, _previous):
        """跳到摺起來的部裡面的章（檢查結果、游標所在章…）：先把那一部展開，不能停在看不見的地方。"""
        if current is None or self._restoring_tree:
            return
        while current.parent() is not None:
            current = current.parent()
        if current.isHidden():
            tops = toc_ops.tree_children(self.tree, None)
            part = next((item for item in reversed(tops[:tops.index(current)]) if item in self.part_separator_items),
                        None)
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

    def _toggle_side_panel(self, panel: QWidget):
        self._set_active_side_panel(None if panel.isVisible() else panel)

    def _on_side_rail_toggled(self, key: str):
        if key == "find":
            self.toggle_find_bar()
            return
        self._toggle_side_panel({"options": self.options_panel, "chapter": self.chapter_panel,
                                 "content": self.content_panel}[key])

    # ------------------------------------------------------------------
    # 格式選項／一鍵排版
    # ------------------------------------------------------------------

    @action
    def one_click_format(self):
        """一鍵排版：照排版設定卡片目前的設定排整份（卡片就是一鍵排版的設定，改了自動記住；
        第一次用是內建的常用組合，見 _default_one_click_options）。章節管理的預覽開關
        （自動合併標題、自動補齊卷號與卷名）開著時，目錄上看到的預覽先寫進本文，跟排版算同一步。

        排版前先檢查缺章與高信心廣告：排版會重排整份文字，事後比較難回頭
        確認原本的問題，所以有狀況時先問過再動手。"""
        if not self.editor.toPlainText().strip():
            return
        options = self.options_panel.current_options(self.structure_mode)
        applies_preview = self._merge_titles or self._infer_volumes
        if not describe_options(options) and not applies_preview:
            dialogs.info(self, "沒有開啟任何項目",
                         "排版設定目前沒有開啟任何項目，先打開要套用的開關或選擇下拉選項。")
            return
        self._sync_raw_lines()
        # 章節管理的預覽先寫進本文，跟排版算同一步；取消時整個退回
        preview = self._toc_preview_lines() if applies_preview else None
        before = None
        message = "已套用一鍵排版，可以按 Ctrl+Z 復原"
        if preview is not None:
            before = self._document_state()
            self._set_editor_text("\n".join(preview[0]), "diff")
            # the replacement restarts the typing timer: stopped here, the sync below would save the
            # preview as a step of its own (typed text was already saved by _set_editor_text)
            self._typing_checkpoint_timer.stop()
            self._sync_raw_lines()
            self._ensure_toc_current()
            message = "已套用一鍵排版（" + "、".join(preview[1]) + "），可以按 Ctrl+Z 復原"
        # 排版前的檢查直接用排版那一次的辨識結果，不另外再建一次結構（大檔每次要好幾秒）。
        applied = self._apply_format_options(
            options, message, confirm=self._confirm_one_click_warnings)
        if not applied:
            if before is not None:
                self._restore_state(before)
            self._show_status("已取消一鍵排版")

    def _default_one_click_options(self) -> FormatOptions:
        """還沒有自己的一鍵排版設定時用的常用組合：段落之間不空行、標題前兩行後一行、段首兩個全形空格、
        編號間隔用半形空格。"""
        return FormatOptions(
            remove_extra_empty=True,
            add_empty=True,
            auto_indent=True,
            format_title=True,
            sep_style="半形空格",
            structure=self.structure_mode,
        )

    def _save_one_click_settings(self):
        """排版設定卡片改了任何一項：記下來（關程式前也會再存一次，見 _collect_ui_state）。"""
        self._ui_state["one_click_format"] = self.options_panel.options_state()

    def _confirm_one_click_warnings(self, result) -> bool:
        """有缺章或高信心廣告時彈窗確認；沒有狀況就直接放行。

        result 是排版那一次的辨識結果，直接拿來算缺章。"""
        warnings = []
        problems = self._missing_problems_from_structure(result)
        if problems:
            warnings.append("缺章：" + "；".join(problems))
        ads = self._high_confidence_ads()
        if ads:
            warnings.append(f"高信心廣告：{len(ads)} 處（可先到「內容檢查 → 掃描非正文內容」刪除）")
        if not warnings:
            return True
        return dialogs.confirm(
            self, "一鍵排版前確認",
            "排版前發現以下狀況：\n\n" + "\n".join(f"• {w}" for w in warnings)
            + "\n\n仍要繼續一鍵排版嗎？")

    def _high_confidence_ads(self) -> list:
        """高信心廣告候選；同一份文字只掃一次（掃描本身在大檔要好幾秒）。"""
        if self._ad_scan_version != self._text_version:
            self._ad_scan_cache = [candidate for candidate in scan_ad_candidates(
                self.raw_lines, set(AD_CATEGORY_LABELS) - FIX_CATEGORIES,
                title_rows=set(self.chapter_raw_map.values()))
                                   if candidate["confidence"] == "高"]
            self._ad_scan_version = self._text_version
        return self._ad_scan_cache

    @timed
    def _apply_format_options(self, options: FormatOptions, status_message: str, confirm=None) -> bool:
        """套用格式；confirm 會拿到這一次的辨識結果，回傳 False 就整個取消。"""
        self.format_options = options
        ctx = self._build_context()
        result = build_document_structure(ctx, apply_format=True, write_text=True)
        if confirm is not None and not confirm(result):
            return False

        generated = "\n".join(result.processed_render_lines)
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
        old_lines = self.raw_lines
        self.raw_lines = generated.split("\n")

        self._set_editor_text(generated, _format_line_mapper(old_lines, self.raw_lines, moved_titles))
        self._mark_synced(generated)
        # 排版後的行號跟排版前完全不同：不能直接拿排版結果畫目錄（那份結果
        # 的原始行號指的是排版「前」的文字，標題粗體會落在錯的行），要用
        # 新文字重新辨識一次。
        self._rebuild_toc()
        self._checkpoint_document()
        self._show_status(status_message)
        return True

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
            dialogs.info(self, "尚未選取章節", "請先在目錄選取要排版的章節。")
            return
        options = self.options_panel.current_options(self.structure_mode)
        items = describe_options(options)
        if not items:
            dialogs.info(self, "沒有開啟任何項目",
                         "排版設定目前沒有開啟任何項目，先打開要套用的開關或選擇下拉選項。")
            return
        chapter_count = self._selected_chapter_count()
        lines_count = sum(end - start for start, end in spans)
        if not dialogs.confirm(
            self, "套用格式到選取的章",
            f"將對選取的 {chapter_count} 章（共 {lines_count} 行）套用：\n\n"
            + "\n".join(f"• {item}" for item in items)
            + "\n\n只會排版選取的章節，其餘章節維持原樣。可用「上一步」復原。\n\n是否繼續？",
        ):
            return

        self.format_options = options
        new_lines, moved_titles = self._format_spans(spans, options)
        generated = "\n".join(new_lines)
        self._push_line_map(_chapter_line_mapper(moved_titles))
        self._remap_chapter_state(moved_titles)
        old_lines = self.raw_lines
        self.raw_lines = list(new_lines)
        self._set_editor_text(generated, _format_line_mapper(old_lines, self.raw_lines, moved_titles))
        self._mark_synced(generated)
        self._rebuild_toc()
        self._checkpoint_document()
        self._show_status(i18n.T(f"已套用格式到 {chapter_count} 章，可以按 Ctrl+Z 復原"), translated=True)

    def _format_spans(self, spans, options):
        """逐段排版並接回原文，回傳（新的整份行, 章節標題的新舊行號對照）。"""
        new_lines: list = []
        moved_titles: dict = {}
        cursor_row = 0
        # 先算好一次：它是每次呼叫都重建的集合，放進迴圈裡等於每一行都掃一遍全部章節。
        title_rows = self._title_rows
        for start, end in spans:
            # 沒選到的部分原樣搬過去，順便記下這段裡的章節標題位移。
            for old_row in range(cursor_row, start):
                if old_row in title_rows:
                    moved_titles[old_row] = len(new_lines) + (old_row - cursor_row)
            new_lines.extend(self.raw_lines[cursor_row:start])

            segment_start = len(new_lines)
            result = build_document_structure(
                self._segment_context(start, end, options), apply_format=True, write_text=True)
            new_lines.extend(result.processed_render_lines)
            for node, local_old in result.chapter_raw_map.items():
                moved_titles[start + local_old] = segment_start + result.chapter_index_map[node] - 1
            cursor_row = end

        for old_row in range(cursor_row, len(self.raw_lines)):
            if old_row in title_rows:
                moved_titles[old_row] = len(new_lines) + (old_row - cursor_row)
        new_lines.extend(self.raw_lines[cursor_row:])
        return new_lines, moved_titles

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

    # ------------------------------------------------------------------
    # 尋找／取代
    # ------------------------------------------------------------------

    def _on_escape(self):
        """Esc 一次收一樣，由近到遠：取消剪下 → 結束逐筆檢查 → 收起尋找取代 → 清掉本文上的跳轉底色
        （從視窗點一列跳過來的）→ 收起開著的功能卡片（功能卡片沒有自己的收起鈕）。"""
        if self._cut_state is not None:
            self.cancel_cut()
            return
        if self.review_bar.is_active():
            self.stop_review()
            return
        if self.find_bar.isVisible():
            self.close_find_bar()
        elif self.editor.extraSelections():
            self.editor.setExtraSelections([])
        elif self.side_card.isVisible():
            self._set_active_side_panel(None)

    def toggle_find_bar(self):
        if not self.raw_lines:
            return
        if self.find_bar.isVisible():
            self.close_find_bar()
        else:
            self._set_active_side_panel(self.find_bar)
            self.find_bar.refresh()
            self.find_bar.focus_input()

    def open_replace(self):
        """Ctrl+H: open find & replace (never closes it) with the caret in the replace box."""
        if not self.raw_lines:
            return
        if not self.find_bar.isVisible():
            self._set_active_side_panel(self.find_bar)
            self.find_bar.refresh()
        self.find_bar.focus_replace()

    def close_find_bar(self):
        if self.find_bar.isVisible():
            self._set_active_side_panel(None)
        self.editor.setExtraSelections([])

    # 尋找列算出來的是 Python 字元位置，游標吃的是 Qt（UTF-16）位置：
    # 本文只要出現過一個 emoji 或擴充漢字，後面每個位置就會差一格，取代會
    # 改到前一個字。所有進出游標的位置都經過這裡換算。

    def _find_cursor(self):
        cursor = self.editor.textCursor()
        positions = self._positions()
        return positions.to_python(cursor.selectionStart()), positions.to_python(cursor.selectionEnd())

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
    def _find_on_replace_all_text(self, new_content: str, count: int):
        """全部取代直接換掉整份文字：結果清單有筆數上限，逐筆套用會變成
        「只取代前面幾筆」，而且上萬次游標操作也慢。"""
        self._set_editor_text(new_content, "diff")
        self._sync_raw_lines()
        self._rebuild_toc()
        self._checkpoint_document()
        self._show_status(i18n.T(f"已取代 {count} 處，可以按 Ctrl+Z 復原"))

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
                tokens.find_current_bg if index == current_index else tokens.find_match_bg))
            char_format.setForeground(QColor(tokens.text))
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

    @timed
    def _adopt_lines(self, new_lines: list, *, remap_state: bool = True):
        """換成新的 raw_lines，並把所有「以行號為 key」的章節狀態搬到新行號。

        忽略／強制層級集合、自動標題快取，全都是記「第幾行」。正文只要多一行
        或少一行（手動編輯、刪廣告、插入標題、合併章節…），舊行號就會指到
        別的行：本來是正文的行被當成標題、真正的標題反而消失，而且重新掃描
        也救不回來，因為重掃用的還是這些過期行號。所以每次接手新內容都先
        比對新舊兩版，把行號搬過去。

        remap_state=False 只記錄行號位移（重畫目錄時對回原本的選取用），不動
        任何章節狀態：復原／重做時這些狀態會直接用快照整組覆蓋。
        """
        old_lines = self.raw_lines
        self.raw_lines = new_lines
        self._synced_text = None
        self._synced_text_version = self._text_version
        if new_lines == old_lines:
            return
        opcodes = _line_opcodes(old_lines, new_lines)
        mapping = {}
        for tag, a, b, c, d in opcodes:
            # 整段改寫即使行數相同，也不能假定標題還在同一行；只有單行改寫才對應。
            if tag == "equal":
                mapping.update((a + k, c + k) for k in range(b - a))
            elif tag == "replace" and b - a == d - c == 1:
                # 只改了一行（例如章名改一個字）：位置明確，強制層級、移出目錄
                # 這些人工設定跟著這一行走。改成空行就不算了。
                if new_lines[c].strip():
                    mapping[a] = c
            elif tag == "replace" and b - a == d - c:
                # 等長改寫：只有「內容完全一樣」的行才對應得起來。重複行多的
                # 文件（大量空行、重複台詞）只改一行也會被整段判成 replace，
                # 中間沒動過的章節標記就這樣被丟掉。
                mapping.update((a + k, c + k) for k in range(b - a)
                               if old_lines[a + k] == new_lines[c + k])
        self._push_line_map(_diff_line_mapper(opcodes))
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


