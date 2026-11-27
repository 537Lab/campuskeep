"""Synthetic sync completion variant; no real connector or sync process."""
import copy
import json
from pathlib import Path
import sys
import source_expiry_fixture as expiry
import astra_fixture as fixture


class SyncCompletionFixture(expiry.SourceExpiryFixture):
    def __init__(self, root):
        super().__init__(root)
        self.notice={'key':'notice/course_4/announcements/901','scope':'course_4','course':'ML204',
                     'title':'【合成】同步后新公告','text':'【合成】仅测试本机观测状态推进。',
                     'read':False,'priority':{'important':True},'activity_kind':'new_announcement',
                     'activity_time':'2026-10-29T12:00:01+08:00','source_published_at':'2026-10-29T12:00:01+08:00',
                     'source':'https://canvas.invalid/courses/4/announcements/901'}

    def state(self):
        value=super().state()
        phase=self.root/'sync-phase.json'
        completed=phase.exists() and json.loads(phase.read_text())=='completed'
        value['desktop_sync'].update(status='idle' if completed else 'running',
                                     finished_at='2026-10-29T12:00:01+08:00' if completed else None)
        if completed:
            value['activities']=[copy.deepcopy(self.notice)]
            value['recent_changes']=[{'id':'synthetic-new-change','title':'【合成】来源变化'}]
            value['courses'][0]['course_name']='【合成】同步后课程名称'
        return value


fixture.AstraFixture=SyncCompletionFixture
if __name__=='__main__':
    fixture.serve(sys.argv[1])
