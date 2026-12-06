# 女娲核心系统 - Dockerfile
#
# 多阶段构建：
#   阶段 1 (frontend) —— 用 Node 构建前端，产物落到 nuwa_server/static/dist/
#   阶段 2 (runtime)  —— Python 运行时，默认启动 WebUI（9119）
#
# 历史缺陷：旧版 Dockerfile 未打包 nuwa_server/ 与 frontend/，且 CMD 为
# server_async.py，导致 docker compose up 后拿不到 WebUI。现已修正为默认提供
# WebUI；WebSocket / 指标服务保留为可选入口（见 docker-compose.yml 的 ws profile）。

# ---------------------------------------------------------------- 阶段 1：前端
FROM node:20-slim AS frontend

# 构建源可通过 --build-arg 覆盖；默认官方源，国内部署可传 npmmirror 等镜像
ARG NPM_REGISTRY=https://registry.npmjs.org

WORKDIR /build

# 仅复制依赖清单以命中构建缓存
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm config set registry "$NPM_REGISTRY" \
    && (npm ci --no-audit --no-fund || npm install --no-audit --no-fund)

# 复制前端源码并构建
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------- 阶段 2：运行时
FROM python:3.11-slim AS runtime

# 构建源可通过 --build-arg 覆盖；默认官方源，国内部署可传 aliyun 等镜像
ARG DEBIAN_MIRROR=deb.debian.org
ARG PIP_INDEX_URL=https://pypi.org/simple
# sentence-transformers 会连带拉取数 GB 的 torch/CUDA 依赖；默认不装，代码支持优雅降级。
# 需要 embedding 能力的部署可传 --build-arg WITH_EMBEDDINGS=true
ARG WITH_EMBEDDINGS=false

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    NUWA_ENV=production \
    LOG_LEVEL=INFO \
    NUWA_SERVER_HOST=0.0.0.0 \
    NUWA_SERVER_PORT=9119 \
    NUWA_WS_HOST=0.0.0.0 \
    NUWA_WS_PORT=8766 \
    NUWA_METRICS_HOST=0.0.0.0 \
    NUWA_METRICS_PORT=8080

# 系统依赖：gcc/g++ 供原生扩展编译，curl 供健康检查
# Debian 13 使用 deb822 源（/etc/apt/sources.list.d/debian.sources），替换主机名即可切镜像
RUN sed -i "s|deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y \
    gcc \
    g++ \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Python 依赖
COPY requirements.txt .
RUN if [ "$WITH_EMBEDDINGS" = "true" ]; then \
        cp requirements.txt /tmp/nuwa-requirements.txt; \
    else \
        grep -v '^sentence-transformers' requirements.txt > /tmp/nuwa-requirements.txt; \
    fi \
    && pip install --no-cache-dir --timeout 120 --retries 10 \
        --index-url "$PIP_INDEX_URL" -r /tmp/nuwa-requirements.txt

# 项目代码
COPY nuwa_core/ ./nuwa_core/
COPY nuwa_server/ ./nuwa_server/
COPY scripts/ ./scripts/
COPY skills/ ./skills/
COPY config/ ./config/
COPY *.py ./
COPY *.md ./
COPY LICENSE ./
COPY chat_channels_example_config.yaml ./

# 前端构建产物（来自阶段 1；vite outDir 为 ../nuwa_server/static/dist，
# 在 /build 下构建时产物落在 /nuwa_server/static/dist）
COPY --from=frontend /nuwa_server/static/dist/ ./nuwa_server/static/dist/

# 创建数据与日志目录
RUN mkdir -p /app/data /app/logs

# 暴露端口：WebUI(9119) / WebSocket(8766) / 指标 JSON(8080) / Prometheus 指标(8081)
EXPOSE 9119 8766 8080 8081

# 健康检查：直接探测 WebUI 状态接口
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:9119/api/status?token=${NUWA_AUTH_TOKEN}" > /dev/null || exit 1

# 默认启动 WebUI（--no-browser 避免容器内尝试打开浏览器）
CMD ["python", "run_server.py", "--no-browser", "--host", "0.0.0.0", "--port", "9119"]
