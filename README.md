# Nuwa（女娲）

一个实验性、研究性质的 AI Agent 原型：不微调模型权重，而是在 LLM 之外挂接一套状态与记忆模块，提供可跟踪的状态向量、情绪谱、图增强记忆与技能调用。仓库附带一个本地 Web 管理面板。

> **定位**：PoC / 研究原型，不是生产级系统，也不是"数字生命"。情绪、人格、自我进化等均由数学模型或简化算法驱动；语言输出完全取决于所接入的 LLM。各模块的接入程度不一（详见"已知限制"）。

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

## 目录

- [快速开始](#快速开始)
- [代码结构](#代码结构)
- [核心模块](#核心模块)
- [Web 服务与 API](#web-服务与-api)
- [技能系统](#技能系统)
- [配置说明](#配置说明)
- [测试](#测试)
- [部署](#部署)
- [开发指南](#开发指南)
- [已知限制](#已知限制)
- [文档与许可](#文档与许可)

## 快速开始

### 1. 环境准备

需要 Python 3.10+（`pyproject.toml` 要求 `>=3.10`）。

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

会话存储依赖 `sqlmodel` / `aiosqlite`（`nuwa_server/storage.py` 硬依赖），已在 `requirements.txt` 中声明。

`zvec`（向量库）在 `requirements.txt` 中列为必需，但代码对此做了降级处理：初始化失败仅记录日志并将 `store` 置为 `None`，服务仍可启动，只是无法进行向量召回。`sentence-transformers`、`openai`、`prometheus-client`、`psutil` 缺失时同样降级。Windows 上 PyTorch 若安装失败，可参考 `requirements.txt` 注释改用 CPU 版镜像源。

### 2. 配置 LLM

配置从 `config/config.yaml` 读取，核心字段：

```yaml
llm_base_url: "http://127.0.0.1:1234/v1"   # 需为兼容 OpenAI Chat Completions 的地址
llm_api_key: "your-api-key"
llm_model_name: "local-model"
```

仓库内现有的 `config/config.yaml` 填的是一个第三方网关地址与占位 token（`REPLACE_WITH_YOUR_KILO_AI_JWT`），**必须替换**或改用 `config/config_example.yaml`。未配置可用 LLM 时服务仍可启动，内核会返回降级提示（如"我无法连接到语言模型服务"）。

### 3. 启动 WebUI

```bash
python run_server.py --no-browser
# 默认 http://127.0.0.1:9119
```

参数：

- `--host 0.0.0.0`：允许局域网访问（先设置 `server.auth_token`）
- `--port 9000`：指定端口
- 不加 `--no-browser` 时尝试自动打开浏览器

前端构建产物已在 `nuwa_server/static/dist/`，无需单独启动前端。

### 4. 其他入口

```bash
python server_async.py       # 独立 WebSocket 服务，默认 127.0.0.1:8766
python main_async.py         # 控制台交互
python nuwactl.py --help     # 项目管理 CLI
```

`main_async.py` 启动前会检查 `zvec`（向量存储，硬依赖），缺失时给出安装提示并退出；`sentence-transformers` 缺失只提示并降级运行，不阻断启动。WebUI 与 WebSocket 入口不经过这段检查。

## 代码结构

三层，职责边界如下：

- `nuwa_core/`：内核、状态、记忆、情绪、技能与指标，不依赖 Web 框架
- `nuwa_core/model_hub.py`：多 API 聚合、模型目录嗅探与模型注册；`llm_model_name: auto` 时由 LLM 自主选模型
- `nuwa_core/intent.py`：意图生成（状态 → 提案 → 网关裁决，不执行）
- `nuwa_core/approval.py`：L3 动作人工审批队列（WebUI 与 CLI 共用）
- `nuwa_core/proactive_inbox.py`：WebUI 模式下主动消息的本地收件箱
- `nuwa_core/mcp/`：MCP Server（暴露自身能力）与 Client（消费外部 Server）
- `nuwa_memory/`：记忆层独立 SDK（注入式 embedding，zvec 缺失时自动降级内存存储）
- `scripts/evals/memory_recall_bench.py`：记忆检索 Recall@k 对照实验；结果见 `reports/memory_recall.md`
- `nuwa_server/`：FastAPI 应用、路由、会话存储（SQLModel + aiosqlite）、内核单例
- `frontend/`：React 18 + TypeScript + Vite 6 单页应用，构建产物由 FastAPI 托管

主链路（数据实际经过的路径）：

```text
用户输入 (WebUI / SSE / WebSocket)
        │
        ▼
NuwaKernelAsync.process_input()  ──►  NuwaState
        │                              17 维状态向量（契约见 STATE_VECTOR_FIELDS）：
        │                              1 energy + 1 entropy + 8 情绪 + 2 drives
        │                              + 1 rapport + 3 神经递质 + 1 对话强度
        ├─ BioRhythm / PID ──────────► 精力、社交饥渴等生理量
        ├─ GraphEnhancedMemoryCortex ──► 向量召回 + 图关联
        │    ├─ MemoryCortex（zvec，可降级）
        │    ├─ MemoryGraph（networkx）
        │    └─ MemoryDreamer / MemoryConsolidator
        ├─ SkillRegistry ────────────► <skill>name</skill> 显式调用
        └─ RiemannianSemanticField ──► 势能 / 梯度 / 状态演化（实验算法，已接入主链路，可用 enable_semantic_field 关闭）

LLM 输出 ←── prompt 组装（人格 + 状态 + 技能目录 + 召回记忆）
```

## 核心模块

下表按代码实际内容描述，未接入主链路的模块已标注。

| 模块 | 文件 | 代码中的实际功能 |
| --- | --- | --- |
| 异步内核 | `nuwa_core/nuwa_kernel_async.py` | `process_input` / `process_input_stream`、状态加载、缓存、LLM 调用；LLM 不可用时走降级回复 |
| 状态模型 | `nuwa_core/nuwa_state.py` | 8 维情绪谱（joy/anger/sadness/fear/trust/anticipation/disgust/surprise）、energy/entropy/rapport、2 个 drive、3 个神经递质（cortisol/dopamine/oxytocin，情绪惯性载体）、对话强度；`to_vector()` 按 `STATE_VECTOR_FIELDS` 契约产出 17 维；状态持久化 |
| 生物节律 | `nuwa_core/drive_system.py` | `BioRhythm` 与 `PIDController`，管理精力与社交饥渴 |
| 自适应 PID | `experimental/adaptive_pid.py` | PID 控制器 + 一个简化版 PPO agent（含裁剪与训练逻辑）。**实验模块，未接入内核主链路**；状态维度已对齐 17 维契约，无 torch 时禁用自适应 |
| 黎曼语义场 | `nuwa_core/riemannian_semantic_field.py` | 势能、切空间投影、指数映射、黎曼梯度、状态演化与稳定性校验 |
| 图增强记忆 | `nuwa_core/memory_graph.py` | `GraphEnhancedMemoryCortex`（组合 MemoryCortex + MemoryGraph）、记忆读写、情绪加权召回、访问计数同步、图导出 |
| 记忆皮层 | `nuwa_core/memory_cortex.py` | zvec 向量存储封装、embedding 模型加载、情绪/时间加权召回 |
| 记忆图 | `nuwa_core/memory_graph.py` | `MemoryGraph`：networkx 图、社区检测、访问计数、轨迹查询 (`graph_memory.py` 另有同名历史实现) |
| 梦境与巩固 | `nuwa_core/memory_dreamer.py`、`memory_consolidation.py` | 分层巩固、摘要、遗忘；在内核初始化时创建 |
| 自我进化 | `nuwa_core/self_evolution*.py` | 状态管理 + 一个独立的 Q-learning / 经验回放实现（`self_evolution_rl.py`）；内核主链路只导入 `self_evolution_state` |
| 技能注册表 | `nuwa_core/skills/skill_registry.py` | 三源技能合并、frontmatter 解析、正文懒加载、启停状态持久化 |
| 指标采集 | `nuwa_core/metrics_collector.py` | 缓存 / 召回 / LLM 调用等指标；依赖可选，缺失时只记日志 |

最小内核用法：

```python
import asyncio
from nuwa_core import NuwaKernelAsync

async def main():
    kernel = NuwaKernelAsync(
        project_name="nuwa",
        data_dir="data",
        base_url="http://127.0.0.1:1234/v1",
        api_key="local",
        model_name="local-model",
    )
    result = await kernel.process_input("你好")
    print(result["reply"])   # 返回字典含 reply；LLM 不可用时为降级提示

asyncio.run(main())
```

记忆与图谱：

```python
from nuwa_core.memory_graph import GraphEnhancedMemoryCortex

cortex = GraphEnhancedMemoryCortex(project_name="nuwa", data_dir="data")
memory_id = cortex.store_memory("用户偏好简洁的界面", {"importance": 0.8})
results = cortex.recall_by_emotion("界面偏好", top_k=5)
graph_data = cortex.export_graph(limit=300)
```

## Web 服务与 API

服务入口 `nuwa_server/app.py`，统一前缀 `/api`。配置 `server.auth_token` 后，除静态页面外均需携带 `X-Auth-Token`（或 `?token=`）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/chat` | SSE 流式对话；body 可带 `model`（`auto` 或已注册模型 ID，单次生效）；事件：`meta` → `delta`* → `skill_loaded`? → `done` / `error` |
| GET/POST | `/api/sessions` | 会话列表 / 新建会话 |
| GET/PUT/DELETE | `/api/sessions/{sid}` | 会话详情 / 改名 / 删除 |
| GET | `/api/search` | 消息全文搜索 |
| GET | `/api/status` | 内核状态、运行时长（`uptime_seconds` / `uptime_hint`）、心跳状态、模型路由摘要、技能摘要、最近会话 |
| GET | `/api/models` | 已注册模型、API provider、auto 模式与最近使用的模型 |
| POST | `/api/models/discover` | 嗅探任意 OpenAI 兼容端点的 `/models` 目录（不写配置，供编辑器填充） |
| POST | `/api/models/refresh` | 刷新已配置 provider 的模型目录，运行时同步注册为资产 |
| GET | `/api/skills` | 技能目录（含来源与冲突） |
| GET | `/api/skills/{name}` | 单条技能详情（按需加载正文） |
| PUT | `/api/skills/{name}/toggle` | 技能启停 |
| POST | `/api/skills/reload` | 重新扫描技能目录 |
| GET | `/api/memory` | 语义检索记忆 |
| GET | `/api/memory/graph` | 记忆图节点 / 边 / 社区 / 统计 |
| GET | `/api/memory/{memory_id}/trajectory` | 单条记忆的演化轨迹 |
| GET/PUT | `/api/config` | 读取 / 保存 `config/config.yaml`；PUT 后心跳/意图阈值/语义场开关、LLM 连接与多模型注册立即生效，需重启的键通过 `requires_restart` 返回 |
| GET | `/api/logs`、`/api/logs/files` | 日志查看（文件名白名单校验） |
| GET | `/api/analytics` | Token / 消息量统计 |
| GET/POST/PUT/DELETE | `/api/cron` | 定时任务 CRUD |
| POST | `/api/cron/{job_id}/run` | 立即执行定时任务 |
| GET | `/api/assets` | 资产清单与授权状态 |
| POST/DELETE | `/api/assets/{asset_id}/grant` | 授予 / 撤销资产操作权 |
| GET | `/api/audit` | 技能与意图的裁决审计（最新在前） |
| GET | `/api/intents` | 最近的意图提案与网关裁决 |
| POST | `/api/intents/generate` | 按当前驱动力生成意图（只提案，不执行） |
| GET | `/api/approvals` | L3 人工审批队列（WebUI 与 CLI 共用） |
| POST | `/api/approvals/{id}/decide` | 批准 / 拒绝；批准后才发送并写审计 |
| GET | `/api/proactive/messages` | 已发送的主动消息（WebUI 默认落在本地收件箱） |

关于 SSE：`/api/chat` 用 `event: <name>\ndata: <json>` 格式。`skill_loaded` 事件在流式过程中累积到列表，随 `done` 事件前的处理一并发给用户端，并非在技能触发瞬间单独推送。

管理面板侧边栏共 **12 个面板入口**：状态、技能、模型路由、会话、记忆、分析、定时任务、日志、配置、资产、意图、审计；另有主聊天界面。对话台顶部有模型选择器：`auto · 自主选择` 或指定已注册模型（含用户资产），选择只影响当前浏览器并随每次请求发送，服务端仍按资产授权裁决。前端源码在 `frontend/src/`，依赖 React 18、TypeScript、Vite 6、Tailwind CSS 3、zustand、lucide-react；记忆图谱用原生 Canvas 2D 自写力导向布局，无额外图可视化依赖。

## 技能系统

技能注册表合并三类来源（见 `nuwa_core/skills/skill_registry.py` 头部注释）：

1. `SKILL.md` 标准卡片（Agent Skills 规范，YAML frontmatter 提供 `name` / `description`）
2. dsh 技能包布局（`<dir>/plugins/<plugin>/skills/<skill>/SKILL.md` 及 `<dir>/<skill>/SKILL.md`）
3. Python AgentSkill（继承 `nuwa_core.skills.agent_skills.AgentSkill`）

注入 prompt 时只放 `name + description`（单条最长 500 字符），正文仅在模型输出 `<skill>name</skill>` 标记时按需读取。

默认扫描目录（`SkillRegistry.DEFAULT_SKILLS_DIRS`）：`skills/`、`data/nuwa/skills/`、`~/.dsh/skills/`。Web 服务的注册表单例另按配置构造为 `<data_dir>/<project_name>/skills/` 与仓库 `skills/`。启停状态保存在数据目录的 JSON 文件中。

`SkillManager` 已退化为薄适配层：发现、匹配、执行统一委托 `SkillRegistry`，ClawHub 的安装/卸载/搜索仍由它保留；Web 服务与内核共用同一个注册实例，避免“页面看到的技能”和“实际执行的技能”不一致。不可满足 `requires-*` / `os` 声明的技能会标为 `eligible=False`，不进 prompt 目录，也不可被执行；`user-invocable` / `disable-model-invocation` 在技能调用循环中生效。

MCP 已双向接入：`nuwa_core/mcp/server.py` 把记忆检索、状态查询、技能目录暴露为 MCP tools（stdio JSON-RPC，`nuwactl mcp serve`）；`nuwa_core/mcp/client.py` 启动外部 MCP Server，把其 tools 注册为统一技能。两侧调用都经过能力网关裁决。真实 stdio 子进程的端到端联调见 `tests/integration/test_mcp_process_e2e.py`。

记忆层可脱离内核独立使用：

```python
from nuwa_memory import MemoryClient, HashingEmbedding

client = MemoryClient("demo", data_dir="./data", embedding=HashingEmbedding())
client.remember("用户喜欢周末徒步")
hits = client.recall("周末爱好", top_k=3)
```

`HashingEmbedding` 零依赖、可复现；换成 SentenceTransformer 实例即可获得真实语义质量。Recall@k 对照实验：`python scripts/evals/memory_recall_bench.py --out reports/memory_recall.json`。

仓库自带技能：`skills/find-skills`、`skills/multi-search-engine`、`skills/find-skills-0.1.0`。

- 实现说明：`nuwa_core/skills/README.md`（若存在）
- 使用指南：`docs/AgentSkills使用指南.md`

## 配置说明

`config/config.yaml` 的主要段落（以现有文件为准）：

| 段落 | 关键字段 |
| --- | --- |
| LLM | `model_providers`（唯一模型入口，须注册模型后才能对话）、`llm_model_name`（`auto` 或具体模型 ID）、`llm_temperature`、`llm_max_tokens`；`llm_api_key` 仅作为 provider 未配置密钥时的回退；单模型直连路径已移除，保存后立即生效 |
| 多模型聚合 | `model_providers`（多 OpenAI 兼容端点，支持 `/models` 自动嗅探）、`model_auto_discover`/`auto_discover`（自动嗅探开关）、`models`（模型归属 / 能力描述）、`model_decision_model`（auto 决策模型）；保存后重建 `ModelHub` 立即生效，`llm_model_name: auto` 启用自主选择 |
| 需重启 | `server`、`project_name`、`data_dir`、`model_dir`、`mcp`、`channels`、`metrics_port`；这些配置涉及监听端口、存储路径或外部连接，保存后不会热更新 |
| 生物节律 | `energy_recovery_rate`、`energy_consumption_base`、`energy_consumption_system`、`energy_critical_threshold` |
| 记忆 | `memory_ttl_days`、`memory_max_retrieval`、`memory_emotion_weight` |
| 缓存 | `cache_enabled`、`cache_ttl`、`cache_vector_maxsize`、`cache_response_maxsize`、`cache_memory_maxsize`、`cache_state_maxsize` |
| 内存优化 | `memory_history_max`、`memory_warning_mb`、`memory_critical_mb`、`memory_cleanup_interval` |
| 状态与梦境 | `state_save_interval`、`state_file_name`、`dream_interval`、`dream_batch_size` |
| 主动对话 | `active_dialogue_cooldown`、`social_hunger_threshold`、`active_trigger_probability` |
| 系统与实验开关 | `enable_heartbeat`、`intent_interval`（心跳生成意图间隔，默认 30s）、`enable_debug_mode`、`log_level`、`enable_semantic_field`（黎曼语义场，默认开启） |
| 项目路径 | `project_name`、`data_dir`、`model_dir` |
| 渠道 | `channels.feishu`（现有配置启用）、`channels.dingtalk` / `channels.wecom`（注释示例） |
| Web 服务 | `server.host`、`server.port`、`server.auth_token` |
| MCP | `mcp.servers`（外部 Server 列表：`name` / `command` / `args` / `env` / `enabled`；Server 侧固定启用） |

环境变量覆盖（按代码实际读取）：

- Web 服务：`NUWA_SERVER_HOST`、`NUWA_SERVER_PORT`、`NUWA_AUTH_TOKEN`（`nuwa_server/service.py`）
- LLM：`NUWA_LLM_API_KEY`、`NUWA_LLM_BASE_URL`、`NUWA_LLM_MODEL_NAME`（覆盖顶层字段，并填充 `model_providers` 中的占位 provider）
- WebSocket / 指标：`NUWA_WS_HOST`、`NUWA_WS_PORT`、`NUWA_METRICS_PORT`、`NUWA_METRICS_HOST`（`server_async.py`）
- 日志级别：`NUWA_LOG_LEVEL`（`nuwa_core/logging_config.py`）
- 向量后端选择：`NUWA_VECTOR_BACKEND`（`nuwa_core/memory_cortex.py`，当前仅实现了 zvec）
- 技能注册表数据目录：`NUWA_DATA_DIR`（`nuwa_core/skills/skill_registry.py`）
- `NuwaConfig.from_env()` 支持用 `NUWA_` 前缀覆盖任意配置键（如 `NUWA_LLM_BASE_URL`），但需显式调用，并非所有入口都经过它

> 仓库中的 `config/config.yaml` 含占位凭据与第三方网关地址，部署前必须替换；不要提交真实密钥。

## 测试

全部测试已收拢到 `tests/`（`pyproject.toml` 的 `testpaths = ["tests"]`），项目根的 `conftest.py` 统一注入项目根路径。

```bash
pytest tests/unit -q
pytest tests/integration -q
```

常用回归（收拢后的位置）：

| 测试 | 位置 | 覆盖 |
| --- | --- | --- |
| `test_web_server.py` | `tests/integration/` | Web API / SSE / 会话 / 鉴权 / uptime 语义 |
| `test_dream_e2e.py` | `tests/integration/` | 梦境全流程（Mock LLM） |
| `test_skill_registry_compat.py` | `tests/unit/` | 三源技能合并与渐进式披露 |
| `test_full_system.py` | `tests/integration/` | 全系统链路：17 维契约 → 意图 → 网关、语义场、审批、记忆、进化 |
| `test_mcp_process_e2e.py` | `tests/integration/` | MCP 真实 stdio 子进程的握手/工具列表/调用链路 |
| `test_nuwa_memory_sdk.py` | `tests/unit/` | 记忆层 SDK 的注入式 embedding / 图召回 / 降级 |
| `test_config_reload.py` / `test_metrics_entry.py` | `tests/unit/` | 配置热重载分类 / 指标服务入口接线 |
| `test_graph_passthrough.py` | `tests/unit/` | 图记忆透传与访问计数同步 |
| `test_consolidation.py` | `tests/unit/` | 记忆巩固 |
| `test_emotion_dynamics.py` | `tests/unit/` | 情绪动力学 |
| `test_persona_merge.py` | `tests/unit/` | 人格合并 |
| `test_vector_store.py` | `tests/unit/` | zvec 存储接口 |

**已知问题（测试套件）**：

- `tests/run_real_llm_test.py` 需要真实 LLM，直接 `pytest` 会挂起，需 `--ignore=tests/run_real_llm_test.py`；
- `tests/unit/test_kernels.py`、`tests/unit/test_semantic_field.py`、`tests/integration/test_full_system.py`、`tests/test_time_travel.py`、`tests/test_monitoring_integration.py` 存在过期用例（引用已变更的旧 API），当前为失败状态，待单独清理；
- `tests/performance/test_benchmark.py` 可收集但无有效用例。

一次性诊断脚本（如 `test_config.py`、`test_core.py`、`verify_vector_fix.py` 等）已删除：其中 `test_config.py` 会直接改写真实配置文件。

## 部署

`docker-compose.yml` 默认编排：WebUI 核心服务 + Prometheus + Grafana + Node Exporter。

```bash
# 上服务器：LLM 密钥用环境变量注入，不写进挂载的 config.yaml
export NUWA_LLM_API_KEY="<你的密钥>"
docker compose up -d --build
# 打开 http://<服务器IP>:9119
docker compose logs -f nuwa-core

# 一键冒烟检查（前端/API/指标/心跳）
python scripts/docker_smoke.py --base http://<服务器IP>:9119 --docker
docker compose down
```

一条 `docker compose up` 即可获得 WebUI：镜像采用多阶段构建（Node 构建前端 → Python 运行时），默认启动 `run_server.py --no-browser --host 0.0.0.0 --port 9119`，健康检查探测 `/api/status`。

端口：9119（WebUI）、8080（指标 JSON）、8081（Prometheus 指标）；Prometheus 在 9090，Grafana 在 3000，Node Exporter 在 9100。

**指标服务**：`run_server.py`（WebUI 默认/Docker CMD）已启动 8080/8081 指标服务，监听地址由 `NUWA_METRICS_HOST=0.0.0.0` 控制（容器外可访问）；`NUWA_METRICS_ENABLED=0` 可关闭。WebSocket 服务仍是可选 profile：

```bash
docker compose --profile ws up -d --build   # 额外启动 WebSocket(8766)
```

**上服务器安全提示**：默认 `auth_token` 为空，暴露到公网前请在 `config/config.yaml` 设置 `server.auth_token`，客户端请求带 `X-Auth-Token` 头；冒烟脚本用 `--token` 参数。

**LLM 配置**：`NUWA_LLM_API_KEY` / `NUWA_LLM_BASE_URL` / `NUWA_LLM_MODEL_NAME` 环境变量会覆盖 `config.yaml`（仅内存，不写回），便于多环境部署；不设置则使用 config.yaml 的值（仓库默认是占位符，对话会降级）。

挂载卷：`./data`、`./logs`、`./config`（WebUI 容器）、`./config/prometheus.yml`、`./monitoring/grafana/`。

## 开发指南

前端开发模式（API 代理到 9119）：

```bash
cd frontend
npm install
npm run dev            # http://127.0.0.1:5173
npm run build          # tsc --noEmit && vite build，产物写入 nuwa_server/static/dist/
```

后端保持 `python run_server.py --no-browser` 运行；修改前端源码后需重新 `npm run build`。

新增技能：在 `skills/` 下创建 `<name>/SKILL.md`，带 YAML frontmatter（`name`、`description`），正文即按需加载的技能内容。

新增测试：Web API 用例放入 `tests/integration/`；核心算法不变量放入 `tests/unit/`。项目根的 `conftest.py` 已统一注入项目根路径，新增测试无需自行处理 `sys.path`。

## 已知限制

- **可选依赖降级**：zvec、sentence-transformers、openai SDK、prometheus-client、psutil 缺失时以日志告警降级；此时向量召回、embedding、LLM 调用、指标等功能不可用。
- **指标服务端口**：`run_server.py`（WebUI 默认/Docker CMD）启动 JSON 指标端口 8080；监听地址由 `NUWA_METRICS_HOST` 控制（容器部署设 `0.0.0.0`，默认 `127.0.0.1`）。`NUWA_METRICS_ENABLED=0` 可关闭。8081 的 Prometheus 端点需 `prometheus-client`。
- **配置热重载有边界**：`PUT /api/config` 立即生效心跳开关/间隔、意图阈值、语义场开关；LLM 连接、监听地址等需要重建的配置通过 `requires_restart` 返回，前端配置面板会显示提示。
- **实验模块与主链路边界**：`experimental/` 存放未接入内核主链路的算法（当前为 `adaptive_pid.py`，PPO）。黎曼语义场虽属实验性算法，但已被主链路的记忆检索惊奇门控与语义演化分析依赖，故保留原位，可用配置项 `enable_semantic_field` 关闭。Q-learning 自我进化（`self_evolution_rl.py`）被 `kernel_di.py` 实际调用，同样保留原位。
- **项目为实验性原型**：API、内部状态字段与技能格式仍可能调整。

## 文档与许可

- `docs/README.md`：文档索引
- `docs/架构演进方案.md`：记忆巩固、梦境与人格演化设计
- `docs/自检报告.md`、`docs/部署总结.md`：历史验证与部署记录
- `docs/AgentSkills使用指南.md`、`docs/自我进化使用指南.md`、`docs/自适应PID使用指南.md`、`docs/黎曼几何语义场使用指南.md`：模块说明
- `config/config_example.yaml`：配置参考

`LICENSE` 文件为 Apache License 2.0，`pyproject.toml` 的许可证元数据与之一致。
