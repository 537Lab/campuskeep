"""Reviewed C1-F attachment-only runner. No profile/authentication probe or sync.

预检与执行分开；审核输入不在运行时刷新。 stdout匿名，正文只写私有。
"""
import argparse
import json
import os
from pathlib import Path
import time
import c1_preflight as g
import c1_live as live
from c1_attachments import AttachmentSession, source_plan


def session(a):
    cfg=json.loads(g.regular_bytes(a.config))
    reviewed=json.loads(g.regular_bytes(a.review))
    g.require(reviewed['decision']=='PRELIVE_APPROVED' and reviewed['manifest_sha256']==a.manifest_sha256,'independent_approval_missing')
    # Source hashes are independently pinned, never refreshed as execution expectations.
    hashes=tuple((k,v) for k,v in reviewed['source_hashes'].items())
    plan,observed=source_plan(a.source,cfg['canvas_url'])
    g.require(dict(observed)==dict(hashes),'cached_source_changed')
    authorization=g.Authorization(a.repo,a.head,a.manifest,a.manifest_sha256,a.config,a.config_sha256,
        cfg['canvas_url'],a.config_sha256,g.SERVICE,live.credentials.account_name(),a.private_parent,
        str(Path(a.private_parent)/('c1-private-'+a.attempt)),a.attempt,time.monotonic()+600,
        tuple(a.protected_root),endpoints=tuple(f[1] for f in plan),mode='live')
    binding=g.CredentialBinding(a.config_sha256,authorization.instance,g.SERVICE,authorization.credential_account,'KEYCHAIN')
    return AttachmentSession(authorization,binding,a.source,tuple(observed))


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','head','manifest','manifest-sha256','config','config-sha256','private-parent','attempt','source','review'):
        p.add_argument('--'+name,required=True)
    p.add_argument('--protected-root',action='append',required=True)
    p.add_argument('--preflight-only',action='store_true')
    a=p.parse_args();s=session(a)
    if a.preflight_only:
        s._check()
        print(json.dumps({'decision':'PREFLIGHT_PASS','real_get_count':0,'credential_reads':0,'files':3,'redirect_policy':'REJECT_ALL'}));return 0
    result={'real_get_count':0,'files':[],'status':'STOPPED','retries':0}
    try:
        s.admit()
        for row in s._plan:result['files'].append(s.download(row[0]))
        result['status']='COMPLETE_THREE_BODIES'
    except g.Rejected as e:result['reason']=str(e)
    result['real_get_count']=s._requests
    # Persist private identity-bearing receipt separately; stdout is anonymous.
    receipt=Path(a.private_parent)/('attachment-receipt-'+a.attempt+'.json')
    with receipt.open('x',encoding='utf-8') as f:json.dump(result,f)
    print(json.dumps({k:v for k,v in result.items() if k!='files'}|{'attachment_bodies':len(result['files']),'download_bytes':s._total}))
    return 0 if result['status']=='COMPLETE_THREE_BODIES' else 1

if __name__=='__main__':raise SystemExit(main())
