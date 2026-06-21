def format_size(size_bytes: float, unit: str = None) -> str:
    """将字节大小转换为人类可读的字符串。unit 为 None 时自动选择单位。"""
    if size_bytes is None or size_bytes < 0:
        return "未知"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    if unit is not None:
        unit_index = units.index(unit)
        return f"{size_bytes / (1024.0 ** unit_index):.2f} {unit}"
    for u in units[:-1]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {u}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"
