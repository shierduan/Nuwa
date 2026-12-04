"""技能执行审计日志。

所有技能执行（含被拦截的）都记一条 JSONL，供事后追溯与授权层建设使用。

背景：技能匹配即执行、无授权确认，且定时任务与用户对话走同一条链路
（`CronStore._execute_prompt` → `kernel.process_input`），因此必须先有审计，
才能判断哪些动作真的发生过、是谁触发的。审计先于能力扩展。

存储位置：`<data_dir>/<project_name>/audit.jsonl`（追加写，不覆盖历史）。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 单条查询摘要的最大长度，避免把完整对话写进审计
MAX_QUERY_CHARS = 200
# 读取时最多返回的条数
DEFAULT_LIMIT = 200


class AuditLog:
    """追加式审计日志（JSONL）"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(
        self,
        trigger_source: str,
        skill: str,
        query: str,
        outcome: str,
        detail: str = "",
    ) -> None:
        """记录一次技能执行尝试

        Args:
            trigger_source: 触发来源（user / cron / proactive）
            skill: 技能名（未知时为 "unknown"）
            query: 触发查询摘要（会被截断）
            outcome: success / failed / blocked / error
            detail: 补充信息（如拦截原因、错误摘要）
        """
        entry: Dict[str, Any] = {
            "ts": time.time(),
            "trigger_source": trigger_source,
            "skill": skill or "unknown",
            "query": (query or "")[:MAX_QUERY_CHARS],
            "outcome": outcome,
            "detail": (detail or "")[:MAX_QUERY_CHARS],
        }
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as e:
            # 审计失败不应阻断主流程，但必须留下痕迹
            logger.warning("写入审计日志失败: %s", e)

    def read(self, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
        """读取最近的审计记录（倒序，最新在前）"""
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            logger.warning("读取审计日志失败: %s", e)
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


def get_audit_log(data_dir: str = "data", project_name: str = "nuwa") -> AuditLog:
    """按项目数据目录构造审计日志实例"""
    return AuditLog(Path(data_dir) / project_name / "audit.jsonl")
