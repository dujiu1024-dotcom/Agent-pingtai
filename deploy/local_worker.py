"""本地 Worker 入口：消费平台任务队列（Run execution + Outbox relay）。

启动方式（工作目录为仓库根）：
    DATABASE_URL=... REDIS_URL=... ... python -m deploy.local_worker

与 deploy.local_app（本地 ASGI）使用同一套 Run execution builder 与存储，
确保 worker 消费的正是本地 API 提交到 fde_platform 数据库的任务。
"""
from __future__ import annotations

import asyncio
import logging

from agent_platform.worker import run_worker

from deploy.local_app import app as local_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


def main() -> None:
    asyncio.run(run_worker(production_app=local_app))


if __name__ == "__main__":
    main()
