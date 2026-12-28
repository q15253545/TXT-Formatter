"""主視窗：上方、功能列、三欄、底部列的組成，開關清單，寬窄視窗的切換，F6 換區。

MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。清單怎麼掛進左欄見 _build_side_panels。

清單「開著哪一張」（_panel_key）和窄視窗「正在看目錄」（_toc_in_front）分開記：縮放視窗不改變任何一個，
放大之後兩欄都回來。"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QTreeWidget, QVBoxLayout, QWidget,
)

from . import __version__, i18n
from .ad_panel import AdPanel
from .chapter_panel import ChapterPanel
from .columns import Column, Columns, EncodingButton, PlaceBar, ZoomStepper, body_margins
from .find_bar import FindBar
from .index_tabs import TOC as TOC_TAB, IndexTabs
from .metadata_bar import MetadataBar
from .notices import BodyNotices
from .options_panel import OptionsPanel
from .pages import StatePage
from .punct_panel import PunctPanel
from .theme import BAR, BODY_TOP, CTL, LINE, NARROW_BELOW, READ_WIDE, S8, S12, SCROLL_W, THEMES, WINDOW_MIN
from .toc_tree import TocTree
from .top_bar import ExportName, TopBar
from .widgets import (
    Divider, DropOverlay, Editor, ElidedLabel, IconButton, IconTextButton, MenuButton, MiddleElidedLabel, NoticeBar,
    StayOpenMenu, make_column_foot, make_column_header, menu_heading,
)
from .window_common import ENCODING_CHOICES

# 清單的代號：功能列、設定檔（side_panel）、_open_panel 都用這一組
# 辨識章節視窗開著時照樣能用的快捷鍵：目錄和本文用得到的
_ALWAYS = {"Ctrl+Z", "Ctrl+Y", "Ctrl+Shift+Z", "F5", "F6", "Shift+F6", "Esc"}
NO_FILE_TOC = "開啟檔案後顯示章節"      # 目錄是空的時寫的字：還沒開檔
_BRIEF = 420               # 本文欄窄於這裡：編碼只寫名稱
_ROOMY = 600               # 本文欄窄於這裡：收起行欄位


class WindowLayoutMixin:
    # ------------------------------------------------------------------
    # 組成
    # ------------------------------------------------------------------

    def _build_ui(self):
        self._panel_key = None              # 開著哪一張清單（side_panels 的代號），沒開是 None
        self._toc_in_front = False          # 窄視窗：正在看目錄，不是清單
        self._narrow = False
        self._notes_shown = False           # 右側旁註欄：有旁註才讓出位置（set_note_column）
        self._before_find = (None, False)   # 打開尋找前的樣子：（哪一張清單, 是不是在看目錄），關掉尋找時還原

        central = QWidget()
        central.setObjectName("centralWidget")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.top_bar = self._build_top_bar()
        root.addWidget(self.top_bar)

        area = QHBoxLayout()
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(0)
        self.index_tabs = IndexTabs([
            ("待處理", [("chapter", "章節", "處"), ("ad", "非正文", "筆"), ("punct", "標點", "處")]),
            ("設定與工具", [("options", "排版", ""), ("find", "尋找", "")]),
        ])
        self.index_tabs.chosen.connect(self._on_tab_chosen)
        area.addWidget(self.index_tabs)
        self.list_column = Column()
        self._build_side_panels()
        self.toc_column = self._build_toc_column()
        self.body_column = self._build_body_column()
        self._build_findings()
        self.columns = Columns(self.list_column, self.toc_column, self.body_column)
        self.list_column.hide()
        self._build_covers()
        # 三欄上緣一條線；功能列沒有，標籤才像從清單邊上伸出來
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(Divider())
        right.addWidget(self.columns, 1)
        area.addLayout(right, 1)
        root.addLayout(area, 1)
        self.setCentralWidget(central)

        # 已經開著檔案時拖檔案進來：蓋一層放置區，放在哪一區就做哪一件
        self.drop_overlay = DropOverlay([
            ("open", "開啟檔案", "換掉目前的檔案；多個檔案會合併成一份"),
            ("update", "接續更新章節", "只加入本文沒有的章節"),
        ], central)
        self.drop_overlay.dropped.connect(self._on_overlay_dropped)
        # 還沒開檔時只有一區：拖進來一樣看得到放置區，知道放下去會做什麼
        self.empty_drop_overlay = DropOverlay([
            ("open", "開啟檔案", "多個檔案會合併成一份"),
        ], central)
        self.empty_drop_overlay.dropped.connect(self._on_overlay_dropped)
        self.editor.file_drag_entered.connect(self._show_drop_overlay)
        self.setMinimumSize(*WINDOW_MIN)
        self.top_bar.rows_changed.connect(self._fit_window)
        self._show_status("準備就緒")
        self.editor.cursorPositionChanged.connect(self._update_cursor_position_label)
        self.editor.selectionChanged.connect(self._update_selection_label)
        self._build_shortcuts()

    def _build_shortcuts(self):
        for keys, slot in (
            ("Ctrl+F", self.toggle_find_bar),
            ("Ctrl+H", self.open_replace),
            ("F5", self.rescan_toc),
            # 視窗層級的快捷鍵：焦點在目錄樹（剛做完右鍵選單操作）時按 Ctrl+Z 也要
            # 能復原。焦點在本文時，本文編輯器會自己攔下這兩組按鍵（見
            # widgets.Editor），不會重複觸發。
            ("Ctrl+Z", self._undo),
            ("Ctrl+Y", self._redo),
            ("Ctrl+Shift+Z", self._redo),
            ("Ctrl+Return", self.one_click_format),
            ("Ctrl+Enter", self.one_click_format),         # 數字鍵盤的 Enter
            ("Ctrl+Shift+L", self.open_log_folder),
            ("F1", self.open_help),
            ("F6", lambda: self._jump_zone(1)),
            ("Shift+F6", lambda: self._jump_zone(-1)),
            ("Esc", self._on_escape),
            ("F8", lambda: self.step_findings(1)),
            ("Shift+F8", lambda: self.step_findings(-1)),
        ):
            QShortcut(QKeySequence(keys), self, activated=slot if keys in _ALWAYS else self._unless_covered(slot))

    # ------------------------------------------------------------------ 上方

    def _build_top_bar(self) -> TopBar:
        def group():
            host = QWidget()
            layout = QHBoxLayout(host)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(S8)
            return host, layout

        def split(layout):
            """動作＋旁邊的箭頭：兩顆靠在一起，像同一顆按鈕分成兩半。"""
            pair = QHBoxLayout()
            pair.setSpacing(LINE)
            layout.addLayout(pair)
            return pair

        start, start_layout = group()
        pair = split(start_layout)
        self.open_button = self._add_text_button(pair, "folder-open", "開啟檔案", self.open_file, "Ctrl+O", "left")
        self.open_menu_button = self._add_text_button(pair, "chevron-down", "", self._show_open_menu, None, "right")
        self.open_menu_button.setToolTip("接續更新、合併、關閉檔案")
        self.open_menu = self._build_open_menu()

        end, end_layout = group()
        # 只有圖示的按鈕放滑鼠提示（名稱＋快捷鍵）；有文字的按鈕不放，文字已經說了
        self.undo_button = IconButton("undo-2", "復原（Ctrl+Z）")
        self.undo_button.clicked.connect(self._undo)
        self.redo_button = IconButton("redo-2", "重做（Ctrl+Y）")
        self.redo_button.clicked.connect(self._redo)
        self.more_button = IconButton("ellipsis", "更多")
        self.more_menu = self._build_more_menu()
        self.more_button.clicked.connect(
            lambda: self.more_menu.popup(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft())))
        for button in (self.undo_button, self.redo_button, self.more_button):
            end_layout.addWidget(button)
        pair = split(end_layout)
        self.save_button = self._add_text_button(pair, "download", "匯出 TXT", self.save_file_as, "Ctrl+S", "left")
        self.filename_button = self._add_text_button(pair, "chevron-down", "", lambda: self.open_filename_dialog(), None, "right")
        self.filename_button.setToolTip("匯出設定")
        self.one_click_button = QPushButton("一鍵排版")
        self.one_click_button.setObjectName("primary")
        self.one_click_button.clicked.connect(self.one_click_format)
        end_layout.addWidget(self.one_click_button)

        self.metadata_bar = MetadataBar()
        self.metadata_bar.changed.connect(lambda: self._export_name_timer.start())
        self.metadata_bar.given_up.connect(lambda: self.editor.setFocus())
        self.export_name = ExportName()
        self.export_name.settings_requested.connect(lambda: self.open_filename_dialog(edit_name=True))
        # 一次動作會改到好幾欄（開檔、重新掃描）：併成一次再算檔名
        self._export_name_timer = QTimer(self)
        self._export_name_timer.setSingleShot(True)
        self._export_name_timer.setInterval(0)
        self._export_name_timer.timeout.connect(self._refresh_export_name)
        return TopBar(start, self.metadata_bar, self.export_name, end)

    def _add_text_button(self, layout, icon_name, text, slot, shortcut, side) -> IconTextButton:
        button = IconTextButton(icon_name, text)
        button.setProperty("split", side)
        if not text:
            button.setFixedWidth(CTL)           # 只有箭頭：Qt 會替沒有的文字多留 4px
        button.clicked.connect(slot)
        if shortcut is not None:
            action = QAction(self)
            action.setShortcut(shortcut)
            action.triggered.connect(self._unless_covered(slot))
            self.addAction(action)
        layout.addWidget(button)
        return button

    def _build_open_menu(self) -> QMenu:
        """開啟檔案旁的箭頭：原始檔名與大小、複製原始檔名、接續更新章節、合併多個檔案、關閉檔案。"""
        menu = QMenu(self)
        self.open_menu_name = MiddleElidedLabel()
        self.open_menu_name.TAIL = _MENU_NAME_TAIL
        i18n.skip(self.open_menu_name)
        self._open_menu_name_action = menu_heading(menu, self.open_menu_name)
        self.copy_name_action = menu.addAction("複製原始檔名")
        self.copy_name_action.triggered.connect(
            lambda: QApplication.clipboard().setText(self.metadata_bar.filename))
        self._open_menu_separator = menu.addSeparator()
        self.update_chapters_action = menu.addAction("接續更新章節…")
        self.update_chapters_action.triggered.connect(lambda: self.import_chapter_update())
        self.merge_files_action = menu.addAction("合併多個檔案…")
        self.merge_files_action.triggered.connect(lambda: self.merge_files())
        menu.addSeparator()
        self.close_file_action = menu.addAction("關閉檔案")
        self.close_file_action.triggered.connect(lambda: self.clear_all())
        return menu

    def _show_open_menu(self):
        bar = self.metadata_bar
        named = self._document_open and bool(bar.filename)
        self.open_menu_name.setText(f"{bar.filename}（{bar.size_text}）" if bar.size_text else bar.filename)
        self.open_menu_name.setMaximumWidth(_MENU_NAME_WIDTH)
        self._open_menu_name_action.setData(bar.filename)          # 選單記著上次的寬度，項目變了才會重量
        for action in (self._open_menu_name_action, self._open_menu_separator):
            action.setVisible(named)
        self.copy_name_action.setVisible(named and bool(self.input_file))
        self.update_chapters_action.setEnabled(self._has_document())
        self.close_file_action.setEnabled(self._document_open)
        self.open_menu.popup(self.open_menu_button.mapToGlobal(self.open_menu_button.rect().bottomLeft()))

    def _build_more_menu(self) -> QMenu:
        """「⋯」：主題、介面繁簡、說明、版本。"""
        menu = QMenu(self)
        menu_heading(menu, "主題")
        themes = QActionGroup(menu)
        self.theme_actions = {}
        for tokens in THEMES.values():
            action = menu.addAction(tokens.label)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, name=tokens.name: self.set_theme(name))
            themes.addAction(action)
            self.theme_actions[tokens.name] = action
        menu_heading(menu, "介面文字")
        languages = QActionGroup(menu)
        self.language_actions = {}
        for simplified, name in ((False, "繁體"), (True, "簡體")):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.triggered.connect(lambda _checked=False, simplified=simplified: self.set_language(simplified))
            languages.addAction(action)
            self.language_actions[simplified] = action
        self.language_actions[False].setChecked(True)
        if not i18n.available():
            self.language_actions[True].setEnabled(False)
            self.language_actions[True].setText("簡體（需要安裝 OpenCC）")
        menu.addSeparator()
        self.help_action = menu.addAction("說明\tF1")
        self.help_action.triggered.connect(lambda: self.open_help())
        # 只在發布到 GitHub 時進版，見 ui_qt/__init__.py
        self.version_label = QLabel(f"版本 {__version__}")
        menu_heading(menu, self.version_label)
        return menu

    # ------------------------------------------------------------------ 左欄

    def _build_side_panels(self):
        """左欄疊著幾張清單，一次只顯示一張。side_panels 的代號跟功能列、設定檔同一組；每一張自己有標題列和底列
        （widgets.make_column_header／make_column_foot），並提供 focus_target()：打開時焦點放哪裡。"""
        self.options_panel = OptionsPanel(self.format_options)
        self.options_panel.option_toggled.connect(self._on_format_option_toggled)
        self.options_panel.choice_changed.connect(self._on_format_choice_changed)
        self.options_panel.changed.connect(self._save_one_click_settings)
        self.options_panel.was_reset.connect(self._on_options_reset)
        self.options_panel.script_convert_requested.connect(self.open_script_convert_dialog)

        self.ad_panel = AdPanel()
        self.punct_panel = PunctPanel()

        self.chapter_panel = ChapterPanel()
        self.chapter_panel.recognition_requested.connect(lambda: self.open_recognition_dialog())
        self.chapter_panel.missing_mode_changed.connect(self._on_missing_mode_changed)
        self.chapter_panel.merge_titles_toggled.connect(self._on_merge_titles_toggled)
        self.chapter_panel.infer_volumes_toggled.connect(self._on_infer_volumes_toggled)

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
            chapter_at=self._find_chapter_at,
            on_open_text=self._focus_text,
        )
        layout = QVBoxLayout(self.list_column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.side_panels = {"chapter": self.chapter_panel, "ad": self.ad_panel, "punct": self.punct_panel,
                            "options": self.options_panel, "find": self.find_bar}
        for panel in self.side_panels.values():
            layout.addWidget(panel)
            panel.hide()

    # ------------------------------------------------------------------ 目錄

    def _build_toc_column(self) -> Column:
        column = Column()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.tree = TocTree()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.itemClicked.connect(self._on_tree_item_clicked)
        self.tree.navigated.connect(self._on_tree_item_clicked)
        self.tree.text_requested.connect(self._focus_text)
        self.tree.ends_requested.connect(lambda end: self._jump_to_document_end(end, focus_text=False))
        self.tree.gap_clicked.connect(self._open_gap)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_toc_context_menu)
        i18n.skip(self.tree)   # 目錄是書的內容，不跟著介面切換繁簡
        self.tree.setUniformRowHeights(True)     # 每一列一樣高：大目錄不用逐列量
        self.tree.setAccessibleName("目錄")
        self.tree.set_empty_text(NO_FILE_TOC)

        header, header_layout = make_column_header("目錄")
        self.rescan_button = IconButton("refresh-cw", "重新掃描目錄（F5）", ctl="sm")
        self.rescan_button.clicked.connect(self.rescan_toc)
        header_layout.addWidget(self.rescan_button)
        # 全部展開、全部摺疊是互斥的兩件事，一顆按鈕照目前的狀態做另一件（圖示、提示跟著換）
        self.toc_fold_button = IconButton("unfold-vertical", "全部展開", ctl="sm")
        self.toc_fold_button.clicked.connect(self._toggle_toc_folding)
        header_layout.addWidget(self.toc_fold_button)
        # 重建目錄時每個卷展開都會送一次訊號：併成一次再重算按鈕
        self._toc_fold_timer = QTimer(self)
        self._toc_fold_timer.setSingleShot(True)
        self._toc_fold_timer.setInterval(0)
        self._toc_fold_timer.timeout.connect(self._update_toc_fold_button)
        self.tree.itemExpanded.connect(lambda item: self._on_toc_folded(item, True))
        self.tree.itemCollapsed.connect(lambda item: self._on_toc_folded(item, False))
        self.tree.currentItemChanged.connect(self._reveal_folded_part)
        # 卷收起來、展開：目前這一章改標在看得到的那一列（全部摺疊時很多列一起變，併成一次）
        self._place_timer = QTimer(self)
        self._place_timer.setSingleShot(True)
        self._place_timer.setInterval(0)
        self._place_timer.timeout.connect(self._on_toc_shape_changed)
        # 目錄捲動、變高變矮、換了內容：等這一輪都定下來再看目前這一章看不看得到，途中不會閃一下
        self._locate_timer = QTimer(self)
        self._locate_timer.setSingleShot(True)
        self._locate_timer.setInterval(0)
        self._locate_timer.timeout.connect(self._fit_locate)
        self.tree.verticalScrollBar().valueChanged.connect(lambda _value: self._locate_timer.start())
        self.tree.verticalScrollBar().rangeChanged.connect(lambda _least, _most: self._locate_timer.start())
        self.toc_view_button, menu = self._view_button("目錄的顯示")
        self.toc_compact_action = menu.addAction("只顯示章號")
        self.toc_compact_action.setCheckable(True)
        self.toc_compact_action.triggered.connect(self._on_toc_compact_chosen)
        self.toc_words_action = menu.addAction("字數")
        self.toc_words_action.setCheckable(True)
        self.toc_words_action.triggered.connect(self._on_toc_words_chosen)
        header_layout.addWidget(self.toc_view_button)
        layout.addWidget(header)

        # 目錄上方的提示列（widgets.NoticeBar）：只放跟目錄有關的，不加圖示；檔案的提醒、做完的提示在本文上方。由上到下：
        # 預覽中——章節問題「選項」的預覽開關開著：套用到本文、取消預覽都在這裡，跟預覽的目錄在一起；
        self.preview_bar = NoticeBar()
        self.preview_apply_button = self.preview_bar.add_button("套用到本文")
        self.preview_apply_button.clicked.connect(self.apply_toc_preview)
        self.preview_bar.add_button("取消預覽").clicked.connect(self.cancel_toc_preview)
        # 剪下的章等著貼上（_show_cut_notice）；
        self.cut_notice = NoticeBar(closable=True)
        self.cut_notice.close_button.setToolTip("關閉")
        self.cut_cancel_button = self.cut_notice.add_button("取消剪下")
        self.cut_cancel_button.clicked.connect(self.cancel_cut)
        self.cut_notice.dismissed.connect(self._show_cut_notice)
        self._cut_expired = False           # 剪下之後本文變過：要重新剪下
        self._cut_timer = QTimer(self)      # 本文變動的通知裡不能改目錄：等這次輸入結束
        self._cut_timer.setSingleShot(True)
        self._cut_timer.setInterval(0)
        self._cut_timer.timeout.connect(self._on_cut_expired)
        # 目錄是空的、本文卻有很多同一種常用寫法（1 標題、#1…）：提示一鍵加成辨識章節的組合；
        self.toc_hint = NoticeBar(closable=True)
        self.toc_hint_label = self.toc_hint.label
        self.toc_hint_button = self.toc_hint.add_button("加入辨識章節")
        self.toc_hint_button.clicked.connect(self._accept_toc_hint)
        self.toc_hint.dismissed.connect(lambda: self._dismiss_toc_notice(self._toc_hint_notice))
        # 可以按 ✕ 略過，這本書之後不再提示（同樣的內容才不提示，換了別的問題照樣提示）。
        self._toc_hint_notice = None
        self._toc_hint_template = None
        self._toc_hint_format = None
        self._toc_hint_key = self._toc_hint_result = None
        self._toc_hint_timer = QTimer(self)
        self._toc_hint_timer.setSingleShot(True)
        self._toc_hint_timer.setInterval(0)
        self._toc_hint_timer.timeout.connect(self._update_toc_hint)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(S8)            # 提示列之間、提示列跟目錄之間留一點距離
        for bar in (self.preview_bar, self.cut_notice, self.toc_hint):
            row = QHBoxLayout()        # 提示列左右不貼著欄邊
            row.setContentsMargins(S8, 0, S8, 0)
            row.addWidget(bar)
            body.addLayout(row)
        body.addWidget(self.tree, 1)
        layout.addLayout(body, 1)

        self.toc_foot, foot_layout = make_column_foot()
        self.toc_count_label = ElidedLabel("")
        self.toc_count_label.setObjectName("footerLabel")
        i18n.skip(self.toc_count_label)
        foot_layout.addWidget(self.toc_count_label, 1)
        # 到最前面／到最後面：本文的游標一起到開頭／最後一個字
        self.toc_top_button = IconButton("arrow-up-to-line", "到最前面（Ctrl+Home）", ctl="sm")
        self.toc_top_button.clicked.connect(lambda: self._jump_to_document_end(False))
        self.toc_bottom_button = IconButton("arrow-down-to-line", "到最後面（Ctrl+End）", ctl="sm")
        self.toc_bottom_button.clicked.connect(lambda: self._jump_to_document_end(True))
        foot_layout.addWidget(self.toc_top_button)
        foot_layout.addWidget(self.toc_bottom_button)
        layout.addWidget(self.toc_foot)
        return column

    @staticmethod
    def _view_button(name: str):
        """「顯示」選單：只影響這一欄要顯示什麼，點一項切換、選單不關。"""
        button = MenuButton("顯示")
        button.setProperty("ctl", "sm")
        button.setAccessibleName(name)
        menu = StayOpenMenu(button)
        button.setMenu(menu)
        return button, menu

    # ------------------------------------------------------------------ 本文

    def _build_body_column(self) -> Column:
        column = Column("paper")
        column.resized.connect(self._fit_body)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._body_header = QWidget()
        self._body_header.setObjectName("columnHeader")
        self._body_header.setFixedHeight(BAR)
        self._body_header_layout = QHBoxLayout(self._body_header)
        self._body_header_layout.setSpacing(S12)
        self.place_bar = PlaceBar()
        self.place_bar.locate_requested.connect(self._reveal_current_chapter)
        self._body_header_layout.addWidget(self.place_bar, 1)
        self.view_button, menu = self._view_button("本文的顯示")
        self.proof_action = menu.addAction("校對標記")
        self.proof_action.setCheckable(True)
        self.proof_action.setChecked(True)
        self.proof_action.toggled.connect(self._on_proof_marks_toggled)
        self.proof_action.triggered.connect(
            lambda on: self._show_status("已顯示校對標記：要刪、要改的字畫上紅筆，理由在右側" if on else "已隱藏校對標記"))
        self.whitespace_action = menu.addAction("內文空格")
        self.whitespace_action.setCheckable(True)
        self.whitespace_action.toggled.connect(self._on_whitespace_toggled)
        self.whitespace_action.triggered.connect(
            lambda on: self._show_status("已顯示內文空格：半形 ·、全形 □、Tab →，行尾多餘的空白加淡底"
                                         if on else "已隱藏內文空格"))
        # 章節標記平常藏起來（1px 透明字），但它們是真的寫在檔案裡的：匯出時要不要拿掉在匯出設定
        self.markers_action = menu.addAction("章節標記")
        self.markers_action.setCheckable(True)
        self.markers_action.toggled.connect(self._on_markers_toggled)
        self._body_header_layout.addWidget(self.view_button)
        self.reading_button = QPushButton("閱讀版面")
        self.reading_button.setProperty("ctl", "sm")
        self.reading_button.setCheckable(True)
        self.reading_button.toggled.connect(self._fit_reading)
        self.reading_button.clicked.connect(self._on_reading_chosen)
        self._body_header_layout.addWidget(self.reading_button)
        layout.addWidget(self._body_header)

        self.body_notices = BodyNotices()
        layout.addWidget(self.body_notices)

        self.editor = Editor()
        self.editor.set_first_line_gap(BODY_TOP)
        self.editor.setObjectName("bodyText")
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.editor.setAccessibleName("本文")
        self.editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.editor.customContextMenuRequested.connect(self._show_editor_context_menu)
        self.editor.undo_requested.connect(self._undo)
        self.editor.redo_requested.connect(self._redo)
        self.editor.zoom_requested.connect(self._on_editor_zoom)
        self.editor.file_dropped.connect(self._open_dropped_file)
        self._line_count = 1                # 本文幾行；整份替換的途中不逐次換算（_track_lines）
        self._replacing_text = False
        self.editor.document().contentsChange.connect(self._track_lines)
        self.editor.textChanged.connect(self._on_editor_text_changed)
        self.editor.verticalScrollBar().valueChanged.connect(self._on_body_scrolled)
        # 視窗、欄寬變了：原本看得到的游標可能到了畫面外面。排好之後再看，拖曳途中連著好幾次只算一次
        self._port_timer = QTimer(self)
        self._port_timer.setSingleShot(True)
        self._port_timer.timeout.connect(self._on_body_scrolled)
        self.editor.port_changed.connect(lambda: self._port_timer.start(0))
        layout.addWidget(self.editor, 1)
        self._body_foot = self._build_body_foot()
        layout.addWidget(self._body_foot)
        self._fit_body(column.width())
        self._build_state_page(column)
        return column

    def _build_state_page(self, column: Column):
        """還沒有本文時蓋在本文欄上的那一頁（pages.StatePage）；本文區在它底下，焦點也在那裡，可以直接貼上、打字。"""
        self.state_page = StatePage(column)
        self.state_page.open_requested.connect(self.open_file)
        self.state_page.reload_requested.connect(self._on_page_reload)
        self.state_page.lossy_requested.connect(self._on_page_lossy)
        self.state_page.cancelled.connect(self._on_page_cancelled)
        self.state_page.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)       # 按右鍵照樣可以貼上
        self.state_page.customContextMenuRequested.connect(
            lambda _pos: self._show_editor_context_menu(self.editor.viewport().rect().center()))
        self.editor.composing.connect(self._fit_state_page)
        self.editor.blank_confirmed.connect(self.open_file)

    def _fit_state_page(self, composing: bool = False):
        """整頁的狀態要不要出現：沒有本文才出現；正在用輸入法組字時先讓開，看得到打了什麼。"""
        blank = self._on_page() and not composing
        self.editor.set_blank(blank)
        if self.state_page.isHidden() == blank:
            self.state_page.setVisible(blank)
            self.state_page.raise_()
        for widget in (self._body_header, self._body_foot, self.toc_foot):
            widget.setVisible(not blank)

    def _build_body_foot(self) -> QWidget:
        """本文的底列：行欄位、選取字數、狀態文字（中間，放不下就截）、讀取編碼、縮放。"""
        foot, layout = make_column_foot()
        self.cursor_position_label = QLabel("第 1 行，第 1 欄")
        self.cursor_position_label.setObjectName("footerLabel")
        # 每次移動游標都會重寫；切換繁簡時由 _update_cursor_position_label 自己重畫。
        i18n.skip(self.cursor_position_label)
        layout.addWidget(self.cursor_position_label)
        # 選取文字時顯示幾個字（檢查廣告長度、抓一段的字數）；沒選取就不顯示
        self.selection_label = QLabel("")
        self.selection_label.setObjectName("footerLabel")
        i18n.skip(self.selection_label)
        self.selection_label.hide()
        layout.addWidget(self.selection_label)
        self.status_label = ElidedLabel("")
        self.status_label.setObjectName("footerLabel")
        i18n.skip(self.status_label)       # 訊息裡有檔名、章名：轉換在 _show_status 做
        layout.addSpacing(S8)
        layout.addWidget(self.status_label, 1)
        self.encoding_button = EncodingButton(ENCODING_CHOICES)
        self.encoding_button.chosen.connect(self._on_encoding_changed)
        self.encoding_button.hide()
        layout.addWidget(self.encoding_button)
        self.zoom_stepper = ZoomStepper()
        self.zoom_stepper.stepped.connect(self._on_editor_zoom)
        layout.addWidget(self.zoom_stepper)
        self._build_reading(layout)
        return foot

    def _fit_body(self, width: int):
        """本文欄變寬、變窄：左右留白、底列收掉哪些。"""
        left, right = body_margins(width, self._notes_shown)
        if self._reading:                       # 窄一點的一欄，放在中間
            text = READ_WIDE * self.editor.font().pixelSize()
            left = right = max(left, (width - SCROLL_W - text) // 2)
        self.editor.set_side_margins(left, right)
        self._body_header_layout.setContentsMargins(left, 0, S12, 0)
        self.cursor_position_label.setVisible(width >= _ROOMY and not self._reading)
        self.encoding_button.set_wanted(not self._reading)
        self.encoding_button.set_brief(width < _BRIEF)
        self.body_notices.set_left(left)

    def set_note_column(self, shown: bool):
        """右側旁註欄。沒有旁註時收起來，本文用滿寬度，不留一塊空白。"""
        self._notes_shown = shown
        self._fit_body(self.body_column.width())

    # ------------------------------------------------------------------
    # 有沒有開檔、可不可以復原
    # ------------------------------------------------------------------

    def _set_document_actions_enabled(self, enabled: bool):
        for widget in (self.one_click_button, self.save_button, self.rescan_button, self.toc_fold_button,
                       self.toc_view_button, self.toc_top_button, self.toc_bottom_button, self.reading_button,
                       *self.index_tabs.buttons.values()):
            widget.setEnabled(enabled)
        self.metadata_bar.set_document(enabled)
        self.top_bar.set_open(enabled)
        self._fit_state_page()
        if not enabled:
            if self._reading or self._panel_key not in (None, "find"):
                self._pending_side_panel = self._before_reading if self._reading else self._panel_key       # 下一次開檔照樣打開
            self._before_reading = None
            self._read_before_find = False
            self._set_active_side_panel(None)
        self._fit_reading()
        self._show_columns()
        self._update_history_buttons()
        self._refresh_export_name()

    def _update_history_buttons(self):
        """復原／重做按鈕：沒有可以退回或重做的步驟時變灰。打字到一半、
        還沒被計時器存成一步時，也算可以復原。"""
        typing = self._typing_checkpoint_timer.isActive()
        self.undo_button.setEnabled(self._history_position > 0 or typing)
        self.redo_button.setEnabled(not typing and self._history_position < len(self._history) - 1)

    # ------------------------------------------------------------------
    # 開關清單
    # ------------------------------------------------------------------

    def _set_active_side_panel(self, panel: QWidget | None):
        """打開某一張清單（side_panels 的其中一張），None＝收起來。"""
        if panel is not None and self._reading:     # 打開清單就離開閱讀版面
            self._before_reading = None
            self.leave_reading()
        self._panel_key = next((key for key, widget in self.side_panels.items() if widget is panel), None)
        if panel is not self.find_bar:
            self.editor.setExtraSelections([])      # 關掉搜尋面板就把反白收掉
        if panel is not None:
            self._toc_in_front = False
        self._show_columns()
        self._follow_current_list()

    def _open_panel(self, key: str | None):
        self._set_active_side_panel(self.side_panels.get(key))

    def _panel_visible(self) -> str | None:
        """現在看得到哪一張清單：窄視窗在看目錄時，清單開著也看不到。"""
        return None if self._narrow and self._toc_in_front else self._panel_key

    def _show_columns(self):
        """照「開著哪一張清單」「窄不窄」「在看目錄還是清單」決定哪幾欄看得到。"""
        shown = self._panel_visible()
        toc = not self._narrow or shown is None
        focus = QApplication.focusWidget()
        leaving = focus is not None and any(
            column.isAncestorOf(focus) and not stays
            for column, stays in ((self.list_column, shown is not None), (self.toc_column, toc)))
        for key, panel in self.side_panels.items():
            if panel.isHidden() == (key == self._panel_key):
                panel.setVisible(key == self._panel_key)
        self.columns.show_columns(listing=shown is not None, toc=toc, narrow=self._narrow)
        self._locate_timer.start()
        with_toc = self._narrow and self.tree.isEnabled() and self._document_open
        self.index_tabs.set_narrow(self._narrow, with_toc)
        self.index_tabs.set_active(shown or (TOC_TAB if with_toc else None))
        self._fit_height()                 # 窄視窗開檔後多了「目錄」那一項，可能就放不下了
        if leaving:                        # 焦點所在的那一欄收起來：不能讓 Qt 隨便挑下一個
            (self.tree if toc else self.side_panels[shown].focus_target()).setFocus()

    def _view_toc(self):
        """窄視窗切到目錄；清單還開著，放大之後兩欄都在。"""
        self._toc_in_front = True
        self._show_columns()

    def _on_tab_chosen(self, key: str, by_mouse: bool):
        """功能列按了一項：打開那一張，再按一次收起（窄視窗是切到目錄）。用滑鼠打開時焦點進清單；
        用鍵盤時留在標籤上，可以接著看下一張。尋找一律進輸入框。"""
        if key == TOC_TAB:
            self._view_toc()
        elif key == "find":
            self.toggle_find_bar()
            return
        elif key != self._panel_visible():
            self._open_panel(key)
        elif self._narrow:
            self._view_toc()
        else:
            self._open_panel(None)
        if by_mouse:
            shown = self._panel_visible()
            if shown is not None:
                self.side_panels[shown].focus_target().setFocus(Qt.FocusReason.OtherFocusReason)
            elif key == TOC_TAB:
                self.tree.setFocus(Qt.FocusReason.OtherFocusReason)

    def _open_pending_side_panel(self):
        """開檔後，把上次開著的清單打開。"""
        key, self._pending_side_panel = self._pending_side_panel, None
        if self.reading_button.isChecked():       # 閱讀版面沒有清單：離開時再打開
            self._before_reading = key
        elif key in self.side_panels and self._panel_key is None:
            front = self._toc_in_front
            self._open_panel(key)
            if front:
                self._view_toc()

    # ---- 尋找

    def toggle_find_bar(self):
        if not self.raw_lines:
            return
        if self._panel_visible() == "find":
            self.close_find_bar()
        else:
            self._show_find()
            self.find_bar.focus_input()

    def open_replace(self):
        """Ctrl+H: open find & replace (never closes it) with the replace box unfolded."""
        if not self.raw_lines:
            return
        self._show_find()
        self.find_bar.focus_replace()

    def _show_find(self):
        if self._panel_key != "find":
            self._read_before_find = self._reading
            self._before_find = (self._before_reading if self._reading else self._panel_key, self._toc_in_front)
        if self._panel_visible() != "find":
            self._open_panel("find")
            self.find_bar.refresh()

    def close_find_bar(self):
        """關掉尋找：回到打開它之前的清單，焦點回到本文。"""
        if self._panel_key == "find":
            inside = self.find_bar.isAncestorOf(QApplication.focusWidget() or self)
            before, front = self._before_find
            self._set_active_side_panel(self.side_panels.get(before))
            if front:
                self._view_toc()
            if inside:
                self.editor.setFocus()
            if self._read_before_find:
                self._read_before_find = False
                self.reading_button.setChecked(True)
        self.editor.setExtraSelections([])

    def _find_open(self) -> bool:
        """尋找開著（窄視窗正在看目錄時也算）：本文改了結果要作廢、換主題要重畫反白。"""
        return self._panel_key == "find"

    # ---- Esc

    def _on_escape(self):
        """Esc 一次收一樣，由近到遠：整頁的「正在開啟」「編碼不符」 → 辨識章節視窗 → 閱讀版面 → 取消剪下 → 收起尋找取代 →
        清掉本文上的跳轉底色（從視窗點一列跳過來的） → 從本文回到檢查清單 → 清單的多選 → 目前這一筆 →
        收起開著的清單（窄視窗是切到目錄，清單不關）。"""
        listing = self.finding_panels.get(self._panel_visible())
        if self.state_page.on_escape():
            pass
        elif self._tool_dialogs:
            self._close_tool_dialogs()
        elif self._reading:
            self.leave_reading()
            self._show_status("已離開閱讀版面")
        elif self._cut_state is not None:
            self.cancel_cut()
        elif self._panel_visible() == "find":
            self.close_find_bar()
        elif self.editor.extraSelections() and not self._find_open():
            self.editor.setExtraSelections([])
        elif listing is not None and self.editor.hasFocus():
            listing.focus_target().setFocus(Qt.FocusReason.OtherFocusReason)
        elif listing is not None and listing.let_go():
            pass
        elif self._panel_visible() is not None:
            if self._narrow:
                self._view_toc()
            else:
                self._set_active_side_panel(None)

    # ------------------------------------------------------------------
    # 視窗大小
    # ------------------------------------------------------------------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._close_popups()
        self._fit_window()

    def _fit_window(self):
        """寬窄、高矮跨過界線時換版面。"""
        narrow = self.width() < NARROW_BELOW
        if narrow != self._narrow:
            # 正在目錄上操作時縮小：留在目錄
            if narrow and self.toc_column.isAncestorOf(QApplication.focusWidget() or self):
                self._toc_in_front = True
            self._narrow = narrow
            self._show_columns()
        self._fit_height()

    def _fit_height(self):
        """功能列放不下就整個換矮的版面；用不壓縮時的高度判斷，換了之後不會又跳回來。"""
        low = self.height() - self.top_bar.height_for(self.width(), low=False) < self.index_tabs.wanted_height()
        self.top_bar.set_low(low)
        self.index_tabs.set_low(low)

    @staticmethod
    def _close_popups():
        """改視窗大小時收起選單：選單是照按下去那一刻的位置放的，視窗動了就對不上。"""
        popup = QApplication.activePopupWidget()
        if isinstance(popup, QMenu):
            popup.close()
        elif popup is not None and isinstance(popup.parentWidget(), QComboBox):
            popup.parentWidget().hidePopup()

    # ------------------------------------------------------------------
    # F6：在上方、功能列、清單、目錄、本文之間跳
    # ------------------------------------------------------------------

    def _zones(self) -> list:
        """現在到得了的區：（那一區, 跳過去時焦點放在哪裡）。"""
        title = self.metadata_bar.title_input
        zones = [(self.top_bar, title if title.isEnabled() else self.open_button)]
        if self.index_tabs.stop().isEnabled():
            zones.append((self.index_tabs, self.index_tabs.stop()))
        shown = self._panel_visible()
        if shown is not None:
            zones.append((self.list_column, self.side_panels[shown].focus_target()))
        if not self.toc_column.isHidden():
            zones.append((self.toc_column, self.tree))
        zones.append((self.body_column, self.editor))
        return [zone for zone in zones if not self._tool_dialogs or zone[0] in (self.toc_column, self.body_column)]

    def _jump_zone(self, direction: int):
        zones = self._zones()
        focus = QApplication.focusWidget()
        current = next((index for index, (zone, _target) in enumerate(zones)
                        if focus is not None and zone.isAncestorOf(focus)), None)
        if current is None:
            index = 0 if direction > 0 else len(zones) - 1
        else:
            index = (current + direction) % len(zones)
        self._widget_polisher.use_keyboard()
        zones[index][1].setFocus(Qt.FocusReason.ShortcutFocusReason)


_MENU_NAME_WIDTH = 300     # 選單最上面的檔名最寬多少，再長就省略中間
_MENU_NAME_TAIL = 20       # 省略時後面留幾個字：作者、副檔名和檔案大小
