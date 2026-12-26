"""主視窗：檢查清單（非正文…）和本文的接線——換結果、處理勾選的、F8、只檢查選取的章、不再提示、校對標記與旁註欄。

清單自己的樣子和操作在 finding_panel.py、finding_list.py，本文上的標記在 proof_marks.py。
改本文只有 _process_findings 一條路：一定要是現在這一版本文的結果，過期的等重新檢查好再處理同樣那幾筆。
MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

import bisect

from PySide6.QtCore import Qt, QTimer

from core.ad_scan import AD_ONLY_CATEGORIES, NOTE_CATEGORIES, REPEAT_MIN_COUNT, REPEAT_MIN_LENGTH
from core.quote_check import PROBLEM_LABELS

from . import ad_panel, chapter_panel, checks, i18n, toc_ops
from .app_log import action
from .proof_marks import ProofMarks
from .punct_panel import DEFAULT_OFF, SEPARATOR_KIND

# 「下一項」：從現在這一張往後找還有沒處理的，都沒有就是排版設定
_NEXT_NAMES = {checks.CHAPTER: "章節問題", checks.AD: "非正文內容", checks.PUNCT: "標點校對", "options": "排版設定"}
_NEXT_ORDER = (checks.CHAPTER, checks.AD, checks.PUNCT)
_MENU_WAIT_MS = 50
# 沒有記「當時有哪些項目」（quote_kinds_known）的舊設定：這些是那之後才加的
_QUOTE_KINDS_ADDED_LATER = frozenset({"empty_quote"})
_SKIP_BOOKS, _SKIP_EACH = 200, 2000        # 「這本書不再提示」最多記幾本書、每本幾筆


class FindingsMixin:
    def _build_findings(self):
        """finding_panels：用共用清單元件的那幾張（代號跟 side_panels、checks 同一組）。"""
        self.finding_panels = {checks.CHAPTER: self.chapter_panel, checks.AD: self.ad_panel, checks.PUNCT: self.punct_panel}
        self._queued = None                 # 結果過期時按了處理：（哪一種, 哪幾筆, 那時的本文版本）
        self._queued_step = 0               # 還沒檢查好時按的 F8（1）、Shift+F8（-1）
        self._queued_gap = None             # 還沒檢查好時點的缺章列：（哪一個缺口, 那時看到哪裡）
        self._scoped: dict = {}             # 只檢查選取的章：哪一種 → 選到的標題在哪幾行（0 起算）
        self.proof_marks = ProofMarks(self.editor)
        self.proof_marks.set_sources(list(self.finding_panels.values()))
        self.proof_marks.picked.connect(self._on_note_picked)
        self.proof_marks.acted.connect(lambda panel, item: panel.process_requested.emit([item]))
        self.proof_marks.room_changed.connect(self._fit_note_room)
        self._from_note = False
        for kind, panel in self.finding_panels.items():
            panel.chapter_at = self._chapter_name_at
            panel.selected_chapters = self._selected_chapter_count
            panel.next_panel = lambda kind=kind: self._next_panel(kind)
            panel.shown.connect(lambda item, panel=panel: self._go_to_finding(panel, item))
            panel.text_requested.connect(self._focus_text)
            panel.process_requested.connect(lambda items, kind=kind: self._process_findings(kind, items))
            panel.marks_changed.connect(self.proof_marks.refresh)
            panel.scope_requested.connect(lambda on, kind=kind: self._set_check_scope(kind, on))
            panel.skip_requested.connect(lambda items, kind=kind: self._skip_findings(kind, items))
            panel.unskip_requested.connect(lambda kind=kind: self._unskip_findings(kind))
            panel.next_requested.connect(self._open_next_panel)
        self.chapter_panel.settings_changed.connect(self._on_chapter_settings)
        self.chapter_panel.place_requested.connect(self._show_row)
        self.chapter_panel.learn_requested.connect(lambda found: self.open_recognition_dialog(found))
        self.ad_panel.settings_changed.connect(self._on_ad_settings)
        self.punct_panel.settings_changed.connect(self._on_punct_settings)
        self.punct_panel.reflow_requested.connect(self._show_reflow_option)
        self.checks.changed.connect(self._follow_findings)

    # ------------------------------------------------------------------ 換結果

    def _follow_findings(self, kind: str):
        """檢查結果有變：算好了就換上去；本文剛改過、還在重算時先留著原本的。"""
        for other, panel in self.finding_panels.items():
            if other != kind:
                panel.refresh_texts()           # 「下一項」指到哪裡可能變了
        panel = self.finding_panels.get(kind)
        if panel is None:
            return
        result, last = self.checks.result(kind), self.checks.last(kind)
        if last is None:
            self._queued = None
            if self.checks.failed(kind):
                panel.show_failed()
            elif panel.result() is not None or panel.failed:
                panel.clear()
        elif panel.menu_shown():                # 右鍵選單記著按到的那幾筆：關掉再換
            QTimer.singleShot(_MENU_WAIT_MS, self, lambda: self._follow_findings(kind))
        elif last is not panel.result():
            panel.show_result(last, self._scope_of(kind) if result is not None else panel.scope())
            if result is not None:
                self._run_queued(kind)
                if kind == checks.CHAPTER:
                    self._show_queued_gap()

    def _run_queued(self, kind: str):
        """重新檢查好了：剛才按的處理、F8 現在做。"""
        panel = self.finding_panels[kind]
        if self._queued is not None and self._queued[0] == kind:
            _kind, items, version = self._queued
            self._queued = None
            items = panel.same_now(items) if version == self._text_version else []
            if items:
                self._process_findings(kind, items)
                return
            self._show_status("本文已變更，剛才選的內容不在了，沒有處理")
        if self._queued_step and self._panel_visible() == kind:
            direction, self._queued_step = self._queued_step, 0
            self._step_panel(panel, direction)

    def _next_panel(self, kind: str) -> tuple:
        """處理完一種之後的下一項：（清單的代號, 名稱）。"""
        at = _NEXT_ORDER.index(kind)
        for key in _NEXT_ORDER[at + 1:] + _NEXT_ORDER[:at]:
            result = self.checks.last(key)
            if result is not None and result.count:
                return key, _NEXT_NAMES[key]
        return "options", _NEXT_NAMES["options"]

    def _open_next_panel(self, key: str):
        self._open_panel(key)
        self.side_panels[key].focus_target().setFocus(Qt.FocusReason.OtherFocusReason)
        if key in self.finding_panels:
            self.finding_panels[key].step(1, 0)

    # ------------------------------------------------------------------ 到本文

    def _chapter_name_at(self, row: int) -> str:
        """第 row 行（0 起算）在哪一章，只寫章號。"""
        return self._chapter_label_at(row, self.toc_compact_labels)

    def _chapter_title_at(self, row: int) -> str:
        """第 row 行（0 起算）在哪一章，整個標題。"""
        return self._chapter_label_at(row, self.toc_full_labels)

    def _chapter_label_at(self, row: int, labels: dict) -> str:
        if not self._place_rows:
            return ""
        position = bisect.bisect_right(self._place_rows, row + 1) - 1
        if position < 0:
            return i18n.T("本文開頭")
        return labels.get(self._place_items[position], "")

    def _go_to_finding(self, panel, item):
        """清單選到這一筆：本文捲過去（置中）、游標放在那一行，焦點留在清單。點旁註選的已經看得到，不捲。"""
        if item is not None:
            self._show_row(panel.row_near(item))

    def _show_row(self, row: int):
        """本文捲到第 row 行（0 起算），焦點不動。"""
        document = self.editor.document()
        block = document.findBlockByNumber(min(row, document.blockCount() - 1))
        cursor = self.editor.textCursor()
        cursor.setPosition(block.position())
        top = self.editor.verticalScrollBar().value()
        self.editor.setTextCursor(cursor)
        if self._from_note:
            self.editor.verticalScrollBar().setValue(top)
        else:
            self.editor.centerCursor()

    def _on_note_picked(self, panel, item):
        """點了旁註、紅章：打開那一張清單、選到那一筆。"""
        self._open_panel(panel.KIND)
        self._from_note = True
        try:
            panel.choose(item)
        finally:
            self._from_note = False
        panel.focus_target().setFocus(Qt.FocusReason.OtherFocusReason)

    @action
    def step_findings(self, direction: int):
        """F8、Shift+F8：目前這張清單的下一筆、上一筆；沒開檢查清單時打開非正文。"""
        if not self._has_document():
            return
        kind = self._panel_key if self._panel_key in self.finding_panels else checks.AD
        if self._panel_visible() != kind:
            self._open_panel(kind)
        panel = self.finding_panels[kind]
        self._widget_polisher.use_keyboard()
        panel.focus_target().setFocus(Qt.FocusReason.ShortcutFocusReason)
        if panel.result() is None and not panel.failed:
            self._queued_step = direction
            self._show_status("檢查中，完成後跳到" + ("下一筆" if direction > 0 else "上一筆"))
            return
        self._step_panel(panel, direction)

    def _step_panel(self, panel, direction: int):
        if not panel.step(direction, self._reading_row()):
            self._show_status(f"清單裡沒有{'下' if direction > 0 else '上'}一{panel.UNIT}")

    # ------------------------------------------------------------------ 處理

    @action
    def _process_findings(self, kind: str, items: list):
        """「處理 N 筆」、「只刪這筆」、Delete、旁註的按鈕：處理這幾筆，一步可以復原。"""
        panel = self.finding_panels[kind]
        if not items:
            return
        if self.checks.result(kind) is None or panel.result() is not self.checks.result(kind):
            # 本文剛改過：行號對不上，等重新檢查好再處理同樣那幾筆（新找到的不會混進來）
            self._queued = kind, list(items), self._text_version
            self._show_status("重新檢查中，完成後處理")
            return
        self._sync_raw_lines()
        lines = self.raw_lines
        items = [item for item in items if "\n".join(lines[item.row:item.end + 1]) == item.text]
        if not items:
            return
        new_lines, rows, message = panel.process(lines, items)
        self._replace_text_from_tool(new_lines, rows, panel.new_volumes(items))
        panel.take_out(items)
        self._notify_done(message)

    # ------------------------------------------------------------------ 只檢查選取的章

    def _set_check_scope(self, kind: str, on: bool):
        """打開的那一刻把選到的章記下來：沒有選好幾章時，目錄的選取會跟著捲動走。"""
        if on:
            self._ensure_toc_current()
            chosen = [item for picked in self._selected_toc_items()
                      for item in (picked, *toc_ops.subtree_items(self.tree, picked))]
            self._scoped[kind] = {self.chapter_raw_map[item] for item in chosen if item in self.chapter_raw_map}
        else:
            self._scoped.pop(kind, None)
        panel = self.finding_panels[kind]
        if self.checks.result(kind) is not None and panel.result() is self.checks.result(kind):
            panel.show_result(panel.result(), self._scope_of(kind))      # 還在重算的話，算好會照新的範圍

    def _scope_of(self, kind: str) -> tuple | None:
        """（選到的章是哪幾段行, 幾章）；沒有開是 None。"""
        rows = self._scoped.get(kind)
        if rows is None:
            return None
        titles = sorted(set(self.chapter_raw_map.values()))
        spans: list = []
        for index, row in enumerate(titles):
            if row not in rows:
                continue
            end = titles[index + 1] if index + 1 < len(titles) else len(self.raw_lines)
            if spans and spans[-1][1] == row:
                spans[-1] = spans[-1][0], end
            else:
                spans.append((row, end))
        chapters = {row for item, row in self.chapter_raw_map.items() if row in rows and not item.childCount()}
        return spans, len(chapters)

    def _remap_scopes(self, mapping: dict):
        """本文換過：選到的標題搬到新的行號，不見了的就不算。"""
        for kind, rows in self._scoped.items():
            self._scoped[kind] = {mapping[row] for row in rows if row in mapping}

    def _forget_findings(self):
        """關檔、換書。"""
        self._queued, self._queued_step, self._queued_gap = None, 0, None
        self._scoped = {}
        self.punct_panel.separator = None

    # ------------------------------------------------------------------ 這本書不再提示

    def check_skipped(self, kind: str) -> set:
        saved = self._ui_state.get("skipped_findings")
        keys = saved.get(self._book_key()) if isinstance(saved, dict) else None
        return set(keys) if isinstance(keys, list) else set()

    def _save_skipped(self, add=(), remove=()):
        saved = self._ui_state.get("skipped_findings")
        saved = dict(saved) if isinstance(saved, dict) else {}
        book = self._book_key()
        old = saved.pop(book, [])
        keys = [key for key in (old if isinstance(old, list) else []) if key not in remove and key not in add] + sorted(add)
        if keys:
            saved[book] = keys[-_SKIP_EACH:]
        self._ui_state["skipped_findings"] = dict(list(saved.items())[-_SKIP_BOOKS:])

    def _skip_findings(self, kind: str, items: list):
        """這本書不再提示：同樣的字在別的地方也一起不列。"""
        panel = self.finding_panels[kind]
        keys = {item.skip_key() for item in items}
        hidden = [item for item in panel.result().items if item.skip_key() in keys]
        self._save_skipped(add=keys)
        panel.take_out(hidden)
        self.checks.refilter(kind)

        def bring_back():
            self._save_skipped(remove=keys)
            self.checks.refilter(kind)
        self._notify_done(f"{len(hidden):,} {panel.UNIT}不再提示", undo=False, action=("復原", bring_back))

    def _unskip_findings(self, kind: str):
        result = self.checks.last(kind)
        if result is not None:
            self._save_skipped(remove={item.skip_key() for item in result.found})
            self.checks.refilter(kind)

    # ------------------------------------------------------------------ 設定

    def _load_chapter_settings(self):
        saved = self._ui_state.get("chapter_types")
        self.chapter_panel.set_settings(saved if isinstance(saved, list) else chapter_panel.TYPES)

    def _on_chapter_settings(self):
        self._ui_state["chapter_types"] = [key for key in chapter_panel.TYPES if key in self.chapter_panel.types]
        self._checks_follow_settings()

    def show_missed_titles(self, form: str | None = None):
        """打開章節問題的「可能漏掉」，只看某一種寫法（目錄上方的提示「查看」）。"""
        self._open_panel("chapter")
        self.chapter_panel.show_format(form)
        self.chapter_panel.focus_target().setFocus(Qt.FocusReason.OtherFocusReason)
        self.chapter_panel.reveal_missed()

    def _saved_ad_categories(self) -> set:
        """廣告與網頁字元勾了哪幾種（重複段落另外記，見 _saved_repeat_shown）；沒記過就全部。"""
        own = {key for key in AD_ONLY_CATEGORIES if key != "repeat"}
        saved = self._ui_state.get("ad_categories")
        return set(saved) & own if isinstance(saved, list) else own

    def _saved_note_categories(self) -> set:
        saved = self._ui_state.get("note_categories")
        return set(saved) & set(NOTE_CATEGORIES) if isinstance(saved, list) else set(NOTE_CATEGORIES)

    def _saved_repeat_settings(self):
        saved = self._ui_state.get("repeat_settings")
        if (isinstance(saved, list) and len(saved) == 2
                and all(isinstance(value, int) and value > 0 for value in saved)):
            return saved[0], saved[1]
        return REPEAT_MIN_LENGTH, REPEAT_MIN_COUNT

    def _saved_repeat_shown(self) -> bool:
        return bool(self._ui_state.get("repeat_shown", True))

    def _load_ad_settings(self):
        self.ad_panel.set_settings(
            ad_panel.types_of(self._saved_ad_categories(), self._saved_note_categories(), self._saved_repeat_shown()),
            self._saved_repeat_settings())

    def _on_ad_settings(self):
        ads, notes, repeat = ad_panel.split_types(self.ad_panel.types)
        self._ui_state["ad_categories"], self._ui_state["note_categories"] = sorted(ads), sorted(notes)
        self._ui_state["repeat_shown"], self._ui_state["repeat_settings"] = repeat, list(self.ad_panel.repeat)
        self._checks_follow_settings()

    def _saved_quote_kinds(self) -> set:
        """標點要檢查哪幾種：沒記過時星號遮字關著（只能列出、書裡常有上百處），其餘都開。
        「分隔線不一致」不是可以勾的類型（由「分隔線統一成」決定），一律開著。
        記住的時候還沒有的檢查項目（之後才加的）照預設開著，不然舊設定的人永遠看不到新項目。"""
        saved = self._ui_state.get("quote_kinds")
        everything = set(PROBLEM_LABELS)
        if not isinstance(saved, list):
            return everything - DEFAULT_OFF
        known = self._ui_state.get("quote_kinds_known")
        known = set(known) if isinstance(known, list) else everything - _QUOTE_KINDS_ADDED_LATER
        return (set(saved) | (everything - known - DEFAULT_OFF) | {SEPARATOR_KIND}) & everything

    def _load_punct_settings(self):
        self.punct_panel.set_settings(self._saved_quote_kinds())

    def _on_punct_settings(self):
        self._ui_state["quote_kinds"] = sorted(self.punct_panel.types)
        self._ui_state["quote_kinds_known"] = sorted(PROBLEM_LABELS)
        self._checks_follow_settings()

    # ------------------------------------------------------------------ 校對標記、旁註欄

    def _on_proof_marks_toggled(self, on: bool):
        self.proof_marks.set_on(on and not self._reading)

    def _fit_note_room(self):
        """有標記才讓出右側的旁註欄。"""
        wanted = self._document_open and self.proof_marks.wants_room()
        if wanted != self._notes_shown:
            self.set_note_column(wanted)

    def _follow_current_list(self):
        """開著哪一張清單：只有它選到的那一筆在本文上標成「目前這一筆」。"""
        self.proof_marks.current_source = self.finding_panels.get(self._panel_key)
        self.proof_marks.refresh()

    def _track_lines(self, position: int, _removed: int, added: int):
        """本文多了、少了幾行（打字、貼上）：檢查結果的行號跟著搬，重新檢查好之前標記才會留在原本的字上。"""
        document = self.editor.document()
        count = document.blockCount()
        shift, self._line_count = count - self._line_count, count
        if not shift or self._replacing_text or self._applying_formats:
            return
        block = document.findBlock(position)
        first = block.blockNumber()
        end = min(position + added, document.characterCount() - 1)
        inserted = document.findBlock(end).blockNumber() - first
        # 從行中間改起：這一行還在，換掉的是它後面的；從行首改起：原本那一行被推到後面
        self.checks.lines_edited(first + (position > block.position()), max(0, inserted - shift), inserted)

