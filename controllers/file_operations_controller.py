"""文件操作控制器：封装新建、删除、重命名、在资源管理器中打开等操作。"""

import os
import subprocess
from pathlib import Path

from send2trash import send2trash
from PySide6.QtCore import QEvent, QObject, Signal
from PySide6.QtWidgets import (
    QInputDialog,
    QMessageBox,
)


class FileOperationsController(QObject):
    """负责文件/目录的增删改及外部程序调用。"""

    refresh_requested = Signal()
    """操作完成后请求刷新视图。"""

    def __init__(self, model, tree, table, dir_proxy, table_proxy, parent_widget, parent=None):
        super().__init__(parent)
        self._model = model
        self._tree = tree
        self._table = table
        self._dir_proxy = dir_proxy
        self._table_proxy = table_proxy
        self._parent_widget = parent_widget
        self._last_active_view = table

        for view in (self._tree, self._table):
            view.installEventFilter(self)
            view.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.FocusIn, QEvent.MouseButtonPress):
            if obj in (self._tree, self._tree.viewport()):
                self._last_active_view = self._tree
            elif obj in (self._table, self._table.viewport()):
                self._last_active_view = self._table
        return super().eventFilter(obj, event)

    def new_folder(self):
        """在当前父目录下新建文件夹。"""
        parent = self._current_parent_index()
        name, ok = QInputDialog.getText(self._parent_widget, "新建文件夹", "文件夹名称:")
        if not ok or not name:
            return
        new_index = self._model.mkdir(parent, name)
        if not new_index.isValid():
            QMessageBox.warning(self._parent_widget, "错误", "无法创建文件夹，可能名称已存在或无权限。")

    def new_file(self):
        """在当前父目录下新建空文件。"""
        parent = self._current_parent_index()
        parent_path = self._model.filePath(parent)
        name, ok = QInputDialog.getText(self._parent_widget, "新建文件", "文件名称（含扩展名）:")
        if not ok or not name:
            return
        file_path = Path(parent_path) / name
        try:
            file_path.touch(exist_ok=False)
            self._model.refresh(parent)
            self.refresh_requested.emit()
        except Exception as e:
            QMessageBox.warning(self._parent_widget, "错误", f"创建文件失败：{e}")

    def delete(self):
        """将选中的项目移至回收站。"""
        selected = self._selected_source_indexes()
        if not selected:
            return
        paths = [self._model.filePath(idx) for idx in selected]
        names = "\n".join(Path(p).name for p in paths)
        reply = QMessageBox.question(
            self._parent_widget,
            "确认删除",
            f"将以下项目移至回收站？\n{names}",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        failed = []
        for path in paths:
            try:
                send2trash(os.path.normpath(path))
            except Exception as e:
                failed.append(f"{path}: {e}")
        self._model.refresh()
        if failed:
            QMessageBox.warning(self._parent_widget, "删除失败", "\n".join(failed))
        self.refresh_requested.emit()

    def rename(self):
        """重命名当前选中的单个项目。"""
        index = self._current_single_index()
        if not index.isValid():
            return
        if self._tree.hasFocus():
            self._tree.edit(self._dir_proxy.mapFromSource(index))
        else:
            self._table.edit(self._table_proxy.mapFromSource(index))

    def show_in_explorer(self):
        """在 Windows 资源管理器中打开或选中项目。"""
        index = self._current_single_index()
        if not index.isValid():
            return
        path = self._model.filePath(index)
        if os.path.isdir(path):
            os.startfile(path)
        else:
            subprocess.run(["explorer", "/select,", os.path.normpath(path)])

    def _current_parent_index(self):
        """获取当前应作为操作目标的父目录索引。"""
        index = self._tree.currentIndex()
        if not index.isValid():
            index = self._model.index(self._model.rootPath())
        else:
            index = self._dir_proxy.mapToSource(index)
        if not self._model.isDir(index):
            index = index.parent()
        return index

    def _selected_source_indexes(self):
        """获取最后激活视图中选中的源模型索引列表（取第一列）。"""
        if self._last_active_view is self._tree:
            indexes = list(self._tree.selectionModel().selectedIndexes())
            proxy = self._dir_proxy
        else:
            indexes = list(self._table.selectionModel().selectedIndexes())
            proxy = self._table_proxy

        seen = set()
        result = []
        for idx in indexes:
            if idx.column() != 0:
                continue
            source = proxy.mapToSource(idx)
            key = (source.row(), source.parent())
            if key not in seen:
                seen.add(key)
                result.append(source)
        return result

    def _current_single_index(self):
        """获取当前选中的单个源模型索引，优先使用树视图。"""
        index = self._tree.currentIndex()
        if index.isValid():
            return self._dir_proxy.mapToSource(index)
        index = self._table.currentIndex()
        if index.isValid():
            return self._table_proxy.mapToSource(index)
        return index
