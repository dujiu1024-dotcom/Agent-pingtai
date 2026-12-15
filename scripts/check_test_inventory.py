#!/usr/bin/env python3
"""门禁：每个 tests/test_*.py 必须被 pytest 收集到用例，且总量不低于基线。

CI 中在正式跑测试前执行。目的：
- 阻止新增「既没被执行、也没有标记」的测试文件（裸 def 之外，导入失败/空文件也会在这里暴露）；
- 阻止用删除用例的方式悄悄降低覆盖规模；
- 收集失败（ImportError 等）直接失败，不再由 --ignore 掩盖。

基线 2700 留出小幅用例增删余量，2026-12-15 清理后全量实测为 2711。
若确需下调，必须在本文件与评审记录中同时说明原因。
"""
from __future__ import annotations

import collections
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_COLLECTED = 2700
NODE_ID = re.compile(r"^(tests/test_[^:]+\.py)::")


def main() -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode not in (0, 5):
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        print(f"FAIL: pytest collection exited with {proc.returncode}")
        return 1

    per_file: collections.Counter[str] = collections.Counter()
    for line in proc.stdout.splitlines():
        match = NODE_ID.match(line.strip())
        if match:
            per_file[match.group(1)] += 1

    test_files = sorted(
        str(path.relative_to(ROOT)) for path in (ROOT / "tests").glob("test_*.py")
    )
    uncollected = [name for name in test_files if per_file[name] == 0]
    total = sum(per_file.values())

    print(f"collected={total} files={len(test_files)} baseline={MIN_COLLECTED}")
    if uncollected:
        print("FAIL: 以下测试文件未被 pytest 收集到任何用例（需删除、修复或登记接手方）：")
        for name in uncollected:
            print(f"  - {name}")
        return 1
    if total < MIN_COLLECTED:
        print(f"FAIL: 收集数 {total} 低于基线 {MIN_COLLECTED}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
