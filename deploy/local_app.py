"""本地 ASGI 入口：生产组合 + 部署侧 Run 执行 builder。

启动方式：``python -m uvicorn deploy.local_app:app``（工作目录为仓库根）。
"""
import os
from pathlib import Path

from agent_platform.production_config import load_env_file

# 先加载 .env，再导入生产组合根（后者在 import 期校验配置）。
load_env_file()

from agent_platform.production import create_production_app  # noqa: E402
from deploy.local_runtime import build_run_execution  # noqa: E402
from deploy.local_storage import LocalFileObjectStorage  # noqa: E402

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_STORAGE_ROOT = _REPOSITORY_ROOT / ".local-data" / "files"

_storage_root = os.environ.get("LOCAL_OBJECT_STORAGE_DIR", "").strip()
if not _storage_root:
    _storage_root = str(_DEFAULT_STORAGE_ROOT)

app = create_production_app(
    run_execution_builder=build_run_execution,
    session_storage=LocalFileObjectStorage(
        os.path.abspath(os.path.expanduser(_storage_root))
    ),
    local_owner_email=os.environ.get("LOCAL_OWNER_EMAIL"),
    local_tenant_id=os.environ.get("LOCAL_TENANT_ID", "fde"),
)
