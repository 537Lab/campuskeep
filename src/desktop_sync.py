"""Bounded desktop sync, using the existing Canvas client, Store and versions.

RC5 scheduling is opt-in and owned by DailyDriver; this client never writes Canvas.
"""
from contextlib import closing
import datetime as dt
import json
from pathlib import Path
import sqlite3
import threading
import uuid
from urllib.parse import urlsplit

import offline_replay as replay
from sync import Failure, Store, atomic, packed, clean
from rc2_multicourse import FAMILIES

def endpoint(course, family):
    suffix = ("assignments?per_page=50&include[]=submission&override_assignment_dates=true"
              if family == "assignments" else "discussion_topics?only_announcements=true&per_page=50")
    return f"/api/v1/courses/{course}/{suffix}"


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


class DesktopSync:
    def __init__(self, wb):
        self.wb = wb
        self.path = wb.root / 'DESKTOP_SYNC.json'
        self.thread = None
        self.guard = threading.Lock()
        self.config = json.loads((wb.root.parent / 'config.json').read_text(encoding="utf-8"))
        self.configured = self.config.get('rc2_desktop') is True
        # Interrupted operations are never resumed on launch.
        state = self.state()
        if state.get('status') == 'running':
            self.save(dict(state, status='interrupted', finished_at=now(),
                           message='上次同步中断，已保存的课程和个人进度仍然保留。'))

    def state(self):
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = {'status': 'idle'}
        catalog = self.catalog()
        return dict(value, available=self.configured, automatic_sync=False, live_requires_consent=True,
                    origin=self.config.get('canvas_url'), max_gets=140, max_pages=10,
                    account_bound=bool(self.wb.store.setting('desktop_principal')),
                    course_scope=self.selected(), course_catalog=catalog,
                    discovery=self.wb.store.setting('desktop_discovery', {}))

    def selected(self):
        return self.wb.store.setting('desktop_selected_courses', self.config.get('desktop_course_scope', []))

    def catalog(self):
        saved = self.wb.store.setting('desktop_discovery', {}).get('courses', [])
        rows = {c['id']: dict(c) for c in saved}
        # Existing installations keep their explicit scope; never seed new users.
        from workbench_store import source_index
        data, _ = source_index(self.wb.root/'assistant_shared/STUDY_INDEX.json')
        for c in data.get('courses', []):
            if self.config.get('hide_synthetic_courses',False) and c.get('test_data'): continue
            cid = str(c.get('scope', '')).removeprefix('course_')
            if cid.isdigit() and int(cid) not in rows:
                rows[int(cid)] = {'id': int(cid), 'code': c.get('course') or cid,
                                  'name': c.get('course_name') or c.get('course') or cid,
                                  'term': c.get('term'), 'workflow_state': c.get('course_state')}
        scope = self.selected()
        for cid in scope:
            rows.setdefault(cid, {'id':cid, 'code':str(cid), 'name':str(cid)})
        selected = set(scope)
        return [dict(c, selected=c['id'] in selected) for c in rows.values()]

    def label(self, cid):
        return next((c['code'] for c in self.catalog() if c['id']==cid), str(cid))

    def check_principal(self, principal):
        if type(principal) is not int or principal <= 0: raise ValueError('invalid_profile')
        prior = self.wb.store.setting('desktop_principal')
        if prior is None:
            # Adopt the identity already bound to old snapshots, not a new login.
            path = self.wb.root/'history.sqlite3'
            if path.exists():
                with closing(sqlite3.connect(path)) as db:
                    if db.execute("select 1 from sqlite_master where name='rc2_source_evidence'").fetchone():
                        ids = {json.loads(row[0]).get('authenticated_profile_id') for row in db.execute('select body from rc2_source_evidence')}
                        ids.discard(None)
                        if ids and ids != {principal}: raise ValueError('account_changed')
        elif prior != {'id':principal, 'origin':self.config['canvas_url']}:
            raise ValueError('account_changed')

    def select_courses(self, body):
        courses = body.get('courses')
        if (not isinstance(courses,list) or any(type(c) is not int for c in courses)
                or len(set(courses))!=len(courses) or not set(courses)<={c['id'] for c in self.catalog()}):
            raise ValueError('sync_scope_invalid')
        with self.guard, self.wb.lock:
            if self.state().get('status')=='running': raise ValueError('sync_already_running')
            self.wb.store.set_setting('desktop_selected_courses', courses)
        return {'ok':True}

    def discover(self, body):
        if not self.configured or body.get('consent') is not True: raise ValueError('sync_consent_required')
        with self.guard:
            if self.state().get('status')=='running' or self.thread and self.thread.is_alive(): raise ValueError('sync_already_running')
            self.save(dict(self.state(),status='running',operation='discover',message='正在查找 Canvas 课程…'))
            self.thread=threading.Thread(target=self.run_discovery,daemon=True);self.thread.start()
        return {'ok':True}

    def run_discovery(self, client=None):
        state = self.state()
        try:
            client = client or self.read_client(budget=140,max_pages=50)
            principal=client.get('/api/v1/users/self/profile')['data'].get('id')
            self.check_principal(principal)
            rows=client.list('/api/v1/courses?per_page=20')
            if client.get('/api/v1/users/self/profile')['data'].get('id')!=principal: raise ValueError('account_changed')
            catalog=[];seen=set()
            for c in rows:
                if type(c) is not dict or type(c.get('id')) is not int or c['id']<=0: raise ValueError('invalid_course')
                if c['id'] in seen: continue
                seen.add(c['id'])
                catalog.append({'id':c['id'],'code':c.get('course_code') or c.get('name') or str(c['id']),
                                'name':c.get('name') or c.get('course_code') or str(c['id']),
                                'term':c.get('term'),'workflow_state':c.get('workflow_state')})
            with self.wb.lock:
                self.wb.store.set_setting('desktop_principal',{'id':principal,'origin':self.config['canvas_url']})
                self.wb.store.set_setting('desktop_discovery',{'courses':catalog,'complete':True,'observed_at':now()})
            state.update(status='success',operation='discover',message=f'找到 {len(catalog)} 门课程，请选择要使用的课程。',finished_at=now())
        except Exception as error:
            state.update(status='failed',operation='discover',message=self.failure(error),finished_at=now())
        finally:
            if client is not None:
                state['requests']=client.used
                client.close()
            self.save(state)

    def save(self, value):
        atomic(self.path, packed(value))

    def read_client(self, **limits):
        from c1_live import DesktopReadClient
        from channel_credentials import read_service
        return DesktopReadClient(self.config['canvas_url'],
            credential_service=read_service(self.wb,self.config), **limits)

    def start(self, body):
        if not self.configured:
            raise ValueError('desktop_sync_unavailable')
        mode = body.get('mode')
        if mode not in ('mock', 'live'):
            raise ValueError('sync_mode_invalid')
        courses = body.get('courses', [])
        if mode == 'live':
            # Manual calls require per-run consent. DailyDriver may call only
            # under the explicit, course-bound RC5 automatic-check authorization.
            if body.get('consent') is not True or not isinstance(courses, list) or not courses:
                raise ValueError('sync_consent_required')
            if any(type(c) is not int or c <= 0 for c in courses) or len(set(courses)) != len(courses):
                raise ValueError('sync_scope_invalid')
            if not set(courses) <= set(self.state()['course_scope']):
                raise ValueError('sync_scope_invalid')
        with self.guard:
            if self.thread and self.thread.is_alive():
                raise ValueError('sync_already_running')
            state = {**self.state(), 'automatic_stop': None, 'retryable': False, 'failure_code': None, 'status': 'running', 'operation': 'sync', 'mode': mode, 'started_at': now(),
                     'last_success_at': self.state().get('last_success_at'),
                     'selected_courses': list(courses), 'requests': 0,
                     'pagination_complete': False,
                     'message': '正在读取示例课程…' if mode == 'mock' else f'正在更新 {len(courses)} 门课程…'}
            self.save(state)
            self.thread = threading.Thread(target=self.run, args=(mode, courses), daemon=True)
            self.thread.start()
        return {'ok': True, 'status': 'running'}

    def apply_batches(self, batches, run_id, mode, observations=None, complete=False, provenance=None, rebuild_portal=True):
        store = None
        try:
            if observations is not None:
                required = {(b['course']['id'], f) for b in batches for f in ('known_courses', *FAMILIES)}
                if not required <= observations.keys():
                    raise ValueError('source_observation_required')
            # Gather and validate everything before touching the saved data.
            entries = []
            change_counts = {}
            for batch in batches:
                batch['course'] = dict(batch['course'])
                if batch['course'].get('enrollments') is None:
                    batch['course']['enrollments'] = []
                cid = batch['course']['id']
                scope = 'course_' + str(cid)
                observed = now()
                for family, payload in [('known_courses', batch['course']),
                                        *[(f, batch[f]) for f in FAMILIES]]:
                    entry = {'scope': 'account' if family == 'known_courses' else scope,
                             'family': family, 'observed_at': (observations or {}).get((cid, family), observed),
                             'complete': complete if family in FAMILIES else False}
                    # Keep cached records even when the current sample omits them.
                    replay._validate_payload(entry, payload)
                    if family in FAMILIES:
                        for row in payload:
                            if row.get('html_url'):
                                parsed = urlsplit(row['html_url'])
                                origin = 'https://canvas.example.invalid' if mode == 'mock' else self.config['canvas_url']
                                if parsed.scheme != 'https' or parsed.netloc != urlsplit(origin).netloc:
                                    raise ValueError('source_origin_mismatch')
                    entries.append((entry, payload))
            with self.wb.lock:
                store = Store(self.wb.root)
                stored_tables={r[0] for r in store.db.execute("select name from sqlite_master where type='table'")}
                for batch in batches:
                    cid=batch['course']['id'];scope='course_'+str(cid);count=0;baseline=False
                    for family in FAMILIES:
                        prior={str(oid):json.loads(body) for oid,body in store.db.execute('select id,body from objects where scope=? and kind=?',(scope,family))}
                        known=store.db.execute('select 1 from observation_coverage where scope=? and kind=? and complete=1 limit 1',(scope,family)).fetchone()
                        if not known and 'rc2_source_evidence' in stored_tables:
                            known=store.db.execute('select 1 from observation_times o join rc2_source_evidence e on e.run=o.run and e.scope=o.scope where o.scope=? and o.kind=? limit 1',(scope,family)).fetchone()
                        if not known: baseline=True;continue
                        fields=('name','description','due_at','unlock_at','lock_at','locked_for_user','availability_status','submission_types','allowed_extensions') if family=='assignments' else ('title','message')
                        for row in batch[family]:
                            row=clean(row)
                            before=prior.get(str(row['id']))
                            submission_changed=False
                            if before is not None and family=='assignments':
                                a,b=before.get('submission'),row.get('submission')
                                facts=('workflow_state','submitted_at','score','grade','late','missing','excused','attempt','submission_type')
                                submission_changed=isinstance(a,dict) and isinstance(b,dict) and any(f in a and f in b and a[f]!=b[f] for f in facts)
                            if before is None or submission_changed or any(f in before and f in row and before[f]!=row[f] for f in fields): count+=1
                    change_counts[cid]={'change_count':count,'change_summary':f'发现 {count} 项变化' if count else '历史基线已导入' if baseline else '没有新变化'}
                replay._version_tables(store.db)
                store.db.execute('BEGIN IMMEDIATE')
                try:
                    for entry, payload in entries:
                        key, head, identity = replay._version(entry, payload, run_id)
                        # 当线上权威 live 同步观测时间严格晚于历史 replay head，但旧库曾被
                        # 早期 CLI/外部导入写过导致 state_hash 漂移时，平滑重置该条过期 head，
                        # 避免所有课程被历史哈希永久锁死在 0/N。
                        if mode == 'live' and complete:
                            prev_head = store.db.execute(
                                'SELECT observed_at, state_hash FROM offline_replay_heads WHERE scope=? AND family=? AND unit=?',
                                key,
                            ).fetchone()
                            if (prev_head is not None
                                    and replay._instant(head[0]) is not None
                                    and replay._instant(prev_head[0]) is not None
                                    and replay._instant(head[0]) > replay._instant(prev_head[0])
                                    and replay._state_hash(store.db, key) != prev_head[1]):
                                store.db.execute(
                                    'DELETE FROM offline_replay_heads WHERE scope=? AND family=? AND unit=?',
                                    key,
                                )
                        if replay._apply_version(store, entry, payload, key, head, identity) == 'superseded':
                            raise ValueError('source_observation_superseded')
                    for batch in batches:
                        groups = batch.get('assignment_groups')
                        if isinstance(groups, list):
                            cid = batch['course']['id']
                            store.ingest(f'course_{cid}', 'assignment_groups', groups, run_id,
                                         observed_at=observations[cid, 'assignment_groups'], commit=False)
                        if isinstance(batch.get('syllabus'), dict):
                            cid = batch['course']['id']
                            # 与命令行同步共用 kind='course'，一份大纲只有一个来源。
                            store.ingest(f'course_{cid}', 'course', batch['syllabus'], run_id,
                                         observed_at=observations[cid, 'syllabus'], commit=False)
                    if provenance is not None:
                        store.db.execute('CREATE TABLE IF NOT EXISTS rc2_source_evidence(run TEXT,scope TEXT,body TEXT,PRIMARY KEY(run,scope))')
                        for batch in batches:
                            scope = 'course_' + str(batch['course']['id'])
                            store.db.execute('INSERT INTO rc2_source_evidence VALUES(?,?,?)', (run_id, scope, packed(provenance)))
                    store.db.commit()
                except BaseException:
                    store.db.rollback()
                    raise
                if rebuild_portal:
                    from study_portal import build
                    build(self.wb.root)
                self.wb.feed_cache = (None, [])
            return change_counts
        finally:
            if store is not None:
                store.db.close()

    @staticmethod
    def failure(error):
        return {
            'canvas_auth_failed': 'Canvas Access Token 无效或已失效，请核对是否粘贴完整或在 Canvas 重新生成新 Token。',
            'canvas_permission_failed': 'Canvas 拒绝访问（可能权限不足，或学校禁用了个人 API Token）；请确认权限，或先点「示例学期」离线体验。',
            'credential_unavailable': 'Canvas 连接暂不可读取，请在连接设置中允许访问；缓存仍可使用。',
            'credential_authorization_required': '请在连接设置中允许访问 Canvas 连接，再继续同步或获取文件。',
            'credential_access_denied': '钥匙串访问未获允许；可在连接设置中重新授权，缓存仍可使用。',
            'dpapi_decrypt_failed': 'Windows 本机凭据无法解密（可能更换了系统用户或凭据文件损坏），请在连接设置中重新粘贴并保存 Canvas Access Token。',
            'credential_access_cancelled': '已取消钥匙串授权，本次未连接；缓存仍可使用。',
            'credential_missing': '未找到已保存的 Canvas 连接，请在连接设置中选择已有连接或保存新凭据。',
            'credential_authorization_pending': '请先完成当前 macOS 钥匙串授权；不会重复弹窗。',
            'pagination_limit': '资料较多，已到本次页数上限，尚未完整更新。',
            'read_scope_exhausted': '已到本次读取次数或时间上限，尚未完整更新。',
            'sync_expired': '本次连接时间已用完，尚未完整更新。',
            'canvas_rate_limited': 'Canvas 要求稍后再访问，本次已停止。',
            'course_not_in_discovery': '本次课程列表中未找到这门课，请在 Canvas 确认访问权限。',
            'account_changed': '此工作区属于另一个 Canvas 账户，请恢复原连接；本次未保存，原有课程与个人计划保留。',
            'canvas_timeout': '连接学校 Canvas 超时，请检查网络或代理设置后重试。',
            'canvas_network_failed': '网络连接未完成，这门课暂未更新。',
        }.get(str(error), '暂时无法读取课程资料，请检查网络或 Canvas 访问情况。')

    def project(self, view):
        """Hide development samples without deleting saved source/personal data."""
        managed = self.wb.store.setting('desktop_selected_courses') is not None
        selected = {'course_'+str(cid) for cid in self.selected()}
        hidden = {c.get('scope') for c in view.get('courses', []) if self.config.get('hide_synthetic_courses',False) and c.get('test_data')}
        if not managed and not self.config.get('hide_synthetic_courses',False): return view
        def visible(row):
            key = str(row.get('source_key') or row.get('key') or '').removeprefix('notice/')
            scope = row.get('scope') or row.get('course_scope') or ('course_' + str(row['course_id']) if row.get('course_id') else key.split('/')[0])
            return (not self.config.get('hide_synthetic_courses',False) or not row.get('test_data') and scope not in hidden) and (not managed or not scope.startswith('course_') or scope in selected)
        for name in ('courses', 'tasks', 'news', 'announcements', 'news_timeline', 'decks', 'candidates', 'source_health'):
            view[name] = [r for r in view.get(name, []) if visible(r)]
        if isinstance(view.get('local_files'), dict):
            view['local_files'] = dict(view['local_files'])
            for name in ('entries', 'folders'):
                view['local_files'][name] = [r for r in view['local_files'].get(name, []) if visible(r)]
        existing = {c['scope'] for c in view['courses']}
        results = self.state().get('course_results', {})
        for cid in self.state()['course_scope']:
            scope = 'course_' + str(cid)
            if scope not in existing:
                view['courses'].append({'scope': scope, 'course': self.label(cid),
                                        'course_name': self.label(cid), 'test_data': False, 'not_synced': True})
        catalog={c['id']:c for c in self.catalog()}
        for c in view['courses']:
            meta=catalog.get(int(c['scope'][7:])) if c.get('scope','').startswith('course_') and c['scope'][7:].isdigit() else None
            if meta:
                c.update(course=meta['code'],course_name=meta['name'],term=meta.get('term'))
            c['sync_result'] = results.get(str(c.get('scope', '')[7:]))
        # An old offline demonstration receipt is not the current live status.
        view['offline_replay'] = {}
        return view

    def run(self, mode, courses, client=None):
        state = self.state()
        state['mode'] = mode
        run_id = 'desktop-' + uuid.uuid4().hex
        results = dict(state.get('course_results', {}))
        for cid in courses:
            results[str(cid)] = {**results.get(str(cid), {}), 'code': self.label(cid), 'status': 'waiting',
                                 'retryable': False, 'failure_code': None}
        state.update(course_results=results, pagination_complete=False, requests=0, retryable=False, failure_code=None)
        def publish(message):
            state.update(message=message, requests=client.used if client else 0)
            self.save(state)
        def retryable(error):
            return str(error) in ('canvas_network_failed', 'canvas_timeout') or (
                str(error) == 'canvas_read_failed' and not getattr(client, 'terminal', True)
                and 500 <= getattr(client, 'last_http_status', 0) < 600)
        try:
            if mode == 'mock':
                batches = json.loads((Path(__file__).parent / 'desktop_demo.json').read_text(encoding="utf-8"))['courses']
                self.apply_batches(batches, run_id, mode)
                state.update(status='success', finished_at=now(), courses=len(batches),
                             message='示例同步完成；真实课程缓存保持原样。')
                return
            client = client or self.read_client(budget=140, max_pages=10)
            profile = client.get('/api/v1/users/self/profile')['data']
            self.check_principal(profile.get('id'))
            if type(profile) is not dict or type(profile.get('id')) is not int:
                raise ValueError('invalid_profile')
            client.progress = lambda page, count: publish(f'正在核对课程列表 · 第 {page} 页 · 已读取 {count} 门')
            discovery = client.list('/api/v1/courses?per_page=20')
            discovered_at = dict(client.row_observations)
            selected = {c['id']: c for c in discovery if type(c) is dict and c.get('id') in courses}
            batches, observations = [], {}
            for position, cid in enumerate(courses, 1):
                result = results[str(cid)]
                result.update(status='reading', pages={})
                try:
                    if cid not in selected:
                        raise ValueError('course_not_in_discovery')
                    batch = {'course': dict(selected[cid], test_data=False)}
                    observations[(cid, 'known_courses')] = discovered_at[cid]
                    for family in FAMILIES:
                        label = '作业' if family == 'assignments' else '公告'
                        publish(f'{result["code"]} · 正在读取{label}（{position}/{len(courses)} 门）')
                        def progress(page, count):
                            result['pages'][family] = {'pages': page, 'items': count, 'complete': False}
                            publish(f'{result["code"]} · {label}第 {page} 页 · 已读取 {count} 项（{position}/{len(courses)} 门）')
                        client.progress = progress
                        batch[family] = client.list(endpoint(cid, family))
                        observations[(cid, family)] = client.last_pages[-1]['observed_at']
                        result['pages'][family]['complete'] = True
                    client.progress = None
                    # A failed read is not evidence that the course has no grading groups.
                    try:
                        groups = client.list(f'/api/v1/courses/{cid}/assignment_groups?per_page=50')
                        if any(not isinstance(g, dict) or type(g.get('id')) is not int or g['id'] <= 0
                               or g.get('course_id', cid) != cid for g in groups):
                            raise ValueError('grading_group_invalid')
                        batch['assignment_groups'] = groups
                        observations[cid, 'assignment_groups'] = client.last_pages[-1]['observed_at']
                    except ValueError as error:
                        if client.terminal:
                            raise
                        result.update(grading_warning='评分分组读取失败，已有权重可能已过期，请稍后重试。',
                                      retryable=retryable(error))
                    result['status'] = 'collected'
                    batches.append(batch)
                except Exception as error:
                    transient = retryable(error)
                    result.update(status='failed', retryable=transient, failure_code=str(error) if transient else None,
                                  message=self.failure(error) + ' 上次数据和个人进度已保留。')
                    publish(result['code'] + ' · ' + result['message'])
                    recoverable = ('canvas_permission_failed', 'canvas_read_failed', 'canvas_network_failed', 'canvas_timeout',
                                   'pagination_limit', 'course_not_in_discovery', 'list_required')
                    if getattr(client, 'terminal', True) or str(error) not in recoverable:
                        raise
            client.progress = None
            # 日历和课程共用前后两次账户确认，日历读取不完整时保留旧日程。
            calendar_warning = None
            calendar_retryable = False
            if batches:
                try:
                    requested = ['course_' + str(b['course']['id']) for b in batches]
                    ctx_qs = '&'.join('context_codes[]=' + scope for scope in requested)
                    calendar_events = client.list(f'/api/v1/calendar_events?type=event&all_events=1&{ctx_qs}&per_page=100')
                    # A foreign row is not evidence that the requested calendar is empty.
                    for ev in calendar_events:
                        if (not isinstance(ev, dict) or ev.get('context_code') not in requested
                                or type(ev.get('id')) is not int or ev['id'] <= 0
                                or not isinstance(ev.get('title'), str) or not ev['title'].strip()):
                            raise ValueError('calendar_event_invalid')
                        start = replay._instant(ev.get('start_at'))
                        end = replay._instant(ev.get('end_at'))
                        if (('start_at' in ev and start is None) or (ev.get('end_at') is not None and end is None)
                                or (start and end and end < start)):
                            raise ValueError('calendar_event_invalid')
                    calendar_observed_at = client.last_pages[-1]['observed_at']
                except ValueError as error:
                    if client.terminal:
                        raise
                    calendar_warning = 'Canvas 日历读取失败，已有日程可能已过期，请稍后重试。'
                    calendar_retryable = retryable(error)
            # 大纲只补充考规来源：排在作业、公告与日历之后，读取失败时保留上次大纲，不影响本次同步。
            for batch in batches:
                budget = getattr(client, 'budget', None)
                if type(budget) is int and client.used > budget - 2:
                    break  # 留一次请求给末尾的账户确认
                cid = batch['course']['id']
                try:
                    detail = client.get(f'/api/v1/courses/{cid}?include[]=syllabus_body')
                except ValueError:
                    if client.terminal:
                        raise
                    continue
                row = detail['data']
                if type(row) is dict and row.get('id') == cid and isinstance(row.get('syllabus_body'), (str, type(None))) and 'syllabus_body' in row:
                    batch['syllabus'] = {'id': cid, 'syllabus_body': row['syllabus_body']}
                    observations[cid, 'syllabus'] = detail['wire']['observed_at']
            publish('正在确认账户并保存已完整读取的课程…')
            post = client.get('/api/v1/users/self/profile')['data']
            if type(post) is not dict or post.get('id') != profile['id']:
                raise ValueError('account_changed')
            self.wb.store.set_setting('desktop_principal', {'id':profile['id'],'origin':self.config['canvas_url']})
            for batch in batches:
                cid = batch['course']['id']
                result = results[str(cid)]
                try:
                    provenance = {'authenticated_profile_id': profile['id'], 'requests': client.receipts,
                                  'confirmed_courses': [cid],
                                  'assignment_contract': {'version':'rc52', 'submission_included':True,
                                    'override_assignment_dates':True, 'principal_stable':True,
                                    'principal_id':profile['id']}}
                    change_info = self.apply_batches([batch], run_id, mode, observations=observations,
                                       complete=True, provenance=provenance, rebuild_portal=False)
                    result.update(change_info.get(cid,{}))
                    if 'assignment_groups' in batch:
                        result.update(grading_warning=None, grading_observed_at=observations[cid, 'assignment_groups'])
                    result.update(status='success', last_success_at=now(),
                                  assignments=len(batch['assignments']), announcements=len(batch['announcements']),
                                  message='作业与公告已完整更新。')
                except Exception as save_err:
                    err_code = str(save_err) if isinstance(save_err, ValueError) else type(save_err).__name__
                    result.update(status='failed', retryable=False, failure_code=err_code[:80],
                                  message='这门课程暂时未能保存，上次数据和个人进度已保留。')
                publish(result['code'] + ' · ' + result['message'])
            # Only committed courses may replace events or establish their absence.
            saved = [cid for cid in courses if results[str(cid)]['status'] == 'success']
            success = [results[str(cid)] for cid in saved]
            if batches and not calendar_warning:
                contexts = {'course_' + str(cid) for cid in saved}
                try:
                    with self.wb.lock:
                        cal_store = Store(self.wb.root)
                        try:
                            cal_store.ingest('account', 'calendar_events', calendar_events, run_id, complete=True,
                                             observed_at=calendar_observed_at, complete_contexts=contexts)
                        finally:
                            cal_store.db.close()
                except Failure:
                    calendar_warning = 'Canvas 日历数据不完整，已保留上次日程，请稍后重试。'
                    state['failure_code'] = 'calendar_read_failed'
                except (sqlite3.Error, OSError):
                    calendar_warning = 'Canvas 日历保存失败，已有日程可能已过期，请稍后重试。'
                    calendar_retryable = True
                    state['failure_code'] = 'calendar_save_failed'
            elif success:
                state['failure_code'] = 'calendar_read_failed'
            for result in success:
                result['calendar_warning'] = calendar_warning
            grading_warning = next((r['grading_warning'] for r in success if r['grading_warning']), None)
            if grading_warning and not state['failure_code']:
                state['failure_code'] = 'grading_read_failed'
            # 全部课程落盘后仅重建一次 Portal 索引，避免 6 门课循环重复全盘扫描
            if success:
                publish('正在刷新本地课程索引…')
                from study_portal import build
                with self.wb.lock:
                    build(self.wb.root)
                    self.wb.feed_cache = (None, [])
            finished = now()
            pages_complete = len(success) == len(courses) and not grading_warning and state['failure_code'] != 'calendar_read_failed'
            complete = pages_complete and not calendar_warning
            state.update(status='success' if complete else 'partial' if success else 'failed',
                         finished_at=finished, courses=len(success),
                         assignments=sum(r['assignments'] for r in success),
                         announcements=sum(r['announcements'] for r in success),
                         pagination_complete=pages_complete,
                         message=f'{len(success)}/{len(courses)} 门课程已更新。' +
                         (' 未完成的课程保留上次资料，请查看各课程说明。' if len(success) != len(courses) else ' 作业与公告已保存。') +
                         (calendar_warning if success and calendar_warning else '') + (grading_warning or ''))
            state['retryable'] = (bool(success) and calendar_retryable) or any(
                results[str(cid)]['retryable'] for cid in courses)
            if complete:
                state.update(last_success_at=finished, last_live_success_at=finished)
        except Exception as error:
            state['retryable'] = retryable(error)
            state['failure_code'] = str(error) if state['retryable'] else None
            if not state['retryable'] and (getattr(client,'terminal',False) or str(error) in ('canvas_auth_failed','credential_unavailable','canvas_rate_limited','account_changed')):
                state['automatic_stop']='连接需要确认，请检查凭据或 Canvas 状态后重新启用自动同步。'
            message = self.failure(error)
            for cid in courses:
                result = results[str(cid)]
                if result['status'] not in ('success', 'failed'):
                    result.update(status='failed', message=message + ' 本次未保存，已有资料保留。')
            state.update(status='failed', finished_at=now(), pagination_complete=False,
                         message=message + ' 已保留上次数据和个人进度。' + ('已开启自动检查时将稍后重试。' if state['retryable'] else '本次不会自动重试。'))
        finally:
            for cid in courses:
                result = results[str(cid)]
                if result['status'] == 'failed':
                    result.update(calendar_warning='课程未更新，日历可能已过期。',
                                  grading_warning='课程未更新，评分权重可能已过期。')
            state['requests'] = client.used if client else 0
            if client is not None and hasattr(client, 'close'):
                client.close()
            self.save(state)
