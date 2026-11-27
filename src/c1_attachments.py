"""C1-F exact cached attachment reads through C1-L; no discovery/retry/redirect.

正文及签名URL只留私有隔离。隐藏标记不改变；服务端拒绝立即终止。
"""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, parse_qsl
from email.message import Message
import c1_live as live
import c1_preflight as g
from local_files import exact_references

_LOADED_CODE = sys._getframe().f_code
MAX_FILE = 10_000_000
MAX_TOTAL = 20_000_000


def source_plan(source, origin):
    source = Path(source)
    g.directory(source, private=True)
    names = ['response-%02d.json' % n for n in range(1, 8)]
    raws = {n:g.regular_bytes(source/n) for n in names}
    assignments = json.loads(raws[names[2]])
    notices = json.loads(raws[names[3]])
    g.require(type(assignments) is list and len(assignments)==7 and type(notices) is list and len(notices)==4, 'sample_changed')
    courses = {str(a['course_id']) for a in assignments}
    g.require(len(courses)==1, 'course_binding')
    course = next(iter(courses)); files=[]
    for n in names[4:]:
        body=json.loads(raws[n]); fid=str(body['id']); url=body.get('url',''); u=urlsplit(url)
        g.require(fid.isdigit() and u.scheme=='https' and u.netloc==urlsplit(origin).netloc
                  and not u.username and not u.password and not u.fragment
                  and u.port in (None,443) and u.path==f'/files/{fid}/download'
                  and not re.search(r'[\\\x00-\x20\x7f]',url), 'attachment_url_rejected')
        pairs=parse_qsl(u.query,keep_blank_values=True)
        g.require(len({k for k,v in pairs})==len(pairs) and set(k for k,v in pairs)<={'download_frd','verifier'}
                  and all(v for k,v in pairs), 'attachment_query_rejected')
        refs=tuple(i for i,a in enumerate(assignments) if fid in exact_references(a,course,origin))
        g.require(refs and body.get('locked_for_user') is False and not body.get('locked',False)
                  and type(body.get('size')) is int and 0<body['size']<=MAX_FILE, 'attachment_identity_rejected')
        name=body.get('filename'); mime=body.get('content-type')
        g.require(isinstance(name,str) and Path(name).name==name and name not in ('.','..')
                  and mime in ('application/pdf','application/zip')
                  and name.lower().endswith('.pdf' if mime=='application/pdf' else '.zip'), 'attachment_type_rejected')
        files.append((fid,url,name,mime,body['size'],refs))
    g.require(len({f[0] for f in files})==3 and sum(f[4] for f in files)<=MAX_TOTAL,'attachment_set_rejected')
    return tuple(files), tuple((n,g.digest(raws[n])) for n in names)


class AttachmentSession(live.LiveSession):
    """Frozen three-file scope; first failure terminal; no new profile request."""
    def __init__(self, authorization, binding, source, source_hashes):
        super().__init__(authorization,binding,budget=10)
        self._source=str(Path(source).absolute())
        self._source_hashes=tuple(tuple(x) for x in source_hashes)
        self._plan, observed=source_plan(self._source,authorization.instance)
        g.require(observed==self._source_hashes,'cached_source_changed')
        self._attachment_seal=(self._source,self._source_hashes,self._plan,AttachmentSession.download,
                               AttachmentSession._policy_check,source_plan)
        self._total=0

    def _policy_check(self):
        a=self._auth
        g.require(a.mode=='live' and a.method=='GET' and a.formal_writes is False
                  and a.endpoints==tuple(f[1] for f in self._plan), 'scope_invalid')
        g.require(self._seal==(self._auth,self._binding,10,self._opener,live.canvas.API.request,
                  self._opener.open.__func__,live.NoRedirect.redirect_request), 'execution_replaced')
        g.require(self._attachment_seal==(self._source,self._source_hashes,self._plan,AttachmentSession.download,
                  AttachmentSession._policy_check,source_plan),'attachment_scope_replaced')
        for module,raw in live._DEPENDENCIES.values():
            g.require(Path(module.__file__).absolute()==Path(a.repo)/'src'/Path(module.__file__).name
                      and g.regular_bytes(Path(module.__file__).absolute())==raw,'loaded_client_changed')
        for module,code in ((live,live._LOADED_CODE),(sys.modules[__name__],_LOADED_CODE)):
            path=Path(module.__file__).absolute()
            g.require(path==Path(a.repo)/'src'/path.name and compile(g.regular_bytes(path),str(path),'exec',dont_inherit=True,optimize=sys.flags.optimize)==code,'loaded_adapter_changed')
        plan, hashes=source_plan(self._source,a.instance)
        g.require((plan,hashes)==(self._plan,self._source_hashes),'cached_source_changed')

    def request(self,*args,**kwargs):
        self._state='failed'
        raise g.Rejected('json_route_disabled')

    def download(self, fid):
        with self._lock:
            g.require(self._state=='ready','attempt_terminal');self._state='failed'
            try:
                g.require(self._check()==self._snapshot,'authorization_state_changed')
                row=next((f for f in self._plan if f[0]==fid),None)
                g.require(row is not None and fid not in self._used_endpoints,'attachment_scope_rejected')
                _,url,name,mime,size,_=row
                if self._api is None:
                    meta=live.credentials.inspect_credential(g.SERVICE)
                    g.require(meta['status']=='present' and meta['account']==self._auth.credential_account,'credential_unavailable')
                    token=live.credentials.read(g.SERVICE);g.require(bool(token),'credential_unavailable')
                    self._api=live.canvas.API(self._auth.instance,token)
                    self._api_identity=(self._api,self._api.base,self._api.token);token=None
                g.require((self._api,self._api.base,self._api.token)==self._api_identity and 'request' not in self._api.__dict__,'client_replaced')
                def dispatch(req):
                    g.require(self._check()==self._snapshot,'authorization_state_changed')
                    g.require(req.get_method()=='GET' and req.data is None and req.full_url==url
                              and urlsplit(req.full_url).netloc==urlsplit(self._auth.instance).netloc,'wire_scope_rejected')
                    g.require(self._requests<10 and self._total+size<=MAX_TOTAL,'budget_exhausted')
                    self._requests+=1;self._used_endpoints.add(fid)
                    return self._opener.open(req,timeout=10)
                with live.canvas.API.request(self._api,url,boundary=dispatch) as response:
                    g.require(response.status==200 and response.geturl()==url,'response_identity_rejected')
                    g.require(response.headers.get('Content-Type','').split(';')[0].strip().lower()==mime
                              and not response.headers.get('Content-Encoding'),'content_type_rejected')
                    length=response.headers.get('Content-Length')
                    g.require(length is None or length.isdigit() and int(length)==size,'content_length_rejected')
                    disposition=Message();disposition['content-disposition']=response.headers.get('Content-Disposition','')
                    filename=disposition.get_filename()
                    g.require(filename is None or filename==name,'filename_identity_rejected')
                    raw=response.read(min(MAX_FILE,size,MAX_TOTAL-self._total)+1)
                    self._total+=len(raw)
                    g.require(len(raw)==size and self._total<=MAX_TOTAL,'body_size_rejected')
                    g.require(raw.startswith(b'%PDF-') if mime=='application/pdf' else raw.startswith(b'PK\x03\x04'),'body_signature_rejected')
                g.require(self._check()==self._snapshot,'authorization_state_changed')
                self._store(raw)
                self._state='complete' if len(self._used_endpoints)==3 else 'ready'
                return {'file_id':fid,'response':f'response-{self._requests:02d}.json','sha256':g.digest(raw),'bytes':len(raw),'mime':mime}
            except g.Rejected as e:
                self._terminal_reason=str(e);raise
            except Exception:
                self._terminal_reason='attachment_transport_failure'
                raise g.Rejected(self._terminal_reason) from None
