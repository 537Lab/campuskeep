"""Real isolated SQLite import, identity, transaction and undo regressions."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import legacy_import as legacy
from workbench_store import Store


class LegacyImport(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.base = Path(self.folder.name)
        self.patches = [patch.object(legacy, '_home', return_value=self.base),
                        patch.object(legacy, 'SOURCE_SPECS', (('old', 'Old CampusKeep', 'old/data'), ('older', 'CityU Study', 'older/data')))]
        for p in self.patches: p.start()
        self.source = Store(self.base / 'old/data')
        self.target = Store(self.base / 'beta/data')
        self.older = Store(self.base / 'older/data')
        self.key = 'course_100/assignments/200'
        self.manual = 'manual/' + 'a' * 32
        for store in (self.source, self.target, self.older):
            self.provenance(store)
        # Six baseline personal records must be preserved through safe additions.
        for n in range(6):
            self.target.save_state('manual/' + str(n) * 32, {'title': 'Baseline ' + str(n), 'course': 'Personal', 'status': 'doing', 'note': 'Keep ' + str(n)})
        self.original = self.target.task_states()
        self.importer = legacy.LegacyImporter(self.target.root, [self.source.root])

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.folder.cleanup()

    def provenance(self, store, keys=None, origin='https://canvas.example.edu'):
        keys = keys or [(100, 200)]
        path = store.root / 'history.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT)')
            db.execute('DELETE FROM objects')
            items = []
            for course, oid in keys:
                value = {'id': oid, 'course_id': course, 'name': 'Same title', 'html_url': f'{origin}/courses/{course}/assignments/{oid}'}
                body = json.dumps(value)
                db.execute('INSERT INTO objects VALUES(?,?,?,?,?)', ('course_' + str(course), 'assignments', str(oid), body, hashlib.sha256(body.encode()).hexdigest()))
                items.append({'key': f'course_{course}/assignments/{oid}', 'title': 'Same title', 'course': f'CS{course}', 'kind': 'assignments'})
        index = store.root / 'assistant_shared/STUDY_INDEX.json'
        index.parent.mkdir(exist_ok=True)
        index.write_text(json.dumps({'items': items, 'decks': []}))

    def choose(self, preview, status=None):
        return {r['id']: 'use_source' for r in preview['records'] if (r['status'] == status if status else 'use_source' in r['allowed_actions'])}

    def test_preview_safe_add_keep_six_reopen_duplicate_apply_and_undo(self):
        self.source.save_state(self.key, {'status': 'archived', 'note': 'Historical note', 'personal_due': 1800000000, 'personal_due_override': True, 'native_id': 'never-copy'})
        self.source.save_state(self.manual, {'title': 'My plan', 'course': 'CS100', 'source': '', 'note': 'Manual note', 'status': 'waiting', 'due_epoch': None})
        preview = self.importer.preview()
        self.assertEqual(preview['counts']['safe-new'], 2)
        self.assertEqual(self.target.task_states(), self.original)
        self.assertTrue(all(r['before'] == {} for r in preview['records']))
        self.assertIn('个人目标日期 / Personal goal', next(r for r in preview['records'] if r['kind'] == 'task' and '个人目标日期 / Personal goal' in r['after'])['after'])
        actions = self.choose(preview)
        receipt = self.importer.apply(preview['snapshot_id'], actions)
        self.assertEqual(receipt['changed'], 2)
        restored = Store(self.target.root)
        for key, value in self.original.items(): self.assertEqual(restored.task_states()[key], value)
        self.assertEqual(restored.task_states()[self.key]['status'], 'archived')
        self.assertNotIn('native_id', restored.task_states()[self.key])
        self.assertFalse(restored.task_states()[self.manual]['native_enabled'])
        self.assertEqual(self.importer.apply(preview['snapshot_id'], actions)['receipt_id'], receipt['receipt_id'])
        self.assertEqual(self.importer.preview()['counts']['already-present'], 2)
        self.assertEqual(self.importer.undo(receipt['receipt_id'])['status'], 'undone')
        self.assertEqual(self.target.task_states(), self.original)
        self.assertTrue(self.importer.undo(receipt['receipt_id'])['repeated'])

    def test_conflict_explicit_keep_or_source_preserves_unmentioned_beta_values(self):
        self.source.save_state(self.key, {'status': 'done'})
        self.target.save_state(self.key, {'status': 'doing', 'note': 'Beta note', 'personal_due': 1800000000})
        before = self.target.task_states()
        preview = self.importer.preview(); row = preview['records'][0]
        self.assertEqual(row['status'], 'conflict')
        self.assertNotEqual(row['changes'][0]['before'], row['changes'][0]['after'])
        self.assertEqual(self.importer.apply(preview['snapshot_id'], {row['id']: 'keep_beta'})['changed'], 0)
        self.assertEqual(self.target.task_states(), before)
        receipt = self.importer.apply(preview['snapshot_id'], {row['id']: 'use_source'})
        self.assertEqual(self.target.task_states()[self.key], {'status': 'done', 'note': 'Beta note', 'personal_due': 1800000000})
        self.importer.undo(receipt['receipt_id'])
        self.assertEqual(self.target.task_states(), before)

    def test_same_title_different_course_and_same_key_different_origin_do_not_merge(self):
        self.source.save_state('course_101/assignments/201', {'status': 'done'})
        self.provenance(self.source, [(101, 201)])
        p = self.importer.preview()
        self.assertEqual(p['records'][0]['status'], 'unidentified')
        self.source.save_state(self.key, {'status': 'done'})
        self.provenance(self.source, origin='https://other.example.edu')
        p = self.importer.preview()
        self.assertTrue(all(r['status'] == 'unidentified' for r in p['records']))
        with self.assertRaisesRegex(ValueError, 'unidentified'):
            self.importer.apply(p['snapshot_id'], {p['records'][0]['id']: 'use_source'})

    def test_metadata_only_missing_identity_and_non_uuid_manual_are_not_fabricated(self):
        self.source.save_state(self.key, {'native_id': 'x', 'native_completed': True, 'native_due': 1800000000})
        self.source.save_state('course_999/assignments/1', {'status': 'done'})
        self.source.save_state('manual/1', {'title': 'Old local key', 'course': 'CS100', 'status': 'done'})
        p = self.importer.preview()
        self.assertEqual(p['counts']['unidentified'], 3)
        self.assertTrue(all(r['allowed_actions'] == ['keep_beta'] for r in p['records']))
        self.assertEqual(self.target.task_states(), self.original)

    def test_manual_uuid_course_source_mismatch_is_unidentified(self):
        self.source.save_state(self.manual, {'title': 'Same title', 'course': 'CS100', 'source': '', 'status': 'done'})
        self.target.save_state(self.manual, {'title': 'Same title', 'course': 'CS101', 'source': '', 'status': 'doing'})
        self.assertEqual(self.importer.preview()['records'][0]['status'], 'unidentified')

    def test_optimistic_concurrency_source_and_target_and_undo_conflicts(self):
        self.source.save_state(self.key, {'status': 'done'})
        p = self.importer.preview()
        self.source.save_state(self.key, {'status': 'archived'})
        with self.assertRaisesRegex(ValueError, 'source_changed'):
            self.importer.apply(p['snapshot_id'], self.choose(p))
        p = self.importer.preview()
        self.target.save_state(self.manual, {'title': 'Concurrent', 'course': 'CS100', 'status': 'todo'})
        with self.assertRaisesRegex(ValueError, 'target_changed'):
            self.importer.apply(p['snapshot_id'], self.choose(p))
        p = self.importer.preview(); receipt = self.importer.apply(p['snapshot_id'], self.choose(p))
        self.target.save_state(self.key, {'status': 'doing', 'note': 'New user edit'})
        with self.assertRaisesRegex(ValueError, 'undo_conflict'):
            self.importer.undo(receipt['receipt_id'])
        self.assertEqual(self.target.task_states()[self.key]['note'], 'New user edit')

    def test_notes_preserved_and_conflict_choice_undo(self):
        self.source.save_note(self.key, '2', {'text': 'Old lecture note'})
        self.target.save_note(self.key, '2', {'text': 'Beta lecture note'})
        self.source.save_note('unlinked-lecture', '0', {'text': 'Cannot infer attachment'})
        p = self.importer.preview()
        self.assertEqual(p['counts']['conflict'], 1)
        self.assertEqual(p['counts']['unidentified'], 1)
        receipt = self.importer.apply(p['snapshot_id'], self.choose(p))
        self.assertEqual(self.target.notes(self.key)['2']['text'], 'Old lecture note')
        self.importer.undo(receipt['receipt_id'])
        self.assertEqual(self.target.notes(self.key)['2']['text'], 'Beta lecture note')

    def test_sql_error_rolls_back_whole_import_and_backup_is_usable(self):
        self.source.save_state(self.key, {'status': 'done'})
        self.source.save_state(self.manual, {'title': 'My plan', 'course': 'CS100', 'source': '', 'status': 'done'})
        with self.target.db() as db:
            db.execute("CREATE TRIGGER fail_import BEFORE INSERT ON task_state WHEN NEW.key LIKE 'manual/aaaaaaaa%' BEGIN SELECT RAISE(ABORT,'injected failure'); END")
        p = self.importer.preview()
        with self.assertRaises(sqlite3.IntegrityError): self.importer.apply(p['snapshot_id'], self.choose(p))
        self.assertEqual(self.target.task_states(), self.original)
        backups = list((self.target.root / 'legacy-import').glob('before-*.sqlite3'))
        self.assertEqual(len(backups), 1)
        with sqlite3.connect(backups[0]) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT count(*) FROM task_state').fetchone()[0], 6)
        with self.target.db() as db: db.execute('DROP TRIGGER fail_import')
        receipt = self.importer.apply(p['snapshot_id'], self.choose(p))
        self.assertEqual(receipt['changed'], 2)
        self.importer.undo(receipt['receipt_id'])
        self.assertEqual(self.target.task_states(), self.original)

    def test_multiple_sources_require_one_value_and_identical_choices_deduplicate(self):
        self.source.save_state(self.key, {'status': 'done'})
        self.older.save_state(self.key, {'status': 'archived'})
        importer = legacy.LegacyImporter(self.target)
        p = importer.preview()
        self.assertEqual(p['counts']['conflict'], 2)
        self.assertEqual(len({r['identity_group'] for r in p['records']}), 1)
        with self.assertRaisesRegex(ValueError, 'choose_one_source'):
            importer.apply(p['snapshot_id'], self.choose(p))
        self.older.save_state(self.key, {'status': 'done'})
        p = importer.preview(); receipt = importer.apply(p['snapshot_id'], self.choose(p))
        self.assertEqual(receipt['changed'], 1)

    def test_status_survives_reopen_without_source_reads(self):
        self.assertEqual(self.importer.status()['status'], 'never_imported')
        self.source.save_state(self.key, {'status': 'done'})
        p = self.importer.preview(); receipt = self.importer.apply(p['snapshot_id'], self.choose(p))
        reopened = legacy.LegacyImporter(self.target.root, [self.source.root])
        with patch.object(legacy, '_source_context', side_effect=AssertionError('must not read sources')):
            status = reopened.last_result()
            self.assertEqual(status['receipt_id'], receipt['receipt_id'])
            self.assertEqual(status['status'], 'applied')
            self.assertTrue(status['backup_available'])
            self.assertEqual(set(status), {'receipt_id', 'status', 'changed', 'at', 'backup_available'})
            reopened.undo(receipt['receipt_id'])
            self.assertEqual(reopened.status()['status'], 'undone')

    def test_source_missing_access_denied_and_metadata_reasons_are_distinct(self):
        self.source.save_state(self.key, {'native_completed': True})
        p = self.importer.preview()
        self.assertEqual(p['records'][0]['reason_code'], 'reminder_metadata_only')
        with patch.object(legacy, '_source_context', side_effect=PermissionError('private path')):
            p = self.importer.preview()
            self.assertEqual(p['sources'][0]['error_code'], 'access_denied')
            self.assertNotIn('private path', str(p))
        (self.source.root / 'workbench.sqlite3').unlink()
        self.assertEqual(self.importer.preview()['sources'][0]['error_code'], 'not_found')

    def test_schema_hash_and_symlink_guards_and_unknown_source_refusal(self):
        with self.assertRaisesRegex(ValueError, 'unrecognized'):
            legacy.LegacyImporter(self.target, [self.base / 'unrecognized'])
        self.source.save_state(self.key, {'status': 'done'})
        with sqlite3.connect(self.source.root / 'history.sqlite3') as db: db.execute("UPDATE objects SET hash='wrong'")
        self.assertEqual(self.importer.preview()['records'][0]['reason_code'], 'source_hash_mismatch')
        with sqlite3.connect(self.source.path) as db: db.execute('PRAGMA user_version=9')
        self.assertFalse(self.importer.preview()['sources'][0]['readable'])


if __name__ == '__main__': unittest.main()
