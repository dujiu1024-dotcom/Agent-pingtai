#!/usr/bin/env python3
"""run_bots.py — 多 bot 监听启动器（新版 agent_platform）

为 agency/config.json 里 feishu.apps.prod.bots 定义的每个 bot 起一个独立
listener 进程：
  - 各自注入 FEISHU_BOT / FEISHU_APP_ID，listener 据此从 Keychain 取对应 App Secret
    （见 agent_platform/scheduling/feishu.py: load_feishu_config 的多 bot 分支）
  - FEISHU_BOT=keeper 的进程走资料管理员命令层，其余走秘书意图路由
  - 每个 bot 独立进程、独立日志、崩了 5 秒自动拉起，互不干扰

用法：
  .venv-listener/bin/python3 run_bots.py              # 前台启动全部 bot（Ctrl+C 一起停）
  .venv-listener/bin/python3 run_bots.py keeper       # 只启动指定 bot
  .venv-listener/bin/python3 run_bots.py --list       # 列出 config 里定义的 bot

前置：
  - 各 bot 的 App Secret 已存 macOS Keychain（见 AI公司知识库/11-凭证台账索引.md）
  - .venv-listener 已装 lark-oapi（launchd 同款运行环境）
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "agency" / "config.json"
LISTENER_MODULE = "agent_platform.feishu.listener"
# 新版固定用 .venv-listener 运行环境（launchd 同款）
VENV_PY = ROOT / ".venv-listener" / "bin" / "python3"
LOG_DIR = ROOT / "agency" / "state"


def load_bots():
    """从 config.json 读 prod bots 定义。返回 {bot_name: bot_cfg}。"""
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"读取配置失败 {CONFIG}: {e}")
    bots = (((cfg.get("feishu") or {}).get("apps") or {})
            .get("prod") or {}).get("bots") or {}
    if not bots:
        sys.exit("config.json 里 feishu.apps.prod.bots 为空，没有可启动的 bot。")
    return bots


def spawn(bot_name, bot_cfg):
    """起一个 bot 的 listener 子进程，注入该 bot 的身份环境变量。"""
    app_id = bot_cfg.get("app_id", "")
    env = os.environ.copy()
    env["FEISHU_BOT"] = bot_name
    env["FEISHU_APP_ID"] = app_id
    env.pop("FEISHU_APP_SECRET", None)  # 强制走 Keychain，不继承明文
    env["PYTHONUNBUFFERED"] = "1"
    label = bot_cfg.get("label", bot_name)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(LOG_DIR / f"bot.{bot_name}.out.log", "ab", buffering=0)
    err = open(LOG_DIR / f"bot.{bot_name}.err.log", "ab", buffering=0)
    print(f"[run_bots] 启动 {label}（{bot_name}）app_id={app_id}", flush=True)
    py = str(VENV_PY) if VENV_PY.exists() else sys.executable
    return subprocess.Popen([py, "-m", LISTENER_MODULE],
                            env=env, cwd=str(ROOT), stdout=out, stderr=err)


def main():
    parser = argparse.ArgumentParser(description="多 bot 飞书监听启动器（新版）")
    parser.add_argument("bots", nargs="*", help="只启动指定 bot（默认全部）")
    parser.add_argument("--list", action="store_true", help="列出 config 里定义的 bot 后退出")
    args = parser.parse_args()

    bots = load_bots()
    if args.list:
        for name, cfg in bots.items():
            print(f"  {name:<12} {cfg.get('label', name):<8} app_id={cfg.get('app_id', '')}")
        return

    selected = {k: v for k, v in bots.items() if not args.bots or k in args.bots}
    if not selected:
        sys.exit(f"未找到指定 bot：{args.bots}（可用：{', '.join(bots)}）")

    procs = {}
    for name, cfg in selected.items():
        procs[name] = spawn(name, cfg)

    stop = {"flag": False}

    def shutdown(signum, frame):
        print(f"\n[run_bots] 收到信号 {signum}，停止全部 bot...", flush=True)
        stop["flag"] = True
        for p in procs.values():
            if p.poll() is None:
                p.terminate()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # 看门狗：某个 bot 崩了独立重启，不影响其他 bot
    while not stop["flag"]:
        time.sleep(5)
        for name, cfg in selected.items():
            p = procs[name]
            if p.poll() is not None and not stop["flag"]:
                rc = p.returncode
                label = cfg.get("label", name)
                print(f"[run_bots] {label}（{name}）退出 rc={rc}，5 秒后重启", flush=True)
                time.sleep(1)
                procs[name] = spawn(name, cfg)

    for p in procs.values():
        try:
            p.wait(timeout=10)
        except Exception:
            pass
    print("[run_bots] 全部 bot 已停止。", flush=True)


if __name__ == "__main__":
    main()
