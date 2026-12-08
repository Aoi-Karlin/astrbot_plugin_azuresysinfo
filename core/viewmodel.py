"""把采样快照转成 HTML 模板需要的展示数据。"""

from __future__ import annotations

import math
from datetime import datetime

from .collector import Snapshot
from .format import (
    human_bytes,
    human_duration,
    human_speed,
    human_time,
    trim_middle,
)

#: 指标正常状态的主色（渐变起止）。
PALETTE = {
    "cpu": ("#63d8ff", "#b3f0ff"),
    "mem": ("#ffc46b", "#ffe4b8"),
    "disk": ("#3ddc97", "#b6f7dc"),
    "ok": ("#57e3a6", "#b6f7dc"),
    "net-down": ("#63d8ff", "#b3f0ff"),
    "net-up": ("#a78bfa", "#ded1ff"),
    "uptime": ("#ffc46b", "#ffe6bd"),
    "bot": ("#ff8fb3", "#ffd0dd"),
}

WARN = ("#ffc46b", "#ffe6bd")
DANGER = ("#ff7a93", "#ffc4cf")

#: 环形仪表半径（viewBox 140x140 内）。
RING_RADIUS = 58
RING_CIRCUMFERENCE = round(2 * math.pi * RING_RADIUS, 2)


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, float(value or 0)))


def level_color(percent: float, base: str) -> tuple[str, str]:
    """按占用率返回渐变配色。"""
    if percent >= 88:
        return DANGER
    if percent >= 70:
        return WARN
    return PALETTE.get(base, PALETTE["cpu"])


def _weekday(moment: datetime) -> str:
    return "周" + "一二三四五六日"[moment.weekday()]


def _polyline(points: list[tuple[float, float]], width: int, height: int) -> str:
    """把 0-100 的历史值映射成 SVG 路径。"""
    if not points:
        return ""
    count = len(points)
    step = width / max(1, count - 1)
    parts: list[str] = []
    for index, (_, value) in enumerate(points):
        x = round(index * step, 1)
        y = round(height - _clamp(value) / 100 * height, 1)
        parts.append(f"{'M' if index == 0 else 'L'} {x} {y}")
    return " ".join(parts)


def _area_path(points: list[tuple[float, float]], width: int, height: int) -> str:
    if len(points) < 2:
        return ""
    line = _polyline(points, width, height)
    return f"{line} L {width} {height} L 0 {height} Z"


def build_context(
    snapshot: Snapshot,
    detail: bool,
    *,
    theme: str,
    bg_uri: str,
    bg_position: str = "center",
    width: int = 1080,
    accent: str = "#63d8ff",
    show_ip: bool = False,
    show_processes: bool = True,
    version: str = "1.0.0",
    hostname_override: str = "",
) -> dict:
    """组装 Jinja2 模板上下文。"""
    cpu = _clamp(snapshot.cpu_percent)
    mem = _clamp(snapshot.mem_percent)
    system_disk = snapshot.system_disk
    disk_pct = _clamp(system_disk.percent) if system_disk else 0.0

    cpu_colors = level_color(cpu, "cpu")
    mem_colors = level_color(mem, "mem")
    disk_colors = level_color(disk_pct, "disk")

    def gauge(label: str, percent: float, colors: tuple[str, str], primary: str, secondary: str) -> dict:
        # 占用率接近 0 时也留一小段弧，否则环看起来像没渲染出来
        visual = max(percent, 1.5)
        return {
            "label": label,
            "percent": round(percent, 1),
            "display": f"{percent:.1f}",
            "circumference": RING_CIRCUMFERENCE,
            "dash_offset": round(RING_CIRCUMFERENCE * (1 - visual / 100), 2),
            "color": colors[0],
            "color2": colors[1],
            "primary": primary,
            "secondary": secondary,
        }

    cpu_note_parts: list[str] = []
    if snapshot.cpu_freq:
        cpu_note_parts.append(f"{snapshot.cpu_freq / 1000:.2f} GHz")
    if snapshot.cpu_temp:
        cpu_note_parts.append(f"{snapshot.cpu_temp:.0f}°C")
    if snapshot.load_avg:
        cpu_note_parts.append(f"负载 {snapshot.load_avg[0]:.2f}")

    gauges = [
        gauge(
            "CPU",
            cpu,
            cpu_colors,
            f"{snapshot.cpu_cores} 核 / {snapshot.cpu_threads} 线程",
            " · ".join(cpu_note_parts) or "实时占用",
        ),
        gauge(
            "内存",
            mem,
            mem_colors,
            f"{human_bytes(snapshot.mem_used)} / {human_bytes(snapshot.mem_total)}",
            f"可用 {human_bytes(snapshot.mem_available)}",
        ),
        gauge(
            "磁盘",
            disk_pct,
            disk_colors,
            (
                f"{system_disk.label} {human_bytes(system_disk.used)} / {human_bytes(system_disk.total)}"
                if system_disk
                else "无可用分区"
            ),
            (
                f"剩余 {human_bytes(system_disk.free)} · {len(snapshot.disks)} 个分区"
                if system_disk
                else ""
            ),
        ),
    ]

    stats = [
        {
            "label": "网络下行",
            "value": human_speed(snapshot.net_down_speed),
            "sub": f"累计 {human_bytes(snapshot.net_recv_total)}",
            "color": PALETTE["net-down"][0],
        },
        {
            "label": "网络上行",
            "value": human_speed(snapshot.net_up_speed),
            "sub": f"累计 {human_bytes(snapshot.net_sent_total)}",
            "color": PALETTE["net-up"][0],
        },
        {
            "label": "运行时长",
            "value": human_duration(snapshot.uptime, compact=True),
            "sub": f"开机 {human_time(snapshot.boot_time)}",
            "color": PALETTE["uptime"][0],
        },
        {
            "label": "AstrBot 进程",
            "value": human_bytes(snapshot.astrbot_mem),
            "sub": f"PID {snapshot.astrbot_pid} · CPU {snapshot.astrbot_cpu:.1f}%",
            "color": PALETTE["bot"][0],
        },
    ]

    disks = []
    for part in snapshot.disks:
        colors = level_color(part.percent, "disk")
        disks.append(
            {
                "label": part.label,
                "percent": round(_clamp(part.percent), 1),
                "color": colors[0],
                "color2": colors[1],
            }
        )

    swap = None
    if snapshot.swap_total:
        swap_pct = _clamp(snapshot.swap_percent)
        swap_colors = level_color(swap_pct, "disk")
        swap = {
            "label": "Swap",
            "percent": round(swap_pct, 1),
            "color": swap_colors[0],
            "color2": swap_colors[1],
        }

    shown_cores = snapshot.cpu_per_core[:16]
    cores = [
        {
            "index": index,
            "percent": round(_clamp(percent)),
            "color": level_color(percent, "cpu")[0],
            "color2": level_color(percent, "cpu")[1],
        }
        for index, percent in enumerate(shown_cores)
    ]

    processes = []
    if show_processes:
        for proc in snapshot.processes:
            processes.append(
                {
                    "name": trim_middle(proc.name, 18),
                    "memory": human_bytes(proc.memory),
                    "cpu": f"{proc.cpu_percent:.1f}",
                }
            )

    sysinfo = [
        {"label": "架构", "value": snapshot.arch},
        {
            "label": "负载",
            "value": (
                " / ".join(f"{value:.2f}" for value in snapshot.load_avg)
                if snapshot.load_avg
                else "—"
            ),
        },
        {
            "label": "IP 地址",
            "value": " · ".join(snapshot.ip_addresses) if (show_ip and snapshot.ip_addresses) else "已隐藏",
        },
        {"label": "开机", "value": human_time(snapshot.boot_time, with_year=True)},
        {
            "label": "交换",
            "value": (
                f"{human_bytes(snapshot.swap_used)} / {human_bytes(snapshot.swap_total)}"
                if snapshot.swap_total
                else "未启用"
            ),
        },
        {
            "label": "磁盘 IO",
            "value": f"读 {human_speed(snapshot.disk_read_speed)} · 写 {human_speed(snapshot.disk_write_speed)}",
            "wide": True,
        },
    ]
    if snapshot.cpu_temp:
        sysinfo.append({"label": "温度", "value": f"{snapshot.cpu_temp:.0f}°C"})
    if snapshot.battery:
        sysinfo.append(
            {
                "label": "电池",
                "value": f"{snapshot.battery['percent']:.0f}% · {'充电中' if snapshot.battery['plugged'] else '电池'}",
            }
        )

    history = [(item[1], item[2]) for item in snapshot.history[-30:]]
    trend_ready = len(history) >= 3
    plot_w, plot_h = 980, 120
    if len(history) < 2:
        history = [history[-1] if history else (cpu, mem)] * 2
    trend_cpu = _polyline([(0, value) for value in (h[0] for h in history)], plot_w, plot_h)
    trend_mem = _polyline([(0, value) for value in (h[1] for h in history)], plot_w, plot_h)
    trend_area = _area_path([(0, value) for value in (h[0] for h in history)], plot_w, plot_h)

    os_short = f"{snapshot.os_name} {snapshot.os_version}"
    return {
        "width": width,
        "theme": theme,
        "accent": accent,
        "bg_uri": bg_uri,
        "bg_position": bg_position or "center",
        "bg_is_image": bool(bg_uri),
        "host": hostname_override or snapshot.hostname,
        "os_line": f"{os_short} · {snapshot.cpu_model}",
        "os_short": os_short,
        "time": snapshot.timestamp.strftime("%H:%M"),
        "date": f"{snapshot.timestamp.strftime('%Y-%m-%d')} {_weekday(snapshot.timestamp)}",
        "uptime": human_duration(snapshot.uptime, compact=True),
        "gauges": gauges,
        "stats": stats,
        "detail": detail,
        "disks": disks,
        "swap": swap,
        "disks_hint": (
            f"最大占用 {max((d['percent'] for d in disks), default=0):.0f}% · 数据来自 psutil"
        ),
        "cores": cores,
        "cores_note": (
            f"{len(snapshot.cpu_per_core)} 线程"
            if len(snapshot.cpu_per_core) <= 16
            else f"前 16 / {len(snapshot.cpu_per_core)} 线程"
        ),
        "processes": processes,
        "sysinfo": sysinfo,
        "trend_cpu": trend_cpu,
        "trend_mem": trend_mem,
        "trend_area": trend_area,
        "trend_ready": trend_ready,
        "gauge_cpu_color": cpu_colors[0],
        "gauge_mem_color": mem_colors[0],
        "version": version,
        "footer_right": (
            f"{'AstrBot ' + snapshot.astrbot_version if snapshot.astrbot_version else 'AstrBot'}"
            f" · 采样 {snapshot.sample_ms:.0f} ms"
        ),
    }
