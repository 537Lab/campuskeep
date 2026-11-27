"""C1-F reviewed redirect delivery: exact3 files, pinned network, private streams.

未知域仅暂停审核，绝不自动跟随。所有URL与签名只存私有控制文件。
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time
from email.message import Message
from urllib.parse import urlsplit
from urllib.request import Request
import c1_attachments as old
import c1_redirects as wire
import c1_live as live
import c1_preflight as g

_LOADED_CODE=sys._getframe().f_code


class RedirectSession(old.AttachmentSession):
    def __init__(self,authorization,binding,source,source_hashes,review_sha,carry=None):
        super().__init__(authorization,binding,source,source_hashes)
        self._wire=wire.PinnedTransport();self._review_sha=review_sha
        self._redirect_seal=(self._wire,self._wire.open.__func__,wire.public_addresses,wire.PinnedHTTPS.connect,
                             RedirectSession.download,review_sha)
        self.hops=[];self._completed=set();self._last_file_bytes=0;self._browser_reads=0
        self._names={}
        for n in (5,6,7):
            meta=json.loads(g.regular_bytes(Path(self._source)/f'response-{n:02}.json'))
            names=tuple(dict.fromkeys(x for x in (meta.get('filename'),meta.get('display_name')) if isinstance(x,str) and x))
            g.require(names and all(Path(x).name==x and x not in ('.','..') and not any(ord(c)<32 or ord(c)==127 for c in x) and '\\' not in x for x in names),'metadata_name_invalid')
            self._names[str(meta['id'])]=names
        self._carry=carry;self._blocked=frozenset();self._baseline=(0,0)
        if carry is not None:
            path,sha=carry
            g.directory(Path(path).parent,private=True)
            raw=g.regular_bytes(path);g.require(g.digest(raw)==sha,'carry_receipt_changed')
            receipt=json.loads(raw)
            g.require(receipt['status']=='STOPPED' and not receipt['files'] and receipt['retries']==0
                      and 0<receipt['real_get_count']<10 and receipt['download_bytes']==0,'carry_receipt_invalid')
            aliases={r['file_alias'] for r in receipt['hops'] if r['purpose']=='attachment'}
            self._blocked=frozenset(row[0] for i,row in enumerate(self._plan,1) if 'F'+str(i) in aliases)
            g.require(self._blocked,'carry_failed_identity_missing')
            self._baseline=(receipt['real_get_count'],receipt['download_bytes'])
            self._requests,self._total=self._baseline;self.hops=list(receipt['hops'])
        self._carry_seal=(self._carry,self._baseline,self._blocked,tuple(sorted(self._names.items())))
    def _policy_check(self):
        super()._policy_check()
        g.require(self._carry_seal==(self._carry,self._baseline,self._blocked,tuple(sorted(self._names.items()))),'carry_scope_replaced')
        if self._carry is not None:
            g.require(g.digest(g.regular_bytes(self._carry[0]))==self._carry[1]
                      and self._requests>=self._baseline[0] and self._total>=self._baseline[1],'carry_accounting_rejected')
        g.require(self._redirect_seal==(self._wire,self._wire.open.__func__,wire.public_addresses,wire.PinnedHTTPS.connect,
                    RedirectSession.download,self._review_sha),'redirect_execution_replaced')
        for name,code in ((__name__,_LOADED_CODE),(wire.__name__,wire._LOADED_CODE)):
            module=sys.modules[name];p=Path(module.__file__).absolute()
            g.require(p==Path(self._auth.repo)/'src'/p.name and compile(g.regular_bytes(p),str(p),'exec',dont_inherit=True,optimize=sys.flags.optimize)==code,'redirect_loaded_source_changed')
    def _new_file(self,name):
        # Reuse C1-L anchored root creation and exclusive storage; marker is not a body.
        if self._root_id is None:
            self._store(b'')
        root=Path(self._auth.isolated_root)
        fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd);g.require((info.st_dev,info.st_ino)==self._root_id,'isolation_changed')
            out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
            return os.fdopen(out,'wb')
        finally:os.close(fd)
    def _review_redirect(self,url,fid,chain,approve):
        # Approval callback may inspect controls, never sends network or resets counters.
        a=self._auth;url,host=wire.checked_url(url)
        record={'attempt':a.attempt_id,'fid':fid,'url':url,'url_sha256':g.digest(url.encode()),
                'hostname':host,'port':443,'manifest_sha256':a.manifest_sha256,
                'config_sha256':a.config_sha256,'source_hashes':dict(self._source_hashes),
                'real_get_count':self._requests,'download_bytes':self._total,'chain':chain}
        sealed=json.dumps(record,sort_keys=True)
        approval=approve(record)
        g.require(json.dumps(record,sort_keys=True)==sealed and self._check()==self._snapshot,'pending_changed')
        g.require(approval.get('decision')=='REDIRECT_APPROVED' and all(approval.get(k)==record[k] for k in
                  ('attempt','fid','url_sha256','hostname','port','manifest_sha256','config_sha256'))
                  and type(approval.get('expires_at')) in (int,float) and time.time()<approval['expires_at']<=time.time()+600,'redirect_not_approved')
    def _initial_request(self,url):
        if self._api is None:
            meta=live.credentials.inspect_credential(g.SERVICE)
            g.require(meta['status']=='present' and meta['account']==self._auth.credential_account,'credential_unavailable')
            token=live.credentials.read(g.SERVICE);g.require(bool(token),'credential_unavailable')
            self._api=live.canvas.API(self._auth.instance,token);token=None
            self._api_identity=(self._api,self._api.base,self._api.token)
        g.require((self._api,self._api.base,self._api.token)==self._api_identity and 'request' not in self._api.__dict__,'client_replaced')
        return live.canvas.API.request(self._api,url,boundary=lambda req:req)
    def download(self,fid,approve,purpose='attachment'):
        with self._lock:
            ready=self._state=='ready' and purpose=='attachment' or self._state=='complete' and purpose=='browser'
            self._state='failed';g.require(ready,'attempt_terminal')
            output=None
            try:
                g.require(self._check()==self._snapshot,'authorization_state_changed')
                row=next((f for f in self._plan if f[0]==fid),None)
                g.require(row and fid not in self._blocked and purpose in ('attachment','browser'),'attachment_scope_rejected')
                if purpose=='browser':
                    g.require(len(self._completed)==3 and self._browser_reads==0 and row[3]=='application/pdf','browser_scope_rejected')
                    self._browser_reads+=1
                else:g.require(fid not in self._completed,'attachment_scope_rejected')
                _,url,name,mime,size,_=row
                initial=url;seen=set();chain=[]
                for hop in range(10):
                    url,host=wire.checked_url(url)
                    g.require(url not in seen,'redirect_loop');seen.add(url)
                    # Only original exact Canvas URL carries authentication. Every redirect is clean.
                    req=self._initial_request(url) if hop==0 else Request(url,headers={'User-Agent':'CampusKeep/1.0'})
                    g.require(req.get_method()=='GET' and req.data is None and req.full_url==url,'wire_scope_rejected')
                    if hop:
                        g.require(not any(k.lower() in ('authorization','cookie','proxy-authorization','referer') for k,v in req.header_items()),'redirect_auth_leak')
                    g.require(self._check()==self._snapshot,'authorization_state_changed')
                    g.require(self._requests<10,'request_budget_exhausted')
                    self._requests+=1
                    with self._wire.open(req,timeout=10) as response:
                        g.require(response.geturl()==url,'response_identity_rejected')
                        status=response.status
                        safe={'file_alias':'F'+str(next(i for i,r in enumerate(self._plan,1) if r[0]==fid)),
                              'status':status,'scheme':'https','hostname':host,'hop':hop,
                              'authorization_sent':any(k.lower()=='authorization' for k,v in req.header_items()),'purpose':purpose}
                        self.hops.append(safe)
                        if status in (301,302,303,307,308):
                            locations=response.headers.get_all('Location') if hasattr(response.headers,'get_all') else [response.headers.get('Location')]
                            g.require(locations and len(locations)==1 and locations[0],'redirect_location_missing')
                            target,target_host=wire.checked_url(locations[0],url)
                            safe.update(target_scheme='https',target_hostname=target_host,cross_origin=urlsplit(target).netloc!=urlsplit(url).netloc)
                            with self._new_file(f'location-{self._requests:02d}.json') as control:
                                control.write(json.dumps({'file_id':fid,'from_url':url,'status':status,'location':target,
                                                         'manifest_sha256':self._auth.manifest_sha256,'requests':self._requests}).encode())
                            g.require(target not in seen,'redirect_loop')
                            g.require(hop<9,'redirect_limit')
                            chain.append(dict(safe))
                        else:
                            g.require(status==200,'HTTP_'+str(status))
                            g.require(all(len(response.headers.get_all(k,[]))==n for k,n in (('Content-Length',1),('Content-Type',1)))
                                      and len(response.headers.get_all('Content-Disposition',[]))<=1,'duplicate_headers_rejected')
                            g.require(response.headers.get('Content-Type','').split(';')[0].strip().lower()==mime
                                      and not response.headers.get_all('Content-Encoding',[]) and not response.headers.get_all('Transfer-Encoding',[]),'content_type_rejected')
                            length=response.headers.get('Content-Length','')
                            g.require(length.isdigit() and int(length)==size,'content_length_rejected')
                            msg=Message();msg['content-disposition']=response.headers.get('Content-Disposition','')
                            g.require(msg.get_filename() is None or msg.get_filename() in self._names[fid],'filename_identity_rejected')
                            g.require(size<=old.MAX_FILE and self._total+size<=old.MAX_TOTAL,'body_budget_exhausted')
                            output=('browser-' if purpose=='browser' else 'file-')+fid+('.pdf' if mime=='application/pdf' else '.zip')
                            digest=hashlib.sha256();count=0;magic=b''
                            with self._new_file(output) as stream:
                                while count<size:
                                    block=response.read(min(65536,size-count))
                                    g.require(block,'body_truncated')
                                    g.require(len(block)<=min(65536,size-count),'body_size_rejected')
                                    count+=len(block);self._total+=len(block)
                                    g.require(count<=old.MAX_FILE and self._total<=old.MAX_TOTAL,'body_budget_exhausted')
                                    magic=(magic+block)[:8];digest.update(block);stream.write(block)
                                stream.flush();os.fsync(stream.fileno())
                            g.require(magic.startswith(b'%PDF-') if mime=='application/pdf' else magic.startswith(b'PK\x03\x04'),'body_signature_rejected')
                            g.require(self._check()==self._snapshot,'authorization_state_changed')
                            self._completed.add(fid);self._state='complete' if len(self._completed)==3 else 'ready'
                            return {'file_id':fid,'response':output,'sha256':digest.hexdigest(),'bytes':count,'mime':mime,'purpose':purpose}
                    # Response/socket closed before human-independent domain review; no target DNS yet.
                    if urlsplit(target).netloc!=urlsplit(self._auth.instance).netloc:
                        self._review_redirect(target,fid,chain,approve)
                    else:
                        g.require(urlsplit(target).path==urlsplit(initial).path,'same_origin_file_identity_rejected')
                    url=target
                raise g.Rejected('redirect_limit')
            except Exception as error:
                # Failed/partial outputs are never returned or indexed; retain private evidence.
                self._terminal_reason=str(error) if isinstance(error,g.Rejected) else 'attachment_transport_failure'
                raise g.Rejected(self._terminal_reason) from None
