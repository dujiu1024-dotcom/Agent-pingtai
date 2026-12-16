#!/usr/bin/env python3
"""Repository secret scanner for CI and local use.

Scans text files under the requested paths (default: the directories required by
the B1-08 gate) for credential-shaped strings and fails when anything is found.
Findings never print the full secret: only a masked prefix and the value length.

Run `python3 scripts/secret_scan.py --self-test` to prove the rules still fire on
known sample secrets and stay quiet on placeholders.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

DEFAULT_PATHS = (
    "docs",
    "agency",
    "deploy",
    "2026-11-12",
    "2026-11-13",
    "scripts",
    "tests",
    ".github",
)
SKIP_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}
SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".whl"}
PLACEHOLDER_MARKERS = (
    "replace_",
    "replace-",
    "changeme",
    "change_me",
    "your_",
    "your-",
    "example",
    "placeholder",
    "redacted",
    "dummy",
    "sample-secret",
    "fake",
    "xxxx",
    "todo",
    "secret_here",
)


@dataclass(frozen=True)
class Rule:
    code: str
    description: str
    pattern: re.Pattern[str]
    value_group: int = 0


RULES: tuple[Rule, ...] = (
    Rule(
        "private_key_block",
        "PEM private key block",
        re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    ),
    Rule(
        "openai_style_key",
        "OpenAI/SenseNova style sk- API key",
        re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    ),
    Rule(
        "aws_access_key_id",
        "AWS access key id",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    Rule(
        "github_token",
        "GitHub personal access token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"),
    ),
    Rule(
        "slack_token",
        "Slack bot/user token",
        re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ),
    Rule(
        "google_api_key",
        "Google API key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    ),
    Rule(
        "jwt_token",
        "Bare JSON Web Token",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ),
    Rule(
        "url_basic_auth",
        "credentials embedded in a URL",
        re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:(?P<value>[^\s@/]{8,})@"),
        1,
    ),
    Rule(
        "feishu_app_secret",
        "Feishu/Lark app secret",
        re.compile(r"(?i)feishu[_a-z]*secret[\"'\s:=]+(?P<value>[A-Za-z0-9]{24,})"),
        1,
    ),
    Rule(
        "feishu_base_token",
        "Feishu Base app token in config",
        re.compile(r"(?i)\"base_token\"\s*:\s*\"(?P<value>[A-Za-z0-9]{16,})\""),
        1,
    ),
    Rule(
        "assigned_credential",
        "credential-like value assigned in config/code",
        re.compile(
            r"(?i)\b(?:api[_-]?key|app[_-]?secret|access[_-]?key|secret|token|password|passwd)"
            r"\b\s*[:=]\s*[\"'](?P<value>[A-Za-z0-9_\-+/=.]{20,})[\"']"
        ),
        1,
    ),
)


def _is_placeholder(value: str) -> bool:
    candidate = value.strip().strip("\"'")
    if not candidate:
        return True
    lowered = candidate.lower()
    if candidate.startswith("$") or "__" in candidate or candidate.startswith("<"):
        return True
    if candidate.startswith("${") or candidate.startswith("os.environ"):
        return True
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return True
    if candidate.isdigit():
        return True
    if len(set(candidate)) <= 4:
        return True
    return False


def _mask(value: str) -> str:
    cleaned = value.strip().strip("\"'")
    head = cleaned[:4]
    return f"{head}…({len(cleaned)} chars)"


def load_allowlist(path: Path | None) -> list[tuple[str, str, str]]:
    """Return (path_glob, rule_code_or_*, reason) triples."""
    if path is None or not path.is_file():
        return []
    entries: list[tuple[str, str, str]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not all(parts):
            raise ValueError(f"{path}:{lineno}: expected '<path_glob>|<rule>|<reason>'")
        entries.append((parts[0], parts[1], parts[2]))
    return entries


def _allowed(relative: str, rule: str, allowlist: Sequence[tuple[str, str, str]]) -> bool:
    for path_glob, rule_code, _reason in allowlist:
        if rule_code not in {"*", rule}:
            continue
        if fnmatch.fnmatch(relative, path_glob) or fnmatch.fnmatch(relative, f"*/{path_glob}"):
            return True
    return False


def iter_files(paths: Iterable[Path], root: Path) -> Iterable[Path]:
    for entry in paths:
        target = entry if entry.is_absolute() else root / entry
        if not target.exists():
            continue
        if target.is_file():
            yield target
            continue
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = sorted(name for name in dirnames if name not in SKIP_DIRS)
            for filename in sorted(filenames):
                yield Path(dirpath) / filename


def scan(paths: Sequence[Path], root: Path, allowlist: Sequence[tuple[str, str, str]]) -> dict:
    findings: list[dict[str, object]] = []
    scanned = 0
    for file_path in iter_files(paths, root):
        if file_path.suffix.lower() in SKIP_SUFFIXES or file_path.is_symlink():
            continue
        try:
            raw = file_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        scanned += 1
        try:
            relative = str(file_path.resolve().relative_to(root.resolve()))
        except ValueError:
            relative = str(file_path)
        for lineno, line in enumerate(text.splitlines(), start=1):
            if len(line) > 4000:
                continue
            for rule in RULES:
                for match in rule.pattern.finditer(line):
                    value = match.group(rule.value_group) if rule.value_group else match.group(0)
                    if _is_placeholder(value):
                        continue
                    if _allowed(relative, rule.code, allowlist):
                        continue
                    findings.append(
                        {
                            "path": relative,
                            "line": lineno,
                            "rule": rule.code,
                            "description": rule.description,
                            "masked": _mask(value),
                        }
                    )
    findings.sort(key=lambda item: (str(item["path"]), int(item["line"]), str(item["rule"])))
    return {"scanned_files": scanned, "finding_count": len(findings), "findings": findings}


SELF_TEST_FIXTURES: dict[str, tuple[str, str]] = {
    "sample/id_rsa": ("private_key_block", "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n"),
    "sample/model_client.py": ("openai_style_key", 'API = "sk-AbCdEfGhIjKlMnOpQrStUvWx"\n'),
    "sample/infra.tf": ("aws_access_key_id", 'key = "AKIAQ7Z3XK9LMPQ2RT4V"\n'),
    "sample/gh.sh": ("github_token", "export GH=ghp_0123456789abcdefghijklmnopqrstuvwxyz\n"),
    "sample/slack.py": ("slack_token", 'BOT = "xoxb-1234567890-abcdefghij"\n'),
    "sample/maps.py": ("google_api_key", 'G = "AIzaSyA1234567890abcdefghijklmnopqrstuv"\n'),
    "sample/auth.ts": (
        "jwt_token",
        "const t = 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.c2lnbmF0dXJlLXNlY3JldA';\n",
    ),
    "sample/.env": ("url_basic_auth", "REDIS_URL=redis://cacheuser:sup3rSecretPw@cache.internal:6379/0\n"),
    "sample/listener.conf": (
        "feishu_app_secret",
        "FEISHU_APP_SECRET=saek3bh0OpexYDAU0nn28ge04InYcQ1j\n",
    ),
    "sample/base.json": (
        "feishu_base_token",
        '{"base_token": "Vp5TbmRndalIpfsctctcKx3yn8b"}\n',
    ),
    "sample/settings.yaml": (
        "assigned_credential",
        'api_key: "9f8e7d6c5b4a39281706f5e4d3c2b1a0"\n',
    ),
}

SELF_TEST_CLEAN: dict[str, str] = {
    "clean/.env.example": (
        "POSTGRES_PASSWORD=REPLACE_WITH_RANDOM_POSTGRES_PASSWORD\n"
        "OPENAI_API_KEY=\n"
        "URL=redis://:${REDIS_PASSWORD}@127.0.0.1:6379/0\n"
    ),
    "clean/config.json": '{"base_token": "", "apps": {"prod": {"app_id": "cli_aaa"}}}\n',
    "clean/service.plist": "<string>__FEISHU_APP_SECRET__</string>\n",
    "clean/code.py": 'token = os.environ.get("PLATFORM_TOKEN")\nsecret = "changeme"\n',
}


def run_self_test() -> int:
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        expected: dict[tuple[str, str], int] = {}
        for relative, (rule_code, content) in SELF_TEST_FIXTURES.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            expected[(relative, rule_code)] = 1
        for relative, content in SELF_TEST_CLEAN.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        report = scan([root], root, [])
        actual: dict[tuple[str, str], int] = {}
        for finding in report["findings"]:
            key = (str(finding["path"]), str(finding["rule"]))
            actual[key] = actual.get(key, 0) + 1
        for key, count in expected.items():
            if actual.get(key, 0) != count:
                failures.append(f"missed or miscounted: {key[0]} -> {key[1]}")
        for finding in report["findings"]:
            if str(finding["path"]).startswith("clean/"):
                failures.append(f"false positive: {finding['path']} -> {finding['rule']}")
        for (path, rule), count in actual.items():
            if (path, rule) not in expected and not path.startswith("clean/"):
                failures.append(f"unexpected extra finding: {path} -> {rule} x{count}")
        covered = {rule for _path, rule in expected}
        missing_rules = {rule.code for rule in RULES} - covered
        if missing_rules:
            failures.append("rules without fixtures: " + ", ".join(sorted(missing_rules)))
    if failures:
        for failure in failures:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1
    print(
        "SELF-TEST OK: %d positive fixtures across %d rules, %d clean fixtures"
        % (len(SELF_TEST_FIXTURES), len(RULES), len(SELF_TEST_CLEAN))
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."), help="repository root")
    parser.add_argument(
        "--path",
        action="append",
        type=Path,
        dest="paths",
        help="file or directory to scan (repeatable, defaults to the B1-08 gate set)",
    )
    parser.add_argument("--allowlist", type=Path, default=None, help="allowlist file")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument("--self-test", action="store_true", help="run fixture self-test and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        try:
            return run_self_test()
        except OSError as exc:
            print(f"self-test error: {exc}", file=sys.stderr)
            return 2

    paths = tuple(args.paths) if args.paths else tuple(Path(name) for name in DEFAULT_PATHS)
    allowlist_path = args.allowlist
    if allowlist_path is None:
        # 默认带上仓库内的受审例外清单，使裸跑 `python3 scripts/secret_scan.py`
        # 与 CI（显式传 --allowlist）得到同一结论；需要看原始命中时传 --allowlist /dev/null。
        candidate = args.root / "scripts" / "secret_scan_allowlist.txt"
        allowlist_path = candidate if candidate.is_file() else None
    try:
        allowlist = load_allowlist(allowlist_path)
    except (OSError, ValueError) as exc:
        print(f"allowlist error: {exc}", file=sys.stderr)
        return 2
    report = scan(paths, args.root, allowlist)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for finding in report["findings"]:
            print(
                f"{finding['path']}:{finding['line']}: {finding['rule']} "
                f"({finding['description']}) -> {finding['masked']}"
            )
        print(
            "secret scan: %d finding(s) in %d file(s)"
            % (report["finding_count"], report["scanned_files"])
        )
    return 1 if report["finding_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
