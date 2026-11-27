"""Explicit, reviewed C1-L sample runner. Never ordinary sync or Store.

Only anonymous counters go to stdout; responses remain in the private adapter
root. The caller supplies independently reviewed hashes, never refreshed here.
"""
import argparse
import json
from pathlib import Path
import time

import c1_preflight as gate
from c1_live import LiveSession
import keychain_setup as credentials
import settings
from assignment_workflow import requirements, submission_fields, AssignmentLinks
from study_portal import plain


def run(a):
    cfg = json.loads(gate.regular_bytes(a.config))
    authorization = gate.Authorization(a.repo, a.head, a.manifest, a.manifest_sha256,
        a.config, a.config_sha256, cfg['canvas_url'].rstrip('/'), a.config_sha256,
        gate.SERVICE, credentials.account_name(), a.private_parent,
        str(Path(a.private_parent)/('c1-private-'+a.attempt)), a.attempt,
        time.monotonic()+600, tuple(a.protected_root),
        endpoints=(gate.PROFILE, '/api/v1/courses?per_page=20'), mode='live')
    binding = gate.CredentialBinding(authorization.config_id, authorization.instance,
                                   gate.SERVICE, authorization.credential_account, 'KEYCHAIN')
    session = LiveSession(authorization, binding, budget=20)
    result = {'real_get_count':0, 'profile':'UNKNOWN', 'course_sample':0,
              'assignment_sample':0, 'ui_presentation':'UNKNOWN', 'user_operation':'UNKNOWN',
              'effective_ddl':'DEFERRED', 'personal_target_date':'NOT_READ_OR_MODIFIED'}
    try:
        session.admit()
        profile = session.request()['data']
        gate.require(isinstance(profile, dict) and type(profile.get('id')) is int, 'profile_identity_missing')
        result['profile']='CURRENT_PRINCIPAL_PRESENT_NOT_EXTERNALLY_PINNED'
        courses = session.request('/api/v1/courses?per_page=20')
        gate.require(isinstance(courses['data'], list), 'courses_shape')
        result['course_discovery_partial']=courses['partial']
        candidates=[x for x in courses['data'] if isinstance(x,dict) and str(x.get('id','')).isdigit()
                    and x.get('workflow_state') == 'available']
        gate.require(bool(candidates), 'no_available_course_in_sample')
        # Pick one currently available course from this single discovery page.
        # Highest ID is only a deterministic sampling rule, not a term/recency claim.
        course=max(candidates,key=lambda x:int(x['id']))
        cid=str(course['id']);session.select_course(cid);result['course_sample']=1
        assignments=session.request(f'/api/v1/courses/{cid}/assignments?per_page=10')
        gate.require(isinstance(assignments['data'],list), 'assignments_shape')
        result['assignment_sample']=len(assignments['data'])
        result['assignments_partial']=assignments['partial']
        notices=session.request(f'/api/v1/courses/{cid}/discussion_topics?only_announcements=true&per_page=10')
        gate.require(isinstance(notices['data'],list), 'notices_shape')
        result['announcement_sample']=len(notices['data']);result['announcements_partial']=notices['partial']
        summaries=[]
        for body in assignments['data']:
            extracted=requirements(plain(body.get('description')))
            fields=submission_fields(body)
            summaries.append({'name_source':bool(body.get('name')), 'description_source':bool(body.get('description')),
                'deliverables_extracted':bool(extracted['deliverables']),
                'requirements_status':extracted['category_status']['deliverables'],
                'submission_types_extracted':bool(fields.get('submission_types')),
                'submission_entry_source':bool(body.get('html_url')),
                'base_due_source':bool(body.get('due_at')), 'effective_ddl':'DEFERRED'})
        result['assignment_checks']=summaries
        targets=set()
        for body in notices['data']:
            parser=AssignmentLinks(cid,authorization.instance);parser.feed(body.get('message') or '')
            targets |= parser.keys
        existing={f'course_{cid}/assignments/{x["id"]}' for x in assignments['data'] if 'id' in x}
        result['exact_assignment_links_in_sample']=len(targets & existing)
        result['other_relationships']='NEEDS_VERIFICATION'
        file_ids=sorted(session._files, key=int)[:min(5,20-session._requests)]
        metadata=[]
        for fid in file_ids:
            file=session.request(f'/api/v1/courses/{cid}/files/{fid}')['data']
            metadata.append({'filename_present':bool(file.get('display_name') or file.get('filename')),
                             'metadata_present':bool(file.get('id')), 'downloaded':False,
                             'file_link_operation':'UNKNOWN'})
        result['attachment_metadata']=metadata
        result['workflow']='PARTIAL_SOURCE_AND_EXTRACTION_ONLY' if summaries else 'NO_ASSIGNMENTS_IN_SELECTED_SAMPLE'
        result['result']='BOUNDED_SAMPLE_COMPLETE'
    except gate.Rejected as error:
        result['result']='STOPPED';result['reason']=str(error)
    except Exception:
        result['result']='STOPPED';result['reason']='local_acceptance_processing_failure'
    result['real_get_count']=session._requests
    print(json.dumps(result,ensure_ascii=False))
    return 0 if result['result']=='BOUNDED_SAMPLE_COMPLETE' else 1


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','head','manifest','manifest-sha256','config','config-sha256','private-parent','attempt'):
        p.add_argument('--'+name,required=True)
    p.add_argument('--protected-root',action='append',required=True)
    p.add_argument('--execute-reviewed',action='store_true',required=True)
    return run(p.parse_args())

if __name__=='__main__':
    raise SystemExit(main())
