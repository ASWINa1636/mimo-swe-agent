"""Local Git tests; no credentials, Docker, or network required."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from integration import github_client as gh


class PatchLineEndingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.run_git('init', '-q')
        self.run_git('config', 'user.name', 'Test')
        self.run_git('config', 'user.email', 'test@example.invalid')
        self.run_git('config', 'core.autocrlf', 'false')
        self.original = b'def calculate_discount(price, percent):\n    return price * percent / 100\n'
        self.fixed = b'def calculate_discount(price, percent):\n    return price - (price * percent / 100)\n'
        self.source = self.repo / 'pricing.py'
        self.source.write_bytes(self.original)
        self.run_git('add', 'pricing.py')
        self.run_git('commit', '-qm', 'base')
        self.source.write_bytes(self.fixed)
        self.diff = self.run_git('diff', '--', 'pricing.py')
        self.run_git('restore', '--', 'pricing.py')
        self.run_git('config', 'core.autocrlf', 'true')
        self.source.unlink()
        self.run_git('checkout-index', '-f', 'pricing.py')
        self.assertEqual(self.source.read_bytes(), self.original.replace(b'\n', b'\r\n'))

    def run_git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args],
                              env=gh.git_env(), check=True, capture_output=True).stdout

    def apply_and_assert(self, raw):
        patch = self.root / 'solution.patch'
        patch.write_bytes(raw)
        gh.apply_reviewed_patch(self.repo, patch)
        self.assertEqual(self.run_git('show', ':pricing.py'), self.fixed)
        self.assertEqual(self.source.read_bytes(), self.original.replace(b'\n', b'\r\n'))
        self.run_git('commit', '-qm', 'verified fix')
        self.assertEqual(self.run_git('show', 'HEAD:pricing.py'), self.fixed)
        self.assertEqual(patch.read_bytes(), raw)

    def test_lf_patch_on_crlf_checkout(self):
        self.apply_and_assert(self.diff)

    def test_legacy_crlf_patch_on_crlf_checkout(self):
        self.apply_and_assert(self.diff.replace(b'\n', b'\r\n'))

    def test_mismatched_context_rejected(self):
        patch = self.root / 'bad.patch'
        patch.write_bytes(self.diff.replace(b'-    return price * percent / 100', b'-    return 999'))
        with self.assertRaises(RuntimeError):
            gh.apply_reviewed_patch(self.repo, patch)
        self.assertEqual(self.run_git('show', ':pricing.py'), self.original)
        self.assertEqual(self.run_git('diff', '--cached'), b'')


if __name__ == '__main__':
    unittest.main()
