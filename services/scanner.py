import os
from pathlib import Path
from PySide6.QtCore import QThread, Signal


class DirectoryScanner(QThread):
    """后台扫描目录，计算大小、文件数、子目录占比和扩展名占比。"""

    progress = Signal(str)
    finished = Signal(dict)

    def __init__(self, root: str, parent=None):
        super().__init__(parent)
        self.root = Path(root)
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        result = {
            "total": 0,
            "files": 0,
            "dirs": 0,
            "children": {},
            "extensions": {},
        }
        try:
            total = self._scan(self.root, result)
            result["total"] = total
        except Exception as e:
            result["error"] = str(e)
        # 无论正常完成还是被中断，都通知结果以便 UI 清理状态
        self.finished.emit(result)

    def _scan(self, path: Path, result: dict) -> int:
        total = 0
        try:
            for entry in os.scandir(path):
                if not self._running:
                    return total
                try:
                    if entry.is_dir(follow_symlinks=False):
                        self.progress.emit(str(entry.path))
                        dir_size = self._scan(entry.path, result)
                        result["dirs"] += 1
                        if path == self.root:
                            result["children"][entry.name] = dir_size
                        total += dir_size
                    else:
                        size = entry.stat(follow_symlinks=False).st_size
                        result["files"] += 1
                        total += size
                        ext = Path(entry.name).suffix.lower()
                        if not ext:
                            ext = "(无扩展名)"
                        result["extensions"][ext] = result["extensions"].get(ext, 0) + size
                except OSError:
                    continue
        except OSError:
            pass
        return total
