"""同一本書的舊檔（接續更新章節之後檔名換成「更新至第30章」，「更新至第20章」那個就留在旁邊）：從匯出後的提示列打開，
勾選的移到資源回收筒，放錯了還能還原。"""

import os
import time

from PySide6.QtCore import QFile, Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QGridLayout, QLabel, QPushButton, QWidget

from . import i18n
from .dialogs import place_near_top
from .theme import ICON, ICON_LG, S4, S8, S16
from .widgets import PanelScroll, WrapAnywhereLabel, dialog_frame, size_dialog

_WIDTH = 600


def move_to_trash(path: str) -> bool:
    """移到資源回收筒（不是永久刪除）；成功回傳 True。"""
    result = QFile.moveToTrash(path)
    return bool(result[0] if isinstance(result, tuple) else result)


def _facts(path: str) -> str:
    """修改日期、大小；讀不到（剛被移走）就不寫。"""
    try:
        info = os.stat(path)
    except OSError:
        return ""
    return f"{time.strftime('%Y-%m-%d', time.localtime(info.st_mtime))}，{info.st_size / (1024 * 1024):.1f} MB"


class OldFilesDialog(QDialog):
    """files：[(路徑, 附註, 要不要先勾)]。接受後 chosen() 是勾選的路徑。"""

    def __init__(self, files: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("同一本書的舊檔")
        root, footer = dialog_frame(self, margins=(0, 0, 0, 0), enter_submits=True)       # Enter＝預設的「保留」
        footer.setContentsMargins(S16, S8, S16, S8)
        scroll = PanelScroll()
        root.addWidget(scroll)
        rows = QGridLayout(scroll.content)
        rows.setContentsMargins(S16, S16, S16, S16)
        rows.setHorizontalSpacing(S8)
        rows.setVerticalSpacing(S4)
        rows.setColumnStretch(1, 1)
        self._boxes = []
        for index, (path, note, checked) in enumerate(files):
            box = QCheckBox()
            box.setFixedSize(ICON, ICON_LG)             # 沒有文字的勾選框右邊會多留一段
            box.setChecked(checked)
            box.setAccessibleName(os.path.basename(path))
            rows.addWidget(box, index * 3, 0, Qt.AlignmentFlag.AlignTop)
            name = _FileName(os.path.basename(path), box)
            name.setToolTip(path)
            rows.addWidget(name, index * 3, 1)
            facts = QLabel("　".join(part for part in (_facts(path), i18n.T(note)) if part))
            facts.setObjectName("fileLabel")
            i18n.skip(facts)
            rows.addWidget(facts, index * 3 + 1, 1)
            rows.setRowMinimumHeight(index * 3 + 2, S8 if index + 1 < len(files) else 0)
            self._boxes.append((box, path))
        rows.setRowStretch(len(files) * 3, 1)
        note = QLabel("可以從資源回收筒還原")
        note.setObjectName("fileLabel")
        footer.addWidget(note)
        footer.addStretch(1)
        self.trash_button = QPushButton("移到資源回收筒")
        self.trash_button.setObjectName("primary")
        self.trash_button.clicked.connect(self.accept)
        footer.addWidget(self.trash_button)
        self.default_button = QPushButton("保留")
        self.default_button.clicked.connect(self.reject)
        footer.addWidget(self.default_button)
        for box, _path in self._boxes:
            box.toggled.connect(self._update_button)
        self._update_button()
        self.default_button.setFocus()
        content = scroll.content
        for widget in content.findChildren(QWidget):
            widget.ensurePolished()
        size_dialog(self, _WIDTH, min(560, rows.totalHeightForWidth(_WIDTH - S16) + footer.sizeHint().height() + S8))

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            place_near_top(self)

    def chosen(self) -> list:
        return [path for box, path in self._boxes if box.isChecked()]

    def _update_button(self, *_args):
        count = len(self.chosen())
        self.trash_button.setEnabled(bool(count))
        i18n.set_text(self.trash_button, f"移 {count:,} 個到資源回收筒" if count else "移到資源回收筒")


class _FileName(WrapAnywhereLabel):
    """點檔名也是勾選。"""

    def __init__(self, text: str, box: QCheckBox):
        super().__init__(text)
        self._box = box
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._box.toggle()
