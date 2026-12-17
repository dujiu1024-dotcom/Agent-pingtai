"""本地 ASGI 入口：生产组合 + 部署侧 Run 执行 builder。

启动方式：``python -m uvicorn deploy.local_app:app``（工作目录为仓库根）。
本地环境文件（``.env.prod`` → ``.env.dev`` → ``.env``）由配置层统一加载，
进程环境变量仍然优先。
"""
import os
from pathlib import Path

from agent_platform.configuration.environment import load_env_files

# 必须在导入 agent_platform.production 之前加载：该模块在导入时就构造默认 app
# 并读取生产配置，否则 .env 里的连接信息来不及生效。
load_env_files()

from agent_platform.production import create_production_app  # noqa: E402
from deploy.local_replay import (  # noqa: E402
    replay_tools_enabled,
    seed_local_replay_registry,
)
from deploy.local_runtime import build_run_execution  # noqa: E402
from deploy.local_storage import LocalFileObjectStorage  # noqa: E402

# 默认落到仓库内 .local-data/，不再依赖某台机器的 macOS 绝对路径；
# 需要换盘时仍可用 LOCAL_OBJECT_STORAGE_DIR 覆盖。
_repo_root = Path(__file__).resolve().parents[1]
_storage_root = os.environ.get("LOCAL_OBJECT_STORAGE_DIR") or str(
    _repo_root / ".local-data" / "files"
)

app = create_production_app(
    run_execution_builder=build_run_execution,
    session_storage=LocalFileObjectStorage(_storage_root),
    local_owner_email=os.environ.get("LOCAL_OWNER_EMAIL"),
    local_tenant_id=os.environ.get("LOCAL_TENANT_ID", "fde"),
)

if replay_tools_enabled():
    # 本地/测试专用回放种子的启动钩子；不开受控触发入口，生产入口没有这段。
    import logging

    from agent_platform.production_config import load_production_settings

    async def _seed_local_replay() -> None:
        settings = load_production_settings()
        created = await seed_local_replay_registry(
            dsn=settings.postgres_dsn,
            tenant_id=os.environ.get("LOCAL_TENANT_ID", "fde"),
        )
        if created:
            logging.getLogger("agent_platform.deploy.replay").warning(
                "REPLAY/TEST DOUBLE seed ready: %s", created,
            )

    app.router.on_startup.append(_seed_local_replay)
