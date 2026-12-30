import os
import sys
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox, QProxyStyle, QStyle

from .environments import EnvironmentStore
from .window import MainWindow


class OrbitStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return 1500
        if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def main() -> int:
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Orbit")
    app.setStyle(OrbitStyle("Fusion"))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(Path(__file__).with_name("style.qss").read_text(encoding="utf-8"))

    data_dir = Path(os.environ["LOCALAPPDATA"]) / "Orbit" / "workspace"
    data_dir.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data_dir / "orbit.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None, "Orbit", "Orbit 已在运行，或无法锁定数据目录。")
        return 1
    try:
        kernel = Path(sys.argv[1])
        if not kernel.is_file():
            raise FileNotFoundError(kernel)
        window = MainWindow(kernel, EnvironmentStore(data_dir))
        window.show()
        return app.exec()
    except Exception as error:
        QMessageBox.critical(None, "Orbit", f"启动失败。\n{error}")
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
