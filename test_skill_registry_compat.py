"""
技能注册表兼容性测试
====================

验证三种技能来源的统一合并与渐进式披露:
1. Agent Skills 标准 (SKILL.md + YAML frontmatter)
2. dsh 技能包 (标准布局 + plugins/<plugin>/skills/<skill> 插件布局)
3. Python AgentSkill 类

运行: pytest test_skill_registry_compat.py -v
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nuwa_core.skills.skill_registry import SkillRegistry  # noqa: E402
from nuwa_core.skills.kernel_bridge import (  # noqa: E402
    extract_all_skill_invocations,
    extract_skill_invocation,
    skill_loop_turn,
)

SKILL_MD_STANDARD = """---
name: test-standard
description: "标准 Agent Skills 格式技能，用于验证 SKILL.md 解析。"
allowed-tools: "read_file, write_file"
version: "1.2.0"
---

# 测试技能

这是技能正文。当需要执行测试任务时，按以下步骤操作：

1. 第一步
2. 第二步
"""

SKILL_MD_DSH = """---
name: dsh-worker
description: "dsh 插件包内的技能，验证 plugins/<plugin>/skills/<skill> 布局。"
---

dsh 技能正文内容。
"""

SKILL_MD_DISABLED_DESC = """---
name: catalog-truncation
description: {desc}
---

正文
"""


def _make_dir(tmp: Path, rel: str, content: str) -> Path:
    p = tmp / rel
    p.mkdir(parents=True, exist_ok=True)
    (p / "SKILL.md").write_text(content, encoding="utf-8")
    return p


@pytest.fixture()
def skills_root(tmp_path):
    """构造包含三种来源的技能根目录"""
    _make_dir(tmp_path, "standard-skill", SKILL_MD_STANDARD)
    _make_dir(tmp_path, "plugins/my-bundle/skills/dsh-worker", SKILL_MD_DSH)
    # Python AgentSkill
    pkg = tmp_path / "py-skill-pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from nuwa_core.skills.agent_skills import AgentSkill\n"
        "class DemoSkill(AgentSkill):\n"
        "    def __init__(self):\n"
        "        super().__init__()\n"
        "        self.name = 'py-demo'\n"
        "        self.description = 'Python AgentSkill 测试技能'\n"
        "        self.keywords = ['demo']\n"
        "    async def execute(self, query, emotion_state, memory_context):\n"
        "        return self.format_response(True, {}, {}, '', 'ok')\n",
        encoding="utf-8",
    )
    return tmp_path


class TestRegistryMerge:
    """三源合并"""

    def test_all_sources_registered(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        assert reg.count() == 3
        sources = {s["source"] for s in reg.list_catalog()}
        assert sources == {"skill_md", "dsh_plugin", "agent_skill"}

    def test_dsh_plugin_layout(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        skill = reg.get_skill("dsh-worker")
        assert skill is not None
        assert skill.source == "dsh_plugin"
        assert skill.metadata.get("plugin") == "my-bundle"

    def test_agent_skills_standard_fields(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        skill = reg.get_skill("test-standard")
        assert skill.version == "1.2.0"
        assert skill.metadata.get("allowed_tools") == ["read_file", "write_file"]


class TestProgressiveDisclosure:
    """渐进式披露"""

    def test_catalog_only_summary(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        catalog = reg.list_catalog()
        assert all("body" not in e for e in catalog)
        assert len(reg.catalog_for_prompt().splitlines()) == 4  # 说明行 + 3 技能

    def test_load_body_strips_frontmatter(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        body = reg.load_body("test-standard")
        assert "技能正文" in body
        assert "frontmatter" not in body
        assert not body.startswith("---")

    def test_description_truncated_in_catalog(self, skills_root):
        long_desc = "很长的描述" * 200  # 1000 字符 > 500 截断阈值
        _make_dir(skills_root, "truncation-skill",
                  SKILL_MD_DISABLED_DESC.format(desc=f'"{long_desc}"'))
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        entry = next(e for e in reg.list_catalog() if e["name"] == "catalog-truncation")
        assert len(entry["description"]) <= 500

    def test_disabled_skill_hidden_from_prompt(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        reg.set_enabled("dsh-worker", False)
        assert "dsh-worker" not in reg.catalog_for_prompt()
        assert reg.load_body("dsh-worker") is None  # 停用技能不可加载


class TestSkillLoop:
    """<skill> 标记解析与重注入"""

    def test_extract_single(self):
        name, cleaned = extract_skill_invocation("好的，我来处理。<skill>test-standard</skill>开始执行。")
        assert name == "test-standard"
        assert "<skill>" not in cleaned
        assert "开始执行" in cleaned

    def test_extract_all_dedup(self):
        names = extract_all_skill_invocations("<skill>a</skill><skill>b</skill><skill>a</skill>")
        assert names == ["a", "b"]

    def test_loop_reinjection(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        needs, instruction, invoked = skill_loop_turn(reg, "我先加载技能<skill>test-standard</skill>再执行。", None)
        assert needs is True
        assert invoked == "test-standard"
        assert "[技能指令: test-standard]" in instruction
        assert "技能正文" in instruction

    def test_loop_no_tag(self, skills_root):
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        needs, instruction, invoked = skill_loop_turn(reg, "普通回复", None)
        assert needs is False
        assert invoked == ""
        assert instruction is None


class TestDedupAndConflict:
    """同名冲突：先到先得并记录"""

    def test_conflict_recorded(self, skills_root):
        # 两个目录都有同名技能
        _make_dir(skills_root, "dup-source-a", SKILL_MD_DSH.replace("dsh-worker", "dup-skill"))
        dup_b = _make_dir(skills_root, "plugins/other/skills/dup-skill", SKILL_MD_DSH.replace("dsh-worker", "dup-skill"))
        reg = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(skills_root / "states.json"))
        assert reg.count() == 4  # 3 基础 + dup-skill 1 个（重复的被忽略）
        conflicts = reg.get_conflicts()
        assert any(c["name"] == "dup-skill" for c in conflicts)

    def test_state_persistence(self, skills_root):
        state_file = skills_root / "states.json"
        reg1 = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(state_file))
        reg1.set_enabled("test-standard", False)
        reg2 = SkillRegistry(skills_dirs=[str(skills_root)], state_file=str(state_file))
        assert reg2.get_skill("test-standard").enabled is False
        reg2.set_enabled("test-standard", True)


class TestRealRepoSkills:
    """仓库内真实技能包（find-skills / multi-search-engine）"""

    def test_repo_skills_loaded(self):
        repo_skills = Path(__file__).parent / "skills"
        if not (repo_skills / "find-skills" / "SKILL.md").exists():
            pytest.skip("仓库技能目录不存在")
        reg = SkillRegistry(skills_dirs=[str(repo_skills)], state_file=str(tempfile.mktemp()))
        names = {s["name"] for s in reg.list_catalog()}
        assert "find-skills" in names
        assert "multi-search-engine" in names
        body = reg.load_body("find-skills")
        assert body and len(body) > 50
