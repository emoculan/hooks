"""Guarded install tests for the OpenCode V2 CBM repair; no live writes."""
import importlib.util
import os
from pathlib import Path
import stat
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'install/prepare-opencode-cbm-v2.py'
if not SCRIPT.is_file():
    SCRIPT = Path(__file__).with_name('prepare-opencode-cbm-v2.py')
SPEC = importlib.util.spec_from_file_location('prepare_cbm_v2', SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class CBMRepairTests(unittest.TestCase):
    def setUp(self):
        self.prefix = b'// fixture generator and OpenCode V1\n'
        self.suffix = MODULE.END + b'\n'
        self.original = self.prefix + MODULE.START + b'\n  old V2 setup,' + self.suffix
        self.fragment = MODULE.START + b'\n  repaired V2 setup,\n'
        self.candidate = self.prefix + self.fragment.rstrip(b'\n') + self.suffix

    def prepare(self, source):
        return MODULE.prepare(source, self.fragment, original_hash=MODULE.digest(self.original),
                              prepared_hash=MODULE.digest(self.candidate))

    def test_exact_generator_and_prepared_version_only(self):
        self.assertEqual(self.prepare(self.original), self.candidate)
        self.assertEqual(self.prepare(self.candidate), self.candidate)
        self.assertTrue(self.candidate.startswith(self.prefix))
        with self.assertRaisesRegex(ValueError, 'Generated plugin changed'):
            self.prepare(self.original + b'// generator update')
        with self.assertRaisesRegex(ValueError, 'Prepared source'):
            MODULE.prepare(self.original, b'bad repair', original_hash=MODULE.digest(self.original),
                           prepared_hash=MODULE.digest(self.candidate))

    def test_real_reviewed_fixture_when_supplied(self):
        original_path = os.getenv('CBM_REVIEWED_ORIGINAL')
        if not original_path:
            self.skipTest('Set CBM_REVIEWED_ORIGINAL to the reviewed original or backup')
        original = Path(original_path).read_bytes()
        prepared = MODULE.prepare(original)
        self.assertEqual(MODULE.digest(original), MODULE.ORIGINAL_SHA256)
        self.assertEqual(MODULE.digest(prepared), MODULE.PREPARED_SHA256)
        self.assertEqual(MODULE.prepare(prepared), prepared)
        start = original.index(MODULE.START)
        self.assertEqual(prepared[:start], original[:start])
        with self.assertRaisesRegex(ValueError, 'Generated plugin changed'):
            MODULE.prepare(original + b'// fixture generator change')

    def test_install_requires_hash_and_keeps_private_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'cbm-augment.ts'
            target.write_bytes(self.original)
            os.chmod(target, 0o600)
            with self.assertRaises(ValueError):
                MODULE.install(target, self.original, self.candidate, 'wrong')
            self.assertEqual(target.read_bytes(), self.original)
            backup = MODULE.install(target, self.original, self.candidate, MODULE.digest(self.original))
            self.assertEqual(target.read_bytes(), self.candidate)
            self.assertEqual(backup.read_bytes(), self.original)
            self.assertTrue(backup.name.startswith('.cbm-augment.ts.cbm-v2-backup-'))
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertIsNone(MODULE.install(target, self.candidate, self.candidate, MODULE.digest(self.candidate)))

    def test_changed_target_and_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / 'cbm-augment.ts'
            target.write_bytes(b'unexpected')
            with self.assertRaises(ValueError):
                MODULE.install(target, self.original, self.candidate, MODULE.digest(self.original))
            link = Path(temporary) / 'linked.ts'
            link.symlink_to(target)
            with self.assertRaises(ValueError):
                MODULE.install(link, b'unexpected', self.candidate, MODULE.digest(b'unexpected'))
            self.assertEqual(target.read_bytes(), b'unexpected')


if __name__ == '__main__':
    unittest.main()
