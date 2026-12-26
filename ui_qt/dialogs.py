"""詢問與錯誤：要使用者先決定才能繼續的小視窗，整個程式只有 ask() 這一種樣子（DESIGN.md 第 8 節）。

標題＝正在做的事、粗體＝發生什麼、下一行＝哪個檔案、內文＝後果或做法、按鈕寫動作。會丟掉修改、覆蓋檔案的按鈕給 RISK：
提醒色的字，不會是預設按鈕，焦點也不會放在上面。退不回來的（safe=True）預設按鈕是取消。

run() 開任何模式視窗：底下的視窗蓋一層暗色。只是告知、不用決定的事不要開視窗，用本文上方的提示列（notices.py）。"""

import os

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from core.file_io import can_retry, describe_file_error

from . import i18n
from .theme import BAR, S8, S12, S16, active_tokens, rgba
from .widgets import WrapAnywhereLabel, dialog_frame, fit_combo, fit_window_to_screen, qcolor
from .window_common import encoding_label

ASK_WIDTH = 460
RISK = "risk"


# ---------------------------------------------------------------- 開模式視窗、底下變暗

class _Veil(QWidget):
    """模式視窗開著時蓋在底下那個視窗上的暗色。連續開好幾個視窗時一直蓋著，不會閃。"""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)     # 擋操作的是模式視窗，不是它
        self._users = 0
        window.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and self._users:
            self.setGeometry(watched.rect())
        return False

    def cover(self):
        self._users += 1
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()

    def uncover(self):
        self._users -= 1
        QTimer.singleShot(0, self, self._settle)

    def _settle(self):
        if not self._users:
            self.hide()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), qcolor(rgba(active_tokens().veil, 0.38)))
        painter.end()


class veiled:
    """with veiled(視窗)：這段期間它蓋著暗色。"""

    def __init__(self, widget):
        window = widget.window() if widget is not None else None
        self._veil = None
        if window is not None and window.isVisible():
            self._veil = getattr(window, "_veil", None)
            if self._veil is None:
                self._veil = window._veil = _Veil(window)

    def __enter__(self):
        if self._veil is not None:
            self._veil.cover()

    def __exit__(self, *_error):
        if self._veil is not None:
            self._veil.uncover()


def run(dialog: QDialog) -> int:
    """開模式視窗（取代 dialog.exec()）：底下的視窗變暗，關掉就恢復。"""
    with veiled(dialog.parentWidget()):
        return dialog.exec()


def place_near_top(dialog: QDialog):
    """放在底下那個視窗的上緣中間：下面的本文、清單還看得到。"""
    parent = dialog.parentWidget()
    if parent is None:
        return
    window = parent.window()
    corner = window.mapToGlobal(window.rect().topLeft())
    dialog.move(corner.x() + (window.width() - dialog.width()) // 2, corner.y() + BAR)
    fit_window_to_screen(dialog)


# ---------------------------------------------------------------- 詢問

class AskDialog(QDialog):
    """用 ask() 開。choice 是按了哪一顆的代號；取消、Esc、✕ 是 None。"""

    def __init__(self, parent, title: str, headline: str, text: str = "", *, file: str = "", buttons=(),
                 cancel: str = "取消", safe: bool = False, side: tuple | None = None, details: str = "", problem: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.choice = None
        self.first_focus = None                    # 一打開焦點放哪裡；沒給就是預設按鈕
        self.content, footer = dialog_frame(self, margins=(S16, S12, S16, S16), enter_submits=True)
        self.content.setSpacing(S8)
        head = QLabel(headline)
        head.setObjectName("askHeadline")
        head.setWordWrap(True)
        self.content.addWidget(head)
        if file:
            name = WrapAnywhereLabel(file if "\n" in file else os.path.basename(file) or file)
            name.setToolTip("" if name.text() == file else file)
            self.content.addWidget(name)
        self.message = QLabel(text)
        self.message.setObjectName("askText")
        self.message.setProperty("quiet", bool(file))
        self.message.setProperty("problem", problem)
        self.message.setWordWrap(True)
        self.message.setVisible(bool(text))
        self.content.addWidget(self.message)
        if details:
            self._add_details(details)

        if side is not None:
            self._add_button(footer, *side)
        footer.addStretch(1)
        for index, (key, label, *role) in enumerate(buttons):
            self._add_button(footer, key, label, role[0] if role else "primary" if not index else "")
        cancel_button = self._add_button(footer, None, cancel, "" if buttons else "primary")
        # 退不回來的、只有一顆的：Enter 就是取消（關閉）
        self.default_button = cancel_button if safe or not buttons else self.findChild(QPushButton, "primary")

    def _add_button(self, footer, key, label: str, role: str = "") -> QPushButton:
        button = QPushButton(label)
        if role:
            button.setObjectName(role)
        button.clicked.connect(self.reject if key is None else lambda: self._choose(key))
        footer.addWidget(button)
        return button

    def _choose(self, key: str):
        self.choice = key
        self.accept()

    def _add_details(self, details: str):
        row = QHBoxLayout()
        button = QPushButton("顯示詳細資料")
        button.setProperty("ctl", "sm")
        row.addWidget(button)
        row.addStretch(1)
        self.content.addLayout(row)
        box = QLabel(details)
        box.setObjectName("askDetails")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setWordWrap(True)
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        i18n.skip(box)
        box.hide()
        self.content.addWidget(box)

        def reveal():
            button.hide()
            box.show()
            self.default_button.setFocus()
            self.fit()
        button.clicked.connect(reveal)

    def fit(self):
        """寬度固定，高度剛好放得下（內文會換行，要照寬度算）。"""
        for widget in self.findChildren(QWidget):
            widget.ensurePolished()
        self.layout().activate()
        self.setFixedSize(ASK_WIDTH, self.layout().totalHeightForWidth(ASK_WIDTH))

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.fit()
            place_near_top(self)
            (self.first_focus or self.default_button).setFocus()


def ask(parent, title: str, headline: str, text: str = "", **options) -> str | None:
    """buttons：[(代號, 文字)] 或 [(代號, 文字, RISK)]，第一顆是主要動作；回傳按了哪一顆的代號，取消、Esc、✕ 是 None。
    file：檔名（路徑只寫檔名）、章名這類書的內容，不轉繁簡。side：按鈕列最左邊的次要動作。
    safe：退不回來，預設按鈕是取消。details：收在「顯示詳細資料」裡。problem：內文用提醒色（剛才輸入的不對）。"""
    dialog = AskDialog(parent, title, headline, text, **options)
    run(dialog)
    dialog.deleteLater()
    return dialog.choice


def confirm(parent, title: str, headline: str, text: str = "", *, yes: str, file: str = "", risk: bool = False) -> bool:
    """只有一個動作的詢問。risk：會丟掉東西、退不回來。"""
    return ask(parent, title, headline, text, file=file, safe=risk,
               buttons=[("yes", yes, RISK) if risk else ("yes", yes)]) == "yes"


def tell(parent, title: str, headline: str, text: str = "", **options):
    """只能知道、沒有下一步的錯誤：只有「關閉」。"""
    ask(parent, title, headline, text, cancel="關閉", **options)


# ---------------------------------------------------------------- 讀檔、存檔

RETRY, ELSEWHERE, SHOW_LINE = "retry", "elsewhere", "line"
OTHER_FILE = "other"
LOSSY, SKIP, STOP = "lossy", "skip", "stop"


def read_failed(parent, title: str, path: str, error: Exception, *, other: bool = True) -> str | None:
    """讀不到檔。回傳 RETRY、OTHER_FILE 或 None。other：這裡可不可以換一個檔案。"""
    buttons = []
    if other and not can_retry(error):
        buttons.append((OTHER_FILE, "選擇其他檔案…"))
    if isinstance(error, OSError):
        buttons.append((RETRY, "再試一次"))
    text = describe_file_error(error) if isinstance(error, OSError) else str(error)
    return ask(parent, title, "無法開啟檔案", text, file=path, buttons=buttons, cancel="關閉")


def write_failed(parent, path: str, error: Exception, *, whole: bool = True) -> str | None:
    """匯出失敗。回傳 RETRY、ELSEWHERE、SHOW_LINE（那個字在哪一行）或 None。whole=False：path 是資料夾，裡面好幾個檔。"""
    if isinstance(error, UnicodeError):
        buttons = [(SHOW_LINE, "到那一行")] if isinstance(error, UnicodeEncodeError) and whole else []
        return ask(parent, "匯出", "無法匯出", describe_file_error(error, writing=True), file=path, buttons=buttons)
    kept = getattr(error, "kept", "")
    text = describe_file_error(error, writing=True) + (
        i18n.T("部分原本的檔案沒有換回來，留在：") + kept if kept else "原本的檔案沒有更動。")
    buttons = [(RETRY, "再試一次")] if can_retry(error) else []
    return ask(parent, "匯出", "無法匯出", text, file=path, buttons=buttons + [(ELSEWHERE, "另選位置…")])


def decode_failure(parent, filename: str, encoding: str, choices: list, remember: dict | None = None, *,
                   title: str = "開啟檔案", count: int | None = None):
    """有字解不開、已經開著別的檔案（沒開檔時用整頁的編碼不符，見 pages.py）。回傳（"retry", 編碼名稱）、（LOSSY, None）
    或（None, None）＝不開。
    remember：合併好幾個檔時給一個 dict，多一個「其餘檔案比照處理」，勾了就把選擇記在裡面（"action"、"label"），
    呼叫端之後的檔案直接照做；取消變成「略過這個檔」（SKIP），另外可以整個取消合併（STOP）。"""
    merging = remember is not None
    name = encoding_label(encoding)
    dialog = AskDialog(parent, title, "編碼不符", decode_problem(name, count), file=filename,
                       buttons=[(RETRY, "重新讀取"), (LOSSY, f"仍以 {name} 開啟")],
                       cancel="略過這個檔" if merging else "取消", side=(STOP, "取消合併") if merging else None)
    row = QHBoxLayout()
    row.setSpacing(S12)
    row.addWidget(QLabel("讀取編碼"))
    combo = QComboBox()
    combo.setAccessibleName("讀取編碼")
    combo.addItems(choices)
    fit_combo(combo)
    row.addWidget(combo)
    row.addStretch(1)
    dialog.content.addLayout(row)
    dialog.first_focus = combo
    rest = None
    if merging:
        rest = QCheckBox("其餘檔案比照處理")
        dialog.content.addWidget(rest)
    run(dialog)
    action = dialog.choice or (SKIP if merging else None)
    label = combo.currentText() if action == RETRY else None
    if rest is not None and rest.isChecked() and action != STOP:
        remember.update(action=action, label=label)
    dialog.deleteLater()
    return action, label


def decode_problem(encoding_name: str, count: int | None) -> str:
    return (f"有 {count:,} 個字" if count else "有些字") + f"無法以 {encoding_name} 讀取。直接開啟會顯示為 �，匯出後無法復原。"


def ask_password(parent, filename: str, wrong: bool = False, *, title: str = "開啟檔案"):
    """開加了密碼的檔：回傳輸入的密碼，取消回傳 None。wrong：上一次輸入的不對。密碼只拿來開這一次，不存起來。"""
    dialog = AskDialog(parent, title, "需要密碼", "密碼不對，請再試一次。" if wrong else "輸入開啟檔案的密碼。",
                       file=filename, buttons=[("open", "開啟")], problem=wrong)
    field = QLineEdit()
    field.setEchoMode(QLineEdit.EchoMode.Password)
    field.setAccessibleName("密碼")
    dialog.content.addWidget(field)
    dialog.first_focus = field
    run(dialog)
    dialog.deleteLater()
    return field.text() if dialog.choice else None


def crashed(parent, summary: str) -> bool:
    """程式錯誤；回傳要不要打開記錄檔資料夾。"""
    return ask(parent, "程式錯誤", "剛才的操作沒有完成", "請再試一次。持續發生時，記錄檔裡有詳細內容。", details=summary,
               side=("log", "開啟記錄檔資料夾"), cancel="關閉") == "log"
