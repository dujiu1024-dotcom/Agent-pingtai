"""Tests for scripts/secret_scan.py: rule coverage, placeholders, allowlist."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_scanner():
    spec = importlib.util.spec_from_file_location(
        "secret_scan_under_test", ROOT / "scripts" / "secret_scan.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


class SelfTestTests(unittest.TestCase):
    def test_self_test_passes(self) -> None:
        self.assertEqual(scanner.run_self_test(), 0)

    def test_every_rule_has_a_self_test_fixture(self) -> None:
        covered = {rule for _path, (rule, _content) in scanner.SELF_TEST_FIXTURES.items()}
        self.assertEqual(covered, {rule.code for rule in scanner.RULES})

    def test_rule_count_is_eleven(self) -> None:
        self.assertEqual(len(scanner.RULES), 11)


class ScanTests(unittest.TestCase):
    def test_detects_planted_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "conf").mkdir()
            (root / "conf" / "app.json").write_text(
                '{"base_token": "%s%s"}\n' % ("Vp5TbmRndalIpfs", "ctctcKx3yn8b"), encoding="utf-8"
            )
            report = scanner.scan([root], root, [])
        self.assertEqual(report["finding_count"], 1)
        self.assertEqual(report["findings"][0]["rule"], "feishu_base_token")

    def test_placeholder_and_env_reference_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.env").write_text(
                "OPENAI_API_KEY=REPLACE_WITH_RANDOM_KEY\n"
                "FEISHU_APP_SECRET=__FEISHU_APP_SECRET__\n"
                'token = os.environ.get("PLATFORM_TOKEN")\n'
                "url = postgresql://u:${DB_PASSWORD}@localhost:5432/db\n",
                encoding="utf-8",
            )
            report = scanner.scan([root], root, [])
        self.assertEqual(report["finding_count"], 0)

    def test_masked_value_hides_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "k.py").write_text('API = "%s%s"\n' % ("sk-AbCdEfGhIjKlMnOp", "QrStUvWx"), encoding="utf-8")
            report = scanner.scan([root], root, [])
        masked = str(report["findings"][0]["masked"])
        self.assertNotIn("QrStUvWx", masked)
        self.assertTrue(masked.startswith("sk-A"))

    def test_allowlist_suppresses_named_finding_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fixture.py").write_text('API = "%s%s"\n' % ("sk-AbCdEfGhIjKlMnOp", "QrStUvWx"), encoding="utf-8")
            (root / "other.py").write_text('B = "%s%s"\n' % ("sk-ZyXwVuTsRqPoNmLk", "JiHgFeDc"), encoding="utf-8")
            allow = root / "allow.txt"
            allow.write_text("fixture.py|openai_style_key|test fixture\n", encoding="utf-8")
            report = scanner.scan([root], root, scanner.load_allowlist(allow))
        paths = [str(item["path"]) for item in report["findings"]]
        self.assertEqual(paths, ["other.py"])

    def test_allowlist_rejects_malformed_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            allow = Path(tmp) / "allow.txt"
            allow.write_text("just-one-field\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                scanner.load_allowlist(allow)

    def test_repository_scan_is_clean(self) -> None:
        allowlist = scanner.load_allowlist(ROOT / "scripts" / "secret_scan_allowlist.txt")
        paths = tuple(Path(name) for name in scanner.DEFAULT_PATHS)
        report = scanner.scan(paths, ROOT, allowlist)
        self.assertEqual(report["findings"], [])
        self.assertGreater(report["scanned_files"], 100)


if __name__ == "__main__":
    unittest.main()
