"""Daily actions from explicit source and personal evidence, entirely offline."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from action_priority import project
from daily_driver import DailyDriver
from workbench_store import Store

NOW=1803286800
DAY=86400

def task(**values):
    row=dict(key='course_1/assignments/7',kind='canvas',status='todo',title='Assignment 1',
             source_due=NOW+2*DAY,deadline_authoritative=True,source_verified=True,source_current=True,
             source_lock_known=True,source_lock_at=NOW+7*DAY,source_locked_for_user=False,
             canvas_status=dict(state='unsubmitted',current=True,resolved=False,submission_types=['online_upload'],attempt=0))
    row.update(values)
    return row

class PersonalUndo(unittest.TestCase):
    def test_manual_creation_date_can_be_edited_and_cleared_without_reappearing(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder);key=store.add_task({'title':'Read','due_at':NOW+DAY})
            self.assertEqual(store.tasks()[0]['due_epoch'],NOW+DAY)
            store.edit_task(key,{'personal_due':NOW+2*DAY})
            self.assertEqual(store.tasks()[0]['due_epoch'],NOW+2*DAY)
            store.edit_task(key,{'personal_due':None})
            row=Store(folder).tasks()[0]
            self.assertIsNone(row['due_epoch']);self.assertIsNone(row['personal_due'])
    def test_single_goal_and_note_edit_survives_reopen_and_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'data';store=Store(root)
            key=store.add_task({'title':'Read notes','course':'CS1001'})
            before=store.task_states()[key]
            wb=type('WB',(),{'root':root,'store':store,'lock':threading.RLock()})()
            idle=type('Idle',(),{'state':lambda self:{'status':'idle'}})()
            driver=DailyDriver(wb,idle,idle,idle)
            with patch.object(store,'export_tasks'):
                receipt=driver.edit({'key':key,'patch':{'note':'Solve part B','personal_due':NOW+DAY,'status':'doing'}})
                reopened=Store(root).task_states()[key]
                self.assertEqual((reopened['note'],reopened['status']),('Solve part B','doing'))
                driver.undo({'id':receipt['undo_id']})
            self.assertEqual(Store(root).task_states()[key],before)
    def test_undo_protects_a_later_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder);key=store.add_task({'title':'Read notes'})
            wb=type('WB',(),{'root':Path(folder),'store':store,'lock':threading.RLock()})()
            idle=type('Idle',(),{'state':lambda self:{'status':'idle'}})()
            driver=DailyDriver(wb,idle,idle,idle)
            with patch.object(store,'export_tasks'):
                receipt=driver.edit({'key':key,'patch':{'note':'first'}})
                store.edit_task(key,{'note':'later'})
                with self.assertRaisesRegex(ValueError,'undo_conflict'):driver.undo({'id':receipt['undo_id']})
            self.assertEqual(store.task_states()[key]['note'],'later')

if __name__=='__main__':unittest.main()
