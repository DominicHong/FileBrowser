import os
from pathlib import Path

from PySide6.QtCore import QModelIndex, QSize, QSortFilterProxyModel, Qt
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFileSystemModel,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QTableView,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ui.chart_widget import ChartWidget
from ui.thumbnail_provider import (
    THUMBNAIL_HEIGHT,
    THUMBNAIL_WIDTH,
    ThumbnailProvider,
    is_media_file,
)
from common.config import load_config, save_config
from common.constants import (
    RIGHT_SPLITTER_BOTTOM_SIZE,
    RIGHT_SPLITTER_TOP_SIZE,
    SPLITTER_LEFT_SIZE,
    SPLITTER_RIGHT_SIZE,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
)
from controllers.file_operations_controller import FileOperationsController
from controllers.navigation_controller import NavigationController
from services.scanner_service import ScannerService
from common.utils import format_size


class FileBrowserFileSystemModel(QFileSystemModel):
    """扩展 QFileSystemModel，为目录显示扫描得到的大小，为媒体文件提供缩略图。"""

    def __init__(self, thumbnail_provider: ThumbnailProvider = None, parent=None):
        super().__init__(parent)
        self._dir_sizes = {}  # Path -> int (bytes)
        self._thumbnail_provider = thumbnail_provider
        if self._thumbnail_provider is not None:
            self._thumbnail_provider.thumbnail_loaded.connect(
                self._on_thumbnail_loaded
            )

    # ------------------------------------------------------------------
    # 目录大小
    # ------------------------------------------------------------------

    def set_dir_sizes(self, parent_path: str, sizes: dict):
        """缓存某个目录下子目录的大小，并刷新 Size 列显示。"""
        parent = Path(parent_path)
        for name, size in sizes.items():
            self._dir_sizes[parent / name] = size

        parent_index = self.index(parent_path)
        if parent_index.isValid():
            row_count = self.rowCount(parent_index)
            if row_count > 0:
                top_left = self.index(0, 1, parent_index)
                bottom_right = self.index(row_count - 1, 1, parent_index)
                self.dataChanged.emit(top_left, bottom_right, [Qt.DisplayRole])

    # ------------------------------------------------------------------
    # data() 重写
    # ------------------------------------------------------------------

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return super().data(index, role)

        # Size 列：统一以 GB 为单位显示
        if index.column() == 1:
            if role == Qt.DisplayRole:
                if self.isDir(index):
                    size = self._dir_sizes.get(Path(self.filePath(index)))
                    return format_size(size, unit="GB") if size is not None else "--"
                size = self.size(index)
                return format_size(size, unit="GB")
            if role == Qt.TextAlignmentRole:
                return Qt.AlignRight | Qt.AlignVCenter

        # Name 列：为图片/视频文件提供缩略图（目录保持默认文件夹图标）
        if (
            role == Qt.DecorationRole
            and index.column() == 0
            and not self.isDir(index)
            and self._thumbnail_provider is not None
        ):
            file_path = self.filePath(index)
            if is_media_file(file_path):
                thumbnail = self._thumbnail_provider.get_thumbnail(file_path)
                if thumbnail is not None:
                    return thumbnail

        return super().data(index, role)

    def size(self, index):
        if index.isValid() and self.isDir(index):
            return self._dir_sizes.get(Path(self.filePath(index)), 0)
        return super().size(index)

    def refresh(self, index: QModelIndex = QModelIndex()):
        """PySide6 未暴露 QFileSystemModel::refresh，通过重新设置 rootPath 触发刷新。"""
        self.setRootPath(self.rootPath())

    def _on_thumbnail_loaded(self, file_path: str) -> None:
        """缩略图后台提取完成，刷新对应行的图标列。"""
        idx = self.index(file_path, 0)
        if idx.isValid():
            self.dataChanged.emit(idx, idx, [Qt.DecorationRole])


class DirFirstSortProxyModel(QSortFilterProxyModel):
    """Proxy model that always sorts directories before files."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDynamicSortFilter(True)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        source = self.sourceModel()
        if source is None:
            return super().lessThan(left, right)
        left_is_dir = source.isDir(left)
        right_is_dir = source.isDir(right)
        if left_is_dir != right_is_dir:
            # 降序时 Qt 会取反比较结果，这里要始终保证文件夹在前
            if self.sortOrder() == Qt.DescendingOrder:
                return right_is_dir
            return left_is_dir

        # Size 列使用实际字节数排序，而不是格式化后的字符串
        if left.column() == 1 and right.column() == 1:
            left_size = source.size(left)
            right_size = source.size(right)
            if left_size != right_size:
                return left_size < right_size

        return super().lessThan(left, right)


class MainWindow(QMainWindow):
    def __init__(self, startup_dir: str = None):
        super().__init__()
        self.setWindowTitle("FileBrowser")
        self.setWindowIcon(QIcon(str(Path(__file__).parent.parent / "assets" / "tiger.png")))
        self.resize(WINDOW_WIDTH, WINDOW_HEIGHT)

        self._navigating = False

        # 文件系统模型
        self._thumbnail_provider = ThumbnailProvider()
        self.model = FileBrowserFileSystemModel(self._thumbnail_provider, self)
        self.model.setReadOnly(False)
        self.model.setNameFilterDisables(False)

        # 左侧当前目录标签
        self.current_path_label = QLabel()
        self.current_path_label.setWordWrap(True)

        # 左侧目录树（通过代理模型实现目录排在文件前面）
        self.dir_proxy = DirFirstSortProxyModel(self)
        self.dir_proxy.setSourceModel(self.model)
        self.tree = QTreeView()
        self.tree.setModel(self.dir_proxy)
        self.tree.hideColumn(1)
        self.tree.hideColumn(2)
        self.tree.hideColumn(3)
        self.tree.setSortingEnabled(True)
        self.tree.setDragDropMode(QTreeView.DragDrop)
        self.tree.setDefaultDropAction(Qt.MoveAction)
        self.tree.setSelectionMode(QTreeView.SingleSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_context_menu)

        # 右侧文件列表（通过代理模型实现目录排在文件前面）
        self.table_proxy = DirFirstSortProxyModel(self)
        self.table_proxy.setSourceModel(self.model)

        self.table = QTableView()
        self.table.setModel(self.table_proxy)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(THUMBNAIL_HEIGHT)
        self.table.setIconSize(QSize(THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT))
        self.table.setColumnWidth(0, THUMBNAIL_WIDTH + 100)
        self.table.setDragDropMode(QTableView.DragDrop)
        self.table.setDefaultDropAction(Qt.MoveAction)
        self.table.setSelectionMode(QTableView.ExtendedSelection)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        self.table.doubleClicked.connect(self._on_table_double_clicked)
        self.tree.doubleClicked.connect(self._on_tree_double_clicked)

        # 初始排序：目录在前，文件在后
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.table.sortByColumn(0, Qt.AscendingOrder)

        # 图表
        self.pie_chart = ChartWidget(title="子目录大小占比", chart_type="pie")
        self.bar_chart = ChartWidget(title="文件类型大小 (MB)", chart_type="bar")

        charts_container = QWidget()
        charts_layout = QHBoxLayout(charts_container)
        charts_layout.setContentsMargins(0, 0, 0, 0)
        charts_layout.addWidget(self.pie_chart)
        charts_layout.addWidget(self.bar_chart)

        right_splitter = QSplitter(Qt.Vertical)
        right_splitter.addWidget(self.table)
        right_splitter.addWidget(charts_container)
        right_splitter.setSizes([RIGHT_SPLITTER_TOP_SIZE, RIGHT_SPLITTER_BOTTOM_SIZE])

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(2)
        left_layout.addWidget(self.current_path_label)
        left_layout.addWidget(self.tree)

        main_splitter = QSplitter(Qt.Horizontal)
        main_splitter.addWidget(left_widget)
        main_splitter.addWidget(right_splitter)
        main_splitter.setSizes([SPLITTER_LEFT_SIZE, SPLITTER_RIGHT_SIZE])

        self.setCentralWidget(main_splitter)

        # 状态栏
        self.status_path = QLabel("准备就绪")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        self.status_total = QLabel()
        self.status_count = QLabel()

        status = self.statusBar()
        status.addWidget(self.status_path, 1)
        status.addWidget(self.progress)
        status.addWidget(self.status_total)
        status.addWidget(self.status_count)

        # 控制器与服务（必须在创建动作前初始化）
        self._navigation = NavigationController(startup_dir, self)
        self.model.setRootPath("")
        self.tree.setRootIndex(QModelIndex())

        self._scanner = ScannerService(self)
        self._file_ops = FileOperationsController(
            model=self.model,
            tree=self.tree,
            table=self.table,
            dir_proxy=self.dir_proxy,
            table_proxy=self.table_proxy,
            parent_widget=self,
            parent=self,
        )

        # 工具栏与菜单
        self._create_actions()
        self._create_toolbar()

        self._wire_signals()

        # 初始导航
        self._on_navigated(self._navigation.current_dir())

    def _create_actions(self):
        self.open_action = QAction("打开目录(&O)", self)
        self.open_action.setShortcut(QKeySequence.Open)
        self.open_action.triggered.connect(self._choose_directory)

        self.up_action = QAction("上一级目录(&U)", self)
        self.up_action.setShortcut("Alt+Up")
        self.up_action.triggered.connect(self._navigation.navigate_up)

        self.back_action = QAction("回退(&B)", self)
        self.back_action.setShortcut("Alt+Left")
        self.back_action.triggered.connect(self._navigation.navigate_back)

        self.refresh_action = QAction("刷新(&R)", self)
        self.refresh_action.setShortcut(QKeySequence.Refresh)
        self.refresh_action.triggered.connect(self._refresh)

        self.new_folder_action = QAction("新建文件夹(&F)", self)
        self.new_folder_action.setShortcut("Ctrl+Shift+N")
        self.new_folder_action.triggered.connect(self._file_ops.new_folder)

        self.new_file_action = QAction("新建文件(&N)", self)
        self.new_file_action.setShortcut("Ctrl+N")
        self.new_file_action.triggered.connect(self._file_ops.new_file)

        self.delete_action = QAction("删除(&D)", self)
        self.delete_action.setShortcut(QKeySequence.Delete)
        self.delete_action.triggered.connect(self._file_ops.delete)

        self.rename_action = QAction("重命名(&M)", self)
        self.rename_action.setShortcut("F2")
        self.rename_action.triggered.connect(self._file_ops.rename)

        self.show_action = QAction("在资源管理器中打开(&E)", self)
        self.show_action.triggered.connect(self._file_ops.show_in_explorer)

        self.set_startup_dir_action = QAction("设置默认启动目录(&S)", self)
        self.set_startup_dir_action.triggered.connect(self._set_startup_directory)

    def _create_toolbar(self):
        toolbar = self.addToolBar("工具栏")
        toolbar.addAction(self.open_action)
        toolbar.addAction(self.up_action)
        toolbar.addAction(self.back_action)
        toolbar.addAction(self.refresh_action)
        toolbar.addAction(self.set_startup_dir_action)
        toolbar.addSeparator()
        toolbar.addAction(self.new_folder_action)
        toolbar.addAction(self.new_file_action)
        toolbar.addSeparator()
        toolbar.addAction(self.show_action)

    def _wire_signals(self):
        self._navigation.navigated.connect(self._on_navigated)
        self._navigation.can_go_back_changed.connect(self.back_action.setEnabled)
        self._navigation.can_go_up_changed.connect(self.up_action.setEnabled)

        self._scanner.progress.connect(self._on_scan_progress)
        self._scanner.finished.connect(self._on_scan_finished)
        self._scanner.error.connect(self._on_scan_error)

        self._file_ops.refresh_requested.connect(self._refresh)


        # 初始化动作状态
        self.back_action.setEnabled(self._navigation.can_go_back())
        self.up_action.setEnabled(self._navigation.can_go_up())

    def _show_tree_context_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(self.new_folder_action)
        menu.addAction(self.new_file_action)
        menu.addSeparator()
        menu.addAction(self.rename_action)
        menu.addAction(self.delete_action)
        menu.addSeparator()
        menu.addAction(self.show_action)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _show_table_context_menu(self, pos):
        menu = QMenu(self)
        menu.addAction(self.open_action)
        menu.addSeparator()
        menu.addAction(self.rename_action)
        menu.addAction(self.delete_action)
        menu.addSeparator()
        menu.addAction(self.show_action)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _on_tree_double_clicked(self, index):
        if not index.isValid() or self._navigating:
            return
        source_index = self.dir_proxy.mapToSource(index)
        if self.model.isDir(source_index):
            self._navigation.navigate_to(self.model.filePath(source_index), record=True)
        else:
            self._navigation.navigate_to(self.model.filePath(source_index.parent()), record=True)

    def _choose_directory(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择目录", self._navigation.current_dir()
        )
        if not path:
            return
        self._navigation.navigate_to(path, record=True)

    def _set_startup_directory(self):
        """让用户选择并保存默认启动目录。"""
        current = self._navigation.current_dir()
        path = QFileDialog.getExistingDirectory(self, "设置默认启动目录", current)
        if not path:
            return
        if not os.path.isdir(path):
            QMessageBox.warning(self, "错误", "所选路径不存在或不是目录。")
            return
        cfg = load_config()
        cfg["startup_dir"] = path
        save_config(cfg)
        QMessageBox.information(self, "已保存", f"默认启动目录已设为：\n{path}")

    def _refresh(self):
        current_dir = self._navigation.current_dir()
        index = self.model.index(current_dir)
        self.model.refresh(index)
        self.status_path.setText(f"扫描: {current_dir}")
        self.progress.show()
        self._scanner.scan(current_dir)

    def _on_navigated(self, path: str):
        self.current_path_label.setText(f"当前目录：{path}")

        # 清空旧目录的缩略图缓存，避免内存膨胀
        self._thumbnail_provider.clear()

        self._navigating = True
        try:
            index = self.model.index(path)
            self.table.setRootIndex(self.table_proxy.mapFromSource(index))

            proxy_tree_index = self.dir_proxy.mapFromSource(index)
            parent = proxy_tree_index.parent()
            while parent.isValid():
                self.tree.expand(parent)
                parent = parent.parent()
            self.tree.setCurrentIndex(proxy_tree_index)
            self.tree.expand(proxy_tree_index)
            self.tree.scrollTo(proxy_tree_index)
        finally:
            self._navigating = False

        self.status_path.setText(f"扫描: {path}")
        self.progress.show()
        self.status_total.clear()
        self.status_count.clear()
        self.pie_chart.set_data({})
        self.bar_chart.set_data({})

        self._scanner.scan(path)

    def _on_table_double_clicked(self, index):
        if not index.isValid():
            return
        source_index = self.table_proxy.mapToSource(index)
        path = self.model.filePath(source_index)
        if self.model.isDir(source_index):
            self._navigation.navigate_to(path, record=True)
        else:
            os.startfile(path)

    def _on_scan_progress(self, current_path: str):
        self.status_path.setText(f"正在扫描: {current_path}")

    def _on_scan_finished(self, result: dict):
        self.progress.hide()
        total = result.get("total", 0)
        files = result.get("files", 0)
        dirs = result.get("dirs", 0)
        self.status_total.setText(f"总大小: {format_size(total)}")
        self.status_count.setText(f"文件: {files}  文件夹: {dirs}")
        self.status_path.setText(self._navigation.current_dir())
        self.model.set_dir_sizes(self._navigation.current_dir(), result.get("children", {}))
        self.pie_chart.set_data(result.get("children", {}))
        self.bar_chart.set_data(result.get("extensions", {}))

    def _on_scan_error(self, message: str):
        self.progress.hide()
        self.status_path.setText(f"扫描出错: {message}")

    def closeEvent(self, event):
        self._scanner.shutdown()
        event.accept()


if __name__ == "__main__":
    import sys

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
