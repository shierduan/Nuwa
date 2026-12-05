"""
内核技能桥接 (Kernel Skill Bridge)
==================================

连接统一技能注册表与对话流程，实现 dsh 式「渐进式披露」调用循环：

  1. 每轮对话系统提示中携带技能目录（仅 name+description 摘要）
  2. 模型在回复中使用 <skill>技能名</skill> 标记请求加载完整指令
  3. 桥接层解析标记 -> 从注册表按需加载正文 -> 作为系统指令注入下一轮

本模块不改动内核对话主流程，由服务层（nuwa_server）在路由中调用。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 匹配回复中的技能调用标记，如 <skill>find-skills</skill>
SKILL_TAG_RE = re.compile(r"<skill>\s*([A-Za-z0-9_\-\u4e00-\u9fff]+?)\s*</skill>", re.DOTALL)


def extract_skill_invocation(text: str) -> Tuple[Optional[str], str]:
    """从模型回复中提取首个技能调用标记。

    Returns:
        (skill_name, cleaned_text): 技能名（无标记时为 None）与移除标记后的正文
    """
    if not text:
        return None, text or ""
    match = SKILL_TAG_RE.search(text)
    if not match:
        return None, text
    cleaned = SKILL_TAG_RE.sub("", text, count=1).strip()
    return match.group(1), cleaned


def extract_all_skill_invocations(text: str) -> List[str]:
    """提取回复中出现的全部技能名（按出现顺序去重）"""
    if not text:
        return []
    seen: List[str] = []
    for match in SKILL_TAG_RE.finditer(text):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return seen


def build_skill_instruction(skill_name: str, registry: Any) -> Optional[str]:
    """把技能正文包装成系统指令文本（渐进式披露第二层注入）"""
    if registry is None:
        return None
    skill = registry.get_skill(skill_name)
    if skill is None or not skill.enabled:
        return None
    # 依赖未满足的技能不应被注入正文（模型显式请求时同样拦截）
    if getattr(skill, "eligible", True) is False:
        return None
    # 技能声明禁止模型自动调用 / 用户不可调用时，拒绝注入正文
    policy = getattr(skill, "metadata", None) or {}
    if policy.get("disable_model_invocation") or policy.get("user_invocable") is False:
        return None
    body = registry.load_body(skill_name)
    if not body:
        return None
    return f"[技能指令: {skill_name}]\n{body}"


def skill_loop_turn(
    registry: Any,
    model_reply: str,
    base_instruction: Optional[str] = None,
) -> Tuple[bool, Optional[str], str]:
    """单轮技能循环裁决：模型回复若含 <skill> 标记则返回应重注入的指令。

    Args:
        registry: SkillRegistry 实例
        model_reply: 模型本轮回复全文
        base_instruction: 已有的系统指令（技能指令追加在其后）

    Returns:
        (needs_followup, merged_instruction, invoked_name)
        - needs_followup: 是否需要携带技能正文重新请求一轮
        - merged_instruction: 合并后的系统指令（None 表示无需）
        - invoked_name: 被调用的技能名（无则空串）
    """
    name, _cleaned = extract_skill_invocation(model_reply)
    if not name:
        return False, base_instruction, ""
    instruction = build_skill_instruction(name, registry)
    if instruction is None:
        return False, base_instruction, name
    merged = f"{base_instruction}\n\n{instruction}" if base_instruction else instruction
    return True, merged, name


def registry_status(registry: Any) -> Dict[str, Any]:
    """注册表状态摘要（供管理面板展示）"""
    if registry is None:
        return {"available": False, "total": 0, "enabled": 0, "sources": {}, "conflicts": [], "errors": []}
    catalog = registry.list_catalog()
    sources: Dict[str, int] = {}
    for entry in catalog:
        sources[entry["source"]] = sources.get(entry["source"], 0) + 1
    return {
        "available": True,
        "total": len(catalog),
        "enabled": sum(1 for e in catalog if e["enabled"]),
        "sources": sources,
        "conflicts": registry.get_conflicts(),
        # 加载失败的技能（导入/实例化/读取 SKILL.md 失败）
        "errors": registry.get_errors() if hasattr(registry, "get_errors") else [],
    }
