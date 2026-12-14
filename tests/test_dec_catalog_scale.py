"""The post-write check must stay local to one file, including competing observations."""
import unittest
from unittest.mock import patch

import local_files
import test_dec_files as fixtures


class CatalogScale(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.FilesRegression()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_batch_validates_only_selected_identity_and_reopen_checks_freshness(self):
        f = self.f
        f.store.ingest('course_42', 'files', [{'id': i} for i in range(8, 3007)], 'large', complete=False)
        f.store.ingest('course_43', 'files', [{'id': 7}], 'other')
        with patch('local_files.version', wraps=local_files.version) as revision:
            self.assertEqual(f.run_batch()['status'], 'success')
        self.assertTrue(revision.called)
        self.assertEqual({(c.args[0]['course_id'], c.args[0]['id']) for c in revision.call_args_list}, {(42, 7)})
        catalog = local_files.Catalog(f.root, fixtures.ORIGIN)
        self.assertEqual(len(catalog.entries), 3001)
        f.store.db.execute("UPDATE objects SET state='missing' WHERE scope='course_42' AND id='7'")
        f.store.db.commit()
        with self.assertRaisesRegex(ValueError, 'local_file_changed'):
            catalog.resolve(f.entry['key'])

    def test_scoped_catalog_includes_all_competing_sources(self):
        f = self.f
        for kind in ('module_file_7', 'referenced_file_7'):
            with self.subTest(kind=kind):
                f.store.ingest('course_42', kind, [dict(f.meta, filename='Other.pdf')], kind,
                               observed_at='2026-12-01T00:00:00Z')
                catalog = local_files.Catalog(f.root, fixtures.ORIGIN, file_identity=('course_42', '7'))
                self.assertEqual(catalog.entries[0]['status'], 'AMBIGUOUS')
                f.store.db.execute('DELETE FROM objects WHERE kind=?', (kind,))
                f.store.db.commit()
