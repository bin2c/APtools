"""Offline regression tests for the portable updater (Windows, Python 3.12)."""
import json
import os
from pathlib import Path
import tempfile
import unittest
import zipfile

from update_delta import DELETE, EXE, META, build, expand, safe_name, sha, transform


@unittest.skipUnless(os.name == "nt", "Windows MSDelta")
class DeltaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.exe = cls.root / EXE
        cls.exe.write_bytes(os.urandom(65536))
        cls.target = cls.exe.read_bytes() + b"new-version"
        cls.package = cls.root / "direct.apdelta.zip"
        old, new = cls.root / "old.zip", cls.root / "new.zip"
        for path, is_new in [(old, False), (new, True)]:
            with zipfile.ZipFile(path, "w") as z:
                z.writestr(EXE, cls.target if is_new else cls.exe.read_bytes())
                z.writestr("engine/unchanged", "same")
                z.writestr("engine/modified", "after" if is_new else "before")
                z.writestr("engine/新数据" if is_new else "engine/old", "data")
        build(old, new, cls.package)
        cls.digest = sha(cls.package.read_bytes())

    def test_complete_patch(self):
        ready = self.root / "ready.zip"
        expand(self.exe, self.package, ready, self.digest)
        with zipfile.ZipFile(ready) as z:
            self.assertEqual(set(z.namelist()), {EXE, "engine/modified", "engine/新数据", DELETE})
            self.assertEqual(z.read(EXE), self.target)
            self.assertEqual(z.read(DELETE).decode().strip(), "engine/old")
            self.assertEqual(z.read("engine/modified"), b"after")

    def test_wrong_baseline_and_hash_leave_no_output(self):
        wrong = self.root / "wrong.exe"
        wrong.write_bytes(b"other")
        ready = self.root / "bad.zip"
        for exe, expected in [(wrong, self.digest), (self.exe, "0" * 64)]:
            with self.assertRaises(ValueError):
                expand(exe, self.package, ready, expected)
            self.assertFalse(ready.exists())
        self.assertEqual(wrong.read_bytes(), b"other")

    def test_wrong_target_rejected(self):
        bad = self.root / "wrong-target.zip"
        with zipfile.ZipFile(self.package) as z, zipfile.ZipFile(bad, "w") as out:
            for name in z.namelist():
                data = z.read(name)
                if name == META:
                    data = json.dumps(dict(json.loads(data), target="0" * 64))
                out.writestr(name, data)
        with self.assertRaisesRegex(ValueError, "reconstructed"):
            expand(self.exe, bad, self.root / "unused.zip", sha(bad.read_bytes()))

    def test_unsafe_paths(self):
        for name in ("../exit", "a\\..\\exit", "C:exit", "/exit", "\\\\host\\file", "file:stream"):
            with self.assertRaises(ValueError):
                safe_name(name)

    def test_executable_above_default_size_limit(self):
        # MSDelta caps buffers at 32 MiB unless asked otherwise; the exe crossed it in v0.2.11.
        size = 33 * 1024 * 1024 + 1
        source = (b"aptools" * ((size // 7) + 1))[:size]
        target = source[:-16] + b"0123456789abcdef"
        delta = transform(source, target, create=True)
        self.assertLess(len(delta), 1 << 20)
        self.assertEqual(transform(source, delta, create=False), target)


if __name__ == "__main__":
    unittest.main()
