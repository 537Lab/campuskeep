"""Single post-fix acceptance using existing C1 gate and incremental session.

原私有稳定响应/用户状态恢复；仅本轮固定6GET，不创建第二套同步模型。
"""
import argparse
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import urlsplit
import c1_preflight as g
import c2_incremental_acceptance as base
from sync import Store,clean,packed,atomic
from sync_checkpoint import Checkpoint
from local_files import version

_LOADED_CODE=sys._getframe().f_code


def baseline(a):
    root=Path(a['baseline_root']);g.directory(root,private=True)
    report_path=Path(a['repo'])/'docs/migration/c2b-20261017/verifier-postlive.json'
    report_raw=g.regular_bytes(report_path);report=json.loads(report_raw)
    g.require(report['real_get_count']==11 and report['checks_passed'] is True,'prior_live_report_required')
    raw={name:g.regular_bytes(root/name) for name in report['private_response_hashes']}
    hashes={name:g.digest(body) for name,body in raw.items()}
    g.require(hashes==report['private_response_hashes'] and len(raw)==11,'prior_capture_binding_failed')
    payloads=[json.loads(raw[f'response-{n:02d}.json']) for n in range(7,12)]
    cfg=json.loads(g.regular_bytes(a['config']))
    cid,files,principal,_,historical,_=base.source_plan(a['source'],cfg['canvas_url'],1)
    profile=json.loads(raw['response-01.json'])
    g.require(type(profile) is dict and type(profile.get('id')) is int and profile['id']==principal,'baseline_principal_mismatch')
    g.require(type(payloads[0]) is list and type(payloads[1]) is list and len(payloads[0])==len(historical[3])==7 and len(payloads[1])==len(historical[4])==4,'baseline_list_shape')
    for rows in payloads[:2]:
        g.require(all(type(x) is dict and type(x.get('id')) is int for x in rows) and len({x['id'] for x in rows})==len(rows),'baseline_duplicate_identity')
        g.require(all(not x.get('html_url') or (urlsplit(x['html_url']).scheme=='https' and 'https://'+urlsplit(x['html_url']).netloc==cfg['canvas_url'] and urlsplit(x['html_url']).path.startswith('/courses/'+cid+'/')) for x in rows),'baseline_origin_mismatch')
    g.require(all(str(x.get('course_id'))==cid for x in payloads[0]) and all(type(x) is dict and str(x.get('id'))==fid and (x.get('course_id') is None or str(x['course_id'])==cid) for x,fid in zip(payloads[2:],files)),'baseline_course_file_identity')
    user=root/'data/workbench.sqlite3';user_raw=g.regular_bytes(user)
    for suffix in ('-wal','-journal'):
        p=Path(str(user)+suffix);g.require(not p.exists() or p.stat().st_size==0,'baseline_pending_user_writes')
    cp_raw=g.regular_bytes(root/'data/SYNC_CHECKPOINT.json')
    g.require(json.loads(cp_raw)['state']=='complete','prior_checkpoint_incomplete')
    readonly='file:'+str(user)+'?mode=ro&immutable=1'
    state_sha=user_digest(readonly,uri=True)
    binding={'baseline_root':str(root),'baseline_report_sha256':g.digest(report_raw),'baseline_response_hashes':hashes,
        'stable_payload_hashes':[g.digest(packed(clean(x)).encode()) for x in payloads],
        'user_database_sha256':g.digest(user_raw),'user_state_sha256':state_sha,'baseline_checkpoint_sha256':g.digest(cp_raw)}
    return binding,payloads,readonly,cp_raw


class PostfixSession(base.IncrementalSession):
    def __init__(self,auth,binding,a):
        self._arguments=dict(a);self._baseline_binding=baseline(a)[0]
        super().__init__(auth,binding,a['source'],a['review'],a['review_sha256'],phase='C2-B-POSTFIX')
        self._postfix_seal=(tuple(sorted(self._arguments.items(),key=lambda x:x[0])),packed(self._baseline_binding))
    def _policy_check(self):
        super()._policy_check()
        g.require(self._postfix_seal==(tuple(sorted(self._arguments.items(),key=lambda x:x[0])),packed(self._baseline_binding)), 'postfix_binding_replaced')
        review=json.loads(g.regular_bytes(self._review_path))
        g.require(review.get('baseline_binding')==self._baseline_binding and baseline(self._arguments)[0]==self._baseline_binding,'baseline_changed_or_unapproved')
        path=Path(__file__).absolute()
        g.require(path==Path(self._auth.repo)/'src/c2_postfix_acceptance.py' and compile(g.regular_bytes(path),str(path),'exec',dont_inherit=True,optimize=sys.flags.optimize)==_LOADED_CODE,'loaded_postfix_changed')


def session(a):
    # The existing factory constructs authorization only; neither object is admitted here.
    candidate=base.session(a,phase='C2-B-POSTFIX')
    return PostfixSession(candidate._auth,candidate._binding,a)


def user_digest(path,*,uri=False):
    with closing(sqlite3.connect(path,uri=uri)) as c:
        data={t:c.execute('SELECT * FROM '+t+' ORDER BY 1,2').fetchall() for t in ('task_state','settings','notes','events','jobs')}
    return g.digest(packed(data).encode())


CONTENT={'assignments':{'name','description','points_possible','rubric','rubric_settings','assignment_group_id'},
         'announcements':{'title','message','assignment_id'}}
DUE={'due_at','unlock_at','lock_at','all_dates','overrides'}
ACCESS={'availability_status','lock_info','lock_explanation','locked_for_user','locked','published','hidden','hidden_for_user','workflow_state','unpublishable','in_closed_grading_period','only_visible_to_overrides'}
SUBMIT={'submission_types','allowed_extensions','allowed_attempts','submission','submissions_download_url','has_submitted_submissions','can_submit','can_duplicate','in_peer_review','peer_reviews','automatic_peer_reviews','anonymous_peer_reviews','muted','omit_from_final_grade','group_category_id','grade_group_students_individually','grading_type','position','post_to_sis','final_grader_id','grader_count','grader_id','graders_anonymous_to_graders','grader_comments_visible_to_graders','graders_names_visible_to_final_grader','moderated_grading','anonymous_grading'}
FILE_VERSION={'filename','display_name','size','updated_at','modified_at','content-type','folder_id','mime_class','media_entry_id'}
CLOCKS={'created_at','updated_at','posted_at'}


def classify(family,before,after):
    old={str(x['id']):clean(x) for x in before} if isinstance(before,list) else {str(before['id']):clean(before)}
    new={str(x['id']):clean(x) for x in after} if isinstance(after,list) else {str(after['id']):clean(after)}
    rows=[]
    for number,identity in enumerate(sorted(set(old)|set(new))):
        if identity not in old or identity not in new:
            rows.append({'alias_index':number,'kind':'NEW_SOURCE_RECORD' if identity in new else 'MISSING_UNKNOWN_RETAIN_HISTORY','fields':[]});continue
        fields=[k for k in sorted(set(old[identity])|set(new[identity])) if old[identity].get(k)!=new[identity].get(k) or (k in old[identity])!=(k in new[identity])]
        for field in fields:
            if field in ACCESS:kind='ACCESS_STATE'
            elif field in DUE:kind='SOURCE_DUE_OR_AVAILABILITY_DATE'
            elif family=='files' and field in FILE_VERSION:kind='FILE_METADATA_VERSION'
            elif field in CONTENT.get(family,set()):kind='SOURCE_CONTENT'
            elif field in CLOCKS:kind='SOURCE_TIMESTAMP'
            elif family=='assignments' and field in SUBMIT:kind='SUBMISSION_CONFIGURATION'
            else:kind='UNEXPLAINED'
            rows.append({'alias_index':number,'kind':kind,'fields':[field]})
    return rows


def run(a,preflight=False):
    os.umask(0o077);binding,old,readonly,cp_raw=baseline(a)
    base.guard(a,planned_gets=6,readonly_databases=(readonly,));s=session(a)
    if preflight:
        s._check();return {'decision':'PREFLIGHT_PASS','new_get_count':0,'credential_reads':0,'planned_gets':6,'baseline_bound':True}
    result={'status':'STOPPED','new_get_count':0,'real_failure_recovery':'NOT_TESTED','production_data_modified':False,'effective_ddl':'DEFERRED','endpoints':[]}
    store=None;cp=None;scope=None
    try:
        s.admit();s.request();cid,files,_,plan,_=s._pinned;scope='course_'+cid
        g.require(all(str(x.get('course_id'))==cid for x in old[0]) and [str(x['id']) for x in old[2:]]==list(files),'baseline_course_file_identity')
        root=Path(s._auth.isolated_root);data=root/'data';data.mkdir(mode=0o700)
        cfg=root/'config.json';atomic(cfg,packed({'canvas_url':s._auth.instance,'data_root':str(data),'timezone':'Asia/Shanghai','cloud_adapter':{'type':'disabled'}}));os.environ['CAMPUSKEEP_CONFIG']=str(cfg)
        families=('assignments','announcements',*(f'referenced_file_{fid}' for fid in files))
        store=Store(data)
        for index,(family,payload) in enumerate(zip(families,old)):
            observed=dt.datetime.fromtimestamp((Path(a['baseline_root'])/f'response-{index+7:02d}.json').stat().st_mtime,dt.timezone.utc).isoformat()
            store.ingest(scope,family,payload,observed,complete=True,observed_at=observed)
        with closing(sqlite3.connect(readonly,uri=True)) as source:
            with closing(sqlite3.connect(data/'workbench.sqlite3')) as destination:source.backup(destination)
        state_before=user_digest(data/'workbench.sqlite3');g.require(state_before==binding['user_state_sha256'],'user_restore_mismatch')
        atomic(data/'SYNC_CHECKPOINT.json',cp_raw.decode());run_id=base.stamp();cp=Checkpoint(data,run_id);cp.invalidate(scope)
        events_before=store.db.execute('SELECT count(*) FROM changes').fetchone()[0]
        raw_before={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
        rotations=0;all_changes=[]
        for index,family in enumerate(families):
            try:
                current=s.request(plan[index+1])['data']
                normalized_family='files' if index>=2 else family;changes=classify(normalized_family,old[index],current)
                if any(x['kind']=='UNEXPLAINED' for x in changes):
                    result['unexplained_changes']=changes;raise g.Rejected('unexplained_update_stopped')
                before=store.db.execute('SELECT count(*) FROM changes').fetchone()[0]
                store.ingest(scope,family,current,run_id,complete=True,observed_at=base.stamp());store.endpoint(scope,family,'ok',base.stamp())
                added=store.db.execute('SELECT count(*) FROM changes').fetchone()[0]-before
                expected=len({r['alias_index'] for r in changes});g.require(added==expected,'event_semantics_mismatch')
                result['endpoints'].append({'family':normalized_family,'count':len(current) if isinstance(current,list) else 1,'event_count':added,'meaningful_changes':changes,'normalized_equal_baseline':clean(old[index])==clean(current)})
                all_changes.extend(changes)
                if index>=2:
                    rotations+=int(old[index].get('canvadoc_session_url')!=current.get('canvadoc_session_url'))
                    g.require(str(current['id'])==files[index-2],'file_identity_changed')
                    result['endpoints'][-1]['file_version_unchanged']=version(old[index])==version(current)
                # Due/content/access values are retained by Store.clean; no authority upgrade.
                stored={str(x['id']):x for x in store.objects(scope,family)}
                expected_payload=current if isinstance(current,list) else [current]
                g.require(all(stored[str(x['id'])]==clean(x) for x in expected_payload),'stored_source_value_mismatch')
            except BaseException:
                store.endpoint(scope,family,'failed',base.stamp());cp.invalidate(scope);s._state='failed';raise
        state_after=user_digest(data/'workbench.sqlite3');g.require(state_before==state_after,'personal_state_changed')
        cp.complete_scope(scope,{'phase':'C2-B-POSTFIX','run':run_id,'baseline':binding['stable_payload_hashes']},[]);cp.finish()
        raw_after={str(p.relative_to(data)):p.stat().st_mtime_ns for p in (data/'raw').rglob('*.json')}
        added=store.db.execute('SELECT count(*) FROM changes').fetchone()[0]-events_before
        result.update(status='COMPLETE_POSTFIX_LIVE',source_identity='SAME_C1_PRINCIPAL_ONE_COURSE_ORIGINAL_THREE_FILES',
            new_events=added,false_update_events=0,meaningful_changes=all_changes,raw_session_url_rotations=rotations,
            source_snapshots_unchanged=raw_before==raw_after,prior_private_user_state_preserved=True,
            checkpoint_final_state=json.loads((data/'SYNC_CHECKPOINT.json').read_text())['state'],
            user_state_digest_before=state_before,user_state_digest_after=state_after,
            content_due_changes_observed=any(x['kind'] in ('SOURCE_CONTENT','SOURCE_DUE_OR_AVAILABILITY_DATE') for x in all_changes),
            access_state_changes_observed=any(x['kind']=='ACCESS_STATE' for x in all_changes))
    except g.Rejected as error:result['reason']=str(error)
    except Exception:result['reason']='local_postfix_processing_failure'
    finally:
        if result['status']!='COMPLETE_POSTFIX_LIVE' and cp is not None:cp.invalidate(scope)
        if store is not None:store.db.close()
        result['new_get_count']=s._requests
        atomic(Path(a['private_parent'])/'execution-result.json',packed(result))
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('--arguments',required=True);p.add_argument('--preflight',action='store_true');p.add_argument('--execute-reviewed',action='store_true');args=p.parse_args()
    g.require(args.preflight!=args.execute_reviewed,'one_mode_required');a=json.loads(g.regular_bytes(args.arguments))
    try:result=run(a,args.preflight)
    except Exception:result={'status':'STOPPED','reason':'admission_or_local_result_failure','new_get_count':len(list(Path(a['private_parent']).glob(f"c2b-{a['attempt']}-get-*.lock")))}
    print(json.dumps(result,ensure_ascii=False));return 0 if result.get('decision')=='PREFLIGHT_PASS' or result.get('status')=='COMPLETE_POSTFIX_LIVE' else 1

if __name__=='__main__':raise SystemExit(main())
