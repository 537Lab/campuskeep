"""Synthetic Today layout inputs; real projection/Store, never production data."""
import copy
from datetime import datetime, timezone
from pathlib import Path
import sys
import home_priority_fixture as hp
import astra_fixture as fixture

HIGH = ['course_3/assignments/1005', 'course_3/assignments/1008',
        'course_5/assignments/1010', 'course_4/assignments/1011',
        'course_5/assignments/1003', 'course_1/assignments/1006']
URGENT = 'course_4/assignments/99001'

class TodayPriorityFixture(hp.HomePriorityFixture):
    def __init__(self, root):
        super().__init__(root)
        def dated_task(number, when, title):
            task = copy.deepcopy(next(t for t in self.base['tasks'] if t['key'] == 'course_4/assignments/1002'))
            iso = datetime.fromtimestamp(when, timezone.utc).isoformat()
            task.update(id='SYNTHETIC-'+str(number), key='course_4/assignments/'+str(number),
                        title='【合成】'+title, status='todo', personal_status='todo',
                        personal_progress_explicit=False, personal_due=None, note='',
                        source='https://canvas.invalid/courses/4/assignments/'+str(number),
                        source_due=when, source_due_at=iso, due_epoch=when, due_at=iso,
                        home_preference='auto', local_files={'entries': []}, test_data=True)
            task['work_entry'] = {'original_text': '【合成测试】请在正式截止前提交实验报告 PDF。'}
            return task
        self.base['tasks'].append(dated_task(99001, self.base['now']+1800, '30分钟后正式截止 · 实验报告'))
        for index in range(6):
            task = copy.deepcopy(next(t for t in self.base['tasks'] if t['key'] == 'course_4/assignments/1011'))
            task.update(id='SYNTHETIC-FOCUS-'+str(index), key='course_4/assignments/'+str(99100+index),
                        title='【合成】额外阅读关注 '+str(index),
                        source='https://canvas.invalid/courses/4/assignments/'+str(99100+index),
                        home_preference='auto', test_data=True)
            self.base['tasks'].append(task)
        for key in HIGH:
            hp.production_action(self.daily.wb, {'action': 'task_home_priority', 'key': key, 'value': 'high'})
        mode = sys.argv[2] if len(sys.argv)>2 else 'standard'
        if mode == 'many-overdue':
            for index in range(10):
                self.base['tasks'].append(dated_task(99200+index, self.base['now']-86400-index*3600, '仍有来源义务的旧截止 '+str(index)))
        elif mode == 'future-only':
            for task in self.base['tasks']:
                if task.get('source_due_at') and task.get('deadline_actionable'):
                    when = self.base['now']+3*86400
                    task.update(source_due=when, source_due_at=datetime.fromtimestamp(when, timezone.utc).isoformat(), due_epoch=when, due_at=datetime.fromtimestamp(when, timezone.utc).isoformat())
                if task['key'] == URGENT:
                    task['title'] = '【合成】三天后正式截止 · 实验报告'
        elif mode == 'no-due':
            # Explicit synthetic observation: no task has a source deadline.
            for task in self.base['tasks']:
                if task['kind'] == 'canvas':
                    task.update(source_due=None, source_due_at=None, canvas_due_state='none')
        elif mode != 'standard':
            raise ValueError('unknown_synthetic_layout_mode')

fixture.AstraFixture = TodayPriorityFixture
if __name__ == '__main__':
    fixture.serve(sys.argv[1])
