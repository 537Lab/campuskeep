"""Disposable local inventory bridge for offline browser regression only."""
import sys, json, time, datetime as dt, sqlite3, os
from pathlib import Path
from unittest.mock import patch
repo=Path(__file__).resolve().parents[1];sys.path.insert(0,str(repo/'src'))
import reminder_local_candidates as local, reminder_preferences as prefs
import reminder_export
root=Path(sys.argv[1]); mode=sys.argv[2]
assert root.parent==Path('/private/tmp') and root.name.startswith('campuskeep-real-ui-verifier-')
with patch('ui_preferences.base_dir',return_value=root):
 if mode=='init':
  now=time.time(); at=dt.datetime.fromtimestamp(now,dt.timezone.utc).isoformat()
  gen={'id':'independent-ui-generation','status':'success','at':at,'started_at':at,'valid_run_ids':['independent-ui-generation']}
  proof={'source_generation_id':gen['id'],'endpoint':'assignments','status':'current','confirmed_in_generation':True,'trust_status':'CURRENT',**{k:at for k in ('checked','last_success','observation_at','item_last_seen')}}
  index={'source_generation':dict(gen,verified=True),'items':[],'source_health':[],'courses':[]}
  (root/'assistant_shared').mkdir()
  with sqlite3.connect(root/'workbench.sqlite3') as db:
   db.executescript('CREATE TABLE task_state(key TEXT PRIMARY KEY,body TEXT,updated REAL);CREATE TABLE settings(key TEXT PRIMARY KEY,body TEXT);')
   for cid in ('71','72'):
    key='course_'+cid+'/assignments/4'
    index['courses'].append({'scope':'course_'+cid,'course_id':cid,'course_name':'Same course <img src=x onerror=alert(1)>','course':'SAME1001'})
    index['source_health'].append({'scope':'course_'+cid,'endpoint':'assignments','status':'ok','checked':at,'last_success':at})
    index['items'].append({'key':key,'kind':'assignments','title':'Verified local item '+cid,'text':'Submit required','assessment':{'points_possible':10},'last_seen':at,'source_confirmation':dict(proof),'submission_confirmation':dict(proof),'submission':{'workflow_state':'submitted' if cid=='71' else 'unsubmitted'},'enrollments':[{'enrollment_state':'active'}],'course_state':'available'})
    state={'native_enabled':True,'personal_due':now+86400,'personal_due_override':True}
    if cid=='72':state['status']='done'
    db.execute('INSERT INTO task_state VALUES(?,?,?)',(key,json.dumps(state),now))
   db.execute('INSERT INTO task_state VALUES(?,?,?)',('manual/private',json.dumps({'title':'Personal task','status':'todo','native_enabled':True,'due_epoch':now+3600}),now))
  (root/'SOURCE_GENERATION.json').write_text(json.dumps(gen));(root/'RUN_RESULT.json').write_text(json.dumps({'source_generation_id':gen['id'],'status':'success','at':at}));(root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index));result={'ok':True}
 elif mode=='save':result=prefs.save(json.load(sys.stdin))
 elif mode=='read':result=prefs.snapshot()
 elif mode=='plan':
  with patch('socket.socket',side_effect=AssertionError('NO NETWORK')),patch('subprocess.run',side_effect=AssertionError('NO PROCESS')):
   result=reminder_export.build(root,now=time.time())[0]
 elif mode=='corrupt':(root/'assistant_shared/STUDY_INDEX.json').write_text('[]');result={'ok':True}
 elif mode=='stale':
  data=json.loads((root/'assistant_shared/STUDY_INDEX.json').read_text()); at=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=7)).isoformat()
  for item in data['items']:
   item['last_seen']=at
   for name in ('source_confirmation','submission_confirmation'):
    for field in ('checked','last_success','observation_at','item_last_seen'):item[name][field]=at
  for health in data['source_health']:health.update(checked=at,last_success=at)
  data['source_generation']['at']=at;(root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(data))
  for name in ('SOURCE_GENERATION','RUN_RESULT'):
   p=root/(name+'.json');v=json.loads(p.read_text());v['at']=at;p.write_text(json.dumps(v))
  result={'ok':True}
 else:
  preferences=prefs.snapshot()
  with patch('socket.socket',side_effect=AssertionError('NO NETWORK')),patch('subprocess.run',side_effect=AssertionError('NO PROCESS')):
   result=local.inventory(root,preferences['values'],now=time.time())|{'preferences':preferences,'token':'independent-ui-token'}
 print(json.dumps(result))
