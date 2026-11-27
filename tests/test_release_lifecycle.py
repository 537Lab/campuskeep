"""Reversible App replacement and incompatible-data refusal, using fake bundles."""
from contextlib import nullcontext
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import develop


class AppRollback(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.current=self.base/'CampusKeep Beta.app'
        self.previous=self.base/'previous'/self.current.name
        for path,text in ((self.current,'new'),(self.previous,'old')):
            path.mkdir(parents=True);(path/'marker').write_text(text)
        self.private=self.base/'private';(self.private/'data').mkdir(parents=True)
        patches=[patch.object(develop,'app_path',return_value=self.current),
                 patch.object(develop,'channel_root',return_value=self.private),
                 patch.object(develop,'replacement_lease',side_effect=lambda channel:nullcontext()),
                 patch.object(develop,'verify_app',side_effect=lambda path:{'commit':(path/'marker').read_text(),'channel':'beta'})]
        for p in patches:p.start();self.addCleanup(p.stop)

    def assert_markers(self,current,previous):
        self.assertEqual((self.current/'marker').read_text(),current)
        self.assertEqual((self.previous/'marker').read_text(),previous)

    def test_preview_then_swap_keeps_both_app_versions(self):
        self.assertFalse(develop.rollback_beta()['applied']);self.assert_markers('new','old')
        self.assertTrue(develop.rollback_beta(True)['applied']);self.assert_markers('old','new')
        develop.rollback_beta(True);self.assert_markers('new','old')

    def test_second_rename_failure_restores_original_layout(self):
        rename=Path.rename
        def fail(path,target):
            if path==self.previous:raise OSError('injected replacement failure')
            return rename(path,target)
        with patch.object(Path,'rename',fail),self.assertRaisesRegex(OSError,'injected'):
            develop.rollback_beta(True)
        self.assert_markers('new','old')

    def test_final_rename_failure_restores_both_versions(self):
        rename=Path.rename
        def fail(path,target):
            if path.name.startswith('.app-swap-') and Path(target)==self.previous:
                raise OSError('injected final rename failure')
            return rename(path,target)
        with patch.object(Path,'rename',fail),self.assertRaisesRegex(OSError,'injected'):
            develop.rollback_beta(True)
        self.assert_markers('new','old')

    def test_unknown_newer_data_requires_compatible_restore_first(self):
        with sqlite3.connect(self.private/'data/workbench.sqlite3') as db:
            db.execute('PRAGMA user_version=99')
        with self.assertRaisesRegex(ValueError,'restore_compatible_data'):
            develop.rollback_beta(True)
        self.assert_markers('new','old')


if __name__=='__main__':unittest.main()
