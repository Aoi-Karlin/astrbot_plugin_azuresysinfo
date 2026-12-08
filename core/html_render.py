"""HTML → 图片渲染：用 Playwright 驱动本机 Chromium 截图。

AstrBot 自带的 t2i 常常是关闭的，但这个渲染器只依赖 Playwright 包和它自带的
Chromium，不需要任何外部渲染服务；azuresignin 等插件也是同一条路子。
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from pathlib import Path

try:  # 插件外单独跑预览时没有 AstrBot 环境
    from astrbot.api import logger
except ImportError:  # pragma: no cover
    logger = logging.getLogger("azuresysinfo")

#: 设置 AZURE_CARD_DEBUG=1 时打印各阶段耗时。
DEBUG_TIMING = os.getenv("AZURE_CARD_DEBUG") == "1"

try:  # Jinja2 随 AstrBot 一起安装，缺失时由调用方回退
    from jinja2 import Environment, FileSystemLoader, select_autoescape
except ImportError:  # pragma: no cover - 理论上不会发生
    Environment = None  # type: ignore[assignment]

BROWSER_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--allow-file-access-from-files",
    "--font-render-hinting=none",
    "--force-color-profile=srgb",
]

#: Chromium 启动失败时依次尝试的本机浏览器。
CHANNELS = (None, "msedge", "chrome")


class HtmlCardRenderer:
    """复用同一个浏览器实例渲染卡片，避免每次指令都冷启动 Chromium。"""

    def __init__(self, template_dir: Path, work_dir: Path, width: int = 1080, scale: float = 2) -> None:
        if Environment is None:
            raise RuntimeError("缺少 jinja2，无法使用 HTML 渲染")
        self.env = Environment(
            loader=FileSystemLoader(str(template_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        self.template_name = "sysinfo_card.html"
        self.work_dir = work_dir
        self.width = width
        self.scale = scale
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(1)

    async def _ensure_browser(self):
        if self._browser is not None and self._browser.is_connected():
            return self._browser
        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                return self._browser
            from playwright.async_api import async_playwright

            self._playwright = await async_playwright().start()
            last_error: Exception | None = None
            for channel in CHANNELS:
                try:
                    kwargs = {"args": BROWSER_ARGS}
                    if channel:
                        kwargs["channel"] = channel
                    self._browser = await self._playwright.chromium.launch(**kwargs)
                    logger.info(
                        "系统信息卡片渲染器已启动：%s", channel or "playwright chromium"
                    )
                    return self._browser
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    continue
            await self._playwright.stop()
            self._playwright = None
            raise RuntimeError(
                "无法启动 Chromium，请执行 playwright install chromium"
            ) from last_error

    async def _ensure_page(self):
        """复用同一个页面：每次重开 context 都要重新加载字体，成本不低。"""
        browser = await self._ensure_browser()
        if self._context is None:
            self._context = await browser.new_context(
                viewport={"width": self.width, "height": 900},
                device_scale_factor=self.scale,
            )
        if self._page is None or self._page.is_closed():
            self._page = await self._context.new_page()
        return self._page

    async def _reset_page(self) -> None:
        try:
            if self._page is not None:
                await self._page.close()
        except Exception:  # noqa: BLE001
            pass
        self._page = None
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:  # noqa: BLE001
            pass
        self._context = None

    async def warm(self) -> None:
        """提前启动浏览器并打开一个空白页，避免第一条指令等冷启动。"""
        await self._ensure_page()

    async def render(self, context: dict, out_path: Path, image_format: str = "jpeg", quality: int = 92) -> Path:
        """把模板渲染成图片并写入 ``out_path``。"""
        html = self.env.get_template(self.template_name).render(**context)
        page_path = self.work_dir / f"render_{uuid.uuid4().hex}.html"
        page_path.write_text(html, encoding="utf-8")

        kind = "png" if image_format == "png" else "jpeg"
        screenshot_kwargs: dict = {
            "path": str(out_path),
            "type": kind,
            "full_page": False,
            "animations": "disabled",
            "caret": "hide",
        }
        if kind == "jpeg":
            screenshot_kwargs["quality"] = max(50, min(100, quality))

        async with self._semaphore:
            page = await self._ensure_page()
            mark = time.perf_counter()

            def lap(label: str) -> None:
                nonlocal mark
                if DEBUG_TIMING:
                    print(f"  [card] {label}: {(time.perf_counter() - mark) * 1000:.0f} ms")
                mark = time.perf_counter()

            try:
                await page.set_viewport_size({"width": self.width, "height": 900})
                await page.goto(page_path.as_uri(), wait_until="load", timeout=20000)
                lap("goto")
                await page.wait_for_function(
                    "window.__renderReady === true", timeout=15000
                )
                lap("ready")
                size = await page.evaluate(
                    "(() => { const r = document.getElementById('root')"
                    ".getBoundingClientRect();"
                    " return { w: Math.ceil(r.width), h: Math.ceil(r.height) }; })()"
                )
                height = max(320, int(size.get("h") or 0))
                await page.set_viewport_size(
                    {"width": self.width, "height": height}
                )
                lap("viewport")
                await page.screenshot(**screenshot_kwargs)
                lap("screenshot")
            except Exception:
                # 页面状态异常时重建，下一次调用不受影响
                await self._reset_page()
                raise
            finally:
                page_path.unlink(missing_ok=True)

        if not out_path.is_file() or out_path.stat().st_size == 0:
            raise RuntimeError("截图失败：输出文件为空")
        return out_path

    async def close(self) -> None:
        """关闭浏览器与 Playwright，插件卸载时调用。"""
        await self._reset_page()
        try:
            if self._browser is not None:
                await self._browser.close()
        except Exception:  # noqa: BLE001
            pass
        self._browser = None
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:  # noqa: BLE001
            pass
        self._playwright = None


