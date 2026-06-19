import ctypes
import sys
from PySide6.QtWidgets import QApplication
from common.config import load_config
from ui.main_window import MainWindow


def main():
    # Windows 任务栏显示程序图标需要设置 AppUserModelID
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FileBrowser.App.1")

    app = QApplication(sys.argv)
    cfg = load_config()
    window = MainWindow(startup_dir=cfg.get("startup_dir"))
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
