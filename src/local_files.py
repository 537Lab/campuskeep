"""Exact local synced-file catalog. No sync, downloads, native calls or canonical SQLite queries.

Canonical DB/WAL are bounded guarded byte reads, queried only in a disposable
snapshot. Overview checks path metadata; explicit resolve also verifies bytes.
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
import sqlite3
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from reminder_local_candidates import safe_tree
from history_snapshot import history_snapshot
from sync import canvas_file_references, CanvasFileLinkParser
ID=re.compile(r'[1-9][0-9]{0,19}')
SCOPE=re.compile(r'(course|group)_([1-9][0-9]{0,19})')
HEX=re.compile(r'[0-9a-f]{64}')
FIELDS=('id','updated_at','modified_at','size','filename')
NOTES={'AVAILABLE':'已有本地版本；打开时核验内容 / Local copy; verified on action',
       'MISSING_LOCAL':'本地文件已缺失 / Local file missing',
       'VERSION_NOT_DOWNLOADED':'当前版本尚未下载，不会自动下载 / Current version not downloaded',
       'AMBIGUOUS':'同一身份存在冲突记录，无法安全定位 / Conflicting metadata',
       'UNSAFE_PATH':'路径不满足已同步文件规则 / Unsafe synced path'}
def version(body):
    return hashlib.sha256(json.dumps({k:body.get(k) for k in FIELDS},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
def opaque(scope,fid,revision):
    return hashlib.sha256(json.dumps([scope,fid,revision],separators=(',',':')).encode()).hexdigest()
def exact_references(body,course,origin):
    class ExactParser(CanvasFileLinkParser):
        def add_url(self,value):
            try:path=urlsplit(html.unescape(str(value))).path
            except ValueError:return
            if re.fullmatch(r'/(?:api/v1/)?courses/'+re.escape(course)+r'/files/[1-9][0-9]{0,19}(?:/(?:download|preview|render|show))?/?',path):super().add_url(value)
    parser=ExactParser(course,origin)
    fields={'description','message','body','syllabus_body','html','content','comment','lock_explanation'}
    def visit(value,key=''):
        if isinstance(value,dict):
            for k,v in value.items():visit(v,k.lower())
        elif isinstance(value,list):
            for v in value:visit(v,key)
        elif isinstance(value,str) and key in fields:
            parser.feed(value);decoded=html.unescape(value)
            if decoded!=value:parser.feed(decoded)
    visit(body)
    return canvas_file_references(body,course,origin)&parser.ids

def reference_labels(body, course, origin):
    """Display labels from exact same-course links; labels never establish identity."""
    labels = {}
    class Labels(CanvasFileLinkParser):
        def __init__(self):
            super().__init__(course, origin); self.active = set(); self.parts = []; self.title = ''
        def handle_starttag(self, tag, attrs):
            if tag != 'a': return
            self.ids = set()
            super().handle_starttag(tag, attrs)
            self.active = self.ids & exact_references({'body': '<a '+ ' '.join(
                str(k)+'="'+html.escape(str(v), quote=True)+'"' for k,v in attrs if v is not None)+'></a>'}, course, origin)
            self.parts = []; self.title = dict(attrs).get('title') or ''
        def handle_data(self, data):
            if self.active: self.parts.append(data)
        def handle_endtag(self, tag):
            if tag != 'a': return
            label = re.sub(r'\s+', ' ', ''.join(self.parts).strip() or self.title.strip())[:250]
            if label:
                for fid in self.active: labels.setdefault(fid, label)
            self.active = set()
    parser = Labels()
    def visit(value, key=''):
        if isinstance(value, dict):
            for k,v in value.items(): visit(v, k.lower())
        elif isinstance(value, list):
            for v in value: visit(v, key)
        elif isinstance(value, str) and key in {'description','message','body','syllabus_body','html','content','comment','lock_explanation'}:
            parser.feed(value); parser.close()
            if html.unescape(value) != value: parser.feed(html.unescape(value))
    visit(body)
    return labels

def stamp(value):
    try:
        date=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
        return date.timestamp() if date.tzinfo else float('-inf')
    except (ValueError,TypeError,AttributeError,OverflowError):return float('-inf')
MAX_CATALOG_RECORDS=50_000
MAX_CATALOG_BYTES=64*1024*1024
MAX_CATALOG_BODY_BYTES=2*1024*1024
def _bounded_rows(cursor,fields):
    rows=[];size=0
    for values in cursor:
        if len(rows)>=MAX_CATALOG_RECORDS:raise ValueError('local_files_record_limit')
        for field,value in zip(fields,values):
            if isinstance(value,str):
                amount=len(value.encode())
                if amount>MAX_CATALOG_BODY_BYTES:raise ValueError('local_files_body_limit')
                size+=amount
        if size>MAX_CATALOG_BYTES:raise ValueError('local_files_memory_limit')
        rows.append(dict(zip(fields,values)))
    return rows

def snapshot(root, file_identity=None):
    object_sql = "SELECT scope,kind,id,CASE WHEN length(CAST(body AS BLOB))<=2097152 THEN body ELSE NULL END,last_seen,state,hash FROM objects WHERE "
    download_sql = 'SELECT scope,id,version,path,hash FROM downloads'
    if file_identity is None:
        object_sql += "kind IN ('known_courses','files','folders','assignments','announcements') OR kind='module_file_'||id OR kind='referenced_file_'||id"
        args = ()
    else:
        # Keep all competing sources and versions, even when verifying one file.
        object_sql += "scope=? AND id=? AND kind IN ('files','module_file_'||id,'referenced_file_'||id)"
        download_sql += ' WHERE scope=? AND id=?'
        args = file_identity
    with history_snapshot(root) as c:
        objects=_bounded_rows(c.execute(object_sql,args), ('scope','kind','id','body','last_seen','state','hash'))
        downloads=_bounded_rows(c.execute(download_sql,args), ('scope','id','version','path','hash'))
    for row in objects:
        if any(not isinstance(row[k],str) for k in ('scope','kind','id','body','hash','state')) or row['last_seen'] is not None and not isinstance(row['last_seen'],str):raise ValueError('local_files_invalid')
        if not HEX.fullmatch(row['hash']) or hashlib.sha256(row['body'].encode()).hexdigest()!=row['hash']:raise ValueError('local_files_invalid')
        row['body']=json.loads(row['body'])
        if not isinstance(row['body'],dict):raise ValueError('local_files_invalid')
    for row in downloads:
        if any(not isinstance(row[k],str) for k in ('scope','id','version','path','hash')) or not SCOPE.fullmatch(row['scope']) or not ID.fullmatch(row['id']) or not HEX.fullmatch(row['version']) or not HEX.fullmatch(row['hash']):raise ValueError('local_files_invalid')
    return objects,downloads

MAX_FOLDER_DEPTH=64
MAX_FOLDER_LABEL=256
def folder_key(scope,fid):
    # Navigation identifiers are deliberately disjoint from file action keys.
    return opaque(scope,'folder',fid)

def folder_scope_matches(scope,body):
    kind,identity=scope.split('_',1)
    field='course_id' if kind=='course' else 'group_id'
    direct=body.get(field)
    context=body.get('context_id');context_type=body.get('context_type')
    if direct is not None and str(direct)!=identity:return False
    if context is not None or context_type is not None:
        if str(context)!=identity or context_type!=kind.capitalize():return False
    other=body.get('group_id' if kind=='course' else 'course_id')
    return other is None and (str(direct)==identity or (str(context)==identity and context_type==kind.capitalize()))

def folder_graph(objects):
    candidates={};invalid=set();nodes={};parents={}
    for row in objects:
        scope=row['scope'];fid=row['id'];body=row['body']
        if row['kind']!='folders' or not SCOPE.fullmatch(scope) or not ID.fullmatch(fid):continue
        candidates.setdefault((scope,fid),[]).append(row)
    for identity,rows in candidates.items():
        scope,fid=identity;newest=max(stamp(r['last_seen']) for r in rows)
        current=[r for r in rows if stamp(r['last_seen'])==newest];body=current[0]['body']
        parent=body.get('parent_folder_id');name=body.get('name')
        if (newest==float('-inf') or len({r['hash'] for r in current})!=1 or
            str(body.get('id'))!=fid or not folder_scope_matches(scope,body) or
            'parent_folder_id' not in body or (parent is not None and not ID.fullmatch(str(parent))) or
            not isinstance(name,str) or not name.strip()):
            invalid.add(identity);continue
        parents[identity]=(scope,str(parent)) if parent is not None else None
        nodes[identity]={'key':folder_key(scope,fid),'scope':scope,'parent_key':folder_key(scope,str(parent)) if parent is not None else None,'name':name[:MAX_FOLDER_LABEL],'status':'VERIFIED'}
    # Every ancestor must be an exact same-scope, unambiguous node; cap depth and reject cycles.
    for identity in nodes:
        seen=set();cursor=identity
        while cursor is not None:
            if cursor in seen or cursor not in nodes or cursor in invalid or len(seen)>=MAX_FOLDER_DEPTH:
                invalid.add(identity);break
            seen.add(cursor)
            cursor=parents[cursor]
    return {identity:node for identity,node in nodes.items() if identity not in invalid}, {i[0] for i in invalid}

def consistent_source_identity(key,item):
    if not isinstance(item,dict):return True
    scope=str(key).split('/',1)[0]
    for field in ('key','source_key'):
        if field in item and item[field]!=key:return False
    if 'scope' in item and item['scope']!=scope:return False
    if scope.startswith('course_') and 'course_id' in item and str(item['course_id'])!=scope[7:]:return False
    return True

def exact_course_scope(key,item):
    match=re.fullmatch(r'(course_[1-9][0-9]{0,19})/(?:assignments|announcements|files)/[1-9][0-9]{0,19}',str(key))
    if not match or not isinstance(item,dict):return None
    scope=match[1]
    # Display course labels never establish identity. At least one exact source identity is required.
    identities=[item[field] for field in ('key','source_key') if field in item]
    if not identities or any(value!=key for value in identities):return None
    if 'scope' in item and item['scope']!=scope:return None
    if 'course_id' in item and str(item['course_id'])!=scope[7:]:return None
    return scope

def checked_path(root,row,verified_dirs=None,expected_size=None):
    root=Path(root).absolute();path=Path(row['path'])
    if not path.is_absolute() or '..' in path.parts:raise ValueError('local_file_unsafe')
    if verified_dirs is None:
        if not safe_tree(root) or not safe_tree(path):raise ValueError('local_file_unsafe')
    else:
        if root not in verified_dirs:
            if not safe_tree(root):raise ValueError('local_file_unsafe')
            verified_dirs.add(root)
        # 仅在单次 Catalog._load() 内去重相同父目录的 symlink 检查，每份目标文件仍单独 lstat 核验
        cur=path.parent
        to_check=[]
        while cur!=root and cur not in verified_dirs:
            to_check.append(cur)
            if cur.parent==cur:break
            cur=cur.parent
        for d in to_check:
            if not safe_tree(d) if d==to_check[-1] and cur!=root else d.is_symlink():raise ValueError('local_file_unsafe')
            verified_dirs.add(d)
    try:parts=path.relative_to(root).parts
    except ValueError:raise ValueError('local_file_unsafe') from None
    if len(parts)!=6 or parts[:3]!=('courses',row['scope'],'files') or parts[3]!=row['id'] or parts[4]!=row['version'] or parts[5] in ('','.','..') or not SCOPE.fullmatch(row['scope']) or not ID.fullmatch(row['id']) or not HEX.fullmatch(row['version']):raise ValueError('local_file_unsafe')
    try:info=path.lstat()
    except FileNotFoundError:raise ValueError('local_file_missing') from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('local_file_unsafe')
    if type(expected_size) is int and info.st_size!=expected_size:raise ValueError('local_file_changed')
    return path

def anchored_stream(path):
    """Walk every component from / using retained O_NOFOLLOW directory fds."""
    if sys.platform=='win32':
        from platform_compat import verify_safe_tree_windows
        safe_p=verify_safe_tree_windows(path)
        return safe_p.open('rb')
    parts=Path(path).absolute().parts
    directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[1:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            os.close(directory);directory=child
        fd=os.open(parts[-1],os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=directory)
        return os.fdopen(fd,'rb')
    finally:os.close(directory)

@dataclass
class VerifiedFile:
    path:Path
    stream:object
    signature:tuple
    def unchanged(self):
        info=os.fstat(self.stream.fileno())
        return self.signature==tuple(getattr(info,k) for k in ('st_dev','st_ino','st_nlink','st_size','st_mtime_ns','st_ctime_ns'))
    def __enter__(self):return self
    def __exit__(self,*args):self.stream.close()


class Catalog:
    def __init__(self,root,origin,*,file_identity=None):
        self.root=Path(root);self.origin=origin;self.entries=[];self.folders=[];self.sources={};self.bindings={};self.fingerprints={};self.source_bindings={};self.status='READY';self.note='已有同步副本；不会自动下载，打开时核验内容。 / Existing synced copies; no automatic downloads. Content checked on action.'
        try:self._load(file_identity)
        except (OSError,ValueError,sqlite3.Error,TypeError,KeyError,OverflowError):
            self.status='UNAVAILABLE';self.note='本地文件目录不可安全读取；不表示没有文件。 / Local file catalog unavailable, not empty.';self.entries=[];self.folders=[];self.sources={};self.bindings={}
    def _load(self,file_identity):
        objects,downloads=snapshot(self.root,file_identity);files={};courses={}
        folders,unknown_scopes=folder_graph(objects)
        self.folders=list(folders.values());unknown_folders={}
        def unknown_folder(scope):
            if scope not in unknown_folders:
                key=unknown_folders[scope]=folder_key(scope,'unknown')
                self.folders.append({'key':key,'scope':scope,'parent_key':None,'name':'文件夹归属未确认 / Unknown folder','status':'UNKNOWN'})
            return unknown_folders[scope]
        for scope in sorted(unknown_scopes):unknown_folder(scope)
        for r in objects:
            b=r['body'];scope=r['scope'];fid=str(r['id'])
            if r['kind']=='known_courses' and r['scope']=='account':courses[fid]=b.get('course_code') or b.get('name') or 'course_'+fid
            if not isinstance(scope,str) or not SCOPE.fullmatch(scope) or not ID.fullmatch(fid):continue
            if str(b.get('id'))!=fid:continue
            if r['kind']=='files' or r['kind'] in ('module_file_'+fid,'referenced_file_'+fid):files.setdefault((scope,fid),[]).append(r)
        downloads_by_identity={}
        for d in downloads:
            downloads_by_identity.setdefault((d['scope'],str(d['id']),d['version']),[]).append(d)
        verified_dirs=set()
        for (scope,fid),rows in sorted(files.items()):
            newest=max(stamp(r['last_seen']) for r in rows);current=[r for r in rows if stamp(r['last_seen'])==newest]
            consistent=len({x['hash'] for x in current})==1
            r=current[0];b=r['body'];revision=version(b);key=opaque(scope,fid,revision)
            matching=downloads_by_identity.get((scope,fid,revision),[])
            state='AMBIGUOUS' if not consistent or len(matching)>1 else 'VERSION_NOT_DOWNLOADED'
            if state!='AMBIGUOUS' and matching:
                binding=matching[0]
                try:
                    checked_path(self.root,binding,verified_dirs,b.get('size'))
                    state='AVAILABLE'
                except ValueError as e:
                    state='MISSING_LOCAL' if str(e) in ('local_file_missing','local_file_changed') else 'UNSAFE_PATH'
            entry={'key':key,'scope':scope,'file_id':fid,'version':revision,'course':courses.get(scope[7:],scope) if scope.startswith('course_') else scope,'name':str(b.get('display_name') or b.get('filename') or 'File '+fid),'filename':str(b.get('filename') or ''),'size':b.get('size'),'state':r['state'],'retained':any(x['state'] in ('missing','deleted') for x in current),'last_seen':r['last_seen'],'status':state,'note':NOTES[state],'source':self.origin+'/'+('courses/'+scope[7:] if scope.startswith('course_') else 'groups/'+scope[6:])+'/files/'+fid}
            folder=folders.get((scope,str(b.get('folder_id')))) if newest!=float('-inf') and consistent else None
            entry.update(folder_key=folder['key'] if folder else unknown_folder(scope),folder_status='VERIFIED' if folder else 'UNKNOWN',source_updated_at=b.get('updated_at'),source_modified_at=b.get('modified_at'))
            self.entries.append(entry)
            if state=='AVAILABLE':
                self.bindings[key]=binding
                self.fingerprints[key]=sorted((x['kind'],x['hash'],x['last_seen'],x['state']) for x in current)
        by_id={(e['scope'],e['file_id']):e for e in self.entries}
        self.entries_by_identity=by_id
        for r in objects:
            scope=r['scope'];kind=r['kind'];sid=str(r['id']);b=r['body']
            if kind not in ('assignments','announcements') or not re.fullmatch(r'course_[1-9][0-9]{0,19}',scope) or str(b.get('id'))!=sid or not ID.fullmatch(sid):continue
            key=scope+'/'+kind+'/'+sid;refs=exact_references(b,scope[7:],self.origin)
            labels=reference_labels(b,scope[7:],self.origin);rows=[]
            for fid in sorted(refs):
                identity=(scope,fid)
                if identity not in by_id:
                    # A source link is sufficient for an explicit exact-file
                    # permission check. No course-directory access is needed.
                    entry={'key':opaque(scope,fid,'source-link'),'scope':scope,'file_id':fid,'version':None,
                           'course':courses.get(scope[7:],scope),'name':labels.get(fid) or 'Canvas file '+fid,
                           'filename':'','size':None,'status':'VERSION_NOT_DOWNLOADED','metadata_status':'SOURCE_LINK_ONLY',
                           'note':'正文明确链接；获取时核对文件信息 / Exact source link; metadata checked on request',
                           'source':self.origin+'/courses/'+scope[7:]+'/files/'+fid,
                           'folder_key':unknown_folder(scope),'folder_status':'UNKNOWN'}
                    by_id[identity]=entry;self.entries.append(entry)
                entry=by_id[identity]
                if entry.get('metadata_status')=='SOURCE_LINK_ONLY' and entry['name']=='Canvas file '+fid and fid in labels:entry['name']=labels[fid]
                sources=entry.setdefault('reference_sources',[])
                if not any(s['key']==key for s in sources):sources.append({'key':key,'title':str(b.get('name') or b.get('title') or '')[:250]})
                rows.append(entry)
            mapping={'status':'CURRENT_ATTACHMENTS' if rows else 'NO_EXACT_REFERENCES','entries':rows,'note':'当前缓存原文中的精确附件；来源时效另列，不代表实时 Canvas 或历史事件版本。 / Exact current cached-source attachments; freshness shown separately, not live Canvas or historical event versions.'}
            if key in self.sources:self.sources[key]={'status':'AMBIGUOUS','entries':[],'note':'来源身份记录冲突 / Conflicting source identity'}
            else:
                self.sources[key]=mapping
                self.source_bindings[key]=(r['hash'],r['last_seen'])
    def view(self):return {'status':self.status,'entries':self.entries,'folders':self.folders,'note':self.note}
    def association(self,key,item=None):
        if not consistent_source_identity(key,item):return {'status':'UNAVAILABLE_MAPPING','entries':[],'course_scope':None,'note':'来源身份不一致 / Conflicting source identity'}
        result=dict(self._association(key,item))
        result['course_scope']=exact_course_scope(key,item)
        return result
    def _association(self,key,item=None):
        recognized=bool(re.fullmatch(r'(?:course|group)_[1-9][0-9]{0,19}/(?:assignments|announcements|files)/[1-9][0-9]{0,19}',str(key)))
        if not recognized:return {'status':'NO_EXACT_REFERENCES','entries':[],'note':'没有精确的来源附件关联 / No exact source attachment mapping'}
        if self.status!='READY':return {'status':'UNAVAILABLE','entries':[],'note':self.note}
        if key in self.sources:
            binding=self.source_bindings.get(key)
            if not isinstance(item,dict) or binding!=(item.get('source_object_hash'),item.get('source_last_seen')):return {'status':'UNAVAILABLE_MAPPING','entries':[],'note':'索引与原文绑定未确认；下次正常本地索引生成后再查看，不会自动同步。 / Indexed raw-source binding unavailable; wait for normal local index generation. No automatic sync.'}
            return self.sources[key]
        match=re.fullmatch(r'((?:course|group)_[1-9][0-9]{0,19})/files/([1-9][0-9]{0,19})',str(key))
        if match:
            entry=self.entries_by_identity.get(match.groups())
            rows=[entry] if entry else []
            return {'status':'CURRENT_FILE' if rows else 'NO_EXACT_REFERENCES','entries':rows,'note':'当前保留版本；不是历史变化时的版本。 / Current retained version, not historical change version.'}
        return {'status':'NO_EXACT_REFERENCES','entries':[],'note':'没有精确的当前原文附件关联 / No exact current-source attachment mapping'}
    def open_verified(self,key,verify_fresh=True):
        if self.status!='READY':raise ValueError('local_files_unavailable')
        entry=next((e for e in self.entries if e['key']==key),None)
        if not entry:raise ValueError('local_file_not_found')
        if key not in self.bindings:raise ValueError('local_file_'+entry['status'].lower())
        binding=self.bindings[key];path=checked_path(self.root,binding);stream=None
        try:
            stream=anchored_stream(path);opened=os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink!=1:raise ValueError('local_file_unsafe')
            digest=hashlib.sha256()
            while True:
                block=stream.read(1024*1024)
                if not block:break
                digest.update(block)
            after=os.fstat(stream.fileno());fields=('st_dev','st_ino','st_nlink','st_size','st_mtime_ns','st_ctime_ns')
            signature=lambda info:tuple(getattr(info,k) for k in fields)
            if signature(opened)!=signature(after) or digest.hexdigest()!=binding['hash']:raise ValueError('local_file_changed')
            if verify_fresh:
                fresh=Catalog(self.root,self.origin,file_identity=(entry['scope'],entry['file_id']))
                if fresh.status!='READY' or fresh.bindings.get(key)!=binding or fresh.fingerprints.get(key)!=self.fingerprints.get(key):raise ValueError('local_file_binding_changed')
            checked_path(self.root,binding)
            with anchored_stream(path) as current:
                if signature(os.fstat(current.fileno()))!=signature(after):raise ValueError('local_file_changed')
            stream.seek(0)
            return VerifiedFile(path,stream,signature(after))
        except (OSError,ValueError):
            if stream:stream.close()
            raise ValueError('local_file_changed') from None
    def resolve(self,key):
        with self.open_verified(key) as verified:return verified.path
