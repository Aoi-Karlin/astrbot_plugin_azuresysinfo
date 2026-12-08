"""本地预览：不启动 AstrBot，直接采样 + 渲染，用来肉眼检查卡片排版。

    python .tools/preview.py
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.collector import SystemCollector  # noqa: E402
from core.render import CardOptions, render_card  # noqa: E402
from core.text_report import build_llm_text, build_text  # noqa: E402

OUT = ROOT / ".tools" / "out"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> None:
    collector = SystemCollector(history_points=30)
    # 等后台进程采样跑完两轮（第二轮才有 CPU 基准），再多采几次补趋势折线
    time.sleep(5.0)
    for _ in range(5):
        collector.sample(include_processes=True, cache_ttl=0)
        time.sleep(0.4)
    snapshot = collector.sample(include_processes=True, cache_ttl=0)

    options = CardOptions(show_ip=True, show_processes=True, plugin_version="1.0.0")
    for detail in (False, True):
        started = time.perf_counter()
        image = render_card(snapshot, detail, options)
        name = "detail" if detail else "brief"
        path = OUT / f"{name}.png"
        image.save(path, "PNG")
        print(f"{name}: {image.size} -> {path} ({time.perf_counter() - started:.2f}s)")

    print(f"\n采样耗时 {snapshot.sample_ms:.0f} ms")
    print("\n===== 文本（简要）=====\n")
    print(build_text(snapshot, detail=False))
    print("\n===== 文本（详细）=====\n")
    print(build_text(snapshot, detail=True))
    print("\n===== LLM 工具输出 =====\n")
    print(build_llm_text(snapshot, detail=True))
    collector.close()


if __name__ == "__main__":
    main()
