"""查询 AstrBot 日志，确认插件加载情况。"""

from __future__ import annotations

import json
import sys

import requests

from api_client import BASE, CONFIG, make_token


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    token = make_token(cfg["dashboard"]["username"], cfg["dashboard"]["jwt_secret"])
    headers = {"Authorization": f"Bearer {token}"}

    response = requests.get(f"{BASE}/logs/history", headers=headers, timeout=30)
    print(response.status_code)
    data = response.json()
    lines = data.get("data", {}).get("logs", data.get("data", []))
    if isinstance(lines, dict):
        lines = lines.get("logs", [])
    text = "\n".join(str(line) for line in lines)
    keywords = ("azuresysinfo", "Azure 系统信息", "error", "Error", "Traceback", "插件")
    for line in text.splitlines():
        if any(key in line for key in keywords):
            print(line)
    print(f"\n共 {len(text.splitlines())} 行日志")
    return 0


if __name__ == "__main__":
    sys.exit(main())
