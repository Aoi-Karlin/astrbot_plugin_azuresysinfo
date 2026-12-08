"""纯文本报告。

两条用途：
1. 图片发送失败或用户关闭图片输出时的兜底；
2. 给 LLM 工具返回结构化文本，让模型能直接复述服务器状态。
"""

from __future__ import annotations

from .collector import Snapshot
from .format import (
    human_bytes,
    human_duration,
    human_speed,
    human_time,
    plain_bar,
    percent_text,
    trim_middle,
)


def _line(label: str, percent: float, extra: str) -> str:
    return f"{label} {percent_text(percent):>6} {plain_bar(percent)}\n     {extra}"


def build_text(snapshot: Snapshot, detail: bool, show_ip: bool = False) -> str:
    """生成纯文本报告。``detail`` 为 True 时追加分区、进程等信息。"""
    disk = snapshot.system_disk
    cpu_extra = [snapshot.cpu_model, f"{snapshot.cpu_cores} 核 {snapshot.cpu_threads} 线程"]
    if snapshot.cpu_freq:
        cpu_extra.append(f"{snapshot.cpu_freq / 1000:.2f} GHz")
    if snapshot.cpu_temp:
        cpu_extra.append(f"{snapshot.cpu_temp:.0f}°C")

    lines = [
        f"🖥 服务器状态 · {snapshot.hostname}",
        f"{snapshot.timestamp.strftime('%Y-%m-%d %H:%M:%S')} · "
        f"{snapshot.os_name} {snapshot.os_version} · 已运行 {human_duration(snapshot.uptime)}",
        "",
        _line("CPU", snapshot.cpu_percent, " · ".join(cpu_extra)),
        _line(
            "内存",
            snapshot.mem_percent,
            f"{human_bytes(snapshot.mem_used)} / {human_bytes(snapshot.mem_total)}"
            f" · 可用 {human_bytes(snapshot.mem_available)}",
        ),
    ]
    if disk:
        lines.append(
            _line(
                "磁盘",
                disk.percent,
                f"{disk.label} {human_bytes(disk.used)} / {human_bytes(disk.total)}"
                f" · 剩余 {human_bytes(disk.free)}",
            )
        )
    lines += [
        "",
        f"🌐 网络 ↓ {human_speed(snapshot.net_down_speed)}"
        f"  ↑ {human_speed(snapshot.net_up_speed)}",
        f"     累计 ↓ {human_bytes(snapshot.net_recv_total)}"
        f" · ↑ {human_bytes(snapshot.net_sent_total)}",
        f"🤖 AstrBot PID {snapshot.astrbot_pid} · {human_bytes(snapshot.astrbot_mem)}"
        f" · CPU {snapshot.astrbot_cpu:.1f}% · 线程 {snapshot.astrbot_threads}",
    ]

    if not detail:
        lines.append("")
        lines.append("发送「/sysinfo detail」查看分区、逐核与进程详情。")
        return "\n".join(lines)

    lines += ["", "── 详情 ──"]
    if snapshot.swap_total:
        lines.append(
            _line(
                "交换",
                snapshot.swap_percent,
                f"{human_bytes(snapshot.swap_used)} / {human_bytes(snapshot.swap_total)}",
            )
        )
    if snapshot.load_avg:
        lines.append(
            f"📈 负载 {snapshot.load_avg[0]:.2f} / {snapshot.load_avg[1]:.2f}"
            f" / {snapshot.load_avg[2]:.2f}"
        )
    if snapshot.disks:
        lines.append("💽 分区：")
        for part in snapshot.disks:
            lines.append(
                f"   {part.label:<6} {plain_bar(part.percent, 12)} {part.percent:5.1f}%"
                f"  {human_bytes(part.used)} / {human_bytes(part.total)}"
            )
    if snapshot.processes:
        lines.append("⚙️ 进程 Top（按内存）：")
        for proc in snapshot.processes:
            lines.append(
                f"   {trim_middle(proc.name, 18):<18} {human_bytes(proc.memory):>9}"
                f"  {proc.cpu_percent:4.1f}%  PID {proc.pid}"
            )

    lines += [
        "",
        f"🕒 开机时间 {human_time(snapshot.boot_time, with_year=True)}",
        f"🧩 {snapshot.arch} · 磁盘 IO 读 {human_speed(snapshot.disk_read_speed)}"
        f" 写 {human_speed(snapshot.disk_write_speed)}",
    ]
    if show_ip and snapshot.ip_addresses:
        lines.append(f"🔗 IP {' · '.join(snapshot.ip_addresses)}")
    if snapshot.battery:
        battery = snapshot.battery
        state = "已接通电源" if battery["plugged"] else "使用电池"
        lines.append(f"🔋 {battery['percent']:.0f}% · {state}")
    lines.append(f"⏱ 采样耗时 {snapshot.sample_ms:.0f} ms")
    return "\n".join(lines)


def build_llm_text(snapshot: Snapshot, detail: bool) -> str:
    """给 LLM 的紧凑结构化文本，避免大段装饰字符干扰模型。"""
    disk = snapshot.system_disk
    parts = [
        f"主机: {snapshot.hostname}",
        f"系统: {snapshot.os_name} {snapshot.os_version} ({snapshot.arch})",
        f"运行时长: {human_duration(snapshot.uptime)}",
        f"CPU: {snapshot.cpu_model}, {snapshot.cpu_cores}核{snapshot.cpu_threads}线程, "
        f"占用 {snapshot.cpu_percent:.1f}%",
        f"内存: {human_bytes(snapshot.mem_used)}/{human_bytes(snapshot.mem_total)}, "
        f"占用 {snapshot.mem_percent:.1f}%, 可用 {human_bytes(snapshot.mem_available)}",
    ]
    if snapshot.swap_total:
        parts.append(
            f"交换分区: {human_bytes(snapshot.swap_used)}/{human_bytes(snapshot.swap_total)}, "
            f"{snapshot.swap_percent:.1f}%"
        )
    if disk:
        parts.append(
            f"系统盘 {disk.label} {human_bytes(disk.used)}/{human_bytes(disk.total)}, "
            f"{disk.percent:.1f}%"
        )
    parts.append(
        f"网络: 下行 {human_speed(snapshot.net_down_speed)}, "
        f"上行 {human_speed(snapshot.net_up_speed)}"
    )
    parts.append(
        f"AstrBot 进程: PID {snapshot.astrbot_pid}, 内存 {human_bytes(snapshot.astrbot_mem)}, "
        f"CPU {snapshot.astrbot_cpu:.1f}%, 线程 {snapshot.astrbot_threads}"
    )
    if detail:
        for part in snapshot.disks:
            parts.append(
                f"分区 {part.label} {human_bytes(part.used)}/{human_bytes(part.total)}, "
                f"{part.percent:.1f}%"
            )
        if snapshot.load_avg:
            parts.append(
                "负载(1/5/15分钟): "
                + " / ".join(f"{value:.2f}" for value in snapshot.load_avg)
            )
        if snapshot.processes:
            top = "; ".join(
                f"{trim_middle(p.name, 16)} {human_bytes(p.memory)} CPU{p.cpu_percent:.1f}%"
                for p in snapshot.processes
            )
            parts.append(f"Top 进程: {top}")
    return "\n".join(parts)
