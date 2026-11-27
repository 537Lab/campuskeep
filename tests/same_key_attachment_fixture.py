"""Same exact-key attachment lifecycle with real Catalog and offline worker.

Only transfer client/body, source proof and student projection are synthetic.
No installed configuration, Canvas, credentials or OS opener is used.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import threading

if __name__ == '__main__':
    root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=True)
    config=root/'synthetic-config.json'
    config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':str(root)}))
    os.environ['CAMPUSKEEP_CONFIG']=str(config)

from detail_attachment_fixture import DetailAttachmentFixture,fixture,Catalog
from key_transition_fixture import RawStore,LocalClient,Transport
from desktop_files import DesktopDownload


class HeldSameKeyDownload(DesktopDownload):
    def __init__(self,owner):
        self.owner=owner;self.worker_starts=0;self.release=threading.Event()
        self.body=owner.body
        super().__init__(owner.daily.wb,owner.desktop,owner.directories)

    def run(self,entry,client=None,transport=None):
        self.worker_starts+=1
        if not self.release.wait(25):return
        meta=copy.deepcopy(self.owner.metadata[entry['file_id']])
        super().run(entry,LocalClient(meta),Transport(self.body))


class SameKeyAttachmentFixture(DetailAttachmentFixture):
    def __init__(self,root):
        super().__init__(root)
        kind=os.environ.get('CAMPUSKEEP_SAMEKEY_FILETYPE','pdf')
        if kind not in ('pdf','py'):raise ValueError('invalid_synthetic_file_type')
        self.metadata[self.link_id]=dict(self.metadata[self.link_id],filename='synthetic.'+kind,display_name='【合成】课堂资料.'+kind)
        raw=RawStore(self.root)
        raw.ingest('course_4','files',[self.metadata[self.link_id]],'same-key-start',observed_at='2026-11-04T12:00:00Z',complete=False)
        raw.db.close()
        entry=next(f for f in Catalog(self.root,'https://canvas.invalid').entries if f['file_id']==self.link_id)
        self.same_key=entry['key']
        self.same_control=self.root/'same-key-control.json';self.last_same_control=None
        state=self.download.state();state.update(status='interrupted',key=self.same_key)
        state['files'][self.same_key]={'status':'interrupted','message':'【合成】同key上次中断'}
        self.download.save(state);self.download=HeldSameKeyDownload(self)

    def controls(self):
        super().controls()
        if not hasattr(self,'same_control') or not self.same_control.exists():return
        value=json.loads(self.same_control.read_text())
        if value==self.last_same_control:return
        self.last_same_control=value
        if value['mode']=='cache-local':
            # Simulate an independently appearing local copy, not a transfer.
            meta=self.metadata[self.link_id];revision=__import__('local_files').version(meta)
            target=self.root/'courses/course_4/files'/self.link_id/revision/meta['filename']
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(self.body)
            raw=RawStore(self.root)
            raw.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?)',('course_4',self.link_id,revision,str(target),hashlib.sha256(self.body).hexdigest()))
            raw.db.commit();raw.db.close();return
        if value['mode'] not in ('success','failure'):raise ValueError('invalid_synthetic_completion')
        if value['mode']=='failure':self.download.body=b'%PDF-short'
        self.download.release.set()

    def state(self):
        value=super().state()
        if not hasattr(self,'same_key'):return value
        raw=RawStore(self.root)
        try:
            rows=raw.db.execute("SELECT * FROM objects WHERE kind!='files' ORDER BY scope,kind,id").fetchall()
            encoded=json.dumps([tuple(r) for r in rows],ensure_ascii=False,default=str)
        finally:raw.db.close()
        value['_qa_samekey']={'key':self.same_key,'worker_starts':self.download.worker_starts,'nonfile_raw_sha256':hashlib.sha256(encoded.encode()).hexdigest()}
        return value


fixture.AstraFixture=SameKeyAttachmentFixture
if __name__=='__main__':fixture.serve(sys.argv[1])
