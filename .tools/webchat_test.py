"""通过 Dashboard 的 WebChat 通道发一条真实消息，验证事件管线里的插件指令。

WebChat 是 AstrBot 内置平台适配器，Dashboard 聊天就是走它，因此这条路径会经过
完整的消息管线（唤醒、指令匹配、插件处理器、图片下发）。
"""

from __future__ import annotations

import json
import sys
import time

import requests

from api_client import CONFIG, make_token

BASE = "http://192.168.1.145:65500"


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    token = make_token(cfg["dashboard"]["username"], cfg["dashboard"]["jwt_secret"])
    headers = {"Authorization": f"Bearer {token}"}

    session = requests.get(f"{BASE}/api/chat/new_session", headers=headers, timeout=30)
    print("new_session:", session.status_code, session.text[:600])
    if not session.ok:
        return 1
    payload = session.json()
    data = payload.get("data") or {}
    session_id = data.get("session_id") or data.get("id") or data.get("umos")
    if not session_id:
        print("无法从返回里找到 session_id")
        return 1

    message = sys.argv[1] if len(sys.argv) > 1 else "!sysinfo"
    print(f"\n发送：{message!r} -> session {session_id}")

    started = time.time()
    with requests.post(
        f"{BASE}/api/chat/send",
        headers={**headers, "Accept": "text/event-stream"},
        json={"session_id": session_id, "message": message},
        stream=True,
        timeout=(10, 90),
    ) as response:
        print("send:", response.status_code, response.headers.get("content-type"))
        emitted = 0
        for raw in response.iter_lines(decode_unicode=True):
            if raw is None:
                continue
            line = raw.strip()
            if not line:
                continue
            emitted += 1
            print(f"[{time.time() - started:5.1f}s] {line[:400]}")
            if emitted >= 40 or time.time() - started > 60:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
