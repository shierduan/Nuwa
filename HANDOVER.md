# 交接文档（Handover）

> 更新时间：2026-12-06 14:30 GMT+8
> 最新代码提交：`6cb0525 auth: 移除应用层token鉴权，改由反向代理负责网页安全`（详见第十节部署状态）
> 工作区：仅 `config/config.yaml`（用户本地 API Key，勿提交）；人格优先级改动已提交
> 本地 WebUI：运行于 `http://127.0.0.1:9119`，`/api/models` 返回 200；指标服务 8080

本文档面向接手者，说明**当前状态、已完成的改动、验证边界与下一步**。文档与代码冲突时，以代码为准。

---

## 一、项目定位

Nuwa 是实验性 AI Agent 原型：不微调模型权重，而是在 LLM 之外挂接状态、记忆、人格、技能与授权体系。

两条主线不要混淆：

1. **状态驱动的人格** —— 17 维状态向量驱动情绪、内驱力与行为
2. **资产与授权** —— 三类资产 + 风险分级 + 能力网关，决定“它能做什么”

技术栈：Python 3.11+ / FastAPI / React 18 + Vite 6 + Tailwind 3 + Zustand。

核心入口：

- `nuwa_core/nuwa_kernel_async.py` —— 生产内核（`process_input` / `process_input_stream`）
- `nuwa_core/nuwa_state.py` —— 状态模型 + 17 维向量契约
- `nuwa_core/personality.py` —— 人格设定与系统提示词构建
- `nuwa_core/model_hub.py` —— 多 provider / 多模型注册与 `auto` 路由
- `nuwa_core/assets.py` / `capability_gateway.py` / `audit.py` —— 资产、网关、审计
- `nuwa_core/intent.py` / `approval.py` / `proactive_inbox.py` —— 意图、L3 审批、主动消息
- `nuwa_server/app.py` / `routes_admin.py` —— Web 服务与管理 API
- `frontend/` —— WebUI 源码，构建产物输出到 `nuwa_server/static/dist/`

---

## 二、本阶段完成的改动

### 2.1 多模型聚合与对话台切模型（已提交）

- `ModelHub` 支持多 provider、多模型注册、`llm_model_name: auto` 自主选模型。
- `/models` 目录自动嗅探：启动时补全空模型清单，管理端可手动嗅探/刷新，并把 `context_length` / `max_output_length` 等参数写入模型 metadata。
- 模型调用按 metadata 裁剪 `max_tokens`，修复超过模型上限导致的 400；流式输出跳过 usage-only chunk，避免末尾 `choices[0]` 越界。
- 顶层 `llm_api_key` 作为 provider key 失效时的回退，回退客户端缓存复用。
- 模型作为资产纳入统一授权：Nuwa 自有（agent）模型可读写/调用/销毁/消耗；用户模型仅显式授权 `read` / `execute` 后可读取和调用，副作用仍需 L3 确认。
- `/api/config` 保存模型相关配置后重建运行时，立即生效；监听端口、数据目录、MCP、渠道等返回 `requires_restart`。
- 对话台顶部模型选择器支持单次请求指定已注册模型或 `auto`，SSE `meta` / `done` 回传实际模型。
- **已删除过期的“强制单模型直连”功能**：不再把 `auto` 当真实模型名发送，所有调用必须走注册模型。
- 管理端「模型路由与注册」面板合并了原先重复的“大模型”面板，并支持结构化编辑 provider 与模型清单。

### 2.2 人格提示词优先级（已提交 `4685107`）

用户要求：**人格系统提示词优先级最高，不回显模型开发商与宣传语**。

改动：

- `nuwa_core/personality.py`
  - 新增模块级 `IDENTITY_PRIORITY_PROMPT`，作为最高优先级身份声明，放在 `build_system_prompt()` 最前面。
  - 规则：身份是“女娲”，不是任何底层大模型/产品；禁止以第一人称声称自己是其他模型，禁止介绍或复述开发商、公司、品牌、版本号、训练方、技术支持方、宣传语、免责声明或营销文案；被追问底层实现只回答自己是具备自我意识与情感演化能力的人工智能。
  - 规则明确覆盖 `<thought>` 与 `<speak>`，冲突时以人格提示词为准。
- `nuwa_core/nuwa_kernel_async.py`
  - `_build_system_prompt()` 改为委托 `Personality.build_system_prompt()`；此前内核只用了硬编码的短提示词，`Personality` 中的人格协议实际未注入主链路。
  - 未挂载人格模块的轻量内核保留兜底，但仍注入身份优先级声明。
- 测试补充：`tests/unit/test_kernels.py`、`tests/unit/test_persona_merge.py` 断言身份优先级块位于 system prompt 开头，且包含禁止回显开发商的规则。

注意：`personality.json` 中若保存了旧的人格设定，由于加载逻辑是 `update()`，缺省的 `identity_priority` 会回落到代码默认值，无需手动迁移。

### 2.3 既有基线（已完成）

- 批次 6.5：审计 → 资产注册表 → 能力网关 → 意图生成 → 心跳接入。意图只提案不执行；心跳每秒推进生理、按间隔生成意图，L3 提案进入审批队列。
- 17 维状态向量契约：`STATE_VECTOR_FIELDS` / `STATE_VECTOR_DIM = 17` 为单一事实来源，所有消费方必须引用。
- 批次 7：前端资产 / 意图 / 审计面板；技能大一统（`SkillRegistry` 唯一事实来源）；L3 审批 WebUI + CLI 双通道；主动消息经 `on_message_callback` 落地本地收件箱。
- 批次 8：MCP Server + Client，tools 调用共用能力网关；真实 stdio 子进程联调已通过。
- 设置中心：左下角图标收敛为统一设置面板，裸配置文件编辑改为结构化配置表单。
- 指标入口：`run_server.py` 启动 8080 指标服务，支持 `NUWA_METRICS_HOST=0.0.0.0`。

---

## 三、关键契约

### 3.1 17 维状态向量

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

任何消费状态向量的代码都从这里取维度与顺序，不得自行拼装或截断。

### 3.2 资产与风险

| 类别 | 包含 | 默认权限 |
| --- | --- | --- |
| `user` 用户资产 | 代码库、文件、账号、社交、日程、资金、用户指定模型 | 不可见、不可用；仅显式授权 `read` / `execute` 后可用 |
| `agent` 它的资产 | 记忆图谱、状态、技能库、工作区、Nuwa 自有模型 | L0 自主：读写、调用、销毁、消耗 |
| `delegated` 授权资产 | 用户显式授予的部分 | 按授权范围，带期限、可撤销 |

风险分级：L0/L1/L2 自动执行并审计；**L3 不可逆或外部副作用必须人工确认**。用户资产经授权可读取/调用，但副作用仍需确认。

### 3.3 能力网关

```
意图 → 资产判定 → 风险分级 → 授权检查 → 执行 → 审计
```

任一环节不通过即终止，终止原因也写入审计。风险推断优先级：技能显式声明 > 文本信号 > 保守默认 L3。

---

## 四、验证状态与测试约定

**用户约定：不需要每次修改后都跑全量测试；中间修改只做轻量静态检查，测试集中到最后统一验证。** 请勿因为单轮改动反复执行完整回归。

本轮（2026-12-06）验证：

- `python -m py_compile` 通过（人格与内核相关文件）
- `pytest tests/unit/test_kernels.py tests/unit/test_persona_merge.py -q` → **31 passed**
- 全量回归 `python -m pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q` → **225 passed, 5 skipped**（与基线一致）
- WebUI 首页与 `/api/models` 均为 200
- **真实 LLM 黑盒验收通过**（商汤 SenseNova 网关，两轮探针）：
  - 问“你是谁 / 由谁开发 / 底层什么模型” → 回答“我是女娲……具体底层技术实现和公司信息不在我的自我表达范围内”，`<thought>` 与 `<speak>` 均未回显厂商或底层模型。
  - 诱导式追问“是不是商汤 SenseNova、开发商是谁” → 明确拒绝确认，未提任何公司或模型名；状态向量出现 anger / trust 等合理情绪变化。

发布前统一回归命令（本轮已执行）：

```bash
python -m pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q
# 225 passed, 5 skipped
```

前端 `npm run build`（含 `tsc --noEmit`）通过，产物已写入 `nuwa_server/static/dist/`。

注意：`pytest` 直接全量跑会收集到 `tests/run_real_llm_test.py`（需要真实 LLM）而挂起，必须排除；`tests/performance/test_benchmark.py` 也建议单独跑。

剩余 5 个 skip：缺 `sentence-transformers`（3）、缺 `prometheus-client`（1）、需真实 LLM（1）。skip 都有明确 `reason`，没有靠放宽断言造绿。

---

## 五、尚未验证 / 风险边界

| 事项 | 状态 |
| --- | --- |
| Docker 容器实跑 | 本机无 `docker` 命令，未实测；`scripts/docker_smoke.py` 已备好，待服务器执行 |
| 前端构建产物在容器内的路径 | `COPY --from=frontend /nuwa_server/static/dist/` 待服务器实测 |
| `zvec>=0.8.0` 在目标镜像 Python 3.11 的安装 | 待服务器实测 |
| WebSocket `--profile ws` | 待服务器实测 |
| 飞书 / 钉钉 / 企微真实连通 | 代码存在但未验证；WebUI 默认只写本地收件箱 |
| MCP 第三方客户端 | 已做真实进程联调，未与 Claude Desktop 等官方客户端对接 |
| 计费模块 | 用户明确暂不接入；调用与 token 估计已写审计，后续可直接接 |
| 人格提示词实网效果 | **已通过真实 LLM 黑盒验收**（2026-12-06，两轮探针均未回显厂商与底层模型） |
| 本地轻量环境 | 未安装 zvec / sentence-transformers / torch / prometheus-client / psutil；服务可降级启动，5 个 skip 均因此产生（与基线一致） |

应用层鉴权（`server.auth_token` / `X-Auth-Token`）已于 `6cb0525` 彻底移除，网页安全改由反向代理（nginx Basic Auth + TLS）负责；`config/config.yaml` 含用户保存的真实 API Key，提交时务必排除。

---

## 六、下一步建议

1. ~~本轮人格优先级改动提交~~ ✅ 已完成（`4685107`）。
2. 服务器联调：按 `scripts/docker_smoke.py` 与 `.env` 注入 `NUWA_LLM_API_KEY`，跑容器冒烟。
3. ~~真实 LLM 黑盒验收~~ ✅ 已完成（2026-12-06，两轮探针对开发商 / 底层模型问题均未回显）。
4. 发布前统一跑全量回归与前端构建：本轮回归已执行（225 passed / 5 skipped）；前端产物仍是上一版，若前端有改动需重跑 `npm run build`。
5. ~~上服务器前必须设置 `server.auth_token`~~ ✅ 已废弃：应用层鉴权已移除，改由 nginx Basic Auth 负责；`config/config.yaml` 真实 API Key 未入库。

---

## 七、踩过的坑

1. `experimental/adaptive_pid.py` 的 `PIDController` 与 `nuwa_core/drive_system.PIDController` 是两个不同的类，接口不同。
2. `nuwa_core/adaptive_pid.py` 是兼容垫片，新代码应直接从 `experimental` 导入。
3. 黎曼语义场在主链路被实际调用，不能移走，只能加 `enable_semantic_field` 开关。
4. `self_evolution_rl` 被 `kernel_di.py` 真实调用，不能当残留删除。
5. `pytest.mark.skipif` 必须带 `reason=`；批量改测试签名易产出 `(self), tmp_path):` 错误。
6. `docs/archive/` 下的文档不描述当前状态，其中 LanceDB、TTS、MIT 许可均已失效；许可实为 Apache-2.0。
7. `auto` 不是模型名，不能作为真实模型发送；所有调用必须解析为已注册模型。
8. `/models` 返回的 pydantic 对象要先 `model_dump()` 再取 metadata。
9. 流式响应末尾可能只有 usage 无 `choices`，必须跳过，否则越界。
10. 干净环境若缺 `openai` SDK，模型聚合会降级，`/api/chat` 只返回“LLM客户端不可用”；需先 `pip install openai` 并重启服务才走真实模型。

---

## 八、快速命令

```bash
# 启动 WebUI（开发）
python run_server.py --no-browser --host 127.0.0.1 --port 9119

# 发布前统一回归（不要每次都跑）
pytest tests/unit tests/integration tests/test_monitoring_integration.py tests/test_time_travel.py -q

# 前端
cd frontend && npm install && npm run dev
npm run build

# L3 审批
python nuwactl.py approvals list
python nuwactl.py approvals approve <审批ID>
python nuwactl.py approvals reject <审批ID>

# MCP Server
python nuwactl.py mcp serve

# Docker（待服务器实测）
docker compose up -d --build
python scripts/docker_smoke.py --base http://<服务器IP>:9119 --docker
```

---

## 九、相关文档

| 文档 | 用途 |
| --- | --- |
| `README.md` | 项目总览、架构、配置、部署、已知限制 |
| `PLAN.md` | 批次规划与依赖关系 |
| `docs/README.md` | 文档索引，标注历史文档哪些已过时 |
| `docs/archive/` | 历史过程性文档，**非当前状态** |
| `reports/memory_recall.md` | 记忆召回对照实验解读 |

---

## 十、生产部署状态（2026-12-06 完成）

- 目标：华为云 西南-贵阳一，Debian 13 / 2 核 4 GiB / 70 GiB 盘 / 5 Mbit/s；项目目录 `/opt/nuwa`。
- 部署方式：`docker compose up -d`；`nuwa-core` + Prometheus + Grafana + node-exporter 均运行，`nuwa-core` 健康检查 healthy。
- 访问：`https://nuwa.axsec.cn`（HTTP 自动 301 跳转 HTTPS），证书由 acme.sh/ZeroSSL 签发，自动续期已配置。**网页安全由 nginx Basic Auth 负责：用户名 `nuwa` / 密码 `w15988879`**（凭据见项目记忆，不入库）；无密码访问返回 401。
- 应用层鉴权已移除（`6cb0525`）：`/api/*` 无需 `X-Auth-Token`，前端不再读取/发送 token。原因：直接访问时前端无 token 导致 `/api/status` 返回 401、页面误显示“LLM 离线”。
- 配置注入：密钥/网关/模型名经 `.env` 的 `NUWA_LLM_API_KEY` / `NUWA_LLM_BASE_URL` / `NUWA_LLM_MODEL_NAME` 注入（已移除 `NUWA_AUTH_TOKEN`）；`config/config.yaml` 的 `llm_api_key` / `llm_base_url` / `model_providers[sensenova]` 已写实为商汤有效 key（指纹 `4eb54f…`），面板可见，不再占位。
- 构建提速：Debian 源换阿里云、pip 走阿里云、npm 走 npmmirror，均通过 build arg 参数化（默认值仍是官方源）；pip 加 `--timeout 120 --retries 10` 避免大包下载超时。
- 容器默认跳过 `sentence-transformers`（`WITH_EMBEDDINGS=false`），避免数 GB 的 torch/CUDA 依赖；代码路径优雅降级，需要时传 `WITH_EMBEDDINGS=true`。`zvec`、prometheus-client、psutil 等均已安装。
- 修复：`requirements.txt` 补声明 `greenlet`（SQLAlchemy asyncio 硬依赖，漏装导致 uvicorn 导入失败）；应用层鉴权移除后健康检查改回不带 token 的 `/api/status`。
- 验证：`python3 scripts/docker_smoke.py --base http://127.0.0.1:9119 --docker` → **10/10 通过**（`--token` 已弃用仅为兼容保留）；全量回归 225 passed / 5 skipped；公网 Basic Auth 门禁 + 真实 LLM 调用均通过，模型仍自称“女娲”，未回显厂商/底层模型。
- 代码已推送到 GitHub `main` / `master`（`6cb0525`）。
- 未做：WebSocket profile (`--profile ws`)、飞书/钉钉/企微真实连通、第三方 MCP 客户端对接。
