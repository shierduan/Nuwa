"""
管理面板 API 路由
==================

参考 Hermes Dashboard 的面板划分（功能模型，代码原创）：
状态 / 记忆 / 配置 / 日志 / 用量分析 / 定时任务。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from . import service
from .storage import estimate_tokens
from nuwa_core.model_hub import discover_remote_model_catalog

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

_SAFE_LOG_NAME = re.compile(r"^[\w\-.]+\.log$")


def _format_uptime(seconds: int) -> str:
    """把运行时长格式化为可读提示（天/小时/分/秒）"""
    seconds = max(0, int(seconds))
    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days}天")
    if hours:
        parts.append(f"{hours}小时")
    if minutes:
        parts.append(f"{minutes}分")
    if secs or not parts:
        parts.append(f"{secs}秒")
    return "".join(parts)


# ======================================================================
# 状态面板
# ======================================================================

@router.get("/status")
async def get_status() -> Dict[str, Any]:
    """内核实时状态：能量/熵/亲密度/驱动力/8 维情绪谱 + 17 维状态向量契约摘要"""
    data: Dict[str, Any] = {"kernel": None, "skills": {}, "sessions": {}}
    try:
        kernel = service.get_kernel()
        snapshot = kernel._get_state_snapshot()
        uptime_seconds = service.kernel_uptime_seconds()
        data["kernel"] = {
            "available": True,
            "llm_available": bool(getattr(kernel, "_llm_available", False)),
            "model": kernel.model_name,
            "base_url": kernel.base_url,
            "model_routing": {
                "configured": bool(getattr(kernel, "model_hub", None)),
                "auto_mode": bool(getattr(getattr(kernel, "model_hub", None), "auto_mode", False)),
                "last_used": getattr(kernel, "_last_model_id", ""),
            },
            "state": snapshot,
            "project": kernel.project_name,
            "uptime_seconds": uptime_seconds,
            "uptime_hint": _format_uptime(uptime_seconds),
            "last_interaction_timestamp": getattr(kernel.state, "last_interaction_timestamp", None),
            "heartbeat": {
                "enabled": bool(getattr(kernel, "_heartbeat_enabled", False)),
                "running": bool(getattr(kernel, "_heartbeat_running", False)),
                "intent_interval": float(getattr(kernel, "_intent_interval", 0.0)),
                "last_intent_time": float(getattr(kernel, "_last_intent_time", 0.0)),
            },
        }
    except Exception as e:
        logger.exception("获取内核状态失败")
        data["kernel"] = {"available": False, "error": str(e)}
    try:
        from nuwa_core.skills.kernel_bridge import registry_status
        data["skills"] = registry_status(service.get_skill_registry())
    except Exception as e:
        data["skills"] = {"available": False, "error": str(e)}
    try:
        store = service.get_session_store()
        data["sessions"] = {"recent": await store.list_sessions(limit=20)}
    except Exception as e:
        data["sessions"] = {"error": str(e)}
    return data


# ======================================================================
# 记忆面板
# ======================================================================

@router.get("/memory/graph")
async def memory_graph(limit: int = Query(300, ge=1, le=1000)) -> Dict[str, Any]:
    """记忆图可视化数据（节点 / 边 / 社区 / 统计）。

    记忆系统不可用或导出异常时返回 ``{"available": false, "reason": ...}``，
    不向调用方抛出异常。注意本静态路由需注册在 ``/memory`` 之前。
    """
    try:
        kernel = service.get_kernel()
        cortex = getattr(kernel, "memory_cortex", None)
        if cortex is None:
            return {"available": False, "reason": "记忆系统不可用"}
        export_fn = getattr(cortex, "export_graph", None)
        if not callable(export_fn):
            return {"available": False, "reason": "当前记忆系统不支持图导出"}
        data = export_fn(limit=limit)
        if not isinstance(data, dict):
            return {"available": False, "reason": "图导出返回结构异常"}
        return data
    except Exception as e:
        logger.exception("记忆图导出失败")
        return {"available": False, "reason": f"记忆图导出失败: {e}"}


@router.get("/memory/{memory_id}/trajectory")
async def memory_trajectory(memory_id: str) -> Dict[str, Any]:
    """获取单条记忆的演化轨迹（从根节点到目标节点的路径）。"""
    try:
        kernel = service.get_kernel()
        cortex = getattr(kernel, "memory_cortex", None)
        if cortex is None:
            raise HTTPException(503, "记忆系统不可用")
        trajectory_fn = getattr(cortex, "get_memory_trajectory", None)
        if not callable(trajectory_fn):
            raise HTTPException(503, "当前记忆系统不支持轨迹查询")
        trajectory = trajectory_fn(memory_id) or []
        if not trajectory:
            raise HTTPException(404, f"未找到记忆 {memory_id} 的轨迹")
        return {"memory_id": memory_id, "trajectory": trajectory}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("获取记忆轨迹失败")
        raise HTTPException(500, f"获取记忆轨迹失败: {e}")


@router.get("/memory")
async def search_memory(
    query: str = Query("", description="检索词，空则返回最近记忆"),
    top_k: int = Query(10, ge=1, le=50),
) -> Dict[str, Any]:
    """语义检索记忆（复用内核记忆皮层：图增强 + 情绪加权）"""
    kernel = service.get_kernel()
    cortex = getattr(kernel, "memory_cortex", None)
    if cortex is None:
        raise HTTPException(503, "记忆系统不可用")
    try:
        if query.strip():
            if hasattr(cortex, "enhanced_recall"):
                memories = cortex.enhanced_recall(query.strip(), top_k=top_k)
            elif hasattr(cortex, "retrieve_memory"):
                memories = cortex.retrieve_memory(query.strip(), top_k=top_k)
            else:
                memories = cortex.get_recent_memories(limit=top_k)
        else:
            memories = cortex.get_recent_memories(limit=top_k) if hasattr(cortex, "get_recent_memories") else []
        return {"memories": memories or [], "query": query}
    except Exception as e:
        logger.exception("记忆检索失败")
        raise HTTPException(500, f"记忆检索失败: {e}")


# ======================================================================
# 配置面板
# ======================================================================

@router.get("/config")
async def get_config() -> Dict[str, Any]:
    """读取 config.yaml 全量内容（表单式编辑器数据源）"""
    return {"config": service.get_config(), "path": str(service._project_root() / "config" / "config.yaml")}


class ConfigSaveRequest(BaseModel):
    config: Dict[str, Any]


@router.put("/config")
async def put_config(req: ConfigSaveRequest) -> Dict[str, Any]:
    """保存 config.yaml，并热更新可安全变更的运行时配置。

    心跳开关/间隔、意图阈值、模型连接与多模型注册立即生效；监听地址、目录、
    外部渠道连接等需要重建进程的配置通过 ``requires_restart`` 明确返回。
    """
    if not service.save_config(req.config):
        raise HTTPException(500, "保存失败，请检查配置格式")
    applied: List[str] = []
    requires_restart: List[str] = []
    extra: Dict[str, Any] = {}
    try:
        kernel = service.get_kernel()
        apply = getattr(kernel, "apply_runtime_config", None)
        if callable(apply):
            result = apply(req.config) or {}
            applied = list(result.get("applied") or [])
            requires_restart = list(result.get("requires_restart") or [])
        flush = getattr(kernel, "flush_runtime_config", None)
        if callable(flush):
            extra = await flush() or {}
    except Exception:
        logger.exception("运行时配置热更新失败（已写入磁盘）")
        requires_restart.append("配置热更新失败，需重启服务")
    body: Dict[str, Any] = {
        "ok": True, "applied": applied, "requires_restart": requires_restart,
    }
    if extra.get("discovered") is not None:
        body["discovered"] = extra["discovered"]
    return body


# ======================================================================
# 日志面板
# ======================================================================

def _log_files() -> List[Path]:
    logs_dir = service._project_root() / "logs"
    if logs_dir.is_dir():
        return sorted(logs_dir.glob("*.log"))
    return []


@router.get("/logs/files")
async def list_log_files() -> Dict[str, Any]:
    return {"files": [f.name for f in _log_files()]}


@router.get("/logs")
async def read_logs(
    file: str = Query("nuwa.log"),
    level: str = Query("ALL"),
    lines: int = Query(200, ge=10, le=1000),
    tail: bool = Query(False, description="返回文件末尾"),
) -> Dict[str, Any]:
    """读取日志文件（按级别过滤，返回末尾 N 行）"""
    if not _SAFE_LOG_NAME.match(file):
        raise HTTPException(400, "非法日志文件名")
    path = service._project_root() / "logs" / file
    if not path.exists():
        return {"file": file, "lines": [], "note": "日志文件不存在"}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise HTTPException(500, f"读取日志失败: {e}")
    all_lines = text.splitlines()
    picked = all_lines if not tail else all_lines[-lines:]
    if level != "ALL":
        picked = [ln for ln in picked if f"| {level.upper()} |" in ln or f" - {level.upper()} - " in ln]
    return {"file": file, "lines": picked[-lines:]}


# ======================================================================
# 用量分析面板
# ======================================================================

@router.get("/analytics")
async def get_analytics(days: int = Query(30, ge=1, le=365)) -> Dict[str, Any]:
    store = service.get_session_store()
    return await store.analytics(days=days)


# ======================================================================
# 资产与授权
# ======================================================================
# 模型注册与聚合调用
# ======================================================================

@router.get("/models")
async def list_models() -> Dict[str, Any]:
    """已注册的模型、provider 与当前选择（auto / 具体模型）"""
    try:
        kernel = service.get_kernel()
        hub = getattr(kernel, "model_hub", None)
        if hub is None:
            return {
                "configured": False,
                "models": [],
                "providers": [],
                "auto_mode": False,
                "current": getattr(kernel, "model_name", ""),
                "last_used": getattr(kernel, "_last_model_id", ""),
            }
        return {
            "configured": True,
            "models": hub.list_models(),
            "providers": hub.list_providers(),
            "auto_mode": hub.auto_mode,
            "current": hub.default_model,
            "last_used": getattr(kernel, "_last_model_id", ""),
        }
    except Exception as e:
        logger.exception("读取模型列表失败")
        return {"configured": False, "models": [], "error": str(e)}


class DiscoverModelsRequest(BaseModel):
    base_url: str
    api_key: str = ""
    timeout: float = 10.0


class RefreshModelsRequest(BaseModel):
    provider_id: str = ""
    force: bool = False


@router.post("/models/discover")
async def discover_models(req: DiscoverModelsRequest) -> Dict[str, Any]:
    """嗅探任意 OpenAI 兼容端点的模型目录（不写配置，仅返回列表供编辑器填充）"""
    try:
        catalog = await discover_remote_model_catalog(req.base_url, req.api_key, req.timeout)
        return {"ok": True, "models": list(catalog.keys()), "catalog": catalog,
                "count": len(catalog)}
    except Exception as e:  # noqa: BLE001 - 嗅探失败作为响应返回，不阻断面板
        logger.warning("嗅探模型目录失败: %s", e)
        return {"ok": False, "models": [], "count": 0, "error": str(e)}


@router.post("/models/refresh")
async def refresh_models(req: Optional[RefreshModelsRequest] = None) -> Dict[str, Any]:
    """刷新已配置 provider 的模型目录（运行时生效，资产同步注册）"""
    try:
        kernel = service.get_kernel()
        refresher = getattr(kernel, "refresh_model_catalog", None)
        if not callable(refresher):
            return {"ok": False, "providers": [], "added": 0,
                    "errors": ["当前内核不支持模型目录刷新"]}
        report = await refresher(
            provider_id=(req.provider_id if req else "") or None,
            force=bool(req.force) if req else False,
        )
        return {"ok": not report.get("errors"), **report}
    except Exception as e:  # noqa: BLE001
        logger.exception("刷新模型目录失败")
        return {"ok": False, "providers": [], "added": 0, "error": str(e)}


# ======================================================================

@router.get("/assets")
async def list_assets() -> Dict[str, Any]:
    """资产清单（三类资产 + 授权状态 + 风险分级）"""
    try:
        kernel = service.get_kernel()
        return {"assets": kernel._assets.list_assets()}
    except Exception as e:
        logger.exception("读取资产清单失败")
        return {"assets": [], "error": str(e)}


class GrantRequest(BaseModel):
    operations: List[str] = ["read"]
    scope: List[str] = []
    # 授权时长（秒）；None 表示长期有效
    ttl_seconds: Optional[int] = None
    note: str = ""


@router.post("/assets/{asset_id:path}/grant")
async def grant_asset(asset_id: str, req: GrantRequest) -> Dict[str, Any]:
    """授予它对某项资产的操作权

    授权是资产从"用户"流向"它"的唯一通道；未授权的用户资产等同不可见。
    """
    import time as _time
    try:
        kernel = service.get_kernel()
        expires_at = (_time.time() + req.ttl_seconds) if req.ttl_seconds else None
        grant = kernel._assets.grant(
            asset_id,
            operations=req.operations,
            scope=req.scope,
            expires_at=expires_at,
            note=req.note,
        )
        return {"ok": True, "asset_id": asset_id, "grant": grant.to_dict()}
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.exception("授权失败")
        raise HTTPException(500, str(e))


@router.delete("/assets/{asset_id:path}/grant")
async def revoke_asset(asset_id: str) -> Dict[str, Any]:
    """撤销授权（资产回归 user，默认不可见）"""
    try:
        kernel = service.get_kernel()
        ok = kernel._assets.revoke(asset_id)
        if not ok:
            raise HTTPException(404, "资产不存在或未授权")
        return {"ok": True, "asset_id": asset_id}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("撤销授权失败")
        raise HTTPException(500, str(e))


# ======================================================================
# 技能执行审计
# ======================================================================

@router.get("/audit")
async def get_audit(limit: int = Query(100, ge=1, le=1000)) -> Dict[str, Any]:
    """技能执行审计记录（最新在前）

    用于追溯"哪些技能被谁触发、结果如何"，是授权层建设的基础。
    """
    try:
        kernel = service.get_kernel()
        return {"entries": kernel._audit.read(limit=limit)}
    except Exception as e:
        logger.exception("读取审计日志失败")
        return {"entries": [], "error": str(e)}


# ======================================================================
# 意图生成（状态 → 想做什么，只提案不执行）
# ======================================================================

@router.get("/intents")
async def list_intents(
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = Query(None, description="proposed/allowed/blocked/needs_confirmation"),
) -> Dict[str, Any]:
    """最近的意图提案及其网关裁决（最新在前）"""
    try:
        kernel = service.get_kernel()
        return {"intents": kernel.recent_intents(limit=limit, status=status)}
    except Exception as e:
        logger.exception("读取意图列表失败")
        return {"intents": [], "error": str(e)}


@router.post("/intents/generate")
async def generate_intents() -> Dict[str, Any]:
    """按当前驱动力生成意图并提交网关裁决；不会执行任何动作"""
    try:
        kernel = service.get_kernel()
        intents = kernel.generate_intents(trigger_source="proactive")
        return {"intents": intents, "executed": False}
    except Exception as e:
        logger.exception("生成意图失败")
        raise HTTPException(500, f"生成意图失败: {e}")


# ======================================================================
# L3 人工审批（WebUI 与 CLI 共用同一队列）
# ======================================================================

@router.get("/approvals")
async def list_approvals(
    limit: int = Query(50, ge=1, le=200),
    status: str = Query("pending", description="pending/approved/rejected/executed/failed/expired/all"),
) -> Dict[str, Any]:
    """待人工确认的 L3 动作提案（未批准前绝不执行）"""
    try:
        kernel = service.get_kernel()
        return {"approvals": kernel.pending_approvals(limit=limit, status=status)}
    except Exception as e:
        logger.exception("读取审批队列失败")
        return {"approvals": [], "error": str(e)}


class ApprovalDecision(BaseModel):
    approved: bool
    decided_by: str = "webui"
    note: str = ""


@router.post("/approvals/{approval_id}/decide")
async def decide_approval(approval_id: str, req: ApprovalDecision) -> Dict[str, Any]:
    """人工批准或拒绝；批准后才调用主动消息通道并写审计"""
    try:
        kernel = service.get_kernel()
        result = await kernel.decide_approval(
            approval_id, req.approved, decided_by=req.decided_by, note=req.note
        )
        if result is None:
            raise HTTPException(404, "审批不存在或已终结")
        return {"ok": True, "approval": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("审批裁决失败")
        raise HTTPException(500, f"审批裁决失败: {e}")


@router.get("/proactive/messages")
async def list_proactive_messages(limit: int = Query(50, ge=1, le=200)) -> Dict[str, Any]:
    """经批准后已发送的主动消息（WebUI 默认落在本地收件箱）"""
    try:
        from nuwa_core.proactive_inbox import get_proactive_inbox
        return {"messages": get_proactive_inbox().read(limit=limit)}
    except Exception as e:
        logger.exception("读取主动消息失败")
        return {"messages": [], "error": str(e)}


# ======================================================================
# 定时任务面板
# ======================================================================

class CronJob(BaseModel):
    name: str
    prompt: str
    interval_seconds: int = 3600
    enabled: bool = True


class CronStore:
    """轻量定时任务：JSON 持久化 + asyncio 循环调度（无额外依赖）"""

    def __init__(self, state_path: Path):
        self.state_path = state_path
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.jobs: List[Dict[str, Any]] = []
        self._last_run: Dict[str, float] = {}
        self._results: Dict[str, str] = {}
        self._task: Optional[asyncio.Task] = None
        self._load()

    def _load(self) -> None:
        import json
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.jobs = data.get("jobs", [])
                self._results = data.get("results", {})
        except Exception as e:
            logger.warning("CronStore 读取失败: %s", e)

    def _persist(self) -> None:
        import json
        self.state_path.write_text(json.dumps({
            "jobs": self.jobs, "results": self._results,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_jobs(self) -> List[Dict[str, Any]]:
        return [dict(j, last_result=self._results.get(j["id"], "")) for j in self.jobs]

    def add(self, job: CronJob) -> Dict[str, Any]:
        import uuid
        item = {
            "id": uuid.uuid4().hex[:10],
            "name": job.name,
            "prompt": job.prompt,
            "interval_seconds": max(60, job.interval_seconds),
            "enabled": job.enabled,
            "created_at": time.time(),
        }
        self.jobs.append(item)
        self._persist()
        return item

    def set_enabled(self, job_id: str, enabled: bool) -> bool:
        for j in self.jobs:
            if j["id"] == job_id:
                j["enabled"] = enabled
                self._persist()
                return True
        return False

    def delete(self, job_id: str) -> bool:
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j["id"] != job_id]
        if len(self.jobs) != before:
            self._persist()
            return True
        return False

    async def run_once(self, job_id: str) -> Dict[str, Any]:
        job = next((j for j in self.jobs if j["id"] == job_id), None)
        if job is None:
            raise HTTPException(404, "任务不存在")
        reply = await self._execute_prompt(job["prompt"])
        self._results[job_id] = reply
        self._persist()
        return {"id": job_id, "reply": reply}

    async def _execute_prompt(self, prompt: str) -> str:
        """执行任务 prompt：走内核对话

        无人值守来源默认禁止触发技能（allow_skills=False）：技能匹配即执行且无
        授权确认，clawhub 技能可 subprocess.run，定时任务不应成为不受控执行通道。
        """
        try:
            kernel = service.get_kernel()
            result = await kernel.process_input(
                prompt,
                system_instruction="[定时任务] 请完成以下事项并给出简要结论。",
                allow_skills=False,
                trigger_source="cron",
            )
            return result.get("reply", "")
        except Exception as e:
            logger.exception("定时任务执行失败")
            return f"[任务执行失败: {e}]"

    async def _loop(self) -> None:
        while True:
            try:
                now = time.time()
                for job in list(self.jobs):
                    if not job.get("enabled"):
                        continue
                    last = self._last_run.get(job["id"], 0)
                    if now - last >= job["interval_seconds"]:
                        self._last_run[job["id"]] = now
                        reply = await self._execute_prompt(job["prompt"])
                        self._results[job["id"]] = reply
                        self._persist()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("定时任务循环异常")
            await asyncio.sleep(30)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()


_cron: Optional[CronStore] = None


def get_cron_store() -> CronStore:
    global _cron
    if _cron is None:
        base = Path(service.get_config().get("data_dir", "data")) / "nuwa" / "web"
        _cron = CronStore(base / "cron.json")
    return _cron


@router.get("/cron")
async def list_cron() -> Dict[str, Any]:
    return {"jobs": get_cron_store().list_jobs()}


@router.post("/cron")
async def create_cron(job: CronJob) -> Dict[str, Any]:
    return get_cron_store().add(job)


@router.put("/cron/{job_id}")
async def toggle_cron(job_id: str, enabled: bool) -> Dict[str, Any]:
    if not get_cron_store().set_enabled(job_id, enabled):
        raise HTTPException(404, "任务不存在")
    return {"ok": True, "enabled": enabled}


@router.delete("/cron/{job_id}")
async def delete_cron(job_id: str) -> Dict[str, Any]:
    if not get_cron_store().delete(job_id):
        raise HTTPException(404, "任务不存在")
    return {"ok": True}


@router.post("/cron/{job_id}/run")
async def run_cron(job_id: str) -> Dict[str, Any]:
    return await get_cron_store().run_once(job_id)


async def record_message_tokens(store, sid: str, role: str, content: str, **extra) -> None:
    """统一的消息落库入口（token 估算）"""
    await store.add_message(sid, role, content, tokens=estimate_tokens(content), **extra)
