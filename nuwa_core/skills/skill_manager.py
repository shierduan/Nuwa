"""技能管理器（薄适配层）
================================================

技能发现、匹配、执行、冲突与加载失败的**唯一事实来源是 `SkillRegistry`**。
本模块保留旧 API（`SkillManager` 与模块级便捷函数）以及 ClawHub 的安装/卸载/
搜索能力，避免破坏既有调用方；但不再独立扫描目录或维护第二套执行逻辑。

历史缺陷：SkillManager 与 SkillRegistry 各自扫描技能目录、各自实现匹配与执行，
WebUI 看到的技能与内核实际执行的技能可能不是同一份。收敛后：

    SkillManager.find_skill()  -> SkillRegistry.find_skill()
    SkillManager.execute_skill() -> SkillRegistry.execute()
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from .clawhub import get_clawhub_manager
from .skill_registry import SkillRegistry


class SkillManager:
    """旧接口兼容层：所有技能语义委托给 SkillRegistry"""

    def __init__(self, skills_dirs: Optional[List[str]] = None, registry: Optional[SkillRegistry] = None):
        default_dirs = [
            os.path.join(os.getcwd(), "skills"),
            os.path.join(os.getcwd(), "data", "nuwa", "skills"),
        ]
        self.skills_dirs = skills_dirs or default_dirs
        self.skills_dirs = [d for d in self.skills_dirs if os.path.exists(d)]
        self.registry = registry or SkillRegistry(skills_dirs=self.skills_dirs)
        primary = self.skills_dirs[0] if self.skills_dirs else None
        self.clawhub_manager = get_clawhub_manager(primary)
        self.agent_skills: List[Any] = []
        self.clawhub_skills: List[Dict[str, Any]] = []
        self._refresh_views()

    # ------------------------------------------------------------------
    # 派生视图（只读，不再独立扫描）
    # ------------------------------------------------------------------
    def _refresh_views(self) -> None:
        self.agent_skills = [
            s.executor for s in self.registry._skills.values() if s.executor is not None
        ]
        self.clawhub_skills = [
            {
                "slug": s.metadata.get("slug") or s.name,
                "name": s.name,
                "description": s.description,
                "source": s.source,
                "path": s.path,
            }
            for s in self.registry._skills.values()
            if s.source in ("skill_md", "dsh_plugin")
        ]

    def get_all_skills(self) -> Dict[str, List[Any]]:
        return {"agent_skills": self.agent_skills, "clawhub_skills": self.clawhub_skills}

    def get_agent_skills(self) -> List[Any]:
        return list(self.agent_skills)

    def get_clawhub_skills(self) -> List[Dict[str, Any]]:
        return list(self.clawhub_skills)

    # ------------------------------------------------------------------
    # 发现与执行：统一委托
    # ------------------------------------------------------------------
    def find_skill(self, query: str) -> Optional[Any]:
        return self.registry.find_skill(query)

    async def execute_skill(
        self,
        skill: Any,
        query: str,
        emotion_state: Dict[str, float],
        memory_context: Dict[str, Any],
    ) -> Dict[str, Any]:
        return await self.registry.execute(skill, query, emotion_state, memory_context)

    # ------------------------------------------------------------------
    # ClawHub 管理（Registry 不负责安装）
    # ------------------------------------------------------------------
    def search_skills(self, query: str) -> List[Dict[str, Any]]:
        clawhub_results = self.clawhub_manager.search(query)
        agent_results = [
            {"name": s.name, "description": s.description, "type": "agent_skill"}
            for s in self.agent_skills
            if query.lower() in s.name.lower()
            or any(query.lower() in str(k).lower() for k in getattr(s, "keywords", []))
        ]
        return agent_results + [{"type": "clawhub_skill", **s} for s in clawhub_results]

    def install_skill(self, skill_slug: str, version: Optional[str] = None) -> bool:
        result = self.clawhub_manager.install(skill_slug, version)
        if result:
            self.reload_skills()
        return result

    def uninstall_skill(self, skill_slug: str) -> bool:
        result = self.clawhub_manager.uninstall(skill_slug)
        if result:
            self.reload_skills()
        return result

    def update_skill(self, skill_slug: Optional[str] = None, version: Optional[str] = None) -> bool:
        result = self.clawhub_manager.update(skill_slug, version)
        if result:
            self.reload_skills()
        return result

    def get_skill_metadata(self) -> List[Dict[str, Any]]:
        return [
            s for s in self.registry.list_catalog()
        ]

    def reload_skills(self) -> None:
        self.registry.reload()
        self._refresh_views()


# 全局技能管理器实例（兼容旧调用方；新代码应直接使用 SkillRegistry）
_skill_manager: Optional[SkillManager] = None


def get_skill_manager(skills_dirs: Optional[List[str]] = None) -> SkillManager:
    global _skill_manager
    if _skill_manager is None or (skills_dirs and _skill_manager.skills_dirs != skills_dirs):
        _skill_manager = SkillManager(skills_dirs)
    return _skill_manager


def get_all_skills() -> Dict[str, List[Any]]:
    return get_skill_manager().get_all_skills()


def find_skill(query: str) -> Optional[Any]:
    return get_skill_manager().find_skill(query)


async def execute_skill(
    skill: Any,
    query: str,
    emotion_state: Dict[str, float],
    memory_context: Dict[str, Any],
) -> Dict[str, Any]:
    return await get_skill_manager().execute_skill(skill, query, emotion_state, memory_context)


def search_skills(query: str) -> List[Dict[str, Any]]:
    return get_skill_manager().search_skills(query)


def install_skill(skill_slug: str, version: Optional[str] = None) -> bool:
    return get_skill_manager().install_skill(skill_slug, version)


def uninstall_skill(skill_slug: str) -> bool:
    return get_skill_manager().uninstall_skill(skill_slug)


def update_skill(skill_slug: Optional[str] = None, version: Optional[str] = None) -> bool:
    return get_skill_manager().update_skill(skill_slug, version)


def get_skill_metadata() -> List[Dict[str, Any]]:
    return get_skill_manager().get_skill_metadata()


def reload_skills() -> None:
    get_skill_manager().reload_skills()
