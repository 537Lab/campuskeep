"""U2 readable fixed content on disposable state; providers never dispatch.

所有原文均虚构，使用实际 Portal / Store / Workbench 投影。
"""
import copy
import datetime as dt
import json
import os
from pathlib import Path
import secrets
import sys
from unittest.mock import patch
from preview_fixture import PreviewFixture
from u2_preview_seed import seed


class U2PreviewFixture(PreviewFixture):
    def __init__(self, repo, root):
        self.repo=Path(repo).resolve(); self.root=Path(root).resolve()
        if self.root.parent!=Path('/private/tmp') or not self.root.name.startswith('campuskeep-ui-preview-'):
            raise ValueError('preview_temp_root_required')
        self.root.chmod(0o700)
        self.tasks=self.root/'tasks'; self.settings_root=self.root/'settings'
        self.tasks.mkdir(mode=0o700); self.settings_root.mkdir(mode=0o700)
        self.calls=[]; self.credentials={}; self.token=secrets.token_urlsafe(32)
        self.config=self.settings_root/'config.json'
        self.config.write_text(json.dumps({'canvas_url':'https://canvas.example','data_root':str(self.tasks),'recordings_root':str(self.root/'recordings'),'timezone':'Asia/Shanghai','cloud_adapter':{'type':'disabled'}}))
        self.config.chmod(0o600);os.environ['CAMPUSKEEP_CONFIG']=str(self.config)
        sys.path.insert(0,str(self.repo/'src'))
        self.dataset=seed(self.repo,self.tasks)
        self.clock=dt.datetime.fromisoformat(self.dataset['clock']).timestamp()
        from workbench_server import Workbench
        self.workbench=Workbench(self.tasks,self.root/'recordings',self.root/'missing-native')
        self.store=self.workbench.store; self.integrations=self.workbench.integrations
        self.organizations={}
        from content_organizer import Organizer
        self.organizer=Organizer()

    def settings(self):
        value=super().settings()
        for kind in ('canvas','openai'):
            value['integrations'][kind]['writable']=False
            value['integrations'][kind]['note']='本轮仅演示内容；账户和付费模型配置未开放。 / Content demo only.'
        value['integration_configuration_writable']=False
        return value

    def credential(self,payload):
        raise ValueError('u2_preview_credentials_disabled')

    def state(self):
        with patch('workbench_store.time.time',return_value=self.clock), patch('workbench_server.canvas_url',return_value='https://canvas.example'), patch.object(self.workbench,'recordings_snapshot',return_value={'rows':[],'error':None,'state':'ready'}):
            value=self.workbench.overview()
        value['token']=self.token
        # A single demo banner owns the data disclosure. No per-card synthetic title.
        value['preview_demo']={'synthetic':True,'providers':'DISABLED','native':'DISABLED','scope':'U2 fixed fictional course content','clock':self.dataset['clock']}
        enabled=self.preferences()['values'].get('ai_announcement_enabled',False)
        for row in value.get('news_timeline',[]):
            if enabled and row['key'] in self.organizations:
                source={'title':row.get('original_title',row.get('title','')),'body':row.get('text','')}
                from content_organizer import content_hash
                envelope=self.organizations[row['key']]
                if envelope.get('content_hash')==content_hash(source):row['ai_organization']=copy.deepcopy(envelope)
        return value

    def organize(self, payload):
        if not isinstance(payload,dict) or set(payload)!={'key','operation'} or payload['operation'] not in ('generate','retry'):
            raise ValueError('preview_invalid_organization')
        enabled=self.preferences()['values'].get('ai_announcement_enabled',False)
        rows=self.state()['news_timeline']
        row=next((r for r in rows if r['key']==payload['key'] and r['kind']=='announcements'),None)
        if row is None:raise ValueError('preview_announcement_not_found')
        envelope=self.organizer.organize({'title':row.get('original_title',row.get('title','')),'body':row.get('text','')},enabled=enabled,requested=True,retry=payload['operation']=='retry')
        self.organizations[row['key']]=envelope
        self.calls.append({'action':'organize','mode':'offline_simulation','key':row['key'],'status':envelope['status']})
        return dict(envelope,key=row['key'])

    def action(self, body):
        if isinstance(body,dict) and body.get('action')=='read_news':
            ids=body.get('ids',[body.get('key')]); allowed={e for r in self.state()['news_timeline'] for e in r.get('event_ids',[])}
            if not isinstance(ids,list) or not ids or any(i not in allowed for i in ids):raise ValueError('preview_invalid_read')
            self.store.set_setting('seen_news',sorted(set(self.store.setting('seen_news',[]))|set(ids)))
            return {'ok':True,'scope':'synthetic_read_state_only'}
        if isinstance(body,dict) and body.get('action') in ('open_local_file','reveal_local_file','copy_local_file'):
            if set(body)!={'action','key'} or not isinstance(body.get('key'),str):raise ValueError('preview_invalid_file_action')
            from local_files import Catalog
            # Actual exact-ID/path/hash resolver; the OS action is explicitly simulated.
            path=Catalog(self.tasks,'https://canvas.example').resolve(body['key'])
            self.calls.append({'action':body['action'],'key':body['key'],'mode':'verified_file_simulation'})
            return {'ok':True,'status':'SIMULATED_VERIFIED_FILE','simulated':True,'name':path.name,'note':'已核验演示文件；系统打开操作仅为模拟。 / Demo file verified; OS action simulated.'}
        return super().action(body)
