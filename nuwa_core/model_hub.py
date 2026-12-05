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

logger = logging.getLogger(__name__)


@dataclass
class ModelProvider:
    """一个 API 端点（可对应一个聚合平台或一个独立服务）"""
    id: str
    base_url: str
    api_key: str
    models: List[str] = field(default_factory=list)
    # 能力描述（给 auto 决策用）：如"擅长长文本、便宜"
    note: str = ""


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
        self._providers: Dict[str, ModelProvider] = {}
        self._models: Dict[str, ModelSpec] = {}
        self._clients: Dict[str, Any] = {}
        self._decision_client: Optional[Any] = None
        self.default_model = (cfg.get("llm_model_name") or legacy_model or "auto").strip()
        self._auto_mode = self.default_model.lower() == "auto"
        self._decision_model = (cfg.get("model_decision_model") or "").strip()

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
            try:
                self._clients[p.id] = AsyncOpenAI(base_url=p.base_url, api_key=p.api_key)
                logger.info("[OK] 模型端点已注册: %s (%s)", p.id, p.base_url)
            except Exception as e:  # noqa: BLE001
                logger.warning("模型端点 %s 初始化失败: %s", p.id, e)

    def _load_models(self, cfg: Dict[str, Any], legacy_model: str) -> None:
        raw = cfg.get("models") or []
        if not raw:
            # 旧配置：把每个 provider 的 models 注册为 agent 资产
            for p in self._providers.values():
                for mid in p.models:
                    self._models[mid] = ModelSpec(
                        id=mid, provider_id=p.id, owner="agent",
                        capability=p.note or f"来自 {p.id} 的模型",
                    )
            if not self._models and legacy_model:
                self._models[legacy_model] = ModelSpec(
                    id=legacy_model,
                    provider_id="default" if "default" in self._providers else next(iter(self._providers), "default"),
                    owner="agent", capability="默认模型",
                )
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
                )
            except (TypeError, ValueError) as e:
                logger.warning("跳过非法模型配置 %r: %s", item, e)
                continue
            if m.id:
                self._models[m.id] = m

    # ---------------- 查询 ----------------

    def is_available(self) -> bool:
        return bool(self._clients)

    def get_model(self, model_id: str) -> Optional[ModelSpec]:
        return self._models.get(model_id)

    def list_models(self) -> List[Dict[str, Any]]:
        return [m.to_dict() for m in self._models.values()]

    def list_providers(self) -> List[Dict[str, Any]]:
        return [
            {"id": p.id, "base_url": p.base_url, "models": list(p.models), "note": p.note,
             "available": p.id in self._clients}
            for p in self._providers.values()
        ]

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
                      last_user_text: str = "") -> ModelSpec:
        """解析本次调用应使用的模型（auto 模式触发决策）"""
        if self._auto_mode:
            return await self.choose_model(messages, last_user_text)
        explicit = self._models.get(self.default_model)
        if explicit:
            return explicit
        # 配置写了具体模型但未注册：构造一个临时规格并尝试用第一个 provider
        provider = next(iter(self._clients), "default")
        return ModelSpec(id=self.default_model, provider_id=provider, owner="agent")

    # ---------------- 调用 ----------------

    async def chat_completions_create(self, model: ModelSpec, **kwargs):
        """向指定模型的 provider 发起调用"""
        client = self._clients.get(model.provider_id)
        if client is None:
            raise RuntimeError(f"模型端点不可用: {model.provider_id}")
        return await client.chat.completions.create(model=model.id, **kwargs)
