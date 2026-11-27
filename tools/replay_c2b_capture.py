#!/usr/bin/env python3
"""Offline replay of the two captured C2-B rounds through the existing stores.

修后离线证据，不允许据此声称修后真实网络复测。
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
import c1_preflight as g
from sync import Store,atomic,packed,clean
from sync_checkpoint import Checkpoint


def run(arguments):
    os.umask(0o077);a=json.loads(g.regular_bytes(arguments))
    parent=Path(a['private_parent']);g.directory(parent,private=True)
    captured=parent/('c1-private-'+a['attempt']);g.directory(captured,private=True)
    root=parent/'replay-c2b-repaired-20261017';g.require(not root.exists(),'replay_already_exists')
    root.mkdir(mode=0o700)
    def audit(event,args):
        if event in ('socket.connect','socket.connect_ex','socket.getaddrinfo','subprocess.Popen','os.system'):
            raise PermissionError('offline_replay_external_operation_denied')
        if event=='sqlite3.connect' and args[0]!=':memory:':
            g.require(Path(os.fsdecode(args[0]).removeprefix('file:').split('?',1)[0]).resolve().is_relative_to(root),'offline_database_isolation')
        if event=='open' and isinstance(args[0],(str,bytes)):
            path=Path(os.fsdecode(args[0])).absolute();mode,flags=args[1:3]
            writing=(isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags&(os.O_CREAT|os.O_RDWR|os.O_WRONLY))
            if writing:g.require(path.resolve().is_relative_to(root),'offline_write_isolation')
            if '/Library/Application Support/' in str(path) or 'CityU-Study' in str(path):raise PermissionError('formal_read_denied')
    sys.addaudithook(audit)
    source=Path(a['source']);old={n:json.loads(g.regular_bytes(source/f'response-{n:02d}.json')) for n in (3,4,5,6,7)}
    cid=str(old[3][0]['course_id']);scope='course_'+cid
    data=root/'data';data.mkdir(mode=0o700)
    origin='https://'+__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(old[3][0]['html_url']).netloc
    config=root/'config.json';atomic(config,packed({'canvas_url':origin,'data_root':str(data),'timezone':'Asia/Shanghai','cloud_adapter':{'type':'disabled'}}));os.environ['CAMPUSKEEP_CONFIG']=str(config)
    store=Store(data);families=('assignments','announcements',*(f'referenced_file_{old[n]["id"]}' for n in (5,6,7)))
    for n,family in zip((3,4,5,6,7),families):
        stamp=dt.datetime.fromtimestamp((source/f'response-{n:02d}.json').stat().st_mtime,dt.timezone.utc).isoformat()
        store.ingest(scope,family,old[n],stamp,complete=False)
    from workbench_store import Store as UserStore
    user=UserStore(data);key=f'{scope}/assignments/{old[3][0]["id"]}'
    user.save_state(key,{'personal_due':1800000000,'personal_due_override':True,'note':'C2-B private preservation sentinel','status':'doing','native_enabled':False});user.set_setting('c2b_private_sentinel',{'keep':True})
    personal=(user.task_states(),user.setting('c2b_private_sentinel'))
    counts=[];observations=[];prior=None
    for round_number in (1,2):
        stamp=dt.datetime.now(dt.timezone.utc).isoformat();cp=Checkpoint(data,stamp);cp.invalidate(scope)
        before=store.db.execute('select count(*) from changes').fetchone()[0]
        raw_before={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
        payloads=[]
        for offset,family in enumerate(families):
            raw=g.regular_bytes(captured/f'response-{2+(round_number-1)*5+offset:02d}.json');g.require(len(raw)<=4*1024*1024,'capture_size')
            payload=json.loads(raw);payloads.append(payload);store.ingest(scope,family,payload,stamp,complete=True)
        hashes=[g.digest(packed(clean(v)).encode()) for v in payloads]
        cp.complete_scope(scope,{'source':'CAPTURED_OFFLINE','round':round_number,'payload_hashes':hashes},[])
        events=store.db.execute('select count(*) from changes').fetchone()[0]-before;counts.append(events)
        changes=store.db.execute('select kind,before,after from changes where run=?',(stamp,)).fetchall()
        # Only changed top-level field names enter anonymous delivery.
        deltas=[]
        for family,before_json,after_json in changes:
            b=json.loads(before_json) if before_json else {};c=json.loads(after_json) if after_json else {}
            deltas.append({'family':'files' if family.startswith('referenced_file_') else family,'fields':[k for k in sorted(set(b)|set(c)) if b.get(k)!=c.get(k)]})
        raw_after={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
        observations.append({'round':round_number,'events_added':events,'clean_payloads_equal_previous':hashes==prior if prior else None,
            'source_snapshot_mtimes_unchanged':raw_before==raw_after,'changed_fields':deltas,
            'user_state_unchanged':personal==(user.task_states(),user.setting('c2b_private_sentinel')),
            'checkpoint_advanced':json.loads((data/'SYNC_CHECKPOINT.json').read_text())['scopes'][scope]['run_id']==stamp})
        prior=hashes
    cp.finish();store.db.close()
    g.require(counts==[1,0] and observations[1]['clean_payloads_equal_previous'] and observations[1]['source_snapshot_mtimes_unchanged']
        and all(r['user_state_unchanged'] and r['checkpoint_advanced'] for r in observations),'repaired_replay_invariant_failed')
    result={'status':'PASS_CAPTURED_OFFLINE_REPLAY_NOT_NEW_LIVE','network_requests':0,'rounds':observations,
        'legitimate_assignment_access_state_change_retained':True,'transient_preview_session_only_stabilized':True,
        'source_content_due_and_file_revision_change':'NOT_OBSERVED_LIVE','formal_data_access':False,'live_retest_after_fix':False}
    atomic(root/'result.json',packed(result));return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--arguments',required=True);a=p.parse_args();print(json.dumps(run(a.arguments),ensure_ascii=False))
