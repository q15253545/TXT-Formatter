"""主視窗：視窗大小、多螢幕與顯示比例，以及記住／還原上次的介面狀態（ui_state.json）。

MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication

from core.chapter_parse import SPECIAL_LEVELS
from core.filename_meta import LEGACY_DEFAULT_TEMPLATES
from core.script_convert import SCRIPT_CHOICES
from core.persistence import load_window_state

from . import fonts, i18n, icons, window_frame
from .columns import LIST, NARROW, TOC
from .options_panel import default_options
from .theme import THEMES
from .window_common import DEFAULT_WINDOW_SIZE, EDITOR_ZOOM_MAX, EDITOR_ZOOM_MIN

# 記在 ui_state.json 的欄寬：0＝沒拖過，用預設
_WIDTH_KEYS = {"side_width": LIST, "toc_width": TOC, "narrow_width": NARROW}
# 記住的清單代號（尋找不記）；「content」是清單拆成非正文、標點之前的代號
_REMEMBERED_PANELS = {"chapter": "chapter", "ad": "ad", "punct": "punct", "options": "options", "content": "ad"}


class WindowStateMixin:
    def _restore_window_geometry(self):
        """還原上次的大小與位置；沒有紀錄就依螢幕可用區域決定。"""
        state = load_window_state()
        if state is not None:
            self.setGeometry(state["x"], state["y"], state["width"], state["height"])
            self._start_maximized = state["maximized"]
        else:
            screen = QGuiApplication.primaryScreen()
            available = screen.availableGeometry() if screen else QRect(0, 0, *DEFAULT_WINDOW_SIZE)
            width = min(DEFAULT_WINDOW_SIZE[0], int(available.width() * 0.9))
            height = min(DEFAULT_WINDOW_SIZE[1], int(available.height() * 0.9))
            self.resize(width, height)
            self.move(available.center().x() - width // 2, available.center().y() - height // 2)
            self._start_maximized = False

    def _current_screen(self):
        handle = self.windowHandle()
        return (handle.screen() if handle is not None else None) or QGuiApplication.primaryScreen()

    def _fit_to_screen(self):
        """把視窗夾回目前螢幕的可用範圍。

        直立螢幕、換螢幕、改顯示比例之後，原本的大小可能比整個桌面還大，
        視窗就會有一部分在畫面外而且拉不回來。"""
        screen = self._current_screen()
        if screen is None or self.isMaximized() or self.isFullScreen():
            return
        available = screen.availableGeometry()
        width = min(self.width(), available.width())
        height = min(self.height(), available.height())
        x = min(max(self.x(), available.left()), available.right() - width + 1)
        y = min(max(self.y(), available.top()), available.bottom() - height + 1)
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _on_screen_changed(self, _screen=None):
        """換螢幕或顯示比例改變：圖示要照新的比例重畫，視窗要夾回可用範圍。"""
        screen = self._current_screen()
        scale = screen.devicePixelRatio() if screen else None
        icons.set_device_scale(scale)
        fonts.set_device_scale(scale)
        self._connect_screen_signals(screen)
        self._apply_theme()
        self._widget_polisher.refit_hinting()
        self._fit_to_screen()

    def _connect_screen_signals(self, screen):
        """只接目前這一台螢幕的訊號，換螢幕時把舊的斷掉。"""
        previous = getattr(self, "_watched_screen", None)
        if previous is screen:
            return
        if previous is not None:
            for signal in (previous.geometryChanged, previous.availableGeometryChanged,
                           previous.logicalDotsPerInchChanged, previous.physicalDotsPerInchChanged):
                try:
                    signal.disconnect(self._on_screen_metrics_changed)
                except (RuntimeError, TypeError):
                    pass
        self._watched_screen = screen
        if screen is not None:
            for signal in (screen.geometryChanged, screen.availableGeometryChanged,
                           screen.logicalDotsPerInchChanged, screen.physicalDotsPerInchChanged):
                signal.connect(self._on_screen_metrics_changed)

    def _on_screen_metrics_changed(self, *_args):
        self._on_screen_changed()

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_screen_watch_ready", False):
            return
        self._screen_watch_ready = True
        handle = self.windowHandle()
        if handle is not None:
            handle.screenChanged.connect(self._on_screen_changed)
        self._on_screen_changed()
        if getattr(self, "_start_maximized", False):
            self.showMaximized()

    def _collect_ui_state(self) -> dict:
        """關閉前的介面狀態。只記「怎麼用這個程式」的偏好，不記跟某個檔案
        綁在一起的東西（編碼、結構、選取的章節…）。"""
        # 尋找開著時記的是打開它之前的那一張
        panel = self._before_find[0] if self._panel_key == "find" else self._before_reading if self._reading else self._panel_key
        state = dict(self._ui_state)      # 各對話框的勾選已經記在這裡
        state.update({
            "theme": self.theme_name,
            "simplified": self.simplified,
            "editor_zoom": self._editor_zoom,
            "show_title_markers": self.markers_action.isChecked(),
            "strip_markers_on_export": self._strip_markers_on_export,
            "ask_old_files_on_export": self._ask_old_files_on_export,
            "export_format": self.export_format,
            "export_split": self.export_split,
            "show_whitespace": self.whitespace_action.isChecked(),
            "side_panel": self._pending_side_panel or panel,
            **{key: self.columns.widths[name] for key, name in _WIDTH_KEYS.items()},
            "toc_compact_mode": self.toc_compact_mode,
            "toc_word_counts": self.toc_shows_words,
            "one_click_format": self.options_panel.options_state(),
            "missing_mode": self.chapter_panel.missing_mode(),
            "title_tail_allowed": self.title_tail_allowed,
            "title_tail_custom": self.title_tail_custom,
            "find_regex": self.find_bar.regex_button.isChecked(),
            "find_replace_open": self.find_bar.replace_open(),
            "finding_lists": {kind: panel.state() for kind, panel in self.finding_panels.items()},
            "show_proof_marks": self.proof_action.isChecked(),
            "reading_view": self.reading_button.isChecked() or self._read_before_find,
            "window_sizes": {key: list(size) for key, size in window_frame.sizes.items()},
            # 取消預覽只暫停這本書：記住的是原本的開關
            "infer_volumes": (self._suspended_previews or (None, self._infer_volumes))[1],
            "merge_titles": (self._suspended_previews or (self._merge_titles, None))[0],
            "disabled_words": sorted(self.disabled_words),
            "special_levels": dict(self.special_levels),
            "max_title_length": self.max_title_length,
            "filename_ongoing": self.filename_ongoing,
            "filename_completed": self.filename_completed,
        })
        if self._filename_script_chosen:
            state["filename_script"] = self.filename_script
        else:
            state.pop("filename_script", None)
        return state

    def _restore_ui_state(self):
        """把上次的介面狀態套回來。每一項都獨立檢查，存檔裡缺的或壞的就用預設值。"""
        state = self._ui_state
        name = state.get("theme")
        if isinstance(name, str) and name in THEMES and name != self.theme_name:
            self.set_theme(name)
        if state.get("simplified") and i18n.available():
            self.set_language(True)
        zoom = state.get("editor_zoom")
        if isinstance(zoom, int) and EDITOR_ZOOM_MIN <= zoom <= EDITOR_ZOOM_MAX and zoom != 100:
            self._set_zoom(zoom)
        self._strip_markers_on_export = bool(state.get("strip_markers_on_export", True))
        self._ask_old_files_on_export = bool(state.get("ask_old_files_on_export", True))
        self._set_export_format(state.get("export_format", "TXT"))
        self.export_split = bool(state.get("export_split", False)) and self.export_format == "TXT"
        if state.get("show_title_markers"):
            self.markers_action.setChecked(True)
        if state.get("show_whitespace"):
            self.whitespace_action.setChecked(True)
        self.toc_compact_mode = bool(state.get("toc_compact_mode"))
        self.toc_compact_action.setChecked(self.toc_compact_mode)
        self.toc_shows_words = bool(state.get("toc_word_counts"))
        self.toc_words_action.setChecked(self.toc_shows_words)
        # 排版設定就是一鍵排版的設定：沒存過就用內建的常用組合
        if isinstance(state.get("one_click_format"), dict):
            self.options_panel.restore_options_state(state["one_click_format"])
        else:
            self.options_panel.set_options(default_options())
        self.chapter_panel.set_missing_mode(state.get("missing_mode"))
        if isinstance(state.get("title_tail_custom"), str):
            self.title_tail_custom = state["title_tail_custom"]
        tail = state.get("title_tail_allowed")
        if isinstance(tail, str):
            self.title_tail_allowed = tail
        # 現在的畫面沒有對應的東西
        for obsolete in ("splitter", "metadata_expanded", "review_types", "mark_confidence"):
            state.pop(obsolete, None)
        for key, name in _WIDTH_KEYS.items():
            if isinstance(state.get(key), int):
                self.columns.widths[name] = max(0, state[key])
        self.columns.fit()
        if state.get("find_regex"):
            self.find_bar.regex_button.setChecked(True)
        self.find_bar.set_replace_open(bool(state.get("find_replace_open")))
        # 清單要等有檔案才能開（沒有檔案時功能列是停用的）。
        panel = state.get("side_panel")
        self._pending_side_panel = _REMEMBERED_PANELS.get(panel) if isinstance(panel, str) else None
        self._infer_volumes = bool(state.get("infer_volumes"))
        self.chapter_panel.set_infer_volumes(self._infer_volumes)
        self._merge_titles = bool(state.get("merge_titles"))
        self.chapter_panel.set_merge_titles(self._merge_titles)
        if isinstance(state.get("disabled_words"), list):
            self.disabled_words = frozenset(str(word) for word in state["disabled_words"])
        if isinstance(state.get("special_levels"), dict):
            self.special_levels = {key: level for key, level in state["special_levels"].items()
                                   if key in SPECIAL_LEVELS and level in (1, 2) and level != SPECIAL_LEVELS[key]}
        if isinstance(state.get("max_title_length"), int) and 10 <= state["max_title_length"] <= 200:
            self.max_title_length = state["max_title_length"]
        for key in ("filename_ongoing", "filename_completed"):
            if isinstance(state.get(key), str) and state[key].strip():
                setattr(self, key, LEGACY_DEFAULT_TEMPLATES.get(state[key].strip(), state[key]))
        if state.get("filename_script") in SCRIPT_CHOICES:
            self.filename_script, self._filename_script_chosen = state["filename_script"], True
        self._load_chapter_settings()
        self._load_ad_settings()
        self._load_punct_settings()
        lists = state.get("finding_lists")
        for kind, panel in self.finding_panels.items():
            panel.restore(lists.get(kind) if isinstance(lists, dict) else None)
        self.proof_action.setChecked(bool(state.get("show_proof_marks", True)))
        self.reading_button.setChecked(bool(state.get("reading_view")))
        window_frame.sizes.clear()
        saved = state.get("window_sizes")
        window_frame.sizes.update(saved if isinstance(saved, dict) else {})
        # 還原過程中各項會寫狀態文字，最後統一改回來。
        self._show_status("準備就緒")
