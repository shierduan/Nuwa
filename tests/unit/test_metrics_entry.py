"""指标服务入口轻量测试：只验证配置解析与入口接线，不实际占用端口。"""

from __future__ import annotations

import sys
import types

from nuwa_core.metrics_collector import MetricsConfig


def test_metrics_host_from_env(monkeypatch):
    monkeypatch.setenv("NUWA_METRICS_HOST", "0.0.0.0")
    assert MetricsConfig().host == "0.0.0.0"
    # 显式传值仍被环境变量覆盖（容器部署优先）
    assert MetricsConfig(host="127.0.0.1").host == "0.0.0.0"
    monkeypatch.delenv("NUWA_METRICS_HOST", raising=False)
    assert MetricsConfig().host == "127.0.0.1"


def test_web_entry_initializes_metrics(monkeypatch):
    """run_server.py 必须在 uvicorn.run 前初始化指标收集器"""
    import run_server

    calls = {}
    fake_uvicorn = types.ModuleType("uvicorn")
    fake_uvicorn.run = lambda *a, **kw: calls.update(kw)
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setattr(sys, "argv", ["run_server.py", "--no-browser"])
    monkeypatch.setattr(
        "nuwa_core.metrics_collector.init_metrics_collector",
        lambda cfg: calls.setdefault("metrics", cfg),
    )
    assert run_server.main() == 0
    metrics = calls.get("metrics")
    assert isinstance(metrics, MetricsConfig)
    assert metrics.http_port == 8080
    assert "metrics" in calls
