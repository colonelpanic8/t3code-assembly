"""Exercise the audit against real Git objects, independent of the T3 Code checkout."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class AssemblyAuditTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "t3code"
        self.repo.mkdir()
        self.script = self.root / "bin/audit-assembly-content.py"
        self.script.parent.mkdir()
        shutil.copyfile(
            Path(__file__).resolve().parents[1] / "bin" / self.script.name, self.script
        )
        (self.root / "audit-exceptions.toml").write_text("")
        self.git("init", "-q")
        self.git("config", "user.email", "audit@example.org")
        self.git("config", "user.name", "Assembly audit")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", self.repo, *args], text=True
        ).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture", "--allow-empty", "--no-gpg-sign")
        return self.git("rev-parse", "HEAD")

    def audit(self, assembly, pins, source='branch = "fork:topic"'):
        (self.root / "manifest.toml").write_text(f"[[entry]]\n{source}\n")
        (self.root / "manifest.lock.json").write_text(
            json.dumps({"pins": {"base": self.base, "entries": pins}})
        )
        return subprocess.run(
            [sys.executable, self.script, assembly],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_missing_and_unresolvable_pins_fail(self):
        for pins in [{}, {"topic": "0" * 40}]:
            with self.subTest(pins=pins):
                self.assertNotEqual(self.audit(self.base, pins).returncode, 0)

    def test_lost_code_and_missing_files_with_spaces(self):
        source = self.repo / "app settings.nix"
        source.write_text("enableGlobalVirtualStore = false;\n")
        pins = {"topic": self.commit()}
        self.assertEqual(self.audit("HEAD", pins).returncode, 0)
        source.write_text("enableGlobalVirtualStore = true;\n")
        result = self.audit(self.commit(), pins)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing additions = 1", result.stderr)
        result = self.audit(self.base, pins)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing file app settings.nix", result.stderr)

    def test_patch_checked_against_requested_tree_without_touching_index(self):
        source = self.repo / "file.ts"
        source.write_text("export const active = true;\n")
        assembly = self.commit()
        patch = self.root / "change.patch"
        patch.write_text(self.git("diff", self.base, assembly) + "\n")
        pins = {"change": self.git("hash-object", patch)}
        source.write_text("staged work\n")
        self.git("add", ".")
        before = self.git("write-tree")
        entry = 'patch = "change.patch"'
        self.assertEqual(self.audit(assembly, pins, entry).returncode, 0)
        self.assertNotEqual(self.audit(self.base, pins, entry).returncode, 0)
        patch.write_text("")
        self.assertNotEqual(self.audit(assembly, pins, entry).returncode, 0)
        self.assertEqual(self.git("write-tree"), before)
