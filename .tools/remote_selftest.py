"""在 AstrBot 的运行环境里自测插件处理器。

用替身事件对象调用真实的 ``sysinfo`` / ``get_system_status``，验证配置读取、
采样、出图、权限分支是否都能跑通。测试完由调用方删除本文件。
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\Astrbot-4.6.1")
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

mod = importlib.import_module("data.plugins.astrbot_plugin_azuresysinfo.main")

PLUGIN_DATA = ROOT / "data" / "plugin_data" / "astrbot_plugin_azuresysinfo"


class StubEvent:
    def __init__(self, text: str, admin: bool = True) -> None:
        self.message_str = text
        self._admin = admin

    def is_admin(self) -> bool:
        return self._admin

    def get_group_id(self) -> str:
        return ""

    def plain_result(self, text: str):
        return ("text", text)

    def image_result(self, path: str):
        return ("image", path)


def build_plugin():
    plugin = mod.AzureSysInfo.__new__(mod.AzureSysInfo)
    plugin.config = {}
    plugin.data_dir = PLUGIN_DATA
    plugin.card_dir = PLUGIN_DATA / "cards"
    plugin.card_dir.mkdir(parents=True, exist_ok=True)
    plugin.collector = mod.SystemCollector(history_points=30)
    plugin._render_lock = asyncio.Lock()
    plugin._html_renderer = None
    return plugin


async def run_command(text: str, admin: bool = True) -> None:
    plugin = build_plugin()
    started = time.perf_counter()
    results = []
    async for item in plugin.sysinfo(StubEvent(text, admin)):
        results.append(item)
    elapsed = (time.perf_counter() - started) * 1000
    for kind, value in results:
        if kind == "image":
            path = Path(value)
            print(f"{text!r:24} admin={admin} -> IMAGE {path.name} "
                  f"exists={path.is_file()} size={path.stat().st_size if path.is_file() else 0} "
                  f"({elapsed:.0f} ms)")
        else:
            print(f"{text!r:24} admin={admin} -> TEXT {value[:120]!r} ({elapsed:.0f} ms)")
    plugin.collector.close()


async def main() -> None:
    print("plugin module:", mod.PLUGIN_NAME, mod.PLUGIN_VERSION)
    await run_command("sysinfo")
    await run_command("!sysinfo")
    await run_command("状态 detail")
    await run_command("sysinfo detail", admin=False)
    await run_command("sysinfo help")
    await run_command("sysinfo 详情")

    plugin = build_plugin()
    llm_text = await plugin.get_system_status(StubEvent("x"), "true")
    print("\nLLM tool output:\n" + llm_text)
    plugin.collector.close()


if __name__ == "__main__":
    asyncio.run(main())
