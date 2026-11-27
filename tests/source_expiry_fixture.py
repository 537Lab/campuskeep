"""Synthetic clock fixture, actual submission()/project()/Store; no source transport."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import astra_fixture as fixture
from action_priority import project
from student_state import submission


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class SourceExpiryFixture(fixture.AstraFixture):
    def __init__(self, root):
        super().__init__(root)
        self.start = self.base['now']
        self.clock_file = self.root/'clock.json'
        self.clock_file.write_text(json.dumps(self.start))
        self.phase_file = self.root/'file-phase.json'
        self.phase_file.write_text(json.dumps('idle'))
        self.base['tasks'] = [next(t for t in self.base['tasks'] if t['key'] == 'course_4/assignments/1002')]
        self.base['activities'] = []
        self.base['recent_changes'] = []
        self.proof = {'verified': True, 'principal': 4242, 'state': 'present',
                      'observed_at': iso(self.start - 21590)}
        self.raw = {'id': 1002, 'due_at': self.base['tasks'][0]['source_due_at'],
                    'submission_types': ['online_upload'],
                    'submission': {'assignment_id': 1002, 'user_id': 4242, 'workflow_state': 'unsubmitted',
                                   'attempt': 0, 'submitted_at': None, 'missing': False, 'late': False}}
        files = [{'key': 'expiry-file-'+str(i), 'file_id': str(9000+i), 'scope': 'course_4',
                  'course': 'ML204', 'name': '【合成】资料-'+str(i)+'.pdf', 'size': 2048,
                  'folder_path': '合成目录', 'status': 'NOT_DOWNLOADED' if i == 40 else 'AVAILABLE',
                  'source': 'https://canvas.invalid/courses/4/files/'+str(9000+i)} for i in range(1, 121)]
        self.base['local_files']['entries'] = files
        self.base['tasks'][0]['local_files'] = {'entries': []}

    def tasks(self):
        now = json.loads(self.clock_file.read_text()) if hasattr(self, 'clock_file') else self.base['now']
        states = self.store.task_states()
        rows = copy.deepcopy(self.base['tasks'])
        for t in rows:
            local = states.get(t['key'], {})
            t.update(local)
            t['personal_progress_explicit'] = 'status' in local
            if hasattr(self, 'proof'):
                t['canvas_status'] = submission(self.raw, self.proof, now)
                t['source_current'] = t['canvas_status']['current']
                t['deadline_actionable'] = t['deadline_authoritative'] and t['source_current']
                t['date_observed_at'] = self.proof['observed_at']
            t.update(project(t, now, local))
            t['inbox_group'] = t['task_view']['legacy_group']
            t['bucket'] = t['inbox_group']
        return rows

    def action(self, body):
        if body.get('action') == 'download_file':
            if body.get('key') != 'expiry-file-40' or body.get('consent') is not True:
                raise ValueError('synthetic_download_consent_required')
            self.calls.append(copy.deepcopy(body))
            pending = self.phase_file.with_suffix('.pending')
            pending.write_text(json.dumps('running'))
            pending.replace(self.phase_file)
            return {'ok': True, 'simulated': True}
        return super().action(body)

    def state(self):
        value = super().state()
        phase = json.loads(self.phase_file.read_text())
        if phase != 'idle':
            for f in value['local_files']['entries']:
                if f['key'] == 'expiry-file-40':
                    f['status'] = 'AVAILABLE' if phase == 'available' else 'DOWNLOADING'
            value['file_download'] = {'status': 'running' if phase == 'running' else 'completed',
                                      'message': '【合成】获取中' if phase == 'running' else '【合成】已获取'}
        value['_qa_snapshot'] = {'saved_states': self.store.task_states(), 'source_raw': self.raw,
                                 'source_proof': self.proof}
        return value


fixture.AstraFixture = SourceExpiryFixture
if __name__ == '__main__':
    fixture.serve(sys.argv[1])
