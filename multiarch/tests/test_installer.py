"""Exercise the real dispatcher and argument forwarding without root, Docker or a network."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "multiarch"
PIN = (SRC / "image.txt").read_text().strip()


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "stubs"
        self.bin.mkdir()
        self.src = self.root / "multiarch"
        self.src.mkdir()
        self.prefix = self.root / "opt/xenoid-fleet"
        self.launcher = self.root / "usr/local/bin/xenoid-fleet"
        self.trace = self.root / "commands"
        self.trace.touch()
        self.env = dict(PATH=str(self.bin), FIX=str(self.root), ARCH="x86_64", PYTHON=sys.executable)
        # Only these commands, plus stubs, are available to the scripts.
        for command in ("bash", "cat", "dirname", "grep", "readlink"):
            (self.bin / command).symlink_to(shutil.which(command))
        self.stub("uname", 'case "$1" in -s) echo Linux;; -m) echo "$ARCH";; -r) echo 6.8.0-test;; esac')
        shutil.copy(ROOT / "install.sh", self.root)
        (self.root / "install-arm64.sh").write_text('printf "arm64 <%s>\\n" "$@"\n')
        (self.src / "install-amd64.sh").write_text('printf "amd64 <%s>\\n" "$@"\n')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/bash\necho "{name} $*" >>"$FIX/commands"\n{body}\n')
        path.chmod(0o755)

    def invoke(self, *args, ok=True, **env):
        result = subprocess.run(
            ["bash", str(self.root / "install.sh"), *args], env={**self.env, **env},
            cwd=self.bin, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return result.stdout + result.stderr

    def test_dispatch_preserves_options_and_arm_release(self):
        self.assertEqual(hashlib.sha256((ROOT / "install-arm64.sh").read_bytes()).hexdigest(),
                         "3a548f8abd9dec3933e685e263c25ca53c3fc6e382c94e80c84b594f92814f6a")
        for arch in ("arm64", "aarch64"):
            self.assertEqual(self.invoke("--check", ARCH=arch), "arm64 <--check>\n")
        for arch in ("amd64", "x86_64"):
            self.assertEqual(self.invoke("--check", ARCH=arch), "amd64 <--check>\n")
        self.assertEqual(self.invoke("--controller", "/path with spaces"),
                         "arm64 <--controller>\narm64 </path with spaces>\n")
        self.assertIn("native x86_64", self.invoke(ARCH="i686", ok=False))
