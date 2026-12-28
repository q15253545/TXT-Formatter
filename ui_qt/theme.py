"""色彩、尺寸、字型 token 與樣式表（規則見專案根目錄的 DESIGN.md）。

六套主題各是一份 Tokens，名稱照角色取：桌面、校對單、稿紙、墨、紅筆、主色、藍筆…。
淡底、停用字這類「墨色疊透明度」由 Tokens 的屬性算出來，換主題只換一份色票。
元件與樣式表的顏色、字級、圓角、間距、高度一律讀這裡，不寫死數字（tests/ui/test_r119.py 會擋）。
"""

from dataclasses import dataclass

# ---------------------------------------------------------------- 尺寸（px，介面縮放由 Qt 處理）
CTL, CTL_SM, CTL_XS = 32, 28, 24                  # 控制項高：一般、欄位標題列與底列裡的、清單列裡的
ICON, ICON_LG = 16, 20
R_IN, R_SM, R_MD, R_LG = 3, 4, 6, 8     # 圓角；R_IN 只給控制項裡面的小方塊（勾選框、切換浮起的一格）
S4, S8, S12, S16, S24 = 4, 8, 12, 16, 24          # 間距
LH = 20                                           # 列裡一行字的高（14px 的字）
ROW, ROW_2 = 32, S4 + LH + S4 + LH + S4           # 清單、目錄、表格的列高：單行、兩行（上、中、下各留 4，第二行放得下 CTL_XS 的按鈕）
BAR = 48                                          # 標題列、底列
LINE, FOCUS = 1, 2                                # 框線、焦點框
FS_SM, FS, FS_LG = 12, 14, 18                     # 介面字級
SCROLL_W, SCROLL_MIN = 12, 32                     # 捲軸寬（滑塊左右各讓 3px）、滑塊最短
SWITCH_W, SWITCH_H = 36, 20                       # 開關
SETTING_W = 148                                   # 排版設定的下拉
DOT = 6                                           # 改過的項目前面的點
STRIKE = 1.5                                      # 本文上刪除線的粗細
TAG_H, TAG_LINE = 20, 27                          # 檔名格式裡的標籤：標籤高、一行多高
PREVIEW_LINE = 23                                 # 視窗裡預覽文字的行高
PREVIEW_MIN = 90                                  # 前後文至少多高：三行字加上下留白
WS_DOT, WS_BOX, WS_ARROW = 1.4, 1.5, 3.5 # 內文空格的記號：半形圓點的半徑、全形方框的圓角、Tab 箭頭的翼
WS_LEAST, WS_EDGE = 3, 3                    # 空白窄於多少就不畫、箭頭離兩端多遠
WS_RISE = 0.36                                 # 記號離基線多高（字身的幾倍）：對齊小寫字母的中間
OFF_OPACITY = 0.5                                 # 停用的開關多淡
CELL_INSET = 3                                    # Qt 在表格每一格的內容前面固定多留的距離，標題要跟著加才對得齊

# ---------------------------------------------------------------- 版面
WINDOW_MIN = (680, 480)
NARROW_BELOW = 950                                # 視窗比這窄：上方固定三列，清單和目錄共用一欄
HEAD = 56                                         # 上方只有一列（或只有匯出檔名換列）時的第一列
HEAD_ROWS, HEAD_ROWS_LOW = (48, 44, 36), (44, 40, 32)    # 上方分成三列時各列的高；LOW 是視窗矮的時候
LIST_WIDE, LIST_WIDE_FROM, LIST_WIDTH, LIST_MIN = 312, 1180, 280, 270     # 清單：視窗 1180 以上預設 312，其餘 280
TOC_WIDTH, TOC_MIN = 280, 190                     # 目錄：預設 min(280, 視窗寬／6)
PAPER_MIN = 300                                   # 本文至少留這麼寬，放不下時縮清單和目錄
BODY_MARGINS = ((760, 56), (420, 32), (0, 20))    # 本文欄寬多少以上 → 文字左右留多少
NOTE_COLUMN = 248                                 # 右側旁註欄：本文欄寬 760 以上、有旁註時才放
TAB_BAR, TAB_BAR_SM = 50, 44                      # 直書標籤那一條的寬：一般、窄視窗
TAB, TAB_ON, TAB_SM, TAB_ON_SM = 37, 44, 34, 39   # 標籤寬：沒選到、選到
TAB_H, TAB_H_PLAIN = 98, 78                       # 標籤高：有筆數的、沒有筆數的
TAB_H_LOW, TAB_H_PLAIN_LOW = 71, 42               # 視窗矮的時候
BADGE = 18                                        # 筆數的圓角底

# ---------------------------------------------------------------- 字型（依序補字：前一個沒有的字由後一個補）
# 都用系統裡的，沒裝 Noto Sans 就整個介面是正黑體。字型微調見 fonts.py
UI_FONTS = ("Noto Sans TC", "Noto Sans SC", "Microsoft JhengHei UI", "Segoe UI")
# TC 缺很多簡體字，同一個家族的 SC 補得齊；兩個都沒裝就整份用正黑體，不會落到系統隨便挑的字型
BODY_FONTS = ("Noto Serif TC", "Noto Serif SC", "Microsoft JhengHei UI")
NOTE_FONTS = ("DFKai-SB", "KaiTi") + BODY_FONTS
# 半粗：Noto Sans TC 沒有 600 這一級，Qt 會抓成最細的那一種，介面字一律用 700；Noto Serif 有 600
UI_STRONG, BODY_STRONG = 700, 600
BODY_PX = 17                                      # 本文 100%；行高用字型自然行高
TITLE_SCALE = 1.32                                # 章名＝本文的幾倍（17 → 22）
VOLUME_SCALE = 1.12                               # 本文裡的卷、部標題（17 → 19），次要字色
READ_LINE, READ_GAP, READ_BLANK = 1.85, 0.45, 0.6  # 閱讀版面：行距、段距是字級的幾倍；空行是一般行高的幾倍
READ_WIDE = 40                                    # 閱讀版面一行最多幾個字
BODY_TOP = 16                                     # 本文第一行上面的留白，捲動之後就沒有
SERIF_PX = 22                                     # 襯線大標題（整頁狀態、放置區）
NOTE_PX = 16                                      # 旁註


def font_css(families) -> str:
    return ", ".join(f'"{family}"' for family in families)


# ---------------------------------------------------------------- 顏色
_HOVER = 1.6                                      # 滑過時淡底加深幾倍


def _channels(color: str) -> list:
    return [int(color[i:i + 2], 16) for i in (1, 3, 5)]


def blend(color: str, base: str, amount: float) -> str:
    """color 疊在 base 上、只透出 amount 那麼多（0～1）的實色。"""
    return "#" + "".join(f"{round(x * amount + y * (1 - amount)):02X}"
                         for x, y in zip(_channels(color), _channels(base)))


def rgba(color: str, amount: float) -> str:
    """樣式表用的半透明色：疊在哪一種底面上都是同樣的深淺差。"""
    return "rgba({}, {}, {}, {})".format(*_channels(color), round(amount * 255))


@dataclass(frozen=True)
class Tokens:
    name: str         # 主題代號（存在 ui_state.json，不能改）
    label: str        # 選單上的名稱
    desk: str         # 桌面：上方列、視窗最底層
    sheet: str        # 校對單：清單、目錄、視窗
    paper: str        # 稿紙：本文、輸入欄、選單、預覽文字
    tab: str          # 功能列沒選到的標籤
    at: str           # 切換浮起的那一格
    up: str           # 選取列上的小按鈕
    ink: str          # 墨：主要文字、圖示
    sub: str          # 次要文字
    line: str         # 分界線（不是用來辨認控制項的）
    edge: str         # 看得清楚的線：輸入欄底線、勾選框、選單與視窗外框，跟底面至少 3:1
    mark: str         # 紅筆：只給校對標記（要刪、要改的字）
    pencil: str       # 藍筆：程式加上去、檔案原本沒有的字（章節標記、預覽的標題與卷）
    key: str          # 主色：主要按鈕、勾選、焦點、指示線
    key_text: str     # 主色上的字
    sel: str          # 選取列
    hit: str          # 目前這一筆：本文整行黃底，跟選取列分得開
    find: str         # 尋找命中
    find_now: str     # 尋找目前這一筆，也是文字反白
    warn: str         # 提醒、錯誤、會丟掉東西的按鈕（不用紅色）
    ok: str           # 沒有問題、做完了
    veil: str         # 視窗開啟時蓋在主畫面上的暗色
    tint: float       # 淡底濃度：墨色疊幾成

    # 可以按的東西：墨色淡底，滑過、按下只加深底色、字不變色
    @property
    def control(self) -> str:
        return rgba(self.ink, self.tint)

    @property
    def control_hover(self) -> str:
        return rgba(self.ink, self.tint * _HOVER)

    @property
    def control_press(self) -> str:
        return rgba(self.ink, self.tint * 2.6)

    def band(self, over: bool) -> str:
        """清單的分類標題：跟淡底一樣深，但是不透明（固定在上下緣時蓋得住後面的列）。"""
        return blend(self.ink, self.sheet, self.tint * (_HOVER if over else 1))

    def row_button(self, over: bool) -> str:
        """選取列上的小按鈕。"""
        return blend(self.ink, self.up, self.tint if over else 0)

    @property
    def row_press(self) -> str:
        return blend(self.ink, self.up, self.tint * 2)

    def tab_fill(self, on: bool, over: bool, down: bool) -> str:
        """功能列的標籤：選到的跟清單同色。"""
        base = self.sheet if on else self.tab
        return blend(self.ink, base, 0.16 if down else 0.06 if over and on else 0.09 if over else 0)

    @property
    def sel_soft(self) -> str:
        """多選、焦點停在分類標題上時，目前這一筆的底色：選取色疊一半。"""
        return blend(self.sel, self.sheet, 0.55)

    @property
    def badge(self) -> str:
        """功能列筆數的底。"""
        return rgba(self.key, 0.20)

    @property
    def stamp_edge(self) -> str:
        """本文行尾紅章的框。"""
        return rgba(self.mark, 0.45)

    @property
    def mark_soft(self) -> str:
        """沒勾選的校對標記：虛線淡一點。"""
        return rgba(self.mark, 0.62)

    @property
    def cover(self) -> str:
        """視窗開著時蓋在主畫面上。"""
        return rgba(self.veil, 0.38)

    @property
    def cover_soft(self) -> str:
        """辨識章節開著時，蓋住目錄和本文以外的地方。"""
        return rgba(self.desk, 0.45)

    @property
    def control_off(self) -> str:
        return rgba(self.ink, 0.04)

    @property
    def switched(self) -> str:
        """單顆開關開著：加深底色，不加外框。"""
        return rgba(self.key, 0.30)

    @property
    def chosen(self) -> str:
        """多選的選項選中：主色淡底＋主色框。"""
        return rgba(self.key, 0.16)

    @property
    def mark_on_sel(self) -> str:
        """選取列上的紅字：加一點墨，疊在選取色上才夠清楚。"""
        return blend(self.mark, self.ink, 0.82)

    @property
    def pencil_on_sel(self) -> str:
        """選取列上的藍筆字：加一點墨，疊在選取色上才夠清楚。"""
        return blend(self.pencil, self.ink, 0.82)

    @property
    def ring(self) -> str:
        """輸入欄的細框（底線用 edge）。"""
        return rgba(self.ink, 0.22)

    @property
    def faint(self) -> str:
        """停用的字與圖示、內文空格記號；要讀的字不能用。"""
        return blend(self.ink, self.sheet, 0.40)

    @property
    def key_hover(self) -> str:
        return blend(self.key, self.ink, 0.86)

    @property
    def key_press(self) -> str:
        return blend(self.key, self.ink, 0.74)

    @property
    def strong_hover(self) -> str:
        return blend(self.key, self.paper, 0.10)

    @property
    def strong_press(self) -> str:
        return blend(self.key, self.paper, 0.20)

    @property
    def foot(self) -> str:
        """底列、視窗按鈕列：比內容深一點、比上方淡。"""
        return blend(self.desk, self.sheet, 0.45)


SIMPLE_WHITE = Tokens(
    name="simple_white", label="青瓷",
    desk="#DDE3E0", sheet="#EEF1EF", paper="#FCFCFA", tab="#E4E9E6", at="#FCFCFA", up="#FCFCFA",
    ink="#1E2A2B", sub="#46585A", line="#C3CDC9", edge="#75837F",
    mark="#B02418", pencil="#235C94", key="#24474A", key_text="#FFFFFF",
    sel="#C6D5D3", hit="#FFF1CC", find="#DCE9F5", find_now="#A9CBEB",
    warn="#7A5000", ok="#1B6346", veil="#0B1112", tint=0.09,
)

SIMPLE_BLUE = Tokens(
    name="simple_blue", label="霧藍",
    desk="#D8E1EE", sheet="#EBF0F8", paper="#FBFCFE", tab="#E0E8F3", at="#FBFCFE", up="#FBFCFE",
    ink="#1C2A42", sub="#445470", line="#BAC7DB", edge="#6C7A94",
    mark="#B4231C", pencil="#0C6660", key="#284F94", key_text="#FFFFFF",
    sel="#C3D3F0", hit="#FFF1CC", find="#D3EEE8", find_now="#98D6C9",
    warn="#7A5000", ok="#1B6346", veil="#0B1112", tint=0.09,
)

LIGHT_BROWN = Tokens(
    name="light_brown", label="宣紙",
    desk="#E2D5BC", sheet="#F0E6D2", paper="#FBF6EA", tab="#E8DCC6", at="#FBF6EA", up="#FBF6EA",
    ink="#3A3122", sub="#5D5139", line="#CBBB9B", edge="#83765C",
    mark="#A82713", pencil="#2C5A80", key="#68431F", key_text="#FFFFFF",
    sel="#DCC8A2", hit="#F8E7AE", find="#DDE6E6", find_now="#ABC8D1",
    warn="#6B5300", ok="#35602F", veil="#2A1E08", tint=0.10,
)

YELLOW_SCROLL = Tokens(
    name="yellow_scroll", label="黃卷",
    desk="#D5C598", sheet="#E6D9B4", paper="#F0E5C6", tab="#DCCDA3", at="#F0E5C6", up="#F6EED6",
    ink="#43341D", sub="#574622", line="#BDAA79", edge="#77673B",
    mark="#952A17", pencil="#234F74", key="#62490F", key_text="#FAF2DA",
    sel="#D0B978", hit="#F4D98A", find="#C3DBE4", find_now="#9CC7DA",
    warn="#7A3E00", ok="#2C5528", veil="#2A1E08", tint=0.10,
)

DARK = Tokens(
    name="dark", label="墨綠夜",
    desk="#101516", sheet="#1F282A", paper="#262E30", tab="#161D1E", at="#354245", up="#46565A",
    ink="#D9D5CB", sub="#A9ADA5", line="#3C484A", edge="#788583",
    mark="#F39580", pencil="#93C0EA", key="#A9CDC7", key_text="#10201F",
    sel="#2E4244", hit="#46401F", find="#2E4B64", find_now="#3C5E7E",
    warn="#E5B868", ok="#8CCBA4", veil="#0B1112", tint=0.09,
)

BLACK = Tokens(
    name="black", label="玄墨",
    desk="#000000", sheet="#181818", paper="#212121", tab="#0A0A0A", at="#303030", up="#5A5A5A",
    ink="#D6D6D6", sub="#B4B4B4", line="#3A3A3A", edge="#767676",
    mark="#FF8F83", pencil="#92BEEA", key="#C6CBD3", key_text="#14161A",
    sel="#424242", hit="#3D3719", find="#26394C", find_now="#3E6083",
    warn="#E8BD6E", ok="#8CCB9A", veil="#0B1112", tint=0.10,
)

# 選單上的順序：淺色系、分隔線、深色系
THEMES = {tokens.name: tokens for tokens in (SIMPLE_WHITE, SIMPLE_BLUE, LIGHT_BROWN, YELLOW_SCROLL, DARK, BLACK)}
DEFAULT_THEME = SIMPLE_BLUE.name


def theme_tokens(name: str | None) -> Tokens:
    return THEMES.get(name or "", THEMES[DEFAULT_THEME])


_active_tokens = SIMPLE_BLUE


def set_active_tokens(tokens: Tokens):
    """主視窗套用主題時記下來；自己畫的元件、圖示、對話框照這套配色。"""
    global _active_tokens
    _active_tokens = tokens


def active_tokens() -> Tokens:
    return _active_tokens


# 樣式表要用的圖片：名稱 → （圖示, 顏色的 token）。樣式表只吃檔案路徑，由主視窗畫成暫存檔傳進來
STYLESHEET_IMAGES = {
    "down": ("chevron-down", "ink"), "up": ("chevron-up", "ink"),
    "check": ("check", "key_text"), "minus": ("minus", "key_text"), "tick": ("check", "ink"),
}
IMAGE_PX = 12


def build_stylesheet(t: Tokens, images: dict | None = None, system_corners: bool = False) -> str:
    """images：STYLESHEET_IMAGES 的名稱 → 圖檔路徑；沒給的留空（只檢查文字的測試）。
    system_corners：選單、下拉清單的圓角和框由 Windows 畫（popups.py），這裡就不畫，內容的位置一樣。

    Qt 樣式表的坑：只要對 ::drop-down 這類子元件定義任何一條規則，整塊就交給樣式表畫，
    不會退回原生的箭頭，所以箭頭一定要自己給圖。"""
    img = {name: (images or {}).get(name, "") for name in STYLESHEET_IMAGES}
    popup_frame = (f"border: none; border-radius: 0; padding: {S4 + LINE}px;" if system_corners else
                   f"border: {LINE}px solid {t.edge}; border-radius: {R_MD}px; padding: {S4}px;")
    return f"""
    * {{
        font-family: {font_css(UI_FONTS)}, sans-serif;
        font-size: {FS}px;
        color: {t.ink};
    }}

    /* ---------------- 底面：桌面最深、校對單中間、稿紙最亮 */
    QMainWindow, #centralWidget, QWidget#dropOverlay {{
        background: {t.desk};
    }}
    QDialog {{
        background: {t.sheet};
    }}
    /* 三欄：清單和目錄同色、本文最亮；欄與欄的線由 columns.ColumnHandle 畫 */
    #column {{
        background: {t.sheet};
        border: none;
    }}
    #column[face="paper"] {{
        background: {t.paper};
    }}
    #columnHeader, #findPanel, #panelScroll, #panelScrollContent {{
        background: transparent;
        border: none;
    }}
    #columnFoot {{
        background: {t.foot};
        border: none;
        border-top: {LINE}px solid {t.line};
    }}
    #dialogFooter {{
        background: {t.foot};
    }}
    #statePage {{
        background: {t.paper};
    }}
    #divider {{
        background: {t.line};
        border: none;
    }}
    QSplitter, QSplitter::handle {{
        background: transparent;
    }}

    /* ---------------- 純顯示的文字：不用主色、不上底色 */
    #columnTitle, #sectionTitle, QLabel#blockHead, QLabel[marked="true"] {{
        font-weight: {UI_STRONG};
    }}
    #stateText {{
        color: {t.sub};
    }}
    /* 詢問：粗體寫發生什麼、檔名、內文；詳細資料是可以複製的原文 */
    #progressName {{
        font-weight: {UI_STRONG};
    }}
    #askHeadline, #dialogHeadline {{
        font-size: {FS_LG}px;
        font-weight: {UI_STRONG};
    }}
    #askText[quiet="true"] {{
        color: {t.sub};
    }}
    #askText[problem="true"] {{
        color: {t.warn};
    }}
    #askDetails {{
        background: {t.paper};
        border: {LINE}px solid {t.line};
        border-radius: {R_SM}px;
        padding: {S8}px {S12}px;
        font-size: {FS_SM}px;
    }}
    #fileLabel, #footerLabel, #badge, #menuHead {{
        font-size: {FS_SM}px;
        color: {t.sub};
    }}
    #fileLabel[good="true"] {{
        color: {t.ok};
        font-weight: {UI_STRONG};
    }}
    #fileLabel[found="true"] {{          /* 本文有幾行：有的才明顯 */
        color: {t.ink};
        font-weight: {UI_STRONG};
    }}
    #fileLabel[problem="true"], #previewLine[problem="true"] {{        /* 要使用者改的 */
        color: {t.warn};
    }}
    #addedText {{
        color: {t.pencil};
    }}
    #smallTitle {{
        font-size: {FS_SM}px;
        font-weight: {UI_STRONG};
    }}
    /* 視窗裡預覽文字的地方：稿紙色。框起來的一塊、貼齊兩側的一段 */
    #previewBox {{
        background: {t.paper};
        border: {LINE}px solid {t.edge};
        border-radius: {R_SM}px;
    }}
    QTextEdit#previewBox {{
        padding: {S4}px {S8}px;
    }}
    QTextEdit#paperPreview {{
        background: {t.paper};
        border: none;
    }}
    #previewLine {{
        background: transparent;
        color: {t.sub};
    }}
    #previewLine[added="true"] {{      /* 程式要加上去的字 */
        color: {t.pencil};
        font-weight: {UI_STRONG};
    }}
    #stateWarn {{                    /* 尋找的狀態列：要使用者處理的，前面有提醒圖示 */
        font-size: {FS_SM}px;
    }}
    QLabel#footerLabel[marked="true"] {{
        font-weight: 400;
    }}
    /* 清單最上面的說明行、空的狀態 */
    #okLabel {{
        color: {t.ok};
        font-weight: {UI_STRONG};
    }}
    #warnLabel {{
        font-weight: {UI_STRONG};
    }}
    #menuHead {{
        background: transparent;
        padding: {S4}px {S12}px;
    }}
    #exportName, #exportDirty, #choiceLabel {{
        font-size: {FS_SM}px;
    }}
    #placeChapter {{
        font-family: {font_css(BODY_FONTS)};
        font-weight: {BODY_STRONG};
    }}

    /* ---------------- 按鈕：淡底＋本文色；滑過、按下只加深底色 */
    QPushButton, QToolButton, QComboBox, QCheckBox, QTabBar, QAbstractItemView {{
        outline: none;              /* 焦點框由 widgets.FocusRing 統一畫 */
    }}
    QPushButton {{
        background: {t.control};
        border: none;
        border-radius: {R_SM}px;
        padding: 0 {S12}px;
        min-height: {CTL}px;
    }}
    QPushButton:hover {{
        background: {t.control_hover};
    }}
    QPushButton:pressed {{
        background: {t.control_press};
    }}
    QPushButton:checked, QPushButton:checked:hover {{
        background: {t.switched};
        font-weight: {UI_STRONG};
    }}
    QPushButton:disabled {{
        background: {t.control_off};
        color: {t.faint};
    }}
    QPushButton[ctl="sm"], QPushButton#tagChip, QPushButton#blockChip, QPushButton#barToggle {{
        min-height: {CTL_SM}px;
        padding: 0 {S8}px;
        font-size: {FS_SM}px;
    }}
    QPushButton[ctl="xs"] {{
        min-height: {CTL_XS}px;
        padding: 0 {S8}px;
        font-size: {FS_SM}px;
    }}
    /* 「格式…」跟其他按鈕同一列時一樣高，自己一列時矮一點；字和寬度不變（寬度變了會影響換不換列） */
    QPushButton[ctl="xs"][tall="true"] {{
        min-height: {CTL}px;
    }}
    /* 清單選取列上的單筆動作 */
    QPushButton#rowAction {{
        background: {t.up};
    }}
    QPushButton#rowAction:hover {{
        background: {t.row_button(True)};
    }}
    QPushButton#rowAction:pressed {{
        background: {t.row_press};
    }}
    /* 一個視窗一顆：實心 */
    QPushButton#primary {{
        background: {t.key};
        color: {t.key_text};
    }}
    QPushButton#primary:hover {{
        background: {t.key_hover};
    }}
    QPushButton#primary:pressed {{
        background: {t.key_press};
    }}
    QPushButton#primary:disabled {{
        background: {t.control};
        color: {t.faint};
    }}
    /* 會改本文的那一顆：稿紙色＋主色框，一個面板一顆 */
    QPushButton#strong {{
        background: {t.paper};
        border: {LINE}px solid {t.key};
        color: {t.key};
        font-weight: {UI_STRONG};
        min-height: {CTL - 2 * LINE}px;
        padding: 0 {S12 - LINE}px;
    }}
    QPushButton#strong[ctl="sm"] {{             /* 底列的主要動作：跟旁邊同高，字照一般大小 */
        min-height: {CTL_SM - 2 * LINE}px;
        font-size: {FS}px;
    }}
    QPushButton#strong:hover {{
        background: {t.strong_hover};
    }}
    QPushButton#strong:pressed {{
        background: {t.strong_press};
    }}
    QPushButton#strong:disabled {{
        background: {t.control_off};
        border-color: transparent;
        color: {t.faint};
        font-weight: 400;
    }}
    /* 會丟掉修改、覆蓋檔案：提醒色的字，不當主要按鈕 */
    QPushButton#risk {{
        color: {t.warn};
    }}
    /* 帶選單的按鈕（widgets.MenuButton，箭頭由它畫）：文字靠左、箭頭固定在右邊，跟下拉一樣 */
    QPushButton#menuButton {{
        text-align: left;
        padding: 0 {S24 + S4}px 0 {S12}px;
    }}
    QPushButton#menuButton[ctl="sm"], QPushButton#menuButton[ctl="xs"] {{
        padding: 0 {S24}px 0 {S8}px;
    }}
    QPushButton#menuButton[marked="true"] {{          /* 選單裡有東西不是預設 */
        padding-left: {S8 + 2 * DOT}px;
        font-weight: {UI_STRONG};
    }}
    /* 動作＋旁邊的箭頭：看起來是同一顆分兩半 */
    QPushButton[split="left"] {{
        border-top-right-radius: 0;
        border-bottom-right-radius: 0;
    }}
    QPushButton[split="right"] {{
        border-top-left-radius: 0;
        border-bottom-left-radius: 0;
        padding: 0 {S8}px;
    }}
    /* 多選的選項：選中加有色框 */
    QPushButton#blockChip {{
        border: {LINE}px solid transparent;
        min-height: {CTL_SM - 2 * LINE}px;
        padding: 0 {S8 - LINE}px;
    }}
    QPushButton#blockChip:checked {{
        background: {t.chosen};
        border-color: {t.key};
        font-weight: 400;
    }}
    QPushButton#barToggle:checked {{          /* 展開一段內容：只換箭頭 */
        background: {t.control};
        font-weight: 400;
    }}
    QPushButton#barToggle:checked:hover {{
        background: {t.control_hover};
    }}

    /* 只有圖示的按鈕：標準圖示沒有底，其餘（filled）跟一般按鈕一樣有淡底 */
    QToolButton {{
        background: transparent;
        border: none;
        border-radius: {R_SM}px;
        padding: 0;
    }}
    QToolButton[filled="true"], QToolButton:hover {{
        background: {t.control};
    }}
    QToolButton[filled="true"]:hover, QToolButton:pressed {{
        background: {t.control_hover};
    }}
    QToolButton[filled="true"]:pressed {{
        background: {t.control_press};
    }}
    QToolButton:checked, QToolButton:checked:hover, QToolButton[filled="true"]:checked,
    QToolButton[filled="true"]:checked:hover {{
        background: {t.switched};
    }}
    QToolButton[filled="true"]:disabled {{
        background: {t.control_off};
    }}
    QToolButton[ctl="xs"] {{
        font-size: {FS_SM}px;
    }}
    /* 選取列上只有圖示的小按鈕 */
    QToolButton#rowAction, QToolButton#rowAction:disabled {{
        background: {t.up};
    }}
    QToolButton#rowAction:hover {{
        background: {t.row_button(True)};
    }}
    QToolButton#rowAction:pressed {{
        background: {t.row_press};
    }}
    /* 縮放：－、百分比、＋ 併成一組，底由外框畫 */
    #stepper {{
        background: {t.control};
        border: none;
        border-radius: {R_SM}px;
    }}
    QPushButton#stepValue {{
        background: transparent;
        min-height: {CTL_SM}px;
        padding: 0;
        font-size: {FS_SM}px;
    }}
    QPushButton#stepValue:hover {{
        background: {t.control};
    }}

    /* ---------------- 輸入：稿紙色＋細框＋底線，灰底會像停用 */
    QLineEdit, QSpinBox, QPlainTextEdit#wordList {{
        background: {t.paper};
        border: {LINE}px solid {t.ring};
        border-bottom-color: {t.edge};
        border-radius: {R_SM}px;
        padding: 0 {S8 - LINE}px;
        placeholder-text-color: {t.sub};
        selection-background-color: {t.find_now};
        selection-color: {t.ink};
    }}
    QLineEdit, QSpinBox {{
        min-height: {CTL - 2 * LINE}px;
    }}
    QLineEdit:focus, QSpinBox:focus {{
        border: {LINE}px solid {t.key};
        border-bottom-width: {FOCUS}px;
        min-height: {CTL - LINE - FOCUS}px;
    }}
    QLineEdit[ctl="sm"], QSpinBox[ctl="sm"] {{
        min-height: {CTL_SM - 2 * LINE}px;
    }}
    QLineEdit[ctl="sm"]:focus, QSpinBox[ctl="sm"]:focus {{
        min-height: {CTL_SM - LINE - FOCUS}px;
    }}
    /* 數字框要連上限一起給：Qt 會在最小高度外再多加 3px，就跟旁邊的控制項不同高 */
    QSpinBox {{
        max-height: {CTL - 2 * LINE}px;
    }}
    QSpinBox:focus {{
        max-height: {CTL - LINE - FOCUS}px;
    }}
    QSpinBox[ctl="sm"] {{
        max-height: {CTL_SM - 2 * LINE}px;
    }}
    QSpinBox[ctl="sm"]:focus {{
        max-height: {CTL_SM - LINE - FOCUS}px;
    }}
    QLineEdit:disabled, QSpinBox:disabled {{
        background: {t.control_off};
        border-color: {t.line};
        color: {t.faint};
    }}
    /* 書籍資料：沒有框和底，底線＝可以改；滑過、編輯中才像輸入欄 */
    QLineEdit#bookField, QLineEdit#bookTitle {{
        background: transparent;
        border: none;
        border-bottom: {LINE}px solid {t.edge};
        border-radius: 0;
        padding: 0 {S8}px;
        min-height: {CTL - LINE}px;
    }}
    QLineEdit#bookTitle {{
        font-family: {font_css(BODY_FONTS)};
        font-size: {SERIF_PX}px;
        font-weight: {BODY_STRONG};
    }}
    QLineEdit#bookField[role="author"] {{
        color: {t.sub};
    }}
    QLineEdit#bookField:hover, QLineEdit#bookTitle:hover {{
        background: {t.control};
    }}
    QLineEdit#bookField:focus, QLineEdit#bookTitle:focus {{
        background: {t.paper};
        color: {t.ink};
        border: none;
        border-bottom: {FOCUS}px solid {t.key};
        min-height: {CTL - FOCUS}px;
    }}
    QLineEdit#bookField:disabled, QLineEdit#bookTitle:disabled {{
        background: transparent;
        border-bottom-color: transparent;
    }}
    QPlainTextEdit#wordList {{
        padding: {S4}px;
    }}
    QTextEdit#templateEdit {{          /* 檔名格式：變數是一小塊一小塊的標籤，由 template_edit 畫 */
        background: {t.paper};
        border: {LINE}px solid {t.ring};
        border-bottom-color: {t.edge};
        border-radius: {R_SM}px;
        padding: {S4}px {S8 - LINE}px;
        selection-background-color: {t.find_now};
        selection-color: {t.ink};
    }}
    QPlainTextEdit#wordList:focus, QTextEdit#templateEdit:focus {{
        border-color: {t.key};
    }}
    QSpinBox {{
        padding-right: {S24}px;
    }}
    QSpinBox[ctl="sm"] {{
        padding-right: 0;           /* 清單裡的只放兩位數：不另外留白，窄的清單才放得下兩個 */
    }}
    QSpinBox::up-button, QSpinBox::down-button {{
        subcontrol-origin: border;
        width: {S24}px;
        height: {CTL // 2 - S4}px;
        border: none;
        background: transparent;
    }}
    QSpinBox::up-button {{
        subcontrol-position: top right;
        margin-top: {S4}px;
    }}
    QSpinBox::down-button {{
        subcontrol-position: bottom right;
        margin-bottom: {S4}px;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
        background: {t.control};
    }}
    QSpinBox::up-arrow, QSpinBox::down-arrow {{
        width: {IMAGE_PX}px;
        height: {IMAGE_PX}px;
    }}
    QSpinBox::up-arrow {{
        image: url({img["up"]});
    }}
    QSpinBox::down-arrow {{
        image: url({img["down"]});
    }}

    /* ---------------- 下拉 */
    QComboBox {{
        combobox-popup: 0;          /* 選單從下方展開；預設會蓋住目前選項和上面的標籤 */
        background: {t.control};
        border: none;
        border-radius: {R_SM}px;
        padding: 0 0 0 {S8}px;      /* 右邊由 ::drop-down 的寬度讓出來，再加內距會扣兩次 */
        min-height: {CTL}px;
    }}
    QComboBox:hover {{
        background: {t.control_hover};
    }}
    QComboBox:on {{
        background: {t.control_press};
    }}
    QComboBox:disabled {{
        background: {t.control_off};
        color: {t.faint};
    }}
    QComboBox[ctl="sm"] {{
        min-height: {CTL_SM}px;
        font-size: {FS_SM}px;
    }}
    /* 排版設定：矮一級、字照一般大小；改過的加主色框 */
    QComboBox#settingCombo {{
        min-height: {CTL_SM}px;
    }}
    QComboBox[changed="true"] {{
        border: {LINE}px solid {t.key};
        min-height: {CTL_SM - 2 * LINE}px;
        padding-left: {S8 - LINE}px;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: center right;
        border: none;
        width: {S24 + S4}px;
    }}
    QComboBox::down-arrow {{
        image: url({img["down"]});
        width: {IMAGE_PX}px;
        height: {IMAGE_PX}px;
    }}
    QComboBox QAbstractItemView {{
        background: {t.paper};
        {popup_frame}
    }}
    QComboBox QAbstractItemView::item {{
        min-height: {ROW}px;
        padding: 0 {S8}px;
        border: none;
        border-radius: {R_SM}px;
    }}
    QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {{
        background: {t.control_hover};
        color: {t.ink};
    }}

    /* ---------------- 勾選框（表格裡的也一樣）；開關、切換是自己畫的（widgets.ToggleSwitch、Segmented） */
    QCheckBox {{
        spacing: {S8}px;
    }}
    QCheckBox:disabled {{
        color: {t.faint};
    }}
    QCheckBox::indicator, QTableWidget::indicator {{
        width: {ICON - 2 * LINE}px;
        height: {ICON - 2 * LINE}px;
        border: {LINE}px solid {t.edge};
        border-radius: {R_IN}px;
        background: {t.paper};
    }}
    QCheckBox::indicator:hover, QTableWidget::indicator:hover {{
        background: {t.strong_hover};
        border-color: {t.key};
    }}
    QCheckBox::indicator:checked, QTableWidget::indicator:checked {{
        background: {t.key};
        border-color: {t.key};
        image: url({img["check"]});
    }}
    QCheckBox::indicator:indeterminate, QTableWidget::indicator:indeterminate {{
        background: {t.key};
        border-color: {t.key};
        image: url({img["minus"]});
    }}
    QCheckBox::indicator:disabled {{
        background: {t.control_off};
        border-color: {t.line};
        image: none;
    }}

    /* ---------------- 選單：打勾在左邊，滑過加淡底 */
    QMenu {{
        background: {t.paper};
        {popup_frame}
        menu-scrollable: 1;         /* 螢幕放不下時捲動，不拆成好幾欄（分組標題會跟項目分開） */
    }}
    QMenu::item {{
        min-height: {ROW}px;
        padding: 0 {S12}px;
        border-radius: {R_SM}px;
    }}
    QMenu::item:selected {{
        background: {t.control};
        color: {t.ink};
    }}
    QMenu::item:disabled {{
        background: transparent;
        color: {t.faint};
    }}
    QMenu::icon {{
        left: {S8}px;
    }}
    QMenu::separator {{
        height: {LINE}px;
        background: {t.line};
        margin: {S4}px {S8}px;
    }}
    QMenu::indicator {{
        width: {ICON}px;
        height: {ICON}px;
        left: {S8}px;
    }}
    QMenu::indicator:checked {{
        image: url({img["tick"]});
    }}

    /* ---------------- 分頁 */
    QTabBar {{
        qproperty-drawBase: 0;
    }}
    QTabWidget::tab-bar {{
        left: {S12}px;
    }}
    QTabWidget::pane {{
        background: transparent;
        border: none;
        border-top: {LINE}px solid {t.line};
        top: -{LINE}px;
    }}
    QTabBar::tab {{
        background: transparent;
        border: none;
        border-bottom: {FOCUS}px solid transparent;
        padding: 0 {S12}px;
        min-height: {CTL}px;
        margin-right: {S4}px;
    }}
    QTabBar::tab:hover {{
        background: {t.control};
    }}
    QTabBar::tab:selected {{
        border-bottom-color: {t.key};
        font-weight: {UI_STRONG};
    }}

    /* ---------------- 目錄、清單、表格：滑過淡底、選到用選取色，字不變色（目錄整列由 toc_tree.TocTree 畫） */
    QTreeWidget {{
        background: transparent;
        border: none;
    }}
    QTreeWidget::item {{
        min-height: {ROW}px;
    }}
    #ruleColumn {{
        border: none;
        border-right: {LINE}px solid {t.line};
    }}
    QListView#findResults, QListWidget#comboList, QListView#findingList {{
        background: transparent;
        border: none;
    }}
    QListWidget#comboList::item {{
        border-radius: {R_SM}px;
        margin-left: {S8}px;                  /* 選取列左邊留 8、右邊到捲軸，跟檢查清單一樣 */
    }}
    QListWidget#comboList::item:hover {{
        background: {t.control};
    }}
    QListWidget#comboList::item:selected {{
        background: {t.sel};
        color: {t.ink};
    }}
    /* 滑過整列的淡底由 preview_table.PreviewTable 畫，樣式表只管得到滑鼠底下那一格 */
    QTableWidget {{
        background: transparent;
        border: {LINE}px solid {t.line};
        border-radius: {R_SM}px;
    }}
    QTableWidget[plain="edge"], QTableWidget[plain="inline"] {{      /* 視窗裡的：貼齊兩側、跟旁邊的字對齊 */
        border: none;
        border-radius: 0;
    }}
    QTableWidget::item {{
        padding: 0 {S8}px;
        border: none;
    }}
    QTableWidget[plain="edge"]::item {{
        padding: 0 {S16 - CELL_INSET}px;
    }}
    QTableWidget[plain="inline"]::item {{
        padding: 0 {S8 - CELL_INSET}px;
    }}
    QTableWidget[plain="edge"] QHeaderView::section {{
        border: none;
        padding: 0 {S16}px;
    }}
    QTableWidget::item:selected {{
        background: {t.sel};
        color: {t.ink};
    }}
    QHeaderView {{
        background: transparent;
    }}
    QHeaderView::section {{
        background: {t.sheet};
        color: {t.sub};
        font-size: {FS_SM}px;
        border: none;
        border-bottom: {LINE}px solid {t.line};
        border-right: {LINE}px solid {t.line};
        padding: 0 {S8}px 0 {S8 + CELL_INSET}px;
    }}
    QHeaderView::section:hover {{
        color: {t.ink};
    }}
    QHeaderView::up-arrow, QHeaderView::down-arrow {{
        width: {IMAGE_PX}px;
        height: {IMAGE_PX}px;
        subcontrol-position: center right;
        right: {S4}px;
    }}
    QHeaderView::up-arrow {{
        image: url({img["up"]});
    }}
    QHeaderView::down-arrow {{
        image: url({img["down"]});
    }}
    /* 直向、橫向捲軸交會的那一格：不處理的話會畫成一個有框的小方塊 */
    QAbstractScrollArea::corner {{
        background: transparent;
        border: none;
    }}

    /* ---------------- 本文、預覽 */
    QLabel, QTextEdit {{
        selection-background-color: {t.find_now};
        selection-color: {t.ink};
    }}
    QPlainTextEdit {{
        background: transparent;
        border: none;
        padding: 0;                 /* 本文左右留白在捲軸裡面，由 widgets.Editor 設 */
        placeholder-text-color: {t.sub};
        selection-background-color: {t.find_now};
        selection-color: {t.ink};
    }}
    QTextEdit#contextPreview {{
        background: {t.paper};
        border: {LINE}px solid {t.line};
        border-radius: {R_SM}px;
        padding: {S4}px {S8}px;
    }}

    /* ---------------- 捲軸：12px、圓角滑塊、沒有箭頭 */
    QScrollBar {{
        background: transparent;
        border: none;
        margin: 0;
    }}
    QScrollBar:vertical {{
        width: {SCROLL_W}px;
    }}
    QScrollBar:horizontal {{
        height: {SCROLL_W}px;
    }}
    QScrollBar::handle {{
        background: {t.edge};
        border-radius: {R_IN}px;
        margin: {R_IN}px;
    }}
    QScrollBar::handle:vertical {{
        min-height: {SCROLL_MIN}px;
    }}
    QScrollBar::handle:horizontal {{
        min-width: {SCROLL_MIN}px;
    }}
    QScrollBar::handle:hover {{
        background: {t.sub};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        width: 0;
        height: 0;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{
        background: transparent;
    }}
    /* 不需要捲動時捲軸照樣佔位（widgets.reserve_scrollbar_gutter），只是看不見 */
    QScrollBar[idle="true"]::handle, QScrollBar[idle="true"]::handle:hover {{
        background: transparent;
    }}

    /* ---------------- 進度條 */
    QProgressBar {{
        background: {t.control_hover};
        border: none;
        border-radius: {R_IN}px;
        min-height: {R_MD}px;
        max-height: {R_MD}px;
    }}
    QProgressBar::chunk {{
        background: {t.key};
        border-radius: {R_IN}px;
    }}

    /* ---------------- 提示 */
    QFrame#tocHint {{
        background: {t.paper};
        border: {LINE}px solid {t.edge};
        border-radius: {R_SM}px;
    }}
    QToolTip {{
        background: {t.ink};
        color: {t.paper};
        border: none;
        padding: {S4}px {S8}px;
        font-size: {FS_SM}px;
    }}
    QFrame#dropZone, QFrame#startDrop {{
        background: {t.paper};
        border: {FOCUS}px dashed {t.edge};
        border-radius: {R_LG}px;
    }}
    QFrame#dropZone[hot="true"] {{
        border: {FOCUS}px solid {t.key};
    }}
    QLabel#dropZoneTitle, QLabel#stateTitle {{
        font-family: {font_css(BODY_FONTS)};
        font-size: {SERIF_PX}px;
        font-weight: {BODY_STRONG};
        background: transparent;
    }}
    QLabel#dropZoneText {{
        color: {t.sub};
        background: transparent;
    }}

    """
