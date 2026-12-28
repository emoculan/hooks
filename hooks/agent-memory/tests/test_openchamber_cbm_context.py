"""Tests the owned reader migration in private temporary files."""
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "install" / "prepare-openchamber-cbm-context.py"
if not SCRIPT.is_file():
    SCRIPT = Path(__file__).with_name("prepare-openchamber-cbm-context.py")
SPEC = importlib.util.spec_from_file_location("prepare_cbm_context", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PrepareCBMContextTests(unittest.TestCase):
    def setUp(self):
        self.original = "// reviewed synthetic reader\n"
        self.template = "// prepared synthetic reader\n"
        self.reviewed = frozenset({MODULE.digest(self.original.encode())})

    def test_preparation_accepts_only_reviewed_hashes_and_repeats(self):
        updated = MODULE.prepare(self.original, self.template, self.reviewed)
        self.assertEqual(updated, self.template)
        self.assertEqual(MODULE.prepare(updated, self.template, self.reviewed), updated)
        maintained = MODULE.TEMPLATE.read_text()
        self.assertEqual(MODULE.prepare(maintained), maintained)

    def test_changed_reader_fails_without_guessing(self):
        with self.assertRaisesRegex(ValueError, "differs"):
            MODULE.prepare(self.original + "// local change", self.template, self.reviewed)

    def test_apply_creates_private_backup_and_preserves_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            location = Path(temp) / "model-context.js"
            original = self.original.encode()
            updated = MODULE.prepare(self.original, self.template, self.reviewed).encode()
            location.write_bytes(original)
            os.chmod(location, 0o644)
            with self.assertRaises(ValueError):
                MODULE.deploy(location, original, updated, "wrong")
            self.assertEqual(location.read_bytes(), original)
            backup = MODULE.deploy(location, original, updated, MODULE.digest(original))
            self.assertEqual(location.read_bytes(), updated)
            self.assertEqual(backup.read_bytes(), original)
            self.assertTrue(backup.name.startswith(".model-context.js.cbm-context-backup-"))
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(location.stat().st_mode), 0o644)
            self.assertIsNone(MODULE.deploy(location, updated, updated, MODULE.digest(updated)))

    def test_changed_reader_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            reader = Path(temp) / "model-context.js"
            reader.write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                MODULE.deploy(reader, b"expected", b"updated", MODULE.digest(b"expected"))
            self.assertEqual(reader.read_bytes(), b"unexpected")
            symlink = Path(temp) / "symlink.js"
            symlink.symlink_to(reader)
            with self.assertRaises(ValueError):
                MODULE.deploy(symlink, b"unexpected", b"updated", MODULE.digest(b"unexpected"))
            self.assertEqual(reader.read_bytes(), b"unexpected")


if __name__ == "__main__":
    unittest.main()
