"""Synthetic visible grades through real submission()/project()/Store."""
import copy
from datetime import datetime, timezone
import sys
import json
import astra_fixture as fixture
from student_state import submission


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


class GradeRecordFixture(fixture.AstraFixture):
    def __init__(self, root):
        super().__init__(root)
        template = copy.deepcopy(next(t for t in self.base['tasks'] if t['key']=='course_4/assignments/1002'))
        self.base['tasks'] = []
        self.base['activities'] = []
        self.base['recent_changes'] = []
        self.base['local_files']['entries'] = []
        self.grade_inputs={}
        self.clock_file=self.root/'grade-clock.json'
        self.clock_file.write_text(json.dumps(self.base['now']))
        self.visibility_file=self.root/'grade-visibility.json'
        self.visibility_file.write_text(json.dumps('visible'))
        for i, (name, score, grade) in enumerate((('zero',0,'0'),('letter',None,'B+'),('null-text',None,'null'),
                ('not-returned',None,None),('mismatch',999,'A+'),('historical',74,'B'),
                ('escaped',None,'B+ <img src=x onerror=alert(1)>'))):
            t = copy.deepcopy(template)
            oid = 7000+i
            raw = {'id':oid,'submission_types':['online_upload'],
                   'submission':{'assignment_id':oid,'user_id':4243 if name=='mismatch' else 4242,
                                 'workflow_state':'graded','submitted_at':iso(self.base['now']-7200),
                                 'submission_type':'online_upload','score':score,'grade':grade,'attempt':1}}
            proof = {'verified':True,'principal':4242,'state':'present',
                     'observed_at':iso(self.base['now']-(21601 if name=='historical' else 1200))}
            t.update(id=name,key='course_4/assignments/grade-'+name,title='【合成评分】'+name,
                     status='todo',personal_status='todo',personal_due=None,personal_progress_explicit=False,
                     note='',home_preference='auto',local_files={'entries':[]},
                     source='https://canvas.invalid/courses/4/assignments/'+str(oid))
            self.grade_inputs[t['key']]={'raw':copy.deepcopy(raw),'proof':copy.deepcopy(proof)}
            t['canvas_status'] = submission(raw,proof,self.base['now'])
            t['source_current'] = t['canvas_status']['current']
            t['deadline_actionable'] = t['deadline_authoritative'] and t['source_current']
            self.base['tasks'].append(t)
            self.store.save_state(t['key'],{'note':'','personal_due':None,'reminder_offset':'off'},event='synthetic_seed')

    def tasks(self):
        if hasattr(self,'grade_inputs'):
            now=json.loads(self.clock_file.read_text())
            self.base['now']=now
            withdrawn=json.loads(self.visibility_file.read_text())=='withdrawn'
            for t in self.base['tasks']:
                entry=self.grade_inputs[t['key']]
                raw,proof=copy.deepcopy(entry['raw']),copy.deepcopy(entry['proof'])
                if withdrawn and t['id']=='zero':
                    raw['submission'].update(score=None,grade=None)
                    proof['observed_at']=iso(now)
                t['canvas_status']=submission(raw,proof,now)
                t['source_current']=t['canvas_status']['current']
                t['deadline_actionable']=t['deadline_authoritative'] and t['source_current']
        return super().tasks()

    def state(self):
        value=super().state()
        value['_qa_grade']={'states':self.store.task_states(),
                            'sources':{t['key']:copy.deepcopy(t['canvas_status']) for t in self.base['tasks']}}
        return value


fixture.AstraFixture=GradeRecordFixture
if __name__=='__main__':
    fixture.serve(sys.argv[1])
