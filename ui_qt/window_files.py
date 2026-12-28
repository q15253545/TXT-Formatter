"""主視窗：開檔、合併、換讀取編碼、關閉檔案、匯出、同一本書的舊檔，還有換掉本文之前的詢問。

本文換掉之前一律先過 _confirm_discard_changes()：現在的本文在磁碟上沒有完整的一份就問（core/export_records.py 記著每一份，
狀態表在 DEV_NOTES.md「未匯出」）。寧可多問，不能少問。
讀檔、寫檔失敗都說原因、給下一步；寫檔先寫暫存檔再換上去，失敗時原本的檔案不動。
MainWindow 的一部分（mixin），只用 MainWindow 的屬性與方法。"""

import os
from collections import Counter

from PySide6.QtCore import QBuffer, QIODevice, QRect, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImage, QPainter, QTextCursor
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from core.chapter_parse import extract_author_from_intro
from core.chapter_update import dominant_script
from core.docx_reader import DocxError, is_docx, read_docx_text
from core.encoding import detect_line_ending, looks_misdecoded, smart_detect_encoding, strip_invisible_chars
from core.epub_reader import EpubError, is_epub, read_epub
from core.epub_writer import EpubSection, build_epub
from core.export_records import CHANGED, EPUB, FULL, MARKS, SPLIT
from core.file_io import (
    describe_file_error, read_text, read_text_cut_tail, read_text_lossy, write_files_atomic, write_text_atomic,
)
from core.file_merge import merge_texts, natural_key
from core.file_split import section_filenames, split_sections
from core.filename_meta import (
    build_smart_filename, extract_filename_metadata, filename_fields, filename_number, filename_template_for, missing_text,
    same_book_files,
)
from core.pdf_reader import PdfError, PdfPasswordError, is_pdf, read_pdf_text
from core.script_convert import convert_script
from core.title_markers import strip_export_markers, strip_persistent_title_marker

from . import dialogs, i18n, old_files_dialog
from .app_log import action, log, native_dialog
from .dialogs import ELSEWHERE, LOSSY, OTHER_FILE, RETRY, RISK, SHOW_LINE, SKIP, STOP
from .filename_dialog import FilenameDialog
from .merge_files_dialog import MergeFilesDialog
from .old_files_dialog import OldFilesDialog
from .progress import Progress
from .session import allow_shutdown, block_shutdown
from .widgets import breakable_path, dropped_paths
from .window_common import (
    DEFAULT_STRUCTURE_MODE, ENCODING_CODECS, EPUB_ENCODING, MERGE_WARN_BYTES, OPENABLE_NAMES, OPEN_FILE_FILTER, PDF_ENCODING,
    WORD_ENCODING, encoding_label, file_size_text, openable, packaged_encoding,
)
from .window_layout import NO_FILE_TOC

# 要做什麼事而換掉本文（_confirm_discard_changes）：詢問的標題
OPEN, ENCODING, MERGE, CLOSE, QUIT, RESTORE = "open", "encoding", "merge", "close", "quit", "restore"
UPDATE = "update"                 # 接續更新章節：讀檔的視窗標題，不會換掉本文
_LEAVING = {OPEN: "開啟檔案", ENCODING: "換讀取編碼", MERGE: "合併多個檔案", CLOSE: "關閉檔案", QUIT: "關閉程式",
            RESTORE: "還原預設"}
_TITLES = {**_LEAVING, UPDATE: "接續更新章節"}
_READ_ERRORS = (OSError, DocxError, EpubError, PdfError)
# 這麼大的檔要超過 0.4 秒才開得好（24 MB 約 1 秒）：讀檔、辨識章節中間不能更新畫面，一開始就先寫「正在開啟」
_SLOW_BYTES = 8_000_000
_LIKELY_ENCODINGS = ("GB18030", "Big5", "UTF-8", "UTF-16")


class EncodingMismatch(Exception):
    """有字解不開。count：幾個（算不出來是 None）；choices：可以換哪幾種，讀得開的排前面。"""

    def __init__(self, encoding: str, count: int | None, choices: list):
        super().__init__(encoding)
        self.encoding, self.count, self.choices = encoding, count, choices


def _file_size(path: str) -> int:
    """檔案大小；檔案不見了、讀不到算 0（真的去讀的時候再說明原因）。"""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _for_log(error: Exception) -> str:
    """編碼的例外帶著整份本文，repr 會把整本書寫進記錄檔：只記原因和位置。"""
    if isinstance(error, UnicodeError):
        return f"{type(error).__name__}（{getattr(error, 'reason', '')}，第 {getattr(error, 'start', '?')} 個字）"
    return repr(error)


def _same_path(first: str, second: str) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def _readable_choices(path: str, tried: str) -> list:
    """編碼不符時可以換哪幾種：整份讀得開的排前面，都讀不開就照壞一點點也常見的先後。UTF-16 幾乎什麼都解得開
    （解成別的字），一律放最後。"""
    def unreadable(label):
        try:
            read_text(path, ENCODING_CODECS[label])
            return label == "UTF-16"
        except (OSError, UnicodeError, LookupError):
            return True
    return sorted((label for label in _LIKELY_ENCODINGS if ENCODING_CODECS[label] != tried), key=unreadable)


class FilesMixin:
    # ------------------------------------------------------------------ 未匯出、換掉本文之前的詢問

    def _copy_status(self) -> str:
        """現在的本文在磁碟上有沒有一樣的（export_records 的 FULL、MARKS、SPLIT、EPUB、CHANGED）。
        沒開檔、或沒有存過而且一個字都沒有：沒有東西會弄丟，算 FULL。"""
        if self.export_records.is_empty() and not self.editor.toPlainText().strip():
            return FULL
        return self.export_records.status(self._text_version, self.editor.toPlainText)

    @property
    def _document_dirty(self) -> bool:
        """關閉、換檔之前要不要問：磁碟上沒有跟現在一樣的、完整的一份。"""
        return self._copy_status() != FULL

    def _show_unexported(self, text: str | None = None):
        """匯出檔名旁的「未匯出」：任何一種匯出之後都收起來（關閉前要不要再問看 _copy_status）。
        text：手上有現成的整份本文就給，不用再拿一次。"""
        text_of = self.editor.toPlainText if text is None else lambda: text
        self.export_name.set_dirty(self._document_open
                                   and self.export_records.status(self._text_version, text_of) == CHANGED)

    def _confirm_discard_changes(self, purpose: str = OPEN, parent=None) -> bool:
        """換掉目前這份本文之前先問：可以先匯出、直接捨棄或取消。回傳 True 才可以繼續。
        匯出之後再看一次：那一份少了章節標記的話，再問要不要另存完整的。"""
        title = _LEAVING[purpose]
        end = "關閉" if purpose in (CLOSE, QUIT) else "繼續"
        while True:
            status = self._copy_status()
            if status == FULL:
                return True
            if status == CHANGED:
                headline, text = "還有修改沒有匯出", "沒有匯出的修改會遺失，無法復原。"
                save, leave = ("export", f"匯出並{end}"), ("leave", f"不匯出，直接{end}", RISK)
            else:
                headline, text = {
                    MARKS: ("匯出的檔案已移除章節標記", "重新開啟那個檔案時，手動調整過的目錄不會保留。"),
                    SPLIT: ("目前只匯出了分章檔案", "之後要繼續整理，需要一份保留章節標記的 TXT。"),
                    EPUB: ("目前只匯出了 EPUB", "之後要繼續整理，需要一份保留章節標記的 TXT。"),
                }[status]
                save = ("keep", "另存保留標記的檔案" if status == MARKS else "另存 TXT")
                leave = ("leave", f"不另存，直接{end}", RISK)
            blank = not self.editor.toPlainText().strip()          # 本文刪光了：沒有東西可以匯出
            answer = dialogs.ask(parent or self, title, headline, text, buttons=[leave] if blank else [save, leave],
                                 safe=blank)
            if answer == "leave":
                return True
            if answer is None:
                return False
            saved = self.save_file_as() if answer == "export" else self.save_file_as(strip_markers=False, whole_txt=True)
            if not saved:
                return False                # 沒匯出（取消或失敗）：留在原地

    def _on_session_ending(self, manager):
        """Windows 登出、關機：還有東西沒有匯出就先擋下來（Windows 會寫出是哪個程式、為什麼），回到桌面再照關閉程式問。
        Qt 預設是直接結束，什麼都不問。沒有要問的就先存設定：這種結束不會經過 closeEvent。"""
        converting = self.progress is not None and not self.progress.cancellable
        if not converting and not self._document_dirty:
            if not (self._restarting or self._settings_reset):       # 剛還原預設：不能把舊設定寫回去
                self._save_settings()
            return
        manager.cancel()
        block_shutdown(self, i18n.T("轉換進行中" if converting else "還有修改沒有匯出"))
        QTimer.singleShot(0, self, self._ask_after_shutdown)

    def _ask_after_shutdown(self):
        if self.progress is not None or QApplication.activeModalWidget() is not None:
            QTimer.singleShot(1000, self, self._ask_after_shutdown)       # 轉換完、答完目前的詢問再問
            return
        try:
            self.close()
        finally:
            allow_shutdown(self)

    # ------------------------------------------------------------------ 開檔

    @action
    def open_file(self):
        if self._confirm_discard_changes(OPEN):
            self._pick_and_open()

    def _pick_and_open(self):
        path = self._pick_file(OPEN)
        if path:
            self.load_file_path(path)

    def _pick_file(self, purpose: str) -> str:
        with native_dialog():
            path, _ = QFileDialog.getOpenFileName(
                self, i18n.T(_TITLES[purpose]), self._remembered_dir("last_open_dir"), i18n.T(OPEN_FILE_FILTER))
        if path:
            self._ui_state["last_open_dir"] = os.path.dirname(path)
        return path

    def _remembered_dir(self, key: str) -> str:
        """上次開檔／匯出的資料夾；已經不在了（隨身碟拔掉、改名）就不用。"""
        folder = self._ui_state.get(key)
        return folder if isinstance(folder, str) and folder and os.path.isdir(folder) else ""

    def _has_document(self) -> bool:
        return not self.editor.document().isEmpty()

    def _on_page(self) -> bool:
        """還沒有本文：本文欄是整頁的「開始」「正在開啟」「編碼不符」。"""
        return not self._document_open and not self._has_document()

    # ---- 拖曳

    def _can_drop(self) -> bool:
        """詢問、工具視窗開著、正在讀檔時不收檔案：會換掉正在問的那一份本文。"""
        return self.progress is None and QApplication.activeModalWidget() is None and not self._tool_dialogs

    def _show_drop_overlay(self):
        """拖檔案進來：放置區蓋上來，接下來的拖曳都由它處理（沒開檔時只有「開啟檔案」一區）。"""
        if self._can_drop():
            (self.drop_overlay if self._has_document() else self.empty_drop_overlay).cover()

    def dragEnterEvent(self, event):
        if dropped_paths(event) and self._can_drop():
            event.acceptProposedAction()
            self._show_drop_overlay()

    def dropEvent(self, event):
        paths = dropped_paths(event)
        if paths:
            event.acceptProposedAction()
            self._open_dropped_file(paths)

    @action
    def _open_dropped_file(self, paths: list):
        """拖曳到本文（放置區沒有出現時）：跟拖到視窗其他地方一樣。一次好幾個檔就是合併；不支援的寫在提示列。"""
        if not self._can_drop():
            return
        usable = [path for path in paths if openable(path)]
        if len(usable) > 1:
            self.merge_files(paths)
            return
        if usable and not (self._confirm_discard_changes(OPEN) and self.load_file_path(usable[0])):
            return
        self._say_unsupported(paths)

    @action
    def _on_overlay_dropped(self, zone: str, paths: list):
        usable = [path for path in paths if openable(path)]
        if zone != "update" or not usable:
            self._open_dropped_file(paths)
        elif len(usable) > 1:
            self._hint("接續更新章節一次一個檔案")
        else:
            self.import_chapter_update(usable[0])

    def _say_unsupported(self, paths: list):
        names = [os.path.basename(path) for path in paths if not openable(path)]
        if not names:
            return
        text = "無法開啟「{}」" + (f"等 {len(names):,} 個檔案" if len(names) > 1 else "")
        if self._on_page():
            self.state_page.show_notice(text + "，不支援這種格式", names[0])
        else:
            self._hint(text + f"；支援 {OPENABLE_NAMES}", names[0])

    # ---- 讀一個檔

    def _read_document(self, path: str, encoding: str, *, password: str = "", report=None, lossy: bool = False):
        """回傳（文字, 解不開的字數, 編碼）；使用者取消是 None。讀不到、壞掉、要密碼、編碼不符都丟例外，由呼叫端決定怎麼問。"""
        self._epub_info = None
        if is_pdf(path):
            text = read_pdf_text(path, password, report)
            return None if text is None else (text, 0, PDF_ENCODING)
        if is_epub(path):
            text, self._epub_info = read_epub(path)
            return text, 0, EPUB_ENCODING
        if is_docx(path):
            return read_docx_text(path), 0, WORD_ENCODING
        return (*self._read_text(path, encoding, lossy), encoding)

    def _read_text(self, path: str, encoding: str, lossy: bool) -> tuple:
        """先嚴格解碼。不預設容錯：解不開的位元組會變成「�」，一旦照這樣編輯、匯出，原本的字就真的沒了，
        而且使用者不一定看得出來。lossy：使用者看過說明、還是要這樣開。"""
        self._cut_tail_read = False
        if lossy:
            return read_text_lossy(path, encoding)
        try:
            return read_text(path, encoding), 0
        except (UnicodeError, LookupError) as error:
            log.warning("以 %s 嚴格解碼失敗：%s", encoding, error)
            cut_tail = None if isinstance(error, LookupError) else read_text_cut_tail(path, encoding)
        if cut_tail is not None:
            log.warning("檔案結尾有 %d 個位元組不成字，已略過", cut_tail[1])
            self._cut_tail_read = True
            return cut_tail[0], 0
        try:
            count = read_text_lossy(path, encoding)[1] or None
        except (UnicodeError, LookupError):
            count = None
        raise EncodingMismatch(encoding, count, _readable_choices(path, encoding))

    def _read_or_ask(self, path: str, encoding: str | None, purpose: str, progress, *, lossy: bool = False):
        """讀一個檔，有問題就問到底（再試一次、換編碼、輸入密碼）；目前的本文都不動。encoding：None＝自動判斷；
        讀到的編碼是不是使用者選的記在 _read_picked。
        回傳（文字, 解不開的字數, 編碼）；沒有要開是 None；要換一個檔案是 OTHER_FILE。"""
        name, title = os.path.basename(path), _TITLES[purpose]
        password, asked = "", False

        def report(done: int, total: int) -> bool:
            return not progress.step(done, total, f"讀取第 {done:,}／{total:,} 頁")

        while True:
            try:
                codec = packaged_encoding(path) or encoding or smart_detect_encoding(path)
                read = self._read_document(path, codec, password=password, report=report, lossy=lossy)
                if read is None:
                    self._show_status("已取消開啟")
                self._read_picked = encoding is not None
                return read
            except PdfPasswordError:
                progress.pause()
                password, asked = dialogs.ask_password(self, name, wrong=asked, title=title), True
                if password is None:
                    self._show_status("已取消開啟：沒有輸入密碼")
                    return None
            except EncodingMismatch as problem:
                progress.pause()
                if purpose == OPEN and self._on_page():
                    self._mismatched = path, problem.encoding
                    self.state_page.show_encoding(encoding_label(problem.encoding), problem.count, problem.choices)
                    return None
                choice, label = dialogs.decode_failure(self, name, problem.encoding, problem.choices, title=title,
                                                       count=problem.count)
                if choice not in (RETRY, LOSSY):
                    self._show_status("已取消開啟：編碼不符")
                    return None
                encoding, lossy = ENCODING_CODECS[label] if choice == RETRY else problem.encoding, choice == LOSSY
            except _READ_ERRORS as error:
                log.warning("開啟 %s 失敗：%r（%r）", path, error, error.__cause__)
                progress.pause()
                answer = dialogs.read_failed(self, title, path, error, other=purpose != ENCODING)
                if answer != RETRY:
                    return answer

    def _on_page_reload(self, label: str):
        """整頁的編碼不符：換一種編碼重新讀取。"""
        self.load_file_path(self._mismatched[0], encoding=ENCODING_CODECS[label])

    def _on_page_lossy(self):
        path, encoding = self._mismatched
        self.load_file_path(path, encoding=encoding, lossy=True)

    def _on_page_cancelled(self):
        if self.progress is not None:
            self.progress.cancel()
            return
        self.state_page.show_start()
        self.editor.setFocus()

    # ---- 換上去

    @action
    def load_file_path(self, path: str, encoding: str | None = None, merged: tuple | None = None, *,
                       purpose: str = OPEN, lossy: bool = False) -> bool:
        """開一個檔；回傳有沒有開成。換掉目前的本文之前，呼叫端要先過 _confirm_discard_changes。
        merged＝（合併好的文字, 顯示的名稱, 書名）：合併多個檔案（merge_files），path 傳空字串。"""
        other = False
        with Progress(self, _TITLES[purpose], os.path.basename(path), page=self.state_page if self._on_page() else None) as progress:
            slow = merged is None and _file_size(path) >= _SLOW_BYTES and not packaged_encoding(path)
            if merged is not None:
                read = merged[0], 0, "utf-8"            # 每個檔讀的時候已經各自解碼、移除過 BOM 與零寬字元
            else:
                if slow:
                    progress.step(1, 3, "讀取檔案", now=True)
                read = self._read_or_ask(path, encoding, purpose, progress, lossy=lossy)
            other = read == OTHER_FILE
            if read is None or other:
                pass
            elif slow and not progress.step(2, 3, "辨識章節", now=True):
                self._show_status("已取消開啟")
                read = None
            else:
                self._show_document(path, *read, merged)
        if other:
            self._pick_and_open()
            return False
        return read is not None

    def _show_document(self, path: str, content: str, damaged: int, encoding: str, merged: tuple | None):
        """讀好的本文換上去：從這裡開始不能取消，目前的本文換掉了。"""
        packaged = bool(packaged_encoding(path))       # 沒有文字編碼可選（讀出來就是 Unicode）
        removed_boms = removed_zero_width = line_breaks = 0
        if merged is None:
            content, removed_boms, removed_zero_width, line_breaks = strip_invisible_chars(content)

        self.close_find_bar()
        self._forget_checks()
        self._drop_line_caches()
        self._resume_previews()
        self.body_notices.clear()
        self.export_records.clear()
        self.input_file = path
        self.detected_encoding = encoding
        self._encoding_picked = merged is None and self._read_picked
        self.raw_lines = content.split("\n")
        self.auto_titles = {}
        self.force_lv1_chapters = set()
        self.force_lv2_chapters = set()
        self._set_structure(DEFAULT_STRUCTURE_MODE)
        self.toc_full_labels = {}
        self.chapter_raw_map = {}
        self._pending_line_maps = []
        self._cut_state = None
        self._show_cut_notice()

        self.metadata_bar.reset()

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
            size = os.path.getsize(path)
        except OSError:      # 讀完之後檔案被移走或改名（合併的沒有檔案）
            size = len(content.encode("utf-8" if packaged else encoding, "replace"))
        display_name = merged[1] if merged is not None else os.path.basename(path)
        self.metadata_bar.set_filename(display_name, file_size_text(size))
        if packaged:
            self._show_encoding("", "這種檔案沒有編碼可以換")
        elif merged is not None:
            self._show_encoding("LF", "合併的文件沒有編碼可以換")
        else:
            self._show_encoding(self._line_ending_of(path))
        status = i18n.T("已載入：") + display_name
        if self._settings_notice:
            status += "；" + i18n.T(self._settings_notice)
            self._settings_notice = ""
        # 會掉字的問題放在本文上方的提示列（狀態文字一閃就過）；其餘只是告知做了什麼，寫在狀態文字
        self._show_file_notices(damaged=damaged, cut_tail=merged is None and self._cut_tail_read,
                                garbled=not packaged and looks_misdecoded(content),
                                hard_wrapped=self._wrap_worth_fixing())
        if removed_boms:
            status += i18n.T(f"；已移除 {removed_boms} 個 BOM 字元")
        if removed_zero_width:
            status += i18n.T(f"；已移除 {removed_zero_width} 個零寬字元")
        if line_breaks:
            status += i18n.T(f"；已將 {line_breaks} 個特殊換行字元換成一般換行")
        self._show_status(status, translated=True)
        log.info("載入 %s：%.2f MB、編碼 %s、%d 行、目錄 %d 項（推定卷 %d）、移除 BOM %d 個、零寬字元 %d 個、換行字元 %d 個",
                 display_name, size / (1024 * 1024), encoding, len(self.raw_lines), len(self.chapter_raw_map),
                 len(self.virtual_volume_items), removed_boms, removed_zero_width, line_breaks)
        focus = QApplication.focusWidget()
        self.state_page.show_start()          # 關閉檔案之後要回到開始，不是停在編碼不符
        self._set_document_actions_enabled(True)
        if self._pending_side_panel:
            self._open_pending_side_panel()
        self._checkpoint_document()   # 建立復原歷史的第一步（載入後的初始狀態）
        if merged is None:            # 合併出來的還沒有檔案：關閉前要問
            self.export_records.add(path, FULL, self._text_version, content)
        self._show_unexported(content)
        # 書名欄還在編輯的話先離開：編輯中不換列，新檔案的書名會擠在舊的排法裡
        if self.metadata_bar.is_editing() or (focus is not None and self.state_page.isAncestorOf(focus)):
            self.editor.setFocus()
        # 檔名現在就算好：等下一輪再算的話，上方會先排一次、又換一次列
        self._refresh_export_name()
        self._warm_scan_caches()

    @staticmethod
    def _line_ending_of(path: str) -> str:
        try:
            return detect_line_ending(path)
        except OSError:                 # 剛讀完檔案就被移走、佔用：本文已經換上去了，不能停在一半
            return ""

    def _start_untitled_document(self):
        """沒開檔時在本文區打字或貼上：當成未命名的新文件（跟記事本、Word 一樣），目錄、排版、匯出都能用。
        跟合併出來的本文一樣沒有原檔路徑，關閉前會提醒匯出。"""
        if self._document_open or not self._has_document():
            return
        self._document_open = True
        self.reading_button.setChecked(False)       # 正在打字、剛貼上：接著還要編輯
        self.export_records.clear()
        self.input_file = ""
        self.detected_encoding = "utf-8"
        self._encoding_picked = False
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
        self._show_encoding("LF", "未命名的文件沒有編碼可以換")
        self._show_file_notices()
        status = i18n.T("已建立新文件")
        if removed_boms:
            status += i18n.T(f"；已移除 {removed_boms} 個 BOM 字元")
        if removed_zero_width:
            status += i18n.T(f"；已移除 {removed_zero_width} 個零寬字元")
        self._show_status(status, translated=True)
        self._set_document_actions_enabled(True)
        if self._pending_side_panel:
            self._open_pending_side_panel()
        self._show_unexported()
        self._refresh_export_name()
        self._warm_scan_caches()

    def _fill_epub_metadata(self):
        """EPUB 裡寫的書名、作者比檔名可靠：有寫就用它蓋掉從檔名猜的（狀態還是照檔名）。"""
        info = self._epub_info or {}
        if info.get("title"):
            self.metadata_bar.title_input.fill(info["title"])
        if info.get("author"):
            self.metadata_bar.author_input.fill(info["author"])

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
    def _on_encoding_changed(self, choice: str):
        """換編碼＝整份重新讀檔，會丟掉目前的修改，所以要先問過。跟現在讀的是同一種（「自動」判斷出來也是它）就只換打勾。"""
        if not self.input_file:
            return
        wanted = ENCODING_CODECS.get(choice)
        try:
            same = (wanted or smart_detect_encoding(self.input_file)) == self.detected_encoding
        except _READ_ERRORS:
            same = False                      # 讀不到：下面重新讀的時候會問
        if same:
            self._encoding_picked = wanted is not None
        elif self._confirm_discard_changes(ENCODING):
            self.load_file_path(self.input_file, encoding=wanted, purpose=ENCODING)
        # 沒有換成（使用者取消、檔案讀不到、編碼不符選了不開）：打勾要轉回原本的，不然跟實際讀的不一致。
        self._tick_encoding()

    def _tick_encoding(self):
        """選單打勾使用者選的那一項；自動判斷的勾「自動」。"""
        self.encoding_button.set_choice(self._encoding_name("自動") if self._encoding_picked else "自動")

    def _encoding_name(self, fallback: str) -> str:
        """目前這個檔的編碼在選單上的名稱；選單裡沒有的（Word、EPUB…）回傳 fallback。"""
        return next((name for name, codec in ENCODING_CODECS.items() if codec == self.detected_encoding), fallback)

    def _show_encoding(self, line_ending: str, fixed: str = ""):
        """本文下緣的讀取編碼。line_ending 是空的＝Word、EPUB、PDF，讀出來就是 Unicode；
        fixed：不能換編碼的原因，寫在滑鼠提示。"""
        self.encoding_button.show_encoding(self._encoding_name(self.detected_encoding.upper()), line_ending,
                                           changeable=not fixed, reason=fixed)
        self._tick_encoding()

    # ------------------------------------------------------------------ 合併多個檔案

    @action
    def merge_files(self, paths: list | None = None):
        """合併多個檔案（每章一個檔）成一份新的本文：照檔名裡的數字排序，可以在視窗裡調整（core/file_merge.py）。"""
        if paths is None:
            paths = self._pick_files_to_merge(self)
            if not paths:
                return
        if sum(openable(path) for path in paths) < 2:
            self._open_dropped_file(paths)
            return
        found = self._read_to_merge(paths, self)
        if found is None:
            return
        parts, skipped = found
        if len(parts) < 2:
            names = "\n".join(f"{name}（{reason}）" for name, reason in skipped[:10])
            more = f"\n……{len(skipped) - 10:,}" if len(skipped) > 10 else ""
            if dialogs.ask(self, _TITLES[MERGE], f"只讀到 {len(parts)} 個檔案，無法合併", file=names + more,
                           buttons=[(OTHER_FILE, "選擇其他檔案…")], cancel="關閉"):
                self.merge_files()
            return
        dialog = MergeFilesDialog(parts, bool(self._ui_state.get("merge_title_from_name", True)), self, skipped,
                                  more=lambda paths: self._more_to_merge(paths, dialog),
                                  leave=lambda: self._confirm_discard_changes(MERGE, dialog))
        accepted = dialogs.run(dialog) == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if not accepted:
            return
        parts = dialog.result_parts
        self._ui_state["merge_title_from_name"] = dialog.result_title_from_name
        text = merge_texts(parts, dialog.result_title_from_name)
        folder = os.path.basename(os.path.dirname(os.path.abspath(parts[0][0])))
        title = extract_filename_metadata(folder)[0] if folder else ""
        self.load_file_path("", merged=(text, i18n.T(f"合併 {len(parts)} 個檔案"), title), purpose=MERGE)

    def _pick_files_to_merge(self, parent) -> list:
        with native_dialog():
            paths, _ = QFileDialog.getOpenFileNames(
                parent, i18n.T(_TITLES[MERGE]), self._remembered_dir("last_open_dir"), i18n.T(OPEN_FILE_FILTER))
        if paths:
            self._ui_state["last_open_dir"] = os.path.dirname(paths[0])
        return paths

    def _more_to_merge(self, paths: list | None, dialog):
        """合併視窗的「加入檔案…」、拖進那個視窗：再讀這幾個。沒有要加是 None。"""
        paths = paths or self._pick_files_to_merge(dialog)
        size = sum(_file_size(path) for path, _text in dialog.parts())
        return self._read_to_merge(paths, dialog, size) if paths else None

    def _read_to_merge(self, paths: list, parent, already: int = 0):
        """讀要合併的檔，照檔名裡的數字排：（[(路徑, 文字)], [(檔名, 沒讀到的原因)]）；使用者取消是 None。
        合計很大時先問：合成一份之後排版、檢查都跟著變慢（24 MB 的書一鍵排版約 4 秒）。already：已經在視窗裡的合計多大。"""
        usable = sorted((path for path in paths if openable(path)), key=natural_key)
        total = already + sum(_file_size(path) for path in usable)
        if total > MERGE_WARN_BYTES >= already and not dialogs.confirm(
                parent, _TITLES[MERGE], f"合計 {total / 1e6:,.0f} MB", "檔案較大，合併後排版與檢查會比較慢，也會用到較多記憶體。",
                yes="繼續合併"):
            return None
        parts, skipped = self._read_merge_parts(usable, parent)
        if parts is None:
            self._show_status("已取消合併")
            return None
        return parts, [(os.path.basename(path), i18n.T("不支援這種格式")) for path in paths if not openable(path)] + skipped

    def _read_merge_parts(self, paths, parent=None):
        """一個一個讀要合併的檔，有進度、可以取消（取消時回傳 (None, 略過的)）。讀不到的檔略過、記下原因，不整批放棄；
        編碼不符的詢問可以「其餘檔案比照處理」；要密碼的不問（一個一個問會打斷整批）。parent：進度和詢問放在哪個視窗上面。
        回傳（[(路徑, 文字)], [(檔名, 原因)]）。"""
        parts, skipped = [], []
        remember: dict = {}
        with Progress(self, _TITLES[MERGE], over=parent) as progress:
            for index, path in enumerate(paths):
                name, detail = os.path.basename(path), f"讀取第 {index + 1:,}／{len(paths):,} 個檔案"
                progress.rename(name)

                def report(done: int = 0, pages: int = 1) -> bool:
                    return not progress.step(index * 100 + 100 * done // pages, len(paths) * 100, detail)

                if report():
                    return None, skipped
                try:
                    read = self._read_merge_part(path, progress, report, remember, parent)
                except _READ_ERRORS as error:
                    log.warning("開啟 %s 失敗：%r（%r）", path, error, error.__cause__)
                    if isinstance(error, PdfPasswordError):
                        reason = "需要密碼，請單獨開啟"
                    else:                   # 原因只留第一句
                        reason = (describe_file_error(error) if isinstance(error, OSError) else str(error)).split("。")[0]
                    skipped.append((name, i18n.T(reason)))
                    continue
                if read is None:
                    return None, skipped
                if read == SKIP:
                    skipped.append((name, i18n.T("編碼不符，已略過")))
                    continue
                parts.append((path, strip_invisible_chars(read[0])[0]))
        return parts, skipped

    def _read_merge_part(self, path: str, progress, report, remember: dict, parent=None):
        """回傳跟 _read_document 一樣；使用者要取消整個合併是 None，這個檔不要是 SKIP。
        remember：前面勾了「其餘檔案比照處理」的選擇。"""
        encoding, lossy = packaged_encoding(path) or smart_detect_encoding(path), False
        followed = False                    # 照前面的選擇換過編碼了，還是解不開：這個檔要另外問
        while True:
            try:
                return self._read_document(path, encoding, report=report, lossy=lossy)
            except EncodingMismatch as problem:
                action_, label = remember.get("action"), remember.get("label")
                if not remember or followed:
                    progress.pause()
                    chosen: dict = {}
                    action_, label = dialogs.decode_failure(parent or self, os.path.basename(path), problem.encoding, problem.choices,
                                                            chosen, title=_TITLES[MERGE], count=problem.count)
                    remember.update(chosen)
                followed = True
                if action_ == STOP:
                    return None
                if action_ == RETRY:
                    encoding = ENCODING_CODECS[label]
                elif action_ == LOSSY:
                    encoding, lossy = problem.encoding, True
                else:
                    return SKIP

    # ------------------------------------------------------------------ 關閉檔案

    @action
    def clear_all(self):
        """關閉檔案（開啟檔案旁的箭頭）：清掉目前的本文與所有章節標記狀態，回到剛啟動時的樣子。

        復原歷史整個重設（不是疊加一筆「關閉後」的快照）：關閉之後不能復原，所以磁碟上沒有完整的一份時先問；
        有的話直接關。"""
        if not self._document_open and not self.editor.toPlainText().strip():
            return
        if not self._confirm_discard_changes(CLOSE):
            return
        self.close_find_bar()
        self._document_open = False
        self._forget_checks()
        self._drop_line_caches()
        self.body_notices.clear()
        self.export_records.clear()
        self.input_file = ""
        self.raw_lines = [""]
        self.auto_titles = {}
        self.force_lv1_chapters = set()
        self.force_lv2_chapters = set()
        self._set_structure(DEFAULT_STRUCTURE_MODE)
        self._drop_toc_items()
        self.tree.clear()
        self.tree.set_empty_text(NO_FILE_TOC)
        self._cut_state = None
        self._toc_serial += 1
        self._mark_synced("")
        self.merged_titles = {}
        self.absorbed_titles = {}
        self._set_editor_text("")
        self._pending_line_maps = []
        self.metadata_bar.reset()
        self.place_bar.set_place([], "")
        self.encoding_button.show_encoding("", "", changeable=False)
        self._update_toc_count()
        self._history = []
        self._history_position = -1
        self._checkpoint_document()
        self._set_document_actions_enabled(False)
        self._show_unexported()
        self._show_cut_notice()
        self.editor.setFocus()                  # 可以直接貼上、打字
        self._show_status("已關閉檔案")

    # ------------------------------------------------------------------ 匯出

    @action
    def save_file_as(self, *, strip_markers: bool | None = None, whole_txt: bool = False) -> bool:
        """匯出 TXT（匯出設定選 EPUB 時匯出 EPUB）；回傳有沒有匯出。strip_markers 為 None 時照「匯出時移除章節標記」的設定。
        只能用名稱傳：按鈕的 clicked 會帶一個 checked=False 進來，當成位置參數就蓋掉設定了。"""
        content = self.editor.toPlainText()
        if not content.strip():
            if self._document_open:
                self._hint("本文是空的，沒有內容可以匯出")
            return False
        if self.export_format == "EPUB" and not whole_txt:
            return self._export_epub()
        strip = self._strip_markers_on_export if strip_markers is None else strip_markers
        if self.export_split and not whole_txt:
            return self._export_split(strip)
        version = self._text_version
        written, stripped = strip_export_markers(content) if strip else (content, 0)
        # 加 BOM：沒有 BOM 的 UTF-8，Windows 檔案總管的預覽、舊版記事本會當成系統編碼（Big5）顯示成亂碼
        path = self._write_export(self._suggest_export_filename(), "文字檔 (*.txt)", ".txt",
                                  lambda path: write_text_atomic(path, written, encoding="utf-8-sig"))
        if not path:
            return False
        self._exported(path, MARKS if stripped else FULL, version, content)
        old = len(self._old_files(path)) if self._ask_old_files_on_export else 0
        self._notify_exported("已匯出 TXT 到 {}" + (f"，移除 {stripped:,} 個章節標記" if stripped else ""), path, old)
        return True

    def _export_start(self) -> str:
        """匯出的選檔視窗從哪裡開始：上次匯出的資料夾；還沒匯出過就放在原檔旁邊。"""
        return (self._remembered_dir("last_export_dir")
                or (os.path.dirname(self.input_file) if self.input_file else "")
                or self._remembered_dir("last_open_dir"))

    def _write_export(self, default_name: str, file_filter: str, suffix: str, write) -> str:
        """選位置、寫檔；寫不進去說原因，可以同一個位置再試一次、另選位置。回傳寫到哪裡，沒有匯出是空字串。
        write(路徑)：自己先寫暫存檔、成功才取代目標檔，中途失敗時原本的檔案不會被動到。"""
        path = ""
        while True:
            if not path:
                folder = self._export_start()
                with native_dialog():
                    path, _ = QFileDialog.getSaveFileName(
                        self, i18n.T("匯出"), os.path.join(folder, default_name) if folder else default_name,
                        i18n.T(file_filter))
                if not path:
                    return ""
                if suffix != ".txt" and not path.lower().endswith(suffix):
                    path += suffix
            try:
                write(path)
                return path
            except (OSError, UnicodeError) as error:
                log.warning("寫入 %s 失敗：%s", path, _for_log(error))
                answer = dialogs.write_failed(self, path, error)
                if answer == SHOW_LINE:
                    self._jump_to_line(error.object.count("\n", 0, error.start) + 1)
                if answer == ELSEWHERE:
                    path = ""
                elif answer != RETRY:
                    return ""

    def _exported(self, path: str, kind: str, version: int, content: str):
        """匯出成功：記下這一份存成了什麼樣子。content：匯出那一刻的整份本文。"""
        self._ui_state["last_export_dir"] = os.path.dirname(path)
        self.export_records.add(path, kind, version, content)
        self._show_unexported()

    def _notify_exported(self, text: str, path: str, old: int = 0):
        """匯出完成的提示列：放在哪個資料夾、開啟資料夾；有同一本書的舊檔時多一顆檢視。完整的路徑在狀態文字。"""
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        show = ("開啟資料夾", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
        review = (f"檢視 {old:,} 個舊檔…", lambda: self._review_old_files(path)) if old else None
        self._notify_done(text, breakable_path(os.path.normpath(folder)), undo=False, action=review or show, more=show if review else None)
        self._show_status(i18n.T("已匯出：") + os.path.normpath(path), translated=True)

    def _set_export_format(self, export_format):
        """匯出設定的「匯出格式」；上方的匯出按鈕跟著寫「匯出 TXT／匯出 EPUB」。"""
        self.export_format = export_format if export_format in ("TXT", "EPUB") else "TXT"
        if self.export_format != "TXT":
            self.export_split = False
        i18n.set_text(self.save_button, f"匯出 {self.export_format}")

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
        本文還是 TXT 的形式，關閉前會再問要不要存一份 TXT。"""
        self._sync_raw_lines()
        self._ensure_toc_current()
        version, content = self._text_version, self.editor.toPlainText()
        sections, front = self._epub_sections()
        author = self.metadata_bar.author()
        language = "zh-Hans" if dominant_script(self.raw_lines) == "simp" else "zh-Hant"

        def write(path: str):
            title = self.metadata_bar.book_title() or os.path.splitext(os.path.basename(path))[0]
            build_epub(path, title, author, sections, front, self._epub_cover_png(title, author), language)

        path = self._write_export(self._export_name(), "EPUB 電子書 (*.epub)", ".epub", write)
        if not path:
            return False
        self._exported(path, EPUB, version, content)
        self._notify_exported("已匯出 EPUB 到 {}", path)
        return True

    def _export_split(self, strip: bool) -> bool:
        """匯出方式「每章一個檔」：目錄的每一項存成一個 TXT，放進一個以匯出檔名命名的資料夾
        （core/file_split.py）。全部寫好才放進去，取消、失敗都不會留下一半。"""
        self._sync_raw_lines()
        self._ensure_toc_current()
        version, content = self._text_version, self.editor.toPlainText()
        sections = split_sections(self.raw_lines, self.chapter_raw_map.values())
        names = section_filenames([title for title, _body in sections])
        texts = ["\n".join(body) for _title, body in sections]
        if strip:
            texts = [strip_export_markers(text)[0] for text in texts]
        folder, agreed = "", False
        while True:
            if not folder:
                with native_dialog():
                    parent = QFileDialog.getExistingDirectory(self, i18n.T("選擇要放資料夾的位置"), self._export_start())
                if not parent:
                    return False
                folder, agreed = os.path.join(parent, self._export_name()), False
            existing = 0 if agreed else sum(os.path.exists(os.path.join(folder, name)) for name in names)
            if existing:
                answer = dialogs.ask(self, "匯出", f"資料夾裡已經有 {existing:,} 個同名的檔案", "取代後，原本的檔案無法復原。",
                                     file=folder + os.sep, buttons=[(ELSEWHERE, "另選位置…"),
                                                                    ("replace", f"取代 {existing:,} 個檔案", RISK)])
                if answer is None:
                    return False
                if answer == ELSEWHERE:
                    folder = ""
                    continue
                agreed = True
            try:
                with Progress(self, "匯出", os.path.basename(folder)) as progress:
                    done = write_files_atomic(
                        folder, list(zip(names, texts)), encoding="utf-8-sig",
                        progress=lambda count, total: not progress.step(count, total, f"寫入第 {count:,}／{total:,} 個檔案"))
            except (OSError, UnicodeError) as error:
                log.warning("寫入 %s 失敗：%s", folder, _for_log(error))
                answer = dialogs.write_failed(self, folder, error, whole=False)
                if answer == ELSEWHERE:
                    folder = ""
                elif answer != RETRY:
                    return False
                continue
            if not done:
                self._show_status("已取消匯出")
                return False
            break
        self.export_records.forget_in(folder, names)
        self._exported(folder, SPLIT, version, content)
        self._notify_exported(f"已匯出 {len(names):,} 個檔案到 {{}}", folder)
        return True

    # ------------------------------------------------------------------ 同一本書的舊檔

    def _old_files(self, new_path: str) -> list:
        """匯出的資料夾裡同一本書的舊檔（檔名的書名、作者一樣）：[(路徑, 附註, 要不要先勾)]。
        只看匯出的資料夾：開的檔案在別的地方（下載資料夾的原檔）不列，不然每次匯出到別的資料夾都會出現。"""
        title, author, _status = extract_filename_metadata(new_path)
        title = self.metadata_bar.book_title() or title
        author = self.metadata_bar.author() or author
        whole = self.export_records.full_path(self._text_version, self.editor.toPlainText)
        files = []
        for path, same_author in same_book_files(os.path.dirname(new_path), title, author, exclude=[new_path]):
            if whole and _same_path(path, whole):
                files.append((path, "保留章節標記的檔案", False))       # 剛匯出的那一份沒有標記：移走就沒有完整的了
            elif self.input_file and _same_path(path, self.input_file):
                files.append((path, "剛才開啟的檔案", same_author))
            else:
                files.append((path, "" if same_author else "檔名沒有作者", same_author))
        return files

    @action
    def _review_old_files(self, new_path: str):
        """匯出後提示列的「檢視 N 個舊檔…」：勾選的移到資源回收筒。"""
        files = self._old_files(new_path)
        if not files:
            self._hint("資料夾裡沒有同一本書的舊檔")
            return
        dialog = OldFilesDialog(files, self)
        accepted = dialogs.run(dialog) == QDialog.DialogCode.Accepted
        chosen = dialog.chosen()
        dialog.deleteLater()
        if not accepted:
            return
        moved = 0
        while chosen:
            failed = []
            for path in chosen:
                copies = self.export_records.copies_at(path)
                if old_files_dialog.move_to_trash(path):
                    moved += 1
                    self.export_records.drop(copies)
                    if self.input_file and _same_path(path, self.input_file):
                        self._follow_new_file(new_path)
                else:
                    failed.append(path)
            if not failed or dialogs.ask(
                    self, "移到資源回收筒", f"{len(failed):,} 個檔案沒有移動", "檔案可能正被其他程式使用。",
                    file="\n".join(os.path.basename(path) for path in failed), buttons=[(RETRY, "再試一次")],
                    cancel="關閉") != RETRY:
                break
            chosen = failed
        self._show_unexported()
        if moved:
            self._notify_done(f"已移到資源回收筒：{moved:,} 個舊檔", undo=False)

    def _follow_new_file(self, new_path: str):
        """開的那個檔已經丟進資源回收筒：之後就當成開的是剛匯出的新檔。"""
        self.input_file = new_path
        self.metadata_bar.set_filename(os.path.basename(new_path), file_size_text(_file_size(new_path)))

    # ------------------------------------------------------------------ 匯出檔名、匯出設定

    def _filename_fields(self, refresh: bool = True) -> dict:
        """匯出檔名的變數：書籍資料的欄位，加上目錄裡的卷數與番外章數
        （章名有「番外」、或放在名稱有「番外」的卷底下的章都算）。refresh=False：目錄落後本文時不先更新。"""
        if refresh:
            self._current_toc()
        extra, volumes, missing = self._toc_name_parts()
        bar = self.metadata_bar
        return filename_fields(bar.book_title(), bar.author(), bar.status(), bar.last_vol_text(),
                               bar.last_ch_text(), extra, volumes, missing)

    def _toc_name_parts(self) -> tuple:
        """匯出檔名裡照目錄算的部分：（番外章數, 卷數, 缺章）。目錄沒重建、檢查方式沒換就沿用
        （改書名時每打一個字都會更新檔名）。"""
        key = (self._toc_serial, self.chapter_panel.missing_mode())
        if self._name_parts_cache[0] == key:
            return self._name_parts_cache[1]
        extra = volumes = 0
        for item, record in self.chapter_records.items():
            if record.get("kind") == "volume":
                volumes += 1
            elif record.get("kind") == "chapter":
                parent = item.parent()
                parent_title = self.chapter_records.get(parent, {}).get("title", "") if parent is not None else ""
                if record.get("prefix") == "番外" or "番外" in record.get("title", "") or "番外" in parent_title:
                    extra += 1
        self._name_parts_cache = (key, (extra, volumes, self._filename_missing()))
        return self._name_parts_cache[1]

    def _filename_missing(self) -> str:
        """檔名的缺章：跟章節問題清單同一份結果（照「選項」的章號檢查方式）。合集不寫（分不清是哪一部）；
        節、自訂特殊標題各自的編號不算。每卷重新數的書帶卷號，章號全書不重複的只寫章號。"""
        reports = self._find_collection_missing_from_toc()
        if any(report["group"]["work"] is not None for report in reports):
            return ""
        found, seen, repeated = [], set(), False
        for report in reports:
            group = report["group"]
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

    def _export_name(self, refresh: bool = True) -> str:
        """實際匯出時用的名稱：TXT、EPUB 是檔名，每章一個檔是資料夾名稱。上方看到的也是這一個。"""
        name = self._suggest_export_filename(refresh)
        if self.export_format == "EPUB":
            return os.path.splitext(name)[0] + ".epub"
        return os.path.splitext(name)[0] if self.export_split else name

    def _refresh_export_name(self):
        """上方的匯出檔名。大檔打字之後目錄還沒更新時先照舊的目錄寫（改書名的每個字都會來這裡，不能每次等目錄）；
        真的匯出前會更新目錄，目錄一更新這裡就跟著重寫。"""
        self._export_name_timer.stop()
        name = self._export_name(refresh=False) if self._document_open else ""
        self.export_name.set_name(name, folder=self.export_split)

    def _suggest_export_filename(self, refresh: bool = True) -> str:
        if not self.metadata_bar.book_title():
            if not self.input_file:
                return "未命名.txt"
            # 開的是 Word 檔也存成 TXT
            return os.path.splitext(os.path.basename(self.input_file))[0] + ".txt"
        template = filename_template_for(self.metadata_bar.status(), self.filename_ongoing, self.filename_completed)
        return convert_script(build_smart_filename(self._filename_fields(refresh), template), self.filename_script)

    def _current_toc(self):
        """大檔打字後目錄不會自己更新：要拿目錄算東西（檔名的最新章、缺章）之前先更新。"""
        if self.raw_lines:
            self._sync_raw_lines()
            self._ensure_toc_current()

    @action
    def open_filename_dialog(self, edit_name: bool = False):
        """匯出設定。edit_name：從匯出檔名旁的「格式…」打開，直接展開這本書用的檔名格式。"""
        dialog = FilenameDialog(self.filename_ongoing, self.filename_completed, self.filename_script,
                                self._filename_fields(), self.metadata_bar.status(), self,
                                strip_markers=self._strip_markers_on_export,
                                ask_old_files=self._ask_old_files_on_export, export_format=self.export_format,
                                split_chapters=self.export_split, edit_name=edit_name)
        if dialogs.run(dialog) != QDialog.DialogCode.Accepted:
            return
        self._ask_old_files_on_export = dialog.result_ask_old_files
        self.filename_ongoing, self.filename_completed = dialog.result_ongoing, dialog.result_completed
        if dialog.result_script != self.filename_script:
            self.filename_script, self._filename_script_chosen = dialog.result_script, True
        self._strip_markers_on_export = dialog.result_strip_markers
        self._set_export_format(dialog.result_format)
        self.export_split = dialog.result_split
        self._refresh_export_name()
        name = self._export_name()
        if self.export_split:
            name = i18n.T("資料夾「") + name + i18n.T("」，每章一個檔")
        self._show_status(i18n.T(f"匯出格式：{self.export_format}；") + i18n.T("匯出檔名：") + name
                          + i18n.T("；匯出時移除章節標記" if self._strip_markers_on_export else "；匯出時保留章節標記"),
                          translated=True)
