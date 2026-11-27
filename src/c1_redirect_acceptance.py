"""C1-F redirect runner: separate preflight, one process/budget, independent pauses."""
import argparse
import json
import os
from pathlib import Path
import time
import secrets
import http.server
import c1_attachment_acceptance as prior
import c1_preflight as g
from c1_redirect_attachments import RedirectSession
from local_files import anchored_stream


def private_write(parent,name,value):
    identity=g.directory(parent,private=True)
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd);g.require((st.st_dev,st.st_ino)==identity,'control_parent_changed')
        out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(out,'w') as f:json.dump(value,f)
    finally:os.close(fd)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('repo','head','manifest','manifest-sha256','config','config-sha256','private-parent','attempt','source','review'):
        p.add_argument('--'+name,required=True)
    p.add_argument('--protected-root',action='append',required=True)
    p.add_argument('--preflight-only',action='store_true')
    p.add_argument('--browser-check',action='store_true')
    p.add_argument('--new-user-authorized-continuation',action='store_true')
    a=p.parse_args();base=prior.session(a)
    review_raw=g.regular_bytes(a.review)
    reviewed=json.loads(review_raw)
    g.require(reviewed.get('manifest_sha256')==base._auth.manifest_sha256 and reviewed.get('source_hashes')==dict(base._source_hashes),'review_binding_changed')
    g.require(reviewed.get('redirect_policy')=='PAUSE_EXACT_EXTERNAL_URL_FOR_INDEPENDENT_REVIEW','redirect_policy_missing')
    carry=None
    if reviewed.get('carry_receipt'):
        g.require(a.new_user_authorized_continuation,'new_user_authorization_required_after_terminal')
        carry=(reviewed['carry_receipt']['path'],reviewed['carry_receipt']['sha256'])
    s=RedirectSession(base._auth,base._binding,a.source,base._source_hashes,g.digest(review_raw),carry=carry)
    if a.preflight_only:
        s._check();print(json.dumps({'decision':'PREFLIGHT_PASS','real_get_count':0,'credential_reads':0,'files':3}));return
    parent=Path(a.private_parent);pending_number=0
    def approve(record):
        nonlocal pending_number
        pending_number+=1
        label='redirect-review-'+str(pending_number)
        private_write(parent,label+'-pending.json',record)
        pending_hash=g.digest(g.regular_bytes(parent/(label+'-pending.json')))
        print(json.dumps({'event':'INDEPENDENT_DOMAIN_REVIEW_REQUIRED','review_number':pending_number,
                          'hostname':record['hostname'],'real_get_count':s._requests,'status':record['chain'][-1]['status']}),flush=True)
        approval=parent/(label+'-approval.json');deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            g.require(s._check()==s._snapshot,'authorization_state_changed')
            g.require(g.digest(g.regular_bytes(parent/(label+'-pending.json')))==pending_hash,'pending_control_changed')
            if approval.exists():return json.loads(g.regular_bytes(approval))
            time.sleep(0.5)
        raise g.Rejected('independent_review_timeout')
    result={'real_get_count':0,'files':[],'status':'STOPPED','retries':0}
    try:
        s.admit()
        for row in s._plan:
            if row[0] not in s._blocked:result['files'].append(s.download(row[0],approve))
        result['status']='COMPLETE_THREE_BODIES' if not s._blocked else 'REMAINING_SCOPE_COMPLETE_PRIOR_FILE_BLOCKED'
        if a.browser_check and not s._blocked:
            fid=next(row[0] for row in s._plan if row[3]=='application/pdf')
            nonce=secrets.token_hex(32)
            private_write(parent,'browser-job.json',{'url':next(row[1] for row in s._plan if row[0]==fid),'nonce':nonce,'relay':'http://127.0.0.1:18591/file'})
            class Relay(http.server.BaseHTTPRequestHandler):
                def setup(self):self.request.settimeout(5);super().setup()
                def log_message(self,*args):pass
                def do_POST(self):
                    if self.path!='/file' or self.headers.get('Host')!='127.0.0.1:18591' or not secrets.compare_digest(self.headers.get('X-C1-Browser',''),nonce):
                        self.send_error(403);return
                    if result.get('browser_requested'):
                        self.send_error(409);return
                    result['browser_requested']=True
                    try:
                        entry=s.download(fid,approve,purpose='browser')
                        original=next(f for f in result['files'] if f['file_id']==fid)
                        g.require(entry['sha256']==original['sha256'],'browser_file_version_changed')
                        g.require(s._check()==s._snapshot,'authorization_state_changed')
                        with anchored_stream(Path(a.private_parent)/('c1-private-'+a.attempt)/entry['response']) as body:
                            raw=body.read(10_000_001)
                        g.require(len(raw)==entry['bytes'] and g.digest(raw)==entry['sha256'],'browser_delivery_changed')
                        self.send_response(200);self.send_header('Content-Type','application/pdf');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw);self.wfile.flush()
                        result['browser_file']=entry;result['browser_delivered']=True
                    except (g.Rejected,OSError):
                        result['browser_error']='CONTROLLED_BROWSER_READ_REJECTED';self.send_error(502)
            with http.server.HTTPServer(('127.0.0.1',18591),Relay) as server:
                server.timeout=1
                print(json.dumps({'event':'CONTROLLED_BROWSER_READY','real_get_count':s._requests}),flush=True)
                deadline=time.monotonic()+120
                while not result.get('browser_requested') and time.monotonic()<deadline:server.handle_request()
            if not result.get('browser_file'):result['browser_status']='NOT_VERIFIED'
            else:result['browser_status']='REAL_OFFICIAL_URL_DELIVERY_BROWSER_VISIBILITY_SEPARATE'

    except g.Rejected as error:result['reason']=str(error)
    except Exception:result['reason']='local_acceptance_failure'
    result.update(real_get_count=s._requests,download_bytes=s._total,hops=s.hops)
    private_write(parent,'redirect-receipt-'+a.attempt+'.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('files','hops','browser_file')}|{'attachment_bodies':len(result['files'])}),flush=True)

if __name__=='__main__':main()
