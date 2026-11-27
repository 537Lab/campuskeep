"""Existing Store transactions only, disposable synthetic Astra acceptance."""
from contextlib import closing
import copy
from pathlib import Path
import sqlite3
import tempfile
import unittest
from astra_fixture import AstraFixture

class StoreBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='astra-store-')
        self.addCleanup(self.tmp.cleanup)
        self.f=AstraFixture(self.tmp.name)
        self.key='course_4/assignments/1002'

    def test_later_backend_edit_conflicts_without_overwriting(self):
        self.f.action({'action':'task','key':self.key,'patch':{'note':'first revision'}})
        receipt=copy.deepcopy(self.f.state()['undo_batch'])
        self.f.store.edit_task(self.key,{'note':'later independent edit'})
        with self.assertRaisesRegex(ValueError,'undo_conflict'):
            self.f.action({'action':'undo_tasks','id':receipt['id']})
        self.assertEqual(self.f.store.task_states()[self.key]['note'],'later independent edit')

    def test_bulk_undo_preserves_unrelated_personal_state_and_all_source_facts(self):
        before={t['key']:copy.deepcopy(t['canvas_status']) for t in self.f.tasks()}
        other='course_1/assignments/1006'
        original=copy.deepcopy(self.f.store.task_states())
        self.f.action({'action':'bulk_tasks','keys':[self.key,other],'status':'archived'})
        receipt=self.f.state()['undo_batch']['id']
        self.f.action({'action':'undo_tasks','id':receipt})
        self.assertEqual(self.f.store.task_states(),original)
        self.assertEqual({t['key']:t['canvas_status'] for t in self.f.tasks()},before)
        with closing(sqlite3.connect(self.f.store.path)) as db:
            self.assertEqual(db.execute('pragma integrity_check').fetchone()[0],'ok')
            events=db.execute('select count(*) from events').fetchone()[0]
        self.assertGreater(events,len(original))

    def test_source_write_payload_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'source_write_forbidden'):
            self.f.action({'action':'task','key':self.key,'patch':{'source_due_at':'fake'}})

if __name__=='__main__':unittest.main()
