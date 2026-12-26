"""匯出設定（匯出按鈕旁邊的箭頭、匯出檔名旁的「格式…」）：匯出格式與方式、章節標記、舊檔、兩種檔名的格式、檔名繁簡。"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.filename_meta import (
    DEFAULT_COMPLETED_TEMPLATE, DEFAULT_ONGOING_TEMPLATE, FILENAME_VARIABLES, build_smart_filename,
)
from core.script_convert import SCRIPT_CHOICES, convert_script

from . import i18n
from .template_edit import TemplateEdit
from .theme import CTL_SM, S4, S8, S12, S16, SETTING_W
from .widgets import ConditionNote, IconTextButton, ToggleSwitch, WrapAnywhereLabel, flow_container
from .window_frame import FitScroll, WindowSize, add_button, dialog_frame, natural_height, setting_row

EXPORT_FORMATS = ("TXT", "EPUB")
EXPORT_MODES = ("整本一個檔", "每章一個檔")


class NameFormat(QWidget):
    """一種檔名：名稱、「本書適用」、照現在的書組出來的檔名；按「編輯」展開格式和可以插入的標籤。"""

    edited = Signal()
    toggled = Signal(bool)
    height_changed = Signal()

    def __init__(self, name: str, template: str, default: str, in_use: bool):
        super().__init__()
        self._default = default
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S8)
        head = QHBoxLayout()
        head.setSpacing(S8)
        head.addWidget(QLabel(f"{name}的檔名"))
        if in_use:
            badge = QLabel("本書適用")
            badge.setObjectName("badge")
            head.addWidget(badge)
        head.addStretch(1)
        self.edit_button = IconTextButton("chevron-down", "編輯", checkable=True)
        self.edit_button.setObjectName("barToggle")
        self.edit_button.setAccessibleName(f"編輯{name}的檔名")
        self.edit_button.toggled.connect(self._on_toggled)
        head.addWidget(self.edit_button)
        layout.addLayout(head)

        self._editor = QWidget()
        inner = QVBoxLayout(self._editor)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(S8)
        self.input = TemplateEdit(template or default, f"{name}的檔名格式")
        i18n.skip(self.input)
        self.input.edited.connect(self.edited.emit)
        self.input.height_changed.connect(self.height_changed.emit)
        inner.addWidget(self.input)
        chips, flow = flow_container(h_spacing=S4, v_spacing=S4)
        self.chips = {}
        for key, label in FILENAME_VARIABLES:
            self.chips[key] = self._chip(flow, label, lambda key=key: self.input.insert(key))
        self.chips["optional"] = self._chip(flow, "可省略的段落", self.input.insert_optional)
        inner.addWidget(chips)
        hint = QLabel("虛線段落：沒有內容時省略")
        hint.setObjectName("fileLabel")
        inner.addWidget(hint)
        layout.addWidget(self._editor)
        self._editor.hide()
        self.preview = WrapAnywhereLabel(quiet=True)
        self.preview.setObjectName("fileLabel")
        layout.addWidget(self.preview)

    @staticmethod
    def _chip(flow, label: str, insert) -> QPushButton:
        chip = QPushButton(f"＋ {label}")
        chip.setObjectName("tagChip")
        chip.clicked.connect(lambda _checked=False: insert())
        flow.addWidget(chip)
        return chip

    def _on_toggled(self, shown: bool):
        self.edit_button.set_icon_name("chevron-up" if shown else "chevron-down")
        self._editor.setVisible(shown)
        self.toggled.emit(shown)

    def is_open(self) -> bool:
        return self.edit_button.isChecked()

    def set_open(self, shown: bool):
        self.edit_button.setChecked(shown)

    def template(self) -> str:
        """清空就用預設格式。"""
        return self.input.template().strip() or self._default

    def reset(self):
        self.input.set_template(self._default)


class FilenameDialog(QDialog):
    """接受後結果在 result_ongoing、result_completed、result_script、result_strip_markers、result_ask_old_files、
    result_format、result_split。edit_name：一打開就展開這本書用的那一種檔名（從「格式…」打開時）。"""

    def __init__(self, ongoing: str, completed: str, script: str, fields: dict, status: str, parent=None,
                 strip_markers: bool = True, ask_old_files: bool = True, export_format: str = "TXT",
                 split_chapters: bool = False, edit_name: bool = False):
        super().__init__(parent)
        self.setWindowTitle("匯出設定")
        self._fields = fields
        self.result_ongoing = self.result_completed = self.result_script = self.result_strip_markers = None
        self.result_ask_old_files = self.result_format = self.result_split = None

        root, footer = dialog_frame(self, margins=(0, 0, 0, 0), enter_submits=True)
        self._scroll = FitScroll()
        root.addWidget(self._scroll)
        body = QVBoxLayout(self._scroll.content)
        body.setContentsMargins(S16, S12, S4, S16)
        body.setSpacing(S8)
        self.format_combo = self._combo(EXPORT_FORMATS, export_format)
        setting_row(body, "匯出格式", self.format_combo)
        # 每章一個檔：放進一個資料夾（core/file_split.py），只有 TXT 能選
        self.mode_combo = self._combo(EXPORT_MODES, EXPORT_MODES[1 if split_chapters else 0])
        setting_row(body, "匯出方式", self.mode_combo)
        self.mode_note = ConditionNote("EPUB 一律整本一個檔，章節做成書裡的目錄")
        body.addWidget(self.mode_note)
        self.strip_markers_toggle = ToggleSwitch("匯出時移除章節標記")
        self.strip_markers_toggle.setChecked(strip_markers)
        # 接續更新章節之後檔名會換（更新至第20章 → 第30章），舊檔留在旁邊：匯出後的提示列多一顆檢視
        self.ask_old_files_toggle = ToggleSwitch("匯出後檢查同一本書的舊檔")
        self.ask_old_files_toggle.setChecked(ask_old_files)
        for toggle in (self.strip_markers_toggle, self.ask_old_files_toggle):
            toggle.setFixedHeight(CTL_SM)
            body.addWidget(toggle)
        body.addSpacing(S12)
        heading = QLabel("檔名")
        heading.setObjectName("smallTitle")
        body.addWidget(heading)
        done = status == "已完結"
        self.ongoing = NameFormat("未完結", ongoing, DEFAULT_ONGOING_TEMPLATE, not done)
        self.completed = NameFormat("已完結", completed, DEFAULT_COMPLETED_TEMPLATE, done)
        for name, other in ((self.ongoing, self.completed), (self.completed, self.ongoing)):
            name.toggled.connect(lambda shown, name=name, other=other: self._on_name_opened(name, other, shown))
            name.edited.connect(self._update_previews)
            name.height_changed.connect(self._fit)
            body.addWidget(name)
        self.script_combo = self._combo(SCRIPT_CHOICES, script)
        setting_row(body, "檔名繁簡", self.script_combo)

        add_button(footer, "還原匯出設定", self._reset)
        footer.addStretch(1)
        add_button(footer, "確定", self._accept, "primary")
        add_button(footer, "取消", self.reject)

        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        self.mode_combo.currentIndexChanged.connect(self._update_previews)
        self.script_combo.currentIndexChanged.connect(self._update_previews)
        self._on_format_changed()
        if edit_name:
            (self.completed if done else self.ongoing).set_open(True)
        else:
            self.format_combo.setFocus()
        self._size = WindowSize(self, "export", 640, natural_height(self, self._scroll))

    @staticmethod
    def _combo(choices, value: str) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName("settingCombo")
        combo.addItems(choices)
        combo.setFixedWidth(SETTING_W)
        i18n.set_combo_value(combo, value)
        return combo

    def _fit(self):
        if self.isVisible():
            self._size.refit()

    # ------------------------------------------------------------------ 檔名

    def _on_name_opened(self, name: NameFormat, other: NameFormat, shown: bool):
        """一次展開一種。"""
        if shown:
            other.set_open(False)
            name.input.setFocus()
        self._fit()

    def _preview(self, template: str) -> str:
        """跟實際匯出的一樣；每章一個檔的是資料夾名稱，沒有副檔名。"""
        name = build_smart_filename(self._fields, template).removesuffix(".txt")
        name += ".epub" if self.format_combo.currentText() == "EPUB" else "" if self.mode_combo.currentIndex() else ".txt"
        return convert_script(name, i18n.combo_value(self.script_combo))

    def _update_previews(self, *_args):
        for name in (self.ongoing, self.completed):
            name.preview.setText(self._preview(name.template()))

    def _on_format_changed(self, *_args):
        epub = self.format_combo.currentText() == "EPUB"
        if epub:
            self.mode_combo.setCurrentIndex(0)
        self.mode_combo.setEnabled(not epub)
        self.mode_note.setVisible(epub)
        self._update_previews()
        self._fit()

    # ------------------------------------------------------------------ 還原、確定

    def _reset(self):
        for name in (self.ongoing, self.completed):
            name.reset()
        self.strip_markers_toggle.setChecked(True)
        self.ask_old_files_toggle.setChecked(True)
        self.format_combo.setCurrentText(EXPORT_FORMATS[0])
        self.mode_combo.setCurrentIndex(0)
        self._update_previews()

    def _accept(self):
        self.result_ongoing, self.result_completed = self.ongoing.template(), self.completed.template()
        self.result_script = i18n.combo_value(self.script_combo)
        self.result_strip_markers = self.strip_markers_toggle.isChecked()
        self.result_ask_old_files = self.ask_old_files_toggle.isChecked()
        self.result_format = self.format_combo.currentText()
        self.result_split = self.mode_combo.currentIndex() == 1 and self.result_format == "TXT"
        self.accept()
