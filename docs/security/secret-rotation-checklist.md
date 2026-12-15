# 明文密钥移出与轮换清单（B1-08 / C4）

本清单记录本轮从工作树移出的明文凭据、轮换责任、计划完成时间与验证方式。
**文档内不写任何真实密钥**，只保留可识别的掩码前缀。

## 一、已移出的凭据

| # | 凭据 | 原位置（已移出） | 当前取值方式 | 掩码 |
|---|---|---|---|---|
| 1 | 飞书自建应用 App Secret（`cli_aa7c73aac5bb5bb4`） | `deploy/service/com.fde.feishu-listener.plist` | 占位符 `__FEISHU_APP_SECRET__`，`deploy/service/fde-service.sh install` 时从同名环境变量渲染 | `saek…(32)` |
| 2 | OpenAI 兼容模型 API Key | `deploy/service/com.fde.platform.plist`、`deploy/service/com.fde.feishu-listener.plist` | 占位符 `__OPENAI_API_KEY__`，同上 | `sk-E…(35)` |
| 3 | SenseNova API Key（与 #2 同值共用） | `deploy/service/com.fde.platform.plist` | 占位符 `__SENSENOVA_API_KEY__`，同上 | `sk-E…(35)` |
| 4 | 飞书多维表格 Base app_token | `agency/config.json` 的 `feishu.base_token` 与 `feishu.base_tokens.prod` | 字段留空；`tools/feishu_env.py` 优先读环境变量 `FEISHU_BASE_TOKEN` | `Vp5T…(27)` |

辅助事实（非密钥，未改动）：`deploy/service/*.plist` 里的 `DATABASE_URL` 不含口令；`LOCAL_OWNER_EMAIL` 属个人信息而非密钥，若需脱敏请单独提需求。

### 移出后必须提供的环境变量

| 变量 | 用途 | 缺失后果 |
|---|---|---|
| `FEISHU_APP_SECRET` | 飞书 listener 鉴权 | `fde-service.sh install` 直接失败，不会写出半成品 plist |
| `OPENAI_API_KEY` | 平台与 listener 调用模型 | 同上 |
| `SENSENOVA_API_KEY` | 模型供应商凭据 | 同上 |
| `FEISHU_BASE_TOKEN` | 多维表格写入 | `AGENCY_ENV=dev/prod` 的脚本会拒绝执行（`tools/feishu_env.py` 显式退出） |

## 二、轮换清单（真实轮换需用户执行）

| # | 凭据 | 责任人 | 计划完成时间 | 轮换方式 | 轮换后验证 |
|---|---|---|---|---|---|
| 1 | 飞书 App Secret | 平台负责人（待用户指派） | 2026-12-16（建议，待确认） | 飞书开放平台 → 应用「凭证与基础信息」→ 重置 App Secret；新值只写进部署机的环境变量/密钥管理器 | `secret_scan` 0 命中；`grep -rn "saek3bh0" .` 为 0；重启 listener 后日志出现 `connected to wss`；`fde-service.sh test` 通过 |
| 2 | 模型 API Key | 平台负责人（待用户指派） | 2026-12-16（建议，待确认） | 供应商控制台新建 Key → 部署机更新 `OPENAI_API_KEY` → 确认新 Key 可用后吊销旧 Key | `curl /health/ready` 返回 200；跑一次真实对话；旧 Key 调用返回 401 |
| 3 | SenseNova Key | 同上 | 2026-12-16（建议，待确认） | 同 #2；若与 #2 共用同一 Key，则一次轮换同时覆盖 | 同 #2 |
| 4 | 飞书 Base app_token | 业务负责人（待用户指派） | 待定（需用户决策，见第三节） | 飞书多维表格不支持原地重置 token，只能新建 Base 并迁移数据，或改用应用授权访问 | 新建 Base 后 `AGENCY_ENV=prod` 脚本可读写；`secret_scan` 0 命中；`grep -rn "Vp5Tbm" .` 为 0 |

**完成时间统一说明**：上表日期是建议值，需用户确认；确认后请把该列改为实际日期。

## 三、需要用户拍板的事项

1. **git 历史仍含旧密钥**。本轮只清理了工作树，历史提交里的旧值仍可被检出。是否重写历史（`git filter-repo` / BFG）影响所有协作者与已发布分支，需你决定。
2. **Base app_token 无法原地轮换**。要么新建 Base 迁移数据，要么改成应用授权；两者都涉及业务数据搬迁，需你选择。
3. **责任人指派**。上表责任人是角色占位，请指定到人。
4. **dev/prod 共用 token 的保护变弱**。`tools/feishu_env.py` 原先把「dev token 等于配置里的 prod token」视为写正式表的风险并退出；配置清空后该比较只能依赖 `feishu.base_tokens.dev` 显式填写。建议 dev 使用独立 Base，并在 `base_tokens.dev` 填入 dev token。

## 四、CI 门禁

| 门禁 | 文件 | 行为 |
|---|---|---|
| 密钥扫描 | `.github/workflows/secret-scan.yml` → `scripts/secret_scan.py` | 11 条规则；覆盖 `docs/`、`agency/`、`deploy/`、`2026-11-12/`、`2026-11-13/`、`scripts/`、`tests/`、`.github/`；有命中即失败 |
| 扫描器自测 | `python3 scripts/secret_scan.py --self-test` | 11 个真样例必须命中、4 个占位样例必须不命中；样例缺失或规则失效即失败 |
| 例外清单 | `scripts/secret_scan_allowlist.txt` | 仅允许测试夹具与 CI 临时服务密码，逐条带理由；不得放入真实凭据 |
| 迁移指纹 | `.github/workflows/migration-fingerprint.yml` | 迁移缺 `.sha256`、编号重复增加、基线陈旧均失败 |

本地复核命令：

```bash
python3 scripts/secret_scan.py --self-test
python3 scripts/secret_scan.py --allowlist scripts/secret_scan_allowlist.txt
python3 scripts/validate_migrations.py \
  --directory agent_platform/storage/postgres \
  --duplicate-baseline agent_platform/storage/postgres/migration_duplicates.baseline.json
```

> 注意：扫描器只报告掩码前缀（如 `sk-E…(35)`），不会把完整密钥写进日志。
