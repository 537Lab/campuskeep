"""N27: one-shot partial ingest and real read-only source-object consumer."""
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
    from sync import Store
    from daily_automation import project_changes
    root=Path(root).resolve()
    marker=json.loads((root/'n27-partial-observation.json').read_text())
    raw=(root/marker['raw_path']).resolve()
    assert raw.is_relative_to((root/'raw').resolve())
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==marker['source_version']
    returned=json.loads(raw.read_text())
    assert returned==marker['returned_payload'] and len(returned)==1
    assert all(str(row['id'])!='1006' for row in returned)
    store=Store.__new__(Store)
    store.root=root
    store.db=sqlite3.connect('file:'+str(root/'history.sqlite3')+'?mode=ro',uri=True)
    try:
        objects=store.objects(SCOPE,KIND)
        target=next(row for row in objects if str(row['id'])=='1006')
        target_row=list(store.db.execute('select body,hash,last_seen,first_missing,state,reason from objects where scope=? and kind=? and id=?',(SCOPE,KIND,'1006')).fetchone())
        observations=list(store.db.execute('select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,c.complete from observations o join observation_times t using(run,scope,kind) join observation_coverage c using(run,scope,kind) order by t.observed_at'))
        missing=list(store.db.execute('select event from changes where run=? and scope=? and kind=? and id=?',('n27-partial',SCOPE,KIND,'1006')))
    finally:
        store.db.close()
    assert target_row==marker['target_before']==marker['target_after']
    assert target_row[3] is None and target_row[4]=='visible' and missing==[]
    assert observations[-1][0]=='n27-partial' and observations[-1][5]==0
    assert [r[5] for r in observations]==[1,1,0]
    assert any(str(row['id'])==str(returned[0]['id']) for row in objects)
    changes=project_changes(root,set())
    seed=json.loads((root/'n24-seed-evidence.json').read_text())
    assert changes==seed['changes']
    return {**marker,'observations':observations,'canonical_target_payload':target,'canonical_object_ids':[str(row['id']) for row in objects],'target_current_row':target_row,'target_missing_events':missing,'history_changes':changes}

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
    payload={'id':1015,'name':other['title'],'description':'【合成N27】同scope不完整响应中真实返回的另一作业','html_url':other['source'],'due_at':other.get('source_due_at')}
    at=(datetime.fromisoformat(seed['observations'][-1][4])+timedelta(minutes=30)).isoformat()
    store=Store(root)
    try:
        query='select body,hash,last_seen,first_missing,state,reason from objects where scope=? and kind=? and id=?'
        target_before=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        store.ingest(SCOPE,KIND,[payload],'n27-partial',complete=False,observed_at=at)
        target_after=list(store.db.execute(query,(SCOPE,KIND,'1006')).fetchone())
        version=store.db.execute('select snapshot_hash from observations where run=? and scope=? and kind=?',('n27-partial',SCOPE,KIND)).fetchone()[0]
    finally:
        store.db.close()
    assert target_before==target_after
    raw=root/'raw'/SCOPE/KIND/(version+'.json')
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==version
    marker={'key':KEY,'scope':SCOPE,'kind':KIND,'run':'n27-partial','complete':False,'at':at,'returned_payload':[payload],'omitted_target_id':'1006','returned_key':other['key'],'target_before':target_before,'target_after':target_after,'raw_path':str(raw.relative_to(root)),'source_version':version}
    with (root/'n27-partial-observation.json').open('x') as f:
        json.dump(marker,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(read_observation(root),ensure_ascii=False))

if __name__=='__main__':
    main()
