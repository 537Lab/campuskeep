"""One-shot real synthetic source observation; no daemon, HTTP or guard bypass."""
import hashlib
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timedelta

source,root=Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve()
scratch=Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve().parent
assert root.is_relative_to(scratch) and root!=scratch and root.is_dir()
assert Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve()==root.parent
config=Path(os.environ['CAMPUSKEEP_CONFIG']).resolve()
assert config==scratch/'synthetic-config.json'
assert json.loads(config.read_text())['canvas_url']=='https://canvas.invalid'
assert source==Path(__file__).resolve().parents[1]
sys.path.insert(0,str(source/'src'))
from sync import Store
from daily_automation import project_changes
seed=json.loads((root/'n24-seed-evidence.json').read_text())
assert seed['key']=='course_1/assignments/1006'
payload=dict(seed['after_payload'])
payload['due_at']=(datetime.fromisoformat(payload['due_at'])+timedelta(days=3)).isoformat()
at=(datetime.fromisoformat(seed['observations'][-1][4])+timedelta(minutes=30)).isoformat()
store=Store(root)
try:
 store.ingest('course_1','assignments',[payload],'n25-third',complete=True,observed_at=at)
 observations=list(store.db.execute('select o.run,o.scope,o.kind,o.snapshot_hash,t.observed_at,c.complete from observations o join observation_times t using(run,scope,kind) join observation_coverage c using(run,scope,kind) order by t.observed_at'))
finally:store.db.close()
rows=project_changes(root,set())
assert len(observations)==3 and all(r[5]==1 for r in observations)
assert len(rows)==2 and rows[0]['observation_run']=='n25-third' and rows[0]['date_before']==seed['after_payload']['due_at'] and rows[0]['date_after']==payload['due_at']
assert len({r['id'] for r in rows})==2
raw=root/'raw/course_1/assignments'/(rows[0]['source_version']+'.json')
assert hashlib.sha256(raw.read_bytes()).hexdigest()==rows[0]['source_version']
record={'key':seed['key'],'observations':observations,'payload':payload,'changes':rows,'raw_path':str(raw.relative_to(root)),'source_version':rows[0]['source_version']}
with (root/'n25-source-observation.json').open('x') as f:json.dump(record,f,ensure_ascii=False,indent=2);f.write('\n')
print(json.dumps(record,ensure_ascii=False))
