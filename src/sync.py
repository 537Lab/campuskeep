#!/usr/bin/python3
"""Read-only Canvas mirror. Standard library only; no LLM dependency."""
import argparse, datetime as dt, hashlib, html, json, os, re, shutil, sqlite3, subprocess, sys, time, stat, ctypes
from platform_compat import atomic_replace_with_retry, fit_path_for_windows, lock_file, safe_proxy_handler, sanitize_filename_segment
import concurrent.futures, threading, tempfile
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit, parse_qsl, quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from power_state import Deferred, ensure_awake, schedule_state
from sync_checkpoint import Checkpoint
from assignment_provenance import page_metadata, make_receipt, due_state, numeric_id, origin
from deadline_authority import identity_receipt
from settings import load_config, MIRROR_NAME

BASE = Path(__file__).resolve().parent
UTC = dt.timezone.utc

# A repair may move the copy, but cannot change the original hash of a version.
BIND_DOWNLOAD = """INSERT INTO downloads(scope,id,version,path,hash) VALUES(?,?,?,?,?)
                   ON CONFLICT(scope,id,version) DO UPDATE SET path=excluded.path
                   WHERE downloads.hash=excluded.hash"""

def now(): return dt.datetime.now(UTC).isoformat()
def packed(x): return json.dumps(x, ensure_ascii=False, sort_keys=True)
def digest(x): return hashlib.sha256(x).hexdigest()
def file_digest(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()
def safe(s):
    return sanitize_filename_segment(s, fallback='unnamed', max_utf16_units=140)
def atomic(p, data):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=p.name+'.', suffix='.tmp', dir=p.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        atomic_replace_with_retry(name, p)
    finally:
        if os.path.exists(name):
            try:
                os.unlink(name)
            except OSError:
                pass
def clean(x):
    # Signed download links and embedded access credentials must not persist in snapshots.
    if isinstance(x, dict):
        # Canvas generates a new preview session URL on each metadata GET.
        # It is an access capability, not file content/version/availability.
        # Stabilize only that field; retain all actual lock/availability states.
        return {k: ('[REDACTED_TRANSIENT_SESSION_URL]' if k == 'canvadoc_session_url'
                    else '[REDACTED]' if re.search(r'token|secret|password|authorization', k, re.I)
                    else clean(v)) for k,v in x.items()}
    if isinstance(x, list): return [clean(v) for v in x]
    if isinstance(x, str):
        return re.sub(r'https?://[^\s<>"\']+', lambda m: scrub_url(m.group()), x)
    return x
def scrub_url(s):
    try:
        u=urlsplit(s)
        q=[(k,v) for k,v in parse_qsl(u.query,keep_blank_values=True) if not re.search(r'token|signature|credential|verifier|key|sig|auth',k,re.I)]
        return urlunsplit((u.scheme,u.netloc,u.path,urlencode(q),''))
    except ValueError: return '[invalid URL]'
def plain(s): return html.unescape(re.sub('<[^>]+>', ' ', str(s)))

class CanvasFileLinkParser(HTMLParser):
    """Collect only file links tied to the current course from Canvas rich HTML."""
    ATTRS={'href','src','data-api-endpoint','data-file-url'}
    def __init__(self,course_id,canvas_base):
        super().__init__(convert_charrefs=True)
        self.course_id=str(course_id); self.canvas_base=urlsplit(canvas_base)
        self.ids=set()
    def handle_starttag(self,tag,attrs):
        for name,value in attrs:
            if name.lower() in self.ATTRS and value:
                self.add_url(value)
    def handle_startendtag(self,tag,attrs): self.handle_starttag(tag,attrs)
    def add_url(self,value):
        try: u=urlsplit(html.unescape(str(value)))
        except ValueError: return
        # Canvas rich content may contain external links. Never turn one into an
        # authenticated Canvas API lookup, even if its path happens to resemble
        # a Canvas file URL.
        scheme=(u.scheme or self.canvas_base.scheme).lower()
        if scheme!='https' or u.username is not None or u.password is not None: return
        if u.netloc:
            try:
                port=u.port or 443
                base_port=self.canvas_base.port or (443 if self.canvas_base.scheme.lower()=='https' else None)
            except ValueError: return
            if (u.hostname or '').lower()!=(self.canvas_base.hostname or '').lower() or port!=base_port: return
        match=re.search(r'(?:^|/)courses/'+re.escape(self.course_id)+r'/files/(\d+)(?:/(?:download|preview|render|show))?/?$',u.path)
        if match: self.ids.add(match.group(1))

def canvas_file_references(data,course_id,canvas_base):
    """Find course-local file IDs in Canvas HTML-bearing fields, including nested responses."""
    parser=CanvasFileLinkParser(course_id,canvas_base)
    html_fields={'description','message','body','syllabus_body','html','content','comment','lock_explanation'}
    def visit(value,key=''):
        if isinstance(value,dict):
            for child_key,child in value.items(): visit(child,child_key.lower())
        elif isinstance(value,list):
            for child in value: visit(child,key)
        elif isinstance(value,str) and key in html_fields and 'files/' in value.lower():
            # Canvas normally returns HTML directly; unescape once as well to
            # cover content that was HTML-escaped by an intermediate response.
            parser.feed(value)
            decoded=html.unescape(value)
            if decoded!=value: parser.feed(decoded)
    visit(data)
    return parser.ids

class Failure(Exception): pass
SAFE_FAILURE_REASONS={
    'canvas_keychain_credential_missing_or_locked','invalid_api_response',
    'invalid_json','network_error','network_unavailable_after_retries',
    'pagination_cross_origin','pagination_loop','pagination_shape_changed','pagination_link_invalid',
    'run_budget_exceeded_retry_scheduled','https_required','unsafe_redirect',
    'unsafe_metadata_storage','conflicting_source_identity','account_changed','invalid_profile',
}

def failure_reason(error):
    """Only fixed product codes may enter terminal/state diagnostics."""
    if isinstance(error,Deferred): return 'deferred_power_state'
    if isinstance(error,Failure):
        reason=str(error)
        if reason.startswith('profile_'): reason=reason[8:]
        if re.fullmatch(r'HTTP_\d{3}',reason) or reason in SAFE_FAILURE_REASONS: return reason
    if isinstance(error,OSError): return 'local_io_error'
    return 'unexpected_error'

class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != 'https': raise Failure('unsafe_redirect')
        nxt=super().redirect_request(req,fp,code,msg,headers,newurl)
        if urlsplit(req.full_url).netloc != urlsplit(newurl).netloc: nxt.remove_header('Authorization')
        return nxt
class API:
    def __init__(self, base, token):
        self.base=base.rstrip('/'); self.token=token; self.opener=build_opener(safe_proxy_handler(self.base), Redirect()); self.deadline=None
    def check_budget(self):
        ensure_awake()
        if self.deadline is not None and time.time() >= self.deadline:
            raise Failure('run_budget_exceeded_retry_scheduled')
    def request(self,url, download=False, *, boundary=None):
        if boundary is not None:
            # C1 owns admission, budget, no-redirect opener and response bounds.
            # Reuse the existing Canvas request construction; never enter retry loop.
            headers={'User-Agent':'CampusKeep/1.0'}
            if urlsplit(url).netloc.lower()==urlsplit(self.base).netloc.lower():
                headers['Authorization']='Bearer '+self.token
            return boundary(Request(url,headers=headers))
        self.check_budget()
        if urlsplit(url).scheme!='https': raise Failure('https_required')
        headers={'User-Agent':'CampusKeep/1.0'}
        if urlsplit(url).netloc==urlsplit(self.base).netloc: headers['Authorization']='Bearer '+self.token
        for attempt in range(3):
            self.check_budget()
            try: return self.opener.open(Request(url,headers=headers),timeout=30)
            except HTTPError as e:
                status=e.code; retry=e.headers.get('Retry-After',''); e.close()
                if status in (429,500,502,503,504) and attempt<2:
                    time.sleep(min(30,float(retry) if retry.isdigit() else 2**attempt)); continue
                raise Failure('HTTP_'+str(status)) from None
            except (URLError,TimeoutError,OSError):
                ensure_awake()
                if attempt<2: time.sleep(2**attempt); continue
                raise Failure('network_error') from None
    def get(self,path,params=None,receipt_pages=None):
        url=self.base+'/api/v1/'+path.lstrip('/')
        params=dict(params or {}); params['per_page']=100
        url+='?'+urlencode(params,doseq=True)
        result=[]; seen=set()
        while url:
            if url in seen: raise Failure('pagination_loop')
            if urlsplit(url).netloc!=urlsplit(self.base).netloc: raise Failure('pagination_cross_origin')
            seen.add(url)
            with self.request(url) as r:
                if receipt_pages is not None:
                    # Redirected/missing final response identity cannot certify the requested source.
                    final_url=r.geturl() if callable(getattr(r,'geturl',None)) else None
                    receipt_pages.append(page_metadata(url) if final_url==url else None)
                try: data=json.load(r)
                except (ValueError,UnicodeDecodeError): raise Failure('invalid_json') from None
                except (TimeoutError,OSError): raise Failure('network_error') from None
                links=','.join(r.headers.get_all('Link', [])) if hasattr(r.headers,'get_all') else r.headers.get('Link','')
            self.check_budget()
            if not isinstance(data,(list,dict)) or isinstance(data,dict) and 'errors' in data:
                raise Failure('invalid_api_response')
            next_links=[]
            for link in re.split(r',(?=\s*<)',links):
                relations=re.findall(r';\s*rel\s*=\s*(?:"([^"]*)"|([^;,\s]+))',link,re.I)
                if not any('next' in (quoted or token).split() for quoted,token in relations): continue
                target=re.match(r'\s*<([^<>]+)>\s*;',link)
                if target is None: raise Failure('pagination_link_invalid')
                next_links.append(target.group(1))
            if len(next_links)>1: raise Failure('pagination_link_invalid')
            if not isinstance(data,list):
                if len(seen)>1 or next_links: raise Failure('pagination_shape_changed')
                return data
            result.extend(data)
            url=urljoin(url,next_links[0]) if next_links else None
        return result

class Store:
    def __init__(self,root):
        self.root=root; root.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(root/'history.sqlite3',timeout=30)
        schema_version=self.db.execute('PRAGMA user_version').fetchone()[0]
        if schema_version>1:
            self.db.close()
            raise RuntimeError('history_database_created_by_newer_version')
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, status TEXT, finished TEXT);
        CREATE TABLE IF NOT EXISTS endpoints(scope TEXT, name TEXT, status TEXT, checked TEXT, last_success TEXT, PRIMARY KEY(scope,name));
        CREATE TABLE IF NOT EXISTS objects(scope TEXT, kind TEXT, id TEXT, body TEXT, hash TEXT, last_seen TEXT, first_missing TEXT, state TEXT, reason TEXT, PRIMARY KEY(scope,kind,id));
        CREATE TABLE IF NOT EXISTS changes(run TEXT, scope TEXT, kind TEXT, id TEXT, event TEXT, before TEXT, after TEXT);
        CREATE TABLE IF NOT EXISTS downloads(scope TEXT, id TEXT, version TEXT, path TEXT, hash TEXT, PRIMARY KEY(scope,id,version));
        CREATE TABLE IF NOT EXISTS observations(run TEXT, scope TEXT, kind TEXT, snapshot_hash TEXT, PRIMARY KEY(run,scope,kind));
        ''')
        self.db.execute('CREATE TABLE IF NOT EXISTS assignment_receipts(run TEXT,scope TEXT,kind TEXT,body TEXT,hash TEXT,PRIMARY KEY(run,scope,kind))')
        self.db.execute('CREATE TABLE IF NOT EXISTS assignment_bindings(run TEXT,scope TEXT,kind TEXT,id TEXT,object_hash TEXT,snapshot_hash TEXT,receipt_hash TEXT,raw_index INTEGER,due_state TEXT,PRIMARY KEY(run,scope,kind,id))')
        self.db.execute('CREATE TABLE IF NOT EXISTS identity_receipts(run TEXT,kind TEXT,body TEXT,hash TEXT,PRIMARY KEY(run,kind))')
        self.db.execute('CREATE TABLE IF NOT EXISTS observation_times(run TEXT,scope TEXT,kind TEXT,observed_at TEXT,PRIMARY KEY(run,scope,kind))')
        self.db.execute('CREATE TABLE IF NOT EXISTS observation_coverage(run TEXT,scope TEXT,kind TEXT,complete INTEGER NOT NULL,PRIMARY KEY(run,scope,kind))')
        if schema_version==0:
            self.db.execute('PRAGMA user_version=1')
        self.db.commit()
    def endpoint(self,scope,kind,status,stamp,commit=True):
        self.db.execute('INSERT INTO endpoints VALUES(?,?,?,?,?) ON CONFLICT(scope,name) DO UPDATE SET status=excluded.status,checked=excluded.checked,last_success=CASE WHEN excluded.status="ok" THEN excluded.checked ELSE endpoints.last_success END',(scope,kind,status,stamp,stamp if status=='ok' else None))
        if commit:self.db.commit()
    def ingest(self,scope,kind,data,stamp,complete=True,observed_at=None,request_receipt=None,transaction_hook=None,commit=True,complete_contexts=None):
        # Optional local metadata must commit or roll back with this observation.
        # The hook receives the active connection and must not commit it.
        # commit=False joins a caller-owned family transaction via a savepoint.
        if not commit and not self.db.in_transaction:
            raise ValueError("ingest_requires_active_transaction")
        observed_at=observed_at or stamp
        # A repeated identity is not a sequence of source edits. Reject conflicting
        # list rows atomically; identical duplicates are one observation.
        if isinstance(data,list):
            unique={}
            for index,item in enumerate(data):
                identity=str(item.get('id',item.get('url',index))) if isinstance(item,dict) else str(index)
                encoded=packed(clean(item))
                if identity in unique and unique[identity][0]!=encoded:
                    raise Failure('conflicting_source_identity')
                unique.setdefault(identity,(encoded,item))
        # Persist the immutable source evidence before updating canonical state.
        # If the following SQLite transaction fails, this may leave an unreferenced
        # raw snapshot, but never a canonical observation without its evidence.
        raw=packed(clean(data)); path=self.root/'raw'/scope/kind/(digest(raw.encode())+'.json')
        if not path.exists(): atomic(path,raw)
        items=data if isinstance(data,list) else [data]; present=set()
        if complete_contexts is not None:
            # Retain the full raw response, but reconcile only courses committed by this run.
            items = [row for row in items if row['context_code'] in complete_contexts]
            undated_contexts = {row['context_code'] for row in items if 'start_at' not in row}
        self.db.execute('BEGIN IMMEDIATE' if commit else 'SAVEPOINT store_ingest')
        try:
            receipt_hash=None
            assignment_source=(kind=='assignments' or re.fullmatch(r'assignment_[1-9][0-9]*',kind))
            if assignment_source:
                # Reobserving a run without transport proof must invalidate any old receipt.
                self.db.execute('DELETE FROM assignment_receipts WHERE run=? AND scope=? AND kind=?',(stamp,scope,kind))
                self.db.execute('DELETE FROM assignment_bindings WHERE run=? AND scope=? AND kind=?',(stamp,scope,kind))
                if request_receipt is not None and complete:
                    receipt_body=packed(request_receipt); receipt_hash=digest(receipt_body.encode())
                    self.db.execute('INSERT INTO assignment_receipts VALUES(?,?,?,?,?)',(stamp,scope,kind,receipt_body,receipt_hash))
            if scope=='account' and kind in ('profile','enrollments'):
                self.db.execute('DELETE FROM identity_receipts WHERE run=? AND kind=?',(stamp,kind))
                if request_receipt is not None and complete:
                    body=packed(request_receipt)
                    self.db.execute('INSERT INTO identity_receipts VALUES(?,?,?,?)',(stamp,kind,body,digest(body.encode())))
            for index,item in enumerate(items):
                if not isinstance(item,dict): item={'value':item}
                oid=str(item.get('id',item.get('url',index)))
                if oid in present:continue
                present.add(oid)
                body=packed(clean(item)); h=digest(body.encode())
                old=self.db.execute('SELECT body,hash,state FROM objects WHERE scope=? AND kind=? AND id=?',(scope,kind,oid)).fetchone()
                if complete_contexts is not None and old:
                    previous = json.loads(old[0])
                    if (previous.get('context_code') != item['context_code']
                            or (previous.get('start_at') and 'start_at' not in item)):
                        raise Failure('calendar_event_invalid')
                state='visible'; reason='observed_in_successful_response'
                if item.get('published') is False: state='unpublished'; reason='api_published_false'
                if item.get('hidden') is True or item.get('hidden_for_user') is True: state='hidden'; reason='api_hidden_flag'
                if item.get('locked_for_user') is True: state='locked'; reason='api_locked_for_user'
                if item.get('workflow_state')=='deleted': state='deleted'; reason='api_workflow_state_deleted'
                event='new' if old is None else ('restored' if old[2]=='missing' else 'updated')
                if old is None or h!=old[1] or old[2]=='missing':
                    self.db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',(stamp,scope,kind,oid,event,old[0] if old else None,body))
                self.db.execute('INSERT OR REPLACE INTO objects VALUES(?,?,?,?,?,?,NULL,?,?)',(scope,kind,oid,body,h,observed_at,state,reason))
                if assignment_source:
                    self.db.execute('INSERT OR REPLACE INTO assignment_bindings VALUES(?,?,?,?,?,?,?,?,?)',(stamp,scope,kind,oid,h,path.stem,receipt_hash,index,due_state(clean(item))))
            if complete:
                for oid,body,state in self.db.execute('SELECT id,body,state FROM objects WHERE scope=? AND kind=?',(scope,kind)).fetchall():
                    if oid in present or state == 'missing':
                        continue
                    if complete_contexts is not None:
                        previous = json.loads(body)
                        if previous.get('context_code') not in complete_contexts:
                            continue
                        # Metadata without dates cannot establish that a scheduled class disappeared.
                        if previous['context_code'] in undated_contexts and previous.get('start_at'):
                            raise Failure('calendar_event_invalid')
                    self.db.execute('UPDATE objects SET first_missing=?,state="missing",reason="unknown" WHERE scope=? AND kind=? AND id=?',(observed_at,scope,kind,oid))
                    self.db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',(stamp,scope,kind,oid,'first_missing_unknown',body,None))
            # Content-addressed raw snapshots retain every distinct version; these
            # rows retain each observation and its source timestamp atomically
            # with objects and changes.
            self.db.execute('INSERT OR REPLACE INTO observations VALUES(?,?,?,?)',(stamp,scope,kind,path.stem))
            self.db.execute('INSERT OR REPLACE INTO observation_times VALUES(?,?,?,?)',(stamp,scope,kind,observed_at))
            self.db.execute('INSERT OR REPLACE INTO observation_coverage VALUES(?,?,?,?)',(stamp,scope,kind,int(complete and complete_contexts is None)))
            if transaction_hook is not None: transaction_hook(self.db)
            if commit:self.db.commit()
            else:self.db.execute('RELEASE store_ingest')
        except BaseException:
            if commit:self.db.rollback()
            else:
                self.db.execute('ROLLBACK TO store_ingest')
                self.db.execute('RELEASE store_ingest')
            raise
    def objects(self,scope,kind):
        return [json.loads(r[0]) for r in self.db.execute('SELECT body FROM objects WHERE scope=? AND kind=? AND state!="missing"',(scope,kind))]

def course_discovery_queries():
    variants=[('courses',{}),('courses_all_states',{'state[]':['unpublished','available','completed','deleted']})]
    for state in ['active','invited','creation_pending','deleted','rejected','completed','inactive']:
        variants.append(('courses_enrollment_'+state,{'enrollment_state':state}))
    for _,params in variants:
        params['include[]']=['term','total_scores','syllabus_body']
    return variants


def bounded_account(api, discovery=False):
    """Return aggregate outcomes only; never echo response or exception text."""
    result={'mode':'account-discovery' if discovery else 'profile-only',
            'status':'success','profile_ok':False,'failed_requests':0,'failure_reasons':{}}
    def get(path,params=None):
        try:
            data=api.get(path,params)
            valid=(isinstance(data,dict) and 'id' in data) if path=='users/self/profile' else isinstance(data,list)
            if not valid: raise Failure('invalid_api_response')
            return data
        except Failure as error:
            result['failed_requests']+=1
            result['status']='partial_failure'
            reason=failure_reason(error)
            result['failure_reasons'][reason]=result['failure_reasons'].get(reason,0)+1
            return None
    result['profile_ok']=get('users/self/profile') is not None
    if not result['profile_ok']: return result
    if discovery:
        enrollments=get('users/self/enrollments',{'state[]':['active','invited','creation_pending','completed','inactive']})
        courses=set()
        for _,params in course_discovery_queries():
            for course in get('courses',params) or []:
                if isinstance(course,dict) and isinstance(course.get('id'),(int,str)):
                    courses.add(str(course['id']))
        result.update(enrollments=len(enrollments) if enrollments is not None else None,
                      courses=len(courses))
    return result


class Sync:
    def __init__(self,cfg,api,store,resume=False,metadata_only=False):
        self.metadata_only=metadata_only
        self.cfg=cfg; self.api=api; self.s=store; self.stamp=now(); self.errors=[]; self.legacy={}; self.user_id=None; self.enrollments=None; self.defer_downloads=False; self.pending_downloads={}
        self.source_origin=origin(getattr(api,'base',cfg.get('canvas_url'))) or getattr(api,'base',cfg.get('canvas_url'))
        self.referenced_files=set()
        self.network_failures=0; self.completed_endpoints=0
        self.download_completed=0; self.download_total=0; self.download_errors=0
        self.checkpoint=Checkpoint(store.root,self.stamp) if resume else None
        self.change_runs=self.checkpoint.data['runs'] if self.checkpoint else [self.stamp]
        self.deadline=time.time()+cfg.get('canvas_budget_seconds',5400)
        if isinstance(api,API): api.deadline=self.deadline
    def progress(self,phase,scope=None,endpoint=None,status='running'):
        atomic(self.s.root/'SYNC_PROGRESS.json',packed({'at':now(),'run_id':self.stamp,'phase':phase,'scope':scope,'endpoint':endpoint,'status':status,'completed_endpoints':self.completed_endpoints,'errors':len(self.errors)}))
    def check_budget(self):
        ensure_awake()
        if time.time()>=self.deadline: raise Failure('run_budget_exceeded_retry_scheduled')
    def record_fetch(self,scope,kind,data,error,observed_at,request_receipt=None):
        self.completed_endpoints+=1
        if error:
            self.s.endpoint(scope,kind,error,observed_at); self.errors.append((scope,kind,error))
        else:
            try:
                self.s.ingest(scope,kind,data,self.stamp,observed_at=observed_at,request_receipt=request_receipt,
                              transaction_hook=lambda db:self.s.endpoint(scope,kind,'ok',observed_at,commit=False))
            except Failure as fault:
                error=failure_reason(fault)
                self.s.endpoint(scope,kind,error,observed_at); self.errors.append((scope,kind,error))
        self.progress('canvas',scope,kind)
        if not error and data is not None:
            self.discover_referenced_files(scope,data)
        self.network_failures=self.network_failures+1 if error=='network_error' else 0
        if error=='run_budget_exceeded_retry_scheduled': raise Failure(error)
        # Stop a broad outage after bounded retries. Never ingest failed/partial lists.
        if self.network_failures>=3: raise Failure('network_unavailable_after_retries')
        return error is None
    def fetch_many(self,requests):
        def retrieve(req):
            scope,kind,path,params=req
            pages=[]
            try:
                if (kind=='assignments' or re.fullmatch(r'assignment_[1-9][0-9]*',kind)) and isinstance(self.api,API):
                    data=self.api.get(path,params,receipt_pages=pages)
                else: data=self.api.get(path,params)
                return req,data,None,now(),pages
            except Failure as error: return req,None,str(error),now(),[]
        # Bounded batches prevent hundreds of queued retries during an outage.
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for start in range(0,len(requests),4):
                self.check_budget()
                pending=[pool.submit(retrieve,req) for req in requests[start:start+4]]
                stop=None
                for future in concurrent.futures.as_completed(pending):
                    (scope,kind,path,params),data,error,observed_at,pages=future.result()
                    receipt=self.assignment_receipt(scope,kind,pages,observed_at) if pages and not error else None
                    try: self.record_fetch(scope,kind,data,error,observed_at,request_receipt=receipt)
                    except Failure as e: stop=e
                if stop: raise stop
    def fetch(self,scope,kind,path,params=None):
        self.check_budget(); self.progress('canvas',scope,kind)
        pages=[]
        assignment_source=kind=='assignments' or re.fullmatch(r'assignment_[1-9][0-9]*',kind)
        profile_source=scope=='account' and kind=='profile' and path=='users/self/profile'
        enrollment_source=scope=='account' and kind=='enrollments' and path=='users/self/enrollments'
        try:
            if (assignment_source or profile_source or enrollment_source) and isinstance(self.api,API):
                data=self.api.get(path,params,receipt_pages=pages)
            else: data=self.api.get(path,params)
            error=None
        except Failure as e: data=None; error=str(e)
        observed_at=now(); receipt=None
        if assignment_source and not error:
            receipt=self.assignment_receipt(scope,kind,pages,observed_at)
        if not error and (profile_source or enrollment_source):
            context=getattr(self,'profile_request_context',None)
            principal=numeric_id(data.get('id')) if profile_source and isinstance(data,dict) else numeric_id(self.user_id)
            context_valid=bool(context and context[0] is self.api and context[1] and pages and pages[0] and context[1]['origin']==pages[0]['origin'])
            receipt=identity_receipt(kind,pages,self.stamp,observed_at,principal,context[2] if enrollment_source and context_valid else None)
        if profile_source and not error:
            # record_fetch writes both raw evidence and the active profile.
            self.check_principal(data,receipt)
        accepted=self.record_fetch(scope,kind,data,error,observed_at,request_receipt=receipt)
        if profile_source:
            self.profile_request_context=(self.api,pages[0],observed_at) if accepted and len(pages)==1 and pages[0] else None
        return data if accepted else None
    def assignment_receipt(self,scope,kind,pages,observed_at):
        profile=None
        principal=numeric_id(self.user_id)
        row=self.s.db.execute('SELECT id,hash,last_seen FROM objects WHERE scope="account" AND kind="profile" AND id=? AND state!="missing"',(principal,)).fetchone()
        profile_time=self.s.db.execute('SELECT observed_at FROM observation_times WHERE run=? AND scope="account" AND kind="profile"',(self.stamp,)).fetchone()
        context=getattr(self,'profile_request_context',None)
        if row and profile_time and row[2]==profile_time[0] and context and context[0] is self.api and context[2]==row[2]:
            profile={'id':row[0],'hash':row[1],'observed_at':row[2],'request':context[1]}
        return make_receipt(pages,scope,kind,self.stamp,observed_at,principal,profile)
    def discover_referenced_files(self,scope,data):
        match=re.fullmatch(r'course_(\d+)',scope)
        if not match: return
        course_id=match.group(1)
        for file_id in sorted(canvas_file_references(data,course_id,getattr(self.api,'base',''))):
            identity=(scope,file_id)
            if identity in self.referenced_files: continue
            self.referenced_files.add(identity)
            # Use the course-scoped Files endpoint. It preserves Canvas's access
            # checks and cannot accidentally resolve an unrelated course's ID.
            f=self.fetch(scope,'referenced_file_'+file_id,
                         'courses/'+course_id+'/files/'+file_id)
            if isinstance(f,dict): self.download(scope,f)
    def course(self,c):
        cid=c['id']; scope='course_'+str(cid); prefix='courses/'+str(cid)
        self.fetch(scope,'course',prefix,{'include[]':['syllabus_body','term','total_scores','course_image']})
        modules=self.fetch(scope,'modules',prefix+'/modules') or []
        for m in modules:
            items=self.fetch(scope,'module_items_'+str(m['id']),prefix+'/modules/'+str(m['id'])+'/items') or []
            for item in items:
                if item.get('type')=='File' and item.get('content_id'):
                    f=self.fetch(scope,'module_file_'+str(item['content_id']),'files/'+str(item['content_id']))
                    if isinstance(f,dict): self.download(scope,f)
                elif item.get('type')=='Page' and item.get('page_url'):
                    self.fetch(scope,'module_page_'+safe(item['page_url']),prefix+'/pages/'+quote(item['page_url'],safe=''))
        assignments=self.fetch(scope,'assignments',prefix+'/assignments',{'include[]':['submission','assignment_visibility','overrides']}) or []
        for a in assignments:
            aid=str(a['id'])
            self.fetch(scope,'assignment_'+aid,prefix+'/assignments/'+aid,{'include[]':['submission','assignment_visibility']})
            self.fetch(scope,'submission_'+aid,prefix+'/assignments/'+aid+'/submissions/self',{'include[]':['submission_comments','submission_history','rubric_assessment']})
        self.pages(scope,prefix)
        self.discussions(scope,prefix)
        files=self.fetch(scope,'files',prefix+'/files') or []
        self.fetch(scope,'folders',prefix+'/folders')
        for f in files: self.download(scope,f)
        quizzes=self.fetch(scope,'quizzes',prefix+'/quizzes') or []
        for q in quizzes:
            qid=str(q['id']); self.fetch(scope,'quiz_'+qid,prefix+'/quizzes/'+qid)
            self.fetch(scope,'quiz_questions_'+qid,prefix+'/quizzes/'+qid+'/questions')
            self.fetch(scope,'quiz_submissions_'+qid,prefix+'/quizzes/'+qid+'/submissions')
        rubrics=self.fetch(scope,'rubrics',prefix+'/rubrics') or []
        for r in rubrics: self.fetch(scope,'rubric_'+str(r['id']),prefix+'/rubrics/'+str(r['id']))
        if self.enrollments is not None:
            own=[e for e in self.enrollments if e.get('course_id')==cid]
            self.s.ingest(scope,'enrollments',own,self.stamp,observed_at=self.enrollments_seen)
            self.s.endpoint(scope,'enrollments','ok',self.enrollments_seen)
        else:
            self.s.endpoint(scope,'enrollments','upstream_own_enrollments_failed',now())
            self.errors.append((scope,'enrollments','upstream_own_enrollments_failed'))
        self.fetch(scope,'staff',prefix+'/users',{'enrollment_type[]':['teacher','ta'],'include[]':['enrollments']})
        self.fetch(scope,'sections',prefix+'/sections')
        self.fetch(scope,'tabs',prefix+'/tabs')
        self.fetch(scope,'assignment_groups',prefix+'/assignment_groups',{'include[]':['assignments']})
        self.fetch(scope,'calendar','calendar_events',{'context_codes[]':['course_'+str(cid)],'all_events':'true'})
        self.fetch(scope,'calendar_assignments','calendar_events',{'context_codes[]':['course_'+str(cid)],'all_events':'true','type':'assignment'})
        # Existing user directories are indexed read-only; never overwritten, moved or removed.
        match=re.search(r'\b([A-Z]{2,}\d{4,})\b',c.get('course_code','')) or re.search(r'([A-Z]{2,}\d{4,})',c.get('course_code',''))
        if match and not self.metadata_only:
            legacy=Path.home()/'Documents'/match.group(1)
            if legacy.is_dir(): self.legacy[scope]=str(legacy)
    def pages(self,scope,prefix):
        requests=[]
        for p in self.fetch(scope,'pages',prefix+'/pages') or []:
            slug=quote(str(p.get('url',p.get('page_id'))),safe='')
            requests.append((scope,'page_'+str(p.get('page_id',slug)),prefix+'/pages/'+slug,None))
        self.fetch_many(requests)
    def discussions(self,scope,prefix):
        topics=self.fetch(scope,'discussions',prefix+'/discussion_topics') or []
        announcements=self.fetch(scope,'announcements',prefix+'/discussion_topics',{'only_announcements':'true'}) or []
        requests=[]
        for d in {d['id']:d for d in topics+announcements}.values():
            did=str(d['id']); requests.append((scope,'discussion_'+did,prefix+'/discussion_topics/'+did,None))
            requests.append((scope,'discussion_view_'+did,prefix+'/discussion_topics/'+did+'/view',None))
        self.fetch_many(requests)
    def group(self,g):
        scope='group_'+str(g['id']); prefix='groups/'+str(g['id'])
        self.fetch(scope,'group',prefix)
        self.fetch(scope,'members',prefix+'/users')
        self.fetch(scope,'memberships',prefix+'/memberships')
        self.fetch(scope,'folders',prefix+'/folders')
        for f in self.fetch(scope,'files',prefix+'/files') or []: self.download(scope,f)
        self.pages(scope,prefix); self.discussions(scope,prefix)
        self.fetch(scope,'calendar','calendar_events',{'context_codes[]':[scope],'all_events':'true'})
    def download(self,scope,f):
        # Intentional omission is not failure or missing evidence.
        if self.metadata_only: return
        if self.defer_downloads:
            self.pending_downloads[(scope,str(f['id']))]=(scope,f); return
        fid=str(f['id']); version=digest(packed({k:f.get(k) for k in ['id','updated_at','modified_at','size','filename']}).encode())
        existing=self.s.db.execute('SELECT path,hash FROM downloads WHERE scope=? AND id=? AND version=?',(scope,fid,version)).fetchone()
        if existing and Path(existing[0]).is_file():
            if file_digest(Path(existing[0]))==existing[1]: return
        if not f.get('url'):
            self.errors.append((scope,'download_'+fid,'no_download_url')); return
        parent_dir=self.s.root/'courses'/scope/'files'/fid/version
        target=fit_path_for_windows(parent_dir, safe(f.get('display_name',f.get('filename','file'))), reserve_suffix_units=40)
        target.parent.mkdir(parents=True,exist_ok=True); tmp=target.with_name(target.name+'.part')
        try:
            with self.api.request(f['url'],download=True) as r, open(tmp,'wb') as out:
                content_type=r.headers.get('Content-Type','')
                if 'text/html' in content_type and not str(f.get('content-type','')).startswith('text/html'): raise Failure('unexpected_html_download')
                h=hashlib.sha256(); n=0
                while True:
                    self.check_budget()
                    try: block=r.read(1024*1024)
                    except (TimeoutError,URLError,OSError): raise Failure('network_error') from None
                    if not block: break
                    out.write(block); h.update(block); n+=len(block)
                out.flush(); os.fsync(out.fileno())
            if f.get('size') is not None and n!=int(f['size']): raise Failure('file_size_mismatch')
            checksum=h.hexdigest()
            if target.exists() and file_digest(target)!=checksum:
                # Protect any local edits to the managed file too.
                target=fit_path_for_windows(target.parent, f'{target.stem}.recovered-{time.time_ns()}{target.suffix}', reserve_suffix_units=0)
            with self.s.db:
                if not self.s.db.execute(BIND_DOWNLOAD,(scope,fid,version,str(target),checksum)).rowcount:
                    raise Failure('download_hash_mismatch')
                atomic_replace_with_retry(tmp,target)
        except (Failure,OSError,URLError,TimeoutError) as e:
            self.errors.append((scope,'download_'+fid,str(e) if isinstance(e,Failure) else 'file_io_error'))
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    def check_principal(self,profile,receipt):
        principal=profile.get('id') if isinstance(profile,dict) else None
        if type(principal) is not int or principal<=0:
            raise Failure('invalid_profile')
        source=origin(getattr(self.api,'base',self.cfg.get('canvas_url')))
        cfg_origin=origin(self.cfg.get('canvas_url')) if self.cfg.get('canvas_url') else None
        if not source or (cfg_origin and source!=cfg_origin):
            raise Failure('account_changed')
        if isinstance(self.api,API) and receipt and receipt['source_origin']!=source:
            raise Failure('account_changed')

        # Read the desktop binding without creating a second workbench.
        path=self.s.root/'workbench.sqlite3'
        prior=None
        if path.exists():
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute("SELECT body FROM settings WHERE key='desktop_principal'").fetchone()
                if row:
                    prior=json.loads(row[0])
                    if prior['id']!=principal or origin(prior['origin'])!=source:
                        raise Failure('account_changed')
        db=self.s.db
        if prior is None and db.execute("SELECT 1 FROM sqlite_master WHERE name='rc2_source_evidence'").fetchone():
            for body, in db.execute('SELECT body FROM rc2_source_evidence'):
                evidence=json.loads(body)
                if evidence.get('authenticated_profile_id') not in (None,principal):
                    raise Failure('account_changed')
                for request in evidence.get('requests',[]):
                    if request.get('url'):
                        url=urlsplit(request['url'])
                        if origin(url.scheme+'://'+url.netloc)!=source:
                            raise Failure('account_changed')
        if db.execute("SELECT 1 FROM objects WHERE scope='account' AND kind='profile' AND state!='missing' AND id!=?",(str(principal),)).fetchone():
            raise Failure('account_changed')
        for body, in db.execute("SELECT body FROM identity_receipts WHERE kind='profile'"):
            prior=json.loads(body)
            if prior['principal_id']!=str(principal) or prior['source_origin']!=source:
                raise Failure('account_changed')
        self.source_origin=source

    def run(self):
        self.defer_downloads=True
        self.s.db.execute('INSERT INTO runs VALUES(?,"running",NULL)',(self.stamp,)); self.s.db.commit()
        me=self.fetch('account','profile','users/self/profile')
        if me is None:
            cause=self.errors[-1][2] if self.errors else 'unknown'
            raise Failure('profile_'+cause)
        self.user_id=me['id']
        self.enrollments=self.fetch('account','enrollments','users/self/enrollments',{'state[]':['active','invited','creation_pending','completed','inactive']})
        self.enrollments_seen=now()
        # Each discovery set has its own completeness boundary; merge without cross-set false deletions.
        courses={}; discovery_complete=True
        previously_known=self.s.objects('account','known_courses')
        for kind,params in course_discovery_queries():
            result=self.fetch('account',kind,'courses',params)
            if result is None: discovery_complete=False
            for c in result or []:
                if isinstance(c,dict) and 'id' in c: courses[c['id']]=c
        self.s.ingest('account','known_courses',list(courses.values()),self.stamp,complete=discovery_complete,observed_at=now())
        # Refresh the oldest course observations first after an interrupted run.
        def last_course_check(c):
            row=self.s.db.execute('SELECT checked FROM endpoints WHERE scope=? AND name="course"',('course_'+str(c['id']),)).fetchone()
            return row[0] if row else ''
        for c in sorted(courses.values(),key=last_course_check):
            self.scope_work('course_'+str(c['id']),clean(c),lambda c=c:self.course(c))
        # Probe previously known but undiscovered courses separately, preserving all local data.
        for old in previously_known:
            if old['id'] not in courses:
                self.fetch('course_'+str(old['id']),'course','courses/'+str(old['id']),{'include[]':['term','syllabus_body']})
        groups=self.fetch('account','groups','users/self/groups')
        for g in groups or []: self.scope_work('group_'+str(g['id']),clean(g),lambda g=g:self.group(g))
        self.fetch('account','calendar','calendar_events',{'all_events':'true'})
        self.fetch('account','todo','users/self/todo')
        self.fetch('account','activity','users/self/activity_stream')
        if not self.metadata_only:
            self.summaries('running: course metadata collected; downloads in progress')
        self.progress('downloads'); self.flush_downloads()
        return len(courses)
    def scope_work(self,scope,metadata,collect):
        self.check_budget()
        # Course discovery metadata alone cannot bind account-specific responses.
        metadata={'source':self.source_origin,
                  'principal':self.user_id,'metadata_only':self.metadata_only,'scope':metadata}
        if scope.startswith('course_'):
            metadata['enrollments']=(None if self.enrollments is None else
                [e for e in self.enrollments if str(e.get('course_id'))==scope[7:]])
        reused=self.checkpoint.reuse(scope,metadata) if self.checkpoint else None
        if reused is not None:
            proofs=self.s.db.execute('SELECT path,hash FROM downloads WHERE scope=?',(scope,)).fetchall()
            if any(not Path(p).is_file() or file_digest(Path(p))!=sha for p,sha in proofs):
                self.checkpoint.reused-=1;reused=None
        if reused is not None:
            self.errors.extend(tuple(e) for e in reused['errors'])
            self.progress('resuming',scope)
            return
        if self.checkpoint:self.checkpoint.invalidate(scope)
        before=len(self.errors); collect()
        if self.checkpoint:
            # Downloads and their checksums must be durable before a course can
            # be skipped on resume. Raw API snapshots are committed per endpoint.
            self.flush_downloads(); self.pending_downloads.clear()
            self.checkpoint.complete_scope(scope,metadata,self.errors[before:])
    def flush_downloads(self):
        if self.metadata_only:
            self.pending_downloads.clear()
            return
        local=threading.local()
        def transfer(task):
            if not hasattr(local,'worker'):
                api=API(self.api.base,self.api.token) if isinstance(self.api,API) else self.api
                local.worker=Sync(self.cfg,api,Store(self.s.root))
                local.worker.deadline=self.deadline
                if isinstance(api,API): api.deadline=self.deadline
            worker=local.worker; worker.errors=[]
            try: worker.download(*task)
            except Deferred: raise
            except Exception as error: worker.errors.append((task[0],'download_'+str(task[1]['id']),type(error).__name__))
            return worker.errors
        preferred={'.pdf','.pptx','.ppt','.docx','.ipynb','.py','.txt'}
        tasks=sorted(self.pending_downloads.values(),key=lambda t:(Path(t[1].get('filename','')).suffix.lower() not in preferred,t[0],str(t[1]['id'])))
        base_completed=self.download_completed;self.download_total+=len(tasks)
        download_errors=0; completed=0; network_failures=0
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for start in range(0,len(tasks),4):
                self.check_budget()
                pending=[pool.submit(transfer,t) for t in tasks[start:start+4]]
                stop=None
                for future in concurrent.futures.as_completed(pending):
                    errors=future.result(); self.errors.extend(errors); download_errors+=len(errors); completed+=1
                    self.download_completed=base_completed+completed;self.download_errors+=len(errors)
                    network_failures=network_failures+1 if any(e[2]=='network_error' for e in errors) else 0
                    if any(e[2]=='run_budget_exceeded_retry_scheduled' for e in errors): stop='run_budget_exceeded_retry_scheduled'
                    elif network_failures>=3: stop='network_unavailable_after_retries'
                    self.progress('downloads')
                    atomic(self.s.root/'DOWNLOAD_PROGRESS.json',packed({'at':now(),'run_id':self.stamp,'completed_or_attempted':self.download_completed,'total':self.download_total,'status':'running'}))
                if stop:
                    atomic(self.s.root/'DOWNLOAD_PROGRESS.json',packed({'at':now(),'run_id':self.stamp,'completed_or_attempted':self.download_completed,'total':self.download_total,'status':'deferred','reason':stop}))
                    raise Failure(stop)
        atomic(self.s.root/'DOWNLOAD_PROGRESS.json',packed({'at':now(),'run_id':self.stamp,'completed_or_attempted':self.download_completed,'total':self.download_total,'status':'finished_with_errors' if self.download_errors else 'finished'}))
    def summaries(self,status):
        root=self.s.root; db=self.s.db
        rows=db.execute('SELECT scope,name,status,checked,last_success FROM endpoints ORDER BY scope,name').fetchall()
        lines=['CampusKeep STATUS', '生成时间 UTC: '+now(), '本轮状态: '+status,
               '云桥配置: '+self.cfg['cloud_adapter'].get('type','unconfigured')+'；传输校验状态请查 CLOUD_RESULT.json（同时核对时间）。',
               '状态定义：缺失只说明成功列表中未出现；删除原因只有 API 明确提供才成立，否则 unknown。',
               '失败/403/404 不等于删除或无更新。数据时间以每个端点 last_success 为准。',
               '邮件为第二一等来源：ChatGPT 直接查询已连接 Gmail；不复制 Canvas 邮件到云盘。',
               '跨源去重依据 Canvas 链接/资源 ID，其次课程、标题、日期；邮件独有内容必须保留。',
               '外部 LTI/Panopto/Zoom 只保存可见链接；受限内容不声称已镜像。','', '端点覆盖:']
        for row in rows: lines.append(' | '.join(str(v) for v in row))
        lines+=['','本轮错误:']+[' | '.join(e) for e in self.errors]
        atomic(root/'STATUS.txt','\n'.join(lines))
        placeholders=','.join('?' for _ in self.change_runs)
        change_text=[]
        for scope,kind,oid,event,before,after in db.execute('SELECT scope,kind,id,event,before,after FROM changes WHERE run IN ('+placeholders+')',self.change_runs):
            old=json.loads(before) if before else {}; new=json.loads(after) if after else {}; item=new or old
            title=item.get('title',item.get('display_name',item.get('name',item.get('course_code',oid))))
            change_text.append('\n'+scope+' | '+kind+' | '+str(title)+' | '+event)
            for key in ['due_at','unlock_at','lock_at','published','hidden','workflow_state','enrollment_state','group_category_id']:
                if old.get(key)!=new.get(key): change_text.append(key+': '+packed(old.get(key))+' -> '+packed(new.get(key)))
            if item.get('html_url'): change_text.append(item['html_url'])
            elif scope.startswith('course_'): change_text.append(self.api.base+'/courses/'+scope.split('_')[-1])
        atomic(root/'LATEST_CHANGES.txt','本轮 UTC: '+self.stamp+'\n状态: '+status+'\n'+ ('\n'.join(change_text) if change_text else '本轮没有检测到对象变化；是否完整成功请看 STATUS。'))
        scopes=[r[0] for r in db.execute('SELECT DISTINCT scope FROM objects ORDER BY scope')]
        for scope in scopes:
            objects=db.execute('SELECT kind,id,body,last_seen,first_missing,state,reason FROM objects WHERE scope=? ORDER BY kind,id',(scope,)).fetchall()
            out=['来源: '+self.api.base,'scope: '+scope,'生成 UTC: '+now(), '请先查看全局 STATUS.txt 的端点成功时间。']
            membership_kind='groups' if scope.startswith('group_') else 'known_courses'
            membership=db.execute('SELECT last_seen,first_missing,state,reason FROM objects WHERE scope="account" AND kind=? AND id=?',(membership_kind,scope.split('_')[-1])).fetchone()
            if membership: out.append('课程/组发现状态 last_seen / first_missing / state / reason: '+packed(membership))
            for kind,oid,body,last,missing,state,reason in objects:
                out.extend(['',f'{kind} / {oid} / 状态={state} / 原因={reason}',f'last_seen={last}; first_missing={missing}',plain(json.dumps(json.loads(body),ensure_ascii=False,indent=2))])
            atomic(root/'summaries'/scope/'COURSE_STATE.txt','\n'.join(out))
            for title,predicate in [('Assignments',lambda k:'assignment' in k or 'submission' in k),('Groups',lambda k:scope.startswith('group_')),('Modules',lambda k:'module' in k)]:
                selected=[f'{k} / {i} / state={state} / reason={reason}\nlast_seen={last}; first_missing={missing}\n'+plain(b) for k,i,b,last,missing,state,reason in objects if predicate(k)]
                atomic(root/'summaries'/scope/(title+'.txt'),'生成 UTC: '+now()+'\n请结合 COURSE_STATE 状态和 STATUS 读取。\n'+'\n\n'.join(selected))
        atomic(root/'EXISTING_MATERIALS.txt','已有目录仅建立只读关联，未修改：\n'+packed(self.legacy))

def export_runtime(root,dest):
    dest.mkdir(parents=True,exist_ok=True)
    for name in ['STATUS.txt','RUN_RESULT.json','LAST_COMPLETED_RUN.json','SOURCE_GENERATION.json','SYNC_PROGRESS.json','RETRY_STATE.json','SCHEDULE_STATE.json','CLOUD_RESULT.json']:
        p=root/name
        if not p.is_file(): continue
        content=p.read_text(encoding='utf8'); atomic(dest/name,content)
        if p.suffix=='.json': atomic(dest/(name+'.txt'),'Source: '+name+'\nSHA256: '+file_digest(p)+'\n\n'+content)

def forbidden_cloud_path(relative):
    """Raw object summaries and the full program index stay on the owner's Mac."""
    parts=Path(relative).parts
    if not parts:return False
    if parts[0].casefold()=='summaries':return True
    if len(parts)==1 and parts[0].casefold()=='latest_changes.txt':return True
    return (len(parts)==2 and parts[0].casefold()=='assistant_shared'
            and parts[1].casefold() in {'study_index.json','study_index.json.txt'})

def assert_safe_local_mirror(mirror):
    """Never report a copy-only export safe while old sensitive files remain."""
    if not mirror.exists() and not mirror.is_symlink():return
    if not mirror.is_dir() or mirror.is_symlink():raise Failure('unsafe_existing_cloud_mirror')
    for relative in ('summaries','LATEST_CHANGES.txt','assistant_shared/STUDY_INDEX.json',
                     'assistant_shared/STUDY_INDEX.json.txt'):
        candidate=mirror/relative
        if candidate.exists() or candidate.is_symlink():
            raise Failure('unsafe_existing_cloud_mirror')

def assert_safe_remote_mirror(run,remote):
    """Bounded, read-only rclone probes before a non-deleting upload."""
    def names(path):
        try: result=run(['lsf',path,'--max-depth','1'],timeout=60)
        except (OSError,subprocess.TimeoutExpired):raise Failure('cloud_remote_safety_check_failed') from None
        if result.returncode:raise Failure('cloud_remote_safety_check_failed')
        return {line.strip().rstrip('/').casefold() for line in result.stdout.decode('utf8',errors='replace').splitlines()}
    root_names=names(remote)
    if {'summaries','latest_changes.txt'} & root_names:
        raise Failure('unsafe_existing_cloud_mirror')
    if 'assistant_shared' in root_names:
        shared_names=names(remote.rstrip('/')+'/assistant_shared')
        if {'study_index.json','study_index.json.txt'} & shared_names:
            raise Failure('unsafe_existing_cloud_mirror')

READABLE_COURSES_DIR = '我的课程'
_DATASET_ASSET_EXTS = {'.jpg', '.jpeg', '.png', '.npy'}


def _safe_human_segment(text, fallback='未命名', max_len=72):
    """将课程名/文件夹名清洗为跨平台（Windows/macOS/Google Drive）安全的人类可读路径段。"""
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', ' ', str(text or '')).strip().strip('.')
    cleaned = re.sub(r'\s+', ' ', cleaned)
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(' .')
    return cleaned or fallback


def _human_course_folder_name(course_id, code, name):
    """生成类似 'CS5187 Vision and Image' 或 'BECO011 - Economics for Business' 的直观课程文件夹名。"""
    raw_code = str(code or '').strip()
    raw_name = str(name or '').strip()
    # 去掉常见学期前缀（如 '2025/26 Semester A - ' 或 CityU 6 位年月前缀 '202609'）
    raw_name = re.sub(r'^\s*\d{4}(?:[/-]\d{2,4})?\s*(?:Semester|Term|Sem)\s*[A-Za-z0-9]+\s*[-–—:]\s*', '', raw_name, flags=re.IGNORECASE).strip()
    clean_code = re.sub(r'^20\d{4}(?=[A-Za-z]{2,})', '', raw_code).strip()
    if clean_code and raw_name:
        if raw_name.lower().startswith(clean_code.lower()):
            label = raw_name
        else:
            label = f"{clean_code} - {raw_name}"
    else:
        label = raw_name or clean_code or raw_code or f"course_{course_id}"
    return _safe_human_segment(label, fallback=f"course_{course_id}", max_len=76)


def _open_cloud_directory(path, create=False):
    """Open every POSIX path component without following symlinks."""
    parts = Path(os.path.abspath(path)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    dfd = os.open(parts[0], flags)
    try:
        for name in parts[1:]:
            if create:
                try:
                    os.mkdir(name, dir_fd=dfd)
                except FileExistsError:
                    pass
            child = os.open(name, flags, dir_fd=dfd)
            os.close(dfd)
            dfd = child
        return dfd
    except BaseException:
        os.close(dfd)
        raise


_CLOUD_STAGES = set()  # Only directories currently owned by this process are skipped.


@contextmanager
def _private_cloud_stage(dfd):
    """Keep unpublished inodes inside an owner-only, same-volume directory."""
    for attempt in range(128):
        name = '.ck-stage-' + os.urandom(16).hex()
        try:
            os.mkdir(name, 0o700, dir_fd=dfd)
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError('Could not claim a private cloud stage')
    stage_fd = None
    identity = None
    try:
        stage_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                           dir_fd=dfd)
        info = os.fstat(stage_fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise OSError('Unsafe cloud stage permissions or owner')
        identity = (info.st_dev, info.st_ino)
        _CLOUD_STAGES.add(identity)
        yield stage_fd
    finally:
        try:
            # Never remove a replacement directory substituted for our stage.
            current = os.lstat(name, dir_fd=dfd)
            if stage_fd is not None:
                opened = os.fstat(stage_fd)
                if (current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino):
                    os.rmdir(name, dir_fd=dfd)
        finally:
            if identity is not None:
                _CLOUD_STAGES.discard(identity)
            if stage_fd is not None:
                os.close(stage_fd)


def _publish_cloud_copy(src, target, dfd, sfd, hardlink=False):
    with _private_cloud_stage(dfd) as stage_fd:
        tmp = _clone_or_copy_file(src, stage_fd, 'copy.', sfd, hardlink=hardlink)
        try:
            os.replace(tmp, target, src_dir_fd=stage_fd, dst_dir_fd=dfd)
        finally:
            try:
                os.unlink(tmp, dir_fd=stage_fd)
            except FileNotFoundError:
                pass


def _link_or_copy_file(src, dst):
    """Publish an independent inode, using anchored directories on POSIX."""
    src, dst = Path(src), Path(dst)
    if sys.platform == 'win32':
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = _clone_or_copy_file(src, dst.parent, dst.name + '.')
        try:
            os.replace(tmp, dst)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        return
    dfd = _open_cloud_directory(dst.parent, create=True)
    try:
        sfd = _open_cloud_directory(src.parent)
        try:
            _publish_cloud_copy(src.name, dst.name, dfd, sfd)
        finally:
            os.close(sfd)
    finally:
        os.close(dfd)


def _unique_cloud_tmp(parent, prefix):
    # A candidate only: fclonefileat or O_EXCL must atomically claim this name.
    name = prefix + os.urandom(16).hex() + '.uploading'
    return Path(parent) / name if sys.platform == 'win32' else name


def _clone_or_copy_file(src, parent, prefix, src_dir_fd=None, hardlink=False):
    """Claim a fresh destination and copy through retained file descriptors."""
    import errno
    windows = sys.platform == 'win32'
    kwargs = {} if windows else {'dir_fd': parent}
    src_kwargs = {} if windows else {'dir_fd': src_dir_fd}
    src_fd = os.open(src, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0), **src_kwargs)
    try:
        info = os.fstat(src_fd)
        if not stat.S_ISREG(info.st_mode) or (hardlink and info.st_nlink <= 1):
            raise OSError('Source is not a regular hardlinked file')
        for attempt in range(128):
            tmp = _unique_cloud_tmp(parent, prefix)
            owned = False
            try:
                if sys.platform == 'darwin':
                    try:
                        clone = ctypes.CDLL(None, use_errno=True).fclonefileat
                        clone.argtypes = [ctypes.c_int, ctypes.c_int,
                                          ctypes.c_char_p, ctypes.c_uint32]
                        clone.restype = ctypes.c_int
                        if clone(src_fd, parent, os.fsencode(tmp), 0) == 0:
                            return tmp
                        if ctypes.get_errno() == errno.EEXIST:
                            continue
                    except (AttributeError, OSError, TypeError):
                        pass
                try:
                    tmp_fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                                     getattr(os, 'O_NOFOLLOW', 0), 0o600, **kwargs)
                except FileExistsError:
                    continue
                owned = True
                with os.fdopen(tmp_fd, 'wb') as target:
                    with os.fdopen(os.dup(src_fd), 'rb') as source:
                        shutil.copyfileobj(source, target)
                    target.flush()
                    os.fsync(target.fileno())
                return tmp
            except BaseException:
                if owned:
                    os.unlink(tmp, **kwargs)
                raise
        raise FileExistsError('Could not claim a cloud export temporary file')
    finally:
        os.close(src_fd)


def heal_cloud_export_hardlinks(root):
    """Unlink historical exports without traversing symlinks on POSIX."""
    def heal_entry(parent, name, windows=False):
        kwargs = {} if windows else {'dir_fd': parent}
        path = Path(parent) / name if windows else name
        info = os.lstat(path, **kwargs)
        if stat.S_ISDIR(info.st_mode):
            if (info.st_dev, info.st_ino) in _CLOUD_STAGES:
                return 0
            if windows:
                return walk(path)
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=parent)
            try:
                return walk(child)
            finally:
                os.close(child)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink <= 1:
            return 0
        if not windows:
            _publish_cloud_copy(path, name, parent, parent, hardlink=True)
            return 1
        tmp = _clone_or_copy_file(path, parent, name + '.', hardlink=True)
        try:
            os.replace(tmp, path)
            return 1
        finally:
            try:
                os.unlink(tmp, **kwargs)
            except FileNotFoundError:
                pass

    def walk(parent):
        healed = 0
        for name in os.listdir(parent):
            try:
                healed += heal_entry(parent, name, sys.platform == 'win32')
            except OSError:
                continue
        return healed

    export_root = Path(root) / 'cloud_export_v2'
    try:
        if sys.platform == 'win32':
            if not stat.S_ISDIR(os.lstat(export_root).st_mode):
                return 0
            return walk(export_root)
        dfd = _open_cloud_directory(export_root)
    except OSError:
        return 0
    try:
        return walk(dfd)
    finally:
        os.close(dfd)


def _build_readable_courses(root, mirror):
    """在云盘镜像下构建面向普通学生的『我的课程/<课名>/<官方子目录>/<文件名>』直观可读目录。"""
    index = root / ('readable-' + digest(os.fsencode(mirror.absolute())) + '.json')
    previous = json.loads(index.read_text(encoding='utf-8')) if index.exists() else {}
    heal_cloud_export_hardlinks(root)
    readable_root = mirror / READABLE_COURSES_DIR
    course_labels = {}
    folder_paths = {}  # (scope, folder_id) -> list[str]
    planned = []  # list of (scope, rel_parts, src_path)

    hist_db = root / 'history.sqlite3'
    if hist_db.is_file():
        try:
            from local_files import Catalog, history_snapshot
            import sqlite3 as _sq
            # 通过只读字节快照读取每门课完整 code + name，避免直连 WAL 库反复创建/删除 -shm 撞上并发 Catalog 快照校验
            with history_snapshot(root) as conn:
                for raw_id, raw_body in conn.execute("select id, body from objects where kind='known_courses' and scope='account'"):
                    try:
                        b = json.loads(raw_body)
                    except Exception:
                        continue
                    cid = str(b.get('id') or raw_id)
                    course_labels[f'course_{cid}'] = _human_course_folder_name(cid, b.get('course_code'), b.get('name'))
            cat = Catalog(root, 'https://canvas.example.invalid')
            if cat.status != 'READY':
                raise Failure('local_files_unavailable')
            folders_by_key = {f['key']: f for f in cat.folders}

            def _resolve_folder_segments(fkey):
                segs = []
                seen = set()
                cur = folders_by_key.get(fkey)
                while cur and cur.get('key') not in seen:
                    seen.add(cur['key'])
                    if cur.get('status') == 'UNKNOWN':
                        break
                    nm = str(cur.get('name') or '').strip()
                    low = nm.lower()
                    if nm and low not in ('course files', 'unfiled', 'root'):
                        segs.append(_safe_human_segment(nm, max_len=56))
                    cur = folders_by_key.get(cur.get('parent_key'))
                segs.reverse()
                return segs[:4]

            for entry in cat.entries:
                if entry.get('status') != 'AVAILABLE' or entry.get('retained'):
                    continue
                binding = cat.bindings.get(entry['key'])
                if not binding:
                    continue
                rel_local = binding.get('path') or binding.get('local_path')
                if not rel_local:
                    continue
                p_local = Path(rel_local)
                src_path = p_local if p_local.is_absolute() else (root / p_local)
                if src_path.is_symlink() or not src_path.is_file():
                    continue
                scope = entry.get('scope') or 'other'
                if not scope.startswith('course_'):
                    continue
                course_dir = course_labels.get(scope) or _safe_human_segment(entry.get('course') or scope, max_len=76)
                sub_segs = _resolve_folder_segments(entry.get('folder_key'))
                fname = _safe_human_segment(entry.get('name') or entry.get('filename') or src_path.name, fallback=src_path.name, max_len=110)
                if not Path(fname).suffix and src_path.suffix:
                    fname += src_path.suffix
                planned.append((scope, [course_dir, *sub_segs, fname], src_path))
        except (OSError, sqlite3.Error, ValueError) as error:
            raise Failure('local_files_unavailable') from error

    else:
        # 兜底：无 history.sqlite3 时直接从 root/courses/ 构建简洁可读视图
        courses_dir = root / 'courses'
        if courses_dir.is_dir():
            for p in sorted(courses_dir.rglob('*')):
                if p.is_symlink() or not p.is_file() or p.name.endswith('.part'):
                    continue
                rel = p.relative_to(root)
                if forbidden_cloud_path(rel) or len(rel.parts) < 2:
                    continue
                scope = rel.parts[1]
                if not scope.startswith('course_'):
                    continue
                course_dir = course_labels.get(scope) or _safe_human_segment(scope, max_len=76)
                fname = _safe_human_segment(p.name, fallback=p.name, max_len=110)
                planned.append((scope, [course_dir, fname], p))

    # 统计每门课的数据集类图片/npy 数量：若单门课超过 30 份，避免把几千张数据集图淹没讲义目录
    asset_counts = {}
    for scope, _parts, src_path in planned:
        if src_path.suffix.lower() in _DATASET_ASSET_EXTS:
            asset_counts[scope] = asset_counts.get(scope, 0) + 1

    readable_root.mkdir(parents=True, exist_ok=True)
    current = {}
    used_lower = set()
    skipped_dataset_courses = {}

    def fingerprint(path):
        st = path.stat()
        return [st.st_ino, st.st_size, st.st_mtime_ns]

    def export_path(path):
        candidate = path
        seq = 2
        while True:
            rel = candidate.relative_to(readable_root).as_posix()
            if rel.lower() not in used_lower and not candidate.is_symlink():
                if not candidate.exists() or (rel in previous and candidate.is_file()
                                              and previous[rel] == fingerprint(candidate)):
                    used_lower.add(rel.lower())
                    return candidate, rel
            candidate = path.with_name(f"{path.stem} ({seq}){path.suffix}")
            seq += 1

    for scope, parts, src_path in planned:
        if src_path.suffix.lower() in _DATASET_ASSET_EXTS and asset_counts.get(scope, 0) > 30:
            skipped_dataset_courses[parts[0]] = asset_counts[scope]
            continue
        dst, rel = export_path(readable_root.joinpath(*parts))
        _link_or_copy_file(src_path, dst)
        current[rel] = fingerprint(dst)

    for course_dir, cnt in skipped_dataset_courses.items():
        note_path, rel = export_path(readable_root / course_dir / '图片与数据集说明.txt')
        atomic(
            note_path,
            f"本课程包含 {cnt} 份图片 / NumPy 数据集文件（.jpg/.png/.npy）。\n"
            "为了不让大量零碎图片淹没你的 PDF 讲义和 PPT，并加快云盘同步速度，\n"
            "这些数据集原件已统一保存在云盘根目录的 assets/ 文件夹下。\n"
        )
        current[rel] = fingerprint(note_path)

    # Only retire files written by the previous export. Keep personal additions
    # and edited copies, including in a folder managed by a desktop sync client.
    for path in readable_root.rglob('*'):
        rel = path.relative_to(readable_root).as_posix()
        if rel in current or rel not in previous or path.is_symlink() or not path.is_file():
            continue
        if previous[rel] == fingerprint(path):
            archived = mirror / '历史课件' / str(time.time_ns()) / rel
            archived.parent.mkdir(parents=True, exist_ok=True)
            path.rename(archived)
    atomic(index, packed(current))

    atomic(
        mirror / '点我先看-怎么用这些课件.txt',
        "欢迎使用 CampusKeep 云盘课件库！\n\n"
        "1. 找课件请直接打开「我的课程」文件夹：\n"
        "   讲义按课程名和章节目录整理。云端可能保留旧文件，请以 Canvas 为准。\n\n"
        "2. 怎么让 AI 帮你通读整门课讲义？\n"
        "   - NotebookLM（免费推荐）：打开 notebooklm.google.com -> 新建笔记本 -> 点「Google 云端硬盘」-> 进入本文件夹下的「我的课程」勾选要复习的 PDF。\n"
        "   - ChatGPT / Gemini / Claude：在设置里连接 Google Drive 或 OneDrive 后，直接告诉 AI「请读取我云盘里 CampusKeep / 我的课程 中某某课的讲义」。\n\n"
        "3. 其他文件夹说明（平时不用管）：\n"
        "   - courses/ 与 assets/：系统用来保留历史版本与大批量数据集原件的备份目录。\n"
        "   - assistant_shared/：供外部 AI 检索课程公告与作业要求的纯文本索引。\n"
    )
    return len(current)


class FolderAdapter:
    """Replaceable bridge; local folder publication is never remote-read verification."""
    def __init__(self,cfg): self.cfg=cfg
    def finalize(self,root):
        target=self.cfg.get('folder')
        if target:
            mirror=Path(target).expanduser()/MIRROR_NAME
            assert_safe_local_mirror(mirror)
            export_runtime(root,mirror)
    def publish(self,root):
        target=self.cfg.get('folder')
        if not target: return 'unconfigured'
        dest=Path(target).expanduser()
        if not dest.exists() and dest.parent.is_dir():
            dest.mkdir(parents=False, exist_ok=True)
        if not dest.is_dir(): raise Failure('cloud_folder_unavailable')
        mirror=dest/MIRROR_NAME
        try: assert_safe_local_mirror(mirror)
        except Failure:
            atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'unsafe_existing_cloud_mirror'}))
            raise
        mirror.mkdir(exist_ok=True)
        candidates=[root/name for name in ['STATUS.txt','RUN_RESULT.json','LAST_COMPLETED_RUN.json','SOURCE_GENERATION.json','SYNC_PROGRESS.json'] if (root/name).exists()]
        candidates+=list((root/'courses').rglob('*'))
        if (root/'history.sqlite3').exists():
            from study_portal import build as portal_build
            portal_build(root)
        candidates+=list((root/'assistant_shared').rglob('*'))
        omitted=[]
        for p in candidates:
            # Never follow a user-created alias outside the managed data tree.
            if p.is_symlink() or not p.is_file() or p.name.endswith('.part'): continue
            relative=p.relative_to(root)
            if forbidden_cloud_path(relative):continue
            # Thousands of image/array samples otherwise require two new Drive
            # directories per file. Keep full identity/version in a flat name.
            if self.cfg.get('flatten_assets') and relative.parts[0]=='courses' and p.suffix.lower() in {'.jpg','.jpeg','.png','.npy'} and len(relative.parts)==6:
                relative=Path('assets')/relative.parts[1]/('_'.join(relative.parts[3:]))
            if p.suffix.lower() in ['.ipynb','.md','.py','.json'] and p.stat().st_size<=20_000_000:
                q=mirror/Path(str(p.relative_to(root))+'.txt')
                try:
                    content=p.read_text(encoding='utf8')
                    if p.suffix.lower()=='.ipynb':
                        nb=json.loads(content); sections=[]
                        for index,cell in enumerate(nb.get('cells',[])):
                            sections.append('Cell '+str(index+1)+' ['+cell.get('cell_type','unknown')+']\n'+''.join(cell.get('source',[])))
                            for output in cell.get('outputs',[]):
                                value=output.get('text',output.get('data',{}).get('text/plain',[]))
                                if value: sections.append('Saved output (not executed by sync):\n'+''.join(value))
                        content='\n\n'.join(sections)
                    atomic(q,'Source: '+str(p.relative_to(root))+'\nSHA256: '+file_digest(p)+'\n\n'+content)
                except (ValueError,UnicodeError): omitted.append(str(p.relative_to(root))+' : text_conversion_failed')
                if not self.cfg.get('mirror_all_files'): continue
            if not self.cfg.get('mirror_all_files') and (p.suffix.lower() not in ['.txt','.pdf','.docx','.pptx','.xlsx','.csv'] or p.stat().st_size>100_000_000):
                omitted.append(str(p.relative_to(root))); continue
            q=mirror/relative; q.parent.mkdir(parents=True,exist_ok=True)
            if q.exists() and file_digest(q)==file_digest(p): continue
            with tempfile.NamedTemporaryFile(dir=q.parent, suffix='.uploading', delete=False) as out:
                tmp=Path(out.name)
            try:
                shutil.copyfile(p,tmp)
                os.replace(tmp,q)
            finally:
                tmp.unlink(missing_ok=True)
        atomic(mirror/'UNSUPPORTED_FILES.txt','本地保留、未镜像的文件或转换失败：\n'+'\n'.join(omitted))
        _build_readable_courses(root, mirror)
        if self.cfg.get('flatten_assets'):
            atomic(mirror/'FILE_LAYOUT.txt','Authoritative image and NumPy copies: assets/course_ID/FILEID_VERSIONHASH_ORIGINALNAME.\nAll other course files retain courses/course_ID/files/FILEID/VERSIONHASH/ORIGINALNAME.\nFull IDs and version hashes are preserved. Older nested image/array copies may remain in Drive; use assets for these formats. Local originals and history are permanent.\nRead STATUS and assistant_shared course pages for visibility and latest observation times.\n')
        atomic(mirror/'BRIDGE_STATUS.txt','本地镜像已更新 UTC: '+now()+'\n这仅表示本地导出完成；远端传输验证请查看 CLOUD_RESULT.json。\n')
        atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'local_folder_exported_remote_unverified','folder_id':digest(os.fsencode(dest))}))
        return 'local_mirror_written_remote_unverified'

class RcloneAdapter:
    """Non-deleting uploads with one-way checksum verification.
    Errors remain explicit; laptop suspension raises Deferred for safe resume."""
    def __init__(self,cfg): self.cfg=cfg
    def finalize(self,root):
        from bridge_runtime import run
        try: previous=json.loads((root/'CLOUD_RESULT.json').read_text(encoding="utf-8")).get('status')
        except (OSError,ValueError): previous=None
        if previous in ('unsafe_existing_cloud_mirror','cloud_remote_safety_check_failed'):
            raise Failure(previous)
        assert_safe_remote_mirror(run,self.cfg['remote'])
        stage=root/'cloud_runtime_export'; export_runtime(root,stage)
        remote=self.cfg['remote']
        files_from=root/'cloud_runtime_files.txt'; atomic(files_from,'\n'.join(sorted(p.name for p in stage.iterdir() if p.is_file())))
        for operation in ['copy','check']:
            options=['--checksum'] if operation=='copy' else ['--one-way']
            try:
                result=run([operation,str(stage),remote]+options+['--fast-list','--files-from',str(files_from),'--retries','1','--low-level-retries','2','--contimeout','15s','--timeout','30s'],timeout=120,profile=self.cfg.get('rclone_profile'))
                if result.returncode: raise Failure('cloud_final_status_publication_failed')
            except (OSError,subprocess.TimeoutExpired): raise Failure('cloud_final_status_publication_failed') from None
        export_runtime(root,root/'cloud_export_v2'/MIRROR_NAME)
    def publish(self,root):
        from bridge_runtime import run as transport
        from functools import partial
        run=partial(transport,profile=self.cfg.get('rclone_profile'))
        remote=self.cfg['remote']
        stage=root/'cloud_export_v2'; stage.mkdir(exist_ok=True)
        FolderAdapter({'folder':str(stage),'mirror_all_files':True,'flatten_assets':True}).publish(root)
        source=stage/MIRROR_NAME
        try:
            assert_safe_remote_mirror(run, remote)
        except Failure as error:
            # 仅当远端目录尚未创建导致探测失败时，尝试幂等 mkdir 后复查一次（不干扰已存在目录的只读探测）
            if str(error) == 'cloud_remote_safety_check_failed' and ':' in remote and remote.split(':', 1)[1].strip('/'):
                try:
                    run(['mkdir', remote], timeout=60)
                    assert_safe_remote_mirror(run, remote)
                except Failure as retry_err:
                    atomic(root/'CLOUD_RESULT.json', packed({'at': now(), 'status': str(retry_err)}))
                    raise
            else:
                atomic(root/'CLOUD_RESULT.json', packed({'at': now(), 'status': str(error)}))
                raise
        atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'uploading','remote':remote}))
        for operation in ['copy','check']:
            options=['--fast-list','--tpslimit','20','--transfers','16','--checkers','16','--retries','2','--low-level-retries','3','--contimeout','20s','--timeout','90s']
            options+=['--checksum'] if operation=='copy' else ['--one-way']
            try: result=run([operation,str(source),remote]+options,timeout=3600)
            except (OSError,subprocess.TimeoutExpired):
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':operation+'_timeout_or_process_failure'}))
                raise Failure('cloud_'+operation+'_timeout_or_process_failure') from None
            if result.returncode:
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':operation+'_failed','exit_code':result.returncode,'reason':('google_project_rate_limit' if b'RATE_LIMIT_EXCEEDED' in result.stderr or b'rateLimitExceeded' in result.stderr else 'transport_error_details_suppressed')}))
                raise Failure('cloud_'+operation+'_failed')
        atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'remote_check_passed','remote':remote,'verification':'rclone one-way check; content hashes depend on remote support','chatgpt_read':'requires_separate_connector_verification'}))
        atomic(source/'BRIDGE_STATUS.txt','Cloud copy and one-way rclone check passed UTC: '+now()+'\nHash strength depends on the remote. ChatGPT read verification is separate.\n')
        shutil.copyfile(root/'CLOUD_RESULT.json',source/'CLOUD_RESULT.json')
        for name in ['BRIDGE_STATUS.txt','CLOUD_RESULT.json']:
            try: result=run(['copyto',str(source/name),remote+'/'+name,'--checksum','--retries','2','--timeout','60s'],timeout=180)
            except (OSError,subprocess.TimeoutExpired):
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'status_publication_failed','data_checksum_verified':True,'failed_file':name,'reason':'timeout_or_process_failure'}))
                raise Failure('cloud_status_publication_failed') from None
            if result.returncode:
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'status_publication_failed','data_checksum_verified':True,'failed_file':name,'reason':'transport_failure','exit_code':result.returncode}))
                raise Failure('cloud_status_publication_failed')
        return 'remote_check_passed'

class DisabledAdapter:
    """Local-only mode is a complete, successful operating mode."""
    def publish(self,root):
        atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'disabled_local_only'}))
        return 'disabled'
    def finalize(self,root): return None

def cloud_adapter(cfg):
    kind=cfg.get('type','disabled')
    if kind=='disabled': return DisabledAdapter()
    if kind=='folder': return FolderAdapter(cfg)
    if kind=='rclone':
        if not cfg.get('remote'): raise Failure('cloud_remote_missing')
        return RcloneAdapter(cfg)
    raise Failure('unsupported_cloud_adapter')

def notify(message,root=None):
    # Queue structured notifications; the desktop service owns system delivery.
    if root is None:return False
    from change_feed import enqueue
    import re
    body=re.sub(r'。?(打开|请打开|详见|检查网络/代理，下一轮重试；详见).*$', '', message)
    accepted=enqueue(root,'Canvas 同步状态',body+'。点击查看状态与处理建议。','health')
    atomic(root/'NOTIFICATION_STATUS.json',packed({'at':now(),'queued':accepted,'command_accepted':False,'screen_delivery':'pending_desktop_service','message':body,'route':'health'}))
    return accepted

def credential():
    from keychain_setup import read
    try:
        value=read()
        if not value: raise RuntimeError('empty')
        return value
    except (RuntimeError,UnicodeError): raise Failure('canvas_keychain_credential_missing_or_locked') from None

def expiry_reminder(cfg,root):
    expiry=cfg.get('token_expiry_guidance')
    if not expiry: return
    remaining=(dt.datetime.fromisoformat(expiry)-dt.datetime.now(UTC)).total_seconds()/86400
    marker=root/'last_expiry_reminder.txt'; today=dt.datetime.now().date().isoformat()
    if remaining<=14 and (not marker.exists() or marker.read_text(encoding="utf-8")!=today):
        message='Canvas token 按设置时建议日期预计将在 '+str(max(0,int(remaining)))+' 天内到期，请在 Canvas 生成新 token 并用本机保存工具替换。实际到期时间以 Canvas 为准。'
        atomic(root/'CREDENTIAL_EXPIRY.txt',message+'\nConfigured guidance: '+expiry)
        if notify(message,root): atomic(marker,today)

def due(root):
    local=dt.datetime.now().astimezone()
    slots=[local.replace(hour=h,minute=0,second=0,microsecond=0) for h in [0,8,10,12,14,16,18,20,22]]
    latest=max(s for s in slots if s<=local)
    p=root/'last_attempt_slot.txt'
    needed=not p.exists() or p.read_text(encoding="utf-8")!=latest.isoformat()
    try:
        retry=json.loads((root/'RETRY_STATE.json').read_text(encoding="utf-8"))
        if retry.get('slot')==latest.isoformat() and retry.get('retry_at'):
            needed=needed or dt.datetime.fromisoformat(retry['retry_at'])<=local
    except (OSError,ValueError,TypeError): pass
    return latest.isoformat(),needed

def mark_attempt(root,slot,status,errors,reason=None,run_id=None):
    # Record the slot at completion, so sleep-spanning runs do not cause back-to-back full scans.
    slot=due(root)[0]
    transient=status in ('failed','deferred') or 'cloud_' in status or 'reading_failure' in status or any(e[2] not in ('HTTP_403','HTTP_404') for e in errors)
    try: prior=json.loads((root/'RETRY_STATE.json').read_text(encoding="utf-8"))
    except (OSError,ValueError): prior={}
    same_run=run_id is not None and prior.get('run_id')==run_id
    count=prior.get('attempts',0)+(0 if same_run else 1) if prior.get('slot')==slot else 1
    if status=='deferred': count=prior.get('attempts',0) if prior.get('slot')==slot else 0
    retry_time=dt.datetime.now().astimezone()+dt.timedelta(minutes=15*min(count,4))
    if status=='deferred': retry_time=dt.datetime.now().astimezone()+dt.timedelta(seconds=60)
    if 0<=retry_time.hour<8: retry_time=retry_time.replace(hour=8,minute=0,second=0,microsecond=0)
    retry_at=retry_time.isoformat() if transient else None
    atomic(root/'last_attempt_slot.txt',slot)
    atomic(root/'RETRY_STATE.json',packed({'slot':slot,'attempts':count,'retry_at':retry_at,'reason':reason or status,'run_id':run_id}))

def run_metadata_only(cfg,api):
    """Separate store/lock; never invoke full-sync completion or publication."""
    root=Path(cfg['data_root']).expanduser()/'metadata-only'
    # Fail closed on preexisting aliases into canonical storage.
    if root.is_symlink(): raise Failure('unsafe_metadata_storage')
    if root.exists():
        for path in root.rglob('*'):
            if path.is_symlink() or (path.is_file() and path.stat().st_nlink>1):
                raise Failure('unsafe_metadata_storage')
    root.mkdir(parents=True,exist_ok=True)
    with open(root/'sync.lock','w') as lock:
        try: lock_file(lock,exclusive=True,nonblocking=True)
        except (BlockingIOError, OSError): return {'mode':'metadata-only','status':'busy'}
        store=Store(root)
        try:
            store.db.execute('UPDATE runs SET status="interrupted",finished=? WHERE status="running"',(now(),))
            store.db.commit()
            job=Sync(dict(cfg,data_root=str(root)),api,store,resume=True,metadata_only=True)
            atomic(root/'METADATA_RESULT.json',packed({'mode':'metadata-only','status':'running','full_sync_completed':False}))
            count=job.run()
            faults=[e for e in job.errors if e[2] not in ('HTTP_403','HTTP_404')]
            status='partial_failure' if faults else ('success_with_limits' if job.errors else 'success')
            if status.startswith('success'): job.checkpoint.finish()
            store.db.execute('UPDATE runs SET status=?,finished=? WHERE id=?',(status,now(),job.stamp))
            store.db.commit()
            result={'mode':'metadata-only','status':status,'courses':count,
                    'failed_requests':len(faults),'limited_requests':len(job.errors)-len(faults),
                    'completed_endpoints':job.completed_endpoints,'files_downloaded':0,
                    'resumed_scopes':job.checkpoint.reused,
                    'file_transfers':'intentionally_skipped',
                    'full_sync_completed':False}
            atomic(root/'METADATA_RESULT.json',packed(result))
            return result
        except Exception as error:
            reason=failure_reason(error)
            budget_exceeded=reason=='run_budget_exceeded_retry_scheduled'
            status='paused' if budget_exceeded else 'deferred' if isinstance(error,Deferred) else 'failed'
            result={'mode':'metadata-only','status':status,
                    'reason':'run_budget_exceeded' if budget_exceeded else reason,
                    'resumable':True,'file_transfers':'intentionally_skipped',
                    'files_downloaded':0,'full_sync_completed':False}
            atomic(root/'METADATA_RESULT.json',packed(result))
            store.db.execute('UPDATE runs SET status=?,finished=? WHERE status="running"',(status,now()))
            store.db.commit()
            return result
        finally:
            store.db.close()


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(); mode=parser.add_mutually_exclusive_group(); mode.add_argument('--scheduled',action='store_true'); mode.add_argument('--publish-only',action='store_true',help='Rebuild reading copies and verify cloud; keep Canvas observation times unchanged')
    mode.add_argument('--profile-only',action='store_true',help='仅个人资料，不保存 / Profile only; no persistence')
    mode.add_argument('--account-discovery',action='store_true',help='仅账户发现，不保存 / Account discovery; no persistence')
    mode.add_argument('--metadata-only',action='store_true',help='隔离元数据，不下载 / Isolated metadata; no downloads')
    args=parser.parse_args()
    cfg=load_config()
    if args.profile_only or args.account_discovery or args.metadata_only:
        try:
            api=API(cfg['canvas_url'],credential())
            if args.metadata_only:
                result=run_metadata_only(cfg,api)
            else:
                api.deadline=time.time()+cfg.get('canvas_budget_seconds',5400)
                result=bounded_account(api,args.account_discovery)
        except Deferred as error:
            result={'status':'deferred','reason':failure_reason(error)}
        except Exception as error:
            # No arbitrary exception text or credentials in terminal output.
            result={'status':'failed','reason':failure_reason(error)}
        print(packed(result))
        return 0 if result['status'] in ('success','success_with_limits') else 1
    root=Path(cfg['data_root']).expanduser(); root.mkdir(parents=True,exist_ok=True)
    with open(root/'sync.lock','w') as lock:
        try: lock_file(lock,exclusive=True,nonblocking=True)
        except (BlockingIOError, OSError): return 75 if args.publish_only else 0
        try: ensure_awake(force=True)
        except Deferred as error:
            schedule_state(root,'waiting_for_open_lid',str(error))
            if args.publish_only: atomic(root/'CLOUD_REFRESH_RESULT.json',packed({'at':now(),'status':'deferred','reason':str(error)}))
            print('deferred: '+str(error)); return 0
        if args.publish_only:
            from publish_library import republish
            return republish(cfg,root)
        try: pending_publish=json.loads((root/'CLOUD_REFRESH_RESULT.json').read_text(encoding="utf-8")).get('status')=='deferred'
        except (OSError,ValueError): pending_publish=False
        if args.scheduled and pending_publish:
            from publish_library import republish
            return republish(cfg,root)
        slot,needed=due(root)
        if args.scheduled and not needed:
            schedule_state(root,'idle');return 0
        schedule_state(root,'running')
        s=Store(root); sync=None
        s.db.execute('UPDATE runs SET status="interrupted",finished=? WHERE status="running"',(now(),)); s.db.commit()
        atomic(root/'RUN_RESULT.json',packed({'at':now(),'status':'running','note':'previous data is retained; this run is not yet complete'}))
        try:
            expiry_reminder(cfg,root)
            api=API(cfg['canvas_url'],credential()); sync=Sync(cfg,api,s,resume=True)
            count=sync.run(); faults=[e for e in sync.errors if e[2] not in ('HTTP_403','HTTP_404')]
            status='partial_failure' if faults else ('success_with_limits' if sync.errors else 'success')
            sync.summaries(status)
            generation={'id':sync.stamp,'at':now(),'status':status,'valid_run_ids':sync.change_runs,
                        'completed_endpoints':sync.completed_endpoints,'errors':sync.errors,
                        'meaning':'Canvas collection reached its end; per-endpoint success and observation time still govern claims.'}
            atomic(root/'SOURCE_GENERATION.json',packed(generation))
            atomic(root/'RUN_RESULT.json',packed({'at':now(),'started_at':sync.stamp,'source_generation_id':sync.stamp,'status':status,'courses':count,'errors':sync.errors,'cloud_phase':'pending'}))
            sync.progress('cloud')
            try:
                bridge=cloud_adapter(cfg['cloud_adapter']).publish(root)
                if bridge not in ('disabled','remote_check_passed') and cfg['cloud_adapter'].get('type')!='folder':
                    status+='; cloud_remote_unverified'
            except (Failure,OSError): status+='; cloud_failure'
            try: readability=json.loads((root/'assistant_shared/READABILITY_STATUS.json').read_text(encoding="utf-8"))
            except (OSError,ValueError): readability={'status':'unknown'}
            if readability.get('status')=='attention_required':status+='; reading_failure'
            sync.summaries(status)
            bridge_identity={k:cfg['cloud_adapter'].get(k) for k in ['type','remote']}
            result={'at':now(),'started_at':sync.stamp,'source_generation_id':sync.stamp,'status':status,'courses':count,'errors':sync.errors,'resumed_scopes':sync.checkpoint.reused,'cloud':bridge_identity,'cloud_state_file':'CLOUD_RESULT.json','readability':{k:readability.get(k) for k in ['status','generated_at','deck_count','indexed_count','derived_pdf_count']}}
            atomic(root/'RUN_RESULT.json',packed(result)); atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
            sync.progress('finished',status=status)
            s.db.execute('UPDATE runs SET status=?,finished=? WHERE id=?',(status,now(),sync.stamp)); s.db.commit()
            mark_attempt(root,slot,status,sync.errors,run_id=sync.stamp)
            try: cloud_adapter(cfg['cloud_adapter']).finalize(root)
            except (Failure,OSError):
                status+='; cloud_failure'; result['status']=status; result['final_status_publication']='failed'
                sync.summaries(status); sync.progress('finished',status=status)
                atomic(root/'RUN_RESULT.json',packed(result)); atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
                try: previous=json.loads((root/'CLOUD_RESULT.json').read_text(encoding="utf-8")).get('status')
                except (OSError,ValueError): previous=None
                if previous not in ('unsafe_existing_cloud_mirror','cloud_remote_safety_check_failed'):
                    atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'final_status_publication_failed'}))
                s.db.execute('UPDATE runs SET status=? WHERE id=?',(status,sync.stamp)); s.db.commit()
                mark_attempt(root,slot,status,sync.errors,run_id=sync.stamp)
            from study_health import notify_result
            notify_result(root,status,sync.errors,False,notify)
            from change_feed import notify_changes
            notify_changes(root,sync.change_runs)
            from study_health import notify_readability
            notify_readability(root,notify)
            from study_reader import build
            try: build(root)
            except Exception:
                atomic(root/'READER_ERROR.json',packed({'at':now(),'status':'reader_generation_failed'}))
                notify('本地阅读目录生成失败；同步结果已保存，请检查 READER_ERROR.json。',root)
            if not sync.errors: atomic(root/'last_canvas_success.txt',now())
            if not faults and 'cloud_' not in status and 'reading_failure' not in status: sync.checkpoint.finish()
            schedule_state(root,'idle' if not faults and 'cloud_' not in status and 'reading_failure' not in status else 'retry_scheduled')
            print(status); return 1 if faults or 'cloud_' in status or 'reading_failure' in status else 0
        except Deferred as error:
            # A lid closure is normal, not proof that an endpoint failed or that
            # content disappeared. Do not start cloud traffic while sleeping.
            reason=str(error)
            try: phase=json.loads((root/'SYNC_PROGRESS.json').read_text(encoding="utf-8")).get('phase')
            except (OSError,ValueError): phase=None
            if phase=='cloud':
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'deferred','reason':reason,'note':'Upload interrupted; retained remote files are not proof of current completion.'}))
            result={'at':now(),'started_at':sync.stamp if sync else None,'status':'deferred','reason':reason,
                    'errors':sync.errors if sync else [],'data_retained':True,'paused_phase':phase,'resume':'completed scopes within 2 hours; otherwise fresh scan'}
            atomic(root/'RUN_RESULT.json',packed(result));atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
            if sync:
                sync.summaries('deferred');sync.progress('waiting_for_open_lid',status='deferred')
                s.db.execute('UPDATE runs SET status="deferred",finished=? WHERE id=?',(now(),sync.stamp));s.db.commit()
            mark_attempt(root,slot,'deferred',[],reason,run_id=sync.stamp if sync else None)
            schedule_state(root,'waiting_for_open_lid',reason)
            from study_health import notify_result
            notify_result(root,'deferred',[],False,notify,reason=reason)
            print('deferred: '+reason);return 0
        except Exception as e:
            error=str(e) if isinstance(e,Failure) else type(e).__name__
            result={'at':now(),'started_at':sync.stamp if sync else None,'status':'failed','reason':error,'errors':sync.errors if sync else []}
            atomic(root/'RUN_RESULT.json',packed(result)); atomic(root/'LAST_COMPLETED_RUN.json',packed(result))
            if sync:
                sync.errors.append(('system','run',error)); sync.summaries('failed'); sync.progress('finished',status='failed')
                s.db.execute('UPDATE runs SET status="failed",finished=? WHERE id=?',(now(),sync.stamp)); s.db.commit()
            else: atomic(root/'STATUS.txt','同步失败，不能视作无更新。\n时间 UTC: '+now()+'\n原因: '+error+'\n云桥未完成验证。\n')
            mark_attempt(root,slot,'failed',sync.errors if sync else [],error,run_id=sync.stamp if sync else None)
            schedule_state(root,'retry_scheduled',error)
            try: cloud_adapter(cfg['cloud_adapter']).finalize(root)
            except (Failure,OSError,Deferred):
                atomic(root/'CLOUD_RESULT.json',packed({'at':now(),'status':'final_status_publication_failed'}))
            from study_health import notify_result
            notify_result(root,'failed',sync.errors if sync else [],False,notify,reason=error)
            from study_reader import build
            try: build(root)
            except Exception: pass
            # The next scheduled slot retries independently of any agent or LLM.
            print('failed: '+error); return 1

if __name__=='__main__': sys.exit(main())
