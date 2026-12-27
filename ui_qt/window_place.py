"""主視窗：目前位置（本文正在看哪一章）與目錄的選取、從目錄跳到本文。

兩件事分開：捲動本文、移動游標、點檢查結果只改目前位置；選取是使用者在目錄選的，複製、剪下、只檢查選取的章都看它。
沒有選好幾項時，選取跟著目前位置走，鍵盤（↑↓、Shift）才不會從很久以前那一章開始。
MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

import bisect

from PySide6.QtCore import QPoint
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QTreeWidget

from . import i18n, toc_ops


class PlaceMixin:
    # ------------------------------------------------------------------ 目前位置

    def _reading_row(self) -> int:
        """正在看的那一行：游標看得到就是游標，捲走了就是畫面最上面那一行。"""
        caret = self.editor.textCursor().blockNumber()
        first = self.editor.firstVisibleBlock().blockNumber()
        if caret >= first:
            bottom = QPoint(0, self.editor.viewport().height() - 1)
            if caret <= self.editor.cursorForPosition(bottom).blockNumber():
                return caret
        return first

    def _on_body_scrolled(self):
        if not self._place_rows or self.editor.fitting:
            return
        self._update_place(self._reading_row())

    def _update_place(self, line_number: int, rebuilt: bool = False):
        """目前位置換成這一行所在的章：本文上緣寫卷名、章名、第幾章，目錄標出來。rebuilt：目錄剛重建好。

        改本文的操作途中（刪章、排版…）游標會先移動、目錄才重建，這時的行號對不上舊目錄：
        不動目錄，等重建好再一次對好，使用者選的那幾章才不會在途中被換掉。"""
        if rebuilt:
            self._place_paused = False
            self._seen_revision = self.editor.document().revision()
        elif self._place_paused or self.editor.document().revision() != self._seen_revision:
            return
        position = bisect.bisect_right(self._place_rows, line_number + 1) - 1
        current = self._place_items[position] if position >= 0 else None
        if current is self._place_current:
            return          # 還在同一章，連文字都不用重設
        self._place_current = current
        self._locate_timer.start()
        names = []
        node = current
        while node is not None:
            names.insert(0, self.toc_full_labels.get(node, node.text(0)))
            node = node.parent()
        number = self._chapter_numbers.get(current)
        self.place_bar.set_place(names, f"{number:,} / {len(self._chapter_numbers):,}" if number else "")
        self._update_steps()
        if rebuilt:
            self._show_place(sync=self._selection_follows, follow=False)
        elif self._toc_text_version == self._text_version:
            self._show_place()

    def _pause_place(self):
        """要重建目錄了：記下選取現在是不是跟著目前位置（在別章上按右鍵選的不是），重建好照舊。"""
        selected = self.tree.selectedItems()
        self._selection_follows = not selected or (len(selected) == 1 and selected[0] is self.tree.place())
        self._place_paused = True

    def _visible_item(self, item):
        """item 收在摺起來的卷、部裡面時，換成看得到的那一卷、那一部。"""
        if item is None:
            return None
        shown, node = item, item.parent()
        while node is not None:
            if not node.isExpanded():
                shown = node
            node = node.parent()
        top = shown
        while top.parent() is not None:
            top = top.parent()
        if top.isHidden():
            shown = toc_ops.part_of(self.tree, top, self.part_separator_items) or shown
        return shown

    def _show_place(self, sync: bool = True, follow: bool = True):
        """目錄標出目前位置、捲到看得見；sync＝沒有選好幾項時選取也跟著走。剛從目錄點過來的不捲、不改選取。"""
        item = self._visible_item(self._place_current)
        self.tree.set_place(item)
        if item is None or self._jumping_from_toc:
            return
        if sync and len(self.tree.selectedItems()) <= 1:
            self.tree.set_current(item)
        if follow:
            self.tree.scrollTo(self.tree.indexFromItem(item))

    def _reveal_current_chapter(self):
        """「在目錄中顯示」：選到正在看的那一章、展開它的卷、捲到中間；目錄過期就先重建。窄視窗正在看清單時切到目錄。"""
        self._ensure_toc_current()
        self._update_place(self._reading_row())
        item = self._place_current
        if item is None:
            return
        if self.toc_column.isHidden():
            self._view_toc()
        self.tree.clearSelection()
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item, QTreeWidget.ScrollHint.PositionAtCenter)
        self._show_status(i18n.T("目錄已選到：") + self.toc_full_labels.get(item, item.text(0)), translated=True)

    def _fit_locate(self):
        """「在目錄中顯示」只在目錄上看不到目前這一章時才出現：捲走了、卷或部收起來、窄視窗正在看清單。"""
        item, button = self._place_current, self.place_bar.locate_button
        wanted = item is not None and (self.toc_column.isHidden() or not self.tree.shows(item))
        if wanted == button.isHidden():
            if not wanted and button.hasFocus():       # 用鍵盤按的：焦點到它帶去的地方，不讓 Qt 隨便挑下一個
                (self.editor if self.toc_column.isHidden() else self.tree).setFocus()
            button.setVisible(wanted)

    def _on_toc_shape_changed(self):
        """卷、部收起來或展開之後：目前位置改標在看得到的那一列，原本選取就是它的話跟著換。"""
        selected = self.tree.selectedItems()
        self._show_place(sync=len(selected) == 1 and selected[0] is self.tree.place(), follow=False)
        self._locate_timer.start()

    # ------------------------------------------------------------------ 從目錄到本文

    def _select_and_jump(self, item):
        """選到這一項、捲到看得見，本文也跳過去。"""
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        self._on_tree_item_clicked(item)

    def _on_tree_item_clicked(self, item, _column=0):
        """點目錄、用方向鍵移到一項：本文跳到那裡，焦點留在目錄（接著可以按 Shift、Ctrl 多選；Enter 到本文）。"""
        if item in self.virtual_volume_items and item.childCount():
            item = toc_ops.tree_children(self.tree, item)[0]     # 推定卷本身沒有標題行，跳到卷內第一章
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
        self._jumping_from_toc = True
        try:
            self.editor.setTextCursor(cursor)
            self.editor.centerCursor()
            if self._reading:                      # 標題放在最上面，不會先看到半頁前一章
                self.editor.show_place_top((block.blockNumber(), 0))
        finally:
            self._jumping_from_toc = False

    def _focus_text(self):
        """在目錄按 Enter、點兩下章：到本文。"""
        self.editor.setFocus()

    def _jump_to_document_end(self, end: bool, focus_text: bool = True):
        """目錄下緣的到最前面／到最後面、Ctrl+Home／End：目錄捲到頭並選到第一個／最後一個項目，
        本文的游標也到開頭／最後一個字。"""
        tops = toc_ops.tree_children(self.tree, None)
        target = (tops[-1] if end else tops[0]) if tops else None
        while end and target is not None and target.isExpanded() and target.childCount():
            target = toc_ops.tree_children(self.tree, target)[-1]
        self._jumping_from_toc = True
        try:
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End if end else QTextCursor.MoveOperation.Start)
            self.editor.setTextCursor(cursor)
            self.editor.ensureCursorVisible()
        finally:
            self._jumping_from_toc = False
        if target is not None:
            self.tree.setCurrentItem(target)
        if end:
            self.tree.scrollToBottom()
        else:
            self.tree.scrollToTop()
        if focus_text:
            self.editor.setFocus()
