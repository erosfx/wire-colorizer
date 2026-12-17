#!/usr/bin/env python3
"""线路原理图着色器 —— 入口。

用法：python main.py [图片或工程文件路径]
"""
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.main_window import APP_NAME, MainWindow


def _icon_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "app.ico"


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("WireColorizer")
    icon = _icon_path()
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        if path.exists():
            window.load_path(path)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
