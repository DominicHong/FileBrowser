"""扫描服务：封装 DirectoryScanner 的生命周期与结果分发。"""

from PySide6.QtCore import QObject, Signal

from common.constants import SCANNER_SHUTDOWN_TIMEOUT_MS
from services.scanner import DirectoryScanner


class ScannerService(QObject):
    """管理后台目录扫描任务，负责启动、取消、清理和结果转发。"""

    progress = Signal(str)
    """当前正在扫描的路径。"""

    finished = Signal(dict)
    """扫描完成（含被中断或出错），携带结果字典。"""

    error = Signal(str)
    """扫描过程中发生错误。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scanner = None

    def scan(self, path: str):
        """开始扫描指定目录；若已有扫描任务则先取消。"""
        self.stop()

        scanner = DirectoryScanner(path, self)
        scanner.progress.connect(self.progress)
        scanner.finished.connect(lambda result, s=scanner: self._on_finished(result, s))
        scanner.start()
        self._scanner = scanner

    def stop(self):
        """停止当前扫描任务并等待其结束。"""
        if self._scanner is None or not self._scanner.isRunning():
            return
        self._scanner.stop()
        self._scanner.wait(SCANNER_SHUTDOWN_TIMEOUT_MS)

    def _on_finished(self, result: dict, scanner: DirectoryScanner):
        # 忽略非当前扫描器的过期结果
        if scanner is not self._scanner:
            scanner.deleteLater()
            return

        self._scanner = None
        scanner.deleteLater()

        if "error" in result:
            self.error.emit(result["error"])
            return
        self.finished.emit(result)

    def shutdown(self):
        """应用退出前调用，确保扫描线程安全结束。"""
        self.stop()
