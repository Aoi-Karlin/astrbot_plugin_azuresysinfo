"""Pillow 卡片渲染。

不依赖浏览器、网络和 AstrBot 的 t2i 服务：AstrBot 部署里 t2i 常常是关闭的，
而 Pillow 是 AstrBot 的必备依赖，用它画图最稳。

所有排版以「逻辑像素」描述（默认宽 1080），内部按 ``scale`` 倍超采样后
再缩回，文字和圆弧边缘会更干净。
"""

from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .collector import Snapshot
from .format import (
    human_bytes,
    human_duration,
    human_speed,
    human_time,
)

# ---------------------------------------------------------------- 视觉参数
BG_TOP = "#0A101D"
BG_BOTTOM = "#111A2B"
CARD_BG = "#131D31"
CARD_LINE = "#20304B"
TRACK = "#1E2A42"
TEXT = "#E9F1FF"
TEXT_DIM = "#93A7C8"
TEXT_MUTED = "#63789B"
OK = "#3DDC97"
WARN = "#FFB547"
DANGER = "#FF5C7A"
CPU_COLOR = "#4FC3F7"
MEM_COLOR = "#8B7CFF"
DISK_COLOR = "#34D399"

PAD = 44
GAP = 18
RADIUS = 22
HEADER_H = 88
GAUGE_H = 300
NET_H = 136
FOOTER_H = 44

FONT_CANDIDATES = {
    "Windows": [
        (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"),
        (r"C:\Windows\Fonts\msyh.ttf", r"C:\Windows\Fonts\msyhbd.ttf"),
        (r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simhei.ttf"),
        (r"C:\Windows\Fonts\Deng.ttf", r"C:\Windows\Fonts\Dengb.ttf"),
    ],
    "Linux": [
        (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ),
        (
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ),
        (
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ),
    ],
    "Darwin": [
        ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/PingFang.ttc"),
        (
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
        ),
    ],
}


@dataclass(slots=True)
class CardOptions:
    """卡片外观与内容开关。"""

    width: int = 1080
    accent: str = CPU_COLOR
    font_path: str = ""
    show_ip: bool = False
    show_processes: bool = True
    plugin_version: str = "1.0.0"
    scale: int = 2


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    return tuple(int(color[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _mix(fg: str, bg: str, ratio: float) -> tuple[int, int, int]:
    """在两种颜色之间插值，``ratio`` 越大越接近 ``fg``。"""
    f = _hex_to_rgb(fg)
    b = _hex_to_rgb(bg)
    return tuple(round(b[i] + (f[i] - b[i]) * ratio) for i in range(3))  # type: ignore[return-value]


def _level_color(percent: float, base: str) -> str:
    """按占用率切换颜色：正常用主题色，偏高转黄，告警转红。"""
    if percent >= 88:
        return DANGER
    if percent >= 70:
        return WARN
    return base


def _resolve_fonts(custom: str) -> tuple[str, str | None]:
    """返回 (常规字体路径, 加粗字体路径或 None)。"""
    candidates: list[tuple[str, str]] = []
    if custom:
        candidates.append((custom, custom))
    candidates.extend(FONT_CANDIDATES.get(platform.system(), []))
    candidates.append((str(Path(__file__).with_name("DejaVuSans.ttf")), ""))
    for regular, bold in candidates:
        if regular and os.path.isfile(regular):
            return regular, bold if bold and os.path.isfile(bold) else None
    return "", None


class _Fonts:
    """按字号缓存字体对象，避免每张图重复读字体文件。"""

    def __init__(self, path: str, bold_path: str | None, scale: int) -> None:
        self._path = path
        self._bold = bold_path
        self._scale = scale
        self._cache: dict[tuple[int, bool], ImageFont.ImageFont] = {}

    def get(self, size: int, bold: bool = False) -> ImageFont.ImageFont:
        key = (size, bold)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        path = self._bold if (bold and self._bold) else self._path
        pixel = max(8, int(round(size * self._scale)))
        try:
            if path:
                font: ImageFont.ImageFont = ImageFont.truetype(path, pixel, index=0)
            else:
                font = ImageFont.load_default(size=pixel)
        except OSError:
            font = ImageFont.load_default()
        self._cache[key] = font
        return font


class _Canvas:
    """把逻辑坐标映射到超采样画布的薄封装。"""

    def __init__(self, width: int, height: int, scale: int) -> None:
        self.scale = scale
        self.width = width
        self.height = height
        self.image = Image.new("RGB", (width * scale, height * scale), BG_TOP)
        self.draw = ImageDraw.Draw(self.image)
        self._paint_background()

    def _px(self, value: float) -> int:
        return int(round(value * self.scale))

    def _paint_background(self) -> None:
        """竖向渐变 + 卡片外的轻微提亮，比纯色更有层次。"""
        grad = Image.new("RGB", (1, self.height), BG_TOP)
        top = _hex_to_rgb(BG_TOP)
        bottom = _hex_to_rgb(BG_BOTTOM)
        for y in range(self.height):
            ratio = y / max(1, self.height - 1)
            grad.putpixel((0, y), tuple(round(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3)))  # type: ignore[arg-type]
        self.image.paste(grad.resize(self.image.size, Image.Resampling.BILINEAR), (0, 0))

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        radius: float = 0,
        fill: str | tuple[int, int, int] | None = None,
        outline: str | None = None,
        width: float = 1,
    ) -> None:
        self.draw.rounded_rectangle(
            [self._px(x), self._px(y), self._px(x + w), self._px(y + h)],
            radius=self._px(radius),
            fill=fill,
            outline=outline,
            width=max(1, self._px(width)),
        )

    def bar(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        percent: float,
        color: str,
        *,
        track: str = TRACK,
    ) -> None:
        """圆角进度条。"""
        self.rect(x, y, w, h, radius=h / 2, fill=track)
        percent = max(0.0, min(100.0, percent))
        if percent <= 0:
            return
        filled = max(h, w * percent / 100)
        self.rect(x, y, filled, h, radius=h / 2, fill=color)

    def ring(
        self,
        cx: float,
        cy: float,
        radius: float,
        width: float,
        percent: float,
        color: str,
    ) -> None:
        """环形仪表，从 12 点方向顺时针填充，两端画圆角。"""
        import math

        box = [
            self._px(cx - radius),
            self._px(cy - radius),
            self._px(cx + radius),
            self._px(cy + radius),
        ]
        self.draw.arc(box, 0, 360, fill=TRACK, width=max(1, self._px(width)))
        percent = max(0.0, min(100.0, percent))
        if percent <= 0.5:
            return
        start, sweep = -90.0, 360.0 * percent / 100
        self.draw.arc(
            box,
            start,
            start + min(sweep, 359.9),
            fill=color,
            width=max(1, self._px(width)),
        )
        if sweep < 15:
            # 弧长太短时两端的圆角会叠成一团，干脆只留一段短弧
            return
        cap = width / 2
        for angle in (start, start + sweep):
            rad = math.radians(angle)
            px = cx + radius * math.cos(rad)
            py = cy + radius * math.sin(rad)
            self.draw.ellipse(
                [
                    self._px(px - cap),
                    self._px(py - cap),
                    self._px(px + cap),
                    self._px(py + cap),
                ],
                fill=color,
            )

    def text(
        self,
        x: float,
        y: float,
        content: str,
        font: ImageFont.ImageFont,
        fill: str | tuple[int, int, int] = TEXT,
        *,
        anchor: str = "la",
    ) -> None:
        self.draw.text((self._px(x), self._px(y)), content, font=font, fill=fill, anchor=anchor)

    def measure(self, content: str, font: ImageFont.ImageFont) -> float:
        return self.draw.textlength(content, font=font) / self.scale

    def fit(self, content: str, font: ImageFont.ImageFont, max_width: float) -> str:
        """超宽文本截断并补省略号。"""
        if self.measure(content, font) <= max_width:
            return content
        ellipsis = "…"
        while content and self.measure(content + ellipsis, font) > max_width:
            content = content[:-1]
        return content + ellipsis

    def line(
        self,
        points: list[tuple[float, float]],
        fill: str | tuple[int, int, int],
        width: float = 1,
    ) -> None:
        self.draw.line([(self._px(x), self._px(y)) for x, y in points], fill=fill, width=max(1, self._px(width)), joint="curve")

    def polygon(self, points: list[tuple[float, float]], fill: str | tuple[int, int, int]) -> None:
        self.draw.polygon([(self._px(x), self._px(y)) for x, y in points], fill=fill)


def render_card(snapshot: Snapshot, detail: bool, options: CardOptions) -> Image.Image:
    """把快照渲染成一张卡片，返回 PIL 图像。"""
    width = max(720, int(options.width))
    regular, bold_path = _resolve_fonts(options.font_path)
    fonts = _Fonts(regular, bold_path, options.scale)

    inner_w = width - PAD * 2
    gauge_w = (inner_w - GAP * 2) / 3
    cpu_color = _level_color(snapshot.cpu_percent, CPU_COLOR)
    mem_color = _level_color(snapshot.mem_percent, MEM_COLOR)
    system_disk = snapshot.system_disk
    disk_color = _level_color(system_disk.percent if system_disk else 0, DISK_COLOR)

    # ---- 先算好每个区块的高度，再一次性建图
    sections: list[tuple[str, float]] = [
        ("header", HEADER_H),
        ("gauges", GAUGE_H),
        ("net", NET_H),
    ]
    if detail:
        if snapshot.disks:
            sections.append(("disks", _block_height(len(snapshot.disks), 42, 52, 18)))
        if snapshot.cpu_per_core:
            shown = min(len(snapshot.cpu_per_core), 16)
            sections.append(("cores", _block_height((shown + 1) // 2, 30, 52, 18)))
        if options.show_processes and snapshot.processes:
            sections.append(
                ("procs", _block_height(len(snapshot.processes), 38, 52 + 28, 16))
            )
        sections.append(("system", _block_height(4, 34, 52, 16)))
        sections.append(("trend", 148))
    sections.append(("footer", FOOTER_H))

    total_h = PAD * 2 + sum(h for _, h in sections) + GAP * (len(sections) - 1)
    canvas = _Canvas(width, int(total_h), options.scale)

    y = PAD
    for name, height in sections:
        if name == "header":
            _draw_header(canvas, snapshot, fonts, options, y)
        elif name == "gauges":
            _draw_gauge(
                canvas, fonts, PAD, y, gauge_w, GAUGE_H,
                title="CPU",
                percent=snapshot.cpu_percent,
                color=cpu_color,
                primary=f"{snapshot.cpu_cores} 核 / {snapshot.cpu_threads} 线程",
                secondary=_cpu_secondary(snapshot),
            )
            _draw_gauge(
                canvas, fonts, PAD + gauge_w + GAP, y, gauge_w, GAUGE_H,
                title="内存",
                percent=snapshot.mem_percent,
                color=mem_color,
                primary=f"{human_bytes(snapshot.mem_used)} / {human_bytes(snapshot.mem_total)}",
                secondary=f"可用 {human_bytes(snapshot.mem_available)}",
            )
            _draw_gauge(
                canvas, fonts, PAD + (gauge_w + GAP) * 2, y, gauge_w, GAUGE_H,
                title="磁盘",
                percent=system_disk.percent if system_disk else 0.0,
                color=disk_color,
                primary=(
                    f"{system_disk.label} {human_bytes(system_disk.used)} / {human_bytes(system_disk.total)}"
                    if system_disk
                    else "无可用分区"
                ),
                secondary=(
                    f"剩余 {human_bytes(system_disk.free)} · {len(snapshot.disks)} 个分区"
                    if system_disk
                    else ""
                ),
            )
        elif name == "net":
            _draw_net_row(canvas, snapshot, fonts, y, inner_w, NET_H)
        elif name == "disks":
            _draw_disks(canvas, snapshot, fonts, y, inner_w, height)
        elif name == "cores":
            _draw_cores(canvas, snapshot, fonts, y, inner_w, height)
        elif name == "procs":
            _draw_processes(canvas, snapshot, fonts, y, inner_w, height)
        elif name == "system":
            _draw_system(canvas, snapshot, fonts, options, y, inner_w, height)
        elif name == "trend":
            _draw_trend(canvas, snapshot, fonts, y, inner_w, height)
        elif name == "footer":
            _draw_footer(canvas, snapshot, fonts, options, y, inner_w)
        y += height + GAP

    return canvas.image.resize((width, int(total_h)), Image.Resampling.LANCZOS)


def _block_height(rows: int, row_h: float, head: float, pad_bottom: float) -> float:
    return head + rows * row_h + pad_bottom


def _cpu_secondary(snapshot: Snapshot) -> str:
    parts: list[str] = []
    if snapshot.cpu_freq:
        parts.append(f"{snapshot.cpu_freq / 1000:.2f} GHz")
    if snapshot.cpu_temp:
        parts.append(f"{snapshot.cpu_temp:.0f}°C")
    if snapshot.load_avg:
        parts.append(f"负载 {snapshot.load_avg[0]:.2f}")
    return " · ".join(parts) or "实时占用"


def _draw_header(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    options: CardOptions,
    y: float,
) -> None:
    canvas.rect(PAD, y + 6, 5, 48, radius=2.5, fill=options.accent)
    canvas.text(PAD + 20, y + 4, "系统状态", fonts.get(36, True), TEXT)
    subtitle = (
        f"{snapshot.hostname} · {snapshot.os_name} {snapshot.os_version}"
        f" · {snapshot.arch}"
    )
    canvas.text(
        PAD + 21,
        y + 50,
        canvas.fit(subtitle, fonts.get(17), canvas.width * 0.58),
        fonts.get(17),
        TEXT_DIM,
    )

    canvas.text(
        canvas.width - PAD,
        y + 4,
        snapshot.timestamp.strftime("%H:%M:%S"),
        fonts.get(30, True),
        TEXT,
        anchor="ra",
    )
    canvas.text(
        canvas.width - PAD,
        y + 44,
        snapshot.timestamp.strftime("%Y-%m-%d"),
        fonts.get(15),
        TEXT_MUTED,
        anchor="ra",
    )


def _draw_gauge(
    canvas: _Canvas,
    fonts: _Fonts,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    title: str,
    percent: float,
    color: str,
    primary: str,
    secondary: str,
) -> None:
    canvas.rect(x, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    cx = x + w / 2
    cy = y + 146

    canvas.rect(x + 24, y + 26, 10, 10, radius=5, fill=color)
    canvas.text(x + 42, y + 20, title, fonts.get(19, True), TEXT_DIM)

    canvas.ring(cx, cy, 64, 11, percent, color)

    canvas.text(cx, cy - 2, f"{percent:.1f}", fonts.get(34, True), TEXT, anchor="mm")
    canvas.text(cx, cy + 26, "使用率", fonts.get(13), TEXT_MUTED, anchor="mm")

    canvas.text(
        cx,
        y + h - 52,
        canvas.fit(primary, fonts.get(19, True), w - 44),
        fonts.get(19, True),
        TEXT,
        anchor="ma",
    )
    canvas.text(
        cx,
        y + h - 26,
        canvas.fit(secondary, fonts.get(14), w - 44),
        fonts.get(14),
        TEXT_MUTED,
        anchor="ma",
    )


def _draw_net_row(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    columns = [
        (
            "网络下行",
            human_speed(snapshot.net_down_speed),
            f"累计 {human_bytes(snapshot.net_recv_total)}",
            OK,
        ),
        (
            "网络上行",
            human_speed(snapshot.net_up_speed),
            f"累计 {human_bytes(snapshot.net_sent_total)}",
            CPU_COLOR,
        ),
        (
            "运行时长",
            human_duration(snapshot.uptime, compact=True),
            f"开机 {human_time(snapshot.boot_time)}",
            MEM_COLOR,
        ),
        (
            "AstrBot 进程",
            human_bytes(snapshot.astrbot_mem),
            f"PID {snapshot.astrbot_pid} · CPU {snapshot.astrbot_cpu:.1f}%",
            WARN,
        ),
    ]
    col_w = w / len(columns)
    for index, (label, value, sub, color) in enumerate(columns):
        x = PAD + col_w * index + 28
        if index:
            canvas.rect(PAD + col_w * index, y + 26, 1, h - 52, fill=CARD_LINE)
        canvas.rect(x, y + 30, 8, 8, radius=4, fill=color)
        canvas.text(x + 16, y + 24, label, fonts.get(14), TEXT_MUTED)
        canvas.text(x, y + 52, canvas.fit(value, fonts.get(27, True), col_w - 56), fonts.get(27, True), TEXT)
        canvas.text(
            x,
            y + 96,
            canvas.fit(sub, fonts.get(14), col_w - 56),
            fonts.get(14),
            TEXT_DIM,
        )


def _draw_disks(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    _block_title(canvas, fonts, y, "磁盘分区", f"{len(snapshot.disks)} 个")

    row_y = y + 52
    for disk in snapshot.disks:
        color = _level_color(disk.percent, DISK_COLOR)
        canvas.text(PAD + 26, row_y + 6, disk.label, fonts.get(16, True), TEXT)
        bar_x, bar_w = PAD + 96, w - 96 - 250
        canvas.bar(bar_x, row_y + 10, bar_w, 9, disk.percent, color)
        detail = f"{disk.percent:.0f}%  ·  {human_bytes(disk.used)} / {human_bytes(disk.total)}"
        canvas.text(PAD + w - 24, row_y + 2, detail, fonts.get(15), TEXT_DIM, anchor="ra")
        row_y += 42


def _draw_cores(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    shown = min(len(snapshot.cpu_per_core), 16)
    note = (
        f"{len(snapshot.cpu_per_core)} 线程"
        if shown == len(snapshot.cpu_per_core)
        else f"前 {shown} / {len(snapshot.cpu_per_core)} 线程"
    )
    _block_title(canvas, fonts, y, "CPU 逐核负载", note)

    col_gap = 28
    col_w = (w - 48 - col_gap) / 2
    for index in range(shown):
        percent = snapshot.cpu_per_core[index]
        col, row = index % 2, index // 2
        x = PAD + 24 + col * (col_w + col_gap)
        row_y = y + 52 + row * 30
        canvas.text(x, row_y + 4, f"{index}", fonts.get(13), TEXT_MUTED)
        canvas.bar(x + 30, row_y + 8, col_w - 90, 8, percent, _level_color(percent, CPU_COLOR))
        canvas.text(
            x + col_w - 12,
            row_y + 1,
            f"{percent:.0f}%",
            fonts.get(13),
            TEXT_DIM,
            anchor="ra",
        )


def _draw_processes(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    _block_title(canvas, fonts, y, "进程占用 Top", "按内存排序")

    head_y = y + 58
    canvas.text(PAD + 26, head_y, "进程", fonts.get(13), TEXT_MUTED)
    canvas.text(PAD + w - 300, head_y, "内存", fonts.get(13), TEXT_MUTED, anchor="ra")
    canvas.text(PAD + w - 150, head_y, "CPU", fonts.get(13), TEXT_MUTED, anchor="ra")
    canvas.text(PAD + w - 24, head_y, "PID", fonts.get(13), TEXT_MUTED, anchor="ra")

    row_y = y + 86
    for proc in snapshot.processes:
        canvas.text(
            PAD + 26,
            row_y + 6,
            canvas.fit(proc.name, fonts.get(16), 330),
            fonts.get(16),
            TEXT,
        )
        canvas.text(
            PAD + w - 300,
            row_y + 6,
            human_bytes(proc.memory),
            fonts.get(15),
            TEXT_DIM,
            anchor="ra",
        )
        canvas.text(
            PAD + w - 150,
            row_y + 6,
            f"{proc.cpu_percent:.1f}%",
            fonts.get(15),
            _level_color(proc.cpu_percent, OK),
            anchor="ra",
        )
        canvas.text(
            PAD + w - 24,
            row_y + 6,
            str(proc.pid),
            fonts.get(15),
            TEXT_MUTED,
            anchor="ra",
        )
        row_y += 38


def _draw_system(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    options: CardOptions,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    _block_title(canvas, fonts, y, "系统信息", snapshot.os_name)

    items: list[tuple[str, str]] = [
        ("主机名", snapshot.hostname),
        ("架构", f"{snapshot.arch} · {snapshot.cpu_cores} 核 {snapshot.cpu_threads} 线程"),
        ("CPU", snapshot.cpu_model),
        ("负载", " / ".join(f"{v:.2f}" for v in snapshot.load_avg) if snapshot.load_avg else "—"),
    ]
    second: list[tuple[str, str]] = [
        (
            "IP 地址",
            " · ".join(snapshot.ip_addresses)
            if (options.show_ip and snapshot.ip_addresses)
            else "已隐藏",
        ),
        ("磁盘 IO", f"读 {human_speed(snapshot.disk_read_speed)} · 写 {human_speed(snapshot.disk_write_speed)}"),
        (
            "交换分区",
            f"{human_bytes(snapshot.swap_used)} / {human_bytes(snapshot.swap_total)}"
            if snapshot.swap_total
            else "未启用",
        ),
        (
            "其他",
            _extra_info(snapshot),
        ),
    ]
    items.extend(second)

    col_gap = 40
    col_w = (w - 48 - col_gap) / 2
    for index, (label, value) in enumerate(items):
        col, row = index % 2, index // 2
        x = PAD + 24 + col * (col_w + col_gap)
        row_y = y + 52 + row * 34
        canvas.text(x, row_y + 4, label, fonts.get(13), TEXT_MUTED)
        canvas.text(
            x + 84,
            row_y + 2,
            canvas.fit(value, fonts.get(14), col_w - 90),
            fonts.get(14),
            TEXT_DIM,
        )


def _extra_info(snapshot: Snapshot) -> str:
    if snapshot.battery:
        state = "充电中" if snapshot.battery["plugged"] else "电池"
        return f"{state} {snapshot.battery['percent']:.0f}%"
    if snapshot.astrbot_version:
        return f"AstrBot {snapshot.astrbot_version} · 线程 {snapshot.astrbot_threads}"
    return f"线程 {snapshot.astrbot_threads}"


def _draw_trend(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    y: float,
    w: float,
    h: float,
) -> None:
    canvas.rect(PAD, y, w, h, radius=RADIUS, fill=CARD_BG, outline=CARD_LINE)
    _block_title(canvas, fonts, y, "近期趋势")

    legend_right = canvas.width - PAD - 24
    canvas.rect(legend_right - 122, y + 30, 8, 8, radius=4, fill=CPU_COLOR)
    canvas.text(legend_right - 108, y + 24, "CPU", fonts.get(13), TEXT_MUTED)
    canvas.rect(legend_right - 54, y + 30, 8, 8, radius=4, fill=MEM_COLOR)
    canvas.text(legend_right - 40, y + 24, "内存", fonts.get(13), TEXT_MUTED)

    plot_x, plot_y = PAD + 26, y + 58
    plot_w, plot_h = w - 52, h - 82
    for ratio in (0.25, 0.5, 0.75):
        canvas.line(
            [(plot_x, plot_y + plot_h * ratio), (plot_x + plot_w, plot_y + plot_h * ratio)],
            CARD_LINE,
            1,
        )

    history = snapshot.history
    if len(history) < 2:
        canvas.text(
            PAD + w / 2,
            plot_y + plot_h / 2,
            "采样中，稍后再看",
            fonts.get(15),
            TEXT_MUTED,
            anchor="mm",
        )
        return

    step = plot_w / (len(history) - 1)
    cpu_points = [
        (plot_x + i * step, plot_y + plot_h * (1 - min(100.0, cpu) / 100))
        for i, (_, cpu, _) in enumerate(history)
    ]
    mem_points = [
        (plot_x + i * step, plot_y + plot_h * (1 - min(100.0, mem) / 100))
        for i, (_, _, mem) in enumerate(history)
    ]

    area = cpu_points + [(plot_x + plot_w, plot_y + plot_h), (plot_x, plot_y + plot_h)]
    canvas.polygon(area, _mix(CPU_COLOR, CARD_BG, 0.18))
    canvas.line(cpu_points, CPU_COLOR, 2.5)
    canvas.line(mem_points, MEM_COLOR, 2)


def _block_title(canvas: _Canvas, fonts: _Fonts, y: float, title: str, note: str = "") -> None:
    canvas.text(PAD + 24, y + 20, title, fonts.get(18, True), TEXT)
    if note:
        canvas.text(
            canvas.width - PAD - 24,
            y + 23,
            note,
            fonts.get(13),
            TEXT_MUTED,
            anchor="ra",
        )


def _draw_footer(
    canvas: _Canvas,
    snapshot: Snapshot,
    fonts: _Fonts,
    options: CardOptions,
    y: float,
    w: float,
) -> None:
    version = f"AstrBot {snapshot.astrbot_version}" if snapshot.astrbot_version else "AstrBot"
    text = (
        f"Azure System Info v{options.plugin_version} · {version}"
        f" · 采样 {snapshot.sample_ms:.0f} ms"
    )
    canvas.text(PAD + w / 2, y + 10, text, fonts.get(13), TEXT_MUTED, anchor="ma")
