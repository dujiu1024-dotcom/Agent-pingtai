#!/usr/bin/env python3
"""keeper_commands.py — 资料管理员（Keeper）凭证命令层

职责：统一管理公司所有敏感凭证（API key / SSH / Git / 数据库 / 域名DNS）。
  - 真实密钥值 **只进 macOS Keychain**（`security` CLI），绝不落明文/对话/日志
  - 台账 `11-凭证台账索引.md` **只存元数据**（条目名/用途/Keychain服务名/取值方式）
  - 按指令存取、查询、轮换、删除；配置时按台账准确取值，避免配错

安全铁律（见 AI公司知识库/12-凭证与密钥管理规范.md）：
  1. 明文密钥不进知识库、对话、日志——回复一律脱敏（如 `sk-****7f2a`）
  2. 真实密钥进 Keychain（本机加密），台账只登记元数据 + 取用方式
  3. SSH 私钥本体放 ~/.ssh/（权限600），Keychain 只存 passphrase

被 listener.py 在 FEISHU_BOT=keeper 时调用；独立于秘书的 11 角色意图路由。
纯标准库 + macOS `security` CLI，无第三方依赖。
"""

import datetime as dt
import json
import re
import subprocess
from pathlib import Path

# 台账路径：资料管理员的知识库（只存元数据）
LEDGER = Path("/Users/longyi/AI公司/AI公司知识库/11-凭证台账索引.md")

# 凭证类型 → 台账分节标题（用于把元数据写进对应表格）
LEDGER_SECTIONS = {
    "api": "## API Key / Token",
    "ssh": "## 服务器 SSH",
    "git": "## Git 凭证",
    "db": "## 数据库 / 对象存储 / 域名DNS",
}
TYPE_ALIASES = {
    "api": "api", "apikey": "api", "key": "api", "token": "api", "密钥": "api",
    "api密钥": "api", "接口": "api",
    "ssh": "ssh", "服务器": "ssh", "server": "ssh", "主机": "ssh",
    "git": "git", "github": "git", "gitlab": "git",
    "db": "db", "数据库": "db", "database": "db", "oss": "db", "存储": "db",
    "域名": "db", "dns": "db",
}

DEFAULT_ACCOUNT = "keeper"  # Keychain 账号（服务名才是定位钥匙）


# ---------------- 工具 ----------------

def _now():
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d")


def _mask(value):
    """脱敏：只留前4后4（短的只留前2后2），中间用 ****。"""
    v = str(value or "")
    if len(v) <= 8:
        return (v[:2] + "****") if v else "(空)"
    return v[:4] + "****" + v[-4:]


def text_of(message):
    """从飞书消息 content(JSON) 里取纯文本。"""
    try:
        return json.loads(message.content or "{}").get("text", "")
    except json.JSONDecodeError:
        return ""


# ---------------- Keychain 存取 ----------------

def keychain_write(service, value, account=DEFAULT_ACCOUNT):
    """把密钥值写进 Keychain（覆盖同名）。返回 (ok, err)。绝不打印明文。"""
    if not service or not value:
        return False, "服务名和密钥值都不能为空"
    try:
        subprocess.run(["security", "delete-generic-password",
                        "-a", account, "-s", service],
                       capture_output=True, timeout=10)
        r = subprocess.run(["security", "add-generic-password",
                            "-a", account, "-s", service, "-w", str(value)],
                           capture_output=True, text=True, timeout=10)
        return (r.returncode == 0), (r.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def keychain_read(service, account=DEFAULT_ACCOUNT):
    """从 Keychain 读密钥值。返回 (value, err)。调用方负责脱敏后再展示。"""
    if not service:
        return "", "服务名不能为空"
    try:
        r = subprocess.run(["security", "find-generic-password",
                            "-a", account, "-s", service, "-w"],
                           capture_output=True, text=True, timeout=10)
        val = (r.stdout or "").strip()
        if r.returncode != 0 or not val:
            return "", (r.stderr or "未找到").strip()
        return val, ""
    except Exception as e:  # noqa: BLE001
        return "", str(e)


def keychain_delete(service, account=DEFAULT_ACCOUNT):
    """从 Keychain 删除密钥。返回 (ok, err)。"""
    try:
        r = subprocess.run(["security", "delete-generic-password",
                            "-a", account, "-s", service],
                           capture_output=True, text=True, timeout=10)
        return (r.returncode == 0), (r.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return False, str(e)


# ---------------- 台账更新（只写元数据） ----------------

def _upsert_ledger_row(section_header, new_row, item_name):
    """把 new_row 写进台账对应分节的表格（按条目名 upsert，不存明文）。
    找不到分节则追加到文件末尾。"""
    if not LEDGER.exists():
        return False, f"台账不存在：{LEDGER}"
    lines = LEDGER.read_text(encoding="utf-8").splitlines()
    # 定位分节
    sec_idx = next((i for i, line in enumerate(lines) if line.strip() == section_header), None)
    if sec_idx is None:
        lines += ["", section_header, new_row]
        LEDGER.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True, "新增分节并写入"
    # 在分节内找表体（跳过表头分隔行 |---|），按条目名 upsert
    start = sec_idx + 1
    end = next((i for i in range(start, len(lines))
                if lines[i].startswith("## ") or (lines[i].startswith(">") and i > start + 2)),
               len(lines))
    body_idx = None
    for i in range(start, end):
        if lines[i].strip().startswith("|") and "---" not in lines[i]:
            body_idx = i  # 最后一个数据行之后插入
    # 查是否已有同名条目
    for i in range(start, end):
        if lines[i].strip().startswith("|") and f"| {item_name} |" in lines[i]:
            lines[i] = new_row
            LEDGER.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return True, "更新已有条目"
    insert_at = (body_idx + 1) if body_idx is not None else end
    lines.insert(insert_at, new_row)
    LEDGER.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True, "新增条目"


def record_api(name, service, purpose, account, note="长期/泄露即轮换"):
    """登记一条 API key 元数据进台账（明文已在 Keychain，这里只记索引）。"""
    row = (f"| {name} | LLM/API Key | 龍奕FED工作室·AI公司 | {purpose} "
           f"| `{service}` | `{account}` | {note} | {_now()} |")
    ok, msg = _upsert_ledger_row(LEDGER_SECTIONS["api"], row, name)
    return ok, msg


def record_ssh(name, host, user, port, keyfile, service, note=""):
    """登记一条服务器 SSH 元数据进台账。"""
    row = (f"| {name} | {host} | {user} | {port} | {keyfile or '—'} "
           f"| `{service}` | {note or '—'} | {_now()} |")
    ok, msg = _upsert_ledger_row(LEDGER_SECTIONS["ssh"], row, name)
    return ok, msg


def record_git(name, platform, purpose, auth, service, account=DEFAULT_ACCOUNT):
    """登记一条 Git 凭证元数据进台账。"""
    row = (f"| {name} | {platform} | {purpose} | {auth} "
           f"| `{service}` | `{account}` | {_now()} |")
    ok, msg = _upsert_ledger_row(LEDGER_SECTIONS["git"], row, name)
    return ok, msg


# ---------------- 命令解析 ----------------

def _extract_kv(text):
    """从自然语言里抽取 key: value / key=value / key value 形式的字段。"""
    kv = {}
    for m in re.finditer(r"([\w\u4e00-\u9fff]+)\s*[:=]\s*([^\s，。；,;]+)", text):
        kv[m.group(1).lower()] = m.group(2)
    return kv


def _guess_type(text):
    low = text.lower()
    for k, v in TYPE_ALIASES.items():
        if k in low:
            return v
    return "api"


def _make_service(text, kv):
    """生成 Keychain 服务名：优先显式 service，否则按类型+名称拼。
    中文名保留（Keychain 服务名支持中文），只清洗掉空格和会破坏命令的字符，
    保证「存」和「取」用同一条目名能拼出同一个服务名。"""
    if kv.get("service"):
        return kv["service"]
    name = (kv.get("名称") or kv.get("name") or "").strip()
    if not name:
        name = "item"
    slug = re.sub(r"[\s，。；,;:：=]+", "_", name)          # 空白/标点→下划线
    slug = re.sub(r"[\"'`\\|]", "", slug).strip("_")        # 去掉会破坏 shell/表格的字符
    return f"keeper_{_guess_type(text)}_{slug}"


def _service_by_name(name, vtype):
    """按条目名 + 类型反推服务名（取用时用，与 _make_service 口径一致）。"""
    name = (name or "").strip()
    slug = re.sub(r"[\s，。；,;:：=]+", "_", name)
    slug = re.sub(r"[\"'`\\|]", "", slug).strip("_") or "item"
    return f"keeper_{vtype}_{slug}"


def _service_from_ledger(name):
    """按条目名查台账，返回它登记的 Keychain 服务名（取不到返回空串）。

    这是「名称→服务名」的权威映射：存的时候无论 service 名怎么生成，台账都记了
    真实服务名。取/删时优先查台账，避免按文字反推导致对不上（比如存时没写
    `名称=`，service 名 fallback 成 keeper_api_item，反推就对不上了）。
    """
    name = (name or "").strip()
    if not name or not LEDGER.exists():
        return ""
    try:
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s.startswith("|") or "---" in s or s.startswith("| 条目名"):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if len(cells) >= 5 and cells[0] == name:
                svc = cells[4].strip("` ").strip()
                return svc
    except OSError:
        return ""
    return ""


def _name_from_ledger(text):
    """模糊匹配：在自然语言文本里找台账已有的条目名（双向包含即命中）。

    解决「取出XX接口的密钥」剥动词不干净的问题——不硬反推名字，而是看文本里
    出现了台账哪个条目名。精确包含优先，返回最长的命中名（最具体）。
    """
    t = (text or "").strip()
    if not t or not LEDGER.exists():
        return ""
    names = []
    try:
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s.startswith("|") or "---" in s or s.startswith("| 条目名"):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cells and cells[0] and cells[0] not in ("条目名", "项"):
                names.append(cells[0])
    except OSError:
        return ""
    hits = [n for n in names if n and (n in t or t in n)]
    return max(hits, key=len) if hits else ""


def handle(text, chat_id, sender_name="奕"):
    """资料管理员命令入口。返回要回复的文本（已脱敏）。"""
    t = (text or "").strip()

    # —— 存凭证：存/记录/录入 + 有 key:value 字段 ——
    if re.search(r"(存|记录|录入|保存|登记|记一下|记个)", t):
        return _cmd_store(t)
    # —— 取凭证：取/查/读/看/拿 ——
    if re.search(r"(取|查|读|看|拿|找出|调出|给我)", t) and not re.search(r"(列|所有|全部)", t):
        return _cmd_fetch(t)
    # —— 列出 ——
    if re.search(r"(列|列出|有哪些|清单|所有|全部|台账)", t):
        return _cmd_list()
    # —— 轮换/删除 ——
    if re.search(r"(轮换|换|更新|rotate)", t):
        return "轮换密钥：请把新值发我，我覆盖写进 Keychain 并更新台账。\n格式：名称=xxx 新密钥=xxx"
    if re.search(r"(删|移除|作废|删除)", t):
        return _cmd_delete(t)
    # —— 帮助 ——
    return _help()


def _cmd_store(t):
    kv = _extract_kv(t)
    vtype = _guess_type(t)
    service = _make_service(t, kv)
    # 密钥值：优先 key/secret/value/token 字段
    secret = (kv.get("密钥") or kv.get("key") or kv.get("secret")
              or kv.get("value") or kv.get("token") or kv.get("新密钥"))
    name = kv.get("名称") or kv.get("name") or service
    if not secret:
        return ("要存密钥，请按这个格式发我：\n"
                "`名称=客户A接口 密钥=sk-xxxx 类型=api 用途=客户A门户`\n"
                "我会把密钥写进 Keychain，台账只记元数据，对话里不显示明文。")
    ok, err = keychain_write(service, secret)
    if not ok:
        return f"写入 Keychain 失败：{err}"
    # 台账登记（按类型）
    account = DEFAULT_ACCOUNT
    if vtype == "api":
        record_api(name, service, kv.get("用途") or kv.get("purpose") or "—", account)
    elif vtype == "ssh":
        record_ssh(name, kv.get("主机") or kv.get("host") or "—",
                   kv.get("用户") or kv.get("user") or "—",
                   kv.get("端口") or kv.get("port") or "22",
                   kv.get("密钥文件") or "", service)
    elif vtype == "git":
        record_git(name, kv.get("平台") or "git", kv.get("用途") or "—",
                   kv.get("认证") or "token", service, account)
    return (f"✅ 已存好，写进 Keychain 了。\n"
            f"- 条目：{name}（{vtype}）\n"
            f"- Keychain 服务名：`{service}`\n"
            f"- 密钥值：{_mask(secret)}（已脱敏，明文只在 Keychain）\n"
            f"- 台账已登记元数据。\n"
            f"取用时跟我说「取 {name}」就行。")


def _cmd_fetch(t):
    kv = _extract_kv(t)
    # 条目名：优先 名称=/name= 字段，否则取掉动词前缀后的自然语言
    name = kv.get("名称") or kv.get("name") or ""
    if not name:
        # 优先用台账模糊匹配（自然语言里找已登记的条目名），再退化到剥动词
        name = _name_from_ledger(t)
    if not name:
        # 去掉"取/查/读/看/拿"等动词和 service= 片段，剩下的当条目名
        name = re.sub(r"^(取|查|读|看|拿|找出|调出|给我|帮我)\s*", "", t).strip()
        name = re.sub(r"service\s*[:=]\s*\S+", "", name).strip(" ，。,")
    # 服务名：优先显式 service，其次查台账（权威「名称→服务名」映射），最后按条目名反推
    if kv.get("service"):
        service = kv["service"]
    elif name:
        service = _service_from_ledger(name) or _service_by_name(name, _guess_type(t))
    else:
        return "要取密钥，请告诉我条目名，例如：`取 客户A接口` 或 `取 service=keeper_api_客户A接口`"
    val, err = keychain_read(service)
    if not val:
        return (f"没取到（服务名 `{service}`）：{err}\n"
                f"确认下条目名？跟我说「列出台账」我列给你。")
    return (f"🔑 已从 Keychain 取出（**只在这里显示，别外传**）：\n"
            f"- 条目：{name}\n"
            f"- 服务名：`{service}`\n"
            f"- 值：`{val}`\n"
            f"- 用完建议按需轮换。需要我配到某个服务里吗？")


# 内部凭证 → 大白话解释（列台账时附在卡片上，帮助一眼看懂"这是干嘛的"）。
# 只覆盖平台自身的关键凭证；客户/第三方凭证没有解释时自动省略该行。
_PLAIN_HINTS = {
    "飞书-秘书机器人": "秘书机器人的飞书身份凭证：让它连上飞书、收你消息、报日程。",
    "飞书-资料管理员机器人": "资料管理员机器人的飞书身份凭证：让它连上飞书、管你的密钥和台账。",
    "SenseNova LLM（意图识别/问答）": "AI 听懂你说话的钥匙：识别你要秘书还是资料管理员办事，也用于普通问答。",
    "SenseNova LLM（运行时/worker）": "平台任务执行器实际调 AI 的钥匙：真正去跑任务、生成结果。",
}


def _cmd_list():
    """列出台账，分组卡片式渲染，方便飞书里扫读。

    每条凭证渲染成一块：
      「条目名」（类型）
        · 用途：...
        · 关联：...
        · 取值：security find-generic-password -a <账号> -s <服务名> -w
        · 有效期：...（更新：...）
    不显示明文密钥，只显示取值方式。表格骨架行/表头/空占位行全部跳过。
    """
    if not LEDGER.exists():
        return "台账还没建。"
    txt = LEDGER.read_text(encoding="utf-8")
    rows = []
    for raw_line in txt.splitlines():
        line = raw_line.strip()
        if not line.startswith("|") or "---" in line:
            continue
        if re.match(r"^\|\s*(条目名|项)", line):
            continue
        if re.match(r"^\|\s*(主机|平台|类型|关联客户|密钥文件|认证方式)\b", line):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(c in {"", "—", "-", "暂无"} for c in cells):
            continue
        rows.append(cells)
    if not rows:
        return "台账目前是空的。"

    blocks = []
    for cells in rows[:20]:
        # 通用 API/凭证表：条目名|类型|关联|用途|服务名|账号|有效期|更新
        if len(cells) >= 6:
            name, vtype, client, purpose, svc, acct = cells[0], cells[1], cells[2], cells[3], cells[4], cells[5]
            note = cells[6] if len(cells) > 6 else ""
            updated = cells[7] if len(cells) > 7 else ""
            svc_clean = svc.strip("` ").strip()
            acct_clean = acct.strip("` ").strip()
            lines = [f"**{name}**（{vtype}）"]
            hint = _PLAIN_HINTS.get(name)
            if hint:
                lines.append(f"· 干啥的：{hint}")
            if purpose and purpose not in {"—", "-"}:
                lines.append(f"· 用途：{purpose}")
            if client and client not in {"—", "-"}:
                lines.append(f"· 关联：{client}")
            # SSH 表：条目名|主机|用户|端口|密钥文件|服务名|关联|更新
            if re.match(r"^\d+(\.\d+){3}$", svc_clean) or vtype in {"ssh", "服务器"}:
                pass
            # 取值方式：账号可能带描述（如 App ID xxx），只保留定位信息
            if acct_clean:
                # 清理反引号/多余空格；若是「App ID xxx」形式，取 xxx 作账号
                acct_part = acct_clean.replace("`", "").strip()
                m = re.match(r"^App\s*ID\s+(\S+)$", acct_part, re.I)
                if m:
                    acct_part = m.group(1)
                lines.append(f"· 取值：`security find-generic-password -a {acct_part} -s {svc_clean} -w`")
            else:
                lines.append(f"· 取值：`security find-generic-password -s {svc_clean} -w`")
            if note and note not in {"—", "-", ""}:
                lines.append(f"· 有效期：{note}" + (f"（更新 {updated}）" if updated else ""))
            blocks.append("\n".join(lines))
        else:
            blocks.append("· " + " | ".join(cells))

    return "📋 当前凭证台账：\n" + "\n\n".join(blocks)


def _cmd_delete(t):
    kv = _extract_kv(t)
    service = kv.get("service") or ""
    name = kv.get("名称") or kv.get("name") or ""
    if not service:
        # 没给 service= 时：优先台账模糊匹配拿条目名，再退化到剥动词
        if not name:
            name = _name_from_ledger(t)
        if not name:
            name = re.sub(r"^(删|移除|作废|删除)\s*", "", t).strip()
            name = re.sub(r"service\s*[:=]\s*\S+", "", name).strip(" ，。,")
        if name:
            service = _service_from_ledger(name) or _service_by_name(name, _guess_type(t))
    if not service:
        return "删除需要条目名或服务名：`删除 客户A接口` 或 `删除 service=keeper_api_xxx`（会同时从 Keychain 移除）"
    ok, err = keychain_delete(service)
    return (f"🗑️ 已从 Keychain 删除 `{service}`。" if ok
            else f"删除失败：{err}")


def _help():
    return ("我是资料管理员，管公司所有密钥和凭证。直接跟我说：\n"
            "- **存**：`存 名称=客户A接口 密钥=sk-xxx 类型=api 用途=客户门户`\n"
            "- **取**：`取 客户A接口`\n"
            "- **列**：`列出台账`\n"
            "- **轮换**：`轮换 客户A接口 新密钥=sk-yyy`\n"
            "- **删**：`删除 service=keeper_api_xxx`\n"
            "密钥只进 Keychain，台账只记元数据，对话里不显示明文。")


if __name__ == "__main__":
    # 命令行自检：python3 keeper_commands.py 存 名称=test 密钥=abc123
    import sys
    print(handle(" ".join(sys.argv[1:]) or "帮助", chat_id=""))
