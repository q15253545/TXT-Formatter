"""主視窗：工具視窗（繁簡轉換、辨識章節、新增章節、接續更新…）。

辨識章節是非模式的：開著時目錄和本文照樣能用（可以從本文複製一行標題），其他地方蓋住、滑鼠鍵盤都到不了；
切回視窗時照文字版本決定要不要重算（_open_tool_dialog）。其餘都是模式視窗。
MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

import dataclasses
import os

import shiboken6
from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication, QDialog, QTableWidget, QTextEdit, QWidget

from core.chapter_update import (
    LONGER, MISSING, NEW, append_all, apply_update, dominant_script, plan_update, toc_entries,
)
from core.encoding import strip_invisible_chars
from core.persistence import ui_state_unread
from core.script_convert import (
    DEFAULT_VOCABULARY, convert_with_word_lists, opencc_available, parse_keep_words, parse_vocabulary,
)
from core.structure_builder import build_document_structure
from core.line_diff import in_order
from core.insert_suggestions import get_insert_suggestions, taken_numbers

from . import dialogs, i18n
from .app_log import action
from .background import prefer_foreground, user_busy
from .chapter_update_dialog import APPEND_ALL, OTHER_FILE, ChapterUpdateDialog
from .insert_title_dialog import InsertTitleDialog
from .progress import Progress
from .script_convert_dialog import ScriptConvertDialog
from .recognition_dialog import RecognitionDialog
from .theme import active_tokens, rgba
from .widgets import qcolor
from .window_common import (
    AUTO_TOC_REFRESH_SECONDS, _chapter_line_mapper, remember_line_rows, same_row,
)
from .window_files import UPDATE


_BIG_UPDATE = 3_000_000                    # 新檔超過幾個字，一開始就寫正在比對
_CONVERTED = {"簡體轉繁體": "轉成繁體", "簡體轉繁體（台灣用語）": "轉成繁體，改用台灣用語", "繁體轉簡體": "轉成簡體"}


class _Cover(QWidget):
    """工具視窗開著時蓋在不能用的那一塊上面：畫淡一點，滑鼠、滾輪都停在這裡。點了就回到那個工具視窗。"""

    def __init__(self, target: QWidget, clicked):
        super().__init__(target)
        self._clicked = clicked
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        target.installEventFilter(self)
        self.hide()

    def eventFilter(self, target, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(target.rect())
        return False

    def cover(self):
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()

    def mousePressEvent(self, _event):
        self._clicked()

    def contextMenuEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        event.accept()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), qcolor(rgba(active_tokens().desk, 0.45)))
        painter.end()


class ToolWindowsMixin:
    # ------------------------------------------------------------------ 工具視窗開著時，目錄和本文以外的地方不能用

    def _build_covers(self):
        self._covers = [_Cover(area, self._raise_tool_dialog) for area in (self.top_bar, self.index_tabs, self.list_column)]

    def _raise_tool_dialog(self):
        for dialog in self._tool_dialogs.values():
            dialog.raise_()
            dialog.activateWindow()

    def _unless_covered(self, slot):
        """快捷鍵的動作在蓋住的地方（開檔、匯出、清單、尋找…）：工具視窗開著時不做。"""
        def run(*_args):
            if not self._tool_dialogs:
                slot()
        return run

    def _cover_the_rest(self, covered: bool):
        application = QApplication.instance()
        if covered:
            self._close_popups()
            for cover in self._covers:
                cover.cover()
            application.focusChanged.connect(self._keep_focus_out)
        else:
            application.focusChanged.disconnect(self._keep_focus_out)
            for cover in self._covers:
                cover.hide()

    def _keep_focus_out(self, _old, new):
        """用 Tab、提示列的按鈕走到蓋住的地方：焦點放回本文。"""
        if new is not None and any(cover.parentWidget().isAncestorOf(new) for cover in self._covers):
            self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    @action
    def open_insert_title_dialog(self):
        if not self.editor.toPlainText().strip():
            return
        insert_index = self.editor.textCursor().blockNumber()
        self._sync_raw_lines()
        insert_index = min(insert_index, len(self.raw_lines))
        recognized_indices = sorted(set(self.chapter_raw_map.values()))
        suggestions, default_kind = get_insert_suggestions(self.raw_lines, recognized_indices, insert_index)
        self._close_tool_dialogs()

        near = [next((line for line in rows if line.strip()), "")[:200]
                for rows in (reversed(self.raw_lines[:insert_index]), self.raw_lines[insert_index:])]
        dialog = InsertTitleDialog(suggestions, default_kind, self, before=near[0], after=near[1],
                                   taken=taken_numbers(self.raw_lines, recognized_indices, insert_index))
        try:
            accepted = dialogs.run(dialog) == QDialog.DialogCode.Accepted
            generated = dialog.result_text
        finally:
            dialog.deleteLater()
        if not accepted:
            return

        lines = self.raw_lines
        previous_is_blank = insert_index == 0 or not lines[insert_index - 1].strip()
        current_is_blank = insert_index >= len(lines) or not lines[insert_index].strip()
        leading = "" if previous_is_blank else "\n"
        trailing = "\n" if current_is_blank else "\n\n"
        generated_line = insert_index + (0 if previous_is_blank else 1)

        block = self.editor.document().findBlockByNumber(insert_index)
        position = block.position() if block.isValid() else len(self.editor.toPlainText())
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(position)
        cursor.insertText(leading + generated + trailing)
        cursor.endEditBlock()

        self._sync_raw_lines()
        self._rebuild_toc()
        for item, raw_index in self.chapter_raw_map.items():
            if raw_index == generated_line:
                self._select_and_jump(item)
                break
        self._checkpoint_document()
        self._show_status(f"已新增章節：{generated}")

    def _open_tool_dialog(self, key: str, create, reload, on_closed=None):
        """開一個「開著也能編輯本文」的工具對話框。

        非模式，本文隨時可以改，所以對話框手上的本文快照可能過期：每次切回對話框時
        （_ToolDialogWatcher）比對文字版本，改過就呼叫 reload 用新的本文重算。

        create()：建立對話框；reload(dialog)：用目前的本文重算；
        on_closed(dialog, accepted)：關閉時要做的事（記住設定、套用結果）。"""
        existing = self._tool_dialogs.get(key)
        if existing is not None:
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return None
        # 一次只開一個工具視窗：開新的之前先把其他開著的關掉（照常記住它們的設定）。
        self._close_tool_dialogs()
        # 背景執行緒（字色標示、辨識章節）可能正在跑或馬上要開始：建視窗、畫視窗這一段畫面優先
        prefer_foreground()
        dialog = create()
        dialog._tool_version = self._text_version
        dialog._tool_reload = reload
        dialog.installEventFilter(self._tool_dialog_watcher)
        dialog.finished.connect(
            lambda result, d=dialog: self._on_tool_dialog_finished(key, d, result, on_closed))
        # 在表格上點兩下：跳到本文那一行，並把焦點交給本文，可以直接改。
        for table in dialog.findChildren(QTableWidget):
            table.doubleClicked.connect(self._focus_editor_from_tool)
        self._tool_dialogs[key] = dialog
        self._cover_the_rest(True)
        dialog.show()
        return dialog

    def _close_tool_dialogs(self):
        for dialog in list(self._tool_dialogs.values()):
            dialog.reject()

    def _focus_editor_from_tool(self, *_args):
        self.activateWindow()
        self.raise_()
        self.editor.setFocus()

    def _refresh_tool_dialog(self, dialog) -> bool:
        """本文在對話框上次分析之後改過，就讓它重算；有重算回傳 True。"""
        if getattr(dialog, "_tool_version", None) is None or dialog._tool_version == self._text_version:
            return False
        if getattr(dialog, "_tool_waiting", False):
            return True
        self._sync_raw_lines()
        if self.raw_lines and any(line.strip() for line in self.raw_lines) and self._toc_behind():
            # 大檔：目錄在背景辨識，視窗先停用（舊結果的行號已經不對，不能讓人照著勾、套用），好了再重算
            dialog._tool_waiting = True
            dialog.setEnabled(False)
            self._show_status("目錄更新中，完成後重新檢查")

            def ready():
                if not shiboken6.isValid(dialog) or dialog not in self._tool_dialogs.values():
                    return
                dialog._tool_waiting = False
                dialog.setEnabled(True)
                self._refresh_tool_dialog(dialog)
            self._when_toc_current(ready)
            return True
        dialog._tool_reload(dialog)
        dialog._tool_version = self._text_version
        return True

    def _defer_until_toc_current(self, reopen) -> bool:
        """開工具視窗前目錄落後本文、又是大檔：先在背景辨識（畫面不卡），好了再呼叫 reopen 開視窗。
        回傳 True＝已經改成等一下再開。"""
        if not self._toc_behind():
            return False
        self._show_status("目錄更新中，完成後開啟視窗")
        self._when_toc_current(reopen)
        return True

    def _on_tool_dialog_finished(self, key, dialog, result, on_closed):
        self._tool_dialogs.pop(key, None)
        self._cover_the_rest(False)
        self.editor.setExtraSelections([])
        try:
            if on_closed is not None:
                on_closed(dialog, result == QDialog.DialogCode.Accepted)
        finally:
            # 對話框留著整份 raw_lines 與整張表格；明確釋放，不然一直開一直
            # 累積到主視窗關閉為止。
            dialog.deleteLater()

    def _replace_text_from_tool(self, lines: list, rows=None, volumes=()):
        """清單、工具視窗改完的整份本文：拆行、接行、刪行會改變行數，交給
        _sync_raw_lines 比對新舊兩版搬章節狀態。rows：新的每一行原本是第幾行，知道就給，不用比對；
        整段搬過位置的（不是由小到大）也可以。volumes：目錄上要當成卷的是哪幾行（原本的行號）。"""
        places, moved = None, False        # 原本的第幾行 → 現在的第幾行
        if rows is not None:
            lines, rows = (lines, rows) if lines else ([""], [0])
            remember_line_rows(self.raw_lines, lines, rows)
            moved = not in_order(rows)
            if moved or volumes:           # 一行拆成好幾行時算第一段：倒著放，前面的蓋掉後面的
                places = dict(zip(reversed(rows), range(len(rows) - 1, -1, -1)))
        text = "\n".join(lines)
        self._set_editor_text(text, "diff")
        # 換完就存成一步（在最後）：計時器還在跑的話，下面同步時會先把「文字換了、層級還沒設」存成多出來的一步
        self._typing_checkpoint_timer.stop()
        if moved:
            self._adopt_moved_lines(lines, text, places)
        else:
            self._sync_raw_lines()
        if volumes:
            volumes = {places[row] for row in volumes if row in places} if places is not None else set(volumes)
            self.force_lv1_chapters |= volumes
            self.force_lv2_chapters -= volumes
        self._rebuild_toc()
        self._checkpoint_document()

    def _adopt_moved_lines(self, lines: list, text: str, places: dict):
        """有幾章搬了位置：章節狀態照每一行實際搬到哪裡換算。比對新舊兩版只看得出「這裡刪掉、那裡多出來」，
        搬走的章的強制層級、自動標題記錄會不見。"""
        old_lines = self.raw_lines
        for attribute in ("force_lv1_chapters", "force_lv2_chapters"):
            setattr(self, attribute, {places[row] for row in getattr(self, attribute) if row in places})
        self.auto_titles = {places[row]: value for row, value in self.auto_titles.items()
                            if row in places and old_lines[row] == lines[places[row]]}
        self.raw_lines = lines
        self._mark_synced(text)
        self._push_line_map(_chapter_line_mapper(places))
        self._remap_scopes(places)

    def _context_snapshot(self, lines):
        """給背景執行緒辨識章節用的設定副本：畫面這邊之後再改規則，也不會改到正在用的那一份。"""
        return dataclasses.replace(
            self._build_context(), raw_lines=lines, user_chapter_rules=list(self.user_chapter_rules),
            auto_titles=dict(self.auto_titles), force_lv1_chapters=set(self.force_lv1_chapters),
            force_lv2_chapters=set(self.force_lv2_chapters))

    def _toc_behind(self) -> bool:
        """開工具視窗前：目錄落後本文時，重建很快的書（同打字後自動更新目錄的門檻）當場重建、回傳 False；
        大檔回傳 True，交給 _when_toc_current 在背景辨識。"""
        if self._toc_text_version == self._text_version:
            return False
        if self._toc_rebuild_seconds <= AUTO_TOC_REFRESH_SECONDS:
            self._rebuild_toc()
            return False
        return True

    def _when_toc_current(self, callback):
        """目錄跟上目前的本文之後呼叫 callback。目錄過期（剛改過本文）時在背景執行緒辨識章節
        （大檔要將近一秒），畫面這邊只填目錄，工具視窗可以先開出來（C-25）；辨識期間本文又改了就再辨識一次。"""
        self._toc_waiters.append(callback)
        if not self._toc_build_running:
            self._start_toc_build()

    def _start_toc_build(self):
        self._sync_raw_lines()
        if self._toc_text_version == self._text_version:
            waiters, self._toc_waiters = self._toc_waiters, []
            for callback in waiters:
                callback()
            return
        version = self._text_version
        ctx = self._context_snapshot(list(self.raw_lines))
        self._toc_build_running = True

        self._background.start(
            "toc-build", lambda: build_document_structure(ctx, write_text=False, toc_only=True),
            lambda structure: self._on_toc_build_finished(version, structure))

    def _on_toc_build_finished(self, version: int, structure):
        if structure is not None and version == self._text_version and user_busy():
            # 正在捲動：畫目錄、重套標題格式要零點一秒，等使用者停手再換上去。右鍵選單開著也等：選單記著按到的那一章
            QTimer.singleShot(50, self, lambda: self._on_toc_build_finished(version, structure))
            return
        self._toc_build_running = False
        if version == self._text_version and self._toc_text_version != version:
            if structure is None:
                self._rebuild_toc()
            else:
                self._populate_tree(structure)
                self._warn_timed_out_rules()
        if self._toc_waiters:
            self._start_toc_build()     # 目錄已經跟上就直接呼叫等待中的；本文又改了就再辨識一次

    def _highlight_lines(self, start_line: int, end_line: int):
        """工具視窗點了一筆：本文捲過去，那幾行加上目前這一筆的黃底（0 起算、含尾）。"""
        document = self.editor.document()
        start_block = document.findBlockByNumber(start_line)
        end_block = document.findBlockByNumber(end_line)
        if not start_block.isValid() or not end_block.isValid():
            return
        tokens = self.tokens
        # 整行（含行尾空白處）用較淡的底色，跟文字選取同色系但淺一階：
        # 使用者在這幾行裡選字複製時，選取範圍才看得出來。
        selections = []
        block = start_block
        while block.isValid() and block.blockNumber() <= end_block.blockNumber():
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(block)
            char_format = selection.format
            char_format.setBackground(QColor(tokens.hit))
            char_format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selection.format = char_format
            selections.append(selection)
            block = block.next()
        self.editor.setExtraSelections(selections)

        jump_cursor = self.editor.textCursor()
        jump_cursor.setPosition(start_block.position())
        self.editor.setTextCursor(jump_cursor)
        self.editor.centerCursor()

    @action
    def open_script_convert_dialog(self):
        """全文（或選取章節）繁簡轉換。"""
        if not self.editor.toPlainText().strip():
            return
        if not opencc_available():
            dialogs.tell(self, "繁簡轉換", "需要安裝 OpenCC 套件",
                         "安裝指令：pip install opencc-python-reimplemented")
            return
        self._close_tool_dialogs()
        self._sync_raw_lines()
        self._ensure_toc_current()
        spans = self._selected_section_spans()
        scope = [row for start, end in spans for row in range(start, min(end, len(self.raw_lines)))] if spans else []
        here = self.chapter_raw_map.get(self._place_current, self.editor.textCursor().blockNumber())
        keep_text = self._ui_state.get("script_keep_words")
        vocabulary_text = self._ui_state.get("script_vocabulary")
        dialog = ScriptConvertDialog(self, selected_count=self._selected_chapter_count() if spans else 0,
                                     mode=self._ui_state.get("script_mode"),
                                     keep_words=keep_text if isinstance(keep_text, str) else "",
                                     vocabulary=vocabulary_text if isinstance(vocabulary_text, str)
                                     else DEFAULT_VOCABULARY, lines=list(self.raw_lines), scope=scope, at=here)
        try:
            accepted = dialogs.run(dialog) == QDialog.DialogCode.Accepted
            # 詞表按取消也記住（改到一半關掉不會不見）
            self._ui_state["script_keep_words"] = dialog.keep_words_text()
            self._ui_state["script_vocabulary"] = dialog.vocabulary_text()
            if not accepted:
                return
            mode = dialog.mode()
            selected_only = dialog.selected_only()
            self._ui_state["script_mode"] = mode
            keep_words = parse_keep_words(dialog.keep_words_text())
            vocabulary = parse_vocabulary(dialog.vocabulary_text())
        finally:
            dialog.deleteLater()

        lines = list(self.raw_lines)
        if selected_only and scope:
            rows = scope
            scope_text = f"{len(self._selected_toc_items())} 個章節"
        else:
            rows = range(len(lines))
            scope_text = "全文"
        generated = "\n".join(self._convert_lines_with_progress(lines, rows, mode, keep_words, vocabulary))
        if generated == self.editor.toPlainText():
            self._hint("沒有需要轉換的字")
            return

        # 自動辨識的作品／標題快取記著舊文字，重建目錄時會把舊名稱寫回去
        # ：轉換範圍內的一起轉，建新的 dict，不改到復原快照共用的。
        converted_rows = set(rows)
        self.auto_titles = {
            row: ({**record, "title": convert_with_word_lists(record.get("title", ""), mode, keep_words, vocabulary)}
                  if row in converted_rows else dict(record))
            for row, record in self.auto_titles.items()
        }

        # 逐字轉換，行數與行的順序都沒變，所以 raw_lines 直接換掉就好，
        # 不用跑 _adopt_lines 的 difflib 比對，章節狀態的行號也原封不動。
        old_lines, self.raw_lines = self.raw_lines, generated.split("\n")
        remember_line_rows(old_lines, self.raw_lines, range(len(old_lines)))
        self._set_editor_text(generated, same_row)
        self._mark_synced(generated)
        # 章節標題的字變了，目錄要重新辨識。
        self._rebuild_toc()
        self._checkpoint_document()
        self._notify_done(f"已將{scope_text}{_CONVERTED[mode]}")

    def _convert_lines_with_progress(self, lines: list, rows, mode: str, keep_words=(),
                                     vocabulary=()) -> list:
        """逐塊做繁簡轉換，中間寫轉到第幾行。

        OpenCC 是逐字轉換，2.6 MB 實測要 6 秒、5.8 MB 的檔案十幾秒；一口氣轉完的話視窗整個沒反應，看起來就像當掉
        （卡死監看也會記一筆）。這段期間不能取消、不能關閉程式，其他操作由進行中的視窗擋住。

        OpenCC 不會增減換行，所以把一塊接起來轉、再切回去，行數仍然 1:1。
        """
        rows = list(rows)
        total = len(rows)
        chunk_size = 2000
        with Progress(self, "繁簡轉換", i18n.T(mode), cancellable=False) as progress:
            for index in range(0, total, chunk_size):
                block = rows[index:index + chunk_size]
                converted = convert_with_word_lists("\n".join(lines[row] for row in block), mode,
                                                    keep_words, vocabulary)
                for row, text in zip(block, converted.split("\n")):
                    lines[row] = text
                done = min(index + chunk_size, total)
                progress.step(done, total, f"已轉換 {done:,}／{total:,} 行，完成後才能關閉程式")
        return lines

    # ------------------------------------------------------------------ 接續更新章節

    @action
    def import_chapter_update(self, path: str | None = None):
        """把新下載的同一本書跟本文比對，勾選的章節加入本文（core/chapter_update.py）。
        path 是 None 時先開選檔視窗；視窗裡按「換一個檔案」也回到選檔。"""
        if not self._has_document():
            return
        while True:
            if path is None:
                path = self._pick_file(UPDATE)
                if not path:
                    return
            loaded = self._load_update_source(path)
            if loaded is None:
                return
            if loaded == dialogs.OTHER_FILE:
                path = None
                continue
            new_lines, new_entries, plan, convert_mode = loaded
            convert_label = None
            if convert_mode:
                convert_label = ("新檔是簡體，加入時轉成繁體" if convert_mode != "繁體轉簡體" else "新檔是繁體，加入時轉成簡體")
            dialog = ChapterUpdateDialog(os.path.basename(path), plan, new_lines,
                                         [entry["row"] for entry in new_entries], convert_label, self)
            dialogs.run(dialog)
            if dialog.choice == OTHER_FILE:
                path = None
                continue
            if dialog.choice is None:
                return
            mode = convert_mode if dialog.convert_enabled() else None
            if dialog.choice == APPEND_ALL:
                self._append_whole_update(new_lines, mode)
            else:
                self._apply_chapter_update(new_lines, new_entries, plan, dialog.checked(), mode)
            return

    def _load_update_source(self, path: str):
        """讀新檔、辨識章節（照目前的辨識設定）、跟本文比對：回傳（新檔的行, 目錄項目, 比對結果, 繁簡轉換）；
        沒有讀成（讀不到、使用者取消）回傳 None，要換一個檔案回傳 dialogs.OTHER_FILE。"""
        with Progress(self, "接續更新章節", os.path.basename(path)) as progress:
            read = self._read_or_ask(path, None, UPDATE, progress)
            if read is None or read == dialogs.OTHER_FILE:
                return read
            compared = self._compare_update(read[0], progress)
        if compared is None:
            self._show_status("已取消接續更新")
            return None
        new_lines, new_entries, plan, body_script, new_script = compared
        convert_mode = None
        if body_script == "trad" and new_script == "simp":
            # 照繁簡轉換視窗上次選的方式（有沒有換成台灣用語）
            saved = self._ui_state.get("script_mode")
            convert_mode = saved if saved in ("簡體轉繁體", "簡體轉繁體（台灣用語）") else "簡體轉繁體"
        elif body_script == "simp" and new_script == "trad":
            convert_mode = "繁體轉簡體"
        return new_lines, new_entries, plan, convert_mode

    def _compare_update(self, content: str, progress):
        """新檔辨識章節、跟本文比對；使用者取消是 None。大檔要一兩秒：分段做，畫面照樣會動、可以取消。"""
        content, _boms, _zero_width, _breaks = strip_invisible_chars(content)
        new_lines = content.split("\n")
        self._sync_raw_lines()
        self._ensure_toc_current()
        big = len(content) > _BIG_UPDATE

        def step(done: float, _all: int = 1) -> bool:
            return progress.step(round(done * 100), 100, "比對章節", now=big)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            body_entries = toc_entries(self.raw_lines, self.chapter_raw_map, self.chapter_records)
            # 新檔沒有本文的人工調整（強制層級、自動標題記錄），其他辨識設定一樣
            ctx = dataclasses.replace(self._build_context(), raw_lines=new_lines, auto_titles={},
                                      force_lv1_chapters=set(), force_lv2_chapters=set())
            if not step(0.1):
                return None
            result = build_document_structure(ctx, write_text=False, toc_only=True)
            if not step(0.4):
                return None
            new_entries = toc_entries(new_lines, result.chapter_raw_map, result.chapter_records)
            plan = plan_update(self.raw_lines, body_entries, new_lines, new_entries,
                               lambda done, all_: step(0.5 + 0.5 * done / max(1, all_)))
            if new_entries and not plan:              # 比到一半取消
                return None
            return new_lines, new_entries, plan, dominant_script(self.raw_lines), dominant_script(new_lines)
        finally:
            QApplication.restoreOverrideCursor()

    def _apply_chapter_update(self, new_lines, new_entries, plan, checked, convert_mode):
        body_entries = toc_entries(self.raw_lines, self.chapter_raw_map, self.chapter_records)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            lines, added_rows = apply_update(self.raw_lines, body_entries, new_lines, new_entries, plan, checked,
                                             convert_mode)
        finally:
            QApplication.restoreOverrideCursor()
        self._replace_text_from_tool(lines)
        # 目錄選好加入的章：直接按右鍵「套用格式到這幾章」
        items = [item for item, row in self.chapter_raw_map.items() if row in set(added_rows)]
        self.tree.clearSelection()
        for item in items:
            item.setSelected(True)
        if added_rows:
            self._jump_to_line(added_rows[0] + 1)
            if items:
                self.tree.scrollToItem(min(items, key=lambda item: self.chapter_raw_map[item]))
        counts = {status: sum(1 for item in plan if item["index"] in checked and item["status"] == status)
                  for status in (MISSING, NEW, LONGER)}
        parts = []
        if counts[MISSING]:
            parts.append(f"補上本文缺少的 {counts[MISSING]} 章")
        if counts[NEW]:
            parts.append(f"加入 {counts[NEW]} 章新章節")
        if counts[LONGER]:
            parts.append(f"更新 {counts[LONGER]} 章的正文")
        self._notify_done("、".join(parts) + "；目錄已選好這幾章，可以按右鍵套用格式")

    def _append_whole_update(self, new_lines, convert_mode):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            lines, start = append_all(self.raw_lines, new_lines, convert_mode)
        finally:
            QApplication.restoreOverrideCursor()
        self._replace_text_from_tool(lines)
        self._jump_to_line(start + 1)
        self._notify_done(f"已把新檔整份接到最後（從第 {start + 1:,} 行起）")

    def _jump_to_line(self, line_number: int):
        """跳到某一行並整行反白（檢查清單點選用，1 起算）。"""
        self._highlight_lines(line_number - 1, line_number - 1)

    @action
    def open_recognition_dialog(self, found: dict | None = None):
        """辨識章節：積木組合、單位與特殊標題、標題長度與章名結尾。非模式：開著時可以從本文複製一行貼上。
        found：章節問題清單的「以後都辨識這種寫法…」，打開之後先加好這種寫法（按「儲存並重新掃描」才生效）。"""
        self._sync_raw_lines()
        if (self.raw_lines and any(line.strip() for line in self.raw_lines)
                and self._defer_until_toc_current(lambda: self.open_recognition_dialog(found))):
            return

        def create():
            dialog = RecognitionDialog(self.user_chapter_rules, lambda: list(self.raw_lines), self,
                                       known_rows=self._handled_title_rows(),
                                       title_tail_allowed=self.title_tail_allowed,
                                       title_tail_custom=self.title_tail_custom,
                                       disabled_words=self.disabled_words, max_title_length=self.max_title_length,
                                       special_levels=self.special_levels, structure=self.structure_mode)
            dialog.candidateHighlighted.connect(self._highlight_lines)
            return dialog

        def reload(dialog):
            dialog.reload(self.raw_lines, self._handled_title_rows())

        self._open_tool_dialog("recognition", create, reload, self._on_recognition_dialog_closed)
        if found is not None:
            self._tool_dialogs["recognition"].learn(found)

    @action
    def _on_recognition_dialog_closed(self, dialog, accepted: bool):
        if not accepted or dialog.result_rules is None:
            return
        new = (dialog.result_rules, dialog.result_title_tail, dialog.result_title_tail_custom or "",
               dialog.result_disabled_words, dialog.result_max_title_length, dialog.result_special_levels)
        old = (self.user_chapter_rules, self.title_tail_allowed, self.title_tail_custom, self.disabled_words,
               self.max_title_length, self.special_levels)
        (self.user_chapter_rules, self.title_tail_allowed, self.title_tail_custom, self.disabled_words,
         self.max_title_length, self.special_levels) = new
        if new != old:
            # 排版時記下的自動標題會優先採用：辨識的設定改了就照新的設定重新辨識（作品名稱照舊）
            self.auto_titles = {row: record for row, record in self.auto_titles.items()
                                if record.get("kind") == "work"}
        if self.input_file or self._has_document():    # 合併檔沒有原檔路徑，一樣要能換結構
            self._set_structure(dialog.result_structure)
        self.rescan_toc()
        # 規則有自己的檔案；單位、特殊標題、標題長度跟介面狀態存在一起
        self._show_status("已儲存章節規則；其他設定這次不會儲存" if ui_state_unread() else "已儲存並重新掃描")
