# Nuwa 优化计划 v2（优先级已按用户决策重置）

> 版本：v2，2026-12-04
> 决策来源：用户明确指令
> 性质：**仅计划，未改动任何业务代码**

## 用户已确认的决策

1. **情感维度修正为 17 维**（不是原计划的 13 维）
2. **技能入口大一统**，兼容目前所有主流技能接入方法 **+ MCP**
3. **优先级重置**为三阶段：第一阶段（清理 + 30 秒开箱）最优先 → 第二阶段（差异化主线二选一）→ 第三阶段（降低理解成本）

---

## 一、调研结论：17 维如何落地（关键发现）

### 现状：13 维 vs 17 维的真相

`nuwa_state.py` 的 `to_vector()` 产出 **13 维**：

```
1 energy + 1 system_entropy + 8 emotional_spectrum + 2 drives + 1 rapport = 13
```

而 `adaptive_pid.py` 注释声称 **17 维**（"3 drives + 6 emotions + 3 额外状态"），与实际字段完全不符。

**重要发现：`NuwaState` 已经存在 3 个神经递质字段，但从未进入向量。**

```python
neurotransmitters: Dict[str, float] = {
    "cortisol": 0.0,   # 压力激素
    "dopamine": 0.5,   # 快乐激素
    "oxytocin": 0.3,   # 依恋激素
}
```

这 3 个字段在 `drive_system.apply_stimulus` 的生理调制中**已实际参与运算**（皮质醇压制正面情绪、多巴胺加速悲伤代谢、催产素对抗皮质醇），是"情绪惯性"的载体，且注释明确"必须持久化"。

### 17 维的自然构成（推荐方案）

```
13 现有维度
 + 3 神经递质（cortisol / dopamine / oxytocin）   ← 已在状态中，语义完整
 + 1 conversation_intensity（对话强度）           ← 已在状态中，用于衰减计算
 = 17 维
```

**为什么这个方案好**：
- 不需要发明新字段，17 维全部来自 `NuwaState` 已有的、已在参与运算的字段；
- 神经递质是情绪动力学的核心（决定同样刺激在不同时刻的不同反应），纳入向量后 PPO/黎曼场才真正能看到"情绪惯性"；
- `conversation_intensity` 补齐了 `adaptive_pid` 注释里"额外状态"的语义。

**备选方案（若你希望扩展情绪谱本身）**：把 8 维 Plutchik 情绪扩展为 11 维（如增加 interest / shame / guilt），使情绪谱本身达 17 维。**不推荐**：会改动 prompt 契约、`personality.py` 的 `<state_update>` 指令、情绪衰减逻辑和已有测试，破坏面大。

> **需你确认**：采用"13 + 3 递质 + 1 强度 = 17"的推荐方案，还是扩展情绪谱本身？

---

## 二、调研结论：技能大一统与 MCP 的真实障碍

### 三套并行实现

| 实现 | 文件 | 被谁使用 |
| --- | --- | --- |
| `SkillRegistry` | `skills/skill_registry.py` | WebUI `/api/skills` |
| `SkillManager` | `skills/skill_manager.py` | **内核 `process_input`** |
| `workspace` | `skills/workspace.py` | 内核 import 其 prompt 构建函数 |

**已确认缺陷**：内核调用 `get_skill_manager(self.skills_dir)` 却丢弃返回值，实际走模块级全局单例 → 配置的技能目录可能不生效。

### 主流技能接入方式现状

| 接入方式 | 现状 | 缺口 |
| --- | --- | --- |
| SKILL.md（Agent Skills 规范） | ✅ 支持 | 元数据解析后无人消费 |
| dsh 插件布局 | ✅ 支持 | 同上 |
| Python AgentSkill 类 | ✅ 支持 | 加载失败仅写日志，WebUI 不可见 |
| **OpenClaw 元数据** | ⚠️ 解析器已有（`frontmatter.py`、`skill_types.py`） | `requires-bins`/`env`/`os`/`install`/`invocation` 全部未消费 |
| **MCP Server** | ❌ 无任何实现 | 需从零建设 |
| MCP Tool / Resource 映射 | ❌ 无 | 同上 |

### MCP 接入的技术路径（新增）

当前项目**零 MCP 代码**。要兼容 MCP，需新增：

1. **MCP Client 侧**（消费外部 MCP Server 作为技能）：
   - 依赖：`mcp` 官方 Python SDK（需评估是否引入，或自实现 JSON-RPC over stdio/SSE）；
   - 能力：启动/管理 MCP Server 进程、发现 tools/resources/prompts、把 tool 映射为内核可调用技能；
   - 关键问题：MCP tool 的调用是**结构化参数**（JSON Schema），而当前技能调用是**关键词匹配 + 文本 query**（`find_skill(query)`）——需要新增"工具调用"通道，不能只靠 prompt 里的 `<skill>name</skill>` 标记。

2. **MCP Server 侧**（把 Nuwa 暴露为 MCP Server，供其他框架调用）：
   - 暴露记忆检索、图谱查询、状态查询等能力；
   - 这与第二阶段"路线 A：记忆层封装成 SDK 或 MCP Server"直接呼应，**建议在第二阶段一并做**。

**结论：MCP 不是"加个适配器"，而是新增一条结构化工具调用链路。** 建议分两步：第二阶段先做 Server 侧（暴露自己，收益明确且与路线 A 契合），MCP Client 侧（消费外部 Server）作为后续扩展。

---

## 三、第一阶段：清理噪音 + 打通"30 秒开箱"（最优先）

### 1.1 清理仓库根目录

**过程性文档**（归档到 `docs/archive/` 或删除）：
- `CLEANUP_SUMMARY.md`、`FINAL_SYNC_REPORT.md`、`GITHUB_SYNC_SUMMARY.md`、`TTS_MIGRATION_REPORT.md`、`VECTOR_FIX_SUMMARY.md`、`PROJECT_SEPARATION.md`、`CHAT_CHANNELS_INTEGRATION.md`、`部署文档.md`

**建议**：移入 `docs/archive/` 而非删除（保留历史可追溯），并在 `docs/README.md` 标注"历史过程记录，非当前文档"。

**根目录 8 个测试收拢到 `tests/`**：

| 文件 | 目标位置 | 需处理 |
| --- | --- | --- |
| `test_web_server.py` | `tests/integration/` | `sys.path.insert` 需改为指向项目根；`NUWA_DATA_DIR` 默认值依赖 `Path(__file__).parent` |
| `test_skill_registry_compat.py` | `tests/unit/` | 同上 |
| `test_graph_passthrough.py` | `tests/unit/` | 同上 |
| `test_consolidation.py` | `tests/unit/` | 同上 |
| `test_dream_e2e.py` | `tests/integration/` | 同上 |
| `test_emotion_dynamics.py` | `tests/unit/` | 同上 |
| `test_persona_merge.py` | `tests/unit/` | 同上 |
| `test_vector_store.py` | `tests/unit/` | 同上 |

**关键风险**：这 8 个文件**全部用 `sys.path.insert(0, dirname(__file__))` 注入项目根**，移到 `tests/xxx/` 后路径会变成 `tests/unit/`，导致 `import nuwa_core` 失败。
**方案**：统一改用 `conftest.py` 在项目根注入 `sys.path`（pytest 的 rootdir 机制），或每个文件改为 `Path(__file__).resolve().parents[2]`。**推荐 conftest 方案**，一处生效。

**注意**：`pyproject.toml` 的 `testpaths = ["tests"]` 已就位，收拢后 `pytest` 一条命令即可跑全部——这正是收拢的收益。

### 1.2 隔离实验模块（需谨慎）

**调研发现：并非所有"实验模块"都能简单移走。**

| 模块 | 实际引用情况 | 隔离策略 |
| --- | --- | --- |
| `riemannian_semantic_field` | ⚠️ **主链路多处实际调用**：`nuwa_kernel_async` 的记忆检索（1251-1280 行）、语义分析（1338-1365 行）；另被 `graph_memory`、`kernel_di`、`memory_optimizer` 引用 | **不能移走**。改为"配置开关显式启用 + 文档标注实验性" |
| `adaptive_pid` / PPO | ✅ 仅 `__init__.py` 导出 + 测试引用，内核**未使用** | 可移入 `experimental/`，或保留原位但从 `__init__.py` 移除导出 |
| `self_evolution_rl`（Q-learning） | ⚠️ 被 `kernel_di.py`、`memory_cortex.py` 引用 | 需先确认这两个引用是实际调用还是残留 import，再决定 |
| `memory_dreamer` / `memory_consolidation` | ✅ 内核初始化时创建并实际使用 | **不是实验模块**，是记忆主线核心（路线 A 主角） |

**建议方案**：
1. 新建 `experimental/` 目录，放入 `adaptive_pid.py`（PPO）；
2. `riemannian_semantic_field` **保留原位**，但增加 `enable_semantic_field` 配置开关（默认开启，因主链路依赖），文档标注"实验性算法，已接入主链路"；
3. `self_evolution_rl` 先查清 `kernel_di`/`memory_cortex` 的引用性质再定；
4. `nuwa_core/__init__.py` 不再默认导出实验模块（`PPOAgent` 等），改为显式导入。

### 1.3 修通 Docker 与一键启动

**现状**：`Dockerfile` 只 COPY `nuwa_core/`、`scripts/`、`skills/`、`config/`，**不含 `nuwa_server/` 与 `frontend/`**，启动命令是 `python server_async.py` → Compose 起不来 WebUI。

**改造方案**：
1. `Dockerfile` 增加多阶段构建：
   - 阶段 1（node）：`frontend/` 装依赖 + `npm run build` → 产出 `nuwa_server/static/dist/`；
   - 阶段 2（python）：COPY `nuwa_server/`、`frontend/` 源码与构建产物；
2. `CMD` 改为 `python run_server.py --no-browser --host 0.0.0.0 --port 9119`；
3. `docker-compose.yml` 的 `nuwa-core` 服务：端口映射增加 `9119:9119`，环境变量设 `NUWA_SERVER_HOST=0.0.0.0`，卷挂载保持 `./data`、`./logs`、`./config`；
4. 保留原 WebSocket/指标服务作为可选 profile（如 `docker compose --profile ws up`），避免端口与职责混乱；
5. **健康检查**改用 HTTP（`curl -f http://localhost:9119/api/status`），替代当前 `python health_check.py`；
6. **验证标准**：`docker compose up -d --build` 后，宿主机 `http://localhost:9119` 能打开 WebUI，`/api/status` 返回 200。

**修复 `main_async.py` 的 lancedb 误报**：
- 现状：检查 `pyarrow` + `lancedb`，实际存储是 zvec；
- 改为检查 `zvec`（并保留 sentence-transformers 的可选提示），错误信息给出正确安装命令。

---

## 四、第二阶段：差异化主线（需你二选一）

### 路线 A（推荐）：可解释的 Agent 长期记忆与梦境巩固引擎

**核心**：把 `GraphEnhancedMemoryCortex` + `MemoryDreamer` 抽成项目主角。

**为什么推荐**：这是项目**唯一已有实质积累**的差异化能力——图记忆、情绪加权召回、梦境巩固、Canvas 2D 可视化都已实现，且有测试（`test_graph_passthrough`、`test_consolidation`、`test_dream_e2e`）。相比之下路线 B 依赖的渠道（飞书/钉钉/企微）虽有代码但从未验证过真实连通。

**具体工作**：
1. **对照实验**（最有说服力的部分）：
   - 构造多轮长对话基准数据集（需设计：多轮对话 + 事实埋点 + 跨会话提问）；
   - 对比三组：① 仅向量召回 ② 向量 + 图关联 ③ 向量 + 图 + 梦境巩固；
   - 指标：召回准确率（Recall@k）、Token 开销、端到端延迟；
   - 产出：`benchmarks/` 目录 + 结果报告（可复现脚本）。
2. **记忆层 SDK 封装**：`pip install nuwa-memory` 可独立使用，不依赖 WebUI/LLM；
3. **MCP Server**：把记忆检索、图谱查询、状态查询暴露为 MCP tools（与"技能大一统"的 MCP 部分合并做）。

### 路线 B：带生物节律的本地个人伴侣

**核心**：打通渠道 + Cron + BioRhythm 主动对话，主打"本地隐私、长期记忆、作息节律"。

**风险提示**：`chat_channels/` 下飞书/钉钉/企微三个渠道**代码存在但真实连通未验证**；飞书 SDK（`lark-oapi`）已不在 requirements 的必需列表中。选这条路需先补渠道端到端验证，工作量与不确定性都高于路线 A。

**注意**：路线 B 与路线 A **不是互斥的**，但同时推进会稀释精力。建议先 A（技术影响力、可验证），B 作为后续应用层扩展。

---

## 五、第三阶段：降低理解与验证成本

1. **README 顶部加动图**：15–30 秒 GIF，展示记忆图谱演化 + 状态面板变化。
   - **制作方式**：需要先有可运行服务 + 录屏工具（可考虑用 headless 浏览器自动化截图序列合成 GIF）；
   - **注意**：动图会显著增加 README 体积，建议控制在 5MB 内，或用外链。
2. **小粒度 commit**：后续按功能特性拆分，避免再出现"一个 commit 改 185 个文件"。
3. **Release Tag**：稳定可运行后打 `v0.1.0`，附 changelog。

---

## 六、技能大一统 + MCP 的实施位置

**建议放在第二阶段之前或并行**，因为它同时影响第一阶段（Docker 镜像要包含哪些代码）和第二阶段（路线 A 需要 MCP Server）。

### 6.1 统一入口（保留全部现有接入方式）

**目标**：`SkillRegistry` 成为唯一事实来源，`SkillManager` 退化为薄适配层（或废弃扫描逻辑）。

**兼容矩阵（必须全部保留）**：

| 接入方式 | 统一后如何处理 |
| --- | --- |
| SKILL.md（Agent Skills） | `SkillRegistry` 继续支持 |
| dsh 插件布局 | 继续支持 |
| Python AgentSkill 类 | 继续支持，**加载失败必须可见** |
| OpenClaw 元数据 | 启用 `requires-*` / `os` / `install` 校验，不满足则 `eligible=False` 且不进 prompt |
| `user-invocable` / `disable-model-invocation` | 在 `kernel_bridge` 调用循环中生效 |
| **MCP Server tools** | 新增 adapter：把 MCP tool 映射为 Registry 技能（结构化参数调用） |

### 6.2 关键修复（第一阶段就应做，因为影响正确性）

1. **修单例错配**：内核持有自己的 `SkillManager`/`SkillRegistry` 实例，不再丢弃返回值；
2. **暴露加载失败**：`SkillRegistry` 增加 `_errors`，`/api/skills` 与 `/api/status` 返回 `errors`，前端显示失败分组；
3. **元数据真正消费**：依赖校验 + 适用性判定。

### 6.3 MCP 分两步

- **Server 侧**（第二阶段，与路线 A 一起）：暴露记忆/图谱/状态能力；
- **Client 侧**（后续）：消费外部 MCP Server 作为技能，需新增结构化工具调用链路。

---

## 六·五、资产模型与意图驱动行动（探索性，用户已确认需要）

> 背景：用户提出"状态驱动的人格既然会主动交流，为什么不会因情感驱动去写代码、执行操作、刷抖音、回消息？"
> 结论：不是设计上禁止，而是**意图生成、能力边界、授权确认三个环节全部缺失**。作为探索项目，用户确认需要建设，并要求区分三类资产。

### 6.5.1 为什么现在不会（现状事实）

| 环节 | 现状 | 代码位置 |
| --- | --- | --- |
| 主动触发 | 心跳每秒 tick → 累积 `social_hunger` → 超阈值 0.6 → 概率触发 → 生成 1-2 句话 | `kernel_di.py` `_check_active_dialogue_trigger` / `initiate_active_dialogue` |
| 动作空间 | **只有"说一句话"**，prompt 写死"主动发起一个简短话题" | 同上 |
| 技能匹配 | `find_skill(query)` 关键词打分（阈值 40），输入是用户输入文本；主动触发时无输入 | `skill_manager.py` |
| 能力范围 | 无写文件、无终端、无浏览器操作；`web_fetch` 仅抓网页 | `skills/` |
| 授权 | **无**。`execute_skill_async` 匹配到即执行，无审批无审计 | `skill_manager.py` |

### 6.5.2 已存在的危险缺口（必须先处理）

**定时任务与用户对话走同一条链路**：

```python
# nuwa_server/routes_admin.py
async def _execute_prompt(self, prompt: str) -> str:
    result = await kernel.process_input(prompt, system_instruction="[定时任务] 请完成以下事项并给出简要结论。")
```

含义：只要技能匹配上，**无论谁触发**（用户说话 / 定时任务 / 未来的主动意图）都会直接执行；而 `clawhub.py` 技能可 `subprocess.run`，**全权限、无沙箱、无确认**。

**结论**：现状是"现在不会主动做，但一旦配上对应技能 + 定时任务就会做，且无任何拦截"。**授权层必须先于能力层建设。**

### 6.5.3 三类资产模型

| 资产类别 | 包含 | 默认权限 |
| --- | --- | --- |
| **用户资产** | 代码库、文件、账号、社交、日程、资金 | **不可见、不可用** |
| **它的资产** | 记忆图谱、状态数据、技能库、工作区、自身凭据 | **可自主使用** |
| **授权资产** | 用户显式授予的部分用户资产 | **按授权范围使用**，带期限、可撤销 |

**核心规则**：授权是资产从"用户"流向"它"的**唯一通道**；未授权的用户资产等同不可见。

### 6.5.4 风险分级（决定是否需要人工确认）

| 级别 | 类型 | 示例 | 策略 |
| --- | --- | --- | --- |
| **L0** | 只读自身资产 | 读记忆、查状态、检索图谱 | 自动执行 + 审计 |
| **L1** | 只读授权资产 | 读指定目录、查日程 | 自动执行 + 通知用户 |
| **L2** | 可逆写入 | 写草稿、改配置、建分支 | 按策略（可设"仅工作区"） + 可撤销 |
| **L3** | 不可逆 / 外部副作用 | 发消息、发布内容、删除、转账 | **必须人工确认** |

### 6.5.5 能力网关（所有动作的唯一入口）

```
意图 → 资产判定 → 风险分级 → 授权检查 → 执行 → 审计
```

任一环节不通过即终止，**终止原因也写入审计**。

### 6.5.6 意图生成（状态 → 想做什么）

- 从 drives 映射意图类型：`social_hunger` 高 → 沟通类；`curiosity` 高 → 探索类；
- 意图需定义 schema（类型、目标、理由、所需资产、风险级别预估）；
- 意图**不能直接执行**，只能提交给能力网关。

### 6.5.7 项目现有基础（可复用）

| 已有能力 | 位置 | 用途 |
| --- | --- | --- |
| `fact_book` 事实账本 | `nuwa_state.py` | 存储用户事实（姓名、关系），且已有"拒绝梦境覆盖事实"的保护逻辑 |
| 记忆 metadata | `memory_cortex.py` | 可承载资产标签 |
| 渠道 `send_message` | `chat_channels/*` | 主动发消息的现成通道 |
| 审计落盘范式 | `storage.py`（SQLModel + aiosqlite） | 可复用做审计日志表 |
| Web 鉴权 token | `nuwa_server/app.py` | 用户身份识别 |

**完全缺失**：资产注册表、授权记录、风险分级、审计日志、意图生成。

### 6.5.8 实施顺序（不可颠倒）

1. **最小止血**：给现有技能执行加"需确认"开关（当前唯一无授权执行入口是定时任务路径）；
2. **审计先行**：所有技能执行记录审计日志（谁触发、什么技能、什么参数、结果）；
3. **资产注册表 + 授权记录**：三类资产建模、授权授予/撤销/期限；
4. **风险分级 + 能力网关**：统一拦截点，替代散落的 `execute_skill_async` 直调；
5. **意图生成**：最后做，因为它产生的新动作必须已经有网关兜底。

**为什么顺序不能颠倒**：先补"能力"再补"授权"（先给写文件、执行命令的技能），主动性与定时任务会立刻变成不受控的执行通道。

### 6.5.9 与其他批次的关系

- 依赖**批次 5**（技能入口修复）与**批次 6**（技能大一统）：网关要挂在统一入口上，否则要拦截多处；
- 与 **MCP** 强相关：MCP Server 暴露能力时同样需要"谁能调用什么"，建议共用授权模型；
- 与**路线 B**（个人伴侣）强相关：主动发消息是 L3 外部副作用，授权层是其前置条件。

---

## 七、修订后的批次与依赖

| 批次 | 内容 | 依赖 | 风险 |
| --- | --- | --- | --- |
| **1** | 清理根目录文档 + 测试收拢 `tests/`（含 conftest 路径方案） | 无 | 低 |
| **2** | Docker 一键启动（多阶段构建 + 9119 + 健康检查）+ 修 lancedb 误报 | 无 | 中 |
| **3** | 实验模块隔离（PPO 移入 `experimental/`，黎曼场加开关） | 无 | 中（黎曼场在主链路，需谨慎） |
| **4** | 17 维落地（`to_vector` 扩为 17 维 + PPO 维度修正 + 数值保护） | 批次 3 | 中 |
| **5** | 技能入口修复（单例错配、加载失败可见、元数据消费） | 无 | 低 |
| **6** | 技能大一统（收敛三套实现，保留全部接入方式） | 批次 5 | **高（破坏性，需单独评审）** |
| **6.5** | **资产模型与授权（止血 → 审计 → 资产注册表 → 能力网关 → 意图生成）** | 批次 5、6 | **高（安全地基，顺序不可颠倒）** |
| **7** | 第二阶段主线（路线 A 或 B） | 批次 1-6.5 | 高 |
| **8** | MCP Server 侧（与授权模型共用） | 批次 6.5、7 | 中 |
| **9** | 第三阶段（动图、小粒度 commit、v0.1.0） | 全部 | 低 |

**建议顺序**：1 → 2 → 5 → 6 → 6.5 → 3 → 4 → 7 → 8 → 9

理由：
- 批次 1、2 直接达成"30 秒开箱体验"这一最优先目标；
- 批次 5 是低风险正确性修复；
- **批次 6.5（资产与授权）必须排在批次 7（差异化主线）之前**：路线 B 的主动发消息属 L3 外部副作用，路线 A 的 MCP 暴露能力同样需要授权模型，否则等于在无授权前提下放大能力；
- 批次 6.5 内部顺序（止血 → 审计 → 资产 → 网关 → 意图）**不可颠倒**。

### 7.1 本轮收尾补完（2026-12-05）

批次 1–8 的主体实现已全部落地；本轮补齐收尾项并恢复验证覆盖：

| 补完项 | 位置 | 说明 |
| --- | --- | --- |
| 指标入口 | `run_server.py` / `nuwa_core/metrics_collector.py` | WebUI 默认入口启动指标；`NUWA_METRICS_HOST` 修复容器端口映射不可达 |
| 配置热重载 | `nuwa_core/nuwa_kernel_async.py` / `nuwa_server/routes_admin.py` | 安全项立即生效，需重建项返回 `requires_restart` |
| 全系统测试 | `tests/integration/test_full_system.py` | 废弃架构的 7 个 skip → 12 个当前架构真实用例 |
| 路线 A 支撑 | `nuwa_memory/` / `scripts/evals/memory_recall_bench.py` | 独立记忆 SDK + Recall@k 基准与报告（`reports/memory_recall.md`） |
| MCP 进程联调 | `tests/integration/test_mcp_process_e2e.py` | 真实 stdio 子进程端到端 5 用例 |

剩余外部依赖项（Docker 实测、渠道真实连通、第三方 MCP 客户端、真实 embedding 语义评测）见 `HANDOVER.md` 第五章。

---

## 八、需要你确认的决策点

> 2026-12-05 已确认：17 维采用推荐方案；过程性文档归档；黎曼场保留 + 开关；资产先做三类 + 网关 + 意图；技能按方案收敛；**批次 7 以路线 B 为主 + A 能力支撑 + 工具/伙伴闭环**；L3 走 WebUI + CLI 双确认；MCP 做 Server + Client；执行节奏为按功能提交。下列条目保留为决策依据记录。

1. **17 维构成**：采用"13 + 3 递质 + 1 对话强度"（推荐，全是现有字段），还是扩展情绪谱本身？
2. **第二阶段主线**：路线 A（记忆引擎，推荐）还是路线 B（个人伴侣）？
3. **过程性文档**：归档到 `docs/archive/`（推荐，可追溯）还是直接删除？
4. **黎曼语义场**：它在主链路被实际调用（记忆检索 + 语义分析），**不能简单移走**。确认采用"保留原位 + 配置开关 + 文档标注实验性"？
5. **MCP 范围**：本轮只做 Server 侧（暴露自己），Client 侧（消费外部 MCP）留后续？
6. **执行节奏**：每批次完成后先给你看 diff 再提交，还是直接提交？
7. **资产模型范围**：先做"三类资产 + 风险分级 + 审计"（够用），还是同时做意图生成（让状态真正驱动行动）？建议先做前者。
8. **L3 确认方式**：人工确认走 WebUI 弹窗，还是命令行提示？（探索项目建议先做 WebUI，可视化更清楚）

---

## 九、明确不做的事

- 不重写内核架构，不引入新的数学模型；
- 不替换前端技术栈（React 18 + Vite 6 + Tailwind 3 + zustand）；
- 不替换向量库（zvec）；
- 不做 TTS / 多模态；
- 不做真实插件沙箱（仅声明与审计）；
- 不动 `data/` 下的运行时数据。
