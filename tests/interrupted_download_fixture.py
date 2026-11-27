"""Real Catalog + DesktopDownload state/start/restart; synthetic transfer only."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    data=Path(sys.argv[1]).resolve();data.mkdir(parents=True,exist_ok=True)
    config=data/'synthetic-config.json'
    config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_root':str(data)}))
    os.environ['CAMPUSKEEP_CONFIG']=str(config)

import astra_fixture as fixture
from source_expiry_fixture import SourceExpiryFixture
from desktop_files import DesktopDownload
from local_files import Catalog, version
from sync import Store as RawStore

PDF=b'%PDF-1.4\n% synthetic offline fixture\n%%EOF\n'


class OfflineDownload(DesktopDownload):
    def run(self,entry,client=None,transport=None):
        # The real start/guard persists running; no client, credentials or transport.
        self.worker_starts+=1


class InterruptedFixture(SourceExpiryFixture):
    def __init__(self,root):
        super().__init__(root)
        self.control=self.root/'download-control.json'
        self.last_control=None
        self.opened=[]
        self.metadata={}
        self.base['application']['channel']='beta'
        raw=RawStore(self.root)
        for i in range(1,121):
            fid=9000+i
            meta={'id':fid,'course_id':4,'filename':'synthetic-'+str(i)+'.pdf',
                  'display_name':'【合成】同名资料.pdf' if i in (98,99,100) else '【合成】资料-'+str(i)+'.pdf',
                  'size':len(PDF),'updated_at':'2026-10-29T12:00:00Z',
                  'url':'https://canvas.invalid/courses/4/files/'+str(fid)+'/download'}
            self.metadata[str(fid)]=meta
        raw.ingest('course_4','files',list(self.metadata.values()),'synthetic-interrupted',
                   observed_at='2026-10-29T12:00:00Z',complete=True)
        raw.db.close()
        self.cache('9096')
        catalog=Catalog(self.root,'https://canvas.invalid')
        assert catalog.status=='READY'
        keys={e['file_id']:e['key'] for e in catalog.entries}
        self.target=keys['9099']
        self.cached=keys['9096']
        self.failed=keys['9098']
        self.never=keys['9100']
        self.desktop=SimpleNamespace(config={'canvas_url':'https://canvas.invalid'},
                                     state=lambda:{'status':'idle','course_scope':[4]})
        self.directories=SimpleNamespace(state=lambda:{'status':'idle'})
        seed={'status':'running','key':self.target,'requests':0,'bytes':0,
              'files':{self.target:{'status':'running','message':'【合成】上次获取中'},
                       self.cached:{'status':'interrupted','message':'【合成】历史中断，已有缓存'},
                       self.failed:{'status':'failed','message':'【合成】传输失败'}}}
        (self.root/'DESKTOP_DOWNLOAD.json').write_text(json.dumps(seed))
        self.restart()

    def restart(self):
        count=getattr(getattr(self,'download',None),'worker_starts',0)
        self.download=OfflineDownload(self.daily.wb,self.desktop,self.directories)
        self.download.worker_starts=count

    def cache(self,fid):
        meta=self.metadata[fid];revision=version(meta)
        path=self.root/'courses/course_4/files'/fid/revision/meta['filename']
        path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(PDF)
        raw=RawStore(self.root)
        raw.db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?)',
                       ('course_4',fid,revision,str(path),hashlib.sha256(PDF).hexdigest()))
        raw.db.commit();raw.db.close()

    def controls(self):
        if not self.control.exists():return
        value=json.loads(self.control.read_text())
        if value==self.last_control:return
        self.last_control=copy.deepcopy(value)
        mode=value['mode']
        if mode=='restart':self.restart();return
        if mode=='cached':self.cache('9099');return
        if mode=='rotate':
            meta=self.metadata['9099']=dict(self.metadata['9099'],updated_at='2026-10-29T12:01:00Z')
            raw=RawStore(self.root)
            raw.ingest('course_4','files',[meta],'synthetic-rotation',observed_at='2026-10-29T12:01:00Z',complete=False)
            raw.db.close();return
        state=self.download.state()
        if mode not in ('success','failed') or state['status']!='running':raise ValueError('invalid_synthetic_completion')
        state.update(status='success' if mode=='success' else 'failed',message='【合成】已保存' if mode=='success' else '【合成】获取失败，需重新确认')
        state['files'][state['key']].update(status=state['status'],message=state['message'])
        if mode=='success':self.cache('9099')
        self.download.save(state)

    def state(self):
        self.controls()
        value=super().state()
        value['local_files']=Catalog(self.root,'https://canvas.invalid').view()
        value['file_download']=self.download.state()
        value['_qa_download']={'worker_starts':self.download.worker_starts,'opened':copy.deepcopy(self.opened),
                               'target':self.target,'cached':self.cached,'failed':self.failed,'never':self.never,
                               'transfer':'synthetic-only; real start/guard/state and Catalog'}
        return value

    def action(self,body):
        self.controls()
        action=body.get('action')
        if action=='download_file':
            self.calls.append(copy.deepcopy(body))
            return self.download.start(body)
        if action in ('open_local_file','reveal_local_file'):
            self.calls.append(copy.deepcopy(body))
            with Catalog(self.root,'https://canvas.invalid').open_verified(body['key']) as opened:
                content=opened.stream.read()
            self.opened.append({'key':body['key'],'sha256':hashlib.sha256(content).hexdigest()})
            return {'ok':True,'simulated_os_handoff':True}
        return super().action(body)


fixture.AstraFixture=InterruptedFixture
if __name__=='__main__':
    if len(sys.argv)>2 and sys.argv[2]=='--recover-only':
        wb=SimpleNamespace(root=Path(sys.argv[1]).resolve())
        downloader=OfflineDownload(wb,None,None)
        print(json.dumps({'state':downloader.state(),'worker_starts':0,'recovery_only':True}))
    else:fixture.serve(sys.argv[1])
