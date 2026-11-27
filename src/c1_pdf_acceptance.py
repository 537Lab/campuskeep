"""C1-FR2: one previously unattempted PDF, fresh review and carried3GET.

No old verdict, ZIP, second PDF, browser, discovery or automatic recovery route.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit,unquote
import c1_preflight as g
import c1_live as live
from c1_attachments import source_plan
from c1_redirect_attachments import RedirectSession
from c1_redirect_acceptance import private_write

_LOADED_CODE=sys._getframe().f_code


class PDFSession(RedirectSession):
    def __init__(self,authorization,binding,source,review_path,review_sha256):
        raw=g.regular_bytes(review_path)
        g.require(g.digest(raw)==review_sha256,'fresh_review_hash_mismatch')
        r=json.loads(raw)
        g.require(r.get('decision')=='PRELIVE_APPROVED' and r.get('phase')=='C1-FR2'
                  and r.get('repo')==authorization.repo and r.get('head')==authorization.head
                  and r.get('manifest_sha256')==authorization.manifest_sha256
                  and r.get('config_sha256')==authorization.config_sha256
                  and r.get('attempt')==authorization.attempt_id
                  and r.get('private_parent')==authorization.isolated_parent
                  and type(r.get('expires_at')) in (int,float) and time.time()<r['expires_at']
                  and r.get('target_alias')=='F2' and r.get('target_metadata_response')=='response-06.json'
                  and r.get('previous_get_count')==3 and r.get('new_get_limit')==7
                  and r.get('total_get_limit')==10,'fresh_review_scope_rejected')
        plan,hashes=source_plan(source,authorization.instance)
        g.require(r.get('source_hashes')==dict(hashes),'fresh_source_binding_rejected')
        target=plan[1]
        g.require(target[3]=='application/pdf' and target[5]==(2,),'single_pdf_assignment_binding_rejected')
        carry=r.get('carry_receipt',{})
        g.require(set(carry)=={'path','sha256'},'prior_receipt_required')
        self._review_path=review_path;self._fresh_sha=review_sha256
        self._target_fid=target[0];self._target_url=target[1]
        self._hosts=tuple(r.get('approved_redirect_hosts',[]))
        g.require(0<len(self._hosts)<=4 and len(set(self._hosts))==len(self._hosts),'approved_hosts_required')
        from c1_redirects import checked_url
        g.require(all(checked_url('https://'+h+'/')[1]==h for h in self._hosts),'approved_host_invalid')
        self._delivery_hosts=tuple(r.get('delivery_filename_hosts',[]))
        g.require(set(self._delivery_hosts).issubset(self._hosts),'delivery_hosts_invalid')
        super().__init__(authorization,binding,source,hashes,review_sha256,carry=(carry['path'],carry['sha256']))
        g.require(self._baseline==(3,0) and self._target_fid not in self._blocked
                  and self._blocked==frozenset([plan[0][0]]),'prior_accounting_scope_rejected')
        self._single_seal=(self._review_path,self._fresh_sha,self._target_fid,self._target_url,
                           self._hosts,self._delivery_hosts,PDFSession.download,PDFSession._review_redirect)
    def _policy_check(self):
        super()._policy_check()
        g.require(self._single_seal==(self._review_path,self._fresh_sha,self._target_fid,self._target_url,
                  self._hosts,self._delivery_hosts,PDFSession.download,PDFSession._review_redirect),'single_scope_replaced')
        raw=g.regular_bytes(self._review_path)
        g.require(g.digest(raw)==self._fresh_sha and time.time()<json.loads(raw)['expires_at'],'fresh_review_changed_or_expired')
        p=Path(__file__).absolute()
        g.require(p==Path(self._auth.repo)/'src/c1_pdf_acceptance.py' and compile(g.regular_bytes(p),str(p),'exec',dont_inherit=True,optimize=sys.flags.optimize)==_LOADED_CODE,'loaded_pdf_boundary_changed')
    def _initial_request(self,url):
        g.require(url==self._target_url,'non_target_pdf_rejected')
        return super()._initial_request(url)
    def _review_redirect(self,url,fid,chain,approve):
        # This phase never pauses to widen permission. Unknown CDN is terminal before DNS.
        from c1_redirects import checked_url
        url,host=checked_url(url)
        g.require(fid==self._target_fid and host in self._hosts,'unapproved_pdf_redirect_host')
        if host in self._delivery_hosts:
            g.require(unquote(urlsplit(url).path.rsplit('/',1)[-1]) in self._names[fid],'redirect_pdf_filename_identity_rejected')
        g.require(self._check()==self._snapshot,'authorization_state_changed')
    def download(self,fid=None,approve=None,purpose='attachment'):
        if fid is None:fid=self._target_fid
        if fid!=self._target_fid or purpose!='attachment':
            self._state='failed';raise g.Rejected('single_pdf_only')
        result=super().download(fid,None,purpose='attachment')
        self._state='complete'
        return result


def session(a):
    # Read approval once and pin raw bytes supplied by the independent reviewer.
    raw=g.regular_bytes(a.review);g.require(g.digest(raw)==a.review_sha256,'fresh_review_hash_mismatch')
    r=json.loads(raw)
    cfg=json.loads(g.regular_bytes(a.config))
    plan,_=source_plan(a.source,cfg['canvas_url'])
    auth=g.Authorization(a.repo,a.head,a.manifest,a.manifest_sha256,a.config,a.config_sha256,
        cfg['canvas_url'],a.config_sha256,g.SERVICE,live.credentials.account_name(),a.private_parent,
        str(Path(a.private_parent)/('c1-private-'+a.attempt)),a.attempt,time.monotonic()+600,
        tuple(a.protected_root),endpoints=tuple(f[1] for f in plan),mode='live')
    binding=g.CredentialBinding(auth.config_id,auth.instance,g.SERVICE,auth.credential_account,'KEYCHAIN')
    return PDFSession(auth,binding,a.source,a.review,a.review_sha256)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('repo','head','manifest','manifest-sha256','config','config-sha256','private-parent','attempt','source','review','review-sha256'):
        p.add_argument('--'+k,required=True)
    p.add_argument('--protected-root',action='append',required=True)
    p.add_argument('--preflight-only',action='store_true')
    a=p.parse_args();s=session(a)
    if a.preflight_only:
        s._check();print(json.dumps({'decision':'PREFLIGHT_PASS','previous_get_count':3,'new_get_count':0,'credential_reads':0,'allowed_pdf_count':1}));return 0
    result={'status':'STOPPED','files':[],'retries':0,'previous_get_count':3}
    try:
        s.admit();result['files'].append(s.download());result['status']='ONE_PDF_DOWNLOADED'
    except g.Rejected as e:result['reason']=str(e)
    except Exception:result['reason']='local_acceptance_failure'
    result.update(new_get_count=s._requests-3,total_get_count=s._requests,download_bytes=s._total,hops=s.hops)
    private_write(a.private_parent,'pdf-receipt-'+a.attempt+'.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('files','hops')}|{'pdf_count':len(result['files'])}),flush=True)
    return 0 if result['status']=='ONE_PDF_DOWNLOADED' else 1

if __name__=='__main__':raise SystemExit(main())
