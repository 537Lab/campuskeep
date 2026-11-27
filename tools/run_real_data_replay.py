#!/usr/bin/env python3
"""Private C1-L replay through existing Portal/Workbench/Web UI; never sync.

真实数据及派生数据库仅保存在原受保护采集目录的同级 replay-* 中。
No generation/identity/override evidence is invented. No external operations.
"""
import argparse
from contextlib import closing
import datetime as dt
import hashlib
import http.server
import json
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import stat
import sys
import tempfile
import threading
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]


def private_directory(path):
    path = Path(path).absolute()
    if path.resolve() != path or not stat.S_ISDIR(path.lstat().st_mode) or path.stat().st_mode & 0o077:
        raise ValueError('private_directory_required')
    return path


def prepare(source, root, pdf_inspection=None):
    os.umask(0o077)
    source = private_directory(source)
    private_directory(source.parent)
    root = Path(root).absolute()
    if root.parent != source.parent or not root.name.startswith('replay-') or root.exists():
        raise ValueError('new_private_sibling_replay_root_required')
    root.mkdir(mode=0o700)
    (root/'tmp').mkdir(mode=0o700)
    tempfile.tempdir = str(root/'tmp')
    def read(number):
        path = source/f'response-{number:02}.json'
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError('private_regular_response_required')
        return json.loads(path.read_bytes())
    assignments, announcements = read(3), read(4)
    ids = {a['course_id'] for a in assignments}
    if len(ids) != 1: raise ValueError('one_collected_course_required')
    course = next(c for c in read(2) if c['id'] in ids)
    link = urlsplit(assignments[0]['html_url'])
    if link.scheme != 'https' or link.username or link.password: raise ValueError('invalid_source_origin')
    origin = 'https://'+link.netloc
    data = root/'data'; data.mkdir(mode=0o700)
    config = root/'config.json'
    config.write_text(json.dumps(dict(canvas_url=origin, data_root=str(data), recordings_root=str(root/'recordings'), timezone='Asia/Shanghai', cloud_adapter={'type':'disabled'})))
    os.environ['CAMPUSKEEP_CONFIG'] = str(config)
    sys.path.insert(0, str(REPO/'src'))
    # No credential reader, subprocess, sync, download, native bridge or outgoing socket can run.
    def audit(event, args):
        if event in ('socket.connect', 'socket.connect_ex', 'subprocess.Popen', 'os.system'):
            raise PermissionError('replay_external_operation_disabled')
        if event == 'sqlite3.connect' and args[0] != ':memory:':
            dbpath = os.fsdecode(args[0])
            if dbpath.startswith('file:'): dbpath = urlsplit(dbpath).path
            if not Path(dbpath).resolve().is_relative_to(root): raise PermissionError('replay_database_isolation')
        if event == 'open' and isinstance(args[0], (str, bytes)):
            path = Path(os.fsdecode(args[0])).absolute()
            if '/Library/Application Support/' in str(path) or 'CityU-Study' in str(path):
                raise PermissionError('replay_formal_data_access_disabled')
            mode, flags = args[1:3]
            writing = (isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT))
            if writing and not path.resolve().is_relative_to(root): raise PermissionError('replay_write_outside_private_root')
    sys.addaudithook(audit)
    stamp = dt.datetime.fromtimestamp((source/'response-03.json').stat().st_mtime, dt.timezone.utc).isoformat()
    from sync import Store
    store = Store(data)
    scope = 'course_'+str(course['id'])
    def obj(scope, kind, body, number=3):
        # Historical bounded replay: never infer disappearance or fresh coverage.
        observed=dt.datetime.fromtimestamp((source/f'response-{number:02}.json').stat().st_mtime,dt.timezone.utc).isoformat()
        store.ingest(scope,kind,body,stamp,complete=False,observed_at=observed)
    course_view = {k:course[k] for k in ('id','name','course_code','workflow_state') if k in course}
    course_view['enrollments'] = [{k:e[k] for k in ('type','enrollment_state') if k in e} for e in course.get('enrollments',[])]
    obj('account','known_courses',course_view,2)
    # Whitelist UI source fields; never copy profile, secure_params, authors, or signed download URLs.
    fields = ('id','course_id','name','description','due_at','unlock_at','lock_at','html_url','submission_types','allowed_extensions','allowed_attempts','group_category_id','points_possible','published','updated_at','created_at')
    obj(scope,'assignments',[{k:a[k] for k in fields if k in a} for a in assignments],3)
    obj(scope,'announcements',[{k:a[k] for k in ('id','title','message','html_url','posted_at','created_at','updated_at','published','assignment_id') if k in a} for a in announcements],4)
    for n in (5,6,7):
        f=read(n)
        # These are individual referenced metadata responses, not a complete file list.
        obj(scope,'referenced_file_'+str(f['id']),{k:f[k] for k in ('id','filename','display_name','size','updated_at','modified_at','folder_id','content-type','locked','locked_for_user','hidden','hidden_for_user') if k in f},n)
    # No complete/successful generation is synthesized from a bounded historical replay.
    for family,number in (('assignments',3),('announcements',4)):
        observed=dt.datetime.fromtimestamp((source/f'response-{number:02}.json').stat().st_mtime,dt.timezone.utc).isoformat()
        store.endpoint(scope,family,'ok',observed)
    store.db.close()
    if pdf_inspection is not None:
        # Reuse FR2's already inspected bytes/text. No new PDF parse/open or HTTP.
        inspection_path=Path(pdf_inspection).absolute()
        if inspection_path.parent.parent!=source.parent or not inspection_path.parent.name.startswith('replay-'):
            raise ValueError('private_sibling_pdf_inspection_required')
        from local_files import anchored_stream,version,opaque,Catalog,exact_references
        with anchored_stream(inspection_path) as stream:inspection=json.loads(stream.read(5_000_001))
        if inspection.get('safe_for_local_preview') is not True or inspection.get('active_features')!=[]:
            raise ValueError('prior_pdf_safety_required')
        metadata=[read(n) for n in (5,6,7)]
        matched=[f for f in metadata if opaque(scope,str(f['id']),version(f))==inspection.get('catalog_key')]
        if len(matched)!=1:raise ValueError('pdf_metadata_binding_required')
        meta=matched[0];fid=str(meta['id']);revision=version(meta)
        if not any(fid in exact_references(a,str(course['id']),origin) for a in assignments):
            raise ValueError('pdf_assignment_reference_required')
        filename=meta['filename']
        if not isinstance(filename,str) or Path(filename).name!=filename or '/' in filename or '\\' in filename or filename in ('','.','..'):
            raise ValueError('pdf_filename_rejected')
        original=Path(inspection['pdf_file']).absolute()
        if '..' in original.parts or not original.is_relative_to(inspection_path.parent/'data'):
            raise ValueError('pdf_original_isolation_required')
        with anchored_stream(original) as stream:
            raw=stream.read(10_000_001);info=os.fstat(stream.fileno())
        sha=hashlib.sha256(raw).hexdigest()
        if info.st_nlink!=1 or len(raw)!=meta['size'] or len(raw)>10_000_000 or sha!=inspection['pdf_sha256']:
            raise ValueError('pdf_hash_size_required')
        pages=inspection['pages']
        if not isinstance(pages,list) or not 0<len(pages)<=100 or any(not isinstance(p,dict) or type(p.get('page')) is not int or not isinstance(p.get('text'),str) for p in pages):
            raise ValueError('pdf_existing_text_required')
        target=data/'courses'/scope/'files'/fid/revision/filename
        target.parent.mkdir(parents=True,mode=0o700)
        with target.open('xb') as stream:stream.write(raw)
        with closing(sqlite3.connect(data/'history.sqlite3')) as db:
            with db:
                db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',(scope,fid,revision,str(target),sha))
        from study_portal import INDEX_SCHEMA,write
        index=data/'assistant_shared'/'slides'/f'{scope}_{fid}_{revision[:12]}.json'
        write(index,json.dumps(dict(index_schema=INDEX_SCHEMA,source_version=revision,source_sha256=sha,
            slides=[dict(ordinal=p['page'],title='PDF',text=p['text']) for p in pages]),ensure_ascii=False))
        with Catalog(data,origin).open_verified(inspection['catalog_key']) as verified:
            if not verified.unchanged():raise ValueError('replay_pdf_binding_changed')
    from study_portal import build
    build(data)
    from workbench_server import Workbench
    wb = Workbench(data,root/'recordings',root/'missing-native')
    wb.recordings_snapshot = lambda: {'rows':[], 'error':None, 'state':'disabled'}
    import ui_preferences
    ui_preferences.base_dir = lambda: root/'preferences'
    return wb


def serve(wb, port):
    lock = threading.RLock()
    class Handler(http.server.BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(3); super().setup()
        def log_message(self,*args): pass
        def reply(self,status,value,mime='application/json; charset=utf-8'):
            raw = value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False).encode()
            self.send_response(status)
            for k,v in {'Content-Type':mime,'Content-Length':str(len(raw)),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"}.items():self.send_header(k,v)
            self.end_headers(); self.wfile.write(raw)
        def valid_host(self): return self.headers.get('Host') == f'127.0.0.1:{port}'
        def do_GET(self):
            if not self.valid_host(): return self.reply(403,{'error':'host'})
            path = urlsplit(self.path).path
            assets = {'/':'index.html','/app.js':'app.js','/command-palette.js':'command-palette.js','/app.css':'app.css','/favicon.svg':'favicon.svg','/favicon.png':'favicon.png'}
            if path in assets:
                name=assets[path];raw=(REPO/'src/web'/name).read_bytes()
                if path=='/':raw=raw.replace(b'<main id="main-content">','<main id="main-content"><p role="status">C1-L 私有真实数据回放 · 历史缓存；个人截止适用性未确认；外部操作禁用。</p>'.encode())
                mime='text/html' if name.endswith('.html') else 'text/javascript' if name.endswith('.js') else 'text/css' if name.endswith('.css') else 'image/svg+xml'
                return self.reply(200,raw,mime+'; charset=utf-8')
            with lock:
                if path=='/api/state':return self.reply(200,wb.overview())
                if path=='/api/preferences':
                    import ui_preferences
                    return self.reply(200,ui_preferences.snapshot())
            return self.reply(404,{'error':'replay_route_disabled'})
        def do_POST(self):
            if not self.valid_host() or self.headers.get('Origin')!=f'http://127.0.0.1:{port}' or not secrets.compare_digest(self.headers.get('X-Canvas-Study-Token',''),wb.token):return self.reply(403,{'error':'origin_or_token'})
            try:
                size=int(self.headers.get('Content-Length',0))
                if not 2<=size<=16384 or self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError()
                raw=self.rfile.read(size)
                if len(raw)!=size:raise ValueError()
                body=json.loads(raw)
                if self.path!='/api/action' or set(body)!={'action','key','patch'} or body['action']!='task' or not isinstance(body['patch'],dict) or set(body['patch'])!={'personal_due'}:raise ValueError()
                with lock:
                    if body['key'] not in {t['key'] for t in wb.store.tasks()}:raise ValueError()
                    from workbench_store import epoch
                    value=body['patch']['personal_due']
                    if value is not None and epoch(value) is None:raise ValueError()
                    wb.store.edit_task(body['key'],{'personal_due':value})
                return self.reply(200,{'ok':True,'scope':'private_replay_personal_target_only'})
            except (ValueError,KeyError,TypeError,OSError):return self.reply(400,{'error':'replay_action_disabled'})
    server=http.server.ThreadingHTTPServer(('127.0.0.1',port),Handler)
    print('PRIVATE_REPLAY_READY',flush=True)
    try:server.serve_forever()
    finally:server.server_close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',required=True);p.add_argument('--root',required=True);p.add_argument('--port',type=int,default=18590);p.add_argument('--pdf-inspection')
    a=p.parse_args()
    if a.port in (18473,18474) or not 1024<=a.port<=65535:p.error('isolated_port_required')
    serve(prepare(a.source,a.root,a.pdf_inspection),a.port)
