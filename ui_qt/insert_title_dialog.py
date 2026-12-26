"""新增章節：在游標的位置插入一行標題，編號照前後章推算、寫法（阿拉伯、中文數字）跟旁邊的章一致。預覽插進去之後前後是什麼。"""

from PySide6.QtWidgets import QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout

from core.insert_suggestions import INSERTABLE_KINDS, NUMERIC_KINDS, build_inserted_title

from . import i18n
from .theme import S4, S8, S12, S16
from .widgets import ElidedLabel, restyle
from .window_frame import WindowSize, add_button, dialog_frame

_KIND_W, _NUMBER_W = 104, 72
_CUSTOM = "自訂標題"


class InsertTitleDialog(QDialog):
    """suggestions、default_kind：core.insert_suggestions.get_insert_suggestions 的結果；before、after：插入的位置前後各是哪一行；
    taken：同一卷已經有的號碼（種類 → 號碼）。接受後結果放在 self.result_text。"""

    def __init__(self, suggestions: dict, default_kind: str, parent=None, before: str = "", after: str = "", taken=None):
        super().__init__(parent)
        self.setWindowTitle("新增章節")
        self._suggestions, self._taken = suggestions, taken or {}
        self.result_text = ""
        root, footer = dialog_frame(self, enter_submits=True)
        root.setSpacing(S12)

        fields = QGridLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setHorizontalSpacing(S16)
        fields.setVerticalSpacing(S4)
        self.kind_combo = QComboBox()
        self.kind_combo.addItems(INSERTABLE_KINDS)
        if default_kind in INSERTABLE_KINDS:
            i18n.set_combo_value(self.kind_combo, default_kind)
        self.kind_combo.setFixedWidth(_KIND_W)
        self.number_input = QLineEdit()
        self.number_input.setFixedWidth(_NUMBER_W)
        self.title_input = QLineEdit()
        self._labels = {}
        for column, (name, field) in enumerate((("種類", self.kind_combo), ("編號", self.number_input), ("名稱", self.title_input))):
            label = QLabel(name)
            label.setObjectName("fileLabel")
            label.setBuddy(field)
            field.setAccessibleName(name)
            self._labels[field] = label
            fields.addWidget(label, 0, column)
            fields.addWidget(field, 1, column)
        fields.setColumnStretch(2, 1)
        root.addLayout(fields)

        # 前一行、要插入的標題、後一行
        box = QFrame()
        box.setObjectName("previewBox")
        lines = QVBoxLayout(box)
        lines.setContentsMargins(S12, S8, S12, S8)
        lines.setSpacing(S4)
        self.before_label, self.after_label = (
            ElidedLabel(text.strip() or i18n.T(edge)) for text, edge in ((before, "（本文開頭）"), (after, "（本文結尾）")))
        self.preview_label, self.note_label = QLabel(), QLabel()
        self.note_label.setObjectName("fileLabel")
        middle = QHBoxLayout()
        middle.setSpacing(S8)
        middle.addWidget(self.preview_label)
        middle.addWidget(self.note_label)
        middle.addStretch(1)
        for label in (self.before_label, self.preview_label, self.after_label):
            label.setObjectName("previewLine")
            i18n.skip(label)                    # 書的內容
        lines.addWidget(self.before_label)
        lines.addLayout(middle)
        lines.addWidget(self.after_label)
        root.addWidget(box)
        root.addStretch(1)

        footer.addStretch(1)
        self.insert_button = add_button(footer, "插入", self._insert, "primary")
        add_button(footer, "取消", self.reject)

        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        self.number_input.textChanged.connect(self._update_preview)
        self.title_input.textChanged.connect(self._update_preview)
        self._on_kind_changed()
        self._size = WindowSize(self, "insert", 500, lambda width: self.layout().totalSizeHint().height())
        self.title_input.setFocus()

    def _current_data(self):
        kind = i18n.combo_value(self.kind_combo)
        return kind, self._suggestions.get(kind, {"number": 1, "reference": f"第一{kind}"})

    def _on_kind_changed(self, *_args):
        """選了種類（和剛打開時）才帶入建議的編號：使用者自己改過的編號，之後改名稱時不能被蓋掉。"""
        kind, data = self._current_data()
        numbered = kind in NUMERIC_KINDS
        for widget in (self.number_input, self._labels[self.number_input]):
            widget.setVisible(numbered)
        i18n.set_placeholder(self.title_input, "輸入標題" if kind == _CUSTOM else "選填")
        if numbered:
            self.number_input.blockSignals(True)
            self.number_input.setText(str(data["number"]))
            self.number_input.blockSignals(False)
        self._update_preview()

    def _title(self) -> str:
        """照現在填的內容組出來的標題；填得不對丟 ValueError（訊息是要怎麼改）。"""
        kind, data = self._current_data()
        return build_inserted_title(kind, self.number_input.text(), self.title_input.text(), data.get("reference", ""))

    def _update_preview(self, *_args):
        problem = note = ""
        try:
            preview = self._title().removesuffix("[::]")
            kind = i18n.combo_value(self.kind_combo)
            if kind in NUMERIC_KINDS and int(self.number_input.text()) in self._taken.get(kind, ()):
                note = f"已經有第 {int(self.number_input.text()):,} {kind}"
        except ValueError as error:
            problem = str(error).removesuffix("。")
            preview = i18n.T(problem)
        self.insert_button.setEnabled(not problem)
        self.preview_label.setText(preview)
        restyle(self.preview_label, problem=bool(problem), added=not problem)
        i18n.set_text(self.note_label, note)

    def _insert(self):
        self.result_text = self._title()
        self.accept()
