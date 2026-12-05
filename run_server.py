"""
Nuwa Web 服务启动入口
======================

用法:
    python run_server.py                # 默认 127.0.0.1:9119
    python run_server.py --port 9000    # 指定端口
    python run_server.py --host 0.0.0.0 # 允许局域网访问（建议配置 auth_token）
"""

from __future__ import annotations

import argparse
import logging
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Nuwa WebUI / 管理面板服务")
    parser.add_argument("--host", default=None, help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="监听端口 (默认 9119)")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    try:
        import uvicorn
    except ImportError:
        print("缺少依赖: 请先执行 pip install fastapi uvicorn")
        return 1

    from nuwa_server.service import get_config, server_settings

    settings = server_settings()
    host = args.host or settings["host"]
    port = args.port or settings["port"]

    if args.no_browser is False:
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{host}:{port}")).start()

    # 指标服务：此前只有 server_async.py（WS 入口）初始化，WebUI 默认入口
    # （也是 Docker CMD）的 8080/8081 端口一直无响应。这里补上启动；
    # NUWA_METRICS_ENABLED=0 可关闭，NUWA_METRICS_HOST/PORT 控制监听地址。
    if os.environ.get("NUWA_METRICS_ENABLED", "1").strip().lower() not in ("0", "false", "no"):
        try:
            from nuwa_core.metrics_collector import MetricsConfig, init_metrics_collector

            metrics_port = int(
                os.environ.get("NUWA_METRICS_PORT", get_config().get("metrics_port", 8080))
            )
            init_metrics_collector(MetricsConfig(http_port=metrics_port))
            print(f"监控指标: http://{os.environ.get('NUWA_METRICS_HOST', '127.0.0.1')}:{metrics_port}/metrics")
        except Exception as e:
            print(f"[WARN] 指标服务启动失败（WebUI 继续运行）: {e}")

    print(f"Nuwa WebUI: http://{host}:{port}  (Ctrl+C 退出)")
    uvicorn.run("nuwa_server.app:app", host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
