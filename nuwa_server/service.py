"""
服务层核心：内核与组件的生命周期管理
====================================

NuwaKernelAsync 是进程级单例（__new__ 防重复初始化），
Web 服务与旧入口（终端/WS）共享同一内核实例。

本模块为 FastAPI 各路由提供统一的组件获取入口。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# 默认监听地址（安全默认：仅本机）
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9119

# 模块级单例
_store: Optional[Any] = None
_registry: Optional[Any] = None
_kernel: Optional[Any] = None
_kernel_started_at: Optional[float] = None  # 内核创建时刻（monotonic，避免系统改表影响）


def _project_root() -> Path:
    """定位项目根目录（nuwa_server/ 的上一级）"""
    return Path(__file__).resolve().parent.parent


def get_config() -> Dict[str, Any]:
    """读取 config/config.yaml，并用 NUWA_* 环境变量覆盖（Docker 部署注入密钥用）

    覆盖规则：``NUWA_LLM_API_KEY`` → ``llm_api_key``、``NUWA_SERVER_HOST`` → ``server.host``。
    仅覆盖已有键或白名单内的键，避免任意环境变量污染配置。
    """
    cfg_path = _project_root() / "config" / "config.yaml"
    if not cfg_path.exists():
        cfg: Dict[str, Any] = {}
    else:
        try:
            import yaml
            cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        except Exception as e:  # pragma: no cover
            logger.warning("读取配置失败: %s", e)
            cfg = {}

    # 允许通过环境变量注入的敏感/部署相关键（不写回 yaml）
    overrides = {
        "NUWA_LLM_API_KEY": "llm_api_key",
        "NUWA_LLM_BASE_URL": "llm_base_url",
        "NUWA_LLM_MODEL_NAME": "llm_model_name",
    }
    for env_key, cfg_key in overrides.items():
        val = os.environ.get(env_key)
        if val:
            cfg[cfg_key] = val

    # 多模型部署：NUWA_LLM_API_KEY / NUWA_LLM_BASE_URL 也注入占位 provider，
    # 否则启用 model_providers 后 Docker 环境变量只覆盖顶层键、provider 仍不可用。
    api_key = os.environ.get("NUWA_LLM_API_KEY")
    base_url = os.environ.get("NUWA_LLM_BASE_URL")
    providers = cfg.get("model_providers")
    if isinstance(providers, list):
        for provider in providers:
            if not isinstance(provider, dict):
                continue
            current_key = str(provider.get("api_key") or "")
            if api_key and (not current_key or current_key.startswith("REPLACE_WITH_")):
                provider["api_key"] = api_key
            current_url = str(provider.get("base_url") or "")
            if base_url and (not current_url or current_url.startswith("REPLACE_WITH_")):
                provider["base_url"] = base_url
    return cfg


def save_config(data: Dict[str, Any]) -> bool:
    """保存 config/config.yaml（管理面板配置编辑用）"""
    cfg_path = _project_root() / "config" / "config.yaml"
    try:
        import yaml
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        return True
    except Exception as e:  # pragma: no cover
        logger.exception("保存配置失败: %s", e)
        return False


def server_settings() -> Dict[str, Any]:
    """服务端设置：config.yaml 的 server 段 + 环境变量覆盖"""
    cfg = get_config().get("server", {}) or {}
    return {
        "host": os.environ.get("NUWA_SERVER_HOST", cfg.get("host", DEFAULT_HOST)),
        "port": int(os.environ.get("NUWA_SERVER_PORT", cfg.get("port", DEFAULT_PORT))),
        "auth_token": os.environ.get("NUWA_AUTH_TOKEN", cfg.get("auth_token", "")),
    }


def get_session_store():
    """异步会话存储单例（SQLModel + aiosqlite）"""
    global _store
    if _store is None:
        from .storage import AsyncSessionStore
        _store = AsyncSessionStore()
    return _store


def get_skill_registry():
    """统一技能注册表：优先复用内核实例，管理面板与执行链路共用同一份

    批次 6 前 WebUI 与内核各持一个 SkillRegistry，页面显示的技能与
    process_input 实际匹配/执行的可能不是同一份，且冲突/加载失败记录也不一致。
    """
    global _registry
    try:
        registry = getattr(get_kernel(), "skill_registry", None)
        if registry is not None:
            return registry
    except Exception:  # noqa: BLE001 - 内核不可用时退回独立实例
        pass
    if _registry is None:
        from nuwa_core.skills.skill_registry import SkillRegistry
        cfg = get_config()
        data_dir = cfg.get("data_dir", "data")
        project = cfg.get("project_name", "nuwa")
        runtime_dir = Path(data_dir) / project / "skills"
        _registry = SkillRegistry(
            skills_dirs=[str(runtime_dir), str(_project_root() / "skills")]
        )
    return _registry


def get_kernel():
    """获取/创建内核单例（惰性初始化；无 LLM 时也能启动，对话时降级）"""
    global _kernel, _kernel_started_at
    if _kernel is None:
        from nuwa_core.nuwa_kernel_async import NuwaKernelAsync
        cfg = get_config()
        api_key = cfg.get("llm_api_key", "")
        _kernel = NuwaKernelAsync(
            project_name=cfg.get("project_name", "nuwa"),
            data_dir=cfg.get("data_dir", "data"),
            base_url=cfg.get("llm_base_url", ""),
            api_key=api_key,
            model_name=cfg.get("llm_model_name", ""),
            enable_cache=cfg.get("cache_enabled", True),
            cache_ttl=cfg.get("cache_ttl", 300),
            max_tokens=cfg.get("llm_max_tokens", 4096),
            config=cfg,
        )
        # WebUI 默认没有飞书/钉钉渠道实例：把经批准的主动消息写入本地收件箱，
        # 保证“批准 → 发送 → 可观测”的闭环成立；CLI 注入的回调不会被覆盖。
        if getattr(_kernel, "on_message_callback", None) is None:
            from nuwa_core.proactive_inbox import get_proactive_inbox
            _kernel.on_message_callback = get_proactive_inbox(
                cfg.get("data_dir", "data"), cfg.get("project_name", "nuwa")
            ).record
        _kernel_started_at = time.monotonic()
        logger.info("内核已初始化 (llm_available=%s)", getattr(_kernel, "_llm_available", False))
    return _kernel


def kernel_uptime_seconds() -> int:
    """内核自创建以来的运行秒数（未初始化时为 0）"""
    if _kernel_started_at is None:
        return 0
    return max(0, int(time.monotonic() - _kernel_started_at))


def reset_singletons() -> None:
    """测试辅助：清空模块级单例"""
    global _store, _registry, _kernel, _kernel_started_at
    _store = None
    _registry = None
    _kernel = None
    _kernel_started_at = None
