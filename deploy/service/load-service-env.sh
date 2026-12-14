#!/bin/bash
# launchd 的 EnvironmentVariables 是静态值，无法从外部环境读取。
# 两个服务 plist 都经本脚本启动：先从仓库外的密钥文件注入环境变量，再 exec 真正的进程。
# 仓库内因此不再保存任何模型/飞书密钥。
#
# 密钥文件默认 ~/.fde/service.env，权限必须是 600，可用 FDE_SERVICE_ENV_FILE 覆盖。
set -euo pipefail

ENV_FILE="${FDE_SERVICE_ENV_FILE:-$HOME/.fde/service.env}"

if [ ! -r "$ENV_FILE" ]; then
    echo "[load-service-env] 缺少密钥文件: $ENV_FILE" >&2
    echo "[load-service-env] 创建方法见 docs/security/secret-supply-chain-governance.md 的本地服务密钥轮换章节" >&2
    exit 78
fi

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

exec "$@"
