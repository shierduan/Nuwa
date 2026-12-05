# 交接文档（Handover）

> 编写时间：2026-12-05
> 对应提交：`f0db399` → `d8808ea`（共 13 个 commit）
> 工作区状态：干净，无未提交改动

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
| `user` 用户资产 | 代码库、文件、账号、社交、日程、资金 | **不可见、不可用** |
| `agent` 它的资产 | 记忆图谱、状态、技能库、工作区 | **可自主使用**（操作类型仍须在声明范围内） |
| `delegated` 授权资产 | 用户显式授予的部分 | 按授权范围，带期限、可撤销 |

风险分级决定是否需要人工点头：

- **L0** 只读自身 → 自动 + 审计
- **L1** 只读授权 → 自动 + 审计
- **L2** 可逆写入 → 自动 + 审计（可撤销）
- **L3** 不可逆/外部副作用 → **必须人工确认**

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
pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q
# 145 passed, 12 skipped, 1 warning
```

分层：unit 106 passed / integration 23 passed + 8 skipped / 根 tests 16 passed + 4 skipped。新增意图生成 5 个单测 + 2 个 Web API 用例，心跳接入 4 个单测。

**注意**：`pytest` 直接跑会挂起，必须排除 `tests/run_real_llm_test.py`（需要真实 LLM）。

### 3.1 被跳过的测试及原因

| 测试 | 原因 | 是否该恢复 |
| --- | --- | --- |
| `test_full_system.py`（7 个） | 基于**已废弃的参数化人格架构**（`update_cycle`/`cycle_count`/`adaptation_level`/`retrieve_memory`/`batch_size`/`state_dim` 全部移除） | 应按 17 维模型**重写**，不要修补 |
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

按用户要求，本轮**只做轻量静态检查（`py_compile` / YAML 解析 / 针对性单点自检），未跑全量测试套件**。以下必须验证：

### 5.1 批次 2 的 Docker 实测（完全未验证）

```bash
docker compose up -d --build
# 期望：http://localhost:9119 可访问 WebUI，/api/status 返回 200
docker compose logs -f nuwa-core
```

风险点：
- 多阶段构建的前端产物路径（`COPY --from=frontend /nuwa_server/static/dist/`）未实跑验证；
- vite 的 `outDir` 是 `../nuwa_server/static/dist`，在 `/build` 下构建时产物落在 `/nuwa_server/static/dist`，这点已核对源码但未实跑；
- `.dockerignore` 排除了 `tests/`、`docs/`、`examples/`，需确认没有误排必需文件。

### 5.2 已知但未处理的运维问题

- **指标服务只在 WebSocket 入口启动**：`run_server.py`（WebUI 默认入口）**不启动** 8080/8081 指标服务，`metrics_collector` 只在 `server_async.py` 里初始化。默认 profile 下这两个端口无响应，需 `docker compose --profile ws` 或单独跑 `server_async.py`。
- **`docker-compose.yml` 引用 `prometheus.yml` 的 8081 抓取目标**，与上面这条相关。
- **配置写入不热重载**：`PUT /api/config` 覆盖 `config.yaml`，已创建的内核单例不会重新读取，需重启。

### 5.3 17 维改动的影响面

`to_vector()` 从 13 维变 17 维，**所有消费状态向量的代码都要核对**。已核对：`experimental/adaptive_pid.py`（已改为委托 `to_vector()`）。未核对：是否有其他模块自行拼装状态向量（建议全局搜 `to_vector` 与硬编码 `13`/`17`）。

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

**仍然没有做**：心跳只生成意图提案并写审计，不调用技能、不发消息、不触发 `on_message_callback`；把 L3 沟通意图接到主动发消息通道属批次 7（路线 B），必须先补人工确认。`/api/status` 增加 `heartbeat` 字段便于观察是否运行。

### 6.2 其余待办

| 事项 | 说明 |
| --- | --- |
| 前端资产 / 意图面板 | `/api/assets`、`/api/audit`、`/api/intents` 已就绪，WebUI 未展示 |
| 批次 6 技能大一统 | 收敛三套实现（`SkillManager` / `SkillRegistry` / dsh 插件），**破坏性，需单独评审** |
| 批次 7 差异化主线 | 路线 A（记忆引擎）或路线 B（个人伴侣），需先决策 |
| 批次 8 MCP Server | 与授权模型共用 |
| 恢复 `test_full_system.py` | 按当前架构重写，不要修补 |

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
