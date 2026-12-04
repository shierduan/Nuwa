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

    from nuwa_server.service import server_settings

    settings = server_settings()
    host = args.host or settings["host"]
    port = args.port or settings["port"]

    if args.no_browser is False:
        import threading
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(f"http://{host}:{port}")).start()

    print(f"Nuwa WebUI: http://{host}:{port}  (Ctrl+C 退出)")
    uvicorn.run("nuwa_server.app:app", host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
