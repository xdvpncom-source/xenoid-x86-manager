"""Offline retry tests. Run python3 -IB multiarch/mesa/test_build.py from the checkout."""

from contextlib import redirect_stderr
import importlib.util
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest


class RetryTests(unittest.TestCase):
    def setUp(self):
        # A private module per test keeps the fixture pins out of other builds.
        spec = importlib.util.spec_from_file_location("mesa_build", Path(__file__).with_name("build.py"))
        self.build = b = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name).resolve()
        self.receipt = root / b.RECEIPT
        for name in ("sources/llvm/CMakeLists.txt", "sources/mesa/meson.build",
                     "sources/glslang/CMakeLists.txt", "probes/report.json",
                     "build-llvm-android/build.ninja", "sources/mesa/subprojects/llvm/meson.build"):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        for name in (*b.kit["YUV"], "yuv.c"):
            shutil.copyfile(b.ROOT / "addons/rootfs-graphics/mesa-yuv" / name, root / name)
        header = root / "sources/mesa" / b.kit["MESA_FILES"][-1]
        header.parent.mkdir(parents=True)
        header.write_text("fixture header")
        b.kit["HEADER"] = b.digest(header)
        recipes = root / "project/native/mesa-build"
        recipes.mkdir(parents=True)
        for name in b.SCRIPTS:
            (recipes / name).write_text("fixture " + name)
            b.RECIPE_SHA256[name] = b.digest(recipes / name)
        self.recipe = recipes / b.SCRIPTS[0]
        (root / "sources/mesa/local-link").symlink_to("meson.build")
        self.initial = b.inventory(root, inputs=True)

    def issue(self):
        with redirect_stderr(io.StringIO()) as log:
            self.build.checkpoint(self.root, "toolchain", self.initial)
        token = log.getvalue().strip().split()[-1]
        self.assertEqual(self.build.digest(self.receipt), token)
        return token

    def test_digest_and_binding_then_single_use(self):
        token = self.issue()
        for key, value in (("other", token), ("toolchain", "0" * 64)):
            with self.assertRaises(ValueError):
                self.build.consume(self.root, key, value)
            self.assertTrue(self.receipt.exists())
        self.assertEqual(self.build.consume(self.root, "toolchain", token), self.initial)
        with self.assertRaises(FileNotFoundError):
            self.build.consume(self.root, "toolchain", token)

    def test_dirty_source_or_recipe_prevents_checkpoint(self):
        for path in (self.recipe, self.root / "sources/mesa/meson.build"):
            original = path.read_bytes()
            path.write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "sources or recipes"):
                self.issue()
            self.assertFalse(self.receipt.exists())
            path.write_bytes(original)

    def test_recipe_pin_checked_independently_of_inventory(self):
        self.recipe.write_text("wrong recipe")
        self.initial = self.build.inventory(self.root, inputs=True)
        with self.assertRaisesRegex(ValueError, "digest"):
            self.build.consume(self.root, "toolchain", self.issue())

    def test_generated_files_are_bound_to_the_failed_build(self):
        for name in ("build-llvm-android/build.ninja", "sources/mesa/subprojects/llvm/meson.build"):
            token = self.issue()
            (self.root / name).write_text("changed after failure")
            with self.assertRaisesRegex(ValueError, "compilation state changed"):
                self.build.consume(self.root, "toolchain", token)
            self.receipt.unlink()

    def test_completed_build_refused(self):
        (self.root / "report.json").touch()
        with self.assertRaisesRegex(ValueError, "incomplete compile"):
            self.build.consume(self.root, "toolchain", self.issue())

    def test_links_cannot_redirect_outputs_sources_or_receipt(self):
        for name in ("build-llvm-android/alias", "sources/mesa/escape"):
            link = self.root / name
            link.symlink_to(self.recipe)
            with self.assertRaises(ValueError):
                self.issue()
            link.unlink()
        os.link(self.recipe, self.root / "hardlink")
        with self.assertRaises(ValueError):
            self.issue()
        (self.root / "hardlink").unlink()
        token = self.issue()
        self.receipt.rename(self.root / "copy")
        self.receipt.symlink_to("copy")
        with self.assertRaisesRegex(ValueError, "Unsafe checkpoint"):
            self.build.consume(self.root, "toolchain", token)

    def test_workspace_lock_and_permissions(self):
        with self.build.locked_workspace(self.root):
            with self.assertRaises(BlockingIOError), self.build.locked_workspace(self.root):
                pass
        self.root.chmod(0o755)
        with self.assertRaises(ValueError), self.build.locked_workspace(self.root):
            pass


if __name__ == "__main__":
    unittest.main()
