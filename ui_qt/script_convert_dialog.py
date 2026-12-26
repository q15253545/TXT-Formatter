"""繁簡轉換：方向、範圍、詞表，附目前這一章轉出來的樣子（會變的字標紅）。

「改用台灣用語」會連詞彙一起換（軟件→軟體），不是每個人都想要，只看名稱看不出差別，所以拿真的本文預覽。
詞表是兩個可以直接打字的文字框（用詞對照預先填好常見的兩岸用詞，不要的整行刪掉）；寫錯的行照樣能轉換，只說明哪幾行不算。
本文已經是要轉成的那種字時按鈕停用：整本要逐行真的轉一次才算數，大檔要好幾秒，所以趁空檔算，算完之前照樣可以按。"""

import time
from difflib import SequenceMatcher

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QTextEdit, QVBoxLayout, QWidget,
)

from core.script_convert import (
    BODY_SCRIPT_CHOICES, convert_body_text, convert_with_word_lists, parse_keep_words, parse_vocabulary, vocabulary_problems,
)

from . import i18n
from .theme import LINE, S4, S8, S12, S16, SCROLL_W, active_tokens
from .widgets import IconTextButton, ScopeToggle, Segmented, ToggleSwitch, restyle
from .window_frame import PREVIEW_LINE, FitScroll, WindowSize, add_button, dialog_frame, natural_height

TO_TRAD, TO_SIMP = "trad", "simp"
TRAD, TAIWAN, SIMP = BODY_SCRIPT_CHOICES
_SHOWN_LINES, _SHOWN_CHARS = 5, 120        # 預覽最多幾行、一行幾個字
_PREVIEW_H, _WORDS_H = 152, 132
_SLICE, _EVERY = 0.008, 20                 # 檢查需不需要轉換：一次最多算幾秒、每隔幾毫秒算一次


def changed_pieces(old: str, new: str) -> list:
    """新的一行拆成［(字, 有沒有變)］。"""
    return [(new[c:d], tag != "equal") for tag, _a, _b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if d > c]


class _WordList(QPlainTextEdit):
    """一行一個（組）的文字框；視窗拉高時跟著變高。"""

    def sizeHint(self):
        return QSize(super().sizeHint().width(), _WORDS_H)

    def minimumSizeHint(self):
        return QSize(0, _WORDS_H)


class ScriptConvertDialog(QDialog):
    def __init__(self, parent=None, selected_count: int = 0, mode: str | None = None, keep_words: str = "", vocabulary: str = "",
                 lines=(), scope=(), at: int = 0):
        """lines：整份本文；scope：選取的章是哪幾行；at：現在看到哪一章（標題在第幾行），預覽從那裡開始。"""
        super().__init__(parent)
        self.setWindowTitle("繁簡轉換")
        self._lines, self._scope, self._at = lines, scope, at
        self._idle_check = None                 # 正在檢查需不需要轉換的 generator
        self._nothing: bool = False             # 檢查完了：沒有要轉的字
        root, footer = dialog_frame(self, margins=(0, 0, 0, 0), enter_submits=True)       # 詞表的文字框自己吃掉 Enter（換行）
        self._scroll = FitScroll()
        root.addWidget(self._scroll)
        body = QVBoxLayout(self._scroll.content)
        body.setContentsMargins(S16, S12, S4, S16)
        body.setSpacing(S8)

        self.direction = Segmented([(TO_TRAD, "轉成繁體"), (TO_SIMP, "轉成簡體")])
        self.direction.setAccessibleName("轉換方向")
        self.direction.set_value(TO_SIMP if mode == SIMP else TO_TRAD)
        body.addWidget(self.direction)
        body.addSpacing(S4)
        self.preview = QTextEdit()
        self.preview.setObjectName("previewBox")
        self.preview.setAccessibleName("預覽")
        self.preview.setReadOnly(True)
        self.preview.setTabChangesFocus(True)
        i18n.skip(self.preview)                  # 裡面是書的內容
        body.addWidget(self.preview)
        self.taiwan_toggle = ToggleSwitch("改用台灣用語")
        self.taiwan_toggle.setChecked(mode == TAIWAN)
        body.addWidget(self.taiwan_toggle)
        self.scope_check = ScopeToggle("轉換", selected_count)
        body.addWidget(self.scope_check)

        words = QHBoxLayout()
        words.setSpacing(S8)
        words.addWidget(QLabel("詞表"))
        self.words_label = QLabel("")
        self.words_label.setObjectName("fileLabel")
        words.addWidget(self.words_label)
        words.addStretch(1)
        self.words_button = IconTextButton("chevron-down", "編輯", checkable=True)
        self.words_button.setObjectName("barToggle")
        self.words_button.setAccessibleName("編輯詞表")
        self.words_button.toggled.connect(self._show_words)
        words.addWidget(self.words_button)
        body.addLayout(words)
        self._words_host = self._build_words(keep_words, vocabulary)
        body.addWidget(self._words_host, 1)

        self.same_label = QLabel("")
        self.same_label.setObjectName("fileLabel")
        footer.addWidget(self.same_label)
        footer.addStretch(1)
        self.convert_button = add_button(footer, "轉成繁體", self.accept, "primary")
        add_button(footer, "取消", self.reject)

        self._timer = QTimer(self)
        self._timer.setInterval(_EVERY)
        self._timer.timeout.connect(self._check_a_while)
        self._refresh_timer = QTimer(self)      # 改詞表時停一下才重新預覽
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(200)
        self._refresh_timer.timeout.connect(self._refresh)
        self.direction.changed.connect(lambda _value: self._refresh())
        self.taiwan_toggle.toggled.connect(lambda _on: self._refresh())
        self.scope_check.toggled.connect(lambda _on: self._refresh())
        for edit in (self.keep_edit, self.vocabulary_edit):
            edit.textChanged.connect(self._on_words_edited)
        self._words_host.hide()
        self._note_words()
        self._refresh()
        self._size = WindowSize(self, "convert", 560, self._natural_height)
        self.direction.setFocus()

    def _build_words(self, keep_words: str, vocabulary: str) -> QWidget:
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(S16)
        grid.setVerticalSpacing(S4)
        self.keep_edit, self.vocabulary_edit = _WordList(keep_words), _WordList(vocabulary)
        for column, (text, edit) in enumerate((("不轉換的詞，一行一個", self.keep_edit),
                                               ("用詞對照，一行一組「軟件 = 軟體」", self.vocabulary_edit))):
            label = QLabel(text)
            label.setObjectName("fileLabel")
            label.setWordWrap(True)
            label.setBuddy(edit)
            edit.setObjectName("wordList")
            edit.setAccessibleName(text)
            edit.setTabChangesFocus(True)
            i18n.skip(edit)                    # 使用者自己打的詞，不跟著介面轉簡體
            grid.addWidget(label, 0, column, Qt.AlignmentFlag.AlignBottom)
            grid.addWidget(edit, 1, column)
            grid.setColumnStretch(column, 1)
        grid.setRowStretch(1, 1)
        # 寫錯、被後面蓋掉的行轉換時會默默略過：逐行列出來，不自動刪（可能是還沒寫完的草稿）
        self.vocabulary_note = QLabel("")
        self.vocabulary_note.setObjectName("fileLabel")
        self.vocabulary_note.setWordWrap(True)
        i18n.skip(self.vocabulary_note)
        grid.setRowMinimumHeight(2, S12 + S8)
        grid.addWidget(self.vocabulary_note, 2, 0, 1, 2)
        return host

    def _natural_height(self, width: int) -> int:
        self._fit_preview(width)
        return natural_height(self, self._scroll)(width)

    # ------------------------------------------------------------------ 詞表

    def _show_words(self, shown: bool):
        self.words_button.set_icon_name("chevron-up" if shown else "chevron-down")
        self._words_host.setVisible(shown)
        self._size.refit()
        if shown:
            self.keep_edit.setFocus()

    def _on_words_edited(self):
        self._note_words()
        self._refresh_timer.start()

    def _note_words(self):
        report = vocabulary_problems(self.vocabulary_edit.toPlainText())
        keep = len(parse_keep_words(self.keep_edit.toPlainText()))
        i18n.set_text(self.words_label, f"不轉換 {keep:,} 個，用詞對照 {report['effective']:,} 組")

        def rows(numbers):
            shown = "、".join(str(number) for number in numbers[:8])
            return f"第 {shown}{' 等' if len(numbers) > 8 else ''} 行"

        notes = []
        if report["malformed"]:
            notes.append(f"{rows(report['malformed'])}沒有「=」")
        if report["empty"]:
            notes.append(f"{rows(report['empty'])}有一邊是空的")
        for key, side, direction in (("shadowed", "左邊", "轉成繁體"), ("reverse_shadowed", "右邊", "轉成簡體")):
            for number, winner in report[key][:5]:
                notes.append(f"第 {number} 行跟第 {winner} 行{side}一樣，{direction}時用第 {winner} 行")
            if len(report[key]) > 5:
                notes.append(f"另有 {len(report[key]) - 5} 行{side}重複")
        self.vocabulary_note.setText("；".join(i18n.T(note) for note in [f"有效 {report['effective']} 組", *notes]))
        restyle(self.vocabulary_note, problem=bool(notes))

    # ------------------------------------------------------------------ 預覽、需不需要轉換

    def _refresh(self):
        trad = self.direction.value() == TO_TRAD
        self.taiwan_toggle.setVisible(trad)
        i18n.set_text(self.convert_button, "轉成繁體" if trad else "轉成簡體")
        self._keep = parse_keep_words(self.keep_words_text())
        self._vocabulary = parse_vocabulary(self.vocabulary_text())
        self._show_preview()
        self._say_nothing(False)
        self._idle_check = self._look_for_work()
        self._timer.start()
        if self.isVisible():
            self._size.refit()

    def _convert(self, text: str) -> str:
        return convert_with_word_lists(text, self.mode(), self._keep, self._vocabulary)

    def _shown_lines(self) -> list:
        """目前這一章的前幾行；只轉選取的章、又沒看著它們時，是選到的第一章。"""
        start = self._at
        if self.selected_only() and self._scope and start not in self._scope:
            start = self._scope[0]
        shown = []
        for line in self._lines[start:start + 200]:
            if line.strip():
                shown.append(line[:_SHOWN_CHARS] + ("…" if len(line) > _SHOWN_CHARS else ""))
                if len(shown) == _SHOWN_LINES:
                    break
        return shown

    def _show_preview(self):
        """轉出來的樣子，會變的字用紅筆標；這一章沒有要轉的就說已經是了。"""
        tokens = active_tokens()
        plain, changed = QTextCharFormat(), QTextCharFormat()
        plain.setForeground(QColor(tokens.ink))
        changed.setForeground(QColor(tokens.mark))
        spacing = QTextBlockFormat()
        spacing.setLineHeight(PREVIEW_LINE, QTextBlockFormat.LineHeightTypes.MinimumHeight.value)
        self.preview.clear()
        cursor = QTextCursor(self.preview.document())
        cursor.setBlockFormat(spacing)
        pairs = [(line, self._convert(line)) for line in self._shown_lines()]
        if all(old == new for old, new in pairs):
            quiet = QTextCharFormat()
            quiet.setForeground(QColor(tokens.sub))
            cursor.insertText(i18n.T("這一章已經是" + ("繁體" if self.direction.value() == TO_TRAD else "簡體")), quiet)
        else:
            for index, (old, new) in enumerate(pairs):
                if index:
                    cursor.insertBlock(spacing)
                for text, different in changed_pieces(old, new):
                    cursor.insertText(text, changed if different else plain)
        self.preview.moveCursor(QTextCursor.MoveOperation.Start)
        self._fit_preview(self.width())

    def _fit_preview(self, width: int):
        """視窗這麼寬時剛好放得下那幾行，最高 _PREVIEW_H，再多自己捲動。"""
        document = self.preview.document()
        document.setTextWidth(max(_PREVIEW_H, width - 2 * (S16 + S8 + LINE) - SCROLL_W))
        self.preview.setFixedHeight(min(_PREVIEW_H, round(document.size().height()) + 2 * (S4 + LINE)))

    def _look_for_work(self):
        """有沒有要轉的字：逐字看有沒有會變的字；一個都沒有，再逐行真的轉一次（詞語、用詞對照也會改字）。找到一個就停。"""
        rows = self._scope if self.selected_only() and self._scope else range(len(self._lines))
        seen: set = set()
        for index, row in enumerate(rows):
            seen.update(self._lines[row])
            if index % 256 == 0:
                yield
        letters = "\n".join(sorted(seen - {"\n"}))
        if convert_body_text(letters, self.mode()) != letters:
            return
        block: list = []
        size = 0
        for row in rows:
            block.append(self._lines[row])
            size += len(self._lines[row])
            if size > 2000:
                text = "\n".join(block)
                if self._convert(text) != text:
                    return
                block, size = [], 0
                yield
        text = "\n".join(block)
        if self._convert(text) == text:
            self._say_nothing(True)

    def _check_a_while(self):
        until = time.perf_counter() + _SLICE
        while self._idle_check is not None and time.perf_counter() < until:
            try:
                next(self._idle_check)
            except StopIteration:
                self._idle_check = None
        if self._idle_check is None:
            self._timer.stop()

    def finish_check(self):
        """不等空檔，馬上檢查完。"""
        while self._idle_check is not None:
            self._check_a_while()

    def _say_nothing(self, nothing: bool):
        self._nothing = nothing
        what = "選取的章" if self.selected_only() else "本文"
        i18n.set_text(self.same_label, f"{what}已經是{'繁體' if self.direction.value() == TO_TRAD else '簡體'}" if nothing else "")
        self.convert_button.setEnabled(not nothing)

    # ------------------------------------------------------------------ 結果

    def mode(self) -> str:
        if self.direction.value() == TO_SIMP:
            return SIMP
        return TAIWAN if self.taiwan_toggle.isChecked() else TRAD

    def selected_only(self) -> bool:
        return self.scope_check.isChecked()

    def keep_words_text(self) -> str:
        return self.keep_edit.toPlainText()

    def vocabulary_text(self) -> str:
        return self.vocabulary_edit.toPlainText()
