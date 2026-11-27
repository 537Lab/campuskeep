"""N29: real missing -> same-ID restored observations with wall-clock evidence."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone

KEY='course_1/assignments/1006'
SCOPE='course_1'
KIND='assignments'
FIELDS='body,hash,last_seen,first_missing,state,reason'


def read_observation(root):
    from sync import Store
    from daily_automation import project_changes
    root=Path(root).resolve()
    active=json.loads((root/'n29-current-observation.json').read_text())
    marker=json.loads((root/active['marker']).read_text())
    phase=marker['phase']
    raw=(root/marker['raw_path']).resolve()
    assert raw.is_relative_to((root/'raw').resolve())
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==marker['source_version']
    assert json.loads(raw.read_text())==marker['returned_payload']
    assert datetime.fromisoformat(marker['wall_before'])<=datetime.fromisoformat(marker['at'])<=datetime.fromisoformat(marker['wall_after'])
    store=Store.__new__(Store)
    store.root=root
    store.db=sqlite3.connect('file:'+str(root/'history.sqlite3')+'?mode=ro',uri=True)
    try:
        target=list(store.db.execute('select '+FIELDS+' from objects where scope=? and kind=? and id=?',(SCOPE,KIND,'1006')).fetchone())
        events=list(store.db.execute('select event,before,after from changes where run=? and scope=? and kind=? and id=?',(marker['run'],SCOPE,KIND,'1006')))
        observations=list(store.db.execute('select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,c.complete from observations o join observation_times t using(run,scope,kind) join observation_coverage c using(run,scope,kind) order by t.observed_at'))
        binding=store.db.execute('select object_hash,snapshot_hash,receipt_hash from assignment_bindings where run=? and scope=? and kind=? and id=?',(marker['run'],SCOPE,KIND,'1006')).fetchone()
        objects=store.objects(SCOPE,KIND)
    finally:
        store.db.close()
    assert target==marker['target_after'] and target[:2]==marker['target_before'][:2]
    if phase=='missing':
        assert len(marker['returned_payload'])==1 and marker['returned_payload'][0]['id']==1015
        assert target[3]==marker['at'] and target[4:]==['missing','unknown']
        assert [event[0] for event in events]==['first_missing_unknown'] and events[0][2] is None
        assert binding is None and all(str(obj['id'])!='1006' for obj in objects)
        assert [row[5] for row in observations]==[1,1,1]
    else:
        previous=json.loads((root/'n29-missing-observation.json').read_text())
        assert phase=='restored' and marker['target_before']==previous['target_after']
        assert datetime.fromisoformat(marker['at'])>datetime.fromisoformat(previous['at'])
        assert target[2]==marker['at'] and target[3] is None and target[4:]==['visible','observed_in_successful_response']
        assert [event[0] for event in events]==['restored'] and events[0][1]==events[0][2]==target[0]
        assert list(binding)==[target[1],marker['source_version'],None]
        assert marker['source_version']!=previous['source_version']
        assert any(str(obj['id'])=='1006' for obj in objects)
        assert [row[5] for row in observations]==[1,1,1,1]
    seed=json.loads((root/'n24-seed-evidence.json').read_text())
    changes=[c for c in project_changes(root,set()) if c['key']==KEY]
    assert changes==seed['changes']
    index=root/'assistant_shared/STUDY_INDEX.json'
    assert hashlib.sha256(index.read_bytes()).hexdigest()==marker['index_sha256']
    item=next(item for item in json.loads(index.read_text())['items'] if item['key']==KEY)
    assert item['state']==target[4] and item['reason']==target[5] and item['first_missing']==target[3] and item['source_last_seen']==target[2]
    return {**marker,'target_current_row':target,'source_events':events,'observations':observations,'assignment_binding':list(binding) if binding else None,'canonical_object_ids':[str(obj['id']) for obj in objects],'target_history':changes,'typed_index_item':item}


def project_to_fixture(fixture,state):
    from workbench_store import Store as PersonalStore
    from student_state import project_tasks
    current=read_observation(fixture.root)
    row=next(row for row in PersonalStore.tasks(fixture.store) if row['key']==KEY)
    workbench=json.loads(json.dumps(row))
    projected=project_tasks(fixture.root,[row],fixture.store.task_states(),'https://canvas.invalid',clock=datetime.now(timezone.utc))[0]
    next(task for task in fixture.base['tasks'] if task['key']==KEY).update(projected)
    state['tasks']=fixture.tasks()
    state['n29_source_observation']={**current,'workbench_projection':workbench,'student_projection':projected}


def main():
    source,root,phase=Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),sys.argv[3]
    qa=Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve()
    assert root.parent==qa and root.is_dir() and source==Path(__file__).resolve().parents[1]
    config=Path(os.environ['CAMPUSKEEP_CONFIG']).resolve()
    assert config==qa.parent/'synthetic-config.json' and json.loads(config.read_text())['canvas_url']=='https://canvas.invalid'
    assert phase in ('missing','restored')
    sys.path.insert(0,str(source/'src'))
    from sync import Store
    seed=json.loads((root/'n24-seed-evidence.json').read_text())
    assert seed['key']==KEY
    matrix=json.loads((source/'tests/fixtures/astra/state-matrix.json').read_text())
    other=next(t for t in matrix['tasks'] if t['key']=='course_1/assignments/1015')
    other_payload={'id':1015,'name':other['title'],'description':'【合成N29】同scope真实返回的另一作业','html_url':other['source'],'due_at':other.get('source_due_at')}
    returned=[other_payload] if phase=='missing' else [seed['after_payload'],other_payload]
    wall_before=datetime.now(timezone.utc).isoformat()
    at=datetime.now(timezone.utc).isoformat()
    assert datetime.fromisoformat(at)>datetime.fromisoformat(seed['observations'][-1][4])
    if phase=='restored':
        previous=json.loads((root/'n29-missing-observation.json').read_text())
        assert datetime.fromisoformat(at)>datetime.fromisoformat(previous['at'])
    stamp='n29-'+phase
    store=Store(root)
    try:
        query='select '+FIELDS+' from objects where scope=? and kind=? and id=?'
        before=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        assert before[4]==('visible' if phase=='missing' else 'missing')
        store.ingest(SCOPE,KIND,returned,stamp,complete=True,observed_at=at)
        after=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        version=store.db.execute('select snapshot_hash from observations where run=? and scope=? and kind=?',(stamp,SCOPE,KIND)).fetchone()[0]
        canonical=store.db.execute('select id,body,hash,last_seen,first_missing,state,reason from objects where scope=? and kind=? order by id',(SCOPE,KIND)).fetchall()
        items=[]
        for oid,body,digest,seen,missing,status,reason in canonical:
            obj=json.loads(body)
            template=next(t for t in matrix['tasks'] if t['key']==f'{SCOPE}/assignments/{oid}')
            items.append({'key':f'{SCOPE}/assignments/{oid}','kind':KIND,'title':obj['name'],'text':obj.get('description',''),'course':str(template.get('course') or 'CS5187 合成测试'),'course_state':'available','enrollments':[{'enrollment_state':'active'}],'source_object_hash':digest,'source_last_seen':seen,'last_seen':seen,'state':status,'first_missing':missing,'reason':reason,'due_at':obj.get('due_at'),'source':obj['html_url'],'freshness':{},'test_data':True})
    finally:
        store.db.close()
    assert before[:2]==after[:2]
    data=json.dumps({'items':items,'courses':[],'decks':[],'source_health':[]},ensure_ascii=False,indent=2)+'\n'
    snapshot=root/('n29-'+phase+'-STUDY_INDEX.json')
    with snapshot.open('x') as f:
        f.write(data)
    index=root/'assistant_shared/STUDY_INDEX.json'
    assert index.exists()==(phase=='restored')
    pending=index.with_suffix('.n29-pending')
    with pending.open('x') as f:
        f.write(data)
    os.replace(pending,index)
    raw=root/'raw'/SCOPE/KIND/(version+'.json')
    wall_after=datetime.now(timezone.utc).isoformat()
    marker={'key':KEY,'phase':phase,'scope':SCOPE,'kind':KIND,'run':stamp,'complete':True,'at':at,'wall_before':wall_before,'wall_after':wall_after,'returned_payload':returned,'target_before':before,'target_after':after,'raw_path':str(raw.relative_to(root)),'source_version':version,'index_snapshot':snapshot.name,'index_sha256':hashlib.sha256(index.read_bytes()).hexdigest()}
    name='n29-'+phase+'-observation.json'
    with (root/name).open('x') as f:
        json.dump(marker,f,ensure_ascii=False,indent=2);f.write('\n')
    pending=root/'n29-current-observation.pending'
    with pending.open('x') as f:
        json.dump({'marker':name},f)
    os.replace(pending,root/'n29-current-observation.json')
    print(json.dumps(read_observation(root),ensure_ascii=False))


if __name__=='__main__':
    main()
