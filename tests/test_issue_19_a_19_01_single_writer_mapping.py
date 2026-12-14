from __future__ import annotations

import unittest

from agent_platform.data_governance.cutover import CutoverPhase, plan_write


class Issue19A1901SingleWriterMappingTests(unittest.TestCase):
    """单写者路由：任一切换阶段只能有一个权威写入系统。

    原用例还覆盖 legacy_inventory（迁移资产清单与业务映射校验），
    该模块已随数据治理重构删除，相关断言一并移除。
    """

    def test_every_cutover_phase_has_exactly_one_authoritative_writer(self):
        for phase in CutoverPhase:
            with self.subTest(phase=phase):
                plan = plan_write(phase=phase)
                self.assertEqual(plan.write_systems, (plan.authoritative_system,))
                self.assertEqual(len(set(plan.write_systems)), 1)
                self.assertTrue(set(plan.write_systems).isdisjoint(plan.replication_targets))

    def test_dual_run_has_one_writer_and_one_replication_sink(self):
        legacy_primary = plan_write(phase=CutoverPhase.DUAL_WRITE)
        self.assertEqual(legacy_primary.authoritative_system, "legacy")
        self.assertEqual(legacy_primary.write_systems, ("legacy",))
        self.assertEqual(legacy_primary.replication_targets, ("target",))

        target_primary = plan_write(phase=CutoverPhase.TARGET_PRIMARY)
        self.assertEqual(target_primary.authoritative_system, "target")
        self.assertEqual(target_primary.write_systems, ("target",))
        self.assertEqual(target_primary.replication_targets, ("legacy",))


if __name__ == "__main__":
    unittest.main()
