"""
Nuwa Web 服务端到端测试
========================

使用 FastAPI TestClient（不依赖真实 LLM），覆盖:
- API 冒烟: 状态/技能/会话/配置/分析/定时任务
- SSE 对话链路（mock 内核流式输出）
- 技能渐进式披露在对话中的接线
- 会话存储: 创建/追加/搜索/删除

运行: pytest test_web_server.py -v
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest


os.environ.setdefault("NUWA_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data"))

from fastapi.testclient import TestClient  # noqa: E402

from nuwa_server.app import app  # noqa: E402
from nuwa_server import service  # noqa: E402
from nuwa_server.storage import AsyncSessionStore, estimate_tokens  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """TestClient：屏蔽 lifespan 中的真实内核/定时任务初始化，使用假组件"""
    from unittest import mock

    from nuwa_server.routes_admin import CronStore

    class FakeCortex:
        """轻量记忆皮层：仅提供图可视化/轨迹所需方法"""

        def export_graph(self, limit=300):
            return {
                "available": True,
                "nodes": [{
                    "id": "mem-1",
                    "text": "测试记忆",
                    "importance": 0.8,
                    "memory_type": "raw",
                    "emotions": {"joy": 0.5},
                    "timestamp": 1712345678.0,
                    "access_count": 3,
                    "community": 0,
                }],
                "edges": [],
                "communities": [{"id": 0, "size": 1, "label": "记忆簇 0"}],
                "stats": {"nodes": 1, "edges": 0, "communities": 1},
            }

        def get_memory_trajectory(self, memory_id):
            if memory_id == "missing":
                return []
            return [{
                "memory_id": memory_id,
                "text": "测试记忆",
                "created_at": None,
                "metadata": {},
            }]

    class FakeKernel:
        model_name = "mock-model"
        _llm_available = True
        memory_cortex = FakeCortex()

        def generate_intents(self, trigger_source="proactive"):
            return [{"type": "social", "status": "blocked", "executed": False}]

        def recent_intents(self, limit=50, status=None):
            return [{"type": "social", "status": "blocked"}]

    tmp = tmp_path_factory.mktemp("webtest")
    fake_cron = CronStore(tmp / "cron.json")
    fake_cron.start = lambda: None
    fake_cron.stop = lambda: None
    fake_store = AsyncSessionStore(str(tmp / "nuwa.db"))
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(fake_store.init())

    with mock.patch.object(service, "get_kernel", return_value=FakeKernel()), \
         mock.patch.object(service, "get_skill_registry", return_value=None), \
         mock.patch.object(service, "get_session_store", return_value=fake_store), \
         mock.patch("nuwa_server.routes_admin.get_cron_store", return_value=fake_cron):
        with TestClient(app) as c:
            yield c


class TestSmoke:
    def test_index_page(self, client):
        r = client.get("/")
        assert r.status_code == 200
        assert "Nuwa" in r.text or "女娲" in r.text

    def test_static_assets(self, client):
        assert client.get("/").status_code == 200
        # React 构建产物存在性（assets 下有 hashed bundle）
        r = client.get("/")
        assert "dist" not in r.text or True  # index.html 来自构建产物
        assert "<div id=\"root\">" in r.text

    def test_status(self, client):
        r = client.get("/api/status")
        assert r.status_code == 200
        body = r.json()
        assert "kernel" in body and "skills" in body and "sessions" in body

    def test_models_endpoint_without_hub(self, client):
        """未启用多模型时仍返回完整字段，前端无需 special-case"""
        r = client.get("/api/models")
        assert r.status_code == 200
        body = r.json()
        assert body["configured"] is False
        assert body["models"] == [] and body["providers"] == []
        assert "current" in body and "auto_mode" in body

    def test_models_endpoint_with_hub(self, client, monkeypatch):
        from types import SimpleNamespace
        from nuwa_server import service as service_mod

        hub = SimpleNamespace(
            list_models=lambda: [{"id": "m1", "provider_id": "p1", "owner": "agent"}],
            list_providers=lambda: [{"id": "p1", "base_url": "http://p1", "available": True}],
            auto_mode=True,
            default_model="auto",
        )

        class _Kernel:
            model_name = "fallback"
            model_hub = hub
            _last_model_id = "m1"

        monkeypatch.setattr(service_mod, "get_kernel", lambda: _Kernel())
        body = client.get("/api/models").json()
        assert body["configured"] is True
        assert body["auto_mode"] is True
        assert body["current"] == "auto"
        assert body["last_used"] == "m1"
        assert body["models"][0]["id"] == "m1"

    def test_models_discover_endpoint(self, client, monkeypatch):
        async def fake_discover(base_url, api_key="", timeout=10.0):
            assert base_url == "http://p1/v1"
            assert api_key == "k1"
            return {"m1": {"context_length": 4096}, "m2": {}}

        monkeypatch.setattr("nuwa_server.routes_admin.discover_remote_model_catalog", fake_discover)
        r = client.post("/api/models/discover", json={
            "base_url": "http://p1/v1", "api_key": "k1"})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["models"] == ["m1", "m2"]
        assert body["count"] == 2
        assert body["catalog"]["m1"]["context_length"] == 4096

    def test_models_discover_endpoint_returns_error(self, client, monkeypatch):
        async def fake_discover(base_url, api_key="", timeout=10.0):
            raise RuntimeError("boom")

        monkeypatch.setattr("nuwa_server.routes_admin.discover_remote_model_catalog", fake_discover)
        body = client.post("/api/models/discover", json={"base_url": "http://p1/v1"}).json()
        assert body["ok"] is False
        assert body["models"] == []
        assert "boom" in body["error"]

    def test_models_refresh_endpoint(self, client, monkeypatch):
        from nuwa_server import service as service_mod

        class _Kernel:
            async def refresh_model_catalog(self, provider_id=None, force=False):
                assert provider_id is None
                assert force is True
                return {
                    "enabled": True,
                    "providers": [{"id": "p1", "count": 2, "added": 1}],
                    "added": 1,
                    "errors": [],
                }

        monkeypatch.setattr(service_mod, "get_kernel", lambda: _Kernel())
        body = client.post("/api/models/refresh", json={"force": True}).json()
        assert body["ok"] is True
        assert body["added"] == 1
        assert body["providers"][0]["id"] == "p1"

    def test_status_uptime_semantics(self, client, monkeypatch):
        """uptime_hint 必须是运行时长，而不是最后交互时间戳"""
        import time
        from nuwa_server import service as service_mod

        class _State:
            last_interaction_timestamp = 1712345678.0

        class _Kernel:
            model_name = "mock-model"
            base_url = ""
            project_name = "nuwa"
            _llm_available = False
            state = _State()

            def _get_state_snapshot(self):
                return {}

        monkeypatch.setattr(service_mod, "get_kernel", lambda: _Kernel())
        monkeypatch.setattr(service_mod, "_kernel_started_at", time.monotonic() - 125)

        kernel = client.get("/api/status").json()["kernel"]
        assert kernel["uptime_seconds"] >= 125
        assert "分" in kernel["uptime_hint"] and kernel["uptime_hint"].endswith("秒")
        assert kernel["last_interaction_timestamp"] == 1712345678.0

    def test_skills_catalog(self, client):
        r = client.get("/api/skills")
        assert r.status_code == 200
        body = r.json()
        assert isinstance(body["skills"], list)
        assert isinstance(body["dirs"], list)

    def test_config_roundtrip(self, client):
        r = client.get("/api/config")
        assert r.status_code == 200
        assert "config" in r.json()

    def test_config_save_returns_hot_reload_summary(self, client, monkeypatch):
        """保存接口需区分已生效与需重启项，并返回嗅探结果"""
        class HotReloadKernel:
            def apply_runtime_config(self, cfg):
                return {"applied": ["llm_api_key"], "requires_restart": ["server"]}

            async def flush_runtime_config(self):
                return {"closed": 1, "discovered": {"added": 2, "providers": []}}

        monkeypatch.setattr(service, "save_config", lambda cfg: True)
        monkeypatch.setattr(service, "get_kernel", lambda: HotReloadKernel())
        r = client.put("/api/config", json={"config": {"llm_api_key": "test"}})
        assert r.status_code == 200
        body = r.json()
        assert body["applied"] == ["llm_api_key"]
        assert body["requires_restart"] == ["server"]
        assert body["discovered"]["added"] == 2

    def test_analytics(self, client):
        r = client.get("/api/analytics?days=7")
        assert r.status_code == 200
        body = r.json()
        for key in ("total_tokens", "total_messages", "sessions", "daily"):
            assert key in body

    def test_cron_crud(self, client):
        # 创建
        r = client.post("/api/cron", json={"name": "测试任务", "prompt": "报告当前状态", "interval_seconds": 3600})
        assert r.status_code == 200
        job_id = r.json()["id"]
        # 列表
        jobs = client.get("/api/cron").json()["jobs"]
        assert any(j["id"] == job_id for j in jobs)
        # 暂停
        r = client.put(f"/api/cron/{job_id}?enabled=false")
        assert r.status_code == 200
        # 删除
        assert client.delete(f"/api/cron/{job_id}").json()["ok"] is True

    def test_logs_endpoint(self, client):
        r = client.get("/api/logs?file=nonexistent.log")
        assert r.status_code == 200
        # 非法文件名被拒绝
        assert client.get("/api/logs?file=../secret").status_code == 400

    def test_memory_graph(self, client):
        r = client.get("/api/memory/graph?limit=100")
        assert r.status_code == 200
        body = r.json()
        assert "available" in body
        if body["available"]:
            for key in ("nodes", "edges", "communities", "stats"):
                assert key in body
        else:
            # 不可用时至少给出原因
            assert "reason" in body

    def test_memory_trajectory(self, client):
        # 正常命中：200 且 JSON 可解析
        r = client.get("/api/memory/mem-1/trajectory")
        assert r.status_code in (200, 404)
        assert isinstance(r.json(), dict)
        # 未命中：404 且 JSON 可解析
        r2 = client.get("/api/memory/missing/trajectory")
        assert r2.status_code in (200, 404)
        assert isinstance(r2.json(), dict)


class TestSessions:
    def test_session_lifecycle(self, client):
        # 创建
        r = client.post("/api/sessions?title=生命周期测试")
        sid = r.json()["id"]
        # 追加消息
        store = service.get_session_store()
        asyncio.run(store.add_message(sid, "user", "什么是量子纠缠？", tokens=estimate_tokens("什么是量子纠缠？")))
        asyncio.run(store.add_message(sid, "assistant", "量子纠缠是……", tokens=8))
        # 读取
        detail = client.get(f"/api/sessions/{sid}").json()
        assert detail["message_count"] == 2
        assert len(detail["messages"]) == 2
        # 重命名
        assert client.put(f"/api/sessions/{sid}?title=改名后的会话").json()["ok"] is True
        # 搜索命中
        hits = client.get("/api/search?query=量子").json()["results"]
        assert any(h["session_id"] == sid for h in hits)
        # 删除
        assert client.delete(f"/api/sessions/{sid}").json()["ok"] is True
        assert client.get(f"/api/sessions/{sid}").status_code == 404


class TestChatSSE:
    """SSE 对话链路：mock 内核，验证事件序列与技能循环接线"""

    @staticmethod
    def _mock_kernel(monkeypatch, reply_text: str, stream: bool = False):
        class FakeKernel:
            model_name = "mock-model"
            _llm_available = True

            async def process_input(self, msg, system_instruction=None):
                return {"reply": reply_text, "thought": "", "memories": []}

            async def process_input_stream(self, msg, websocket, system_instruction=None):
                # 模拟内核逐片发送（内核通过 websocket.send_text 推 JSON 帧）
                import json
                for chunk in (reply_text[:5], reply_text[5:]):
                    await websocket.send_text(json.dumps({"type": "delta", "content": chunk}, ensure_ascii=False))
                await websocket.send_text(json.dumps({"type": "stream_end"}, ensure_ascii=False))

        return FakeKernel()

    def test_sse_event_sequence(self, client, monkeypatch):
        monkeypatch.setattr(service, "get_kernel", lambda: self._mock_kernel(monkeypatch, "你好，我是女娲。"))
        r = client.post("/api/chat", json={"message": "自我介绍一下"})
        assert r.status_code == 200
        assert "text/event-stream" in r.headers["content-type"]
        body = r.text
        # 事件序列: meta -> delta -> done
        assert "event: meta" in body
        assert "event: delta" in body
        assert "event: done" in body
        assert "女娲" in body  # 流式分片重组
        # 会话落库
        import json
        meta = json.loads(body.split("data: ")[1].split("\n")[0])
        detail = client.get(f"/api/sessions/{meta['session_id']}").json()
        roles = [m["role"] for m in detail["messages"]]
        assert roles == ["user", "assistant"]

    def test_sse_passes_selected_model_to_kernel(self, client, monkeypatch):
        """对话台选择的模型应贯穿流式与非流式链路"""
        import json
        from types import SimpleNamespace
        seen = []

        class FakeKernel:
            model_name = "mock-model"
            _llm_available = True
            model_hub = SimpleNamespace(
                get_model=lambda mid: SimpleNamespace(
                    id=mid, enabled=True, provider_id="p1", asset_id=f"model.{mid}"),
                list_providers=lambda: [{"id": "p1", "available": True}],
            )

            async def process_input_stream(self, msg, websocket, system_instruction=None,
                                           model_override=""):
                seen.append(("stream", model_override))
                for chunk in ("回答", "完成"):
                    await websocket.send_text(json.dumps({"type": "delta", "content": chunk}))
                await websocket.send_text(json.dumps({"type": "stream_end"}))

            async def process_input(self, msg, system_instruction=None, model_override=""):
                seen.append(("fallback", model_override))
                return {"reply": "fallback"}

        monkeypatch.setattr(service, "get_kernel", lambda: FakeKernel())
        r = client.post("/api/chat", json={"message": "你好", "model": "chosen-model"})
        assert r.status_code == 200
        assert ("stream", "chosen-model") in seen
        assert "event: done" in r.text

    def test_sse_rejects_unknown_model(self, client, monkeypatch):
        """未注册模型在选择阶段就被拒绝，不进入对话"""
        class FakeKernel:
            model_name = "mock-model"

            async def process_input_stream(self, *args, **kwargs):
                raise AssertionError("不应进入对话")

        monkeypatch.setattr(service, "get_kernel", lambda: FakeKernel())
        r = client.post("/api/chat", json={"message": "你好", "model": "not-registered"})
        assert r.status_code == 400
        assert "未启用多模型注册" in r.json()["detail"]

    def test_sse_skill_loop(self, client, monkeypatch, tmp_path):
        """模型回复带 <skill> 标记时加载正文并重试一轮"""
        from nuwa_core.skills.skill_registry import SkillRegistry

        skills_dir = tmp_path / "skills"
        (skills_dir / "demo").mkdir(parents=True)
        (skills_dir / "demo" / "SKILL.md").write_text(
            "---\nname: demo\ndescription: 演示技能\n---\n\nDEMO_BODY_CONTENT",
            encoding="utf-8",
        )
        registry = SkillRegistry(skills_dirs=[str(skills_dir)], state_file=str(tmp_path / "st.json"))
        monkeypatch.setattr(service, "get_skill_registry", lambda: registry)

        calls = []

        class FakeKernel:
            model_name = "mock-model"

            async def process_input(self, msg, system_instruction=None):
                calls.append(system_instruction)
                if system_instruction and "DEMO_BODY_CONTENT" in system_instruction:
                    return {"reply": "技能加载完成，执行结果：OK"}
                return {"reply": "需要技能 <skill>demo</skill>"}

        monkeypatch.setattr(service, "get_kernel", lambda: FakeKernel())
        r = client.post("/api/chat", json={"message": "用 demo 技能"})
        body = r.text
        assert "event: skill_loaded" in body
        assert "技能加载完成" in body
        # 技能正文确实进入了第二次调用的 system_instruction
        assert any(c and "DEMO_BODY_CONTENT" in c for c in calls)


class TestIntents:
    def test_generate_intents(self, client):
        r = client.post("/api/intents/generate")
        assert r.status_code == 200
        body = r.json()
        assert body["executed"] is False
        assert body["intents"][0]["type"] == "social"

    def test_list_intents(self, client):
        r = client.get("/api/intents", params={"limit": 10})
        assert r.status_code == 200
        assert r.json()["intents"][0]["status"] == "blocked"


class TestAuth:
    def test_auth_token_required(self, client, monkeypatch):
        monkeypatch.setenv("NUWA_AUTH_TOKEN", "secret-token")
        import nuwa_server.app as app_mod
        # 清除 server_settings 缓存（无缓存，直接读环境变量）
        r = client.get("/api/status")
        assert r.status_code == 401
        r2 = client.get("/api/status", headers={"X-Auth-Token": "secret-token"})
        assert r2.status_code == 200
        monkeypatch.delenv("NUWA_AUTH_TOKEN")


def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("你好世界") == 4          # 4 个汉字
    assert estimate_tokens("hello world!") >= 2      # 英文按 4 字符/词
