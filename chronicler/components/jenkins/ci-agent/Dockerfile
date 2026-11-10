# CI Agent 轻量镜像：跑 chronicler 组件自检（契约 + 沙箱可达性测试）
# 刻意精简（python + docker-cli + compose 插件 + git）；重型测试环境仍是 test-python
FROM node:22-bookworm-slim AS node-runtime

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 TZ=Asia/Shanghai

# 复用官方 Node 镜像中的运行时，供 Web/uni-app 项目执行 npm ci 与构建。
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# docker compose v2 插件：沙箱机制（python -m chronicler sandbox）依赖；
# Debian 13 仓库无 docker-compose-v2 包，从官方 docker:29-cli 镜像拷贝（与宿主 daemon 29.x 同代）
COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose

RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
       docker-cli git ca-certificates curl openssh-client postgresql-client \
    && rm -rf /var/lib/apt/lists/*
