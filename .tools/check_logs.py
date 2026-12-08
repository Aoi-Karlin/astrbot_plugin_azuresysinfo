"""检查插件相关的日志：错误、指令冲突、调用记录。"""

from __future__ import annotations

import json
import sys

import requests

from api_client import BASE, CONFIG, make_token


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    token = make_token(cfg["dashboard"]["username"], cfg["dashboard"]["jwt_secret"])
    response = requests.get(
        f"{BASE}/logs/history",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    items = response.json().get("data", {}).get("logs", [])
    print(f"{response.status_code}, {len(items)} 条")

    keys = ("azuresysinfo", "sysinfo")
    for item in items:
        body = str(item.get("body") or "")
        level = item.get("level") or item.get("severity_text")
        if any(key in body.lower() for key in keys):
            print(f"[{level}] {body[:300]}")
        elif level in ("ERROR", "WARNING") and any(
            key in body.lower() for key in ("插件", "plugin", "冲突", "conflict")
        ):
            print(f"[{level}] {body[:300]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
