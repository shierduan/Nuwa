"""多模型注册与聚合调用（含 auto 自主决策）。

设计边界：
- 注册多个 provider（各自 base_url / api_key），每个 provider 下可挂多个模型；
- ``llm_model_name = auto`` 时，让 LLM 自己从模型清单里挑一个（输出 JSON），
  决策失败 / 选择非法时回退到配置的默认模型，不阻断对话；
- 模型可作为资产登记（agent / user 由用户指定），调用经能力网关裁决；
- 暂不接计费，但每次调用记录模型 ID 与 token 估计，供后续计费模块取用。

不引入新依赖：底层仍用 openai.AsyncOpenAI（缺失时优雅降级）。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


def normalize_api_base_url(base_url: str) -> str:
    """校验并规范化 OpenAI 兼容 API 地址（不附加 /models，交给 SDK 处理）"""
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("API 地址不能为空")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("API 地址必须是 http/https URL")
    return url


def extract_model_ids(payload: Any) -> List[str]:
    """从 OpenAI /models 响应里提取模型 ID，兼容常见变体并去重保序"""
    found: List[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            mid = value.strip()
            if mid not in found:
                found.append(mid)

    if isinstance(payload, dict):
        for key in ("data", "models", "items", "results"):
            if key in payload:
                nested = extract_model_ids(payload[key])
                for mid in nested:
                    add(mid)
                if nested:
                    return found
        add(payload.get("id"))
        add(payload.get("name"))
        add(payload.get("model"))
        return found
    if isinstance(payload, (list, tuple, set)):
        for item in payload:
            if isinstance(item, dict):
                add(item.get("id") or item.get("name") or item.get("model"))
            elif isinstance(item, str):
                add(item)
            else:
                add(getattr(item, "id", None) or getattr(item, "name", None))
    return found


def _model_obj_to_dict(item: Any) -> Any:
    """OpenAI SDK 返回 pydantic 对象，统一转成 dict 以读取扩展字段"""
    if hasattr(item, "model_dump"):
        try:
            return item.model_dump()
        except Exception:  # noqa: BLE001
            pass
    if hasattr(item, "dict") and callable(item.dict):
        try:
            return item.dict()
        except Exception:  # noqa: BLE001
            pass
    # 简单对象（测试替身 / 非 SDK 实现）：至少保留 id 与常见字段
    if hasattr(item, "id"):
        return {
            "id": getattr(item, "id"),
            "created": getattr(item, "created", None),
            "owned_by": getattr(item, "owned_by", None),
            "context_length": getattr(item, "context_length", None),
            "max_output_length": getattr(item, "max_output_length", None),
        }
    return item


def model_metadata_from_raw(raw: Any) -> Dict[str, Any]:
    """把 /models 返回的模型对象归一化为可展示的参数字典。

    兼容 OpenAI 标准字段与常见聚合平台扩展字段；只保留能被 UI 直接展示的
    标量/短列表，避免把整个远端对象塞进配置。
    """
    raw = _model_obj_to_dict(raw)
    if not isinstance(raw, dict):
        return {}
    meta: Dict[str, Any] = {}
    for key in (
        "created", "owned_by", "context_length", "max_output_length",
        "max_context_length", "max_tokens", "input_modalities", "output_modalities",
        "businesses", "object",
    ):
        if key in raw and raw[key] not in (None, "", [], {}):
            meta[key] = raw[key]
    return meta


def _raw_model_objects(raw: Any) -> Dict[str, Any]:
    """从 /models 响应里提取 {模型 ID: 原始对象}，保留参数用于联动"""
    result: Dict[str, Any] = {}
    items = raw
    if isinstance(raw, dict):
        for key in ("data", "models", "items", "results"):
            if key in raw:
                items = raw[key]
                break
    if isinstance(items, (list, tuple)):
        for item in items:
            item = _model_obj_to_dict(item)
            mid = ""
            if isinstance(item, dict):
                mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
            elif isinstance(item, str):
                mid = item.strip()
            if mid:
                result.setdefault(mid, item)
    return result


async def discover_remote_model_catalog(base_url: str, api_key: str = "",
                                        timeout: float = 10.0) -> Dict[str, Dict[str, Any]]:
    """嗅探 OpenAI 兼容端点的模型目录，返回 {模型 ID: 参数字典}。"""
    url = normalize_api_base_url(base_url)
    try:
        timeout_s = max(1.0, min(float(timeout or 10.0), 30.0))
    except (TypeError, ValueError):
        timeout_s = 10.0
    try:
        from openai import AsyncOpenAI
    except ImportError as e:  # pragma: no cover - 依赖声明中已包含
        raise RuntimeError("OpenAI SDK 不可用，无法嗅探模型目录") from e

    client = AsyncOpenAI(base_url=url, api_key=api_key or "EMPTY", timeout=timeout_s)
    try:
        page = await client.models.list()
        raw = getattr(page, "data", None)
        if raw is None:
            raw = [item async for item in page]  # type: ignore[union-attr]
        catalog = {
            mid: model_metadata_from_raw(item)
            for mid, item in _raw_model_objects(raw).items()
        }
        if not catalog:
            raise RuntimeError("端点返回了空的模型目录")
        return catalog
    finally:
        await client.close()


async def discover_remote_models(base_url: str, api_key: str = "",
                                 timeout: float = 10.0) -> List[str]:
    """嗅探模型目录，仅返回 ID 列表（兼容旧调用方）"""
    return list((await discover_remote_model_catalog(base_url, api_key, timeout)).keys())


@dataclass
class ModelProvider:
    """一个 API 端点（可对应一个聚合平台或一个独立服务）"""
    id: str
    base_url: str
    api_key: str
    models: List[str] = field(default_factory=list)
    # 能力描述（给 auto 决策用）：如"擅长长文本、便宜"
    note: str = ""
    # 是否允许嗅探 /models 自动补全模型目录；结果仅运行时生效，保存配置后才持久
    auto_discover: bool = True
    auto_discovered: bool = False


@dataclass
class ModelSpec:
    """一个可调用的模型（注册后即资产）"""
    id: str                 # 调用用的模型名，如 "nvidia/xxx:free"
    provider_id: str
    # 归属：agent（默认可自主调用）/ user（需明确授权）
    owner: str = "agent"
    capability: str = ""    # 能力描述，auto 决策依据
    # 相对成本提示（仅记录，计费模块未接入）
    cost_hint: str = ""
    enabled: bool = True
    # /models 端点返回的参数（context_length、modalities 等），原样保留供 UI 展示
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def asset_id(self) -> str:
        return f"model.{self.id}"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class ModelHub:
    """模型注册与路由。

    配置结构（config.yaml）::

        llm_model_name: auto          # 或某个具体模型 ID
        model_providers:
          - id: kilo
            base_url: https://api.kilo.ai/api/gateway
            api_key: xxx
            models: [model-a, model-b]
            note: "聚合平台"
        models:
          - id: model-a
            provider_id: kilo
            owner: agent
            capability: "通用对话"
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None,
                 legacy_base_url: str = "", legacy_api_key: str = "",
                 legacy_model: str = ""):
        cfg = config or {}
        self._fallback_api_key = str(cfg.get("llm_api_key") or legacy_api_key or "")
        # 密钥回退用的 client 缓存：流式响应是惰性消费的，不能在返回前关闭
        self._fallback_clients: Dict[str, Any] = {}
        self._providers: Dict[str, ModelProvider] = {}
        self._models: Dict[str, ModelSpec] = {}
        self._clients: Dict[str, Any] = {}
        self._decision_client: Optional[Any] = None
        self.default_model = (cfg.get("llm_model_name") or legacy_model or "auto").strip()
        self._auto_mode = self.default_model.lower() == "auto"
        self._decision_model = (cfg.get("model_decision_model") or "").strip()
        self._auto_discover = bool(cfg.get("model_auto_discover", True))

        self._load_providers(cfg, legacy_base_url, legacy_api_key, legacy_model)
        self._load_models(cfg, legacy_model)

    # ---------------- 构建 ----------------

    def _load_providers(self, cfg: Dict[str, Any], legacy_url: str,
                        legacy_key: str, legacy_model: str) -> None:
        raw = cfg.get("model_providers") or []
        if not raw and legacy_url:
            # 兼容旧的单模型配置：生成一个默认 provider
            raw = [{
                "id": "default",
                "base_url": legacy_url,
                "api_key": legacy_key,
                "models": [legacy_model] if legacy_model else [],
                "note": "兼容旧配置的默认端点",
            }]
        for item in raw:
            try:
                p = ModelProvider(
                    id=str(item.get("id") or "default"),
                    base_url=str(item.get("base_url") or ""),
                    api_key=str(item.get("api_key") or ""),
                    models=[str(m) for m in (item.get("models") or [])],
                    note=str(item.get("note") or ""),
                    auto_discover=bool(item.get("auto_discover", True)),
                )
            except (TypeError, ValueError) as e:
                logger.warning("跳过非法 provider 配置 %r: %s", item, e)
                continue
            self._providers[p.id] = p

        # 真正创建 AsyncOpenAI 客户端（缺库时优雅降级）
        try:
            from openai import AsyncOpenAI
        except ImportError:
            logger.warning("OpenAI SDK 不可用，模型聚合调用降级为不可用")
            return
        for p in self._providers.values():
            if not p.base_url:
                continue
            # provider 未单独配置密钥时，沿用顶层 llm_api_key（连接参数单一来源）
            if not p.api_key and self._fallback_api_key:
                p.api_key = self._fallback_api_key
            try:
                self._clients[p.id] = AsyncOpenAI(base_url=p.base_url, api_key=p.api_key)
                logger.info("[OK] 模型端点已注册: %s (%s)", p.id, p.base_url)
            except Exception as e:  # noqa: BLE001
                logger.warning("模型端点 %s 初始化失败: %s", p.id, e)

    def _register_provider_default_models(self, legacy_model: str) -> None:
        """显式 models 为空或全部无效时，把 provider 的模型注册为 agent 资产"""
        for p in self._providers.values():
            for mid in p.models:
                self._models[mid] = ModelSpec(
                    id=mid, provider_id=p.id, owner="agent",
                    capability=p.note or f"来自 {p.id} 的模型",
                )
        if not self._models and legacy_model and legacy_model.lower() != "auto":
            self._models[legacy_model] = ModelSpec(
                id=legacy_model,
                provider_id="default" if "default" in self._providers else next(iter(self._providers), "default"),
                owner="agent", capability="默认模型",
            )

    def _load_models(self, cfg: Dict[str, Any], legacy_model: str) -> None:
        raw = cfg.get("models") or []
        if not raw:
            self._register_provider_default_models(legacy_model)
            return
        for item in raw:
            try:
                m = ModelSpec(
                    id=str(item.get("id") or ""),
                    provider_id=str(item.get("provider_id") or "default"),
                    owner=str(item.get("owner") or "agent"),
                    capability=str(item.get("capability") or ""),
                    cost_hint=str(item.get("cost_hint") or ""),
                    enabled=bool(item.get("enabled", True)),
                    metadata=dict(item.get("metadata") or {}),
                )
            except (TypeError, ValueError) as e:
                logger.warning("跳过非法模型配置 %r: %s", item, e)
                continue
            if m.id:
                self._models[m.id] = m
        if not self._models:
            # 配置编辑器新增模型但尚未填写 ID 时，不应让 auto 路由无模型可用
            self._register_provider_default_models(legacy_model)

    # ---------------- 查询 ----------------

    def is_available(self) -> bool:
        return bool(self._clients)

    async def _fallback_client(self, provider: ModelProvider):
        """获取/创建用顶层密钥的回退 client（复用，避免流式响应被提前关闭）"""
        cached = self._fallback_clients.get(provider.id)
        if cached is not None:
            return cached
        from openai import AsyncOpenAI
        client = AsyncOpenAI(base_url=provider.base_url, api_key=self._fallback_api_key)
        self._fallback_clients[provider.id] = client
        return client

    async def close(self) -> None:
        """关闭 provider 客户端（配置热更新时释放旧连接）"""
        clients = list(self._clients.values()) + list(self._fallback_clients.values())
        self._clients.clear()
        self._fallback_clients.clear()
        self._decision_client = None
        for client in clients:
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception as e:  # noqa: BLE001 - 关闭旧连接失败不阻断新配置
                    logger.warning("关闭模型 provider 客户端失败: %s", e)

    def get_model(self, model_id: str) -> Optional[ModelSpec]:
        return self._models.get(model_id)

    def list_models(self) -> List[Dict[str, Any]]:
        return [m.to_dict() for m in self._models.values()]

    def list_providers(self) -> List[Dict[str, Any]]:
        return [
            {"id": p.id, "base_url": p.base_url, "models": list(p.models), "note": p.note,
             "auto_discover": p.auto_discover, "auto_discovered": p.auto_discovered,
             "available": p.id in self._clients}
            for p in self._providers.values()
        ]

    async def refresh_discovered_models(
        self,
        provider_id: Optional[str] = None,
        only_empty: bool = True,
        force: bool = False,
    ) -> Dict[str, Any]:
        """嗅探已配置端点的 /models 目录，并把新模型注册为 agent 资产。

        - ``only_empty=True`` 时只补全未声明模型的端点（适合启动自动嗅探）；
        - ``force=True`` 时刷新全部端点（适合管理面板手动触发）；
        - 已显式配置的模型规格不被覆盖，避免改掉用户指定的 owner/capability。
        """
        report: Dict[str, Any] = {
            "enabled": self._auto_discover, "providers": [], "added": 0,
            "metadata_updated": 0, "errors": [],
        }
        if not self._auto_discover and not force:
            return report

        for provider in list(self._providers.values()):
            if provider_id and provider.id != provider_id:
                continue
            if not provider.base_url:
                continue
            if not provider.auto_discover and not force:
                continue
            if only_empty and provider.models and not force:
                continue
            try:
                catalog = await discover_remote_model_catalog(
                    provider.base_url, provider.api_key, timeout=10.0)
            except Exception as e:  # noqa: BLE001 - 嗅探失败不应阻断服务
                # provider 密钥失效时，尝试顶层 llm_api_key（不改写用户配置）
                fallback = self._fallback_api_key
                if not fallback or fallback == provider.api_key:
                    msg = f"{provider.id}: {e}"
                    report["errors"].append(msg)
                    logger.warning("模型目录嗅探失败 %s: %s", provider.id, e)
                    continue
                try:
                    # 复用已缓存的回退 client：其 transport 已就绪，避免再次 401 往返
                    retry = await self._fallback_client(provider)
                    page = await retry.models.list()
                    raw = getattr(page, "data", None)
                    if raw is None:
                        raw = [item async for item in page]  # type: ignore[union-attr]
                    catalog = {
                        mid: model_metadata_from_raw(item)
                        for mid, item in _raw_model_objects(raw).items()
                    }
                    logger.warning("端点 %s 的密钥失效，已用顶层 llm_api_key 嗅探成功", provider.id)
                except Exception as e2:  # noqa: BLE001
                    msg = f"{provider.id}: {e}；顶层密钥也失败: {e2}"
                    report["errors"].append(msg)
                    logger.warning("模型目录嗅探失败 %s: %s", provider.id, e2)
                    continue

            ids = list(catalog.keys())
            added = 0
            for mid, metadata in catalog.items():
                existing = self._models.get(mid)
                if existing is not None:
                    # 不覆盖用户显式指定的 owner/capability，只补齐/更新远端参数
                    if metadata and existing.metadata != metadata:
                        existing.metadata = dict(metadata)
                        report["metadata_updated"] += 1
                    continue
                self._models[mid] = ModelSpec(
                    id=mid, provider_id=provider.id, owner="agent",
                    capability=f"自动嗅探自 {provider.id}",
                    metadata=dict(metadata),
                )
                added += 1
            provider.models = ids
            provider.auto_discovered = True
            report["providers"].append({
                "id": provider.id, "count": len(ids), "added": added,
            })
            report["added"] += added
            logger.info("模型目录嗅探完成: %s -> %d 个模型（新增 %d）",
                        provider.id, len(ids), added)
        return report

    @property
    def auto_mode(self) -> bool:
        return self._auto_mode

    def candidate_models(self) -> List[ModelSpec]:
        return [m for m in self._models.values() if m.enabled and m.provider_id in self._clients]

    # ---------------- auto 决策 ----------------

    def _decision_client_and_model(self):
        """用于 auto 决策的客户端与模型：只用 Nuwa 自有（agent）模型。

        用户资产模型（owner=user）即使已登记，也不作为路由器自身的决策模型；
        它的调用必须经能力网关按用户授权裁决，不能由 ModelHub 直接隐式使用。
        """
        if self._decision_model:
            m = self._models.get(self._decision_model)
            if m and m.owner == "agent" and m.provider_id in self._clients:
                return self._clients[m.provider_id], m.id
            if m and m.owner != "agent":
                logger.warning("auto 决策模型 %s 不是 Nuwa 自有资产，忽略该配置", m.id)
        candidates = [m for m in self.candidate_models() if m.owner == "agent"]
        if candidates:
            m = candidates[0]
            return self._clients[m.provider_id], m.id
        return None, None

    async def choose_model(self, messages: List[Dict[str, Any]],
                           last_user_text: str = "") -> ModelSpec:
        """让 LLM 从已注册模型里自主选一个；失败时回退到第一个可用模型"""
        candidates = self.candidate_models()
        if not candidates:
            raise RuntimeError("没有可用的注册模型")
        fallback = candidates[0]

        client, decision_model = self._decision_client_and_model()
        if client is None or decision_model is None:
            return fallback

        catalog = "\n".join(
            f"- {m.id}: {m.capability or '通用'}" + (f"（{m.cost_hint}）" if m.cost_hint else "")
            for m in candidates
        )
        instruction = (
            "你是模型路由器。从下列可用模型中选择一个最适合当前任务的模型。\n"
            f"可用模型：\n{catalog}\n"
            "只输出 JSON：{\"model\": \"<模型ID>\"}，不要输出其它内容。\n"
            f"任务摘要：{(last_user_text or str(messages))[:500]}"
        )
        try:
            resp = await client.chat.completions.create(
                model=decision_model,
                messages=[
                    {"role": "system", "content": instruction},
                    {"role": "user", "content": (last_user_text or "请选择模型")[:500]},
                ],
                temperature=0.0,
                max_tokens=64,
            )
            text = (resp.choices[0].message.content or "").strip()
            match = re.search(r"\{[^{}]*\}", text)
            chosen_id = ""
            if match:
                data = json.loads(match.group(0))
                chosen_id = str(data.get("model") or "").strip()
            selected = self._models.get(chosen_id)
            if selected and selected.enabled and selected.provider_id in self._clients:
                logger.info("auto 决策选中模型: %s", selected.id)
                return selected
            logger.warning("auto 决策返回非法模型 %r，回退到 %s", chosen_id, fallback.id)
        except Exception as e:  # noqa: BLE001
            logger.warning("auto 决策失败，回退到 %s: %s", fallback.id, e)
        return fallback

    async def resolve(self, messages: List[Dict[str, Any]],
                      last_user_text: str = "",
                      model_override: str = "") -> ModelSpec:
        """解析本次调用应使用的模型。

        ``model_override`` 来自单次请求（如对话台的模型选择器）：
        - 空：使用配置默认（``auto`` 仍走自主决策）；
        - ``auto``：本次强制自主决策；
        - 具体模型 ID：必须已注册、启用且端点可用，否则明确报错。
        网关授权仍由调用方（内核）裁决，这里只做路由解析。
        """
        override = (model_override or "").strip()
        if override:
            if override.lower() == "auto":
                return await self.choose_model(messages, last_user_text)
            spec = self._models.get(override)
            if spec is None:
                raise ValueError(f"模型 {override} 未注册")
            if not spec.enabled:
                raise ValueError(f"模型 {override} 已禁用")
            if spec.provider_id not in self._clients:
                raise ValueError(f"模型 {override} 的端点不可用")
            return spec

        if self._auto_mode:
            return await self.choose_model(messages, last_user_text)
        explicit = self._models.get(self.default_model)
        if explicit:
            return explicit
        # 配置写了具体模型但未注册：构造一个临时规格并尝试用第一个 provider
        provider = next(iter(self._clients), "default")
        return ModelSpec(id=self.default_model, provider_id=provider, owner="agent")

    # ---------------- 调用 ----------------

    def clamp_max_tokens(self, model: ModelSpec, max_tokens: Any) -> Optional[int]:
        """按 /models 返回的参数裁剪 max_tokens，避免 400 MaxTokens invalid"""
        try:
            value = int(max_tokens)
        except (TypeError, ValueError):
            return None
        if value <= 0:
            return None
        limit = (model.metadata or {}).get("max_output_length") or (model.metadata or {}).get("max_tokens")
        try:
            limit = int(limit) if limit else 0
        except (TypeError, ValueError):
            limit = 0
        return min(value, limit) if limit > 0 else value

    async def chat_completions_create(self, model: ModelSpec, **kwargs):
        """向指定模型的 provider 发起调用；provider 密钥失效时回退顶层密钥"""
        if "max_tokens" in kwargs:
            clamped = self.clamp_max_tokens(model, kwargs["max_tokens"])
            if clamped is not None:
                kwargs["max_tokens"] = clamped

        client = self._clients.get(model.provider_id)
        if client is None:
            raise RuntimeError(f"模型端点不可用: {model.provider_id}")
        try:
            return await client.chat.completions.create(model=model.id, **kwargs)
        except Exception as e:
            fallback = self._fallback_api_key
            provider = self._providers.get(model.provider_id)
            if not fallback or not provider or fallback == provider.api_key:
                raise
            # 503/401 等鉴权类错误才回退，避免重复业务逻辑错误
            if getattr(e, "status_code", 0) not in (401, 403, 429):
                raise
            logger.warning("模型 %s 调用鉴权失败，尝试顶层密钥", model.id)
            retry = await self._fallback_client(provider)
            return await retry.chat.completions.create(model=model.id, **kwargs)
