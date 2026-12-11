import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from copybot import tools  # noqa: E402


class ToolsTest(unittest.TestCase):
    def test_safety_scan_clean(self):
        rows = tools.safety_scan()
        self.assertTrue(all(s.strip() == "OK" for s, _, _ in rows), rows)

    def test_backup_restore_roundtrip(self):
        d = tempfile.mkdtemp()
        data = os.path.join(d, "data")
        os.makedirs(data)
        open(os.path.join(data, "state.json"), "w").write('{"cash": 1.5}')
        cwd = os.getcwd()
        os.chdir(d)
        try:
            z = tools.backup(data)
            open(os.path.join(data, "state.json"), "w").write("broken")
            safety_copy = tools.restore(z, data)
            self.assertTrue(os.path.exists(safety_copy))
            self.assertIn("1.5", open(os.path.join(data, "state.json")).read())
        finally:
            os.chdir(cwd)

    def test_restore_refuses_unsafe_paths(self):
        d = tempfile.mkdtemp()
        z = os.path.join(d, "bad.zip")
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("../evil.txt", "x")
        with self.assertRaises(ValueError):
            tools.restore(z, os.path.join(d, "data"))


if __name__ == "__main__":
    unittest.main()
