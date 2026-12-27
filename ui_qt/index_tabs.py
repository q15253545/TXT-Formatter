"""功能列：直書標籤（索引貼）貼在清單左緣，選到的跟清單連成一塊，左邊一條主色線。

一次開一張清單，再按一次收起；窄視窗清單和目錄共用一欄，最上面多一項「目錄」。
每一項可以帶筆數、進行中（轉圈）、完成（打勾），一起寫進輔助名稱。整條是一個 Tab 站，用方向鍵移動；
標籤有文字，不放滑鼠提示。"""

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from . import i18n, icons
from .theme import (
    BADGE, FOCUS, FS, FS_SM, LINE, R_IN, R_MD, S4, S8, S12, TAB, TAB_BAR, TAB_BAR_SM, TAB_H, TAB_H_LOW, TAB_H_PLAIN,
    TAB_H_PLAIN_LOW, TAB_ON, TAB_ON_SM, TAB_SM, UI_STRONG, active_tokens, blend,
)
from .widgets import qcolor

TOC = "toc"
_SPIN_MS, _SPIN_STEP = 60, 24          # 轉圈：每幾毫秒轉幾度
_MARK = 14                             # 打勾、轉圈的圖示
_MAX_SHOWN = 999


def paint_count(painter, base_font, middle: QPointF, count: int):
    """標籤上的筆數：淡主色圓角底，中心在 middle。說明視窗也用這個畫。"""
    tokens, font = active_tokens(), QFont(base_font)
    font.setPixelSize(FS_SM)
    painter.setFont(font)
    many = count > _MAX_SHOWN
    shown = f"{_MAX_SHOWN}+" if many else str(count)
    # 「999+」左右只留 1px：再寬會碰到左邊的主色線
    width = max(BADGE + FOCUS, painter.fontMetrics().horizontalAdvance(shown) + (2 * LINE if many else S8))
    pill = QRectF(middle.x() - width / 2, middle.y() - BADGE / 2, width, BADGE)
    painter.setPen(Qt.PenStyle.NoPen)
    badge = QColor(tokens.key)
    badge.setAlphaF(0.20)
    painter.setBrush(badge)
    painter.drawRoundedRect(pill, BADGE / 2, BADGE / 2)
    painter.setPen(qcolor(tokens.ink))
    painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, shown)


class IndexTab(QAbstractButton):
    def __init__(self, key: str, text: str, unit: str, bar: "IndexTabs"):
        super().__init__(bar)
        self.key = key
        self.unit = unit               # 筆數的單位（筆、處）；空字串＝這一項沒有筆數
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.count: int | None = None
        self.busy = self.done = False
        self.by_mouse = False

    def nextCheckState(self):
        pass                           # 開哪一張由主視窗決定，按下去自己不切換

    def _name(self) -> str:
        name = self.text()
        if self.busy:
            return name + i18n.T("，檢查中")
        if self.count:
            return name + i18n.T(f"，{self.count:,} {self.unit}待處理")
        return name + i18n.T("，完成") if self.done else name

    def refresh_name(self):
        self.setAccessibleName(self._name())

    # ------------------------------------------------------------------ 操作

    def mouseReleaseEvent(self, event):
        self.by_mouse = True
        super().mouseReleaseEvent(event)
        self.by_mouse = False

    def keyPressEvent(self, event):
        bar = self.parentWidget()
        steps = {Qt.Key.Key_Up: -1, Qt.Key.Key_Left: -1, Qt.Key.Key_Down: 1, Qt.Key.Key_Right: 1}
        if event.key() in steps:
            bar.step(self, steps[event.key()])
        elif event.key() in (Qt.Key.Key_Home, Qt.Key.Key_End):
            bar.step(None, 1 if event.key() == Qt.Key.Key_Home else -1)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------------ 畫

    def shape_rect(self) -> QRect:
        """標籤看得到的那一塊；沒選到的右邊讓出 1px 給整條的邊線。"""
        if self.isChecked():
            return self.rect()
        width = TAB_SM if self.parentWidget().narrow else TAB
        return QRect(self.width() - LINE - width, 0, width, self.height())

    focus_rect = shape_rect

    def hitButton(self, pos) -> bool:
        return self.shape_rect().contains(pos)

    def paintEvent(self, _event):
        tokens = active_tokens()
        low = self.parentWidget().low
        on, enabled = self.isChecked(), self.isEnabled()
        rect = QRectF(self.shape_rect())
        half = LINE / 2
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 左邊圓角、右邊開口：跟右邊那一欄連成一塊
        outline = QPainterPath()
        left, top, right, bottom = rect.left() + half, rect.top() + half, rect.right(), rect.bottom() - half
        outline.moveTo(right, top)
        outline.lineTo(left + R_MD, top)
        outline.quadTo(left, top, left, top + R_MD)
        outline.lineTo(left, bottom - R_MD)
        outline.quadTo(left, bottom, left + R_MD, bottom)
        outline.lineTo(right, bottom)
        if enabled:
            fill = tokens.sheet if on else tokens.tab
            if self.isDown():
                fill = blend(tokens.ink, fill, 0.16)
            elif self.underMouse():
                fill = blend(tokens.ink, fill, 0.06 if on else 0.09)
            closed = QPainterPath(outline)
            closed.closeSubpath()
            painter.fillPath(closed, QColor(fill))
        painter.setPen(QPen(QColor(tokens.edge if enabled else tokens.line), LINE))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outline)
        if on:
            inset = S8 if low else S12
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens.key))
            bar = QRectF(rect.left() + S4, rect.top() + inset, FOCUS + LINE, rect.height() - 2 * inset)
            painter.drawRoundedRect(bar, bar.width() / 2, bar.width() / 2)

        # 名稱：一個字一行，整組置中；有筆數的下面固定留一格給筆數（還沒有筆數時也留著，位置不會跳）
        center = self.width() - LINE - (TAB_SM if self.parentWidget().narrow else TAB) / 2 + half
        text = self.text()
        line = FS if low else BADGE
        if self.unit:
            zone = QRectF(center - FS, rect.top() + (S4 if low else S12), 2 * FS, line * 3)
        else:
            zone = QRectF(center - FS, rect.top(), 2 * FS, rect.height())
        font = QFont(self.font())
        font.setPixelSize(FS)
        font.setWeight(QFont.Weight(UI_STRONG) if on else QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(tokens.ink if enabled else tokens.faint))
        y = zone.center().y() - line * len(text) / 2
        for index, char in enumerate(text):
            painter.drawText(QRectF(zone.left(), y + index * line, zone.width(), line), Qt.AlignmentFlag.AlignCenter, char)
        if self.unit and enabled:
            self._paint_state(painter, tokens, center, rect.bottom() - (S4 if low else S8) - BADGE)
        painter.end()

    def _paint_state(self, painter, tokens, center: float, top: float):
        middle = QPointF(center, top + BADGE / 2)
        if self.busy or (self.done and not self.count):
            icon = icons.make_icon("loader-circle" if self.busy else "check", tokens.sub if self.busy else tokens.ok, _MARK)
            painter.save()
            painter.translate(middle)
            if self.busy:
                painter.rotate(self.parentWidget().angle)
            icon.paint(painter, QRect(-_MARK // 2, -_MARK // 2, _MARK, _MARK))
            painter.restore()
        elif self.count:
            paint_count(painter, self.font(), middle, self.count)


class IndexTabs(QWidget):
    """groups：[（這一組的名稱, [（代號, 名稱, 筆數的單位）]）]。按了哪一項由 chosen 送出，打開哪一張由主視窗決定
    （set_active）。筆數：set_state(代號, count=…)、busy=True（檢查中）、done=True（處理完，打勾），都不給＝什麼都不顯示。"""

    chosen = Signal(str, bool)         # 代號、是不是用滑鼠按的（用滑鼠打開時焦點進清單）

    def __init__(self, groups, parent=None):
        super().__init__(parent)
        self.narrow = self.low = False
        self.angle = 0
        self.buttons: dict[str, IndexTab] = {}
        self._groups = []
        first = groups[0]
        for name, items in ((first[0], [(TOC, "目錄", "")] + list(first[1])), *groups[1:]):
            tabs = []
            for key, text, unit in items:
                tab = IndexTab(key, text, unit, self)
                tab.setAccessibleDescription(name)
                tab.clicked.connect(lambda _checked=False, tab=tab: self.chosen.emit(tab.key, tab.by_mouse))
                tab.refresh_name()
                self.buttons[key] = tab
                tabs.append(tab)
            self._groups.append(tabs)
        self.buttons[TOC].hide()
        self._spinner = QTimer(self)
        self._spinner.setInterval(_SPIN_MS)
        self._spinner.timeout.connect(self._spin)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
        self.setAccessibleName("功能")
        self._arrange()
        self._set_stop(self._shown()[0])

    # ------------------------------------------------------------------ 狀態

    def set_active(self, key: str | None):
        for name, tab in self.buttons.items():
            tab.setChecked(name == key)
        if key is not None:
            self._set_stop(self.buttons[key])
        self._arrange()

    def set_narrow(self, narrow: bool, with_toc: bool):
        """窄視窗：整條窄一點；with_toc＝最上面多一項「目錄」（沒開檔時沒有）。"""
        toc = self.buttons[TOC]
        if narrow == self.narrow and with_toc != toc.isHidden():
            return
        self.narrow = narrow
        toc.setVisible(with_toc)
        if self._stop.isHidden():
            self._set_stop(self._shown()[0])
        self._arrange()

    def set_low(self, low: bool):
        if low != self.low:
            self.low = low
            self._arrange()

    def set_state(self, key: str, *, count: int | None = None, busy: bool = False, done: bool = False):
        tab = self.buttons[key]
        if (tab.count, tab.busy, tab.done) == (count, busy, done):
            return
        tab.count, tab.busy, tab.done = count, busy, done
        tab.refresh_name()
        tab.update()
        spinning = any(tab.busy for tab in self.buttons.values())
        if spinning != self._spinner.isActive():
            self._spinner.start() if spinning else self._spinner.stop()

    def _spin(self):
        self.angle = (self.angle + _SPIN_STEP) % 360
        for tab in self.buttons.values():
            if tab.busy:
                tab.update()

    # ------------------------------------------------------------------ 鍵盤：整條一個 Tab 站

    def _shown(self) -> list:
        return [tab for tabs in self._groups for tab in tabs if not tab.isHidden()]

    def _set_stop(self, stop: IndexTab):
        self._stop = stop
        for tab in self.buttons.values():
            tab.setFocusPolicy(Qt.FocusPolicy.TabFocus if tab is stop else Qt.FocusPolicy.NoFocus)

    def stop(self) -> IndexTab:
        """按 Tab、F6 進到功能列時停在哪一項。"""
        return self._stop

    def step(self, tab: IndexTab | None, direction: int):
        """方向鍵：tab 的下一項、上一項，到底就停住；tab 是 None 時跳到最前面、最後面。"""
        tabs = self._shown()
        index = tabs.index(tab) + direction if tab is not None else (0 if direction > 0 else len(tabs) - 1)
        target = tabs[max(0, min(len(tabs) - 1, index))]
        self._set_stop(target)
        target.setFocus(Qt.FocusReason.TabFocusReason)

    # ------------------------------------------------------------------ 排版

    def _measure(self, low: bool) -> list:
        """每一項：（標籤, 上緣, 高）。"""
        tall, plain = (TAB_H_LOW, TAB_H_PLAIN_LOW) if low else (TAB_H, TAB_H_PLAIN)
        y, placed = (S4 if low else S12), []
        for tabs in self._groups:
            for tab in tabs:
                if tab.isHidden():
                    continue
                height = tall if tab.unit else plain
                placed.append((tab, y, height))
                y += height + (R_IN if low else S4)
            y += S4 if low else S12 + S4
        return placed

    def wanted_height(self) -> int:
        """不壓縮時需要多高：放不下就要用矮的那一種（set_low）。"""
        _tab, y, height = self._measure(False)[-1]
        return y + height

    def _arrange(self):
        width = TAB_BAR_SM if self.narrow else TAB_BAR
        self.setFixedWidth(width)
        box = TAB_ON_SM if self.narrow else TAB_ON
        for tab, y, height in self._measure(self.low):
            tab.setGeometry(width - box, y, box, height)
        self.update()

    def refresh_theme(self):
        self.update()

    def refresh_language(self):
        for tab in self.buttons.values():
            tab.refresh_name()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.update()

    def paintEvent(self, _event):
        # 沒開檔時標籤都停用、外框是淡的，旁邊這條線跟著淡
        tokens = active_tokens()
        color = tokens.edge if any(tab.isEnabled() for tab in self.buttons.values()) else tokens.line
        painter = QPainter(self)
        painter.fillRect(self.width() - LINE, 0, LINE, self.height(), QColor(color))
        painter.end()
