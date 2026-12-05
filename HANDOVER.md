# 交接文档（Handover）

> 编写时间：2026-12-05
> 对应提交：`f0db399` → `1344b81`（最新，含控制台改造与 Docker 联调准备）
> 工作区状态：干净，无未提交改动；本地 WebUI 已实跑（http://127.0.0.1:9119）

本文档面向接手本项目的开发者，说明**当前状态、本轮改了什么、什么还没验证、下一步怎么做**。

---

## 一、项目定位（先读这段）

Nuwa 是**实验性、研究性质**的 AI Agent 原型：不微调模型权重，而是在 LLM 之外挂接一套状态与记忆模块，提供可跟踪的状态向量、情绪谱、图增强记忆与技能调用。附带本地 Web 管理面板。

它有两条明确的技术主线，**不要混淆**：

1. **状态驱动的人格** —— 17 维状态向量（情绪谱 + 神经递质 + 驱动力）驱动行为
2. **资产与授权** —— 三类资产 + 风险分级 + 能力网关，决定"它能做什么"

技术栈：Python 3.11+ / FastAPI / zvec（向量存储）/ React 18 + Vite 6 + Tailwind 3 + zustand。

**源码入口**：
- `nuwa_core/nuwa_kernel_async.py` —— 内核主链路（`process_input` 是核心）
- `nuwa_core/nuwa_state.py` —— 状态模型 + 17 维向量契约
- `nuwa_core/assets.py` / `capability_gateway.py` / `audit.py` —— 资产、网关、审计
- `nuwa_core/intent.py` —— 意图生成（状态 → 提案 → 网关裁决，不执行）
- `nuwa_server/app.py` / `routes_admin.py` —— Web 服务与 API
- `frontend/` —— WebUI 源码（构建产物输出到 `nuwa_server/static/dist/`）

---

## 二、本轮完成了什么（10 个 commit）

| 提交 | 内容 |
| --- | --- |
| `f0db399` | 归档 8 个过程性文档到 `docs/archive/`，收拢 8 个根目录测试到 `tests/` |
| `84c8737` | 更新 README 测试章节 |
| `483fe06` | Docker 多阶段构建，一条命令起 WebUI；修 `main_async.py` 的 lancedb 误报 |
| `dc07c96` | 技能入口三处缺陷修复 + 元数据真正消费 |
| `559347c` | 实验模块隔离（PPO 移入 `experimental/`，黎曼场加开关） |
| `fab9dd2` | 17 维状态向量契约 + PPO 维度修正 + 数值保护 |
| `458da46` | README 同步到 17 维与实验模块隔离 |
| `b1015c2` | 技能执行止血 + 审计日志 |
| `b7e6ea9` | 清理过期测试，修语义场梯度边界缺陷 |
| `0db7d17` | 资产注册表 + 授权记录 + 能力网关 |
| 意图生成 | 状态 → 意图提案 → 网关裁决（不执行）+ API |
| 心跳接入 | 主内核心跳每秒推进生理、按间隔生成意图；WebUI 生命周期接入 |
| 17 维补全 | `self_evolution_rl.get_state_vector()` 委托契约；修复无 torch 时 `nn` 未定义；清理全部“13 维”过期文档与假绿测试 |
| 前端面板 | WebUI 新增资产、意图、审计三个面板；意图面板含 L3 审批按钮与主动消息记录 |
| 技能大一统 | `SkillRegistry` 成为唯一事实来源；`SkillManager` 退化薄适配；WebUI 与内核共用注册实例；MCP tool 可注册为技能 |
| L3 闭环 | `approval.py` 人工审批队列；WebUI + CLI 双通道裁决；批准后经 `on_message_callback` 发送并写审计 |
| MCP | Server 暴露记忆/状态/技能目录；Client 消费外部 Server；两侧共用能力网关 |
| 指标入口修复 | `run_server.py`（WebUI 默认/Docker CMD）启动 8080 指标；`MetricsConfig.host` 支持 `NUWA_METRICS_HOST=0.0.0.0`（旧版硬编码 localhost 容器外不可达） |
| 配置热重载 | `PUT /api/config` 立即生效：心跳开关/间隔、意图阈值、语义场开关、LLM 连接与多模型注册；监听端口/存储路径/外部渠道连接返回 `requires_restart` 明确提示 |
| 全系统测试重写 | `tests/integration/test_full_system.py` 从 7 个 skip 改为 12 个真实用例（17 维契约→意图→网关、语义场、审批、记忆、进化持久化） |
| 路线 A 支撑 | 独立 `nuwa_memory` SDK（注入式 embedding + 内存存储降级）+ `scripts/evals/memory_recall_bench.py` Recall@k 对照实验与报告 |
| MCP 真实联调 | `tests/integration/test_mcp_process_e2e.py`：真实 stdio 子进程跑 initialize/tools/list/tools/call/注册链路 |

### 2.1 状态向量：17 维契约（重要）

`nuwa_core/nuwa_state.py` 的模块级常量是**单一事实来源**：

```python
STATE_VECTOR_FIELDS = (
    "energy", "system_entropy",
    *EMOTION_KEYS,          # 8 维情绪谱
    *DRIVE_KEYS,            # 2 个驱动力
    "rapport",
    *NEUROTRANSMITTER_KEYS, # 3 个神经递质
    "conversation_intensity",
)
STATE_VECTOR_DIM = 17
```

**任何消费状态向量的代码必须从这里取维度与顺序，不得自行拼装或截断。**

为什么是 17：3 个神经递质（cortisol/dopamine/oxytocin）本来就在 `NuwaState` 里、且已在 `drive_system.apply_stimulus` 参与运算，只是从未进入向量。纳入后 PPO 和语义场才能看到"情绪惯性"。

### 2.2 资产模型（重要）

三类资产，**授权是资产从"用户"流向"它"的唯一通道**：

| 类别 | 包含 | 默认权限 |
| --- | --- | --- |
| `user` 用户资产 | 代码库、文件、账号、社交、日程、资金、用户指定的模型 | **不可见、不可用**；仅明确授权 read/execute 后可读取和调用 |
| `agent` 它的资产 | 记忆图谱、状态、技能库、工作区、Nuwa 自有的模型 | **L0 自主**：可读写、可调用、可销毁、可消耗（限声明的操作） |
| `delegated` 授权资产 | 用户显式授予的部分 | 按授权范围，带期限、可撤销 |

风险分级决定是否需要人工点头：

- **L0** Nuwa 自主资产（读写/调用/销毁/消耗）→ 自动 + 审计
- **L1** 只读授权 → 自动 + 审计
- **L2** 可逆写入 → 自动 + 审计（可撤销）
- **L3** 不可逆/外部副作用 → **必须人工确认**；用户资产经授权 read/execute 后可读取和调用，但副作用仍需确认

### 2.3 能力网关

所有动作的唯一入口：

```
意图 → 资产判定 → 风险分级 → 授权检查 → 执行 → 审计
```

任一环节不通过即终止，**终止原因也写入审计**。

风险推断优先级：技能显式声明 > 文本信号（L3/L2/L1 正则） > **保守默认 L3**（未知副作用宁可多要一次确认）。

### 2.4 关键修复（都是真 bug，不是重构）

1. **技能管理器单例错配**：`process_input` 调用 `get_skill_manager(self.skills_dir)` 却丢弃返回值，随后 `find_skill`/`execute_skill` 走模块级便捷函数 → 命中全局单例 → 配置的技能目录可能失效、多内核实例互相覆盖。
2. **PPO 维度错位**：`_state_to_vector` 自造 15 维向量（3 基础 + 3 drives + 6 情绪截断 + 3 派生量），靠"补零/截断到 17"硬凑长度——**维度恰好匹配所以不报错，但语义完全错位**（把 joy 当 sadness 喂给网络）。
3. **无 torch 假装自适应**：`select_action` 退化为纯随机探索却仍被当作控制使用 → 改为明确禁用。
4. **定时任务无授权执行**：cron 与用户对话走同一条链路，技能匹配即执行、无确认，而 clawhub 技能可 `subprocess.run` → `allow_skills=False` 止血。
5. **授权漏洞**：`is_authorized` 对 agent 资产直接 `return True`，使技能资产未声明的 `delete`/`send` 被无条件放行 → 改为校验操作类型。
6. **语义场梯度边界**：`verify_stability` 用 `< 100.0` 判定，而梯度在 `compute_riemannian_gradient` 内被裁剪到**正好 100.0**，浮点误差（`100.00000000000001`）导致合法状态被误判为不稳定。
7. **状态数值污染**：LLM 输出可能带 NaN/Infinity/字符串，一旦进入状态向量就会被持久化到 `state.json` → `_apply_state_update` 入口清洗。

---

## 三、当前测试状态

```bash
python -m pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q
# 225 passed, 5 skipped in 70.13s
```

分层：本轮新增指标入口 2 个、配置热重载 5 个、全系统 12 个（原 7 个 skip）、SDK 4 个、MCP 进程联调 5 个、多模型/资产语义 12 个、模型路由 API 2 个、provider 环境变量覆盖 1 个、模型目录嗅探核心 5 个、嗅探 API 3 个、模型配置热更新 3 个、对话台模型切换 6 个、模型参数联动与单模型回退移除 5 个。skip 从 12 降至 5：`test_full_system.py` 的 7 个废弃 skip 已被真实用例替换；剩余 5 个为缺 sentence-transformers（3）/prometheus-client（1）/需真实 LLM（1）。

前端 `npm run build`（含 `tsc --noEmit`）通过，产物已写入 `nuwa_server/static/dist/`；Docker 多阶段构建本机无 docker 命令，待服务器实测。模型目录嗅探已用本地模拟 OpenAI 端点做端到端联调，`/api/models/discover` 正确返回嗅探到的 2 个模型。

**注意**：`pytest` 直接跑会挂起，必须排除 `tests/run_real_llm_test.py`（需要真实 LLM）。

### 3.1 被跳过的测试及原因

| 测试 | 原因 | 是否该恢复 |
| --- | --- | --- |
| ~~`test_full_system.py`（7 个）~~ | **已按当前架构重写**：12 个真实用例，覆盖 17 维契约→意图→网关、语义场、审批闭环、记忆降级、进化持久化 | 已完成，不再是回归缺口 |
| `test_time_travel.py`（2 个） | 缺 `sentence-transformers`，`embedding_model` 为 None，记忆无法存储 | 装依赖后自动恢复 |
| `test_time_travel.py`（1 个） | 需要真实 LLM（LM Studio） | 可选 |
| `test_riemannian_integration.py`（1 个） | 缺 `sentence-transformers` | 装依赖后自动恢复 |
| `test_monitoring_integration.py`（1 个） | 缺 `prometheus-client` | 装依赖后自动恢复 |

**这些跳过都写了明确 `reason`，且没有靠放宽断言让测试变绿**——放宽会让测试失去意义。

---

## 四、环境依赖现状

| 依赖 | 状态 | 影响 |
| --- | --- | --- |
| `zvec` | OK | 向量存储 |
| `sentence_transformers` | **MISSING** | 记忆向量召回、embedding 不可用（内核降级运行） |
| `prometheus_client` | **MISSING** | 指标只写日志，无 `/metrics` |
| `psutil` | **MISSING** | 系统资源监控受限 |
| `torch` | **MISSING** | PPO 自适应控制禁用（基础 PID 仍工作） |

以上缺失**都不阻断启动**，内核会降级并告警。

---

## 五、尚未验证的事项（重要）

已完成全量回归（最新 211 passed / 5 skipped），但以下**外部依赖与端到端场景仍未实跑**，不要误判为已验证：

### 5.1 Docker 实测（本机无 docker，服务器待联调）

本地已实跑 `python run_server.py --no-browser`（WebUI 9119 + 指标 8080 均 200，8 项冒烟检查全过），**容器内构建仍未实跑**。上服务器步骤：

```bash
export NUWA_LLM_API_KEY="<密钥>"   # 由 NUWA_LLM_* 环境变量覆盖 config.yaml，不落盘
docker compose up -d --build
python scripts/docker_smoke.py --base http://<服务器IP>:9119 --docker
```

本轮已修的风险点：
- `.dockerignore` 原来排除 `package-lock.json`（`npm ci` 必失败降级为 `npm install`）、未排除 `frontend/node_modules`（111MB Windows 原生模块进构建上下文）——已修。
- `run_server.py` 已启动 8080/8081 指标服务，`NUWA_METRICS_HOST=0.0.0.0` 使容器外可访问（此前硬编码 localhost）。
- LLM 密钥可通过 `NUWA_LLM_API_KEY` / `NUWA_LLM_BASE_URL` / `NUWA_LLM_MODEL_NAME` 注入，3 个单测覆盖（含"不写回 yaml"）。
- 上服务器前需设置 `server.auth_token`，否则 API 无鉴权暴露。

仍需服务器验证：多阶段构建的前端产物路径（`COPY --from=frontend /nuwa_server/static/dist/`）、`zvec>=0.8.0` 在目标镜像 Python 3.11 的安装、`--profile ws` 的 WebSocket 服务。

### 5.2 运维问题（本轮已修两项）

- ✅ **指标服务入口已修**：`run_server.py`（WebUI 默认/Docker CMD）启动指标收集器；`MetricsConfig.host` 支持 `NUWA_METRICS_HOST`，修复旧版硬编码 `localhost` 导致容器端口映射后外部不可达。可用 `NUWA_METRICS_ENABLED=0` 关闭。
- ✅ **配置热重载已做**：`PUT /api/config` 立即生效心跳开关/间隔、意图阈值、语义场开关、LLM 连接与多模型注册；`server`/`project_name`/`data_dir`/`model_dir`/`mcp`/`channels` 等通过 `requires_restart` 明确提示（前端配置面板会显示）。
- ⚠️ **8081 Prometheus 仍不可用**：当前环境缺 `prometheus-client`；装上后 `MetricsCollector` 会在 `http_port+1` 启动。

### 5.3 17 维改动的影响面

`to_vector()` 从 13 维变 17 维，**所有消费状态向量的代码都要核对**。本轮已全局核对并补全：`experimental/adaptive_pid.py`、`self_evolution_rl.py` 都委托 `to_vector()`；前端/注释里的“13 维”全部纠正为“8 维情绪谱 / 17 维状态向量”。`tests/unit/test_emotion_dynamics.py` 的 `check()` 原本只打印不断言（假绿），已改为失败即抛错，并把契约断言改为 17 维。

### 5.4 渠道真实连通与 MCP 外部 Server

- 飞书/钉钉/企微渠道代码存在，但**真实连通从未验证**；路线 B 的主动消息目前通过 `on_message_callback` 抽象，WebUI 默认落到本地收件箱（`nuwa_core/proactive_inbox.py`），CLI 才注入飞书等真实渠道。
- ✅ **MCP 真实进程联调已做**：`tests/integration/test_mcp_process_e2e.py` 启动真实 Python 子进程跑 stdio JSON-RPC，验证 `initialize` / `tools/list` / `tools/call` / 网关拦截 / `register_mcp_tools` 全链路（5 个用例）。仍未与 Claude Desktop 等第三方客户端联调（协议自实现，未用官方 SDK）。

### 5.5 路线 A 对照实验与记忆层 SDK（本轮完成）

- ✅ 独立 SDK：`nuwa_memory/`（`MemoryClient` / `HashingEmbedding` / `InMemoryStore`），注入式 embedding，zvec 缺失时自动降级内存存储，不依赖 LLM/Web/授权网关。
- ✅ 对照实验：`scripts/evals/memory_recall_bench.py` + 基准集（12 条记忆 / 6 查询），三种策略 keyword / vector / graph，输出 Recall@1/3/5 到 `reports/memory_recall.json`，解读见 `reports/memory_recall.md`。
- ⚠️ 结果边界：哈希 embedding 下三类策略 Recall@3/5 均为 0.8333，图增强 Recall@1 反而下降到 0.3333（提示图权重需调参）；**这不是语义质量评测**，真实质量需本地模型下 `--embedding sentence-transformers` 重跑。

---

## 六、下一步做什么

### 6.1 意图生成（批次 6.5 最后一步，已完成）

`nuwa_core/intent.py` 已落地，批次 6.5 五步（止血 → 审计 → 资产 → 网关 → 意图）全部完成：

- 从 drives 映射：`social_hunger > 0.6` → 沟通类（目标 `user.channel.message/send`，预估 L3）；`curiosity > 0.6` → 探索类（目标 `agent.memory/read`，预估 L0）。非法 / NaN 驱动力按 0 处理，不触发；
- 意图 schema：类型、目标、理由、所需资产、风险预估、证据、状态与网关裁决；
- **意图只提案、不执行**：`IntentEngine.propose()` 把每条意图交给 `CapabilityGateway.check_target()`，结果写入审计（`permitted` 表示获准但**未执行**）；即便裁决允许，也不会调用技能或发消息；
- 资产侧新增 `user.channel.message` 占位资产（user 类，默认不可用；授权后 L3 仍需人工确认），让"想说话"有明确边界；
- 网关新增 `check_target()`：对已登记资产做统一裁决，目标不存在按 L3 保守拦截；意图自报风险只抬不降；
- 内核提供 `generate_intents()` / `recent_intents()`，管理 API 为 `GET /api/intents` 与 `POST /api/intents/generate`。

**心跳自动触发已接入**：`NuwaKernelAsync.start_heartbeat()` 不再是空实现——每秒推进 `drive_system.update(dt)`，每 `intent_interval` 秒调用 `_intents.propose()`。WebUI 的 `app.py` lifespan 在启动时调用、关停时停止；CLI（main_async/server_async）原本就调用这两个方法，现在真正生效。

避免双重计数的关键：`process_input` 末尾的 `_tick_physiology()` 在心跳运行期间直接返回（心跳已是生理 tick 的唯一来源）；心跳停止后按轮次 tick 保持原行为。心跳的 dt 封顶 60 秒，离线时长由加载时的离线衰减处理。

配置：`config.yaml` 的 `enable_heartbeat`（默认 true）与 `intent_interval`（默认 30 秒）由内核直读；关闭心跳后 `start_heartbeat()` 不创建任务，按轮次 tick 仍工作。

**心跳本身仍不执行动作**：它只生成提案、把 `needs_confirmation` 的 L3 意图放进审批队列（不调用技能、不发消息、不触发 `on_message_callback`）。这是刻意边界。

### 6.2 本轮已决策并完成

用户决策：**批次 7 以路线 B（个人伴侣）为主 + A（记忆引擎）能力支撑 + 工具/伙伴闭环；技能按方案收敛；L3 走 WebUI + CLI 双确认；MCP 做 Server + Client**。

| 事项 | 状态 |
| --- | --- |
| 前端资产 / 意图 / 审计面板 | 已完成；侧栏已收敛为统一「控制台」入口 + 分组设置面板（总览/智能/安全治理/系统），意图面板含 L3 审批按钮与已发送主动消息 |
| 批次 6 技能大一统 | 已完成：`SkillRegistry` 唯一事实来源，`SkillManager` 薄适配，WebUI 与内核共用实例 |
| 批次 7 路线 B 闭环 | 已完成最小闭环：心跳提案 → L3 审批队列 → WebUI/CLI 裁决 → `on_message_callback` → 本地收件箱/真实渠道 → 审计 |
| L3 人工确认 | 已完成：`nuwa_core/approval.py`；未批准绝不执行；拒绝/批准都写审计 |
| 批次 8 MCP | 已完成 Server + Client 双向接入；tools 调用共用能力网关 |
| 多模型聚合 | 已完成 `ModelHub`：多 provider 注册、`llm_model_name: auto` 由 LLM 自主选模型、模型作为 agent/user 资产经网关裁决；支持 `/models` 目录自动嗅探（启动补全空列表 + 手动嗅探/刷新）；模型连接与注册清单保存后重建运行时立即生效；对话台顶部模型选择器支持单次请求 `auto`/指定模型，流式与非流式链路统一走网关与审计；控制台新增「模型路由」面板与结构化模型注册编辑器；计费未接入，调用写审计 |

### 6.3 仍待办

| 事项 | 说明 |
| --- | --- |
| Docker 实测 | 见 5.1；本机无 `docker` 命令无法实跑，已备好 `scripts/docker_smoke.py`，待服务器上一键联调 |
| 渠道真实连通 | 飞书/钉钉/企微代码存在但未验证；WebUI 默认只写本地收件箱 |
| MCP 第三方客户端 | 已做真实进程联调，但未与 Claude Desktop 等官方客户端对接（协议自实现） |
| 记忆评测深化 | 扩大基准集（>50 组）、引入 MRR/nDCG、图增强权重调参、真实 embedding 重跑 |
| 前端构建实测 | `tsc --noEmit` 与 `vite build` 已通过；Docker 多阶段构建本机无 docker 命令，待服务器实测 |
| 计费模块 | 用户明确暂不接入；模型调用与 token 估计已写审计，后续可直接接计费 |

---

## 七、踩过的坑（省时间）

1. **`experimental/adaptive_pid.py` 自带一个 `PIDController` 类**（接口 `compute(error, dt)`，无 `update`），与 `nuwa_core/drive_system.PIDController`（接口 `update(measurement)`）**是两个不同的类**。写测试时按后者写会失败。

2. **`nuwa_core/adaptive_pid.py` 是兼容垫片**，转发到 `experimental.adaptive_pid` 并发 `DeprecationWarning`。新代码应直接从 `experimental` 导入。

3. **黎曼语义场不能移走**——它在主链路被实际调用（记忆检索惊奇门控 + 语义演化分析）。已改为加 `enable_semantic_field` 配置开关。

4. **`self_evolution_rl` 也不能移走**——`kernel_di.py` 是真实调用（`SelfEvolutionRL(...)` 实例化），不是残留 import。

5. **批量正则改测试签名时**，`(self), tmp_path):` 是错误产物，正确为 `(self, tmp_path):`。`pytest.mark.skipif` 用布尔条件必须带 `reason=`。

6. **`docs/archive/` 下的文档不描述当前状态**，其中提到 LanceDB、TTS、MIT 许可均已失效。许可实为 Apache-2.0。

7. **`README.md` 曾严重过时**（声称 90%+ 覆盖率、v1.0.0、LanceDB），已按代码重写。若发现文档与代码不一致，**以代码为准并提交修正**。

---

## 八、快速上手命令

```bash
# 启动 WebUI（开发）
python run_server.py --no-browser
# 访问 http://127.0.0.1:9119

# Docker 一条命令（未实测，见 5.1）
docker compose up -d --build

# L3 审批（WebUI 与 CLI 共用队列）
python nuwactl.py approvals list
python nuwactl.py approvals approve <审批ID>
python nuwactl.py approvals reject <审批ID>

# MCP Server（stdio JSON-RPC，供外部客户端接入）
python nuwactl.py mcp serve

# 测试（必须排除 run_real_llm_test）
pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q

# 前端开发（需后端在 9119 运行）
cd frontend && npm install && npm run dev    # http://127.0.0.1:5173
npm run build                                # 产物写入 nuwa_server/static/dist/
```

**配置要点**：`config/config.yaml` 含占位凭据与第三方网关地址，部署前必须替换，不要提交真实密钥。`NUWA_AUTH_TOKEN` 设置后除静态资源外均需携带。

---

## 九、相关文档

| 文档 | 用途 |
| --- | --- |
| `README.md` | 项目总览、架构图、配置、部署、已知限制 |
| `PLAN.md` | 批次规划与依赖关系（含资产模型设计章节 6.5） |
| `docs/README.md` | 文档索引，标注了哪些历史文档已过时 |
| `docs/archive/` | 历史过程性文档，**非当前状态** |
