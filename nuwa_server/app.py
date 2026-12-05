"""
Nuwa Web 服务 (FastAPI 应用工厂)
================================

REST API + SSE 流式聊天 + 静态 WebUI。

路由总览:
- POST /api/chat        SSE 流式对话（含技能渐进式披露循环）
- /api/sessions         会话 CRUD 与全文搜索
- /api/skills           技能列表/详情/启停/重载
- /api/status 等        管理面板（routes_admin.py）

启动: python run_server.py  (或 uvicorn nuwa_server.app:app)
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse, FileResponse
from pydantic import BaseModel

from . import service
from .routes_admin import router as admin_router
from .storage import estimate_tokens

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"


# ======================================================================
# 生命周期
# ======================================================================

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 启动：预热内核 + 技能注册表 + 会话库建表 + 定时任务
    try:
        store = service.get_session_store()
        await store.init()
    except Exception:
        logger.exception("会话库初始化失败")
    kernel = None
    try:
        kernel = service.get_kernel()
        logger.info("内核就绪: llm_available=%s", getattr(kernel, "_llm_available", False))
        registry = service.get_skill_registry()
        logger.info("技能注册表: %d 项", registry.count() if registry else 0)
    except Exception:
        logger.exception("内核预热失败（服务仍启动，对话时降级）")
    # web 入口此前从不启动心跳：状态只在对话轮次推进，意图提案不会自动发生。
    # 用 getattr 兼容测试里的假内核。
    try:
        starter = getattr(kernel, "start_heartbeat", None)
        if callable(starter):
            starter()
    except Exception:
        logger.exception("心跳启动失败（服务仍启动）")
    try:
        from .routes_admin import get_cron_store
        get_cron_store().start()
    except Exception:
        logger.exception("定时任务调度启动失败")
    # 启动后异步嗅探模型目录：只补 models 为空的 provider，不阻塞 Web 就绪。
    discovery_task: Optional[asyncio.Task] = None
    try:
        refresher = getattr(kernel, "refresh_model_catalog", None)
        if callable(refresher):
            async def _auto_discover_models() -> None:
                # force=True：即使模型 ID 已在配置里，也补齐 /models 的参数元数据
                report = await refresher(force=True)
                if report.get("added"):
                    logger.info("启动时自动嗅探新增 %d 个模型", report["added"])
                if report.get("metadata_updated"):
                    logger.info("启动时补齐 %d 个模型的参数元数据", report["metadata_updated"])

            def _log_discovery_done(task: asyncio.Task) -> None:
                try:
                    task.result()
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.exception("启动时模型目录嗅探失败")

            discovery_task = asyncio.create_task(_auto_discover_models())
            discovery_task.add_done_callback(_log_discovery_done)
    except Exception:
        logger.exception("模型目录自动嗅探启动失败")
    yield
    # 关停：停止心跳（会保存状态）与定时任务
    try:
        stopper = getattr(kernel, "stop_heartbeat", None)
        if callable(stopper):
            stopper()
    except Exception:
        logger.exception("心跳停止失败")
    try:
        from .routes_admin import get_cron_store
        get_cron_store().stop()
    except Exception:
        pass
    if discovery_task is not None and not discovery_task.done():
        discovery_task.cancel()
    try:
        await service.get_session_store().close()
    except Exception:
        pass


app = FastAPI(title="Nuwa Web", version="1.0.0", lifespan=lifespan)
app.include_router(admin_router)


# ======================================================================
# 可选鉴权（配置 auth_token 后除静态资源外均需携带）
# ======================================================================

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    token = service.server_settings().get("auth_token", "")
    if token:
        path = request.url.path
        is_static = path == "/" or path.startswith("/assets") or path.startswith("/docs")
        provided = request.headers.get("X-Auth-Token") or request.query_params.get("token", "")
        if not is_static and provided != token:
            return StreamingResponse(
                iter([json.dumps({"error": "未授权"})]),
                status_code=401,
                media_type="application/json",
            )
    return await call_next(request)


# ======================================================================
# 聊天 (SSE 流式)
# ======================================================================

class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str
    system_instruction: Optional[str] = None
    # 单次对话选择的模型：auto / 已注册模型 ID；空字符串=沿用配置默认
    model: Optional[str] = None


def _model_kwargs(kernel, model: str) -> Dict[str, Any]:
    """兼容测试替身/旧内核：仅在签名支持时传递 model_override"""
    if not model:
        return {}
    fn = getattr(kernel, "process_input_stream", None)
    try:
        supports = "model_override" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        supports = False
    return {"model_override": model} if supports else {}


def _validate_model_selection(kernel, model: str) -> None:
    """校验对话台所选模型：已注册、启用、端点可用且通过网关裁决"""
    model = (model or "").strip()
    if not model or model.lower() == "auto":
        return
    hub = getattr(kernel, "model_hub", None)
    if hub is None:
        raise HTTPException(400, "当前为单模型模式，未启用多模型注册")
    spec = hub.get_model(model)
    if spec is None:
        raise HTTPException(400, f"模型 {model} 未注册")
    if not spec.enabled:
        raise HTTPException(400, f"模型 {model} 已禁用")
    if spec.provider_id not in {p["id"] for p in hub.list_providers() if p["available"]}:
        raise HTTPException(400, f"模型 {model} 的端点不可用")
    gateway = getattr(kernel, "_gateway", None)
    if gateway is not None:
        decision = gateway.check_target(spec.asset_id, operation="execute", trigger_source="user")
        if not decision.allowed:
            raise HTTPException(403, f"模型 {model} 不可调用：{decision.reason}")


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/api/chat")
async def chat(req: ChatRequest) -> StreamingResponse:
    """SSE 流式对话。

    事件序列: meta -> delta* -> done (或 error)
    技能循环: 回复含 <skill>name</skill> 时自动加载正文并追加一轮生成。
    """
    store = service.get_session_store()
    registry = service.get_skill_registry()
    kernel = service.get_kernel()

    selected_model = (req.model or "").strip()
    _validate_model_selection(kernel, selected_model)

    sid = req.session_id
    if sid is None or await store.get_session(sid) is None:
        sid = (await store.create_session(
            model=selected_model or kernel.model_name))["id"]

    user_msg = req.message.strip()
    if not user_msg:
        raise HTTPException(400, "消息不能为空")
    await store.add_message(sid, "user", user_msg, tokens=estimate_tokens(user_msg))

    instruction = req.system_instruction

    sent: list = []  # 事件缓冲：先收集后统一推送，保证 SSE 事件顺序

    async def full_stream() -> AsyncIterator[str]:
        nonlocal instruction
        try:
            yield _sse("meta", {"session_id": sid, "model": selected_model or kernel.model_name})
            mkwargs = _model_kwargs(kernel, selected_model)
            reply = await _stream_turn(kernel, user_msg, instruction,
                                       emit=lambda e, d: sent.append(_sse(e, d)),
                                       model_kwargs=mkwargs)
            from nuwa_core.skills.kernel_bridge import skill_loop_turn
            for _ in range(2):
                needs, merged_instruction, invoked = skill_loop_turn(registry, reply, instruction)
                if not needs:
                    break
                sent.append(_sse("skill_loaded", {"skill": invoked}))
                instruction = merged_instruction
                reply = await _stream_turn(kernel, user_msg, instruction,
                                           emit=lambda e, d: sent.append(_sse(e, d)),
                                           model_kwargs=mkwargs)
            await store.add_message(sid, "assistant", reply, tokens=estimate_tokens(reply))
            sent.append(_sse("done", {
                "reply": reply, "session_id": sid,
                "model": getattr(kernel, "_last_model_id", "") or selected_model,
            }))
        except Exception as e:
            logger.exception("对话流异常")
            sent.append(_sse("error", {"message": str(e)}))
        for item in sent:
            yield item

    return StreamingResponse(full_stream(), media_type="text/event-stream")


async def _stream_turn(kernel, user_msg: str, instruction: Optional[str], emit,
                       model_kwargs: Optional[Dict[str, Any]] = None) -> str:
    """执行一轮内核对话：优先流式（增量 emit），失败回退非流式；返回完整回复"""
    model_kwargs = model_kwargs or {}
    chunks: list = []
    try:
        async for delta in _kernel_stream(kernel, user_msg, instruction, model_kwargs=model_kwargs):
            chunks.append(delta)
            emit("delta", {"text": delta})
    except Exception as e:
        logger.warning("流式对话失败，回退非流式: %s", e)
    reply = "".join(chunks).strip()
    if not reply:
        result = await kernel.process_input(user_msg, system_instruction=instruction, **model_kwargs)
        reply = result.get("reply", "")
        if reply:
            emit("delta", {"text": reply})
    return reply


async def _kernel_stream(kernel, user_msg: str, instruction: Optional[str],
                         model_kwargs: Optional[Dict[str, Any]] = None):
    """内核流式输出的归一化适配（process_input_stream 面向 WebSocket，此处转增量文本）"""
    queue: asyncio.Queue = asyncio.Queue()

    class _Sink:
        """模拟 websocket 接口：捕获内核发送的分片"""

        async def send_text(self, payload: str) -> None:
            try:
                data = json.loads(payload)
            except (json.JSONDecodeError, TypeError):
                data = {"type": "delta", "content": payload}
            await queue.put(data)

        async def send(self, payload: str) -> None:
            await self.send_text(payload)

    task = asyncio.create_task(kernel.process_input_stream(
        user_msg, _Sink(), instruction, **(model_kwargs or {})))
    while True:
        try:
            item = await asyncio.wait_for(queue.get(), timeout=60)
        except asyncio.TimeoutError:
            break
        if item.get("type") in ("stream_end", "end", "done"):
            break
        content = item.get("content") or item.get("delta") or ""
        if content:
            yield str(content)
    if not task.done():
        try:
            await asyncio.wait_for(task, timeout=60)
        except (asyncio.TimeoutError, Exception):
            task.cancel()


# ======================================================================
# 会话管理
# ======================================================================

@app.get("/api/sessions")
async def list_sessions(
    search: str = Query(""), limit: int = Query(100, ge=1, le=500),
) -> Dict[str, Any]:
    return {"sessions": await service.get_session_store().list_sessions(limit=limit, search=search)}


@app.post("/api/sessions")
async def create_session(title: str = "新会话") -> Dict[str, Any]:
    return await service.get_session_store().create_session(title=title)


@app.get("/api/sessions/{sid}")
async def get_session(sid: str) -> Dict[str, Any]:
    store = service.get_session_store()
    session = await store.get_session(sid)
    if session is None:
        raise HTTPException(404, "会话不存在")
    session["messages"] = await store.get_messages(sid)
    return session


@app.put("/api/sessions/{sid}")
async def rename_session(sid: str, title: str) -> Dict[str, Any]:
    if not await service.get_session_store().rename_session(sid, title):
        raise HTTPException(404, "会话不存在")
    return {"ok": True}


@app.delete("/api/sessions/{sid}")
async def delete_session(sid: str) -> Dict[str, Any]:
    if not await service.get_session_store().delete_session(sid):
        raise HTTPException(404, "会话不存在")
    return {"ok": True}


@app.get("/api/search")
async def search_messages(query: str = Query(..., min_length=1)) -> Dict[str, Any]:
    return {"results": await service.get_session_store().search_messages(query)}


# ======================================================================
# 技能管理
# ======================================================================

@app.get("/api/skills")
async def list_skills(
    include_disabled: bool = True,
) -> Dict[str, Any]:
    registry = service.get_skill_registry()
    if registry is None:
        return {"skills": [], "dirs": [], "conflicts": [], "errors": [], "note": "技能注册表不可用"}
    return {
        "skills": registry.list_catalog(include_disabled=include_disabled),
        "dirs": [str(d) for d in registry.skills_dirs],
        "conflicts": registry.get_conflicts(),
        # 加载失败的技能：此前只写日志，面板不可见
        "errors": registry.get_errors() if hasattr(registry, "get_errors") else [],
    }


@app.get("/api/skills/{name}")
async def get_skill_detail(name: str) -> Dict[str, Any]:
    registry = service.get_skill_registry()
    skill = registry.get_skill(name) if registry else None
    if skill is None:
        raise HTTPException(404, "技能不存在")
    detail = skill.to_detail()
    if detail["body"] is None:
        detail["body"] = registry.load_body(name)
    return detail


@app.put("/api/skills/{name}/toggle")
async def toggle_skill(name: str, enabled: bool) -> Dict[str, Any]:
    registry = service.get_skill_registry()
    if registry is None or not registry.set_enabled(name, enabled):
        raise HTTPException(404, "技能不存在")
    return {"ok": True, "name": name, "enabled": enabled}


@app.post("/api/skills/reload")
async def reload_skills() -> Dict[str, Any]:
    registry = service.get_skill_registry()
    if registry is None:
        raise HTTPException(503, "技能注册表不可用")
    registry.reload()
    return {"ok": True, "total": registry.count()}


# ======================================================================
# 静态 WebUI（React 构建产物 static/dist；开发时 vite dev server :5173 代理 API）
# ======================================================================

DIST_DIR = STATIC_DIR / "dist"


@app.get("/")
async def index() -> Any:
    index_file = DIST_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    raise HTTPException(503, "前端尚未构建: 请在 frontend/ 下执行 npm run build")


@app.get("/assets/{asset_path:path}")
async def assets(asset_path: str) -> Any:
    """静态资产服务（React 构建产物），运行时解析并做路径安全校验"""
    base = DIST_DIR / "assets"
    target = (base / asset_path).resolve()
    if not str(target).startswith(str(base.resolve())) or not target.is_file():
        raise HTTPException(404, "资源不存在")
    return FileResponse(target)
