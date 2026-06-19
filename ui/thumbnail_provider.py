"""缩略图提供器：为图片和视频文件生成缩略图，内置缓存。"""

from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF

# 支持的图片格式
IMAGE_EXTENSIONS: set[str] = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".tif", ".ico",
    ".svg", ".svgz", ".jfif", ".pjpeg", ".pjp", ".apng", ".avif", ".heif", ".heic",
}

# 支持的视频格式
VIDEO_EXTENSIONS: set[str] = {
    ".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".mpg",
    ".mpeg", ".3gp", ".3g2", ".ogv", ".ts", ".m2ts", ".mts", ".vob", ".divx",
}

# 缩略图尺寸
THUMBNAIL_SIZE = 56


def is_image_file(path: str) -> bool:
    """判断文件是否为支持的图片格式。"""
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def is_video_file(path: str) -> bool:
    """判断文件是否为支持的视频格式。"""
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def is_media_file(path: str) -> bool:
    """判断文件是否为图片或视频。"""
    suffix = Path(path).suffix.lower()
    return suffix in IMAGE_EXTENSIONS or suffix in VIDEO_EXTENSIONS


class ThumbnailProvider:
    """为图片和视频文件按需生成缩略图，内部使用字典缓存已生成的缩略图。"""

    def __init__(self, size: int = THUMBNAIL_SIZE):
        self._size = QSize(size, size)
        self._cache: dict[str, QIcon] = {}

    # ------------------------------------------------------------------
    # 缓存管理
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """清空全部缓存。"""
        self._cache.clear()

    def cache_size(self) -> int:
        """返回当前缓存条目数。"""
        return len(self._cache)

    # ------------------------------------------------------------------
    # 缩略图获取
    # ------------------------------------------------------------------

    def get_thumbnail(self, file_path: str) -> QIcon | None:
        """获取文件的缩略图 QIcon。

        对图片文件返回缩放后的实际图像缩略图；
        对视频文件返回带播放图标的占位缩略图；
        对其他文件返回 None（调用方应使用默认图标）。
        """
        # 命中缓存
        if file_path in self._cache:
            return self._cache[file_path]

        suffix = Path(file_path).suffix.lower()

        if suffix in IMAGE_EXTENSIONS:
            icon = self._create_image_thumbnail(file_path)
        elif suffix in VIDEO_EXTENSIONS:
            icon = self._create_video_placeholder()
        else:
            return None

        if icon is not None:
            self._cache[file_path] = icon
        return icon

    # ------------------------------------------------------------------
    # 内部：图片缩略图
    # ------------------------------------------------------------------

    def _create_image_thumbnail(self, file_path: str) -> QIcon | None:
        """加载图片文件并缩放为缩略图尺寸。"""
        pixmap = QPixmap(file_path)
        if pixmap.isNull():
            return None

        scaled = pixmap.scaled(
            self._size,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        # 将缩略图居中放置在一个固定大小的画布上
        canvas = QPixmap(self._size)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        x = (self._size.width() - scaled.width()) // 2
        y = (self._size.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)
        painter.end()

        return QIcon(canvas)

    # ------------------------------------------------------------------
    # 内部：视频占位缩略图
    # ------------------------------------------------------------------

    def _create_video_placeholder(self) -> QIcon:
        """为视频文件绘制一个深色背景 + 播放三角形的占位图标。"""
        pixmap = QPixmap(self._size)
        pixmap.fill(QColor(45, 45, 48))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)

        w = self._size.width()
        h = self._size.height()

        # 播放三角形
        painter.setBrush(QColor(255, 255, 255, 200))
        painter.setPen(Qt.NoPen)

        tri_w = w * 0.4
        tri_h = h * 0.48
        cx = w / 2.0
        cy = h / 2.0

        triangle = QPolygonF([
            QPointF(cx - tri_w / 2, cy - tri_h / 2),
            QPointF(cx - tri_w / 2, cy + tri_h / 2),
            QPointF(cx + tri_w / 2, cy),
        ])
        painter.drawPolygon(triangle)
        painter.end()

        return QIcon(pixmap)
