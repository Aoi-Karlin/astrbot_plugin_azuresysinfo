"""在 AstrBot 主机上渲染文档用预览图。"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\Astrbot-4.6.1")
PLUGIN_DIR = ROOT / "data" / "plugins" / "astrbot_plugin_azuresysinfo"
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from data.plugins.astrbot_plugin_azuresysinfo.core.collector import (  # noqa: E402
    SystemCollector,
)
from data.plugins.astrbot_plugin_azuresysinfo.core.html_render import (  # noqa: E402
    HtmlCardRenderer,
)
from data.plugins.astrbot_plugin_azuresysinfo.core.viewmodel import (  # noqa: E402
    build_context,
)

OUT = ROOT / "data" / "temp" / "azuresysinfo_preview"
OUT.mkdir(parents=True, exist_ok=True)
BG = PLUGIN_DIR / "assets" / "bg_aurora.jpg"


async def main() -> None:
    collector = SystemCollector(history_points=30)
    time.sleep(12)  # 等后台进程采样跑几轮
    for _ in range(10):
        snapshot = collector.sample(include_processes=True, cache_ttl=0)
        time.sleep(0.45)
    snapshot = collector.sample(include_processes=True, cache_ttl=0)

    renderer = HtmlCardRenderer(PLUGIN_DIR / "templates", OUT, width=1080, scale=1.5)
    cases = [
        ("preview_brief", False, "dark", BG.as_uri()),
        ("preview_detail", True, "dark", BG.as_uri()),
        ("preview_light", False, "light", ""),
    ]
    try:
        for name, detail, theme, bg_uri in cases:
            context = build_context(
                snapshot,
                detail,
                theme=theme,
                bg_uri=bg_uri,
                show_ip=False,
                version="1.1.0",
            )
            path = OUT / f"{name}.jpg"
            await renderer.render(context, path, "jpeg", 92)
            print(f"{path} {path.stat().st_size // 1024} KB")
    finally:
        await renderer.close()
        collector.close()


if __name__ == "__main__":
    asyncio.run(main())
