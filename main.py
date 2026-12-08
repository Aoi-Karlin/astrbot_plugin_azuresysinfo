"""Azure 系统信息 —— 在聊天里查看 AstrBot 所在机器的实时占用。

渲染分两档：
* 默认用 Playwright 把 HTML 模板截成「液态玻璃」卡片（需要 playwright 包 +
  Chromium，和 astrbot_plugin_azuresignin 同一条路子）；
* 没有浏览器时自动回退到 Pillow 绘制的深色卡片，保证任何环境都有图可发；
* 图片发不出去时再退化为纯文本报告。

``/sysinfo`` 看概要，``/sysinfo detail`` 看分区 / 逐核 / 进程；另外注册
``get_system_status`` 工具，让模型也能查服务器状态。
"""

from __future__ import annotations

import asyncio
import random
import time
import uuid
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .core.collector import Snapshot, SystemCollector
from .core.html_render import HtmlCardRenderer
from .core.render import CardOptions, render_card
from .core.text_report import build_llm_text, build_text
from .core.viewmodel import build_context

PLUGIN_NAME = "astrbot_plugin_azuresysinfo"
PLUGIN_VERSION = "1.1.0"
PLUGIN_DIR = Path(__file__).resolve().parent

HELP_TEXT = (
    "📊 Azure 系统信息\n"
    "· /sysinfo —— 简要状态卡片\n"
    "· /sysinfo detail —— 分区 / 逐核 / 进程详情（默认仅管理员）\n"
    "· /sysinfo help —— 本帮助\n"
    "别名：状态 / 系统状态 / 系统信息"
)

#: 通过扫描关键字判断参数，兼容「!sysinfo 详情」和别名写法。
DETAIL_ARGS = {"detail", "详情", "详细", "d", "full"}
HELP_ARGS = {"help", "帮助", "?", "-h", "--help"}

#: 卡片缓存文件保留数量，超出后按修改时间清理。
MAX_CARD_FILES = 12

#: 卡片逻辑宽度与超采样倍率（1.5 倍在清晰度和渲染耗时之间比较平衡）。
CARD_WIDTH = 1080
CARD_SCALE = 1.5


class AzureSysInfo(Star):
    """查看宿主机实时占用的插件。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self.config: dict[str, Any] = config if isinstance(config, dict) else {}

        try:
            self.data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        except Exception:  # noqa: BLE001 - 脱离框架运行时给个本地目录
            self.data_dir = PLUGIN_DIR / "data"
        self.card_dir = self.data_dir / "cards"
        self.card_dir.mkdir(parents=True, exist_ok=True)

        history_points = int(self._cfg("advanced", "history_points", 30) or 30)
        self.collector = SystemCollector(history_points=history_points)
        self._render_lock = asyncio.Lock()
        self._html_renderer: HtmlCardRenderer | None = None
        self._warm_task: asyncio.Task | None = None
        try:
            # 插件在 AstrBot 的事件循环里加载，这里顺手把 Chromium 预热掉
            self._warm_task = asyncio.get_running_loop().create_task(
                self._warm_renderer()
            )
        except RuntimeError:
            self._warm_task = None
        logger.info(f"Azure 系统信息已加载，卡片目录：{self.card_dir}")

    # ------------------------------------------------------------------ 配置
    def _cfg(self, group: str, key: str, default: Any) -> Any:
        """读分组配置，缺省时回落到默认值（兼容未生成配置文件的首次加载）。"""
        section = self.config.get(group) if isinstance(self.config, dict) else None
        if isinstance(section, dict):
            value = section.get(key, default)
            return default if value is None else value
        return default

    def _access_denied(self, event: AstrMessageEvent, detail: bool) -> str | None:
        """返回拒绝原因；None 表示放行。"""
        if not bool(self._cfg("access", "allow_group", True)) and event.get_group_id():
            return "该指令仅支持私聊使用。"
        is_admin = event.is_admin()
        if bool(self._cfg("access", "admin_only", False)) and not is_admin:
            return "该指令仅限管理员使用。"
        if detail and bool(self._cfg("access", "detail_admin_only", True)) and not is_admin:
            return "详细模式仅限管理员使用，发送 /sysinfo 查看简要状态。"
        return None

    # ------------------------------------------------------------------ 数据
    def _sample(self, detail: bool = False) -> Snapshot:
        ttl = float(self._cfg("advanced", "cache_seconds", 3) or 3)
        return self.collector.sample(
            include_processes=detail, cache_ttl=max(0.0, ttl)
        )

    def _image_options(self) -> tuple[str, int]:
        image_format = str(self._cfg("display", "image_format", "jpeg")).lower()
        quality = int(self._cfg("display", "jpeg_quality", 92) or 92)
        return ("png" if image_format == "png" else "jpeg", max(50, min(100, quality)))

    def _new_card_path(self) -> Path:
        image_format, _ = self._image_options()
        suffix = "png" if image_format == "png" else "jpg"
        return self.card_dir / f"sysinfo_{int(time.time())}_{uuid.uuid4().hex[:6]}.{suffix}"

    def _cleanup_cards(self) -> None:
        """按修改时间清理旧卡片，避免插件数据目录无限膨胀。"""
        try:
            files = sorted(
                self.card_dir.glob("sysinfo_*.*"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for stale in files[MAX_CARD_FILES:]:
            try:
                stale.unlink()
            except OSError:
                continue

    # ------------------------------------------------------------ 背景与主题
    def _background_candidates(self) -> list[str]:
        """按优先级收集背景引用：上传的图片 > 直链 > 内置壁纸。"""
        raw = self._cfg("render", "background_file", "")
        if isinstance(raw, str):
            files = [raw] if raw.strip() else []
        elif isinstance(raw, (list, tuple)):
            files = [str(item) for item in raw if isinstance(item, (str, Path))]
        else:
            files = []

        url = str(self._cfg("render", "background_url", "") or "").strip()
        if files:
            return [item.strip() for item in files if item.strip()] + (
                [url] if url else []
            )
        if url:
            return [url]
        return [str(PLUGIN_DIR / "assets" / "bg_aurora.jpg")]

    def _to_bg_uri(self, src: str) -> tuple[str, Path | None]:
        """配置值 → (CSS URI, 本地路径)。支持 http、file://、绝对与相对路径。"""
        src = src.strip()
        if src.startswith(("http://", "https://")):
            return src, None

        path = Path(src[7:]) if src.startswith("file://") else Path(src)
        candidates = [path]
        if not path.is_absolute():
            candidates = [
                self.data_dir / path,
                PLUGIN_DIR / path,
                path,
            ]
        for candidate in candidates:
            try:
                if candidate.is_file():
                    resolved = candidate.resolve()
                    return resolved.as_uri(), resolved
            except OSError:
                continue
        return "", None

    def _resolve_background(self) -> tuple[str, Path | None]:
        """从候选里挑一张（多张时随机），全都读不到就退回内置壁纸。"""
        candidates = self._background_candidates()
        if len(candidates) > 1:
            random.shuffle(candidates)
        for src in candidates:
            uri, path = self._to_bg_uri(src)
            if uri:
                return uri, path
        logger.warning("没有可用的背景图，改用 CSS 渐变背景")
        return "", None

    def _resolve_theme(self, background: Path | None) -> str:
        """auto 时按背景图平均亮度决定深/浅配色。"""
        theme = str(self._cfg("render", "theme", "auto")).lower()
        if theme in ("dark", "light"):
            return theme
        if background is None:
            return "dark"
        try:
            from PIL import Image, ImageStat

            with Image.open(background) as image:
                small = image.convert("L").resize((24, 24))
                mean = ImageStat.Stat(small).mean[0]
            return "dark" if mean < 132 else "light"
        except Exception:  # noqa: BLE001
            return "dark"

    # ------------------------------------------------------------------ 渲染
    def _ensure_renderer(self) -> HtmlCardRenderer:
        if self._html_renderer is None:
            self._html_renderer = HtmlCardRenderer(
                PLUGIN_DIR / "templates",
                self.card_dir,
                width=CARD_WIDTH,
                scale=CARD_SCALE,
            )
        return self._html_renderer

    async def _warm_renderer(self) -> None:
        """后台预热 Chromium：首次启动约 2~3 秒，提前跑掉。"""
        await asyncio.sleep(4)
        if str(self._cfg("render", "mode", "auto")).lower() == "pillow":
            return
        try:
            await self._ensure_renderer().warm()
            logger.info("系统信息卡片渲染器已预热")
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响后续按需回退
            logger.debug(f"卡片渲染器预热失败：{exc}")

    async def _render_html_card(self, snapshot: Snapshot, detail: bool) -> Path:
        """Playwright 截图的玻璃卡片。"""
        renderer = self._ensure_renderer()
        bg_uri, bg_path = self._resolve_background()
        context = build_context(
            snapshot,
            detail,
            theme=self._resolve_theme(bg_path),
            bg_uri=bg_uri,
            bg_position=str(
                self._cfg("render", "background_position", "") or "center"
            ),
            width=CARD_WIDTH,
            accent=str(self._cfg("display", "accent_color", "#63d8ff")),
            show_ip=bool(self._cfg("display", "show_ip", False)),
            show_processes=bool(self._cfg("display", "show_processes", True)),
            version=PLUGIN_VERSION,
        )
        image_format, quality = self._image_options()
        path = self._new_card_path()
        await renderer.render(context, path, image_format, quality)
        self._cleanup_cards()
        return path

    def _render_pillow_card(self, snapshot: Snapshot, detail: bool) -> Path:
        """没有浏览器时的兜底卡片。"""
        options = CardOptions(
            accent=str(self._cfg("display", "accent_color", "#63d8ff")),
            font_path=str(self._cfg("display", "font_path", "") or ""),
            show_ip=bool(self._cfg("display", "show_ip", False)),
            show_processes=bool(self._cfg("display", "show_processes", True)),
            plugin_version=PLUGIN_VERSION,
        )
        image = render_card(snapshot, detail, options)

        image_format, quality = self._image_options()
        path = self._new_card_path()
        if image_format == "png":
            image.save(path, "PNG", optimize=True)
        else:
            image.save(
                path,
                "JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
            )
        self._cleanup_cards()
        return path

    async def _make_card(self, snapshot: Snapshot, detail: bool) -> Path:
        """优先玻璃卡片，失败时回退 Pillow。"""
        mode = str(self._cfg("render", "mode", "auto")).lower()
        if mode != "pillow":
            try:
                return await self._render_html_card(snapshot, detail)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"HTML 卡片渲染失败，改用 Pillow 卡片：{exc}")
                if mode == "html":
                    raise
        return await asyncio.to_thread(self._render_pillow_card, snapshot, detail)

    # ------------------------------------------------------------------ 指令
    @filter.command("sysinfo", alias={"状态", "系统状态", "系统信息"})
    async def sysinfo(self, event: AstrMessageEvent):
        """查看服务器实时占用（CPU / 内存 / 磁盘 / 网络）。"""
        tokens = [token.lower() for token in event.message_str.replace("！", "!").split()]
        if any(token in HELP_ARGS for token in tokens):
            yield event.plain_result(HELP_TEXT)
            return

        detail = any(token in DETAIL_ARGS for token in tokens)
        denied = self._access_denied(event, detail)
        if denied:
            yield event.plain_result(denied)
            return

        try:
            snapshot = await asyncio.to_thread(self._sample, detail)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"采集系统状态失败：{exc}")
            yield event.plain_result("读取系统状态失败，请查看 AstrBot 日志。")
            return

        show_ip = bool(self._cfg("display", "show_ip", False))
        if bool(self._cfg("display", "image_output", True)):
            try:
                async with self._render_lock:
                    path = await self._make_card(snapshot, detail)
                yield event.image_result(str(path))
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(f"渲染状态卡片失败，降级为文本：{exc}")

        yield event.plain_result(build_text(snapshot, detail, show_ip))

    @filter.llm_tool(name="get_system_status")
    async def get_system_status(self, event: AstrMessageEvent, detail: str = "false"):
        """获取运行 AstrBot 的服务器实时状态（CPU、内存、磁盘、网络、进程）。

        Args:
            detail(string): 传 "true" 时额外返回分区、负载与 Top 进程；默认 "false" 只返回概要
        """
        if not bool(self._cfg("advanced", "llm_tool_enable", True)):
            return "系统状态查询工具已被管理员关闭。"
        wants_detail = str(detail).strip().lower() in {
            "true",
            "1",
            "yes",
            "detail",
            "详细",
        }
        try:
            snapshot = await asyncio.to_thread(self._sample, wants_detail)
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"LLM 工具采集系统状态失败：{exc}")
            return "读取系统状态失败。"
        return build_llm_text(snapshot, wants_detail)

    async def terminate(self) -> None:
        """插件停用/重载时关掉浏览器、停止采样并清理卡片缓存。"""
        if self._warm_task is not None:
            self._warm_task.cancel()
            self._warm_task = None
        try:
            if self._html_renderer is not None:
                await self._html_renderer.close()
        except Exception:  # noqa: BLE001
            pass
        self._html_renderer = None
        try:
            self.collector.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            for stale in self.card_dir.glob("sysinfo_*.*"):
                stale.unlink(missing_ok=True)
        except OSError:
            pass
        logger.info("Azure 系统信息已卸载。")
