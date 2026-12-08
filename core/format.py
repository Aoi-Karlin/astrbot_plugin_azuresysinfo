"""数值与文本格式化工具，图片卡片和纯文本报告共用。"""

from __future__ import annotations

from datetime import datetime

GIB = 1024**3
MIB = 1024**2
KIB = 1024


def human_bytes(num: float, precision: int = 1) -> str:
    """字节数转可读文本，例如 ``12.4 GB``。"""
    num = float(num or 0)
    for unit, factor in (("TB", GIB * 1024), ("GB", GIB), ("MB", MIB), ("KB", KIB)):
        if num >= factor:
            return f"{num / factor:.{precision}f} {unit}"
    return f"{num:.0f} B"


def human_speed(bytes_per_sec: float) -> str:
    """网络/磁盘速率，例如 ``1.2 MB/s``。"""
    return f"{human_bytes(bytes_per_sec)}/s"


def human_duration(seconds: float, compact: bool = False) -> str:
    """时长转中文描述。

    Args:
        seconds: 秒数。
        compact: True 时输出 ``3天4时`` 这种紧凑形式，适合图片卡片。
    """
    seconds = int(max(0, seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if compact:
        if days:
            return f"{days}天{hours}时" if hours else f"{days}天"
        if hours:
            return f"{hours}时{minutes}分" if minutes else f"{hours}时"
        if minutes:
            return f"{minutes}分{secs}秒" if secs else f"{minutes}分"
        return f"{secs}秒"
    parts: list[str] = []
    if days:
        parts.append(f"{days} 天")
    if hours or days:
        parts.append(f"{hours} 小时")
    if minutes and not days:
        parts.append(f"{minutes} 分")
    if not parts:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


def human_time(moment: datetime, with_year: bool = False) -> str:
    """时间戳转 ``11-05 08:12`` 这样的短文本。"""
    return moment.strftime("%Y-%m-%d %H:%M" if with_year else "%m-%d %H:%M")


def plain_bar(percent: float, width: int = 18) -> str:
    """纯文本进度条。"""
    percent = max(0.0, min(100.0, float(percent or 0)))
    filled = round(width * percent / 100)
    return "█" * filled + "░" * (width - filled)


def percent_text(percent: float) -> str:
    """统一保留一位小数的百分比。"""
    return f"{max(0.0, float(percent or 0)):.1f}%"


def trim_middle(text: str, limit: int) -> str:
    """过长文本截断，保留结尾，用于进程名之类。"""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"
