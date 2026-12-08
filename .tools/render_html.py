"""本地渲染 HTML 卡片（Playwright + 系统 Edge），用于快速迭代视觉效果。

    python .tools/render_html.py
"""

import asyncio
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent / "pydeps"))

from core.collector import SystemCollector  # noqa: E402
from core.html_render import HtmlCardRenderer  # noqa: E402
from core.viewmodel import build_context  # noqa: E402

OUT = ROOT / ".tools" / "out"
OUT.mkdir(parents=True, exist_ok=True)
DARK_BG = ROOT / "assets" / "bg_aurora.jpg"
LIGHT_BG = ROOT / ".tools" / "sample_bg.jpg"
GRAIN = ROOT / "assets" / "grain.png"


async def main() -> None:
    collector = SystemCollector(history_points=30)
    time.sleep(5)
    for _ in range(6):
        collector.sample(include_processes=True, cache_ttl=0)
        time.sleep(0.3)
    snapshot = collector.sample(include_processes=True, cache_ttl=0)

    cases = [
        ("html_brief", False, "dark", DARK_BG),
        ("html_detail", True, "dark", DARK_BG),
        ("html_light_brief", False, "light", LIGHT_BG),
        ("html_light_detail", True, "light", LIGHT_BG),
    ]

    renderer = HtmlCardRenderer(ROOT / "templates", OUT, width=1080, scale=float(os.getenv("CARD_SCALE", "2")))
    try:
        for name, detail, theme, bg in cases:
            if not bg.is_file():
                print(f"skip {name}: 缺少背景 {bg}")
                continue
            started = time.perf_counter()
            context = build_context(
                snapshot,
                detail,
                theme=theme,
                bg_uri=bg.as_uri(),
                grain_uri="",
                show_ip=True,
                version="1.1.0",
            )
            path = OUT / f"{name}.jpg"
            await renderer.render(context, path, "jpeg", 92)
            print(f"{name}: {path.stat().st_size // 1024} KB ({time.perf_counter() - started:.2f}s)")
    finally:
        await renderer.close()
        collector.close()


if __name__ == "__main__":
    asyncio.run(main())


