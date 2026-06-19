"""导航控制器：管理当前目录、前进/后退历史与导航状态。"""

import os
from pathlib import Path
from PySide6.QtCore import QObject, Signal
from common.constants import MAX_NAV_HISTORY


def is_path_under(path: str, root: str) -> bool:
    """判断 path 是否等于 root 或位于 root 之下。"""
    if not root:
        return False
    try:
        return Path(path) == Path(root) or Path(path).is_relative_to(root)
    except Exception:
        norm_path = os.path.normpath(path)
        norm_root = os.path.normpath(root)
        return norm_path == norm_root or norm_path.startswith(norm_root + os.sep)


class NavigationController(QObject):
    """负责目录导航、历史栈与导航能力状态。"""

    navigated = Signal(str)
    """导航到新目录，参数为绝对路径。"""

    can_go_back_changed = Signal(bool)
    """是否可以回退。"""

    can_go_up_changed = Signal(bool)
    """是否可以进入上一级目录。"""

    def __init__(self, initial_dir: str = None, parent=None):
        super().__init__(parent)
        if not initial_dir or not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")
        initial_dir = os.path.abspath(initial_dir)

        self._current_dir = initial_dir
        self._history = [initial_dir]
        self._history_index = 0

    def current_dir(self) -> str:
        return self._current_dir

    def can_go_back(self) -> bool:
        return self._history_index > 0

    def can_go_up(self) -> bool:
        parent = os.path.dirname(self._current_dir)
        return parent and parent != self._current_dir and os.path.isdir(parent)

    def navigate_to(self, path: str, record: bool = True):
        """导航到指定目录。"""
        path = os.path.abspath(path)
        if not os.path.isdir(path) or path == self._current_dir:
            return

        if record:
            # 截断前进历史
            self._history = self._history[: self._history_index + 1]
            if self._history[self._history_index] != path:
                self._history.append(path)
                self._history_index += 1
                if len(self._history) > MAX_NAV_HISTORY:
                    self._history.pop(0)
                    self._history_index -= 1

        self._current_dir = path
        self.navigated.emit(path)
        self._notify_state_changed()

    def navigate_up(self):
        """进入上一级目录。"""
        parent = os.path.dirname(self._current_dir)
        if parent and parent != self._current_dir and os.path.isdir(parent):
            self.navigate_to(parent, record=True)

    def navigate_back(self):
        """回退到上一个历史目录。"""
        if self._history_index > 0:
            self._history_index -= 1
            self._current_dir = self._history[self._history_index]
            self.navigated.emit(self._current_dir)
            self._notify_state_changed()

    def _notify_state_changed(self):
        self.can_go_back_changed.emit(self.can_go_back())
        self.can_go_up_changed.emit(self.can_go_up())
