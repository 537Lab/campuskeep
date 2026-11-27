"""N28: one complete observation, real unknown-missing and known-deleted states."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timedelta

KEY='course_1/assignments/1006'
SCOPE='course_1'
KIND='assignments'


def read_observation(root):
    from daily_automation import project_changes
    root=Path(root).resolve()
    marker=json.loads((root/'n28-complete-observation.json').read_text())
    raw=(root/marker['raw_path']).resolve()
    assert raw.is_relative_to((root/'raw').resolve())
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==marker['source_version']
    payload=json.loads(raw.read_text())
    assert payload==marker['returned_payload'] and len(payload)==1
    assert payload[0]['id']==1015 and payload[0]['workflow_state']=='deleted'
    assert all(str(row['id'])!='1006' for row in payload)
    with sqlite3.connect('file:'+str(root/'history.sqlite3')+'?mode=ro',uri=True) as db:
        columns='body,hash,last_seen,first_missing,state,reason'
        target=list(db.execute('select '+columns+' from objects where scope=? and kind=? and id=?',(SCOPE,KIND,'1006')).fetchone())
        control=list(db.execute('select '+columns+' from objects where scope=? and kind=? and id=?',(SCOPE,KIND,'1015')).fetchone())
        events=list(db.execute('select id,event,before,after from changes where run=? and scope=? and kind=? order by id',('n28-complete',SCOPE,KIND)))
        observations=list(db.execute('select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,c.complete from observations o join observation_times t using(run,scope,kind) join observation_coverage c using(run,scope,kind) order by t.observed_at'))
    assert target==marker['target_after'] and target[:3]==marker['target_before'][:3]
    assert target[3]==marker['at'] and target[4:] == ['missing','unknown']
    assert control[3] is None and control[4:]==['deleted','api_workflow_state_deleted']
    assert [e[1] for e in events if e[0]=='1006']==['first_missing_unknown']
    assert next(e for e in events if e[0]=='1006')[3] is None
    assert [row[5] for row in observations]==[1,1,1]
    seed=json.loads((root/'n24-seed-evidence.json').read_text())
    changes=project_changes(root,set())
    target_history=[c for c in changes if c['key']==KEY]
    assert target_history==seed['changes']
    index=json.loads((root/'assistant_shared/STUDY_INDEX.json').read_text())
    item=next(item for item in index['items'] if item['key']==KEY)
    assert item['state']=='missing' and item['first_missing']==target[3] and item['reason']=='unknown'
    return {**marker,'observations':observations,'target_current_row':target,'deleted_control_row':control,'source_events':events,'target_history':target_history,'typed_index_item':item}


def project_to_fixture(fixture,state):
    """Use the real typed-index, personal-task and requester-state consumers."""
    from workbench_store import Store as PersonalStore
    from student_state import project_tasks
    current=read_observation(fixture.root)
    rows=PersonalStore.tasks(fixture.store)
    raw_row=next(row for row in rows if row['key']==KEY)
    # Preserve both real stages in evidence; neither reader is replaced by a stub.
    index_projection=json.loads(json.dumps(raw_row))
    projected=project_tasks(fixture.root,[raw_row],fixture.store.task_states(),'https://canvas.invalid',clock=fixture.base['now'])[0]
    task=next(task for task in fixture.base['tasks'] if task['key']==KEY)
    task.update(projected)
    state['tasks']=fixture.tasks()
    state['n28_missing_observation']={**current,'workbench_projection':index_projection,'student_projection':projected}


def main():
    source,root=Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()
    qa=Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve()
    assert root.parent==qa and root.is_dir() and source==Path(__file__).resolve().parents[1]
    config=Path(os.environ['CAMPUSKEEP_CONFIG']).resolve()
    assert config==qa.parent/'synthetic-config.json'
    assert json.loads(config.read_text())['canvas_url']=='https://canvas.invalid'
    sys.path.insert(0,str(source/'src'))
    from sync import Store
    seed=json.loads((root/'n24-seed-evidence.json').read_text())
    assert seed['key']==KEY
    matrix=json.loads((source/'tests/fixtures/astra/state-matrix.json').read_text())
    other=next(t for t in matrix['tasks'] if t['key']=='course_1/assignments/1015')
    returned={'id':1015,'name':other['title'],'description':'【合成N28】同一真实完整观察的显式deleted对照，不用于推断目标1006','html_url':other['source'],'due_at':other.get('source_due_at'),'workflow_state':'deleted'}
    at=(datetime.fromisoformat(seed['observations'][-1][4])+timedelta(minutes=30)).isoformat()
    store=Store(root)
    try:
        query='select body,hash,last_seen,first_missing,state,reason from objects where scope=? and kind=? and id=?'
        before=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        store.ingest(SCOPE,KIND,[returned],'n28-complete',complete=True,observed_at=at)
        after=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        version=store.db.execute('select snapshot_hash from observations where run=? and scope=? and kind=?',('n28-complete',SCOPE,KIND)).fetchone()[0]
        canonical=store.db.execute('select id,body,hash,last_seen,first_missing,state,reason from objects where scope=? and kind=? order by id',(SCOPE,KIND)).fetchall()
        # Existing study_portal item schema, backed by these actual canonical rows.
        # This only materializes a synthetic typed-index input; no builder/runtime.
        items=[]
        for oid,body,digest,seen,missing,status,reason in canonical:
            obj=json.loads(body)
            template=next(t for t in matrix['tasks'] if t['key']==f'{SCOPE}/assignments/{oid}')
            items.append({'key':f'{SCOPE}/assignments/{oid}','kind':KIND,'title':obj['name'],'text':obj.get('description',''),'course':str(template.get('course') or 'CS5187 合成测试'),'course_state':'available','enrollments':[{'enrollment_state':'active'}],'source_object_hash':digest,'source_last_seen':seen,'last_seen':seen,'state':status,'first_missing':missing,'reason':reason,'due_at':obj.get('due_at'),'source':obj['html_url'],'freshness':{},'test_data':True})
    finally:
        store.db.close()
    assert before[4]=='visible' and after[4:] == ['missing','unknown']
    assert before[:3]==after[:3] and after[3]==at
    raw=root/'raw'/SCOPE/KIND/(version+'.json')
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==version
    index=root/'assistant_shared/STUDY_INDEX.json'
    assert not index.exists()
    with index.open('x') as f:
        json.dump({'items':items,'courses':[],'decks':[],'source_health':[]},f,ensure_ascii=False,indent=2);f.write('\n')
    marker={'key':KEY,'scope':SCOPE,'kind':KIND,'run':'n28-complete','complete':True,'at':at,'returned_payload':[returned],'omitted_target_id':'1006','target_before':before,'target_after':after,'raw_path':str(raw.relative_to(root)),'source_version':version,'index_path':str(index.relative_to(root)),'index_sha256':hashlib.sha256(index.read_bytes()).hexdigest()}
    with (root/'n28-complete-observation.json').open('x') as f:
        json.dump(marker,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(read_observation(root),ensure_ascii=False))


if __name__=='__main__':
    main()
