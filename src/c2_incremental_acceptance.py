"""C2-B: exact reviewed two-round GET plan using C1 transport and existing stores.

No ordinary Sync entry, discovery, retries, pagination, downloads or formal writes.
仅本次授权的私有验收；不是新的同步客户端或数据模型。
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import ssl
import sys
import time
from urllib.parse import urlsplit
import c1_preflight as g
from c1_live import LiveSession,credentials
from sync import Store,clean,packed,atomic
from sync_checkpoint import Checkpoint

_LOADED_CODE=sys._getframe().f_code
FIELDS={'assignments':('id','course_id','name','description','due_at','created_at','updated_at','submission_types','allowed_extensions'),
        'announcements':('id','title','message','posted_at','created_at','updated_at','published'),
        'files':('id','filename','display_name','size','updated_at','modified_at','content-type','locked','locked_for_user','hidden','hidden_for_user')}


def source_plan(source,origin,rounds=2):
    g.require(type(rounds) is int and rounds in (1,2),'round_plan_invalid')
    source=Path(source);g.directory(source,private=True)
    raw={n:g.regular_bytes(source/f'response-{n:02d}.json') for n in range(1,8)}
    bodies={n:json.loads(v) for n,v in raw.items()}
    assignments=bodies[3];notices=bodies[4]
    g.require(type(assignments) is list and assignments and type(notices) is list,'historical_sample_shape')
    courses={str(x['course_id']) for x in assignments}
    g.require(len(courses)==1,'one_historical_course_required');cid=next(iter(courses))
    g.require(cid.isdigit() and any(str(c.get('id'))==cid for c in bodies[2]),'historical_course_binding')
    g.require(all(urlsplit(x['html_url']).scheme=='https' and
        'https://'+urlsplit(x['html_url']).netloc==origin for x in assignments),'historical_origin_binding')
    principal=bodies[1].get('id');g.require(type(principal) is int,'historical_principal_required')
    files=tuple(str(bodies[n]['id']) for n in (5,6,7))
    g.require(len(set(files))==3 and all(x.isdigit() for x in files),'historical_files_required')
    import sync
    refs=set(sync.canvas_file_references(assignments,cid,origin))|set(sync.canvas_file_references(notices,cid,origin))
    g.require(set(files)<=refs,'historical_file_association')
    cycle=(f'/api/v1/courses/{cid}/assignments?per_page=10',
        f'/api/v1/courses/{cid}/discussion_topics?only_announcements=true&per_page=10',
        *(f'/api/v1/courses/{cid}/files/{f}' for f in files))
    return cid,files,principal,(g.PROFILE,*(cycle*rounds)),bodies,{f'response-{n:02d}.json':g.digest(v) for n,v in raw.items()}


class IncrementalSession(LiveSession):
    def __init__(self,authorization,binding,source,review_path,review_sha256,*,phase='C2-B'):
        g.require(phase in ('C2-B','C2-B-POSTFIX'),'incremental_phase_invalid')
        self._plan_policy=(phase,2,12) if phase=='C2-B' else (phase,1,8)
        self._source=Path(source);self._review_path=Path(review_path);self._review_sha=review_sha256
        cid,files,principal,plan,_,hashes=source_plan(source,authorization.instance,self._plan_policy[1])
        self._pinned=(cid,files,principal,plan,hashes)
        super().__init__(authorization,binding,budget=self._plan_policy[2])
        self._selected=cid;self._scope_seal=(self._selected,self._courses,self._files)
        self._incremental_seal=(self._source,self._review_path,self._review_sha,self._pinned,self._plan_policy,
            IncrementalSession._scope,IncrementalSession.request,IncrementalSession._reserve_wire)

    def _authorization_scope_check(self):
        g.require(self._auth.endpoints==self._pinned[3] and len(self._auth.endpoints)==1+5*self._plan_policy[1],'fixed_plan_required')

    def _scope(self,endpoint):
        return self._requests<len(self._pinned[3]) and endpoint==self._pinned[3][self._requests]

    def _endpoint_fresh(self,endpoint):
        return self._scope(endpoint)

    def _policy_check(self):
        super()._policy_check()
        g.require(self._incremental_seal==(self._source,self._review_path,self._review_sha,self._pinned,self._plan_policy,
            IncrementalSession._scope,IncrementalSession.request,IncrementalSession._reserve_wire),'incremental_execution_replaced')
        g.require(self._tls.check_hostname and self._tls.verify_mode==ssl.CERT_REQUIRED,'tls_verification_required')
        raw=g.regular_bytes(self._review_path);r=json.loads(raw);a=self._auth
        g.require(g.digest(raw)==self._review_sha and r.get('decision')=='PRELIVE_APPROVED'
            and r.get('phase')==self._plan_policy[0] and r.get('head')==a.head and r.get('repo')==a.repo
            and r.get('manifest_sha256')==a.manifest_sha256 and r.get('config_sha256')==a.config_sha256
            and r.get('private_parent')==a.isolated_parent and r.get('attempt')==a.attempt_id
            and r.get('source_hashes')==self._pinned[4] and tuple(r.get('request_plan',[]))==self._pinned[3]
            and r.get('max_gets')==self._plan_policy[2] and r.get('planned_gets')==len(self._pinned[3])
            and type(r.get('expires_at')) in (int,float) and time.time()<r['expires_at'],'fresh_incremental_review_required')
        g.require(source_plan(self._source,a.instance,self._plan_policy[1])[5]==self._pinned[4],'historical_source_changed')
        path=Path(__file__).absolute()
        g.require(path==Path(a.repo)/'src/c2_incremental_acceptance.py' and
            compile(g.regular_bytes(path),str(path),'exec',dont_inherit=True,optimize=sys.flags.optimize)==_LOADED_CODE,'loaded_incremental_changed')

    def _reserve_wire(self):
        # A failed attempt consumes budget and cannot be retried in another process.
        parent=Path(self._auth.isolated_parent)
        fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd);g.require((info.st_dev,info.st_ino)==self._snapshot[1],'budget_parent_changed')
            n=os.open(f'c2b-{self._auth.attempt_id}-get-{self._requests:02d}.lock',
                os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(n,'w') as stream:
                stream.write(str(self._requests));stream.flush();os.fsync(stream.fileno())
        finally:os.close(fd)

    def request(self,endpoint=g.PROFILE,method='GET',data=None):
        try:
            result=super().request(endpoint,method,data);value=result['data']
            g.require(not result['partial'],'pagination_not_authorized')
            cid,files,principal,plan,_=self._pinned
            if endpoint==g.PROFILE:
                g.require(type(value) is dict and value.get('id')==principal and type(value.get('id')) is int,'principal_changed')
            elif endpoint==plan[1] or endpoint==plan[2]:
                g.require(type(value) is list and all(type(x) is dict and type(x.get('id')) is int for x in value),'list_identity_invalid')
                g.require(len({x['id'] for x in value})==len(value),'duplicate_source_identity')
                g.require(all(str(x.get('course_id',cid))==cid for x in value),'cross_course_payload')
                if endpoint==plan[1]:g.require(all(str(x.get('course_id'))==cid for x in value),'assignment_course_missing')
                g.require(all(not x.get('html_url') or (urlsplit(x['html_url']).scheme=='https'
                    and urlsplit(x['html_url']).netloc==urlsplit(self._auth.instance).netloc
                    and urlsplit(x['html_url']).path.startswith('/courses/'+cid+'/')) for x in value),'source_origin_mismatch')
            else:
                fid=endpoint.rsplit('/',1)[-1]
                g.require(type(value) is dict and str(value.get('id'))==fid and fid in files
                    and (value.get('course_id') is None or str(value['course_id'])==cid),'file_identity_invalid')
            return result
        except BaseException:
            self._state='failed';raise


def session(a,*,phase='C2-B'):
    g.require(phase in ('C2-B','C2-B-POSTFIX'),'incremental_phase_invalid')
    cfg=json.loads(g.regular_bytes(a['config']));origin=cfg['canvas_url']
    _,_,_,plan,_,_=source_plan(a['source'],origin,1 if phase=='C2-B-POSTFIX' else 2)
    auth=g.Authorization(a['repo'],a['head'],a['manifest'],a['manifest_sha256'],a['config'],a['config_sha256'],
        origin,a['config_sha256'],g.SERVICE,credentials.account_name(),a['private_parent'],
        str(Path(a['private_parent'])/('c1-private-'+a['attempt'])),a['attempt'],time.monotonic()+600,
        tuple(a['protected_roots']),endpoints=plan,mode='live')
    binding=g.CredentialBinding(auth.config_id,origin,g.SERVICE,auth.credential_account,'KEYCHAIN')
    return IncrementalSession(auth,binding,a['source'],a['review'],a['review_sha256'],phase=phase)


def guard(a,*,planned_gets=11,readonly_databases=()):
    g.require(planned_gets in (6,11),'audit_plan_invalid')
    parent=Path(a['private_parent']);cfg=Path(a['config']);repo=Path(a['repo'])
    def audit(event,args):
        if event=='subprocess.Popen':
            g.require(args[0]=='git' and list(args[1])==['git','-C',str(repo),'rev-parse','--show-toplevel','HEAD'],'unapproved_process')
        if event=='os.system':raise g.Rejected('shell_denied')
        if event=='sqlite3.connect' and args[0]!=':memory:' and os.fsdecode(args[0]) not in readonly_databases:
            path=os.fsdecode(args[0]).removeprefix('file:').split('?',1)[0]
            g.require(Path(path).resolve().is_relative_to(parent),'database_outside_isolation')
        if event=='open' and isinstance(args[0],(str,bytes)):
            supplied=Path(os.fsdecode(args[0]));path=supplied.absolute();mode,flags=args[1:3]
            writing=(isinstance(mode,str) and any(x in mode for x in 'wax+')) or (isinstance(flags,int) and flags&(os.O_CREAT|os.O_WRONLY|os.O_RDWR))
            if writing:
                if not supplied.is_absolute():
                    # Python audit omits dir_fd. Only these exact names are used
                    # by manifest-pinned gate/adapter code, each after verifying
                    # its private parent descriptor/inode. Never allow a path.
                    reserved={f"c1-attempt-{a['attempt']}.lock"}
                    reserved|={f"c2b-{a['attempt']}-get-{n:02d}.lock" for n in range(1,planned_gets+1)}
                    reserved|={f'response-{n:02d}.json' for n in range(1,planned_gets+1)}
                    g.require(str(supplied) in reserved and len(supplied.parts)==1,'relative_write_denied')
                else:g.require(path.resolve().is_relative_to(parent),'write_outside_isolation')
            if '/Library/Application Support/' in str(path) or 'CityU-Study' in str(path):
                g.require(not writing and path==cfg,'formal_data_read_denied')
    sys.addaudithook(audit)


def stamp():return dt.datetime.now(dt.timezone.utc).isoformat()


def semantic(rows,fields):
    return {str(x['id']):{k:clean(x[k]) for k in fields if k in x} for x in rows}


def run(a,preflight=False):
    os.umask(0o077);guard(a);s=session(a)
    if preflight:
        s._check();return {'decision':'PREFLIGHT_PASS','real_get_count':0,'credential_reads':0,'planned_gets':11}
    result={'status':'STOPPED','real_get_count':0,'effective_ddl':'DEFERRED','rounds':[],
        'live_failure_recovery':'NOT_OBSERVED','formal_data_modified':False,'retry_count':0}
    store=None;checkpoint=None;scope=None
    try:
        s.admit();s.request()
        cid,files,_,plan,bodies,_=source_plan(a['source'],s._auth.instance);scope='course_'+cid
        root=Path(s._auth.isolated_root);data=root/'data';data.mkdir(mode=0o700)
        config=root/'config.json';atomic(config,packed({'canvas_url':s._auth.instance,'data_root':str(data),'timezone':'Asia/Shanghai','cloud_adapter':{'type':'disabled'}}))
        os.environ['CAMPUSKEEP_CONFIG']=str(config)
        store=Store(data)
        families=('assignments','announcements',*(f'referenced_file_{fid}' for fid in files))
        for n,family in zip((3,4,5,6,7),families):
            observed=dt.datetime.fromtimestamp((Path(a['source'])/f'response-{n:02d}.json').stat().st_mtime,dt.timezone.utc).isoformat()
            store.ingest(scope,family,bodies[n],observed,complete=False,observed_at=observed)
        from workbench_store import Store as UserStore
        user=UserStore(data);key=f'{scope}/assignments/{bodies[3][0]["id"]}'
        user.save_state(key,{'personal_due':1800000000,'personal_due_override':True,'note':'C2-B private preservation sentinel','status':'doing','native_enabled':False})
        user.set_setting('c2b_private_sentinel',{'keep':True})
        personal_before=(user.task_states(),user.setting('c2b_private_sentinel'))
        historical=[semantic(bodies[3],FIELDS['assignments']),semantic(bodies[4],FIELDS['announcements']),semantic([bodies[n] for n in (5,6,7)],FIELDS['files'])]
        prior=None;prior_maps=None
        for round_number in (1,2):
            run_id=stamp();checkpoint=Checkpoint(data,run_id);checkpoint.invalidate(scope)
            before_changes=store.db.execute('select count(*) from changes').fetchone()[0]
            raw_before={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
            payloads=[]
            for offset,family in enumerate(families):
                try:
                    response=s.request(plan[1+(round_number-1)*5+offset]);payloads.append(response['data'])
                    store.ingest(scope,family,response['data'],run_id,complete=True,observed_at=stamp())
                    store.endpoint(scope,family,'ok',stamp())
                except BaseException:
                    store.endpoint(scope,family,'failed',stamp());checkpoint.invalidate(scope);raise
            metadata={'source':'C2-B','round':round_number,'payload_hashes':[g.digest(packed(clean(x)).encode()) for x in payloads]}
            checkpoint.complete_scope(scope,metadata,[])
            progress=json.loads((data/'SYNC_CHECKPOINT.json').read_text())
            g.require(scope in progress['scopes'] and progress['scopes'][scope]['run_id']==run_id,'checkpoint_not_advanced')
            after_changes=store.db.execute('select count(*) from changes').fetchone()[0]
            raw_after={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
            maps=[semantic(payloads[0],FIELDS['assignments']),semantic(payloads[1],FIELDS['announcements']),semantic(payloads[2:],FIELDS['files'])]
            content_equal=prior is not None and prior['payload_hashes']==metadata['payload_hashes']
            targets=__import__('sync').canvas_file_references(payloads[0],cid,s._auth.instance)|__import__('sync').canvas_file_references(payloads[1],cid,s._auth.instance)
            row={'round':round_number,'assignment_count':len(payloads[0]),'announcement_count':len(payloads[1]),'file_metadata_count':len(payloads)-2,
                'events_added':after_changes-before_changes,'same_clean_payloads_as_previous_round':content_equal if prior else None,
                'raw_snapshot_mtimes_unchanged':raw_before==raw_after,'checkpoint_advanced':True,'checkpoint_round':round_number,
                'unique_ids':all(len({x['id'] for x in p})==len(p) for p in payloads[:2]),
                'historical_semantic_delta':maps!=historical,'semantic_delta_vs_previous_round':maps!=prior_maps if prior_maps is not None else None,'original_three_files_still_referenced':set(files)<=set(targets),
                'source_times_preserved':all({str(x['id']):{k:x.get(k) for k in FIELDS[family] if k.endswith('_at')} for x in store.objects(scope,family)}=={str(x['id']):{k:clean(x.get(k)) for k in FIELDS[family] if k.endswith('_at')} for x in p} for family,p in zip(families,payloads) if family in FIELDS),
                'personal_state_unchanged':personal_before==(UserStore(data).task_states(),UserStore(data).setting('c2b_private_sentinel'))}
            g.require(row['unique_ids'] and row['source_times_preserved'] and row['personal_state_unchanged'],'incremental_invariant_failed')
            if content_equal:g.require(row['events_added']==0 and row['raw_snapshot_mtimes_unchanged'],'unchanged_payload_duplicate_event')
            result['rounds'].append(row);prior=metadata;prior_maps=maps
        checkpoint.finish()
        g.require(json.loads((data/'SYNC_CHECKPOINT.json').read_text())['state']=='complete','checkpoint_finish_failed')
        result.update(checkpoint_final_state='complete',status='COMPLETE_SCOPED_LIVE',principal_matches_c1=True,course_count=1,
            live_change_observed=any(x['historical_semantic_delta'] for x in result['rounds']),
            idempotency='PASS' if result['rounds'][1]['same_clean_payloads_as_previous_round'] else 'NOT_OBSERVED_IDENTICAL_PAYLOADS',
            unchanged_write_semantics='CONTENT_SNAPSHOTS_REUSED;OBJECT_LAST_SEEN_AND_OBSERVATION_BINDINGS_REFRESHED_NOT_ZERO_SQL_WRITES',
            partial_failure_recovery='NOT_OBSERVED_LIVE;C2A_OFFLINE_RECEIPTS_REUSED',
            personal_state_scope='PRIVATE_SEEDED_TARGET_NOTE_STATUS_SETTING_NOT_FORMAL_USER_DATABASE')
    except g.Rejected as error:result['reason']=str(error)
    except Exception:result['reason']='local_incremental_processing_failure'
    finally:
        if result['status']!='COMPLETE_SCOPED_LIVE' and checkpoint is not None:checkpoint.invalidate(scope)
        if store is not None:store.db.close()
        result['real_get_count']=s._requests
        atomic(Path(a['private_parent'])/'execution-result.json',packed(result))
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--arguments',required=True);p.add_argument('--preflight',action='store_true');p.add_argument('--execute-reviewed',action='store_true');a=p.parse_args()
    g.require(a.preflight!=a.execute_reviewed,'one_execution_mode_required')
    args=json.loads(g.regular_bytes(a.arguments))
    try:result=run(args,a.preflight)
    except Exception:
        reserved=list(Path(args['private_parent']).glob(f"c2b-{args['attempt']}-get-*.lock"))
        result={'status':'STOPPED','real_get_count':len(reserved),
            'count_basis':'DURABLE_PREWIRE_RESERVATIONS_CONSERVATIVE','reason':'admission_or_local_result_failure'}
    print(json.dumps(result,ensure_ascii=False));return 0 if result.get('status')=='COMPLETE_SCOPED_LIVE' or result.get('decision')=='PREFLIGHT_PASS' else 1

if __name__=='__main__':raise SystemExit(main())
