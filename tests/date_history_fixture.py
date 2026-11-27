"""N24 only: real immutable source observations, real project_changes IDs."""
import copy
import hashlib
import json
from datetime import datetime, timedelta
from sync import Store as SourceStore
from daily_automation import project_changes

KEY = 'course_1/assignments/1006'

def seed(fixture):
    task = next(t for t in fixture.base['tasks'] if t['key'] == KEY)
    after_due = task['source_due_at']
    before_due = (datetime.fromisoformat(after_due) - timedelta(days=2)).isoformat()
    now = datetime.fromtimestamp(fixture.base['now'], datetime.fromisoformat(after_due).tzinfo)
    before_at = (now-timedelta(hours=2)).isoformat()
    after_at = (now-timedelta(hours=1)).isoformat()
    old = {'id':1006, 'name':task['title'], 'description':'【合成 N24】离线日期历史', 'html_url':task['source'], 'due_at':before_due}
    new = dict(old, due_at=after_due)
    store = SourceStore(fixture.root)
    try:
        store.ingest('course_1','assignments',[old],'n24-before',complete=True,observed_at=before_at)
        store.ingest('course_1','assignments',[new],'n24-after',complete=True,observed_at=after_at)
        observations = list(store.db.execute('select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,c.complete from observations o join observation_times t using(run,scope,kind) join observation_coverage c using(run,scope,kind) order by t.observed_at'))
    finally:
        store.db.close()
    rows = project_changes(fixture.root, set())
    assert len(rows)==1 and rows[0]['key']==KEY
    row=rows[0]
    assert row['date_before']==before_due and row['date_after']==after_due
    assert row['observation_run']=='n24-after' and row['changed_fields']==['due_at']
    assert row['evidence_status']=='complete_historical_observation' and len(observations)==2
    raw_hashes={}
    for run,scope,kind,version,at,complete in observations:
        raw=fixture.root/'raw'/scope/kind/(version+'.json')
        digest=hashlib.sha256(raw.read_bytes()).hexdigest()
        assert complete==1 and digest==version
        raw_hashes[str(raw.relative_to(fixture.root))]=digest
    evidence={'producer':'sync.Store.ingest -> daily_automation.project_changes','key':KEY,'before_payload':old,'after_payload':new,'observations':observations,'changes':rows,'raw_sha256':raw_hashes}
    (fixture.root/'n24-seed-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')

def observe(fixture, state):
    from product_experience import project
    marker=fixture.root/'n25-source-observation.json'
    if marker.is_file():
        current=json.loads(marker.read_text())
        raw=(fixture.root/current['raw_path']).resolve()
        assert raw.is_relative_to((fixture.root/'raw').resolve())
        assert hashlib.sha256(raw.read_bytes()).hexdigest()==current['source_version']
        payload=next(x for x in json.loads(raw.read_text()) if str(x['id'])=='1006')
        assert current['key']==KEY and payload==current['payload']
        task=next(t for t in fixture.base['tasks'] if t['key']==KEY)
        if task['source_due_at']!=payload['due_at']:
            task['source_due_at']=payload['due_at']
        state['tasks']=fixture.tasks()
        state['n25_source_observation']=current
    partial_marker=fixture.root/'n27-partial-observation.json'
    if partial_marker.is_file():
        from partial_date_observation import read_observation
        partial=read_observation(fixture.root)
        payload=partial['canonical_target_payload']
        task=next(t for t in fixture.base['tasks'] if t['key']==KEY)
        task['source_due_at']=payload['due_at']
        task['source']=payload['html_url']
        state['tasks']=fixture.tasks()
        state['n27_partial_observation']=partial
    if (fixture.root/'n28-complete-observation.json').is_file():
        from missing_date_observation import project_to_fixture
        project_to_fixture(fixture,state)
    if (fixture.root/'n29-current-observation.json').is_file():
        from restore_date_observation import project_to_fixture
        project_to_fixture(fixture,state)
    state['recent_changes']=project_changes(fixture.root,set(fixture.store.setting('rc5_seen_changes',[])))
    project(fixture.daily.wb,state)
    evidence=json.loads((fixture.root/'n24-seed-evidence.json').read_text())
    state['n24_history_seed']=evidence
    return state
