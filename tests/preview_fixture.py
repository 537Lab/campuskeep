"""One disposable, synthetic UI fixture. Never opens user config or integrations."""
import copy
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
from unittest.mock import patch

class PreviewFixture:
    def __init__(self,repo,root):
        self.repo=Path(repo).resolve();self.root=Path(root).resolve()
        if self.root.parent!=Path('/private/tmp') or not self.root.name.startswith('campuskeep-ui-preview-'):
            raise ValueError('preview_temp_root_required')
        self.root.mkdir(exist_ok=True,mode=0o700);self.root.chmod(0o700)
        self.tasks=self.root/'tasks';self.files=self.root/'files';self.settings_root=self.root/'settings'
        self.settings_root.mkdir(mode=0o700)
        self.calls=[];self.credentials={};self.token=secrets.token_urlsafe(32)
        self.template=self._bridge('tasks_browser_bridge.py',self.tasks,'init')
        self.file_snapshot=self._bridge('file_navigation_browser_bridge.py',self.files,'init')
        # Actual Store.tasks() does not append the bridge's designated fake authority row.
        self.config=self.settings_root/'config.json'
        self.config.write_text(json.dumps({'canvas_url':'https://canvas.example.edu','data_root':str(self.tasks/'data'),'recordings_root':str(self.root/'recordings'),'canvas_budget_seconds':5400,'timezone':'Asia/Shanghai','cloud_adapter':{'type':'disabled'}}));self.config.chmod(0o600)
        os.environ['CAMPUSKEEP_CONFIG']=str(self.config)
        sys.path.insert(0,str(self.repo/'src'))
        from integration_settings import Settings
        from workbench_store import Store
        self.integrations=Settings(self.config,self.settings_root/'translation_config.json')
        self.store=Store(self.tasks/'data')
        self.template['tasks']=self.store.tasks()
        if any(t.get('key')=='synthetic/designated' for t in self.template['tasks']):raise AssertionError('fake authority row')
        # Explicitly no true effective Canvas deadline may be advertised in this demo.
        if any(t.get('deadline_authoritative') and t.get('due_basis')=='effective_user_due' for t in self.template['tasks']):raise AssertionError('unexpected effective authority')
        for key,title in [('manual/early','今天整理学习笔记'),('manual/late','完成个人复习规划'),('manual/undated','准备下次课堂问题')]:
            state=self.store.task_states()[key];state.update(title=title,note='只使用合成演示资料。');self.store.save_state(key,state)

    def _bridge(self,name,root,mode,payload=None):
        return json.loads(subprocess.check_output([sys.executable,'-B',str(self.repo/'tests'/name),str(root),mode],input=json.dumps(payload).encode() if payload else None))

    def state(self):
        value=copy.deepcopy(self.template);value['token']=self.token;value['tasks']=self.store.tasks();value['local_files']=copy.deepcopy(self.file_snapshot['local_files']);value['courses']=copy.deepcopy(self.file_snapshot.get('courses',value['courses']))
        value['news']=[];value['announcements']=[];value['lectures']=[];value['jobs']=[];value['native_available']=False;value['reminders']={'status':'unknown'}
        value['preview_demo']={'synthetic':True,'native':'MOCKED','providers':'DISABLED','scope':'Tasks, Settings, Files only'}
        return value

    def settings(self):
        from module_registry import settings_snapshot
        import ui_preferences
        with patch('ui_preferences.base_dir',return_value=self.settings_root/'preferences'):
            return settings_snapshot(self.config,self.integrations.translation,self.root/'missing-native')|{'token':self.token,'preferences':ui_preferences.snapshot(),'integrations':self.integrations.snapshot(),'module_catalog_read_only':True,'integration_configuration_writable':True}

    def preferences(self,payload=None):
        import ui_preferences
        with patch('ui_preferences.base_dir',return_value=self.settings_root/'preferences'):
            return ui_preferences.save(payload) if payload is not None else ui_preferences.snapshot()

    def credential(self,payload):
        # Existing validation and fixed-service mapping run, only the native boundary is mocked.
        def save(_secret,service):self.credentials[service]=True
        def metadata(service):return {'status':'present' if self.credentials.get(service) else 'missing'}
        with patch('keychain_setup.save',side_effect=save),patch('keychain_setup.inspect_credential',side_effect=metadata),patch('keychain_setup.read',side_effect=AssertionError('preview_no_secret_read')):
            result=self.integrations.credential(payload)
        self.calls.append({'kind':payload['kind'],'operation':payload['operation']})
        return result

    def action(self,body):
        if not isinstance(body,dict):raise ValueError('preview_invalid_action')
        action=body.get('action');key=body.get('key')
        if action=='task':
            patch_value=body.get('patch')
            if key not in {t['key'] for t in self.store.tasks()} or not isinstance(patch_value,dict) or set(patch_value)-{'status','note','personal_due'}:raise ValueError('preview_action_not_allowed')
            if 'status' in patch_value and patch_value['status'] not in ('todo','doing','done'):raise ValueError('preview_invalid_action')
            if 'note' in patch_value and (not isinstance(patch_value['note'],str) or len(patch_value['note'])>16000):raise ValueError('preview_invalid_action')
            if 'personal_due' in patch_value and patch_value['personal_due'] is not None and (type(patch_value['personal_due']) not in (int,float) or not math.isfinite(patch_value['personal_due'])):raise ValueError('preview_invalid_action')
            self.store.edit_task(key,patch_value);return {'ok':True,'scope':'synthetic_personal_only'}
        if action=='add_task':
            if set(body)-{'action','title','course','due_at','source','note'} or not isinstance(body.get('title'),str) or not body['title'].strip():raise ValueError('preview_invalid_action')
            key=self.store.add_task(body);self.store.edit_task(key,{'native_enabled':False});return {'key':key,'scope':'synthetic_personal_only'}
        if action in ('open_local_file','reveal_local_file','copy_local_file'):
            # Run the established exact-key safe resolver, whose native invocation is mocked by the bridge.
            result=self._bridge('file_navigation_browser_bridge.py',self.files,'action',body)
            if result.get('error'):raise ValueError('preview_file_action_unavailable')
            commands=result.get('mocked_native_commands',[])
            self.calls.append({'action':action,'key':key,'mocked_commands':len(commands)})
            return result.get('value',result)
        raise ValueError('preview_action_not_allowed')
