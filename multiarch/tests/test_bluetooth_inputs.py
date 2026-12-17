import io
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest


BT = Path(__file__).resolve().parents[1] / "bluetooth"
replacement = runpy.run_path(str(BT / "checkout_bytes.py"))["replacement"]
imports = runpy.run_path(str(BT / "check_imports.py"))


class BluetoothInputs(unittest.TestCase):
    def test_only_exact_git_line_endings(self):
        blob = b"one\ntwo\n"
        self.assertIsNone(replacement(blob, blob))
        self.assertEqual(replacement(b"one\r\ntwo\r\n", blob), blob)
        for modified in (b"one\ntwo\r\n", b"one\r\nTWO\r\n", b"one\x00\r\ntwo\r\n"):
            with self.assertRaises(ValueError):
                replacement(modified, blob)

    def test_versioned_export_must_be_common_to_all_candidates(self):
        common = ("symbol", "LIBC_OMR1")
        candidates = {"libc.so": [{common, ("extra", "")}, {common, ("extra", "OTHER")}]}
        self.assertEqual(imports["common_exports"](candidates, ["libc.so"]), {common})
        with self.assertRaises(ValueError):
            imports["common_exports"](candidates, ["libc.so", "libm.so"])

    def test_rootfs_rejects_missing_or_changed_binaries(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "image.tar"
            for name in ("../../ignored", imports["BASELINE"]):
                with tarfile.open(path, "w") as archive:
                    member = tarfile.TarInfo(name)
                    member.size = 3
                    archive.addfile(member, io.BytesIO(b"bad"))
                with self.assertRaises(ValueError):
                    imports["extract"](path, Path(work))
                self.assertEqual(list(Path(work).iterdir()), [path])
