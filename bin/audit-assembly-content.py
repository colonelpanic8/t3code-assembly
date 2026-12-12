#!/usr/bin/env python3
"""Check that the locked topics and standalone patches survived assembly.

Compare each branch with its own merge base. Later rewrites of substantive
additions must match the reviewed (path, line) sets in audit-exceptions.toml.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def significant(line):
    return len(line) > 12 and not line.startswith(
        ("//", "/*", "*", "import ", "}", ")", "],")
    )


def audit(repo, assembly):
    def git(*args, **kwargs):
        return subprocess.check_output(
            ["git", "-C", repo, "--literal-pathspecs", *args], **kwargs
        ).decode("utf-8", "surrogateescape")

    @cache
    def content(path):
        return git("show", f"{assembly}:{path}")

    manifest = tomllib.loads((ROOT / "manifest.toml").read_text())
    lock = json.loads((ROOT / "manifest.lock.json").read_text())
    pins = lock["pins"]["entries"]
    exceptions = tomllib.loads((ROOT / "audit-exceptions.toml").read_text())
    remaining = {item["entry"]: item for item in exceptions.get("exception", [])}
    base = git("rev-parse", "--verify", lock["pins"]["base"] + "^{commit}").strip()
    assembly = git("rev-parse", "--verify", assembly + "^{commit}").strip()
    paths = set(git("ls-tree", "-rz", "--name-only", assembly).split("\0"))
    problems = []
    explained = []

    print(f"{'entry':<34} {'files':>5} {'addlines':>8} {'MISSING':>8}")
    for entry in manifest["entry"]:
        if "patch" in entry:
            patch = ROOT / entry["patch"]
            if git("hash-object", patch).strip() != pins.get(patch.stem):
                problems.append(f"{patch}: missing or stale patch pin")
                continue
            # Check the requested commit without reading or changing the checkout's index.
            with tempfile.TemporaryDirectory() as tmp:
                env = dict(os.environ, GIT_INDEX_FILE=f"{tmp}/index")
                git("read-tree", assembly, env=env)
                git("apply", "--cached", "--check", "--reverse", patch, env=env)
            print(f"{patch.stem:<34}  patch verified")
            continue

        name = entry["branch"].split(":", 1)[-1]
        label = str(entry.get("pr") or name)
        if name not in pins:
            problems.append(f"{name}: missing branch pin")
            continue
        oid = git("rev-parse", "--verify", pins[name] + "^{commit}").strip()
        diff = (
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            f"{base}...{oid}",
        )
        files = git(*diff, "--diff-filter=AMT", "--name-only", "-z").split("\0")[:-1]
        missing = []
        total = 0
        for path in files:
            if path not in paths:
                problems.append(f"{label}: missing file {path}")
                continue
            # Later topics edit the same prose and regenerate translation catalogs.
            if path.startswith("docs/") or "/i18n/translations/" in path:
                continue
            changes = git(*diff, "--no-color", "-U0", "--", path)
            for line in changes.splitlines():
                if not line.startswith("+") or line.startswith("+++ "):
                    continue
                addition = line[1:].strip()
                if significant(addition):
                    total += 1
                    if addition not in content(path):
                        missing.append((path, addition))

        flag = ""
        if missing:
            digest = hashlib.sha256(
                "\n".join(f"{path}\0{line}" for path, line in sorted(missing)).encode()
            ).hexdigest()
            exception = remaining.get(label)
            if (
                exception
                and exception["missing_count"] == len(missing)
                and exception["missing_sha256"] == digest
            ):
                explained.append(f"{label}: {remaining.pop(label)['reason']}")
                flag = "  <-- EXPLAINED"
            else:
                flag = "  <-- LOSS"
                problems.append(
                    f"{label}: missing additions = {len(missing)} ({digest})"
                )
                counts = Counter(path for path, _ in missing)
                problems.extend(
                    f"    {n:>4}  {path}" for path, n in counts.most_common(4)
                )
        print(f"{label:<34} {len(files):>5} {total:>8} {len(missing):>8}{flag}")

    if explained:
        print("\n=== reviewed later rewrites ===", *explained, sep="\n\n")
    problems.extend(f"{name}: stale audit exception" for name in sorted(remaining))
    if problems:
        print("\n=== audit failures ===", *problems, sep="\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "assembly", nargs="?", default="HEAD", help="assembly revision to audit"
    )
    parser.add_argument(
        "--repo", type=Path, default=ROOT / "t3code", help="T3 Code checkout"
    )
    args = parser.parse_args()
    try:
        sys.exit(audit(args.repo.resolve(), args.assembly))
    except subprocess.CalledProcessError as error:
        sys.exit(str(error))
