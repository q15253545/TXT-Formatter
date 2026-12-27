"""執行方式：python -m ui_qt"""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from ui_qt import app_log, fonts, i18n
from ui_qt.main_window import MainWindow


def main():
    # 最先啟動記錄：之後任何一步出錯、卡死都有記錄可查（見 ui_qt/app_log.py）。
    app_log.setup()
    # 縮放比例照 Windows 顯示設定的實際值（125%、150%…），不取整數：四捨五入會把 150% 當成 200%，
    # 1080p 螢幕只剩 960×540 可用。圖示照實際像素比重畫，字型微調見 fonts.py。
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    # Windows 原生佈景會自己補畫選取裝飾（例如目錄縮排那一格的藍底），樣式表蓋不掉；
    # Fusion 完全照樣式表畫。
    app.setStyle("Fusion")
    app.setFont(fonts.ui_font())
    # Qt 自己的中文翻譯（輸入框右鍵選單、訊息框按鈕）。
    i18n.install_qt_translation(app)
    # 卡死監看在建立視窗之前就啟動：建構主視窗、載入字型這些啟動步驟如果
    # 卡住，也要留得下呼叫堆疊。
    app_log.start_freeze_watchdog()
    window = MainWindow()
    window.show()
    # 命令列帶了檔案（「開啟檔案」拖到程式上、還原預設後重開）：直接開起來
    if len(sys.argv) > 1 and Path(sys.argv[1]).is_file():
        window.load_file_path(sys.argv[1])
    exit_code = app.exec()
    app_log.log.info("===== 結束 =====（%s）", exit_code)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
