#!/usr/bin/env python3
"""Docker 部署冒烟检查：在服务器上执行，验证容器与接口是否就绪。

用法：
    python scripts/docker_smoke.py                    # 默认 http://127.0.0.1:9119
    python scripts/docker_smoke.py --base http://host:9119 --token <auth_token>
    python scripts/docker_smoke.py --docker           # 附带 docker compose ps / logs 摘要

退出码：0 全部通过；1 有失败项。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, PASS if ok else FAIL, detail))
    print(f"[{PASS if ok else FAIL}] {name}" + (f"  — {detail}" if detail else ""))


def http_get(base: str, path: str, token: str = "", timeout: float = 8.0):
    req = urllib.request.Request(base.rstrip("/") + path)
    if token:
        req.add_header("X-Auth-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)
    except Exception as e:  # noqa: BLE001
        return 0, str(e), {}


def main() -> int:
    ap = argparse.ArgumentParser(description="Nuwa Docker 部署冒烟检查")
    ap.add_argument("--base", default="http://127.0.0.1:9119", help="WebUI 根地址")
    ap.add_argument("--token", default="", help="auth_token（若配置了）")
    ap.add_argument("--metrics-port", type=int, default=8080, help="JSON 指标端口")
    ap.add_argument("--docker", action="store_true", help="附带 docker compose 状态检查")
    args = ap.parse_args()

    # 1. 前端与静态产物
    code, body, _ = http_get(args.base, "/", args.token)
    check("WebUI 首页", code == 200 and "assets/" in body,
          f"HTTP {code}" + ("" if "assets/" in body else " 未引用构建产物"))

    # 2. 管理 API
    code, body, _ = http_get(args.base, "/api/status", args.token)
    status_ok = code == 200
    kernel = {}
    if status_ok:
        try:
            kernel = json.loads(body).get("kernel", {})
        except Exception:  # noqa: BLE001
            status_ok = False
    check("状态 API /api/status", status_ok,
          f"HTTP {code}" + (f" llm_available={kernel.get('llm_available')}" if kernel else ""))
    if kernel:
        hb = kernel.get("heartbeat") or {}
        check("心跳运行", bool(hb.get("running")),
              f"enabled={hb.get('enabled')} interval={hb.get('intent_interval')}")

    for path, label in [
        ("/api/models", "模型路由 API"),
        ("/api/assets", "资产 API"),
        ("/api/intents", "意图 API"),
        ("/api/audit", "审计 API"),
        ("/api/approvals", "审批 API"),
    ]:
        code, _, _ = http_get(args.base, path, args.token)
        check(label, code == 200, f"HTTP {code}")

    # 3. 指标端口
    host = args.base.split("://", 1)[-1].split("/", 1)[0].split(":")[0]
    code, body, _ = http_get(f"http://{host}:{args.metrics_port}", "/metrics")
    check("JSON 指标端口", code == 200 and bool(body.strip()), f"HTTP {code}")

    # 4. Docker 容器状态（可选）
    if args.docker:
        if shutil.which("docker") is None:
            check("docker 命令可用", False, "未找到 docker")
        else:
            p = subprocess.run(["docker", "compose", "ps", "--format", "json"],
                               capture_output=True, text=True, timeout=20)
            ok = p.returncode == 0 and "running" in p.stdout
            check("容器运行中", ok, (p.stdout or p.stderr).strip()[:200])

    failed = [n for n, s, _ in results if s == FAIL]
    print(f"\n汇总：{len(results) - len(failed)}/{len(results)} 通过")
    if failed:
        print("失败项：" + ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
