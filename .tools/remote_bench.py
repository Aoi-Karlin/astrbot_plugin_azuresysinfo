"""在服务器上对比两种截图策略的耗时。"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\Astrbot-4.6.1")
PLUGIN_DIR = ROOT / "data" / "plugins" / "astrbot_plugin_azuresysinfo"
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from playwright.async_api import async_playwright  # noqa: E402

from data.plugins.astrbot_plugin_azuresysinfo.core.collector import (  # noqa: E402
    SystemCollector,
)
from data.plugins.astrbot_plugin_azuresysinfo.core.viewmodel import (  # noqa: E402
    build_context,
)

sys.path.insert(0, str(PLUGIN_DIR))
from jinja2 import Environment, FileSystemLoader  # noqa: E402

OUT = ROOT / "data" / "temp" / "azuresysinfo_bench"
OUT.mkdir(parents=True, exist_ok=True)

env = Environment(loader=FileSystemLoader(str(PLUGIN_DIR / "templates")))
collector = SystemCollector(history_points=30)
time.sleep(6)
for _ in range(5):
    snapshot = collector.sample(include_processes=True, cache_ttl=0)
    time.sleep(0.4)
snapshot = collector.sample(include_processes=True, cache_ttl=0)
context = build_context(
    snapshot, True, theme="dark", bg_uri=(PLUGIN_DIR / "assets" / "bg_aurora.jpg").as_uri(), version="1.1.0"
)
html = env.get_template("sysinfo_card.html").render(**context)
html_path = OUT / "card.html"
html_path.write_text(html, encoding="utf-8")


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=["--no-sandbox", "--allow-file-access-from-files", "--font-render-hinting=none"]
        )
        ctx = await browser.new_context(viewport={"width": 1080, "height": 2000}, device_scale_factor=1.5)
        page = await ctx.new_page()

        for label, mode in (("resize", "resize"), ("clip", "clip"), ("resize", "resize"), ("clip", "clip")):
            started = time.perf_counter()
            await page.goto(html_path.as_uri(), wait_until="load")
            await page.wait_for_function("window.__renderReady === true", timeout=15000)
            ready = time.perf_counter()
            size = await page.evaluate(
                "(() => { const r = document.getElementById('root').getBoundingClientRect();"
                " return { h: Math.ceil(r.height) }; })()"
            )
            height = int(size["h"])
            if mode == "resize":
                await page.set_viewport_size({"width": 1080, "height": height})
                await page.screenshot(path=str(OUT / "shot.jpg"), type="jpeg", quality=92)
            else:
                await page.screenshot(
                    path=str(OUT / "shot.jpg"),
                    type="jpeg",
                    quality=92,
                    clip={"x": 0, "y": 0, "width": 1080, "height": height},
                )
            end = time.perf_counter()
            print(f"{mode:7} ready {(ready - started) * 1000:5.0f} ms  shot {(end - ready) * 1000:5.0f} ms  total {(end - started) * 1000:5.0f} ms")

        await ctx.close()
        await browser.close()


asyncio.run(main())
collector.close()
