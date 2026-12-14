# Secret and supply-chain governance

## Runtime wiring

- Prefer `VaultAppRoleTokenProvider` + `VaultKvV2SecretBackend` for Vault deployments. Supply AppRole role/secret IDs from the deployment secret injector, never from source control or request payloads.
- Prefer `KmsEnvelopeSecretBackend` + `AwsKmsDataKeyProvider` + `PostgresSecretCiphertextStore` where KMS envelope encryption is required. Plaintext and data keys must not be persisted to SQL.
- Compose either backend with `SecretManager` and `PostgresSecretMetadataRepository`. The application receives a secret only at the point of use; API responses and audit events expose references and versions, not values.
- Keep Vault address, namespace, mount, KMS key ARN and backend selection in trusted deployment configuration. Do not permit tenant input to select arbitrary vault paths or KMS keys.

## Vault least-privilege policy

Bind a dedicated AppRole to a policy scoped to the tenant path prefix actually owned by the workload. Example (replace mount and prefix per deployment):

```hcl
path "platform-secrets/data/tenant-a/*" {
  capabilities = ["create", "update", "read"]
}
path "platform-secrets/metadata/tenant-a/*" {
  capabilities = ["read", "delete"]
}
path "auth/token/lookup-self" {
  capabilities = ["read"]
}
path "auth/token/renew-self" {
  capabilities = ["update"]
}
```

Do not grant `sudo`, `root`, `sys/mounts/*`, broad `secret/*`, or cross-tenant access. Separate provisioning, runtime read/write, and emergency revocation identities. Use short-lived renewable service tokens and rotate the AppRole secret ID through the deployment secret manager.

## KMS least privilege

Grant the runtime identity only `kms:GenerateDataKey` and `kms:Decrypt` on the one configured key ARN. Constrain encryption context with `purpose=agent-platform-secret`; use key-policy/IAM conditions where supported. Deny wildcard resources and key administration to the runtime identity. Key rotation is performed by the key-management role, not the application role.

## Rotation, revocation and recovery

1. Create a new immutable secret version and persist only version metadata.
2. Write the new material to Vault/KMS backend, then atomically activate the new metadata version.
3. Mark prior versions revoked before backend cleanup; never fall back to revoked or unavailable versions.
4. Failed backend deletion remains pending and is retried with `SecretManager.retry_revocations`. Alert on pending age/count and do not report revocation complete until backend cleanup is confirmed.
5. For compromised credentials, revoke all metadata versions first, then retry backend cleanup. Rotate the upstream credential and deploy a fresh version before restoring service.
6. KMS key disablement/deletion is an operator-controlled incident action; preserve encrypted backups and recovery approvals separately.

## Log redaction

Install `configure_secret_log_redaction` during process bootstrap on the root logger (or every application logger that owns handlers). Register known credential values at the boundary where they enter process memory and unregister them after their lifecycle ends. Redaction is defense in depth: never intentionally log secret values, request authorization headers, Vault responses, or KMS plaintext.

## Dependency supply chain

The `dependency-security` workflow runs `pip-audit` against platform dependency manifests on pull requests, main pushes, and a weekly schedule. Remediate exploitable findings by upgrading to a compatible patched release; document unavoidable exceptions with owner and expiry. Pin deployment artifacts with hashes/lockfiles in release packaging and review transitive dependency changes.

## Local launchd services: secret injection and rotation

`deploy/service/com.fde.platform.plist` and `deploy/service/com.fde.feishu-listener.plist` are macOS launchd
definitions for the single-machine deployment. launchd `EnvironmentVariables` are static literals and cannot
read the ambient environment, so both services start through `deploy/service/load-service-env.sh`:

- the plists carry only non-secret configuration (base URL, tenant, model names, log paths);
- `load-service-env.sh` sources `~/.fde/service.env` (override with `FDE_SERVICE_ENV_FILE`), then `exec`s the
  real process. A missing key file aborts startup with exit code 78 instead of silently running without keys;
- the key file must live outside the repository and be `chmod 600`. The repository must never contain model or
  Feishu credentials again.

Template for `~/.fde/service.env` (replace every `REPLACE_*`; the same file serves both services):

```bash
# chmod 600 ~/.fde/service.env
OPENAI_API_KEY=REPLACE_WITH_NEW_MODEL_API_KEY
SENSENOVA_API_KEY=REPLACE_WITH_NEW_MODEL_API_KEY
FEISHU_APP_SECRET=REPLACE_WITH_NEW_FEISHU_APP_SECRET
```

### Rotating the leaked credentials

Two credentials used to be committed in plaintext in the two plists: one OpenAI-compatible model key
(`OPENAI_API_KEY` / `SENSENOVA_API_KEY`, base URL `https://token.sensenova.cn/v1`) and one Feishu app secret
(`FEISHU_APP_SECRET`). Treat both as compromised; deleting the file content is not enough because the values
are already in Git history and in any clone or fork.

1. **Issue new credentials.**
   - Model platform (sensenova console): revoke/disable the leaked key, create a new key, note any per-key quota
     or allowlist that must be recreated.
   - Feishu open platform → the app (`FEISHU_APP_ID` stays unchanged) → 凭证与基础信息 → reset App Secret and
     record the new value. Resetting invalidates the old secret for all long-connection listeners immediately.
2. **Store the new values off-repository.** Write them into `~/.fde/service.env` with `chmod 600` (local
   single-machine deployment), or into the deployment secret manager (Vault AppRole / KMS envelope path described
   above) for anything shared. Keep `deploy/.env` out of Git as well — it is already covered by `.gitignore`.
3. **Restart and verify.**
   - `launchctl kickstart -k gui/$(id -u)/com.fde.platform` and `.../com.fde.feishu-listener`.
   - `deploy/service/fde-service.sh test` must show `/health/live` and `/health/ready` = 200.
   - `deploy/service/fde-service.sh tail-logs listener` must show the WebSocket reconnecting without auth errors.
   - Run one model-backed request and one Feishu-triggered request; the old key must now be rejected (401 /
     invalid credential), which confirms revocation took effect.
4. **Confirm nothing is left in the tree.** `grep -rn "sk-EdnE\|saek3bh0" .` returns nothing, and
   `git grep -n "OPENAI_API_KEY"` only matches placeholders, docs and code that reads the variable.

### Removing the values from Git history

The repository currently has a single commit (`9964492`), so the secrets exist only at `HEAD`; but every clone,
fork and cached CI artifact already has them. Choosing between the two options does not change step 1: rotate
first, always.

| 办法 | 做法 | 代价 |
| --- | --- | --- |
| A. 重写历史 | 用 `git filter-repo --replace-text` 或 BFG 删除该字符串，然后 `git push --force` 覆盖 `main` | 所有协作者必须重新克隆或 `reset --hard`；已开的 PR、fork、分支保护状态、CI 缓存与已发布 artifact 需要重建；GitHub 上的旧提交对象在一段时间内仍可能通过缓存/事件日志访问，必须配合旧 key 作废才算止血 |
| B. 不重写历史 | 只在后续提交中删除明文并轮换 key，历史记录保持原样 | 明文 key 仍能被任何有读权限的人从历史里取出；若 key 已作废则风险收敛为“泄露了已失效凭据”；改动最小、不影响协作 |

推荐：先按第 1 步作废旧 key（这一步决定风险是否收敛），再按 B 处理历史；只有在仓库需要对外交付或合规
要求“历史中不得出现凭据”时，才协调好全体协作者后执行 A。

预防复发：本地可用 `gitleaks`/`detect-secrets` 做 pre-commit 扫描；仓库侧启用 GitHub secret scanning
（这两项都需要仓库管理员在平台侧开启，不在本仓库代码范围内）。

