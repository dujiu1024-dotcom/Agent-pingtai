# 迁移登记表（001-135）与编号对照

`agent_platform/storage/postgres/` 下的 SQL 迁移按文件名数字前缀顺序执行，`scripts/migrate_postgres.sh`
把已应用的文件名与内容 SHA-256 记进 `platform_schema_migrations`。2026-12 之前该目录有 135 个文件、
26 组编号重复（如 4 个 `044_*`、3 个 `041_*`）、0 个指纹文件，`scripts/validate_migrations.py`
因此恒返回 `valid:false`，且从未接入任何流水线。

本次按「原排序顺序」重排为 001-135 连续编号，**文件内容逐字节不变**，所以迁移的相对执行顺序与改动前
完全一致（等价的重复内容文件仍然彼此相邻）。同时为每个迁移补了 `<migration>.sql.sha256` 旁车文件。

- 迁移文件：135 个，编号 001-135 连续无重复
- 指纹文件：135 个，内容为 `<sha256>  <migration>.sql`，可直接 `sha256sum -c`
- 执行顺序：与改动前一致（重排只是消除并列编号，没有搬家）
- 应用启动仍不执行迁移，迁移只能由 `scripts/migrate_postgres.sh` 显式触发

## 校验方式

只读、无数据库、无第三方依赖，可在任意机器执行：

```bash
python3 scripts/validate_migrations.py --directory agent_platform/storage/postgres
```

通过时输出 `"valid": true`、`"verified_checksum_count": 135`、`"issues": []`，退出码 0；
任何编号重复、缺指纹、指纹不符都会让退出码为 1 并列出具体文件。

独立核对指纹（在迁移目录内执行，路径相对）：

```bash
cd agent_platform/storage/postgres && sha256sum -c *.sha256 --quiet
```

CI 接入：`ci.yml` 新增独立 job `migrations`（`Migration registry validation`），只跑上面第一条命令，
不依赖 `changes` 判定、不连接数据库、不写文件。

## 改动后需要同步的引用

文件名变了，仓库里按旧文件名定位迁移的地方会失效，按类型列出（本次未改动这些文件，属对应负责人处理）：

- `docs/` 下 37 个文件 726 处旧文件名引用，集中在
  `docs/architecture/A5_END_TO_END_EVIDENCE_MATRIX.md`（445 处）与
  `docs/architecture/C4_MODULE_COVERAGE_AUDIT.md`（131 处）。按下方对照表可机械替换。
- `tests/` 下 8 个文件 30 处旧文件名引用：`test_downgrade_postgres_runner.py`(9)、
  `test_issue_16_a_16_03_delivery_readiness.py`(9)、`test_issue_17_a_17_03_delivery_readiness.py`(5)、
  `test_session_conversation_migration.py`(2)、`test_embedding_dimension_baseline.py`(2)、
  `test_data_lifecycle_audit_migration.py`(1)、`test_graph_delete_propagation.py`(1)、
  `test_issue_15_a_15_03_audit_boundary.py`(1)。
- `scripts/benchmark_graph_storage.py` 里有一处提示字符串写着
  `agent_platform/storage/postgres/082_graph_storage.sql`（现为 `106_graph_storage.sql`），只影响提示文案。

## 已部署数据库：迁移台账改名

`platform_schema_migrations` 以文件名为主键。改名后旧台账记录对不上，下一次
`scripts/migrate_postgres.sh` 会把所有迁移当作新迁移重新执行；其中 16 个迁移不是幂等的
（`011/016_audit_append_only`、`033_quota_reserve_null_safety`、`041/042/048_queue_worker_concurrency_quotas`、
`043_queue_worker_quota_scopes`、`062_run_human_approval`、`098_public_api_idempotency`、
`118_graph_candidate_file_source`、`122_knowledge_embeddings_bge_m3`、`125_dead_letter_relax_check`、
`126_nullable_audit_actor`、`127_run_context_snapshots_drop_legacy_columns`、
`129_knowledge_embedding_dimensions_1024`、`132_knowledge_embedding_dimension_indexes`），
重复执行会因对象已存在而失败。

已有数据的库在升级到本次改动前，必须先按附录 A 把台账改名（台账名与校验和不变，因为文件内容没变），
再执行 `migrate_postgres.sh`；全新库不需要这一步。

## 新旧编号对照表

`不变` 表示文件名未改；`sha256` 为文件内容指纹，与 `<migration>.sql.sha256` 一致。

| # | 新文件名 | 旧文件名 | sha256 |
| --- | --- | --- | --- |
| 001 | `001_platform_core.sql` | 不变 | `4e5735187aec3e8dad919083dd78f8e9034f9087ae17f2bcbd0586417bf34e50` |
| 002 | `002_event_receipts.sql` | 不变 | `7ddbed87a05a2b54e6a21dcf9f38d860fc21391996614f9ecf759eeab2564421` |
| 003 | `003_event_retry_and_dlq.sql` | 不变 | `7001cdb1e79fec4b4102573ef4193d80c5ef6ab6dc12810d858317be850eb687` |
| 004 | `004_tool_audit_run_context.sql` | 不变 | `3d4e36a8352f6b783d1cdf9c310229da407d1d969deb0424e3a9bbfeafccba0d` |
| 005 | `005_identity_tenant_auth.sql` | 不变 | `a99a41986e05857541bf51c46bd0adab8754cfd2da45ed895c32d5703570e376` |
| 006 | `006_knowledge_memory.sql` | 不变 | `65cf8e61a48002b61ec4e731f0ef2469539eb66bd0bc62d27d7dccba7ee68775` |
| 007 | `007_service_identity_credentials.sql` | 不变 | `ae28fc89a9e60e7cbbcebd4b814a832a22de185bc5ae097a8b4771a3b93fb342` |
| 008 | `008_knowledge_connector_sync.sql` | 不变 | `485c43a637bf118f985994c6eeb48a797eaed9d639e96935d34328efa0449b11` |
| 009 | `009_memory_versions.sql` | 不变 | `4eb46951471a21a5c94918b52f43cd88593e666c2a7a024ad006a034b368bb1b` |
| 010 | `010_gateway_runtime.sql` | 不变 | `b9867675d07fdcdf48ca60da952fd63e25a434899c80b8d31236fe29e00e8c17` |
| 011 | `011_audit_append_only.sql` | 不变 | `3bdc70628d743c234652077cad86208127d1c013d29295c6ec779188b93eb020` |
| 012 | `012_registry_sessions_assets.sql` | `011_registry_sessions_assets.sql` | `c6825f7121fd55272f0420975a60c831f37f163a736a39f3ccf10437863f5e28` |
| 013 | `013_connector_sync.sql` | `012_connector_sync.sql` | `f713ebaf1c9e1498ac295f663fb6872373f2cf3fc0a6a9369776b09f9c4a437f` |
| 014 | `014_tool_effect_idempotency.sql` | `013_tool_effect_idempotency.sql` | `1975e74baca65456fe9123794a4e73075c0027f7f2a72637d034683481cefcf1` |
| 015 | `015_run_registry_snapshot.sql` | `014_run_registry_snapshot.sql` | `6e6964028a69fc6156bc6776bcd100a2321600087aa14a292627085df7b0855c` |
| 016 | `016_audit_append_only.sql` | `015_audit_append_only.sql` | `3bdc70628d743c234652077cad86208127d1c013d29295c6ec779188b93eb020` |
| 017 | `017_tenant_quotas_cost.sql` | `016_tenant_quotas_cost.sql` | `da42151391a043750e4ecfd21cfe064784b34a6561672ea8d8d61be6bd02e8e2` |
| 018 | `018_prompt_registry.sql` | `017_prompt_registry.sql` | `d4d587d96bcc093f3da7166b322937ee240bb810418ecedb41bbb005513039d2` |
| 019 | `019_approval_revocation.sql` | `018_approval_revocation.sql` | `ee2d4d4e64eba9b2face8afb9f5dc256c6753504eaa27e2b383331104cd8a7d3` |
| 020 | `020_eval_datasets.sql` | `019_eval_datasets.sql` | `6db02a5e24278fd5ec105a941fc356ed40c727f8915954f51e53e01685efb886` |
| 021 | `021_alert_events.sql` | `020_alert_events.sql` | `0906b7fcede4c63763f5fc89cf82b055fe7c6556a0004fcda88f6a945ca527a4` |
| 022 | `022_alert_delivery_outbox.sql` | `021_alert_delivery_outbox.sql` | `ae2fea18ceff0ee100ebe7b6aa1378853182f808bce82059e0cfa67bb3d96b1b` |
| 023 | `023_secret_versions.sql` | `021_secret_versions.sql` | `ce21386e0996330e5e07006ee449eda72485ac954c6ec479f2784ade39a0fc92` |
| 024 | `024_data_migration_batches.sql` | `022_data_migration_batches.sql` | `9f5b71411b5de7be9a93c5955d733cc29304bf7079aa2c51c911e8a89a0b1b5f` |
| 025 | `025_webhooks.sql` | `023_webhooks.sql` | `6f4ef139f3fcccfb22621761f3dc1e1d481e7f42a93ed362f3e1f4ae1beadf09` |
| 026 | `026_registry_runtime_governance.sql` | `024_registry_runtime_governance.sql` | `a398c6ec4b531945cbb49b63d78773f34fca72ce1ebaecfd273473222ac941d0` |
| 027 | `027_asset_connector_workers.sql` | `025_asset_connector_workers.sql` | `9b1e92d02a12aaee36a98c16d45e22192672765938a282b191d450be065f62c7` |
| 028 | `028_workbench_task_execution.sql` | `025_workbench_task_execution.sql` | `9401f3d9dc8412751dff4de681fd3171eb2cf7c5114cc8acfeadfc3c795f59d7` |
| 029 | `029_platform_connector_catalog.sql` | `026_platform_connector_catalog.sql` | `27ed3c04413086dfd1f4fd4a2ed18581c991ebec63bb991beee82c3a842d579a` |
| 030 | `030_file_processing_jobs.sql` | `027_file_processing_jobs.sql` | `0823ae0c2c0033bfd47d169b19e4649fa148f4440eac8c671e8607db1aad3e75` |
| 031 | `031_task_center_interventions.sql` | `028_task_center_interventions.sql` | `5dc3e53d035ccb0d1132ccff467e0b1823f1e3cc896f27d8f77d8fc974d6ccc6` |
| 032 | `032_connector_cleanup_jobs.sql` | `029_connector_cleanup_jobs.sql` | `36c4a5219e585e406aa12bf64bb6c05fc03ad2c8677899f4f69f4c61eeedc1e0` |
| 033 | `033_quota_reserve_null_safety.sql` | `030_quota_reserve_null_safety.sql` | `e5fe6ac97062f0667da1ba06959867c9eba22809b0add213eecbf90dd831a5dc` |
| 034 | `034_workbench_task_execution.sql` | `031_workbench_task_execution.sql` | `9401f3d9dc8412751dff4de681fd3171eb2cf7c5114cc8acfeadfc3c795f59d7` |
| 035 | `035_knowledge_acl_enforcement.sql` | `032_knowledge_acl_enforcement.sql` | `b0492404dd6da073695d97974e19179f2cab47833546a660bbacb8b2d8f80d16` |
| 036 | `036_quota_split_token_budgets.sql` | `033_quota_split_token_budgets.sql` | `26808b7d77f31b4a84dede459342b3b20dfce7262340d5a76b0aaa7cbee6accf` |
| 037 | `037_eval_human_scores.sql` | `034_eval_human_scores.sql` | `05447065f55e6eff9620e335a20137630167c076e93bf9ccde2f32db03be11b6` |
| 038 | `038_secret_revocation_recovery.sql` | `035_secret_revocation_recovery.sql` | `f283c5cb1be43fa46f258190c2ceba445ad06ded1c8aaee2d8f4cc8a39896265` |
| 039 | `039_quota_split_token_budgets.sql` | `036_quota_split_token_budgets.sql` | `26808b7d77f31b4a84dede459342b3b20dfce7262340d5a76b0aaa7cbee6accf` |
| 040 | `040_alert_delivery_outbox.sql` | `037_alert_delivery_outbox.sql` | `15e4b2feb91345d7808265a0022334f38ed10b595797ccd1a3f03d4b4d01bab8` |
| 041 | `041_queue_worker_concurrency_quotas.sql` | `037_queue_worker_concurrency_quotas.sql` | `20a73eb3ae219a31323c478eb1112fa0301b7a545eb6d12e3964a89d26e58f74` |
| 042 | `042_queue_worker_concurrency_quotas.sql` | `038_queue_worker_concurrency_quotas.sql` | `3eed563f4c2c55dc6b9030c0424977ced247870dc9ec7b409a6d11fce254356b` |
| 043 | `043_queue_worker_quota_scopes.sql` | `038_queue_worker_quota_scopes.sql` | `39145e6dc6b3b13e470524a9d8e695b8aa154008b8854eab7f006dfecf2ac149` |
| 044 | `044_tool_effect_reconciliation.sql` | `038_tool_effect_reconciliation.sql` | `f6b244841cc227e59d516a068040069b3861f0b70082c0e991ae6002e0335b3a` |
| 045 | `045_quota_reservation_leases.sql` | `039_quota_reservation_leases.sql` | `af4d6846327a1718d9f4e0c459ba0025d0a2a9e6ae1774277e34c0ed89f672b1` |
| 046 | `046_subject_deletion_ledger.sql` | `040_subject_deletion_ledger.sql` | `7511dcbe49814f10d03cc0354ea8d6cbfd72c6043396a7a9c90600edcc250f84` |
| 047 | `047_tool_effect_reconciliation.sql` | `040_tool_effect_reconciliation.sql` | `f6b244841cc227e59d516a068040069b3861f0b70082c0e991ae6002e0335b3a` |
| 048 | `048_queue_worker_concurrency_quotas.sql` | `041_queue_worker_concurrency_quotas.sql` | `20a73eb3ae219a31323c478eb1112fa0301b7a545eb6d12e3964a89d26e58f74` |
| 049 | `049_subject_deletion_ledger.sql` | `041_subject_deletion_ledger.sql` | `7511dcbe49814f10d03cc0354ea8d6cbfd72c6043396a7a9c90600edcc250f84` |
| 050 | `050_tool_effect_reconciliation.sql` | `041_tool_effect_reconciliation.sql` | `f6b244841cc227e59d516a068040069b3861f0b70082c0e991ae6002e0335b3a` |
| 051 | `051_quota_reservation_leases.sql` | `042_quota_reservation_leases.sql` | `645384d331ba512f38e3963b5df0209879b649a47ca422c4c0f6cdb96516ace4` |
| 052 | `052_root_run_quota_attribution.sql` | `042_root_run_quota_attribution.sql` | `368932421c706a892e6c859aad9945c165ac56ebfb81c14a63fa0e199956ad42` |
| 053 | `053_quota_reservation_groups.sql` | `043_quota_reservation_groups.sql` | `26433be0ca01987fe135f21cca84191355e55328f5a17b4a7dc21e9539059f12` |
| 054 | `054_file_asset_versions.sql` | `044_file_asset_versions.sql` | `2a3d02500ada07ca988c13ac7e6fc5ab7224b38dbb0819a5fe0272db92821bb2` |
| 055 | `055_model_pricing_catalog.sql` | `044_model_pricing_catalog.sql` | `f5a3a095d82dc4441cd6766fc9a6adf11651767b25ee7b5320476d551f52f180` |
| 056 | `056_quota_context_window_budget.sql` | `044_quota_context_window_budget.sql` | `41a8800d4c282a5f5680df8503351e9f9341680ecc7f0900cf12a14d1b6fa8e7` |
| 057 | `057_workbench_task_priority.sql` | `044_workbench_task_priority.sql` | `18cb92d10f3f390d13ab68f8198b164ca72f9b6b7bc959d6cc6e5c6cd87ebfc9` |
| 058 | `058_file_processing_observability.sql` | `045_file_processing_observability.sql` | `57f89ed9d5b381590d6231c07f056f265d5a9689a51deb2c667ff8f855871895` |
| 059 | `059_workbench_task_priority.sql` | `045_workbench_task_priority.sql` | `18cb92d10f3f390d13ab68f8198b164ca72f9b6b7bc959d6cc6e5c6cd87ebfc9` |
| 060 | `060_connector_sync_jobs.sql` | `046_connector_sync_jobs.sql` | `39ecdfb1b1dd13640c101cd75ed71db99b2060af40b0bc952ea540c5ef5bd51e` |
| 061 | `061_workbench_task_retry.sql` | `046_workbench_task_retry.sql` | `e39f75c22ddc1640d0d8a096323e0d8dad288eed99cc09de2b835f23570e1445` |
| 062 | `062_run_human_approval.sql` | `047_run_human_approval.sql` | `d306171e04bf5c92fa1ed77522ec51a02f482d5d73e9a7151cea00ab375f9c51` |
| 063 | `063_resource_project_scope.sql` | `048_resource_project_scope.sql` | `ea948e1da5d995d287eb52a74cad340bc14e6e3b701541f6429286d4bc371b1e` |
| 064 | `064_run_context_snapshots.sql` | `048_run_context_snapshots.sql` | `710b3e021b0733e4a466b2a5ab24d85312d03b47f3a7abffc5859716882c3643` |
| 065 | `065_data_migration_staging.sql` | `049_data_migration_staging.sql` | `b4c660435503bb6a02d444a4db8e18dac6b8b681e79b651b8397a040df3110f9` |
| 066 | `066_run_model_call_budget_ledger.sql` | `049_run_model_call_budget_ledger.sql` | `691f9d4f1178d88ba07c3d05fbb7ecf293c3d19a9cec32eb3920fcde3d546e51` |
| 067 | `067_quota_reservation_groups.sql` | `050_quota_reservation_groups.sql` | `26433be0ca01987fe135f21cca84191355e55328f5a17b4a7dc21e9539059f12` |
| 068 | `068_run_budget_lineage.sql` | `050_run_budget_lineage.sql` | `a3e7a8c2acf0265a7e76b1c01192b0c3228834795bae8f7f5ea2e2900a2225da` |
| 069 | `069_model_pricing_catalog.sql` | `051_model_pricing_catalog.sql` | `f5a3a095d82dc4441cd6766fc9a6adf11651767b25ee7b5320476d551f52f180` |
| 070 | `070_quota_context_window_budget.sql` | `052_quota_context_window_budget.sql` | `41a8800d4c282a5f5680df8503351e9f9341680ecc7f0900cf12a14d1b6fa8e7` |
| 071 | `071_file_processing_observability.sql` | `053_file_processing_observability.sql` | `57f89ed9d5b381590d6231c07f056f265d5a9689a51deb2c667ff8f855871895` |
| 072 | `072_workbench_task_priority.sql` | `054_workbench_task_priority.sql` | `18cb92d10f3f390d13ab68f8198b164ca72f9b6b7bc959d6cc6e5c6cd87ebfc9` |
| 073 | `073_connector_sync_jobs.sql` | `055_connector_sync_jobs.sql` | `44b9434b092041a7fda5e9167c0e9a08e5e28fec1c3fdc180d7227a647fa54ea` |
| 074 | `074_workbench_task_retry.sql` | `056_workbench_task_retry.sql` | `e39f75c22ddc1640d0d8a096323e0d8dad288eed99cc09de2b835f23570e1445` |
| 075 | `075_resource_project_scope.sql` | `057_resource_project_scope.sql` | `ea948e1da5d995d287eb52a74cad340bc14e6e3b701541f6429286d4bc371b1e` |
| 076 | `076_platform_credentials.sql` | `058_platform_credentials.sql` | `ffcd54e18a86bb3d31d67747ec5409b782d5344165e20b4ddfd3ebf5b1713e3e` |
| 077 | `077_run_context_snapshots.sql` | `058_run_context_snapshots.sql` | `710b3e021b0733e4a466b2a5ab24d85312d03b47f3a7abffc5859716882c3643` |
| 078 | `078_file_asset_versions.sql` | `059_file_asset_versions.sql` | `2a3d02500ada07ca988c13ac7e6fc5ab7224b38dbb0819a5fe0272db92821bb2` |
| 079 | `079_quota_reservation_leases.sql` | `060_quota_reservation_leases.sql` | `4bd2b649311efe1f50d2c908e197f1e7375aedbca089741d2a773a4ee37eed71` |
| 080 | `080_run_context_snapshots.sql` | `060_run_context_snapshots.sql` | `5461d0b1b3e2cdc4f0b9c5d6b87af72c1cd8a34425d4c99479ee3e018eebd364` |
| 081 | `081_workbench_worker_reliability.sql` | `061_workbench_worker_reliability.sql` | `c6a5a027c890bafdbbb8969e038681e97933a38aff57c26b4d32725f0aec3c50` |
| 082 | `082_structured_output_schemas.sql` | `062_structured_output_schemas.sql` | `dc42bb0577c389b7e7b412431bd3ae08161fe99b94fbae797c4d2850ed81990c` |
| 083 | `083_approval_policy_version.sql` | `063_approval_policy_version.sql` | `86485548830d915181ed0001f8711134f81ffb306f176f4e3dea55e9bfdbd34b` |
| 084 | `084_data_lifecycle.sql` | `064_data_lifecycle.sql` | `be3b9a3620d4c0b579e55665a1d7d73ef13a5584316964bb0ebe384d6f1cce90` |
| 085 | `085_secret_ciphertexts.sql` | `065_secret_ciphertexts.sql` | `ed5bd8734d380358ce1eea5ef6680d687939fb54d0ec52872e8811c80531cdef` |
| 086 | `086_data_lifecycle_audit.sql` | `066_data_lifecycle_audit.sql` | `cb3f692e5675848c1135634732d82a4c3cb866058f8cb808b1348347fe33e201` |
| 087 | `087_knowledge_catalog.sql` | `067_knowledge_catalog.sql` | `75dfb2079b0ba0a53e612ecce199c0ed4ace2fa338d4ba05da47a9bb3a6305df` |
| 088 | `088_knowledge_embedding_versions.sql` | `068_knowledge_embedding_versions.sql` | `39baa666cb0390de9ff11ba298f0fe68dc0f02d4d620e1f841d8048996b989f7` |
| 089 | `089_knowledge_chunk_acl_invalidation.sql` | `069_knowledge_chunk_acl_invalidation.sql` | `7e4b9a3dc72c9b77f0133ee5b8c72595f8db70f2d70f36e36bc1c80c25a69c40` |
| 090 | `090_eval_governance_evidence.sql` | `070_eval_governance_evidence.sql` | `4c53f383d3308382b01e3fc2a310e2290e406cdd217e004fa7a973e8e36316a1` |
| 091 | `091_data_lifecycle_audit.sql` | `071_data_lifecycle_audit.sql` | `f99dfb066698ade81a9d6d1c7c9024ffc2d9fc3b87d0698435f8438b4cd63e97` |
| 092 | `092_hierarchical_quota_policies.sql` | `071_hierarchical_quota_policies.sql` | `951f8f4b42e83bbacad1a5679dce07471f8eaf2ac33848fac45c8ede998f774f` |
| 093 | `093_tenant_locale_preferences.sql` | `074_tenant_locale_preferences.sql` | `dbdf8a4dba82392028ea604d77bb0b5a43994d75ff82c598a0bf408887917d87` |
| 094 | `094_extension_publisher_trust.sql` | `075_extension_publisher_trust.sql` | `45761e67f83d9c0dafd642ac135088b77a04322e52f2949e365583fb81f216af` |
| 095 | `095_alert_operations_reliability.sql` | `076_alert_operations_reliability.sql` | `a67a1eca1ab62ca3391eddd633e3b9c393b1a70c438fa88f1a898d8e91c68206` |
| 096 | `096_webhook_secret_revocations.sql` | `076_webhook_secret_revocations.sql` | `45c903d9efa0141459cbbfbde4d781772ec029b5a079d534106c26a8625e26a6` |
| 097 | `097_outbox_delivery_dead_letter.sql` | `077_outbox_delivery_dead_letter.sql` | `6833645a16c8ad428c013884f5c76f9f4e58611e8442d790adcc6f154664e9fd` |
| 098 | `098_public_api_idempotency.sql` | `077_public_api_idempotency.sql` | `a4d019091ed9305b3f2b2408eb6dc4eb522c8295c4398772b948f721f349ee47` |
| 099 | `099_webhook_secret_revocation_leases.sql` | `077_webhook_secret_revocation_leases.sql` | `e8435ec48b5ec5d0264ec4de0f5191d32d2da7b5d38a7745531abc3176eb07a0` |
| 100 | `100_api_idempotency.sql` | `078_api_idempotency.sql` | `41b37f5b2c4fea6961925438ce279ad08eb28980c9a416e8b2dc8ce5e9132452` |
| 101 | `101_blackboard_event_delivery.sql` | `079_blackboard_event_delivery.sql` | `597ab20423d57b9d4fc6566083f161befa9b22d7d2630439dde15b2ef139a2d7` |
| 102 | `102_knowledge_collections.sql` | `079_knowledge_collections.sql` | `a65f7cef8863dc801b9cd6ccc1ae384ad47bd30aa198b0aad09eb11eeff9caf8` |
| 103 | `103_prompt_audit_events.sql` | `079_prompt_audit_events.sql` | `c5d043ef0b7b71fe7d98d7d0871011d6a1285d8baf311e00b0407ca14033b942` |
| 104 | `104_knowledge_collection_lifecycle.sql` | `080_knowledge_collection_lifecycle.sql` | `178747712cd262fe799585ea2d23cc63f86a2158b1fffdc71766b282771a3d3f` |
| 105 | `105_memory_deletion_jobs.sql` | `081_memory_deletion_jobs.sql` | `4b1e7e5d2a2fd79e020376bc909d552eaca70cf735dddbfbab618b962679a213` |
| 106 | `106_graph_storage.sql` | `082_graph_storage.sql` | `deef38af805a6c3de06e6c86f64fd6348d3f23b00cbaa697b92355563a9b0144` |
| 107 | `107_session_conversation_context.sql` | `082_session_conversation_context.sql` | `15398cff52589d22593145ea44730aff27067f96f863e8753771a7a9364e899c` |
| 108 | `108_prompt_variants.sql` | `083_prompt_variants.sql` | `32dbd4a3a0d7918fca27a50600bf3b61e4c83eeac284935979e9c9383e40ddc2` |
| 109 | `109_prompt_rollouts.sql` | `084_prompt_rollouts.sql` | `b1f166438fa1693d7ecd1695d0367d9599b45dc826dded2ed73713b688f1205b` |
| 110 | `110_evaluation_schedule_leases.sql` | `090_evaluation_schedule_leases.sql` | `a05c4709ebe4b140d3dacff0498abf364966b661601803058626c58e7445efd7` |
| 111 | `111_graph_storage.sql` | `090_graph_storage.sql` | `f8677e362ef2146b89f769bba361a997bb8da076e2689da27743f0b20cc3c3e6` |
| 112 | `112_graph_extraction_candidates.sql` | `091_graph_extraction_candidates.sql` | `965f2499d2adfef682f2d97ced83d2234e1f04db02785c6b7c30e442a74b189b` |
| 113 | `113_graph_extraction_jobs.sql` | `091_graph_extraction_jobs.sql` | `ef7a22890c8d77ebdfe4364ca34b216731fa7f3cd6c7e04cc9644c539807237c` |
| 114 | `114_graph_delete_propagation.sql` | `092_graph_delete_propagation.sql` | `441709a442261aaabacc431746d7052c77acf3fc49e6e62756fff1c32cf4353a` |
| 115 | `115_eval_dataset_tenant_versions.sql` | `093_eval_dataset_tenant_versions.sql` | `f8539de3acd5d1652998a727c0e35d9a750cc78566b49ab26d220bf5e3dcc959` |
| 116 | `116_eval_variant_reports.sql` | `094_eval_variant_reports.sql` | `be9d63a9e61cb50ed94fa84f2afa85af1c10973be82875db232c3addf3016ac4` |
| 117 | `117_eval_variant_runs.sql` | `094_eval_variant_runs.sql` | `48421d6e87628357f925f6d0ca7915af9da60cdb9fce3874913eda636cb9e298` |
| 118 | `118_graph_candidate_file_source.sql` | `095_graph_candidate_file_source.sql` | `f95feaca4fbbe163d02371fc58719df1063d1085cb9aab16ef2940ccd4c9fde1` |
| 119 | `119_graph_governance_persistence.sql` | `095_graph_governance_persistence.sql` | `559a5280e4dbcb5e6e224c2f3f9e196766dd7a0b796b37f0cc3b7f32ff6e7d2c` |
| 120 | `120_prompt_experiment_reports.sql` | `096_prompt_experiment_reports.sql` | `65e1fc3087cb6568d6b087b89fca8d1f4facb9bb412762092c747a896e8cf567` |
| 121 | `121_platform_batch_jobs.sql` | `097_platform_batch_jobs.sql` | `4d7db1682714e938f124ffcf4e3e7cf0f8ae1d1d9bee16732b408ad11ba2c231` |
| 122 | `122_knowledge_embeddings_bge_m3.sql` | `098_knowledge_embeddings_bge_m3.sql` | `3c46fbb1e11ab615e9aea64a06ad696cf1fc04c1f9c6cace77b54d96c933a648` |
| 123 | `123_scheduled_jobs.sql` | `099_scheduled_jobs.sql` | `e872c73a7436747cb5268d313e04a1b207286a4657743821a8bb04836d7e9b22` |
| 124 | `124_dead_letters_subscriptions.sql` | `100_dead_letters_subscriptions.sql` | `d032eac860a0c9f5ce17e01f52ff86c1aef462e58c394cba2dc808febe8f9e1e` |
| 125 | `125_dead_letter_relax_check.sql` | `101_dead_letter_relax_check.sql` | `243858fb5acca81fe2e646e7ce61d8f426254abb17ca5ee15e1abed81c606c31` |
| 126 | `126_nullable_audit_actor.sql` | `102_nullable_audit_actor.sql` | `1324fb2b750ccee15399545c08284a60c1176cd28d1a9d01fd4d1f63ac6524df` |
| 127 | `127_run_context_snapshots_drop_legacy_columns.sql` | `103_run_context_snapshots_drop_legacy_columns.sql` | `f3d49d7767afe81c94b3d993753ae7efdb04a648f8c143ea331dd86e477ca910` |
| 128 | `128_ai_value_management.sql` | `104_ai_value_management.sql` | `90fbcd4999e766aff8ef84462fbdf715dd8a932dcc89621caf79a327ed5113c3` |
| 129 | `129_knowledge_embedding_dimensions_1024.sql` | `104_knowledge_embedding_dimensions_1024.sql` | `1b6b474b0f2a16b8dde117cd7b447279d3eb84199d4bd43bc6e78a4ee68fc20b` |
| 130 | `130_ai_value_metrics.sql` | `105_ai_value_metrics.sql` | `e730f6694e6894464e3ceb213c0649900f75947be98199727bc59ae1964b1882` |
| 131 | `131_ai_value_baseline_volume.sql` | `106_ai_value_baseline_volume.sql` | `5d7dd71a8e75ab6336dcea8fe0ee23b0650d595dc377d1f5c2c9827e5b449096` |
| 132 | `132_knowledge_embedding_dimension_indexes.sql` | `107_knowledge_embedding_dimension_indexes.sql` | `9a43509f64611e08c032e80324969d6100b8101f9c49b00e320e8c12aefaa3b2` |
| 133 | `133_memory_applicability_bounds.sql` | `108_memory_applicability_bounds.sql` | `b29010e9cac4a37396a3bd1228913a75de91c4578e50eb372456853bf9c55d19` |
| 134 | `134_agent_rag_eval_reports.sql` | `109_agent_rag_eval_reports.sql` | `a9a6a3cafe83327fa80489ee3593271e757af4ff3cfc5674460dbc46f5f72274` |
| 135 | `135_run_lease_fencing_tokens.sql` | `110_run_lease_fencing_tokens.sql` | `5c5ff6cc8739ccbca392ac3fb93063f4be0a596ca8c00cde160a91e4faf81c24` |

## 附录 A：迁移台账改名 SQL（已有数据的库执行一次）

在升级前后、`migrate_postgres.sh` 之前执行。两条 UPDATE 用 `renumber:` 前缀做临时命名空间，
避免新旧编号在同一个主键列上互相覆盖：

```sql
BEGIN;
UPDATE platform_schema_migrations
   SET migration_name = 'renumber:' || migration_name;
UPDATE platform_schema_migrations AS m
   SET migration_name = v.new_name
  FROM (VALUES
    ('001_platform_core.sql', '001_platform_core.sql'),
    ('002_event_receipts.sql', '002_event_receipts.sql'),
    ('003_event_retry_and_dlq.sql', '003_event_retry_and_dlq.sql'),
    ('004_tool_audit_run_context.sql', '004_tool_audit_run_context.sql'),
    ('005_identity_tenant_auth.sql', '005_identity_tenant_auth.sql'),
    ('006_knowledge_memory.sql', '006_knowledge_memory.sql'),
    ('007_service_identity_credentials.sql', '007_service_identity_credentials.sql'),
    ('008_knowledge_connector_sync.sql', '008_knowledge_connector_sync.sql'),
    ('009_memory_versions.sql', '009_memory_versions.sql'),
    ('010_gateway_runtime.sql', '010_gateway_runtime.sql'),
    ('011_audit_append_only.sql', '011_audit_append_only.sql'),
    ('011_registry_sessions_assets.sql', '012_registry_sessions_assets.sql'),
    ('012_connector_sync.sql', '013_connector_sync.sql'),
    ('013_tool_effect_idempotency.sql', '014_tool_effect_idempotency.sql'),
    ('014_run_registry_snapshot.sql', '015_run_registry_snapshot.sql'),
    ('015_audit_append_only.sql', '016_audit_append_only.sql'),
    ('016_tenant_quotas_cost.sql', '017_tenant_quotas_cost.sql'),
    ('017_prompt_registry.sql', '018_prompt_registry.sql'),
    ('018_approval_revocation.sql', '019_approval_revocation.sql'),
    ('019_eval_datasets.sql', '020_eval_datasets.sql'),
    ('020_alert_events.sql', '021_alert_events.sql'),
    ('021_alert_delivery_outbox.sql', '022_alert_delivery_outbox.sql'),
    ('021_secret_versions.sql', '023_secret_versions.sql'),
    ('022_data_migration_batches.sql', '024_data_migration_batches.sql'),
    ('023_webhooks.sql', '025_webhooks.sql'),
    ('024_registry_runtime_governance.sql', '026_registry_runtime_governance.sql'),
    ('025_asset_connector_workers.sql', '027_asset_connector_workers.sql'),
    ('025_workbench_task_execution.sql', '028_workbench_task_execution.sql'),
    ('026_platform_connector_catalog.sql', '029_platform_connector_catalog.sql'),
    ('027_file_processing_jobs.sql', '030_file_processing_jobs.sql'),
    ('028_task_center_interventions.sql', '031_task_center_interventions.sql'),
    ('029_connector_cleanup_jobs.sql', '032_connector_cleanup_jobs.sql'),
    ('030_quota_reserve_null_safety.sql', '033_quota_reserve_null_safety.sql'),
    ('031_workbench_task_execution.sql', '034_workbench_task_execution.sql'),
    ('032_knowledge_acl_enforcement.sql', '035_knowledge_acl_enforcement.sql'),
    ('033_quota_split_token_budgets.sql', '036_quota_split_token_budgets.sql'),
    ('034_eval_human_scores.sql', '037_eval_human_scores.sql'),
    ('035_secret_revocation_recovery.sql', '038_secret_revocation_recovery.sql'),
    ('036_quota_split_token_budgets.sql', '039_quota_split_token_budgets.sql'),
    ('037_alert_delivery_outbox.sql', '040_alert_delivery_outbox.sql'),
    ('037_queue_worker_concurrency_quotas.sql', '041_queue_worker_concurrency_quotas.sql'),
    ('038_queue_worker_concurrency_quotas.sql', '042_queue_worker_concurrency_quotas.sql'),
    ('038_queue_worker_quota_scopes.sql', '043_queue_worker_quota_scopes.sql'),
    ('038_tool_effect_reconciliation.sql', '044_tool_effect_reconciliation.sql'),
    ('039_quota_reservation_leases.sql', '045_quota_reservation_leases.sql'),
    ('040_subject_deletion_ledger.sql', '046_subject_deletion_ledger.sql'),
    ('040_tool_effect_reconciliation.sql', '047_tool_effect_reconciliation.sql'),
    ('041_queue_worker_concurrency_quotas.sql', '048_queue_worker_concurrency_quotas.sql'),
    ('041_subject_deletion_ledger.sql', '049_subject_deletion_ledger.sql'),
    ('041_tool_effect_reconciliation.sql', '050_tool_effect_reconciliation.sql'),
    ('042_quota_reservation_leases.sql', '051_quota_reservation_leases.sql'),
    ('042_root_run_quota_attribution.sql', '052_root_run_quota_attribution.sql'),
    ('043_quota_reservation_groups.sql', '053_quota_reservation_groups.sql'),
    ('044_file_asset_versions.sql', '054_file_asset_versions.sql'),
    ('044_model_pricing_catalog.sql', '055_model_pricing_catalog.sql'),
    ('044_quota_context_window_budget.sql', '056_quota_context_window_budget.sql'),
    ('044_workbench_task_priority.sql', '057_workbench_task_priority.sql'),
    ('045_file_processing_observability.sql', '058_file_processing_observability.sql'),
    ('045_workbench_task_priority.sql', '059_workbench_task_priority.sql'),
    ('046_connector_sync_jobs.sql', '060_connector_sync_jobs.sql'),
    ('046_workbench_task_retry.sql', '061_workbench_task_retry.sql'),
    ('047_run_human_approval.sql', '062_run_human_approval.sql'),
    ('048_resource_project_scope.sql', '063_resource_project_scope.sql'),
    ('048_run_context_snapshots.sql', '064_run_context_snapshots.sql'),
    ('049_data_migration_staging.sql', '065_data_migration_staging.sql'),
    ('049_run_model_call_budget_ledger.sql', '066_run_model_call_budget_ledger.sql'),
    ('050_quota_reservation_groups.sql', '067_quota_reservation_groups.sql'),
    ('050_run_budget_lineage.sql', '068_run_budget_lineage.sql'),
    ('051_model_pricing_catalog.sql', '069_model_pricing_catalog.sql'),
    ('052_quota_context_window_budget.sql', '070_quota_context_window_budget.sql'),
    ('053_file_processing_observability.sql', '071_file_processing_observability.sql'),
    ('054_workbench_task_priority.sql', '072_workbench_task_priority.sql'),
    ('055_connector_sync_jobs.sql', '073_connector_sync_jobs.sql'),
    ('056_workbench_task_retry.sql', '074_workbench_task_retry.sql'),
    ('057_resource_project_scope.sql', '075_resource_project_scope.sql'),
    ('058_platform_credentials.sql', '076_platform_credentials.sql'),
    ('058_run_context_snapshots.sql', '077_run_context_snapshots.sql'),
    ('059_file_asset_versions.sql', '078_file_asset_versions.sql'),
    ('060_quota_reservation_leases.sql', '079_quota_reservation_leases.sql'),
    ('060_run_context_snapshots.sql', '080_run_context_snapshots.sql'),
    ('061_workbench_worker_reliability.sql', '081_workbench_worker_reliability.sql'),
    ('062_structured_output_schemas.sql', '082_structured_output_schemas.sql'),
    ('063_approval_policy_version.sql', '083_approval_policy_version.sql'),
    ('064_data_lifecycle.sql', '084_data_lifecycle.sql'),
    ('065_secret_ciphertexts.sql', '085_secret_ciphertexts.sql'),
    ('066_data_lifecycle_audit.sql', '086_data_lifecycle_audit.sql'),
    ('067_knowledge_catalog.sql', '087_knowledge_catalog.sql'),
    ('068_knowledge_embedding_versions.sql', '088_knowledge_embedding_versions.sql'),
    ('069_knowledge_chunk_acl_invalidation.sql', '089_knowledge_chunk_acl_invalidation.sql'),
    ('070_eval_governance_evidence.sql', '090_eval_governance_evidence.sql'),
    ('071_data_lifecycle_audit.sql', '091_data_lifecycle_audit.sql'),
    ('071_hierarchical_quota_policies.sql', '092_hierarchical_quota_policies.sql'),
    ('074_tenant_locale_preferences.sql', '093_tenant_locale_preferences.sql'),
    ('075_extension_publisher_trust.sql', '094_extension_publisher_trust.sql'),
    ('076_alert_operations_reliability.sql', '095_alert_operations_reliability.sql'),
    ('076_webhook_secret_revocations.sql', '096_webhook_secret_revocations.sql'),
    ('077_outbox_delivery_dead_letter.sql', '097_outbox_delivery_dead_letter.sql'),
    ('077_public_api_idempotency.sql', '098_public_api_idempotency.sql'),
    ('077_webhook_secret_revocation_leases.sql', '099_webhook_secret_revocation_leases.sql'),
    ('078_api_idempotency.sql', '100_api_idempotency.sql'),
    ('079_blackboard_event_delivery.sql', '101_blackboard_event_delivery.sql'),
    ('079_knowledge_collections.sql', '102_knowledge_collections.sql'),
    ('079_prompt_audit_events.sql', '103_prompt_audit_events.sql'),
    ('080_knowledge_collection_lifecycle.sql', '104_knowledge_collection_lifecycle.sql'),
    ('081_memory_deletion_jobs.sql', '105_memory_deletion_jobs.sql'),
    ('082_graph_storage.sql', '106_graph_storage.sql'),
    ('082_session_conversation_context.sql', '107_session_conversation_context.sql'),
    ('083_prompt_variants.sql', '108_prompt_variants.sql'),
    ('084_prompt_rollouts.sql', '109_prompt_rollouts.sql'),
    ('090_evaluation_schedule_leases.sql', '110_evaluation_schedule_leases.sql'),
    ('090_graph_storage.sql', '111_graph_storage.sql'),
    ('091_graph_extraction_candidates.sql', '112_graph_extraction_candidates.sql'),
    ('091_graph_extraction_jobs.sql', '113_graph_extraction_jobs.sql'),
    ('092_graph_delete_propagation.sql', '114_graph_delete_propagation.sql'),
    ('093_eval_dataset_tenant_versions.sql', '115_eval_dataset_tenant_versions.sql'),
    ('094_eval_variant_reports.sql', '116_eval_variant_reports.sql'),
    ('094_eval_variant_runs.sql', '117_eval_variant_runs.sql'),
    ('095_graph_candidate_file_source.sql', '118_graph_candidate_file_source.sql'),
    ('095_graph_governance_persistence.sql', '119_graph_governance_persistence.sql'),
    ('096_prompt_experiment_reports.sql', '120_prompt_experiment_reports.sql'),
    ('097_platform_batch_jobs.sql', '121_platform_batch_jobs.sql'),
    ('098_knowledge_embeddings_bge_m3.sql', '122_knowledge_embeddings_bge_m3.sql'),
    ('099_scheduled_jobs.sql', '123_scheduled_jobs.sql'),
    ('100_dead_letters_subscriptions.sql', '124_dead_letters_subscriptions.sql'),
    ('101_dead_letter_relax_check.sql', '125_dead_letter_relax_check.sql'),
    ('102_nullable_audit_actor.sql', '126_nullable_audit_actor.sql'),
    ('103_run_context_snapshots_drop_legacy_columns.sql', '127_run_context_snapshots_drop_legacy_columns.sql'),
    ('104_ai_value_management.sql', '128_ai_value_management.sql'),
    ('104_knowledge_embedding_dimensions_1024.sql', '129_knowledge_embedding_dimensions_1024.sql'),
    ('105_ai_value_metrics.sql', '130_ai_value_metrics.sql'),
    ('106_ai_value_baseline_volume.sql', '131_ai_value_baseline_volume.sql'),
    ('107_knowledge_embedding_dimension_indexes.sql', '132_knowledge_embedding_dimension_indexes.sql'),
    ('108_memory_applicability_bounds.sql', '133_memory_applicability_bounds.sql'),
    ('109_agent_rag_eval_reports.sql', '134_agent_rag_eval_reports.sql'),
    ('110_run_lease_fencing_tokens.sql', '135_run_lease_fencing_tokens.sql')

  ) AS v(old_name, new_name)
 WHERE m.migration_name = 'renumber:' || v.old_name;
-- 台账里只要还剩没被映射到的历史文件名，就整体回滚，避免半改状态
DO $$
DECLARE leftover int;
BEGIN
  SELECT count(*) INTO leftover
    FROM platform_schema_migrations WHERE migration_name LIKE 'renumber:%';
  IF leftover > 0 THEN
    RAISE EXCEPTION 'platform_schema_migrations 有 % 行未映射，事务已回滚，请先人工核对这些行', leftover;
  END IF;
END $$;
COMMIT;
```

执行后 `platform_schema_migrations` 里的名字应与本目录文件名逐一对应，行数不变，`checksum` 无需改动
（文件内容没变）。若 `DO` 块报错，事务整体回滚，先 `SELECT migration_name FROM platform_schema_migrations
WHERE migration_name LIKE 'renumber:%';` 查出没覆盖到的历史文件名，再补进 `VALUES` 列表重跑。
