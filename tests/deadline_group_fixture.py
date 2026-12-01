"""Deadline display variants; actual project()/Store, never real source data."""
import copy
from datetime import datetime, timedelta, timezone
import sys
import astra_fixture as fixture

# 产品投影和前端均可能读取这些来源日期别名，不能继承模板回退值。
DEADLINE_ALIASES = ('source_due_at', 'recorded_source_due_at', 'source_due', 'due_at', 'due_epoch')


def iso(when):
    return datetime.fromtimestamp(when, timezone.utc).isoformat()


class DeadlineGroupFixture(fixture.AstraFixture):
    def __init__(self, root):
        super().__init__(root)
        template = copy.deepcopy(next(t for t in self.base['tasks'] if t['key'] == 'course_4/assignments/1002'))
        mode = sys.argv[2] if len(sys.argv) > 2 else 'mixed'
        if len(sys.argv) > 3:
            self.base['now'] = datetime.fromisoformat(sys.argv[3]).timestamp()
        now = self.base['now']
        self.base['tasks'] = []
        self.base['activities'] = []
        self.base['local_files']['entries'] = []
        self.base['workspace_preferences']['home_cards'] = []

        def add(name, seconds=1800, **changes):
            task = copy.deepcopy(template)
            when = now + seconds
            task.update(id=name, key='course_4/assignments/group-' + name, title='【合成】' + name,
                        status='todo', personal_status='todo', personal_due=None, personal_progress_explicit=False,
                        note='', home_preference='auto', source_due_at=iso(when), source_due=when,
                        due_at=iso(when), due_epoch=when, source_lock_at=None, source_unlock_at=None,
                        source='https://canvas.invalid/courses/4/assignments/group-' + name,
                        local_files={'entries': []}, work_entry={'original_text': '【合成】按来源要求提交 PDF。'})
            task['canvas_status']['observed_at'] = iso(now - 1200)
            if 'source_due_at' in changes or 'source_due' in changes:
                for alias in DEADLINE_ALIASES:
                    task[alias] = None
            task.update(changes)
            self.base['tasks'].append(task)
            return task

        if mode == 'mixed':
            for name, seconds in [('past-old', -86400), ('next', 1800), ('past-recent', -60), ('later', 3 * 86400)]:
                add(name, seconds)
        elif mode in ('future', 'past'):
            for name, seconds in [('first', 60), ('second', 1800)]:
                add(name, seconds if mode == 'future' else -seconds)
        elif mode == 'empty':
            add('no-date', source_due_at=None, source_due=None, canvas_due_state='none')
        elif mode == 'boundary':
            for name, seconds in [('past-1ms', -.001), ('now-a', 0), ('now-b', 0), ('next-1ms', .001),
                                  ('upper', 7 * 86400), ('over-upper', 7 * 86400 + .001)]:
                add(name, seconds)
            # Same instant, different offset: sorting must not compare ISO text.
            self.base['tasks'][2]['source_due_at'] = datetime.fromtimestamp(now, timezone.utc).astimezone(
                timezone(timedelta(hours=-4))).isoformat()
            add('null-date', source_due_at=None, source_due=None, canvas_due_state='none')
            add('invalid-date', source_due_at='not-an-instant', source_due=None)
            missing = add('missing-date', source_due=None)
            del missing['source_due_at']
        elif mode == 'clock-calendar':
            add('tomorrow-plan', 3600, personal_due=now + 18 * 3600 + .001)
        elif mode == 'clock-window':
            add('closing', 3600, source_lock_at=now + 60, source_lock_known=True, source_locked_for_user=False)
            add('opening', 3600, source_unlock_at=now + 60)
            add('window-unknown', 3600, source_lock_known=False, source_locked_for_user=None)
        elif mode == 'authority':
            def submission(name, **fields):
                task = add(name)
                task['canvas_status'].update(fields)
                return task
            submission('submitted-review', state='submitted', received=True, resolved=True)['status'] = 'doing'
            submission('graded-no-receipt', state='graded', received=False, resolved=True)
            submission('redo', state='graded', received=True, resolved=False, needs_resubmission=True)
            submission('unknown', state='unknown')
            submission('external', state='external', submission_types=['external_tool'])
            submission('no-online', state='no_online', submission_types=['on_paper'])
            submission('stale-redo', state='graded', received=True, resolved=False,
                       needs_resubmission=True, current=False)
            add('done-unsubmitted', status='done', personal_progress_explicit=True)
            add('archived-unsubmitted', status='archived')
            add('closed', source_lock_at=now - 1, source_locked_for_user=True)
            add('scheduled', source_unlock_at=now + 900)
            add('acceptance-unknown', -60, source_lock_known=False, source_locked_for_user=None)
            for name, age in [('fresh-limit', 21600), ('stale-limit', 21601), ('future-tolerance', -300), ('too-future', -301)]:
                submission(name, observed_at=iso(now - age))
            add('date-unproven', deadline_authoritative=False, deadline_actionable=False)
            for name in ('auto', 'normal', 'high', 'hidden'):
                add('preference-' + name, home_preference=name, personal_due=now - 3600)
            add('personal-target-later', -120, personal_due=now + 86400)
        else:
            raise ValueError('unknown_deadline_group_fixture')


fixture.AstraFixture = DeadlineGroupFixture
if __name__ == '__main__':
    fixture.serve(sys.argv[1])
