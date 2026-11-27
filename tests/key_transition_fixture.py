"""Exact source-link/metadata transition using real Catalog/start/worker offline."""
import copy
import json
import os
from pathlib import Path
import sys
import threading

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    root=Path(sys.argv[1]).resolve();root.mkdir(parents=True,exist_ok=True)
    config=root/'synthetic-config.json';config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':str(root)}));os.environ['CAMPUSKEEP_CONFIG']=str(config)

from interrupted_download_fixture import InterruptedFixture,fixture,RawStore,Catalog,version
from desktop_files import DesktopDownload
from test_rc41_workflows import Client,Transport


class LocalClient(Client):
    origin='https://canvas.invalid'


class HeldDownload(DesktopDownload):
    def __init__(self,owner):
        self.owner=owner;self.worker_starts=0;self.release=threading.Event()
        super().__init__(owner.daily.wb,owner.desktop,owner.directories)

    def run(self,entry,client=None,transport=None):
        self.worker_starts+=1
        if not self.release.wait(25):return  # Test daemon exits with isolated server.
        meta=copy.deepcopy(self.owner.metadata[entry['file_id']])
        body=self.owner.body
        super().run(entry,LocalClient(meta),Transport(body))


class KeyTransitionFixture(InterruptedFixture):
    def __init__(self,root):
        super().__init__(root)
        self.body=b'%PDF-1234567'
        self.link_id='9120'
        self.metadata[self.link_id]=dict(self.metadata[self.link_id],display_name='【合成】同名资料.pdf',size=len(self.body))
        self.metadata['9119']=dict(self.metadata['9119'],display_name='【合成】同名资料.pdf')
        raw=RawStore(self.root)
        raw.db.execute("DELETE FROM objects WHERE scope=? AND kind=? AND id=?",('course_4','files',self.link_id));raw.db.commit()
        raw.ingest('course_4','files',[self.metadata['9119']],'synthetic-sibling',observed_at='2026-10-30T12:00:00Z',complete=False)
        raw.ingest('course_4','assignments',[{'id':1002,'name':'【合成】来源链接',
            'description':'<a href="/courses/4/files/9120">【合成】同名资料.pdf</a>'}],
            'synthetic-exact-link',observed_at='2026-10-30T12:00:00Z',complete=False)
        raw.db.close()
        entry=next(f for f in Catalog(self.root,'https://canvas.invalid').entries if f['file_id']==self.link_id)
        assert entry['metadata_status']=='SOURCE_LINK_ONLY'
        self.target=entry['key'];self.link_key=self.target
        self.key_control=self.root/'key-transition-control.json';self.last_key_control=None
        state=self.download.state();state.update(status='interrupted',key=self.target)
        state['files'][self.target]={'status':'interrupted','message':'【合成】上次源链接获取中断'}
        self.download.save(state);self.download=HeldDownload(self)

    def controls(self):
        if hasattr(self,'key_control') and self.key_control.exists():
            value=json.loads(self.key_control.read_text())
            if value!=self.last_key_control:
                self.last_key_control=value
                mode=value['mode']
                if mode=='finish':self.download.release.set()
                elif mode in ('metadata','version'):
                    if mode=='version':self.metadata[self.link_id]=dict(self.metadata[self.link_id],updated_at='2026-11-03T12:00:00Z')
                    raw=RawStore(self.root);raw.ingest('course_4','files',[self.metadata[self.link_id]],'synthetic-upgrade',observed_at='2026-11-04T12:00:00Z',complete=False);raw.db.close()
                elif mode=='other-running':
                    sibling=next(f for f in Catalog(self.root,'https://canvas.invalid').entries if f['file_id']=='9119')
                    self.download.start({'action':'download_file','key':sibling['key'],'consent':True})
                else:raise ValueError('invalid_synthetic_key_control')
        # This fixture uses only key_transition controls, not hardcoded9099 completion.

    def state(self):
        value=super().state()
        entries=value['local_files']['entries']
        current=next((f for f in entries if f['file_id']==self.link_id),None)
        value['_qa_key']={'source_key':self.link_key,'current':copy.deepcopy(current),
            'same_name_keys':[f['key'] for f in entries if current and f['name']==current['name']],
            'worker_starts':self.download.worker_starts}
        return value


fixture.AstraFixture=KeyTransitionFixture
if __name__=='__main__':fixture.serve(sys.argv[1])
