"""缩略图提供器：为图片和视频文件生成缩略图，内置缓存，后台提取。

优先通过 Windows Shell 的 IShellItemImageFactory COM 接口获取缩略图
（与 Windows 资源管理器使用完全相同的 API），触发已安装的解码器包
（如 K-Lite Codec Pack）注册的 IThumbnailProvider 处理器；
提取在 QThreadPool 后台线程执行，UI 先显示占位图标，完成后自动刷新。
失败时图片回退到 QPixmap 直接加载，视频保持播放占位图标。
"""

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import (
    QObject,
    QPointF,
    QRunnable,
    QSize,
    QThreadPool,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap, QPolygonF

# ------------------------------------------------------------------
# 支持的媒体格式
# ------------------------------------------------------------------

IMAGE_EXTENSIONS: set[str] = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".tif", ".ico",
    ".svg", ".svgz", ".jfif", ".pjpeg", ".pjp", ".apng", ".avif", ".heif", ".heic",
}

VIDEO_EXTENSIONS: set[str] = {
    ".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".mpg",
    ".mpeg", ".3gp", ".3g2", ".ogv", ".ts", ".m2ts", ".mts", ".vob", ".divx",
}

THUMBNAIL_WIDTH = 160
THUMBNAIL_HEIGHT = 120


# ------------------------------------------------------------------
# 公共判断函数
# ------------------------------------------------------------------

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


# ------------------------------------------------------------------
# Win32 / COM 数据结构
# ------------------------------------------------------------------

class _GUID(ctypes.Structure):
    """COM GUID。"""

    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_uint8 * 8),
    ]


class _SIZE(ctypes.Structure):
    """Win32 SIZE。"""

    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BITMAP(ctypes.Structure):
    """Win32 BITMAP。"""

    _fields_ = [
        ("bmType", wintypes.LONG),
        ("bmWidth", wintypes.LONG),
        ("bmHeight", wintypes.LONG),
        ("bmWidthBytes", wintypes.LONG),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", wintypes.LPVOID),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    """Win32 BITMAPINFOHEADER。"""

    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    """Win32 BITMAPINFO（仅头部，32 位 RGB 无需颜色表）。"""

    _fields_ = [("bmiHeader", _BITMAPINFOHEADER)]


# ------------------------------------------------------------------
# COM 接口 GUID
# ------------------------------------------------------------------

# IID_IShellItemImageFactory: {bcc18b79-ba16-442f-80c4-8a59c30c463b}
_IID_IShellItemImageFactory = _GUID(
    0xBCC18B79, 0xBA16, 0x442F,
    (0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B),
)

# IID_IUnknown: {00000000-0000-0000-C000-000000000046}
_IID_IUnknown = _GUID(
    0x00000000, 0x00000000, 0x00000000,
    (0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46),
)

# IShellItemImageFactory vtable: IUnknown(3) + GetImage(1)
_ISIIF_GETIMAGE = 3

# SIIGBF flags
_SIIGBF_RESIZETOFIT = 0
_SIIGBF_THUMBNAILONLY = 0x00000008


# ------------------------------------------------------------------
# ctypes 函数签名
# ------------------------------------------------------------------

def _setup_shell32_argtypes(shell32) -> None:
    """声明 Shell32 相关函数的参数和返回类型。"""
    shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    shell32.SHCreateItemFromParsingName.restype = ctypes.c_long


def _setup_gdi32_argtypes(gdi32) -> None:
    """声明 GDI32 相关函数的参数和返回类型（支持 64 位句柄）。"""
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL

    gdi32.GetObjectW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
    ]
    gdi32.GetObjectW.restype = ctypes.c_int

    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int


def _setup_user32_argtypes(user32) -> None:
    """声明 User32 相关函数的参数和返回类型（支持 64 位句柄）。"""
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC

    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int


_setup_gdi32_argtypes(ctypes.windll.gdi32)
_setup_user32_argtypes(ctypes.windll.user32)


# ------------------------------------------------------------------
# COM vtable 调用辅助
# ------------------------------------------------------------------

def _com_vtable_call(obj, index: int, restype, argtypes, *args):
    """调用 COM 接口虚函数表中的方法。

    obj      – COM 接口指针（c_void_p）
    index    – 虚函数表索引（QueryInterface=0, AddRef=1, Release=2, …）
    restype  – 返回值类型
    argtypes – 参数类型序列（不含 this，会自动插入）
    """
    vtbl_p = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p)).contents
    vtbl = ctypes.cast(vtbl_p, ctypes.POINTER(ctypes.c_void_p * (index + 1))).contents
    func_p = vtbl[index]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    func = ctypes.cast(func_p, proto)
    return func(obj, *args)


# ------------------------------------------------------------------
# Windows Shell 缩略图提取（IShellItemImageFactory）
# ------------------------------------------------------------------

def _create_shell_image_factory(file_path: str) -> ctypes.c_void_p | None:
    """创建 IShellItemImageFactory*（Windows 资源管理器同款缩略图接口）。"""
    shell32 = ctypes.windll.shell32

    p_factory = ctypes.c_void_p()
    hr = shell32.SHCreateItemFromParsingName(
        file_path,
        None,
        ctypes.addressof(_IID_IShellItemImageFactory),
        ctypes.addressof(p_factory),
    )
    if hr >= 0 and p_factory:
        return p_factory

    # 某些系统/文件直接请求 IShellItemImageFactory 会失败，先拿 IUnknown 再 QI。
    p_unk = ctypes.c_void_p()
    hr = shell32.SHCreateItemFromParsingName(
        file_path,
        None,
        ctypes.addressof(_IID_IUnknown),
        ctypes.addressof(p_unk),
    )
    if hr >= 0 and p_unk:
        p_factory = ctypes.c_void_p()
        qi_hr = _com_vtable_call(
            p_unk,
            0,  # QueryInterface
            ctypes.c_long,
            [ctypes.c_void_p, ctypes.c_void_p],
            ctypes.addressof(_IID_IShellItemImageFactory),
            ctypes.addressof(p_factory),
        )
        _com_vtable_call(p_unk, 2, ctypes.c_ulong, [])  # Release
        if qi_hr >= 0 and p_factory:
            return p_factory

    return None


def _get_windows_shell_hbitmap(
    file_path: str,
    size: int,
    flags: int = _SIIGBF_THUMBNAILONLY,
) -> int:
    """通过 Windows Shell API 获取缩略图 HBITMAP（失败返回 0）。

    使用 IShellItemImageFactory（与 Windows 资源管理器一致），会触发 K-Lite
    等解码器包注册的 IThumbnailProvider 处理器。
    默认只返回真正的缩略图，不返回文件类型图标。
    """
    if sys.platform != "win32":
        return 0

    # Shell API 要求 Windows 风格路径（反斜杠）。
    file_path = os.path.normpath(os.path.abspath(file_path))
    hbm_value = 0

    try:
        ole32 = ctypes.oledll.ole32
        ole32.CoInitialize(None)

        shell32 = ctypes.windll.shell32
        _setup_shell32_argtypes(shell32)

        p_factory = _create_shell_image_factory(file_path)
        if not p_factory:
            return 0

        try:
            hbm = ctypes.c_void_p()
            target_size = _SIZE(size, size)
            hr_gi = _com_vtable_call(
                p_factory,
                _ISIIF_GETIMAGE,
                ctypes.c_long,
                [_SIZE, ctypes.c_uint32, ctypes.c_void_p],
                target_size,
                flags,
                ctypes.byref(hbm),
            )
            hbm_value = int(hbm.value or 0)
            if hr_gi < 0 and hbm_value:
                ctypes.windll.gdi32.DeleteObject(hbm_value)
                hbm_value = 0
        finally:
            _com_vtable_call(p_factory, 2, ctypes.c_ulong, [])  # Release
    except Exception:
        pass
    finally:
        try:
            ctypes.oledll.ole32.CoUninitialize()
        except Exception:
            pass

    return hbm_value


# ------------------------------------------------------------------
# HBITMAP -> QPixmap
# ------------------------------------------------------------------

def _hbitmap_to_qpixmap(
    hbm: int,
    target_size: int,
    has_alpha: bool = False,
) -> QPixmap | None:
    """将 Win32 HBITMAP 转换为 QPixmap。

    has_alpha=True 时保留 Alpha 通道；否则手动将所有像素设为不透明。
    """
    try:
        bm = _BITMAP()
        ctypes.windll.gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm))

        w = bm.bmWidth
        h = bm.bmHeight
        if w <= 0 or h <= 0:
            return None

        bi = _BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h  # top-down
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        bi.bmiHeader.biCompression = 0  # BI_RGB

        buf = (ctypes.c_ubyte * (w * h * 4))()
        hdc_screen = ctypes.windll.user32.GetDC(0)
        rows = ctypes.windll.gdi32.GetDIBits(
            hdc_screen, hbm, 0, h, buf, ctypes.byref(bi), 0
        )
        ctypes.windll.user32.ReleaseDC(0, hdc_screen)

        if rows == 0:
            return None

        # 默认将 Alpha 通道设为不透明（适合从 Shell 获取的缩略图）。
        if not has_alpha:
            data = bytearray(buf)
            for i in range(3, len(data), 4):
                data[i] = 255
            img_data = bytes(data)
        else:
            img_data = bytes(buf)

        img = QImage(img_data, w, h, w * 4, QImage.Format_ARGB32)
        pixmap = QPixmap.fromImage(img)
        if pixmap.isNull():
            return None

        return pixmap.scaled(
            target_size,
            target_size,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
    except Exception:
        return None


# ------------------------------------------------------------------
# 异步缩略图提取任务
# ------------------------------------------------------------------

class _ThumbnailTask(QRunnable):
    """在后台线程中调用 IShellItemImageFactory 提取 HBITMAP。"""

    def __init__(self, provider: "ThumbnailProvider", file_path: str, size: int):
        super().__init__()
        self._provider = provider
        self._file_path = file_path
        self._size = size
        self.setAutoDelete(True)

    def run(self) -> None:
        hbm = 0
        try:
            hbm = _get_windows_shell_hbitmap(self._file_path, self._size)
        finally:
            # 将结果发回主线程；hbm 所有权随之转移给主线程槽函数
            self._provider._thumbnail_extracted.emit(self._file_path, hbm)


# ------------------------------------------------------------------
# ThumbnailProvider
# ------------------------------------------------------------------

class ThumbnailProvider(QObject):
    """为图片和视频文件按需生成缩略图，内置缓存，后台提取。

    Windows Shell 的缩略图提取可能耗时（尤其是视频首帧），因此提取过程
    放到 QThreadPool 后台线程。UI 先拿到占位/默认图标，提取完成后通过
    `thumbnail_loaded` 信号通知调用方刷新对应行。
    """

    thumbnail_loaded = Signal(str)
    _thumbnail_extracted = Signal(str, object)

    def __init__(
        self,
        width: int = THUMBNAIL_WIDTH,
        height: int = THUMBNAIL_HEIGHT,
        parent=None,
    ):
        super().__init__(parent)
        self._size = QSize(width, height)
        self._cache: dict[str, QIcon] = {}
        self._pending: set[str] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._video_placeholder = self._create_video_placeholder()

        self._thumbnail_extracted.connect(self._on_thumbnail_extracted)

    # ------------------------------------------------------------------
    # 缓存管理
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """清空全部缓存与待处理队列。"""
        self._cache.clear()
        self._pending.clear()

    def cache_size(self) -> int:
        """返回当前缓存条目数。"""
        return len(self._cache)

    # ------------------------------------------------------------------
    # 缩略图获取
    # ------------------------------------------------------------------

    def get_thumbnail(self, file_path: str) -> QIcon | None:
        """获取文件的缩略图 QIcon。

        已缓存 → 直接返回；
        图片 → 立即返回 None（调用方显示默认图标），后台提取完成后刷新；
        视频 → 立即返回播放占位图标，后台提取完成后刷新为真实帧；
        其他 → None。
        """
        if file_path in self._cache:
            return self._cache[file_path]

        suffix = Path(file_path).suffix.lower()
        if suffix in IMAGE_EXTENSIONS:
            self._start_extraction(file_path)
            return None
        if suffix in VIDEO_EXTENSIONS:
            self._start_extraction(file_path)
            return self._video_placeholder

        return None

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _start_extraction(self, file_path: str) -> None:
        """为指定路径启动后台提取任务。"""
        if file_path in self._pending:
            return
        self._pending.add(file_path)
        self._pool.start(_ThumbnailTask(self, file_path, self._size.width()))

    def _on_thumbnail_extracted(self, file_path: str, hbm: object) -> None:
        """后台线程返回 HBITMAP 后在主线程执行。"""
        if file_path not in self._pending:
            # 目录已切换或缓存被清空，丢弃旧结果
            if hbm:
                ctypes.windll.gdi32.DeleteObject(int(hbm))
            return
        self._pending.remove(file_path)

        hbm_int = int(hbm) if hbm else 0
        pixmap = None
        if hbm_int:
            try:
                pixmap = _hbitmap_to_qpixmap(hbm_int, self._size.width())
            finally:
                ctypes.windll.gdi32.DeleteObject(hbm_int)

        suffix = Path(file_path).suffix.lower()
        if pixmap is None and suffix in IMAGE_EXTENSIONS:
            # Shell 提取失败时，图片直接回退到 QPixmap 加载
            pixmap = QPixmap(file_path)
            if not pixmap.isNull():
                pixmap = pixmap.scaled(
                    self._size,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )

        if pixmap is not None:
            self._cache[file_path] = self._center_on_canvas(pixmap)
            self.thumbnail_loaded.emit(file_path)

    def _center_on_canvas(self, pixmap: QPixmap) -> QIcon:
        """将 pixmap 居中放置在缩略图尺寸的透明画布上。"""
        canvas = QPixmap(self._size)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        x = (self._size.width() - pixmap.width()) // 2
        y = (self._size.height() - pixmap.height()) // 2
        painter.drawPixmap(x, y, pixmap)
        painter.end()
        return QIcon(canvas)

    def _create_video_placeholder(self) -> QIcon:
        """深色背景 + 白色播放三角形占位图标。"""
        pixmap = QPixmap(self._size)
        pixmap.fill(QColor(45, 45, 48))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)

        painter.setBrush(QColor(255, 255, 255, 200))
        painter.setPen(Qt.NoPen)

        w = self._size.width()
        h = self._size.height()
        tri_w = w * 0.40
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
