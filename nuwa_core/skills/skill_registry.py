"""
统一技能注册表 (Unified Skill Registry)
========================================

兼容三种技能来源，提供「渐进式披露」(progressive disclosure) 目录与按需加载：

1. SKILL.md 标准卡片 —— Agent Skills 规范 (YAML frontmatter: name/description)
2. dsh 技能包 —— DeepSeek Harness 布局:
   - 技能目录:  <dir>/<skill>/SKILL.md
   - 插件布局:  <dir>/plugins/<plugin>/skills/<skill>/SKILL.md
3. Python AgentSkill —— nuwa 原生类格式 (继承 agent_skills.AgentSkill)

设计要点 (功能模型参考 dsh/Agent Skills，代码为原创实现):
- 目录注入只携带 name + description (每条截断)，控制每轮 token 开销
- 技能正文 (SKILL.md 去除 frontmatter 后的 Markdown) 仅在显式加载时读取
- 同名技能按扫描优先级先到先得，冲突记录在注册表内
- 启用/禁用状态持久化到 data 目录的 JSON 文件，重启后生效
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from .frontmatter import parse_frontmatter, resolve_open_claw_metadata
    from .agent_skills import AgentSkill
except ImportError:  # pragma: no cover - 直接脚本运行时的兜底
    from nuwa_core.skills.frontmatter import parse_frontmatter, resolve_open_claw_metadata
    from nuwa_core.skills.agent_skills import AgentSkill

logger = logging.getLogger(__name__)

# 目录注入时单条 description 的最大字符数（dsh 同款截断策略）
CATALOG_DESC_MAX_CHARS = 500

DEFAULT_SKILLS_DIRS = [
    "skills",                    # 仓库内技能包
    "data/nuwa/skills",          # 运行时安装目录 (ClawHub / WebUI)
    os.path.join(os.path.expanduser("~"), ".dsh", "skills"),  # dsh 默认技能目录
]


@dataclass
class RegistrySkill:
    """注册表内的一条技能记录（来源无关的统一表示）"""

    name: str
    description: str
    source: str                       # "skill_md" | "dsh_plugin" | "agent_skill"
    path: Optional[str] = None        # SKILL.md / 技能目录路径
    body: Optional[str] = None        # SKILL.md 正文（懒加载，None 表示未读取）
    version: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    executor: Optional[AgentSkill] = None  # Python 技能的执行器实例
    # 适用性：frontmatter 声明的 requires-bins / requires-env / os 是否满足。
    # 不满足时 eligible=False，技能不进 prompt 目录（模型看不到也不会误调用），
    # 但仍可在管理面板看到并显示缺失项。
    eligible: bool = True
    ineligible_reasons: List[str] = field(default_factory=list)

    def to_catalog_entry(self) -> Dict[str, Any]:
        """目录条目：仅含摘要信息（渐进式披露第一层）"""
        return {
            "name": self.name,
            "description": (self.description or "")[:CATALOG_DESC_MAX_CHARS],
            "source": self.source,
            "version": self.version,
            "enabled": self.enabled,
            "eligible": self.eligible,
            "ineligible_reasons": list(self.ineligible_reasons),
        }

    def to_detail(self) -> Dict[str, Any]:
        """详情视图：含正文与元数据（管理面板/模型调用用）"""
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "path": self.path,
            "version": self.version,
            "metadata": self.metadata,
            "enabled": self.enabled,
            "eligible": self.eligible,
            "ineligible_reasons": list(self.ineligible_reasons),
            "body": self.body,
        }


class SkillRegistry:
    """
    统一技能注册表。

    用法::

        registry = SkillRegistry()          # 扫描默认目录
        registry.list_catalog()             # [{name, description, source, ...}]
        registry.load_body("find-skills")   # 按需加载正文
        registry.catalog_for_prompt()       # 注入系统提示的文本块
    """

    def __init__(
        self,
        skills_dirs: Optional[List[str]] = None,
        state_file: Optional[str] = None,
    ):
        self.skills_dirs: List[Path] = []
        for d in (skills_dirs or DEFAULT_SKILLS_DIRS):
            p = Path(d)
            if p.exists() and p.is_dir():
                self.skills_dirs.append(p)

        if state_file is None:
            base = Path(os.environ.get("NUWA_DATA_DIR", "data")) / "nuwa"
            state_file = str(base / "skill_states.json")
        self.state_file = Path(state_file)

        self._skills: Dict[str, RegistrySkill] = {}
        self._conflicts: List[Dict[str, str]] = []
        self._states: Dict[str, bool] = {}
        # 加载失败记录：此前这些失败只写日志，管理面板（/api/skills）完全不可见，
        # 用户无法得知插件为何没生效。结构：{path, stage, error}
        self._errors: List[Dict[str, str]] = []
        self.reload()

    # ------------------------------------------------------------------
    # 扫描与注册
    # ------------------------------------------------------------------

    def reload(self) -> None:
        """重新扫描全部技能目录并重建注册表"""
        self._skills = {}
        self._conflicts = []
        self._errors = []
        self._load_states()
        for d in self.skills_dirs:
            self._scan_directory(d)
        logger.info("SkillRegistry: 已注册 %d 个技能 (%s)", len(self._skills), ", ".join(sorted(self._skills)))
        if self._errors:
            logger.warning("SkillRegistry: %d 个技能加载失败", len(self._errors))

    def get_errors(self) -> List[Dict[str, str]]:
        """返回加载失败记录，供管理面板展示"""
        return list(self._errors)

    def _record_error(self, path: str, stage: str, error: str) -> None:
        """记录一次技能加载失败"""
        self._errors.append({"path": path, "stage": stage, "error": str(error)})

    def _scan_directory(self, root: Path) -> None:
        """扫描单个技能根目录：标准布局 + dsh 插件布局 + Python 技能"""
        if not root.exists():
            return
        # 1) dsh 插件布局: plugins/<plugin>/skills/<skill>/SKILL.md
        plugins_dir = root / "plugins"
        if plugins_dir.is_dir():
            for plugin in sorted(plugins_dir.iterdir()):
                if not plugin.is_dir():
                    continue
                for skill_dir in sorted((plugin / "skills").glob("*")) if (plugin / "skills").is_dir() else []:
                    self._register_skill_md_dir(skill_dir, source="dsh_plugin", plugin=plugin.name)

        # 2) 标准/dsh 技能目录布局: <root>/<skill>/SKILL.md
        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            skill_md = entry / "SKILL.md"
            if skill_md.is_file():
                self._register_skill_md_dir(entry, source="skill_md")
            elif (entry / "__init__.py").is_file():
                # Python AgentSkill 包（无 SKILL.md 时才走动态导入）
                self._register_python_skill(entry)

    def _register_skill_md_dir(self, skill_dir: Path, source: str, plugin: str = "") -> None:
        """注册一个 SKILL.md 技能目录（Agent Skills / dsh 通用格式）"""
        skill_md = skill_dir / "SKILL.md"
        try:
            raw = skill_md.read_text(encoding="utf-8")
        except OSError as e:
            logger.warning("SkillRegistry: 读取 %s 失败: %s", skill_md, e)
            self._record_error(str(skill_md), "read_skill_md", e)
            return
        meta = parse_frontmatter(raw)
        name = meta.get("name") or skill_dir.name
        description = meta.get("description", "")
        body = _strip_frontmatter(raw)
        version = meta.get("version", "")

        metadata: Dict[str, Any] = {k: v for k, v in meta.items()
                                    if k not in ("name", "description", "version")}
        if plugin:
            metadata["plugin"] = plugin
        # Agent Skills 规范的补充字段
        if meta.get("allowed-tools"):
            metadata["allowed_tools"] = [t.strip() for t in meta["allowed-tools"].split(",")]

        # 依赖与适用性校验（消费 frontmatter 的 requires-* / os 声明）
        reasons = check_eligibility(meta)
        if reasons:
            logger.warning("SkillRegistry: 技能 %s 当前不适用: %s", name, "; ".join(reasons))

        # 调用策略（此前解析结果无人消费，模型可无视声明自动调用技能）
        if meta.get("disable-model-invocation", "").lower() == "true":
            metadata["disable_model_invocation"] = True
        if meta.get("user-invocable", "").lower() == "false":
            metadata["user_invocable"] = False

        self._register(RegistrySkill(
            name=name,
            description=description,
            source=source,
            path=str(skill_md),
            body=body,
            version=version,
            metadata=metadata,
            eligible=not reasons,
            ineligible_reasons=reasons,
        ))

    def _register_python_skill(self, pkg_dir: Path) -> None:
        """动态导入 Python AgentSkill 包并注册其执行器"""
        rel = pkg_dir.name
        try:
            import importlib
            import sys as _sys
            parent = str(pkg_dir.parent.resolve())
            if parent not in _sys.path:
                _sys.path.insert(0, parent)
            mod = importlib.import_module(rel)
        except Exception as e:
            logger.warning("SkillRegistry: 导入 Python 技能 %s 失败: %s", rel, e)
            self._record_error(str(pkg_dir), "import_module", e)
            return
        for attr in dir(mod):
            obj = getattr(mod, attr)
            if isinstance(obj, type) and issubclass(obj, AgentSkill) and obj is not AgentSkill:
                try:
                    instance = obj()
                except Exception as e:
                    logger.warning("SkillRegistry: 实例化 %s.%s 失败: %s", rel, attr, e)
                    self._record_error(f"{pkg_dir}:{attr}", "instantiate", e)
                    continue
                self._register(RegistrySkill(
                    name=instance.name,
                    description=instance.description,
                    source="agent_skill",
                    path=str(pkg_dir),
                    metadata={"keywords": instance.keywords},
                    executor=instance,
                ))

    def _register(self, skill: RegistrySkill) -> None:
        """同名先到先得，记录冲突"""
        if skill.name in self._skills:
            self._conflicts.append({
                "name": skill.name,
                "kept": self._skills[skill.name].source,
                "ignored": skill.source,
                "path": skill.path or "",
            })
            return
        state = self._states.get(skill.name)
        skill.enabled = True if state is None else bool(state)
        self._skills[skill.name] = skill

    # ------------------------------------------------------------------
    # 查询与渐进式披露
    # ------------------------------------------------------------------

    def get_skill(self, name: str) -> Optional[RegistrySkill]:
        return self._skills.get(name)

    def list_catalog(self, include_disabled: bool = True) -> List[Dict[str, Any]]:
        """技能目录：按名称排序的摘要列表"""
        skills = [s for s in self._skills.values() if include_disabled or s.enabled]
        return sorted((s.to_catalog_entry() for s in skills), key=lambda e: e["name"])

    def load_body(self, name: str) -> Optional[str]:
        """按需加载技能正文（渐进式披露第二层；Python 技能返回说明文本）"""
        skill = self._skills.get(name)
        if skill is None or not skill.enabled:
            return None
        if not skill.eligible:
            logger.warning("SkillRegistry: 技能 %s 当前不适用，拒绝加载正文: %s",
                           name, "; ".join(skill.ineligible_reasons))
            return None
        if skill.body is None and skill.path:
            try:
                raw = Path(skill.path).read_text(encoding="utf-8")
                skill.body = _strip_frontmatter(raw)
            except OSError as e:
                logger.warning("SkillRegistry: 加载 %s 正文失败: %s", name, e)
                skill.body = ""
        if skill.executor is not None and not skill.body:
            info = skill.executor.skill_info
            skill.body = f"# {info.get('name')}\n\n{info.get('description')}"
        return skill.body

    def catalog_for_prompt(self) -> str:
        """生成注入系统提示的技能目录文本块（仅启用且适用的技能，节省 token）

        不适用的技能（依赖未满足）不进目录：模型看不到就不会误调用。
        它们仍可通过 list_catalog() 在管理面板中看到，并附带缺失原因。
        """
        entries = [s for s in self._skills.values() if s.enabled and s.eligible]
        if not entries:
            return ""
        lines = ["可用技能目录（通过 skill 工具按名称加载完整指令）:"]
        for s in sorted(entries, key=lambda x: x.name):
            desc = (s.description or "").strip().replace("\n", " ")[:CATALOG_DESC_MAX_CHARS]
            lines.append(f"- {s.name}: {desc}")
        return "\n".join(lines)

    def find_skill(self, query: str) -> Optional[RegistrySkill]:
        """按名称/关键词模糊匹配（兼容旧 SkillManager.find_skill 语义）"""
        q = (query or "").lower().strip()
        if not q:
            return None
        for name, s in self._skills.items():
            if q == name.lower():
                return s
        for name, s in self._skills.items():
            if q in name.lower() or name.lower() in q:
                return s
        for name, s in self._skills.items():
            hay = f"{name} {s.description}".lower()
            if q in hay and s.enabled:
                return s
        return None

    # ------------------------------------------------------------------
    # 状态管理
    # ------------------------------------------------------------------

    def set_enabled(self, name: str, enabled: bool) -> bool:
        skill = self._skills.get(name)
        if skill is None:
            return False
        skill.enabled = bool(enabled)
        self._states[name] = bool(enabled)
        self._save_states()
        return True

    def get_conflicts(self) -> List[Dict[str, str]]:
        return list(self._conflicts)

    def count(self) -> int:
        return len(self._skills)

    def _load_states(self) -> None:
        self._states = {}
        try:
            if self.state_file.exists():
                self._states = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("SkillRegistry: 读取技能状态失败: %s", e)

    def _save_states(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(
                json.dumps(self._states, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError as e:
            logger.warning("SkillRegistry: 保存技能状态失败: %s", e)


def _strip_frontmatter(raw: str) -> str:
    """去掉文件头部的 YAML frontmatter，返回正文"""
    if raw.startswith("---") or raw.lstrip().startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            return parts[2].strip()
    return raw.strip()


def check_eligibility(frontmatter: Dict[str, str]) -> List[str]:
    """按 frontmatter 声明校验技能在本机是否适用，返回不满足的原因列表。

    此前 frontmatter.py 已能解析 requires-bins / requires-any-bins / requires-env /
    requires-config / os，但解析结果无人消费——声明需要某可执行文件的技能即使系统
    没有也会被注册，直到调用时才失败。这里在注册期就判定，不满足则不进 prompt 目录。

    Returns:
        不满足的原因列表；空列表表示适用。
    """
    reasons: List[str] = []
    meta = resolve_open_claw_metadata(frontmatter)
    if meta is None:
        return reasons

    # 平台校验（os 字段，逗号分隔；常见值 linux/darwin/win32）
    if meta.os:
        current = {"win32": "win32", "windows": "win32"}.get(
            os.sys.platform, os.sys.platform
        )
        normalized = [o.strip().lower() for o in meta.os if o.strip()]
        aliases = {"windows": "win32", "macos": "darwin", "mac": "darwin", "linux": "linux"}
        accepted = {aliases.get(o, o) for o in normalized}
        if current not in accepted:
            reasons.append(f"平台不匹配：需要 {sorted(accepted)}，当前 {current}")

    requires = meta.requires or {}

    # 必需可执行文件（全部满足）
    bins = requires.get("bins") or []
    missing_bins = [b for b in bins if b and not shutil.which(b)]
    if missing_bins:
        reasons.append(f"缺少可执行文件：{', '.join(missing_bins)}")

    # 任一可执行文件（满足其一即可）
    any_bins = requires.get("anyBins") or []
    if any_bins and not any(shutil.which(b) for b in any_bins if b):
        reasons.append(f"缺少可执行文件（需其一）：{', '.join(any_bins)}")

    # 必需环境变量
    env_keys = requires.get("env") or []
    missing_env = [k for k in env_keys if k and not os.environ.get(k)]
    if missing_env:
        reasons.append(f"缺少环境变量：{', '.join(missing_env)}")

    # 必需配置项（检查 config.yaml 是否含该键）
    config_keys = requires.get("config") or []
    if config_keys:
        try:
            import yaml  # 局部导入：仅在有 requires-config 时需要
            cfg_path = Path("config") / "config.yaml"
            cfg: Dict[str, Any] = {}
            if cfg_path.is_file():
                cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            missing_cfg = [k for k in config_keys if k and k not in cfg]
            if missing_cfg:
                reasons.append(f"缺少配置项：{', '.join(missing_cfg)}")
        except Exception as e:  # noqa: BLE001 - 配置读取失败不应阻断注册
            logger.warning("SkillRegistry: 校验 requires-config 失败: %s", e)

    return reasons
