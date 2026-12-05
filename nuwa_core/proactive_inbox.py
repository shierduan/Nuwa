"""主动消息本地收件箱（WebUI 模式的默认发送目标）

CLI 入口会注入真实渠道回调（飞书/钉钉/企微）；WebUI 默认没有渠道实例，
批准 L3 沟通意图后如果直接丢弃消息，用户无法确认闭环是否成立。这里提供
一个可审计的本地收件箱：所有“已发送”的主动消息都会落到这里，供前端展示
与测试断言。它不是外部副作用，只是发送结果的可观测记录。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

DEFAULT_LIMIT = 100


class ProactiveInbox:
    """追加式主动消息记录（JSONL）"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, text: str, channel: str = "web_inbox") -> Dict[str, Any]:
        entry = {
            "ts": time.time(),
            "channel": channel,
            "text": str(text or "")[:2000],
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read(self, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        entries: List[Dict[str, Any]] = []
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
            if len(entries) >= limit:
                break
        return entries


_inbox: ProactiveInbox | None = None
_lock = threading.Lock()


def get_proactive_inbox(data_dir: str = "data", project_name: str = "nuwa") -> ProactiveInbox:
    global _inbox
    with _lock:
        if _inbox is None:
            _inbox = ProactiveInbox(Path(data_dir) / project_name / "proactive_inbox.jsonl")
        return _inbox
