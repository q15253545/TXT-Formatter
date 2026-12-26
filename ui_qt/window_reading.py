"""閱讀版面（本文「顯示」選單）：窄一點置中的一欄、寬一點的行距，不畫校對標記，← → 換章，Esc 離開。

跟平常是同一個本文區（捲動、選取、複製、縮放、目錄、內文空格都照舊），只是不能打字：← → 拿來換章。
開關只換版面，本文一個字都不動，畫面最上面還是同一行。清單和閱讀版面不同時出現：打開任何一張清單就離開閱讀版面，
關掉尋找再回來。MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QPushButton


class ReadingMixin:
    def _build_reading(self, foot_layout: QHBoxLayout):
        """本文底列最左邊的「上一章」「下一章」。"""
        self._reading = False               # 現在是不是閱讀版面；沒開檔時選單上勾著也不算
        self._before_reading = None         # 進閱讀版面之前開著哪一張清單，離開時還原
        self._read_before_find = False      # 從閱讀版面打開尋找：關掉尋找時回來
        self._came_from = None              # 進來之前、剛進來時畫面最上面各是哪裡
        self.previous_button, self.next_button = QPushButton("上一章"), QPushButton("下一章")
        for index, (button, step) in enumerate(((self.previous_button, -1), (self.next_button, 1))):
            button.setProperty("ctl", "sm")
            button.clicked.connect(lambda _checked=False, step=step: self.step_chapter(step))
            button.hide()
            foot_layout.insertWidget(index, button)
        self.editor.chapter_stepped.connect(self.step_chapter)
        self.editor.edit_refused.connect(lambda: self._show_status("閱讀版面不能編輯；按 Esc 離開"))

    def _on_reading_chosen(self, on: bool):
        """使用者自己開關：選單收起來，焦點到本文，方向鍵馬上能用。"""
        self.view_button.menu().close()
        self.editor.setFocus()
        self._show_status("閱讀版面：← → 換章，Esc 離開" if on else "已離開閱讀版面")

    def _fit_reading(self, *_args):
        """選單勾著、也開著檔案才是閱讀版面。"""
        on = self.reading_action.isChecked() and self._document_open
        if on == self._reading:
            return
        top = self._top_place()
        if on:
            if self._panel_key == "find":
                self.close_find_bar()
            if self._panel_key is not None:
                self._before_reading = self._panel_key
                self._set_active_side_panel(None)
        self._reading = on
        self.proof_marks.set_on(self.proof_action.isChecked() and not on)
        self.editor.set_reading(on)
        for button in (self.previous_button, self.next_button):
            button.setVisible(on)
        self._update_steps()
        if not on:
            panel, self._before_reading = self._before_reading, None
            if panel is not None and self._document_open:
                self._open_panel(panel)
        self._fit_body(self.body_column.width())
        if not on and self._came_from is not None and self._came_from[1] == top:
            top = self._came_from[0]              # 沒有捲動過：回到原本那一行，不是閱讀版面這一行的開頭
        self._came_from = None
        self._settle_top(top)
        QTimer.singleShot(0, self, lambda: self._settle_top(top))       # 清單收起來，欄寬下一輪才定下來

    def _settle_top(self, top: tuple):
        self._show_place_top(top)
        if self._reading:
            self._came_from = top, self._top_place()

    def leave_reading(self):
        self.reading_action.setChecked(False)

    # ------------------------------------------------------------------ 畫面最上面是哪裡

    def _top_place(self) -> tuple:
        """（哪一段, 那一段的第幾個字）：畫面最上面那一行從哪裡開始。"""
        block = self.editor.firstVisibleBlock()
        line = self.editor.verticalScrollBar().value() - block.firstLineNumber()
        layout = block.layout()
        return block.blockNumber(), layout.lineAt(line).textStart() if 0 < line < layout.lineCount() else 0

    def _show_place_top(self, place: tuple):
        """捲到那一行在最上面；換了欄寬、行距之後，同一個字可能在別的行。"""
        block = self.editor.document().findBlockByNumber(place[0])
        if not block.isValid():
            return
        line = 0
        if place[1]:
            self.editor.lay_out(block)
            line = max(0, block.layout().lineForTextPosition(place[1]).lineNumber())
        self.editor.verticalScrollBar().setValue(block.firstLineNumber() + line)

    # ------------------------------------------------------------------ 換章

    def _next_chapter(self, step: int):
        """往前（-1）、往後（1）的第一章；卷、部的標題不算。沒有就是 None。"""
        if self._place_current is None:                      # 還在第一個標題之前
            at = 0 if step > 0 else -1
        else:
            at = self._place_items.index(self._place_current) + step
        while 0 <= at < len(self._place_items):
            if self._place_items[at] in self._chapter_numbers:
                return self._place_items[at]
            at += step
        return None

    def step_chapter(self, step: int):
        """上一章、下一章：標題放在畫面最上面。"""
        item = self._next_chapter(step)
        if item is not None:
            self._select_and_jump(item)

    def _update_steps(self):
        """第一章沒有上一章、最後一章沒有下一章。"""
        if not self._reading:
            return
        for button, step in ((self.previous_button, -1), (self.next_button, 1)):
            button.setEnabled(self._next_chapter(step) is not None)
