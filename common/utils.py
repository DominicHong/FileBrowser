def format_size(size_bytes: float) -> str:
    """将字节大小转换为人类可读的字符串。"""
    if size_bytes < 0:
        return "未知"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"
