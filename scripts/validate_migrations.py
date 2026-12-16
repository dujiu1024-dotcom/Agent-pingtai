#!/usr/bin/env python3
"""Read-only migration filename and SHA-256 sidecar validator.

Each SQL migration must have a sibling checksum file named
"<migration>.sha256" containing a 64-character SHA-256 hex digest. The
validator never connects to a database and never writes to the migration tree.

Duplicate migration numbers are historical debt. When ``--duplicate-baseline``
points at a frozen inventory, duplicates recorded there are tolerated while any
new duplicate number, any added file inside a known group, and any baseline entry
that is now stale all fail the check. The baseline is therefore monotonically
shrinking: it can be reduced, never extended.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

MIGRATION_NAME = re.compile(r"^(?P<number>\d{3})_[A-Za-z0-9_]+\.sql$")
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
BASELINE_VERSION = 1


def load_duplicate_baseline(path: Path) -> dict[str, set[str]]:
    """Load and validate the frozen duplicate-number inventory."""
    if path.is_symlink():
        raise ValueError(f"duplicate baseline must not be a symlink: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != BASELINE_VERSION:
        raise ValueError(f"duplicate baseline must be an object with version {BASELINE_VERSION}")
    duplicates = data.get("duplicates")
    if not isinstance(duplicates, dict):
        raise ValueError("duplicate baseline must contain a 'duplicates' object")
    baseline: dict[str, set[str]] = {}
    for number, names in duplicates.items():
        if not re.fullmatch(r"\d{3}", str(number)):
            raise ValueError(f"duplicate baseline has an invalid migration number: {number!r}")
        if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
            raise ValueError(f"duplicate baseline entry {number} must be a non-empty string list")
        baseline[str(number)] = set(names)
    return baseline


def validate_migrations(
    directory: Path, duplicate_baseline: dict[str, set[str]] | None = None
) -> dict[str, Any]:
    """Return a deterministic report without modifying files or accessing a DB."""
    if directory.is_symlink():
        raise ValueError(f"migration directory must not be a symlink: {directory}")
    if not directory.exists() or not directory.is_dir():
        raise ValueError(f"migration directory does not exist: {directory}")

    files = sorted(directory.glob("*.sql"), key=lambda path: path.name)
    numbered: dict[int, list[str]] = defaultdict(list)
    issues: list[dict[str, str]] = []
    checksums: list[dict[str, str]] = []

    if not files:
        issues.append({"code": "no_migrations", "path": str(directory)})

    for migration in files:
        match = MIGRATION_NAME.fullmatch(migration.name)
        if match is None:
            issues.append({"code": "invalid_filename", "path": migration.name})
            continue
        number = int(match.group("number"))
        numbered[number].append(migration.name)

        if migration.is_symlink() or not migration.is_file():
            issues.append({"code": "invalid_migration_file", "path": migration.name})
            continue

        checksum_path = migration.with_name(f"{migration.name}.sha256")
        if checksum_path.is_symlink() or not checksum_path.is_file():
            issues.append({"code": "missing_checksum", "path": checksum_path.name})
            continue

        try:
            checksum_text = checksum_path.read_text(encoding="ascii").strip()
            expected = checksum_text.split()[0] if checksum_text else ""
            if not SHA256.fullmatch(expected):
                issues.append({"code": "invalid_checksum", "path": checksum_path.name})
                continue
            actual = hashlib.sha256(migration.read_bytes()).hexdigest()
        except (OSError, UnicodeError, IndexError) as exc:
            issues.append(
                {"code": "checksum_read_error", "path": checksum_path.name, "detail": str(exc)}
            )
            continue

        if expected.lower() != actual:
            issues.append({"code": "checksum_mismatch", "path": migration.name})
            continue
        checksums.append({"path": migration.name, "sha256": actual})

    duplicate_groups = {
        f"{number:03d}": names for number, names in numbered.items() if len(names) > 1
    }
    accepted_duplicates: dict[str, list[str]] = {}
    if duplicate_baseline is None:
        for number, names in sorted(duplicate_groups.items()):
            issues.append(
                {"code": "duplicate_number", "number": number, "paths": ", ".join(names)}
            )
    else:
        rejected: set[str] = set()
        for number, names in sorted(duplicate_groups.items()):
            frozen = duplicate_baseline.get(number)
            if frozen is None:
                rejected.add(number)
                issues.append(
                    {
                        "code": "duplicate_number_new",
                        "number": number,
                        "paths": ", ".join(names),
                        "detail": "duplicate number is not in the frozen baseline",
                    }
                )
                continue
            added = sorted(set(names) - frozen)
            if added:
                rejected.add(number)
                issues.append(
                    {
                        "code": "duplicate_number_grew",
                        "number": number,
                        "paths": ", ".join(names),
                        "detail": "baseline may only shrink; added: " + ", ".join(added),
                    }
                )
                continue
            accepted_duplicates[number] = names
        for number, frozen in sorted(duplicate_baseline.items()):
            if number in rejected:
                continue
            current = set(duplicate_groups.get(number, []))
            if not current:
                issues.append(
                    {
                        "code": "duplicate_baseline_stale",
                        "number": number,
                        "paths": ", ".join(sorted(frozen)),
                        "detail": "no longer duplicated; shrink the baseline",
                    }
                )
            elif current != frozen:
                issues.append(
                    {
                        "code": "duplicate_baseline_stale",
                        "number": number,
                        "paths": ", ".join(sorted(current)),
                        "detail": "baseline lists files that are gone; shrink the baseline",
                    }
                )

    issues.sort(key=lambda issue: (issue["code"], issue.get("path", ""), issue.get("number", "")))
    report: dict[str, Any] = {
        "valid": not issues,
        "migration_count": len(files),
        "verified_checksum_count": len(checksums),
        "duplicate_group_count": len(duplicate_groups),
        "checksums": checksums,
        "issues": issues,
    }
    if duplicate_baseline is not None:
        report["accepted_duplicate_groups"] = sorted(accepted_duplicates)
        report["accepted_duplicate_group_count"] = len(accepted_duplicates)
        report["duplicate_baseline_group_count"] = len(duplicate_baseline)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path("agent_platform/storage/postgres"),
        help="directory containing SQL migrations",
    )
    parser.add_argument(
        "--duplicate-baseline",
        type=Path,
        default=None,
        help="frozen duplicate-number inventory (migration_duplicates.baseline.json)",
    )
    args = parser.parse_args(argv)
    try:
        baseline = (
            load_duplicate_baseline(args.duplicate_baseline)
            if args.duplicate_baseline is not None
            else None
        )
        report = validate_migrations(args.directory, baseline)
    except (OSError, ValueError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
