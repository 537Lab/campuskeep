#!/usr/bin/env python3
"""Private loopback workbench. Optional explicit AI; no arbitrary file access."""
import sys
# A single bounded offline-startup trace stays in the private native service log.
# Cancel immediately once the private runtime is active; no recurring watchdog.
if '--offline-rc' in sys.argv:
    import faulthandler
    faulthandler.dump_traceback_later(4, repeat=False)
import contextlib
import copy
from collections import OrderedDict
import stat
import argparse,datetime,hashlib,http.server,json,mimetypes,os,re,secrets,signal,socket,sqlite3,subprocess,sys,threading,time,urllib.parse,uuid
from pathlib import Path
# -I deliberately excludes cwd/script paths; admit only this frozen entry's source.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from platform_compat import lock_file, unlock_file, open_path_native, verify_safe_tree_windows, safe_chmod, platform_name
OFFLINE_RC = '--offline-rc' in sys.argv
if OFFLINE_RC:
    from rc_runtime import activate
    RC_PRIVATE = activate()
    faulthandler.cancel_dump_traceback_later()
from service_resources import resource_files, resource_digest
from workbench_store import Store,load,iso,source_index
from student_state import next_task_change
from classroom_library import Library
from native_reminders import Bridge
from change_feed import feed
from news_timeline import build_timeline
from exam_authority import build_exam_authority
from submission_guard import build_submission_guards, check_submission_candidate
from tonight_priority import build_tonight_priority
from demo_semester import (
    build_synthetic_demo_cheatsheet_source,
    build_synthetic_demo_ledger,
    build_synthetic_demo_view,
    is_runtime_demo_mode,
    set_runtime_demo_mode,
)
from assignment_workflow import project as project_assignment_workflow
from study_briefs import Worker,enrich,automatic_target
from power_state import lid_state
from trust_coverage import coverage
from module_registry import settings_snapshot, documentation_page
import settings
import ui_preferences
import integration_settings
import reminder_preferences
import reminder_policy
import reminder_local_candidates
from local_files import Catalog, history_snapshot
from study_portal import completed_source_generation, STALE_HOURS, plain
from settings import APP_BUNDLE_NAME, APP_EXECUTABLE_NAME, config_path, data_root, load_config, user_home, canvas_url
def _web_root():
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        bundled = Path(sys._MEIPASS) / 'src' / 'web'
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / 'web'

PORT=18474
RUNNING_SHA=hashlib.sha256(Path(__file__).read_bytes()).hexdigest() if Path(__file__).is_file() else hashlib.sha256(b'').hexdigest()
_res_root=_web_root() if getattr(sys,'frozen',False) else Path(__file__).parent
RUNNING_RESOURCES_SHA=resource_digest(resource_files(_res_root)) if _res_root.is_dir() else ''
RUNNING_PYTHON_SHA=hashlib.sha256(Path(sys.executable).resolve().read_bytes()).hexdigest() if Path(sys.executable).is_file() else hashlib.sha256(b'').hexdigest()

def default_native_binary():
    return user_home()/'Applications'/APP_BUNDLE_NAME/'Contents'/'MacOS'/APP_EXECUTABLE_NAME

def exam_history(connection, items):
    """Read Canvas events and earlier assignment/notice revisions with endpoint timestamps."""
    records = []
    for scope, kind, oid, body, seen in connection.execute(
            "SELECT scope,kind,id,body,last_seen FROM objects "
            "WHERE kind IN ('calendar','calendar_events') AND state IN ('visible','locked')"):
        event = json.loads(body)
        if not isinstance(event, dict) or not isinstance(event.get('title'), str):
            raise ValueError('calendar_event_invalid')
        context = event.get('context_code') or scope
        if not isinstance(context, str) or not context.startswith('course_') or scope not in ('account', context):
            continue
        fields = {k: event[k] for k in ('title','start_at','end_at','location_name','updated_at')
                  if isinstance(event.get(k), str)}
        records.append(dict(fields, scope=context, kind=kind, key=f'{scope}/{kind}/{oid}',
                            last_seen=seen, text=plain(event.get('description'))))
    if connection.execute("SELECT name FROM sqlite_master WHERE name='observation_times'").fetchone():
        for scope, kind, oid, body, seen in connection.execute("""
                SELECT c.scope,c.kind,c.id,c.after,o.observed_at
                FROM changes c JOIN observation_times o USING(run,scope,kind)
                JOIN (SELECT scope,kind,id,max(rowid) AS latest FROM changes
                      WHERE kind IN ('announcements','assignments') AND after IS NOT NULL
                      GROUP BY scope,kind,id) USING(scope,kind,id)
                WHERE c.rowid < latest AND c.after IS NOT NULL
                ORDER BY c.rowid"""):
            key = f'{scope}/{kind}/{oid}'
            if key not in items:
                continue
            old = json.loads(body)
            title = old.get('title') or old.get('name')
            text = plain(old.get('message', old.get('description')))
            if isinstance(title, str):
                records.append(dict(scope=scope, kind=kind, key=key, title=title, text=text,
                                    last_seen=seen, historical=True))
    return records

def syllabus_rows(courses):
    """Current and earlier syllabus texts from the index, as exam rule sources."""
    rows = []
    for course in courses:
        syllabus = course.get('syllabus')
        if not isinstance(syllabus, dict) or not course.get('scope'):
            continue
        base = dict(scope=course['scope'], kind='syllabus', key=course['scope'] + '/syllabus',
                    title='课程大纲', source=syllabus.get('source'))
        rows.append(dict(base, text=syllabus.get('text') or '', last_seen=syllabus.get('last_seen'),
                         first_seen=syllabus.get('first_seen')))
        rows.extend(dict(base, text=old['text'], last_seen=old['observed_at'], historical=True)
                    for old in syllabus.get('history') or [])
    return rows

class Workbench:
    def __init__(self,root,recordings,binary):
        self.root=Path(root);self.store=Store(root);self.library=Library(root,recordings,self.store);self.bridge=Bridge(self.store,binary)
        self.token=secrets.token_urlsafe(32);self.lock=threading.RLock();self.process=None;self.job=None;self.closed=False;self.feed_cache=(None,[])
        self.catalog_lock=threading.Lock();self.catalog_thread=None
        self.catalog_snapshot={'rows':[],'error':None,'at':0,'state':'pending'}
        self.briefs=Worker(root,config_path().parent/'translation_config.json')
        self.integrations=integration_settings.Settings(config_path(),self.briefs.config)
        try:
            export_root=self.root/'cloud_export_v2'
            export_stat=export_root.lstat()
            if (stat.S_ISDIR(export_stat.st_mode) and
                    export_stat.st_mode & 0o222 and os.access(export_root,os.W_OK)):
                from sync import heal_cloud_export_hardlinks
                heal_cloud_export_hardlinks(self.root)
        except Exception:
            pass
    def settings_overview(self):
        return settings_snapshot(config_path(), self.briefs.config, self.bridge.binary) | {'read_only': False, 'module_catalog_read_only': True, 'integration_configuration_writable': True, 'preferences': ui_preferences.snapshot(), 'token': self.token, 'integrations':self.integrations.snapshot()}
    def reminders_preview(self):
        preferences = reminder_preferences.snapshot()
        return reminder_local_candidates.inventory(self.root, preferences['values'], now=time.time()) | {
            'preferences': preferences, 'token': self.token}
    def recordings_snapshot(self):
        # macOS directory consent and large-file hashing must not block DDL,
        # health, or notifications. Retain the last catalog if access fails.
        with self.catalog_lock:
            if (self.catalog_thread is None or not self.catalog_thread.is_alive()) and time.time()-self.catalog_snapshot['at']>30:
                self.catalog_snapshot['state']='loading'
                self.catalog_thread=threading.Thread(target=self.scan_recordings,daemon=True)
                self.catalog_thread.start()
            return dict(self.catalog_snapshot)
    def scan_recordings(self):
        try:rows=self.library.catalog();error=None
        except PermissionError:rows=None;error='macOS 尚未允许读取录音目录。请允许 CampusKeep 访问“文稿”；其他学习功能仍可使用。'
        except OSError as e:rows=None;error='录音目录访问失败：'+type(e).__name__
        except Exception as e:rows=None;error='录音索引未完成：'+type(e).__name__
        with self.catalog_lock:
            self.catalog_snapshot.update(error=error,at=time.time(),state='failed' if error else 'ready')
            if rows is not None:self.catalog_snapshot['rows']=rows
    def jobs(self):
        with self.store.db() as c:return [dict(id=r[0],kind=r[1],target=r[2],status=r[3],created=r[4],updated=r[5],result=load_json(r[6])) for r in c.execute('select * from jobs order by created desc limit 30')]
    def job_state(self,jid,status,result=None):
        with self.store.db() as c:c.execute('update jobs set status=?,updated=?,result=? where id=?',(status,time.time(),json.dumps(result or {}),jid))
    def enqueue(self,kind,target):
        with self.store.db() as c:
            old=c.execute("select id from jobs where kind=? and target=? and status in ('queued','running','deferred')",(kind,target)).fetchone()
            if old:return old[0]
            jid=uuid.uuid4().hex;c.execute('insert into jobs values(?,?,?,?,?,?,?)',(jid,kind,target,'queued',time.time(),time.time(),'{}'))
        return jid
    def briefs_digest(self):
        """Track both the index and full translated details before publishing."""
        folder=self.root/'assistant_shared'
        paths=[folder/'STUDY_BRIEFS.md',*sorted((folder/'briefs').glob('*.md'))]
        if not paths[0].exists():return None
        digest=hashlib.sha256()
        for path in paths:
            digest.update(str(path.relative_to(folder)).encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()
    def news(self):
        stamp=load(self.root/'LAST_COMPLETED_RUN.json').get('at')
        # A cached run stamp never proves the canonical bytes remain readable.
        # Re-query only the guarded disposable snapshot; preserve prior rows on failure.
        with history_snapshot(self.root) as connection:rows=feed(self.root,connection=connection)
        self.feed_cache=(stamp,rows)
        seen=set(self.store.setting('seen_news',[]))
        rows=[]
        for item in self.feed_cache[1]:
            events=[dict(event,read=event['id'] in seen) for event in item.get('events',[item])]
            rows.append(dict(item,events=events,event_ids=[e['id'] for e in events],
                             read=all(e['read'] for e in events),
                             read_count=sum(e['read'] for e in events),
                             unread_count=sum(not e['read'] for e in events)))
        return rows
    def _overview_fingerprint(self):
        parts = [canvas_url(), is_runtime_demo_mode(self)]
        for rel in ('assistant_shared/STUDY_INDEX.json', 'history.sqlite3', 'history.sqlite3-wal',
                    'history.sqlite3-journal', 'history.sqlite3-shm',
                    'workbench.sqlite3', 'workbench.sqlite3-wal', 'LAST_COMPLETED_RUN.json', 'SOURCE_GENERATION.json',
                    'RUN_RESULT.json', 'CLOUD_RESULT.json', 'SCHEDULE_STATE.json', 'SYNC_PROGRESS.json',
                    'NOTIFICATION_STATUS.json', 'RETRY_STATE.json', 'OFFLINE_REPLAY.json',
                    'BRIEFS_STATUS.json', 'content_briefs'):
            p = self.root / rel
            try:
                st = p.lstat()
                parts.append((rel, st.st_dev, st.st_ino, st.st_mode, st.st_nlink,
                              st.st_mtime_ns, st.st_ctime_ns, st.st_size))
            except OSError:
                parts.append((rel, 0, 0))
        return tuple(parts)

    def overview(self):
        if is_runtime_demo_mode(self):
            return build_synthetic_demo_view(token=self.token)
        fp = self._overview_fingerprint()
        cached_ov = getattr(self, '_overview_cache', None)
        wall = time.time()
        if (cached_ov is not None and cached_ov[0] == fp
                and time.monotonic() - cached_ov[1] < 60
                and cached_ov[3] <= wall < cached_ov[4]):
            # Projectors mutate nested rows; keep their output out of this cache.
            base = copy.deepcopy(cached_ov[2])
            base['now'] = iso(wall)
            base['jobs'] = self.jobs()
            base['briefs_status'] = self.briefs.status()
            return base
        index,index_status=source_index(self.root/'assistant_shared/STUDY_INDEX.json')
        recordings=self.recordings_snapshot()
        priorities=self.store.setting('content_priorities',{});checks=self.store.setting('content_step_checks',{})
        retries=load(self.root/'content_briefs/retries.json')
        manual=set(load(self.root/'content_briefs/manual_requests.json',[]))
        def item_view(item):
            row=enrich(self.root,item,priorities.get(item['key']),checks.get(item['key']))
            retry=retries.get(row['content_hash'],{})
            attempts=retry.get('attempts',0)
            if attempts:
                row['brief_retry']={'status':'manual_retry_required' if retry.get('exhausted') else 'retry_wait','attempts':attempts,'reason':retry.get('reason'),'retry_after':retry.get('retry_after')}
            elif row['content_hash'] in manual:
                row['brief_retry']={'status':'queued_for_retry','attempts':0}
            elif item.get('kind')=='announcements' and not automatic_target(item) and (not row.get('brief') or row['brief'].get('mode')!='full'):
                row['brief_retry']={'status':'archived','attempts':0}
            else:row['brief_retry']=None
            return row
        items={i['key']:item_view(i) for i in index.get('items',[])}
        tasks=[dict(t,**{k:items[t.get('source_key',t['key'])][k] for k in ('policy','brief','action_steps','content_hash','brief_retry')}) if t.get('source_key',t['key']) in items else t for t in self.store.tasks()]
        source_rows={}
        for i in items.values():
            if isinstance(i.get('source'),str) and i['source']:source_rows.setdefault(i['source'],[]).append(i)
        by_source={source:rows[0] for source,rows in source_rows.items() if len(rows)==1}
        news_status={'status':'AVAILABLE','note':'当前缓存的变化记录；时效请核对来源观察。 / Cached changes; check source observation freshness.'}
        try:
            if index_status['status']=='UNAVAILABLE':raise ValueError('source_index_unavailable')
            source_news=self.news()
        except (sqlite3.Error,OSError,ValueError,KeyError,TypeError):
            source_news=self.feed_cache[1];news_status={'status':'UNAVAILABLE','note':'本地变化记录暂时不可读取，不表示没有变化；个人待办仍可使用。 / Local change records unavailable, not empty; personal tasks remain usable.'}
        news=[dict(n,**{k:by_source[n['source']][k] for k in ('policy','brief','action_steps','content_hash','brief_retry','key')}) if n.get('source') in by_source else enrich(self.root,n,priorities.get(n['key']),checks.get(n['key'])) for n in source_news]
        announcements=[i for i in items.values() if i['kind']=='announcements']
        timeline=[]
        history=[]
        if news_status['status']=='AVAILABLE':
            try:
                with history_snapshot(self.root) as connection:
                    timeline=build_timeline(connection,announcements,news,set(self.store.setting('seen_news',[])))
                    history=exam_history(connection, items)
            except (sqlite3.Error,OSError,ValueError,KeyError,TypeError):
                news_status={'status':'UNAVAILABLE','note':'时间索引暂时不可读取，数量与时间未知；来源和个人数据保留。 / Timeline unavailable; source and personal data retained.'}
        # 同一 Workbench 进程内若 history.sqlite3（含 WAL）未变且在 300 秒窗口内，复用只读 Catalog 快照，避免操作按钮触发重复全盘 lstat
        hist_db = self.root / 'history.sqlite3'
        hist_wal = self.root / 'history.sqlite3-wal'
        try:
            hst = hist_db.stat()
            wst = hist_wal.stat() if hist_wal.is_file() else None
            cat_sig = (hst.st_mtime_ns, hst.st_size, wst.st_mtime_ns if wst else 0, wst.st_size if wst else 0, canvas_url())
        except OSError:
            cat_sig = None
        cached_cat = getattr(self, '_catalog_cache', None)
        if cat_sig is not None and cached_cat and cached_cat[0] == cat_sig and (time.monotonic() - cached_cat[1]) < 300.0:
            files = cached_cat[2]
        else:
            files = Catalog(self.root, canvas_url())
            if cat_sig is not None and files.status == 'READY':
                self._catalog_cache = (cat_sig, time.monotonic(), files)
        for row in tasks:row['local_files']=files.association(row.get('source_key',row['key']),items.get(row.get('source_key',row['key'])))
        for row in items.values():row['local_files']=files.association(row['key'],row)
        for row in news:row['local_files']=files.association(row.get('key'),items.get(row.get('key')))
        for row in timeline:row['local_files']=files.association(row.get('key'),items.get(row.get('key')))
        indexed = index.get('items', [])
        guards = build_submission_guards(i for i in indexed if i['kind'] == 'assignments')
        for task in tasks:
            if task['key'] in guards:
                task['submission_guard'] = guards[task['key']]
        cards = build_exam_authority(indexed + history + syllabus_rows(index.get('courses', [])), settings.timezone())
        # The syllabus text stays in the local index; rules carry the quoted lines the page needs.
        courses = [dict({k: v for k, v in c.items() if k != 'syllabus'}, exam_authority=cards.get(c.get('scope'), []))
                   for c in index.get('courses', [])]
        project_assignment_workflow(self.root,items,tasks,news,timeline,canvas_url(),files)
        health = {k:load(self.root/(k+'.json')) for k in ['RUN_RESULT','LAST_COMPLETED_RUN','SOURCE_GENERATION','CLOUD_RESULT','SCHEDULE_STATE','SYNC_PROGRESS','NOTIFICATION_STATUS','RETRY_STATE']}
        last_sync_at = (
            (health.get('LAST_COMPLETED_RUN') or {}).get('at')
            or (health.get('RUN_RESULT') or {}).get('at')
            or (health.get('RUN_RESULT') or {}).get('completed_at')
            or None
        )
        ledger = None
        if (self.root / 'history.sqlite3').is_file():
            try:
                from material_ledger import build_material_ledger
                ledger = build_material_ledger(self.root)
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                ledger = None
        tonight_priority = build_tonight_priority(tasks, courses, material_ledger=ledger, now=wall, last_sync_at=last_sync_at, tz=settings.timezone())
        result = {'source_index_status':index_status,'local_files':files.view(),'news_status':news_status,'news_timeline':timeline,'tasks':tasks,'news':news,'announcements':announcements,
                'candidates':self.store.candidates(),'decks':index.get('decks',[]),'courses':courses,
                'lectures':recordings['rows'],'lecture_error':recordings['error'],'lecture_state':recordings['state'],'jobs':self.jobs(),'now':iso(time.time()),
                'tonight_priority':tonight_priority,
                'health':health,
                'offline_replay':load(self.root/'OFFLINE_REPLAY.json'),
                'source_health':index.get('source_health',[]),'trust_coverage':coverage(index.get('source_health',[]),completed_source_generation(self.root),stale_hours=STALE_HOURS),'native_available':Path(self.bridge.binary).is_file(),'reminders':self.store.setting('reminders_status',{}),'desktop':self.store.setting('desktop_status',{}),'desktop_native':self.store.setting('desktop_native_status',{}),
                'background_error':self.store.setting('background_error'),'token':self.token,'version':1,
                'runtime':{'pid':os.getpid(),'parent_pid':os.getppid(),'server_sha256':RUNNING_SHA},'briefs_status':self.briefs.status()}
        change = result['next_task_change_at'] = next_task_change(result, wall)
        if index_status.get('status') == 'AVAILABLE' and files.status == 'READY':
            self._overview_cache = (fp, time.monotonic(), result, wall, min(wall + 60, change or float('inf')))
        return copy.deepcopy(result)
    def deck_file(self,key):
        index=load(self.root/'assistant_shared/STUDY_INDEX.json')
        deck=next((x for x in index.get('decks',[]) if x['key']==key),None)
        if not deck:raise ValueError('file_not_found')
        files=Catalog(self.root,canvas_url())
        match=re.fullmatch(r'((?:course|group)_[1-9][0-9]{0,19})/([1-9][0-9]{0,19})',str(key))
        entry=next((e for e in files.entries if match and (e['scope'],e['file_id'])==match.groups() and e['version']==deck.get('version')),None)
        if not entry:raise ValueError('local_file_not_found')
        verified=files.open_verified(entry['key'])
        if str(verified.path)!=deck.get('path') or verified.path.suffix.lower() not in ('.pdf','.ppt','.pptx'):
            verified.stream.close();raise ValueError('local_file_unsafe')
        return verified
    def file_path(self,kind,key):
        if kind=='media':return Path(self.library.get(key)['source'])
        if kind=='deck':
            with self.deck_file(key) as verified:return verified.path
        raise ValueError('invalid_file_kind')
    def action(self,body):
        if is_runtime_demo_mode(self):
            raise ValueError('demo_mode_read_only')
        name=body.get('action');key=body.get('key')
        with self.lock:
            if name in ('priority','step_check'):
                items=load(self.root/'assistant_shared/STUDY_INDEX.json').get('items',[])
                if not any(i['key']==key for i in items) and not any(i['key']==key for i in self.news()):raise ValueError('source_not_found')
                setting='content_priorities' if name=='priority' else 'content_step_checks';values=self.store.setting(setting,{})
                if name=='priority':
                    from study_policy import LABELS,positive_canvas_points
                    value=body.get('value')
                    if value and value not in LABELS:raise ValueError('invalid_priority')
                    source=next((i for i in items if i['key']==key),None)
                    if source and positive_canvas_points(source) and value not in ('','graded',None):
                        raise ValueError('Canvas 显示正分值，必须保留最高优先级；如评分设置有误，请核对课程原文')
                    if value:values[key]=value
                    else:values.pop(key,None)
                    self.store.set_setting('native_dirty',True)
                else:
                    step=body.get('step','')
                    if not isinstance(body.get('checked'),bool) or not re.fullmatch('[0-9a-f]{64}:\\d{1,3}',step):raise ValueError('invalid_step')
                    values.setdefault(key,{})[step]=body['checked']
                self.store.set_setting(setting,values)
                if name=='priority':
                    self.store.export_tasks();self.briefs.export();self.enqueue('publish','briefs')
                return {'ok':True}
            if name=='task':return self.store.save_task(body)
            if name=='task_save_status':return self.store.task_save_status(body.get('operation_id'),key)
            if name=='retry_brief':return self.briefs.retry_failed(key)
            if name=='add_task':key=self.store.add_task(body);self.store.set_setting('native_dirty',True);self.store.export_tasks();return {'key':key}
            if name=='read_news':
                ids=set(self.store.setting('seen_news',[])); selected=set(body.get('ids',[key])); ids=ids-selected if body.get('read') is False else ids|selected; self.store.set_setting('seen_news',sorted(ids));return {'ok':True}
            if name=='note':self.library.get(key);self.store.save_note(key,body['segment'],body['value']);return {'ok':True}
            if name=='lecture_date':
                value=body.get('value');datetime.date.fromisoformat(value);self.library.get(key);self.store.set_setting('lecture_date:'+key,value);self.library.cache.pop(key,None);return {'ok':True}
            if name=='export':
                result=self.library.export(key,cloud=body.get('cloud') is True)
                if result['cloud_queued']:result['job']=self.enqueue('publish','classroom')
                return result
            if name=='transcribe':
                row=self.library.get(key)
                if row['status']=='paused':
                    marker=Path(row['output'])/'暂停.json'
                    # User pressed Continue for this exact recording; archive the marker.
                    if marker.exists():marker.rename(marker.with_name('暂停已解除_'+str(int(time.time()))+'.json'))
                return {'job':self.enqueue('transcribe',key)}
            if name=='pause':
                row=self.library.get(key)
                if row.get('output'):(Path(row['output'])/'暂停.json').write_text(json.dumps({'reason':'user_paused','at':iso(time.time())}),encoding='utf-8')
                with self.store.db() as c:
                    c.execute("""update jobs set status='paused',updated=?,result='{}'
                                 where kind='transcribe' and target=? and status in ('queued','running','deferred')""",(time.time(),key))
                if self.job and self.job['target']==key and self.process:self.process.terminate()
                return {'ok':True}
            if name in ('authorize', 'reminders_plan'):return self.bridge.plan()
            if name=='reminders_inspect':return self.bridge.inspect(authorize_read=body.get('authorize_read') is True)
            if name=='reminders_apply':return self.bridge.apply(body.get('plan_digest'), authorize_write=body.get('authorize_write') is True)
            if name=='native_sync':return self.bridge.plan()
            if name in ('open_local_file','reveal_local_file','copy_local_file'):
                if set(body)!={'action','key'} or not isinstance(key,str):raise ValueError('local_file_invalid_action')
                path=Catalog(self.root,canvas_url()).resolve(key)
                if name=='copy_local_file' or sys.platform not in ('darwin','win32'):return {'ok':True,'path':str(path),'status':'VERIFIED_PATH'}
                try:
                    ok = open_path_native(path, reveal=(name=='reveal_local_file'))
                except (OSError,subprocess.TimeoutExpired):raise ValueError('local_file_open_failed') from None
                if not ok:raise ValueError('local_file_open_failed')
                return {'ok':True,'status':'OPEN_REQUESTED'}
            if name=='open':
                kind=body.get('kind')
                if kind not in ('deck','media','recordings'):raise ValueError('invalid_file_kind')
                path=self.library.recordings if kind=='recordings' else self.file_path(kind,key)
                open_path_native(path, reveal=False);return {'ok':True}
            if name=='semester_archive_preview':
                from semester_archive import preview_archive
                return preview_archive(self, scopes=body.get('scopes'))
            if name=='semester_archive_export':
                from semester_archive import export_archive
                return export_archive(
                    self,
                    scopes=body.get('scopes'),
                    include_files=bool(body.get('include_files', True)),
                    include_notes=bool(body.get('include_notes', True)),
                    create_zip=bool(body.get('create_zip', True)),
                )
            if name=='reveal_archive_export':
                from semester_archive import reveal_archive
                return reveal_archive(self, body.get('archive_id'))
            raise ValueError('unknown_action')
    def tick(self):
        last_native=last_notify=last_briefs_publish=0
        self.briefs.start()
        # Only jobs owned by this queue are resumed after a server restart.
        with self.store.db() as c:
            c.execute("update jobs set status='deferred',updated=?,result=? where status='running'",
                      (time.time(),json.dumps({'reason':'server_restarted'})))
        while not self.closed:
            try:
                self.step()
                if lid_state()!='closed':
                    digest=self.briefs_digest()
                    if digest and time.time()-last_briefs_publish>300 and digest!=self.store.setting('briefs_publish_verified_hash'):
                        self.enqueue('publish','briefs')
                        last_briefs_publish=time.time()
                    if time.time()-last_native>300 or self.store.setting('native_dirty',False):
                        with self.lock:
                            self.bridge.sync();self.store.set_setting('native_dirty',False);self.store.export_tasks()
                        last_native=time.time()
                    if time.time()-last_notify>60:self.deliver();last_notify=time.time()
            except Exception as e:self.store.set_setting('background_error',{'at':time.time(),'reason':type(e).__name__,'status':'unresolved'})
            time.sleep(3)
    def step(self):
        with self.lock:
            if self.process:
                if self.process.poll() is None:
                    if self.job['kind']=='transcribe' and lid_state()=='closed':self.process.terminate();self.job_state(self.job['id'],'deferred',{'reason':'lid_closed'})
                    return
                job=self.job;code=self.process.returncode
                with self.store.db() as c:
                    state=c.execute('select status from jobs where id=?',(job['id'],)).fetchone()[0]
                if state not in ('paused','deferred'):
                    result={'exit_code':code}
                    if job['kind']=='publish' and code==0:
                        from workbench_store import epoch
                        remote=load(self.root/'CLOUD_REFRESH_RESULT.json')
                        if remote.get('status') not in ('verified','disabled','local_mirror_written_remote_unverified') or (epoch(remote.get('at')) or 0)<job['updated']:
                            code=75;result={'exit_code':code,'reason':'publication_not_yet_verified'}
                        elif job['target']=='briefs':
                            # A translation may finish while rclone uploads. In that
                            # case the next tick must publish the newer content too.
                            current=self.briefs_digest()
                            if current and current==job.get('briefs_digest'):
                                self.store.set_setting('briefs_publish_verified_hash',current)
                            else:result['newer_briefs_pending']=True
                    logfile=self.root/'workbench_jobs'/(job['id']+'.log')
                    try:
                        with logfile.open('rb') as log:
                            log.seek(max(0,logfile.stat().st_size-8192));lines=log.read().decode('utf-8',errors='replace').splitlines()
                        for line in reversed(lines):
                            if line.startswith('{'):
                                result.update(load_json(line));break
                    except OSError:pass
                    self.job_state(job['id'],'done' if code==0 else ('paused' if code==77 else ('deferred' if code in (75,76) else 'failed')),result)
                self.process=None;self.job=None;self.library.cache.clear()
            if lid_state()=='closed':return
            with self.store.db() as c:
                c.row_factory=sqlite3.Row
                row=c.execute("""select id,kind,target,updated from jobs
                                 where status='queued' or (status='deferred' and updated<?)
                                 order by created asc limit 1""",(time.time()-60,)).fetchone()
            if row is None:return
            job=dict(row)
            if job['kind']=='authorize':
                # Retained legacy queue jobs cannot install/apply implicitly.
                self.job_state(job['id'],'failed',{'status':'reviewed_plan_required'});return
            if job['kind']=='publish':cmd=[sys.executable,str(Path(__file__).parent/'sync.py'),'--publish-only']
            else:
                cmd=[sys.executable,str(Path(__file__).parent/'classroom_worker.py'),str(self.root),str(self.library.recordings),job['target']]
            log=self.root/'workbench_jobs';log.mkdir(exist_ok=True)
            with (log/(job['id']+'.log')).open('a') as out:self.process=subprocess.Popen(cmd,stdout=out,stderr=out,env=dict(os.environ,PYTHONUNBUFFERED='1'))
            self.job=job
            if job['kind']=='publish' and job['target']=='briefs':self.job['briefs_digest']=self.briefs_digest()
            self.job_state(job['id'],'running',{'pid':self.process.pid})
    def deliver(self):
        folder=self.root/'desktop_outbox';sent=set(self.store.setting('desktop_delivered',[]));last={}
        translation=self.briefs.status();issue=translation.get('status')
        active_translation_id=None
        # Automatic backoff is self-healing and should remain visible in Health,
        # without creating a desktop alert for every model formatting retry.
        if issue in ('provider_required','credential_required','error','needs_review'):
            signature=issue+':'+str(translation.get('provider'))+':'+str(translation.get('reason'))
            active_translation_id='translation-'+hashlib.sha256(signature.encode()).hexdigest()[:20]
            if self.store.setting('briefs_reported_issue')!=signature:
                from study_briefs import atomic
                payload={'id':active_translation_id,'at':time.time(),'title':'中文解读需要处理','body':translation.get('reason') or '部分中文内容尚未生成。原文、同步和已生成译文仍可使用。','route':'health'}
                atomic(folder/(payload['id']+'.json'),payload);self.store.set_setting('briefs_reported_issue',signature)
        # Old unread items remain in the inbox; deliver only recent unsent requests.
        for p in sorted(folder.glob('*.json')):
            payload=load(p)
            if payload.get('id') in sent:continue
            if str(payload.get('id','')).startswith('translation-') and payload['id']!=active_translation_id:
                sent.add(payload['id']);continue
            if time.time()-payload.get('at',0)>86400:sent.add(payload['id']);continue
            result=self.bridge.call('notify',payload);last=result
            if result.get('status')=='accepted':sent.add(payload['id'])
            else:break
        if last:self.store.set_setting('desktop_status',dict(last,at=time.time()))
        native=self.bridge.call('notification_status')
        if native.get('status')=='notification_status':self.store.set_setting('desktop_native_status',dict(native,at=time.time()))
        self.store.set_setting('desktop_delivered',sorted(sent))

def compact_state_view(view):
    """面向现代前端 SPA 的紧凑状态视图：去除与 activities 重复的旧版数组与前端未读内部审计大字段，将 7.5 MB 体积压缩 70%+。"""
    if not isinstance(view, dict):
        return view
    out = dict(view)
    has_activities = isinstance(out.get('activities'), list)
    if has_activities:
        # activities 是现代前端的动态列表；保留其它顶层状态块，避免 compact
        # 响应让旧页面或其它客户端丢失仍在使用的功能数据。
        for drop_key in ('news', 'news_timeline'):
            out.pop(drop_key, None)

    def _slim_work_entry(we, dup_text=None):
        if not isinstance(we, dict):
            return we
        slim = {}
        orig = we.get('original_text')
        if orig and orig != dup_text:
            slim['original_text'] = orig
        sub = we.get('submission')
        if isinstance(sub, dict):
            slim['submission'] = {k: sub[k] for k in ('submission_types', 'group_category_id', 'workflow_state', 'submitted_at', 'attempt', 'excused', 'score', 'grade', 'redo_request') if k in sub}
        return slim

    def _slim_canvas_status(cs):
        if not isinstance(cs, dict):
            return cs
        slim = {k: v for k, v in cs.items() if k != 'raw'}
        raw = cs.get('raw')
        if isinstance(raw, dict):
            slim_raw = {k: raw[k] for k in ('workflow_state', 'submitted_at', 'attempt', 'excused', 'score', 'grade', 'redo_request') if raw.get(k) is not None}
            if slim_raw:
                slim['raw'] = slim_raw
        return slim

    drop_item_fields = ('source_confirmation', 'submission_confirmation', 'action_steps', 'policy', 'enrollments', 'brief_retry')

    if isinstance(out.get('tasks'), list):
        slim_tasks = []
        for t in out['tasks']:
            if not isinstance(t, dict):
                slim_tasks.append(t)
                continue
            nt = {k: v for k, v in t.items() if k not in drop_item_fields}
            if 'work_entry' in nt:
                nt['work_entry'] = _slim_work_entry(nt['work_entry'], dup_text=nt.get('text'))
            if 'canvas_status' in nt:
                nt['canvas_status'] = _slim_canvas_status(nt['canvas_status'])
            slim_tasks.append(nt)
        out['tasks'] = slim_tasks

    if has_activities:
        slim_acts = []
        for a in out['activities']:
            if not isinstance(a, dict):
                slim_acts.append(a)
                continue
            na = {k: v for k, v in a.items() if k not in drop_item_fields}
            if 'work_entry' in na:
                na['work_entry'] = _slim_work_entry(na['work_entry'], dup_text=na.get('text'))
            if 'canvas_status' in na:
                na['canvas_status'] = _slim_canvas_status(na['canvas_status'])
            slim_acts.append(na)
        out['activities'] = slim_acts

    if isinstance(out.get('announcements'), list):
        out['announcements'] = [
            {k: v for k, v in a.items() if k not in drop_item_fields}
            if isinstance(a, dict) else a
            for a in out['announcements']
        ]

    lf = out.get('local_files')
    if isinstance(lf, dict) and isinstance(lf.get('entries'), list):
        slim_entries = []
        drop_file_keys = ('note', 'version', 'last_seen', 'source_updated_at', 'state')
        for e in lf['entries']:
            if not isinstance(e, dict):
                slim_entries.append(e)
                continue
            ne = {k: v for k, v in e.items() if k not in drop_file_keys and v is not None and v != '' and v != []}
            if ne.get('filename') == ne.get('name'):
                ne.pop('filename', None)
            slim_entries.append(ne)
        out['local_files'] = dict(lf, entries=slim_entries)

    return out


def load_json(s):
    try:return json.loads(s)
    except (ValueError,TypeError):return {}
class Handler(http.server.BaseHTTPRequestHandler):
    server_version='CampusKeep/1'
    def setup(self):
        self.request.settimeout(3)
        super().setup()
    def log_message(self,*args):pass
    def valid_host(self):return self.headers.get('Host') in ('127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port))
    def reply(self,status,value,mime='application/json; charset=utf-8'):
        payload=json.dumps(value,ensure_ascii=False).encode() if not isinstance(value,bytes) else value
        use_gzip = len(payload) > 4096 and 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()
        if use_gzip:
            import gzip
            payload = gzip.compress(payload, compresslevel=1)
        try:
            self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(payload)))
            if use_gzip:
                self.send_header('Content-Encoding', 'gzip')
                self.send_header('Vary', 'Accept-Encoding')
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers();self.wfile.write(payload)
        except (BrokenPipeError,ConnectionResetError):pass  # Window closed/reloaded.
    def reply_state(self, entry):
        """Send cached state bytes, using precompressed bytes when negotiated."""
        json_bytes, gzip_bytes, etag = entry
        use_gzip = gzip_bytes is not None and 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()
        payload = gzip_bytes if use_gzip else json_bytes
        validators = {item.strip() for item in self.headers.get('If-None-Match', '').split(',')}
        if etag in validators or '*' in validators:
            self.send_response(304)
            self.send_header('ETag', etag)
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('Vary', 'Accept-Encoding')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('ETag', etag)
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('Vary', 'Accept-Encoding')
            if use_gzip:
                self.send_header('Content-Encoding', 'gzip')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
    def do_GET(self):
        if not self.valid_host():return self.reply(403,{'error':'invalid_host'})
        q=urllib.parse.urlsplit(self.path);args=urllib.parse.parse_qs(q.query);wb=self.server.wb
        if OFFLINE_RC and q.path.startswith('/api/') and q.path not in ('/api/ping','/api/identity','/api/state','/api/live-status','/api/preferences','/api/settings','/api/calendar.ics','/api/material-ledger','/api/course-cheatsheet.md','/api/course-cheatsheet.html'):
            return self.reply(403,{'error':'rc_offline_operation_disabled'})
        try:
            if q.path=='/api/calendar.ics':
                from calendar_export import export_ics_bytes, VALID_MODES
                mode=(args.get('mode') or ['both'])[0]
                if mode not in VALID_MODES:return self.reply(400,{'error':'invalid_calendar_mode'})
                filename={'both':'campuskeep-schedule.ics','official':'campuskeep-official.ics','personal':'campuskeep-personal.ics'}[mode]
                payload=export_ics_bytes(wb.overview(),mode=mode)
                self.send_response(200);self.send_header('Content-Type','text/calendar; charset=utf-8')
                self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
                self.send_header('Content-Length',str(len(payload)));self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers();self.wfile.write(payload);return
            if q.path=='/api/ping':return self.reply(200,{'ok':True})
            if q.path=='/api/identity':return self.reply(200,service_identity(wb.root,self.server.no_background))
            if q.path=='/api/reminders-preview':return self.reply(200,wb.reminders_preview())
            if q.path=='/api/reminders-plan':return self.reply(200,wb.bridge.plan())
            if q.path=='/api/integration-settings':return self.reply(200,wb.integrations.snapshot())
            if q.path=='/api/preferences':return self.reply(200,ui_preferences.snapshot())
            if q.path=='/api/settings':return self.reply(200,wb.settings_overview())
            if q.path=='/api/material-ledger':
                course=(args.get('course') or [None])[0]
                if course is not None and not re.fullmatch(r'course_[1-9][0-9]{0,19}', course):
                    return self.reply(400,{'error':'invalid_course_scope'})
                if is_runtime_demo_mode(wb):
                    demo_ledger = build_synthetic_demo_ledger()
                    if course is not None:
                        scoped_courses = {course: demo_ledger['courses'].get(course, {'silently_replaced': [], 'local_hash_drift': [], 'missing_local_copy': []})}
                        scoped_summary = {k: len(scoped_courses[course][k]) for k in ('silently_replaced', 'local_hash_drift', 'missing_local_copy')}
                        return self.reply(200, {'status': 'ok', 'note': demo_ledger['note'], 'summary': scoped_summary, 'courses': scoped_courses})
                    return self.reply(200, demo_ledger)
                from material_ledger import build_material_ledger
                return self.reply(200, build_material_ledger(wb.root, course_scope=course))
            if q.path=='/api/course-cheatsheet.md':
                course=(args.get('course') or [''])[0]
                if not re.fullmatch(r'course_[1-9][0-9]{0,19}', course):
                    return self.reply(400,{'error':'invalid_course_scope'})
                from cheatsheet_export import export_course_cheatsheet_markdown
                if is_runtime_demo_mode(wb):
                    overview, ledger = build_synthetic_demo_cheatsheet_source()
                else:
                    from material_ledger import build_material_ledger
                    overview=wb.overview()
                    ledger=build_material_ledger(wb.root, course_scope=course)
                markdown=export_course_cheatsheet_markdown(overview, ledger, course)
                if markdown is None:
                    return self.reply(404,{'error':'course_not_found'})
                target=next((c for c in overview.get('courses',[]) if isinstance(c,dict) and c.get('scope')==course),{})
                raw_code=str(target.get('course_code') or target.get('code') or target.get('course') or course)
                safe_code=re.sub(r'[^A-Za-z0-9_-]+','-',raw_code).strip('-_')[:48] or course
                payload=markdown.encode('utf-8')
                self.send_response(200);self.send_header('Content-Type','text/markdown; charset=utf-8')
                self.send_header('Content-Disposition',f'attachment; filename="{safe_code}-cheatsheet.md"')
                self.send_header('Content-Length',str(len(payload)));self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers();self.wfile.write(payload);return
            if q.path=='/api/course-cheatsheet.html':
                course=(args.get('course') or [''])[0]
                if not re.fullmatch(r'course_[1-9][0-9]{0,19}', course):
                    return self.reply(400,{'error':'invalid_course_scope'})
                from cheatsheet_export import export_course_cheatsheet_html
                if is_runtime_demo_mode(wb):
                    overview, ledger = build_synthetic_demo_cheatsheet_source()
                else:
                    from material_ledger import build_material_ledger
                    overview=wb.overview()
                    ledger=build_material_ledger(wb.root, course_scope=course)
                nonce=secrets.token_urlsafe(16)
                page_html=export_course_cheatsheet_html(overview, ledger, course, nonce=nonce)
                if page_html is None:
                    return self.reply(404,{'error':'course_not_found'})
                target=next((c for c in overview.get('courses',[]) if isinstance(c,dict) and c.get('scope')==course),{})
                raw_code=str(target.get('course_code') or target.get('code') or target.get('course') or course)
                safe_code=re.sub(r'[^A-Za-z0-9_-]+','-',raw_code).strip('-_')[:48] or course
                payload=page_html.encode('utf-8')
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Disposition',f'inline; filename="{safe_code}-cheatsheet.html"')
                self.send_header('Content-Length',str(len(payload)));self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; img-src data:; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers();self.wfile.write(payload);return
            if q.path.startswith('/docs/'):
                page=documentation_page(q.path[len('/docs/'):],Path(__file__).parent)
                return self.reply(404,{'error':'not_found'}) if page is None else self.reply(200,page,'text/html; charset=utf-8')
            if q.path=='/api/live-status':
                live_fn = getattr(wb, 'live_status', None)
                return self.reply(200, live_fn() if callable(live_fn) else {'ok': True, 'now': iso(time.time())})
            if q.path=='/api/state':
                cache_lock = getattr(self.server, '_state_response_lock', None)
                if cache_lock is None:
                    cache_lock = threading.Lock()
                    self.server._state_response_lock = cache_lock
                fingerprint_fn = (getattr(wb, '_state_response_fingerprint', None)
                                  or getattr(wb, '_overview_fingerprint', None))
                view = 'compact' if (args.get('view') or [''])[0] == 'compact' else 'full'
                for attempt in range(3):
                    with cache_lock:
                        epoch_before = getattr(self.server, '_state_epoch', 0)
                    fp_before = fingerprint_fn() if callable(fingerprint_fn) else None
                    with cache_lock:
                        cache = getattr(self.server, '_state_response_cache', None)
                        if cache is None:
                            cache = OrderedDict()
                            self.server._state_response_cache = cache
                        stale_epoch = getattr(self.server, '_state_epoch', 0) != epoch_before
                        cache_key = (epoch_before, fp_before, view)
                        cached = cache.get(cache_key) if fp_before and not stale_epoch else None
                        # Memory state and time-dependent projections can change
                        # without touching any of the fingerprinted source files.
                        wall = time.time()
                        entry = (cached[1] if cached is not None and time.monotonic() - cached[0] < 1
                                 and cached[2] <= wall < cached[3] else None)
                        if entry is not None:
                            cache.move_to_end(cache_key)
                            self.server._state_response_cache_hits = getattr(self.server, '_state_response_cache_hits', 0) + 1
                    if stale_epoch and attempt < 2:
                        continue
                    if entry is not None:
                        return self.reply_state(entry)

                    view_data = wb.overview()
                    if view == 'compact':
                        view_data = compact_state_view(view_data)
                    json_bytes = json.dumps(view_data, ensure_ascii=False).encode('utf-8')
                    gzip_bytes = None
                    if len(json_bytes) > 4096:
                        import gzip
                        gzip_bytes = gzip.compress(json_bytes, compresslevel=1)
                    etag = '"' + hashlib.sha256(json_bytes).hexdigest()[:16] + '"'
                    entry = (json_bytes, gzip_bytes, etag)
                    fp_after = fingerprint_fn() if callable(fingerprint_fn) else None
                    with cache_lock:
                        epoch_after = getattr(self.server, '_state_epoch', 0)
                        if (fp_before and fp_before == fp_after and epoch_before == epoch_after):
                            expires = min(wall + 1, view_data.get('next_task_change_at') or float('inf'))
                            cache[cache_key] = (time.monotonic(), entry, wall, expires)
                            cache.move_to_end(cache_key)
                            while len(cache) > 4:
                                cache.popitem(last=False)
                        stale_before_reply = getattr(self.server, '_state_epoch', 0) != epoch_before
                    if stale_before_reply and attempt < 2:
                        continue
                    return self.reply_state(entry)
            if q.path=='/api/lecture':return self.reply(200,wb.library.analyze(args['id'][0]))
            if q.path=='/media':
                if OFFLINE_RC:return self.reply(403,{'error':'rc_offline_operation_disabled'})
                return self.stream(wb.file_path('media',args['key'][0]))
            if q.path=='/file':
                with wb.deck_file(args['key'][0]) as verified:return self.stream(verified.path,attachment=True,verified=verified)
            allowed={'/':'index.html','/app.js':'app.js','/command-palette.js':'command-palette.js','/app.css':'app.css','/favicon.svg':'favicon.svg','/favicon.png':'favicon.png'}
            fixed_mimes={
                'index.html':'text/html; charset=utf-8',
                'app.js':'application/javascript; charset=utf-8',
                'command-palette.js':'application/javascript; charset=utf-8',
                'app.css':'text/css; charset=utf-8',
                'favicon.svg':'image/svg+xml',
                'favicon.png':'image/png',
            }
            if q.path in allowed:
                name=allowed[q.path]
                path=_web_root()/name
                mime=fixed_mimes.get(name) or ((mimetypes.guess_type(path)[0] or 'application/octet-stream') + '; charset=utf-8')
                if q.path=='/':
                    # A long-lived WKWebView can retain old JS across app updates.
                    # Version the asset URLs from the installed bytes, rather than
                    # relying on a manual hard reload or a release-specific string.
                    page=path.read_text(encoding='utf-8')
                    cfg = getattr(getattr(wb, 'desktop_sync', None), 'config', {}) or {}
                    modern_offline = bool(cfg.get('rc4') or cfg.get('rc52') or cfg.get('demo_semester'))
                    if OFFLINE_RC and modern_offline:
                        pass
                    elif OFFLINE_RC and getattr(wb, 'desktop_sync', None) and wb.desktop_sync.configured:
                        page=page.replace('<main id="main-content">','<main id="main-content"><p class="rc2-mode-note">CampusKeep 候选版 · 资料保存在这台 Mac。点击同步并确认后获取 Canvas 更新；逐门显示采集进度与未完成情况。</p>')
                    elif OFFLINE_RC:
                        page=page.replace('<main id="main-content">','<main id="main-content"><p role="status">CampusKeep RC · 离线历史缓存 / Offline saved data · 网络同步、AI、凭据及提醒事项操作禁用。Effective DDL: DEFERRED。</p>')
                    rev_cache = getattr(self.server, '_asset_rev_cache', None)
                    if rev_cache is None:
                        rev_cache = {}
                        self.server._asset_rev_cache = rev_cache
                    for asset in ('app.js','command-palette.js','app.css'):
                        asset_path = path.parent/asset
                        if asset_path.is_file():
                            st = asset_path.stat()
                            sig = (st.st_mtime_ns, st.st_size)
                            cached = rev_cache.get(asset)
                            if cached and cached[0] == sig:
                                revision = cached[1]
                            else:
                                revision = hashlib.sha256(asset_path.read_bytes()).hexdigest()[:12]
                                rev_cache[asset] = (sig, revision)
                            page=page.replace('/'+asset+'"','/'+asset+'?v='+revision+'"')
                    return self.reply(200,page.encode(),mime)
                return self.reply(200,path.read_bytes(),mime)
            return self.reply(404,{'error':'not_found'})
        except sqlite3.Error:return self.reply(400,{'error':'local_source_unavailable'})
        except (OSError,ValueError,KeyError) as e:return self.reply(400,{'error':str(e) if isinstance(e,ValueError) else type(e).__name__})
        except Exception as e:
            print(f'[CampusKeep GET_error] path={q.path} type={type(e).__name__}', file=sys.stderr, flush=True)
            return self.reply(500,{'error':'internal_service_error'})
    def do_POST(self):
        if OFFLINE_RC and self.path not in ('/api/action','/api/preferences','/api/demo-mode'):
            return self.reply(403,{'error':'rc_offline_operation_disabled'})
        if not self.valid_host():return self.reply(403,{'error':'invalid_host'})
        origin=self.headers.get('Origin');expected='http://'+self.headers['Host']
        if origin!=expected or not secrets.compare_digest(self.headers.get('X-Canvas-Study-Token',''),self.server.wb.token):return self.reply(403,{'error':'request_not_from_workbench'})
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length<2 or length>2097152:raise ValueError('request_size')
            if self.path in ('/api/integration-settings','/api/integration-credential'):
                if self.headers.get('Content-Type','').split(';')[0].strip().lower()!='application/json':
                    raise ValueError('integration_content_type')
                if self.headers.get('Transfer-Encoding') or length>16384:raise ValueError('integration_request_size')
                try:payload=json.loads(self.rfile.read(length))
                except (ValueError,UnicodeError):raise ValueError('integration_invalid') from None
                try:
                    operation=self.server.wb.integrations.credential if self.path=='/api/integration-credential' else self.server.wb.integrations.save
                    result = operation(payload)
                    self.invalidate_state_cache()
                    return self.reply(200,result)
                except (OSError,ValueError,KeyError,TypeError) as error:
                    allowed={'integration_busy','integration_invalid','integration_unavailable','integration_consent_required','integration_conflict','integration_other_active_provider_requires_manual_review','integration_legacy_secret_requires_manual_migration','integration_managed_provider_conflict','credential_invalid','credential_configuration_unavailable','credential_save_failed'}
                    label=str(error) if isinstance(error,ValueError) and str(error) in allowed else 'integration_unavailable'
                    return self.reply(409 if label=='integration_conflict' else 400,{'error':label})
            if self.path=='/api/demo-mode':
                if length>4096:raise ValueError('demo_mode_invalid')
                try:payload=json.loads(self.rfile.read(length))
                except (ValueError,UnicodeError):raise ValueError('demo_mode_invalid') from None
                if not isinstance(payload, dict) or type(payload.get('enabled')) is not bool:
                    raise ValueError('demo_mode_invalid')
                enabled=set_runtime_demo_mode(self.server.wb, payload['enabled'])
                self.invalidate_state_cache()
                return self.reply(200,{'ok':True,'demo_mode':enabled,'persistent':False})
            if self.path in ('/api/preferences','/api/reminders-policy'):
                if length>4096:raise ValueError('preferences_invalid')
                try:payload=json.loads(self.rfile.read(length))
                except (ValueError,UnicodeError):raise ValueError('preferences_invalid') from None
                result = (reminder_preferences if self.path=='/api/reminders-policy' else ui_preferences).save(payload)
                self.invalidate_state_cache()
                return self.reply(200,result)
            if self.path!='/api/action':return self.reply(404,{'error':'not_found'})
            raw_body=self.rfile.read(length)
            body=json.loads(raw_body)
            if not isinstance(body, dict):
                raise ValueError('invalid_action_body')
            if isinstance(body,dict) and body.get('action')=='timetable_import_ics':
                ics_val=body.get('ics_text','')
                if not isinstance(ics_val,str) or len(ics_val.encode('utf-8'))>1048576:
                    raise ValueError('request_size')
            elif length>100000:
                raise ValueError('request_size')
            if isinstance(body, dict) and body.get('action') == 'check_submission_candidate':
                name, size = body.get('filename'), body.get('size_bytes')
                if not isinstance(name, str) or not name or type(size) is not int or size < 0:
                    raise ValueError('invalid_file_metadata')
                index, _ = source_index(self.server.wb.root/'assistant_shared/STUDY_INDEX.json')
                task = next((i for i in index.get('items', []) if i['kind'] == 'assignments' and i['key'] == body.get('key')), None)
                if task is None:
                    raise ValueError('source_not_found')
                return self.reply(200, check_submission_candidate(task, name, size))
            try:
                result = self.server.wb.action(body)
            finally:
                self.invalidate_state_cache()
            return self.reply(200,result)
        except sqlite3.Error:return self.reply(400,{'error':'local_source_unavailable'})
        except (OSError,ValueError,KeyError) as e:return self.reply(400,{'error':str(e) if isinstance(e,ValueError) else type(e).__name__})
        except Exception as e:
            print(f'[CampusKeep POST_error] path={self.path} type={type(e).__name__}', file=sys.stderr, flush=True)
            return self.reply(500,{'error':'internal_service_error'})
    def invalidate_state_cache(self):
        self.server.wb._overview_cache = None
        lock = getattr(self.server, '_state_response_lock', None)
        if lock is None:
            lock = threading.Lock()
            self.server._state_response_lock = lock
        with lock:
            self.server._state_epoch = getattr(self.server, '_state_epoch', 0) + 1
            cache = getattr(self.server, '_state_response_cache', None)
            if cache is not None:
                cache.clear()
    def stream(self,path,attachment=False,verified=None):
        if verified and not verified.unchanged():raise ValueError('local_file_changed')
        size=os.fstat(verified.stream.fileno()).st_size if verified else path.stat().st_size;start=0;end=size-1;status=200
        range_value=self.headers.get('Range')
        if range_value:
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',range_value)
            if not match or not any(match.groups()):return self.reply(416,{'error':'invalid_range'})
            a,b=match.groups()
            if a:start=int(a);end=min(int(b) if b else end,end)
            else:start=max(0,size-int(b))
            if start>end:return self.reply(416,{'error':'invalid_range'})
            status=206
        self.send_response(status);self.send_header('Content-Type',mimetypes.guess_type(path)[0] or 'application/octet-stream')
        if attachment:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+urllib.parse.quote(path.name))
        self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.end_headers()
        try:
            with contextlib.nullcontext(verified.stream) if verified else path.open('rb') as f:
                f.seek(start);left=end-start+1
                while left:
                    data=f.read(min(262144,left))
                    if not data:break
                    self.wfile.write(data);left-=len(data)
        except (BrokenPipeError,ConnectionResetError):pass

def path_identity(path):
    return hashlib.sha256(str(Path(path).expanduser().resolve()).encode()).hexdigest()

def service_identity(root,no_background):
    # Never expose paths, configuration, request tokens or domain data here.
    return {'application':'CampusKeep','version':settings.VERSION,'protocol':1,'server_sha256':RUNNING_SHA,
            'code_resources_sha256':RUNNING_RESOURCES_SHA,'python_sha256':RUNNING_PYTHON_SHA,
            'root_identity':path_identity(root),'config_identity':path_identity(config_path()),
            'no_background':bool(no_background)}

def _is_campuskeep_writer_process(pid):
    """确认目标 PID 仍属于 CampusKeep workbench_server，防止 PID 复用误杀无关进程。"""
    try:
        proc = subprocess.run(
            ['ps', '-o', 'command=', '-p', str(pid)],
            capture_output=True, text=True, timeout=2, check=False,
        )
        cmd = (proc.stdout or '').strip()
        return proc.returncode == 0 and 'workbench_server' in cmd
    except (OSError, subprocess.SubprocessError):
        return False


def _reclaim_orphan_writer(root_path, lock_fd=None):
    """若上次桌面宿主异常退出留下孤儿后台进程占锁，安全回收同用户孤儿进程以便恢复启动。"""
    if sys.platform == 'win32':
        return False
    old_pid = 0
    old_ppid = 0
    if lock_fd is not None:
        try:
            raw_lock = os.pread(lock_fd, 128, 0).decode('utf-8', 'ignore').strip()
            parts = raw_lock.split(':')
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                old_pid, old_ppid = int(parts[0]), int(parts[1])
        except OSError:
            pass
    if old_pid <= 1:
        rt_path = Path(root_path).parent / 'logs' / 'runtime.json'
        if not rt_path.is_file():
            return False
        try:
            rt = json.loads(rt_path.read_text(encoding='utf-8'))
            if rt.get('root_identity') != path_identity(root_path):
                return False
            old_pid = int(rt.get('pid') or 0)
            old_ppid = int(rt.get('parent_pid') or 0)
        except Exception:
            return False
    if old_pid <= 1 or old_pid == os.getpid():
        return False
    # 仅当记录了真实宿主父进程 (>1) 且该父进程已消失时才视作孤儿；
    # ppid <= 1（例如 launchd 托管的正常 LaunchAgent 常驻服务）绝不允许抢杀。
    if old_ppid <= 1:
        return False
    try:
        os.kill(old_ppid, 0)
        return False
    except ProcessLookupError:
        pass
    except PermissionError:
        return False
    if not _is_campuskeep_writer_process(old_pid):
        return False
    # 确认旧进程仍存活且确属当前用户 CampusKeep 服务后发送 SIGTERM 释放锁
    try:
        os.kill(old_pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    for _ in range(30):
        time.sleep(0.1)
        try:
            os.kill(old_pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
    return False


def _start_parent_watchdog(server, initial_ppid):
    """桌面宿主退出或崩溃后（macOS 下 ppid 变为 1），自动优雅关闭后台服务释放锁。"""
    if sys.platform == 'win32' or initial_ppid <= 1:
        return
    def _watch():
        while True:
            time.sleep(1.0)
            if os.getppid() != initial_ppid:
                try:
                    server.shutdown()
                except Exception:
                    pass
                # 给主线程优雅清理与退出窗口，避免向正在执行 finally 的主线程补发 SIGTERM
                time.sleep(2.0)
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                except OSError:
                    pass
                return
    threading.Thread(target=_watch, daemon=True, name='campuskeep-parent-watchdog').start()


@contextlib.contextmanager
def writer_lease(root):
    # Refuse aliasing at every directory component and at the lock file.
    root=Path(root).expanduser().absolute()
    if sys.platform=='win32':
        safe_root=verify_safe_tree_windows(root)
        safe_root.mkdir(parents=True,exist_ok=True)
        lock_path=safe_root/'.workbench-writer.lock'
        if lock_path.exists():
            verify_safe_tree_windows(lock_path)
        with lock_path.open('a+b') as handle:
            if not handle.tell():
                handle.write(b'\x00');handle.flush()
            try:lock_file(handle,exclusive=True,nonblocking=True)
            except (BlockingIOError,OSError):raise RuntimeError('workbench_writer_already_running') from None
            try:yield
            finally:unlock_file(handle)
        return
    directory=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
    handle=None
    try:
        for part in root.parts[1:]:
            try:child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            except FileNotFoundError:
                try:os.mkdir(part,0o700,dir_fd=directory)
                except FileExistsError:pass
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            os.close(directory);directory=child
        info=os.fstat(directory)
        if info.st_uid!=os.getuid() or info.st_mode&0o022:raise ValueError('unsafe_workbench_root')
        handle=os.open('.workbench-writer.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
        info=os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid() or info.st_mode&0o077:
            raise ValueError('unsafe_workbench_writer_lock')
        try:lock_file(handle,exclusive=True,nonblocking=True)
        except BlockingIOError:
            if _reclaim_orphan_writer(root, lock_fd=handle):
                try:lock_file(handle,exclusive=True,nonblocking=True)
                except BlockingIOError:raise RuntimeError('workbench_writer_already_running') from None
            else:
                raise RuntimeError('workbench_writer_already_running') from None
        try:
            os.ftruncate(handle, 0)
            os.lseek(handle, 0, os.SEEK_SET)
            os.write(handle, f"{os.getpid()}:{os.getppid()}\n".encode('ascii'))
        except OSError:
            pass
        yield
    finally:
        if handle is not None:os.close(handle)
        os.close(directory)

class QuietThreadingHTTPServer(http.server.ThreadingHTTPServer):
    """客户端（如 WKWebView/URLSession）正常断开连接时静默忽略 TCP reset/broken pipe，不向 service.log 刷无意义 Traceback。"""
    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
            return
        super().handle_error(request, client_address)


def main():
    config=load_config()
    p=argparse.ArgumentParser();p.add_argument('--root',default=str(data_root()));p.add_argument('--recordings',default=str(Path(config['recordings_root']).expanduser()));p.add_argument('--binary',default=str(default_native_binary()));p.add_argument('--port',type=int,default=PORT);p.add_argument('--no-background',action='store_true');p.add_argument('--offline-rc',action='store_true');p.add_argument('--listen-fd',type=int);a=p.parse_args()
    channel=config.get('app_channel')
    dynamic=channel in ('beta','stable') and a.listen_fd==0 and 0<a.port<65536
    if a.offline_rc and ((not dynamic and a.port not in (18591, 18592, 18593, 18594, 18595, 18596, 18597, 18598, 18599, 18601, 18602, 18603, 18604)) or not a.no_background):raise ValueError('rc_launch_contract')
    # Bind before initializing any writable store; fail without touching data if occupied.
    if a.listen_fd is not None:
        if not dynamic or not a.offline_rc:raise ValueError('inherited_listener_requires_channel')
        inherited=socket.fromfd(a.listen_fd,socket.AF_INET,socket.SOCK_STREAM)
        if inherited.getsockname()!=('127.0.0.1',a.port) or inherited.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)!=socket.SOCK_STREAM:
            inherited.close();raise ValueError('inherited_listener_identity_mismatch')
        # SO_ACCEPTCONN is not queryable on every supported macOS/Python pair.
        # listen is idempotent for the already reserved native listener.
        inherited.listen(16)
        server=QuietThreadingHTTPServer(('127.0.0.1',a.port),Handler,bind_and_activate=False)
        server.socket.close();server.socket=inherited
        server.server_address=inherited.getsockname();server.server_name='127.0.0.1';server.server_port=a.port
        os.close(a.listen_fd)
    else:
        if channel:raise ValueError('channel_requires_inherited_listener')
        server=QuietThreadingHTTPServer(('127.0.0.1',a.port),Handler)
    try:
        with writer_lease(a.root):
            if channel:
                from data_lifecycle import migrate_schema
                migrate_schema(Path(a.root).parent)
            wb=Workbench(a.root,a.recordings,str(RC_PRIVATE/'disabled-native') if OFFLINE_RC else a.binary);server.wb=wb;server.no_background=a.no_background
            if OFFLINE_RC:
                from rc_runtime import configure
                configure(wb)
            if channel:
                from sync import atomic, packed
                atomic(Path(a.root).parent/'logs/runtime.json', packed({'pid':os.getpid(),'parent_pid':os.getppid(),'port':a.port,
                    'root_identity':path_identity(a.root),'resources':RUNNING_RESOURCES_SHA}))
            if not a.no_background:threading.Thread(target=wb.tick,daemon=True).start()
            if OFFLINE_RC and channel:
                threading.Thread(target=wb.daily_driver.run,daemon=True,name='campuskeep-app-automation').start()
                _start_parent_watchdog(server, os.getppid())
            def stop(_signal,_frame):
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                raise KeyboardInterrupt
            signal.signal(signal.SIGTERM,stop)
            try:server.serve_forever()
            except KeyboardInterrupt:pass
            finally:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                wb.closed=True
                wb.briefs.closed=True
                if wb.process and wb.process.poll() is None:
                    wb.process.terminate()
                    try:wb.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:wb.process.kill();wb.process.wait(timeout=2)
                    if wb.job:wb.job_state(wb.job['id'],'deferred',{'reason':'server_restarted'})
    finally:server.server_close()
if __name__=='__main__':main()
