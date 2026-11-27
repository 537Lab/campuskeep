"""ADR-01 / synthetic same-input Astra matrix; never reads user data."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from action_priority import project

NOW = 1793246400

class PersonalDone(unittest.TestCase):
    def test_done_does_not_resolve_submission(self):
        task = dict(kind='canvas', status='done', source_due=NOW+3600,
                    deadline_authoritative=True,
                    canvas_status=dict(state='unsubmitted', current=True, received=False))
        before = copy.deepcopy(task)
        result = project(task, NOW)
        self.assertNotEqual(result['action_class'], 'complete')
        self.assertEqual(task, before)

    def test_exact_twenty_case_matrix(self):
        fixture = json.loads((Path(__file__).parent/'fixtures/astra/state-matrix.json').read_text(encoding="utf-8"))
        expected = dict(zip('ABCDEFGHIJKLMNOPQRST', [
            'all','pending','verify','verify','pending','pending','history','pending','pending','pending',
            'pending','verify','verify','all','all','pending','all','verify','pending','verify']))
        labels = dict(zip('ABCDEFGHIJKLMNOPQRST', [
            '已提交','未提交','提交状态未知','待核对 · 上次未提交','无需在线提交','未提交',
            '待核对 · 上次未提交','已提交','要求重交','未提交','无需在线提交','提交状态未知',
            '需在外部平台核对','有评分记录','已提交记录','个人任务','已豁免',
            '待核对 · 上次未提交','未提交','提交状态未知']))
        self.assertEqual(len(fixture['tasks']),20)
        for task in fixture['tasks']:
            with self.subTest(case=task['id']):
                before=copy.deepcopy(task)
                v=project(task,fixture['now'])['task_view']
                self.assertEqual(v['primary'],expected[task['id']])
                self.assertEqual(v['canvas_label'],labels[task['id']])
                self.assertEqual(task,before)
                if task['id'] in ('F','T','I'):
                    self.assertFalse(v['source_resolved'])
                    self.assertFalse(v['strike_title'])

    def test_archive_retains_choice_and_exposes_unresolved_obligation(self):
        row=dict(kind='canvas',status='archived',source_due=NOW+100,deadline_authoritative=True,
                 canvas_status=dict(state='unsubmitted',current=True,received=False))
        v=project(row,NOW)['task_view']
        self.assertEqual(v['primary'],'history')
        self.assertTrue(v['archived_unresolved'])
        self.assertTrue(v['pending'])
        self.assertEqual(row['status'],'archived')

    def test_current_negative_cannot_age_into_resolved_history(self):
        row=dict(kind='canvas',status='done',source_due=NOW-40*86400,deadline_authoritative=True,
                 canvas_status=dict(state='unsubmitted',current=True,received=False))
        result=project(row,NOW)
        self.assertNotIn(result['action_class'],('complete','historical'))
        self.assertTrue(result['task_view']['source_obligation'])

    def test_personal_done_with_target_does_not_reopen_study_plan(self):
        row=dict(kind='canvas',status='done',personal_due=NOW+100,
                 canvas_status=dict(state='submitted',current=True,received=True,resolved=True))
        self.assertFalse(project(row,NOW)['personal_work_remaining'])

    def test_legacy_classification_consumes_projection(self):
        from student_state import classify
        row=dict(kind='canvas',status='done',source_due=NOW+100,deadline_authoritative=True,
                 canvas_status=dict(state='unknown',current=True))
        self.assertEqual(classify(row,NOW),'needs')

    def test_done_keeps_saved_target_but_does_not_reactivate_personal_work(self):
        s=json.loads((Path(__file__).parent/'fixtures/astra/state-matrix.json').read_text(encoding="utf-8"))
        for case in ('F','T'):
            row=copy.deepcopy(next(t for t in s['tasks'] if t['id']==case))
            row['personal_due']=s['now']-3600
            result=project(row,s['now'])
            self.assertNotEqual(result['action_scope'],'personal_plan')
            self.assertNotEqual(result['action_label'],'个人目标已过')
            self.assertFalse(result['task_view']['personal_remaining'])
            self.assertEqual(row['personal_due'],s['now']-3600)

    def test_grade_only_personal_plan_cannot_invent_receipt(self):
        s=json.loads((Path(__file__).parent/'fixtures/astra/state-matrix.json').read_text(encoding="utf-8"))
        row=copy.deepcopy(next(t for t in s['tasks'] if t['id']=='N'))
        row['personal_due']=s['now']+3600
        result=project(row,s['now'])
        self.assertNotIn('已有提交记录',result['action_summary'])
        self.assertIn('评分记录',result['action_summary'])
        self.assertFalse(result['task_view']['received'])

if __name__ == '__main__': unittest.main()
