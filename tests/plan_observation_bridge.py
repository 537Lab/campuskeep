"""Synthetic real Store and DailyDriver over pipes; never listen or launch App."""
import json
import os
from pathlib import Path
import sys
import uuid

scratch = Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve().parent
source, root = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
assert root.is_relative_to(scratch) and root != scratch
assert Path(os.environ['CAMPUSKEEP_QA_ROOT']).resolve() == root.parent
config = Path(os.environ['CAMPUSKEEP_CONFIG']).resolve()
assert config == scratch / 'synthetic-config.json'
assert json.loads(config.read_text())['canvas_url'] == 'https://canvas.invalid'
assert not root.exists()
assert source == Path(__file__).resolve().parents[1]
sys.path.insert(0, str(source / 'tests'))
from astra_fixture import AstraFixture

fixture = AstraFixture(root)
date_history = root.name.removesuffix('-db') in {
    'official-date-history-record-roundtrip', 'live-date-history-refresh',
    'history-readback-unavailable', 'partial-history-target-omitted',
    'complete-observation-target-missing', 'restored-assignment-live-record',
}
if date_history:
    from date_history_fixture import seed
    seed(fixture)

def call(msg):
    command = msg['cmd']
    if command == 'state':
        state = fixture.state()
        if date_history:
            from date_history_fixture import observe
            return observe(fixture, state)
        return state
    if command == 'action':
        assert msg['body']['action'] in ('task','task_save_status','undo_tasks','bulk_tasks')
        return fixture.action(msg['body'])
    if command == 'inspect':
        with fixture.store.db() as db:
            counts = dict(db.execute("select kind,count(*) from events group by kind"))
            receipts = db.execute("select count(*) from settings where key like 'rc5_task_save:%'").fetchone()[0]
        return {'task':fixture.store.task_states().get(msg['key']), 'undo':fixture.store.setting('rc5_undo',{}), 'events':counts, 'receipts':receipts}
    if command == 'source_observation':
        task = next(t for t in fixture.base['tasks'] if t['key'] == msg['key'])
        task['canvas_status'].update(state='submitted', label='【合成】来源已更新', received=True, resolved=True)
        return {'ok': True}
    if command == 'other_writer':
        key=msg['key']
        saved=next(t for t in fixture.tasks() if t['key']==key)
        return fixture.action({'action':'task','key':key,'patch':msg['patch'],'operation_id':uuid.uuid4().hex,'expected_revision':saved['personal_revision']})
    raise AssertionError(command)

for line in sys.stdin:
    try:
        value = call(json.loads(line))
        print(json.dumps({'status':200,'value':value}, allow_nan=False), flush=True)
    except ValueError as exc:
        print(json.dumps({'status':400,'value':{'error':str(exc)}}), flush=True)
