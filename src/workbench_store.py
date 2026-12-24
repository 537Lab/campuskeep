"""Local task state independent of immutable Canvas snapshots. No model calls."""
import contextlib, copy, datetime as dt, hashlib, json, sqlite3, time, uuid, math
from pathlib import Path
from settings import timezone, canvas_url
from assignment_provenance import at_read as assignment_provenance_at_read
from deadline_authority import at_read as deadline_authority_at_read,native_date_permitted
from study_policy import classify,positive_canvas_points
from source_runtime import read_object,completed_generation,confirmation_at_read
TZ=timezone()
OFFSETS=[4320,1440,180]
def canonical_json(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def epoch(value):
    try:
        if isinstance(value,bool):return None
        if isinstance(value,(int,float)):
            if not math.isfinite(value):return None
            dt.datetime.fromtimestamp(value,dt.timezone.utc)
            dt.datetime.fromtimestamp(value,TZ)
            return value
        parsed=dt.datetime.fromisoformat(value.replace('Z','+00:00')) if value else None
        return epoch(parsed.timestamp()) if parsed and parsed.tzinfo is not None else None
    except (ValueError,TypeError,AttributeError,OverflowError,OSError):return None
def iso(value):
    value=epoch(value)
    return dt.datetime.fromtimestamp(value,TZ).isoformat() if value is not None else None
def load(path,default=None):
    try:return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError,ValueError):return {} if default is None else default
_SOURCE_INDEX_CACHE = {}

def source_index(path):
    """Typed local-index projection; readable records never prove completeness."""
    p = Path(path)
    sig = None
    try:
        st = p.lstat()
        sig = (str(p.absolute()), st.st_dev, st.st_ino, st.st_mode, st.st_nlink,
               st.st_mtime_ns, st.st_ctime_ns, st.st_size, p.parent.is_symlink())
        cached = _SOURCE_INDEX_CACHE.get(sig)
        if cached is not None:
            return copy.deepcopy(cached)
    except OSError:
        sig = None
    data=read_object(path);invalid=not isinstance(data.get('items'),list)
    result=dict(data)
    for name in ('items','courses','decks','source_health'):
        value=data.get(name,[])
        if not isinstance(value,list):invalid=True;value=[]
        rows=[]
        for row in value:
            valid=isinstance(row,dict)
            if valid and name=='items':
                valid=all(isinstance(row.get(k),str) for k in ('key','kind','title')) and bool(row['key'])
                for k in ('text','course'):
                    if k in row and not isinstance(row[k],str):valid=False
                for k in ('assessment','policy'):
                    if k in row and row[k] is not None and not isinstance(row[k],dict):valid=False
                if 'enrollments' in row and (not isinstance(row['enrollments'],list) or any(not isinstance(e,dict) for e in row['enrollments'])):valid=False
            if valid and name=='courses':
                valid=all(k not in row or row[k] is None or isinstance(row[k],str) for k in ('scope','course','course_name'))
            if valid and name=='decks':
                valid=all(isinstance(row.get(k),str) for k in ('key','name','version'))
            if valid and name=='source_health':
                valid=all(isinstance(row.get(k),str) for k in ('scope','endpoint','status'))
            if not valid:invalid=True;continue
            rows.append(row)
        result[name]=rows
    status = {'status':'UNAVAILABLE' if invalid else 'AVAILABLE','scope':'LOCAL_INDEX_RECORDS_ONLY','note':'来源索引未能完整读取；Canvas 任务与公告数量未知，个人待办仍可使用。 / Source index unavailable; Canvas task/announcement counts unknown. Personal tasks remain usable.' if invalid else '已读取本地索引记录；不证明全部课程、任务或公告已收录。 / Local index records readable; no global completeness claim.'}
    if sig is not None and not invalid:
        if len(_SOURCE_INDEX_CACHE) > 8:
            _SOURCE_INDEX_CACHE.clear()
        _SOURCE_INDEX_CACHE[sig] = copy.deepcopy((result, status))
    return result, status
def short_course(code):
    import re
    found=re.search(r'[A-Z]{2,5}\d{4,6}',code or '')
    return found[0] if found else code

class Store:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'workbench.sqlite3'
        with self.db() as c:
            from data_lifecycle import guard_database
            guard_database(c, 'workbench')
            c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS task_state(key TEXT PRIMARY KEY,body TEXT NOT NULL,updated REAL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS notes(lecture TEXT,segment TEXT,body TEXT,updated REAL,PRIMARY KEY(lecture,segment));
            CREATE TABLE IF NOT EXISTS events(at REAL,kind TEXT,key TEXT,body TEXT);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT,target TEXT,status TEXT,created REAL,updated REAL,result TEXT);
            ''')
    @contextlib.contextmanager
    def db(self):
        conn=sqlite3.connect(self.path,timeout=20)
        try:
            with conn:
                yield conn
        finally:
            conn.close()
    def setting(self,key,default=None):
        with self.db() as c:r=c.execute('select body from settings where key=?',(key,)).fetchone()
        return json.loads(r[0]) if r else default
    def set_setting(self,key,value):
        with self.db() as c:c.execute('insert or replace into settings values(?,?)',(key,json.dumps(value,ensure_ascii=False)))
    def task_states(self,keys=None):
        sql='select key,body from task_state'
        if keys is not None:
            if not keys:return {}
            sql+=' where key in ('+','.join('?'*len(keys))+')'
        with self.db() as c:return {k:json.loads(v) for k,v in c.execute(sql,keys or ())}
    def save_state(self,key,state,event='edit'):
        at=time.time()
        with self.db() as c:
            previous=c.execute('select body from task_state where key=?',(key,)).fetchone()
            if previous and json.loads(previous[0])==state:return
            c.execute('insert or replace into task_state values(?,?,?)',(key,json.dumps(state,ensure_ascii=False),at))
            c.execute('insert into events values(?,?,?,?)',(at,event,key,json.dumps(state,ensure_ascii=False)))
    @staticmethod
    def personal_revision(state):
        """Bind the entire local state, including an absent row, without exposing it."""
        return hashlib.sha256(canonical_json(state).encode('utf-8')).hexdigest()
    @staticmethod
    def validate_task_operation(operation_id,key):
        if (not isinstance(operation_id,str) or len(operation_id)!=32
                or any(c not in '0123456789abcdef' for c in operation_id)):
            raise ValueError('invalid_task_operation')
        if not isinstance(key,str) or not key:
            raise ValueError('invalid_task_edit')
    def task_save_status(self,operation_id,key):
        """Read an exact operation receipt; absence never means the write failed."""
        self.validate_task_operation(operation_id,key)
        receipt=self.setting('rc5_task_save:'+operation_id)
        if receipt is None or receipt.get('summary',{}).get('key')!=key:
            return {'ok':True,'status':'unknown','operation_id':operation_id,'key':key}
        # Operation records contain only a fingerprint and this note-free summary.
        summary=receipt['summary']
        return {name:summary[name] for name in ('ok','status','operation_id','key','undo_id','personal_revision')}
    def save_task(self,body):
        """Commit a personal edit, Undo and a durable deduplication receipt together.

        Old callers without an operation ID or baseline keep their original API;
        new callers use both to recover a lost reply without repeating the edit.
        Receipts are never automatically evicted. Derived exports are not authority.
        """
        summary,after=self._commit_task(body)
        if after is None:return summary  # Replayed receipt.
        # SQLite has committed. A failed Markdown export cannot undo that fact or
        # invite a second write. The receipt remains available after process exit.
        try:self.export_tasks()
        except (OSError,ValueError,sqlite3.Error):
            return dict(summary,warning='task_export_pending')
        return summary
    def _commit_task(self,body,*,record_undo=True):
        key,patch=body.get('key'),body.get('patch')
        operation_id=body['operation_id'] if 'operation_id' in body else uuid.uuid4().hex
        self.validate_task_operation(operation_id,key)
        if not isinstance(patch,dict):raise ValueError('invalid_task_edit')
        expected=body.get('expected_revision')
        if 'expected_revision' in body and (not isinstance(expected,str) or len(expected)!=64
                or any(c not in '0123456789abcdef' for c in expected)):
            raise ValueError('invalid_task_revision')
        try:
            fingerprint=hashlib.sha256(canonical_json({'key':key,'patch':patch,
                'expected_revision':expected}).encode('utf-8')).hexdigest()
        except (TypeError,ValueError):
            raise ValueError('invalid_task_edit') from None
        receipt_key='rc5_task_save:'+operation_id
        with self.db() as db:
            # This also coordinates separate Workbench instances/processes; the
            # per-Workbench Python lock alone cannot fence another connection.
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('select body from settings where key=?',(receipt_key,)).fetchone()
            if existing:
                receipt=json.loads(existing[0])
                if receipt.get('fingerprint')!=fingerprint:
                    raise ValueError('task_operation_conflict')
                return dict(receipt['summary']),None
            current=next((t for t in self.tasks() if t['key']==key),None)
            if current is None:raise ValueError('task_not_found')
            row=db.execute('select body from task_state where key=?',(key,)).fetchone()
            before=json.loads(row[0]) if row else None
            if expected is not None and expected!=self.personal_revision(before):
                raise ValueError('task_revision_conflict')
            at=time.time()
            after=self.edited_task_state(current,before or {},patch,at)
            undo={'id':uuid.uuid4().hex,'before':{key:before},'after':{key:after},
                  'label':'个人计划已保存','at':at}
            summary={'ok':True,'status':'committed','operation_id':operation_id,
                     'key':key,'undo_id':undo['id'],'personal_revision':self.personal_revision(after)}
            db.execute('insert or replace into task_state values(?,?,?)',(key,canonical_json(after),at))
            db.execute('insert into events values(?,?,?,?)',(at,'edit',key,canonical_json(after)))
            if record_undo:
                db.execute('insert or replace into settings values(?,?)',('rc5_undo',canonical_json(undo)))
            db.execute('insert or replace into settings values(?,?)',('native_dirty','true'))
            if record_undo:
                db.execute('insert into settings values(?,?)',(receipt_key,canonical_json({
                    'fingerprint':fingerprint,'summary':summary})))
        return summary,after
    def tasks(self):
        data,_=source_index(self.root/'assistant_shared/STUDY_INDEX.json')
        generation=completed_generation(self.root)
        items=data.get('items',[])
        items=items if isinstance(items,list) else []
        items=[i for i in items if isinstance(i,dict)]
        states=self.task_states();tasks=[];now=time.time();priorities=self.setting('content_priorities',{})
        read_at=dt.datetime.fromtimestamp(now,dt.timezone.utc)
        for item in items:
            if item.get('kind')!='assignments':continue
            key=item['key'];state=states.get(key,{})
            due=epoch(item.get('due_at'));sub=item.get('submission')
            sub=sub if isinstance(sub,dict) else {}
            active=item.get('course_state') not in ('completed','deleted') and item.get('state')!='deleted'
            enrolled=any(e.get('enrollment_state')=='active' for e in item.get('enrollments',[]))
            eligible=active and enrolled
            confirmation=confirmation_at_read(item,data,generation,read_at)
            source_current=confirmation.get('status')=='current' and confirmation.get('confirmed_in_generation') is True
            provenance=assignment_provenance_at_read(self.root,item,generation,canvas_url())
            if provenance['status']=='VERIFIED' and not source_current:
                provenance=dict(provenance,status='DEGRADED',reason='source_freshness_gate')
            authority=deadline_authority_at_read(self.root,item,data,generation,provenance,canvas_url(),read_at)
            if authority['authoritative'] is True:
                due=epoch(authority['effective_due_at'])
            actionable=source_current and item.get('actionability_status','actionable')=='actionable' and eligible
            submission_confirmation=confirmation_at_read(item,data,generation,read_at,submission=True)
            submission_current=submission_confirmation.get('status')=='current' and submission_confirmation.get('confirmed_in_generation') is True
            actionable=actionable and submission_current
            submission_value=sub.get('workflow_state','unknown')
            if submission_current:
                submission_display=('本轮确认：已豁免' if sub.get('excused') else str(submission_value))
            elif submission_value!='unknown' or sub.get('excused'):
                submission_display='上次同步记录：'+('已豁免' if sub.get('excused') else str(submission_value))+'（本轮未确认）'
            else:
                submission_display='本轮未确认'
            policy=classify(item)
            if priorities.get(key) in ('graded','important','routine','optional','review') and (not positive_canvas_points(item) or priorities[key]=='graded'):
                from study_policy import LABELS
                p=priorities[key];policy.update(category=p,label=LABELS[p],level='high' if p in ('graded','important','review') else 'normal',user_override=True,reminder_strategy='multiple' if p in ('graded','important','review') else 'inbox_only')
            row={'key':key,'course':short_course(item.get('course','')),'title':item['title'],'test_data':item.get('test_data') is True,
                 'due_at_state':provenance['due_at_state'],'assignment_provenance':provenance,
                 'deadline_authority':authority,'identity_freshness':authority['identity'],
                 'enrollment_freshness':authority['enrollment'],'deadline_actionable':authority['authoritative'],
                 'recorded_source_due_at':item.get('due_at'),'unverified_effective_due_at':authority.get('retained_candidate_due_at') if not authority['authoritative'] else None,
                 'due_epoch':due,'source_due':due,'source_unlock_at':epoch(item.get('unlock_at')),'source_lock_at':epoch(item.get('lock_at')),'source':item.get('source'),'text':item.get('text',''),
                 'observed_at':item.get('last_seen'),'freshness':item.get('freshness') if isinstance(item.get('freshness'),dict) else {},
                 'canvas_submission':submission_display,'canvas_submission_value':submission_value,
                 'submission_confirmation':submission_confirmation,
                 'native_source_trust':confirmation['trust_status'] if not source_current else submission_confirmation['trust_status'],
                 'canvas_submission_status':'confirmed' if submission_current else 'last_known_unconfirmed',
                 'source_trust':confirmation['trust_status'],'source_trust_label':confirmation['trust_label'],
                 'source_confirmation':confirmation,'source_confirmation_status':'current' if source_current else confirmation.get('status','unconfirmed'),
                 'actionability_status':('source_needs_review' if not source_current else
                                         'submission_needs_review' if not submission_current else item.get('actionability_status','actionable')),
                 'actionable':actionable,'source_state':item.get('state'),
                 'source_first_missing':item.get('first_missing'),'source_state_reason':item.get('reason'),
                 'eligible':eligible,'kind':'canvas','text_file':item.get('text_file'),
                 'assessment':item.get('assessment'),'policy':policy,'published_at':item.get('published_at'),'source_kind':'assignments',
                 'due_basis':'canvas_due_at_unverified_for_user',
                 'due_basis_label':'Canvas 日期记录；个人/section/group 适用性待核实。',
                 'source_due_basis':'canvas_due_at_unverified_for_user',
                 'source_due_basis_label':'Canvas 日期记录；个人/section/group 适用性待核实。',
                 # Source freshness does not establish deadline applicability.
                 'deadline_applicability':authority['deadline_applicability'],'deadline_authoritative':authority['authoritative'],
                 'status':'done' if submission_current and (sub.get('workflow_state') in ('submitted','graded','pending_review') or sub.get('excused')) else 'todo'}
            if authority['authoritative'] is True:
                row.update(due_at_state=authority['due_at_state'],due_basis='effective_user_due',
                           due_basis_label='Canvas 已确认当前账户有效日期 / Verified requester effective date',
                           source_due_basis='effective_user_due',source_due_basis_label='Canvas 已确认当前账户有效日期 / Verified requester effective date')
            row.update({k:v for k,v in state.items() if k in ['status','note','snooze_until','personal_due','personal_due_override','native_enabled','native_id','native_missing','native_error','offsets','native_due','native_completed','native_sync_at','native_alarms','reminder_offset','reminder_custom']})
            if row.get('personal_due_override') or row.get('personal_due') is not None:
                row['due_epoch']=row.get('personal_due');row['due_basis']='personal_due_override'
                row['due_basis_label']='这是个人目标日期；Canvas 原始日期记录另列，适用当前账户与 group/section override 的情况仍需核对。'
            row['completion_basis']='local_manual' if 'status' in state else ('canvas_observation' if row['status']=='done' else 'local_default')
            row.setdefault('native_enabled',bool(native_date_permitted(row,self.root) and actionable and due is not None and due>now and row['status']!='done' and policy['reminder_strategy']=='multiple'))
            row.setdefault('offsets',OFFSETS);tasks.append(row)
            from study_briefs import brief
            cached=brief(self.root,item)
            if cached:row.update(title_zh=cached['title_zh'],summary_zh=cached['summary_zh'],instruction_steps=cached.get('steps',[]))
        # New important announcements without a trusted Canvas due date get
        # an explicitly labelled 24-hour *review goal*, never a fake DDL.
        from study_briefs import brief
        from study_policy import content_hash
        for item in items:
            if item.get('kind')!='announcements' or item.get('state') in ('missing','deleted'):continue
            if item.get('course_state') in ('completed','deleted') or not any(e.get('enrollment_state')=='active' for e in item.get('enrollments',[])):continue
            cached=brief(self.root,item)
            if not cached or not cached.get('evidence_quotes') or cached.get('status') not in ('ready','needs_full'):continue
            published=epoch(item.get('published_at'))
            if not published or published>now or now-published>7*86400:continue
            policy=classify(item)
            if cached.get('importance') not in ('important','review') and policy['level']!='high':continue
            if not policy['requires_action'] and not cached.get('steps'):continue
            key='notice/'+item['key'];state=states.get(key,{});version=content_hash(item)
            generated=epoch(cached.get('generated_at')) or now;due=generated+86400
            confirmation=confirmation_at_read(item,data,generation,read_at)
            source_current=confirmation.get('status')=='current' and confirmation.get('confirmed_in_generation') is True
            actionable=source_current and item.get('actionability_status','actionable')=='actionable'
            row={'key':key,'source_key':item['key'],'course':short_course(item.get('course','')),'title':'核对公告 · '+item['title'],
                 'title_zh':'核对公告 · '+cached['title_zh'],'summary_zh':cached['summary_zh'],'instruction_steps':cached.get('steps',[]),
                 'due_epoch':due,'source_due':None,'source':item.get('source'),'text':item.get('text',''),
                 'observed_at':item.get('last_seen'),'published_at':item.get('published_at'),'freshness':item.get('freshness') if isinstance(item.get('freshness'),dict) else {},
                 'canvas_submission':'not_applicable','source_state':item.get('state'),'source_hash':version,'eligible':True,'kind':'notice_followup','native_source_trust':confirmation['trust_status'],
                 'source_trust':confirmation['trust_status'],'source_trust_label':confirmation['trust_label'],
                 'source_confirmation':confirmation,'source_confirmation_status':'current' if source_current else confirmation.get('status','unconfirmed'),
                 'actionability_status':item.get('actionability_status','actionable') if source_current else 'source_needs_review','actionable':actionable,
                 'status':'todo','policy':policy if positive_canvas_points(item) else dict(policy,category='important',label='不计分也重要',level='high',reminder_strategy='multiple'),
                 'due_basis':'system_review_goal','due_basis_label':'系统建议在首次翻译后 24 小时内核对；Canvas 没有提供这项截止时间。'}
            row.update({k:v for k,v in state.items() if k in ['status','note','snooze_until','personal_due','personal_due_override','native_enabled','native_id','native_missing','native_error','offsets','native_due','native_completed','native_sync_at','native_alarms','reminder_offset','reminder_custom']})
            if state.get('source_hash') and state['source_hash']!=version:
                row['status']='todo';row['source_updated_since_review']=True
            if row.get('personal_due_override') or row.get('personal_due') is not None:
                row['due_epoch']=row.get('personal_due');row['due_basis']='personal_due_override'
            row.setdefault('native_enabled',actionable and row['status']!='done' and row['due_epoch']>now)
            row.setdefault('offsets',[720,180,60]);tasks.append(row)
        for key,state in states.items():
            if not key.startswith('manual/'):continue
            tasks.append(dict(state,key=key,kind='manual',eligible=True,actionable=True,actionability_status='personal_task',canvas_submission='not_applicable',source_due=None,due_basis='personal_task'))
        for row in tasks:
            row['personal_revision']=self.personal_revision(states.get(row['key']))
            if row.get('personal_due_override') or row.get('personal_due') is not None:
                row['due_epoch']=row.get('personal_due');row['due_basis']='personal_due_override'
            due=epoch(row.get('due_epoch'));row['due_epoch']=due
            # Keep unresolved Canvas dates out of authoritative DDL counts.
            unverified_due=row.get('kind')=='canvas' and row.get('due_basis')!='personal_due_override' and row.get('deadline_authoritative') is not True
            row['deadline_needs_review']=unverified_due
            personal=row.get('kind')=='manual' or row.get('due_basis') in ('personal_due_override','personal_task')
            review=(row.get('kind')!='manual' and not row.get('actionable',True)) or (not personal and (unverified_due or not row.get('eligible',True)))
            row['task_lane']='archived' if row['status']=='archived' else 'done' if row['status']=='done' else 'review' if review else 'undated' if due is None else 'schedule'
            row['bucket']=row['task_lane'] if row['task_lane']!='schedule' else ('overdue' if due<now else 'soon' if due-now<=172800 else 'week' if due-now<=604800 else 'later')
            row['completion_basis']=row.get('completion_basis','local_manual' if row.get('status')=='done' else 'local_default')
            row['due_at']=iso(due);row['source_due_at']=iso(row.get('source_due'))
            last_value=row.get('freshness',{}).get('last_success');last=epoch(last_value) if isinstance(last_value,str) else None;row['source_age_hours']=round((now-last)/3600,1) if last else None
            row['reminder_plan']=[iso(due-m*60) for m in row.get('offsets',OFFSETS)] if due and row.get('actionable',True) and native_date_permitted(row,self.root) else []
        from student_state import enabled, project_tasks
        if enabled(self.root):
            return project_tasks(self.root,tasks,states,canvas_url(),now)
        return sorted(tasks,key=lambda t:({'schedule':0,'review':1,'undated':2,'done':3,'archived':4}[t['task_lane']],t['due_epoch'] if t['due_epoch'] is not None else float('inf'),t['key']))
    def edit_task(self,key,patch):
        before=self.task_states([key]).get(key)
        _,state=self._commit_task({'key':key,'patch':patch,'expected_revision':self.personal_revision(before)},record_undo=False)
        return state
    @staticmethod
    def edited_task_state(current,state,patch,at):
        """Validate a patch without writing or mutating its Undo baseline."""
        state=dict(state)
        if ('reminder_offset' in patch or 'reminder_custom' in patch) and patch.get('reminder_offset',state.get('reminder_offset'))=='custom' and patch.get('reminder_custom',state.get('reminder_custom')) is None:raise ValueError('custom_reminder_required')
        for field in ['status','note','native_enabled','snooze_until','personal_due','offsets','reminder_offset','reminder_custom']:
            if field not in patch:continue
            value=patch[field]
            if field=='status' and value not in ('todo','doing','waiting','done','archived'):raise ValueError('invalid_status')
            if field=='reminder_offset' and value not in ('off','1','3','custom'):raise ValueError('invalid_reminder')
            if field=='reminder_custom' and value is not None and (type(value) not in (int,float) or value<0):raise ValueError('invalid_reminder')
            if field=='note' and (not isinstance(value,str) or len(value)>20000):raise ValueError('invalid_note')
            if field=='native_enabled' and not isinstance(value,bool):raise ValueError('invalid_enabled')
            if field in ('snooze_until','personal_due') and value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or epoch(value) is None or value<0):raise ValueError('invalid_time')
            if field=='offsets' and (not isinstance(value,list) or len(value)>10 or any(not isinstance(x,int) or x<0 or x>43200 for x in value)):raise ValueError('invalid_offsets')
            state[field]=value
            if field=='personal_due':
                state['personal_due_override']=value is not None
                if current.get('kind')=='manual':state['due_epoch']=value
        if patch.get('recreate_native'):state.pop('native_id',None);state.pop('native_missing',None)
        if current.get('kind')=='notice_followup' and 'status' in patch:state['source_hash']=current['source_hash']
        state['ui_updated_at']=at;state['pending_native']=True
        return state
    def add_task(self,value):
        title=str(value.get('title','')).strip()
        if not title or len(title)>250:raise ValueError('invalid_title')
        due=epoch(value.get('due_at'))
        key='manual/'+uuid.uuid4().hex
        state={'title':title,'course':str(value.get('course','个人'))[:40],'due_epoch':due,
               'source':str(value.get('source',''))[:2000],'note':str(value.get('note',''))[:20000],
               'status':'todo','offsets':OFFSETS,'native_enabled':True,'ui_updated_at':time.time(),'pending_native':True}
        selected_scope=value.get('course_scope')
        if selected_scope:
            data,_=source_index(self.root/'assistant_shared/STUDY_INDEX.json')
            matches=[c for c in data.get('courses',[]) if c.get('scope')==selected_scope]
            if not matches:
                matches=[dict(c,course=c.get('code')) for c in self.setting('desktop_discovery',{}).get('courses',[]) if 'course_'+str(c.get('id'))==selected_scope]
            if not matches:raise ValueError('invalid_course_scope')
            state.update(course_scope=selected_scope,course=matches[0].get('course') or matches[0].get('course_name') or selected_scope)
        self.save_state(key,state,'create');return key
    def save_note(self,lecture,segment,value):
        if not isinstance(value,dict) or len(json.dumps(value))>40000:raise ValueError('note_too_large')
        with self.db() as c:c.execute('insert or replace into notes values(?,?,?,?)',(lecture,str(segment),json.dumps(value,ensure_ascii=False),time.time()))
    def notes(self,lecture):
        with self.db() as c:return {k:json.loads(v) for k,v in c.execute('select segment,body from notes where lecture=?',(lecture,))}
    def candidates(self):
        data,_=source_index(self.root/'assistant_shared/STUDY_INDEX.json');out=[]
        import re
        for i in data.get('items',[]):
            if i.get('kind')!='announcements':continue
            if re.search(r'deadline|due|submission|assignment|exam|group|截止|提交|分组',i.get('title','')+' '+i.get('text',''),re.I):
                out.append({k:i.get(k) for k in ['key','course','title','text','source','published_at','last_seen']})
        return sorted(out,key=lambda i:i.get('published_at') or '',reverse=True)[:50]
    def export_tasks(self):
        tasks=[{k:t.get(k) for k in ['key','course','title','status','completion_basis','due_at','source_due_at','due_basis','due_basis_label','source_due_basis','source_due_basis_label','source','note','observed_at','source_trust','source_trust_label','source_confirmation_status','actionability_status','deadline_applicability','deadline_authoritative','deadline_needs_review','deadline_authority','recorded_source_due_at','unverified_effective_due_at','identity_freshness','enrollment_freshness','canvas_submission','native_enabled','native_missing','policy']} for t in self.tasks()]
        out=self.root/'assistant_shared/USER_TASKS.md'
        lines=['# 用户待办状态','生成: '+iso(time.time()),'人工勾选完成与 Canvas 提交状态分别判断。本文件是本机快照；不要通过修改这个派生文件改变待办状态。','']
        for t in tasks:
            lines+=['- ['+('x' if t['status']=='done' else ' ')+'] '+str(t['course'])+' · '+t['title'],
                    '  截止: '+str(t['due_at'])+'；Canvas 原始日期记录: '+str(t['source_due_at'])+'；Canvas 日期依据: '+str(t.get('source_due_basis_label') or t.get('source_due_basis'))+'；个人目标依据: '+str(t['due_basis_label'] or t['due_basis']),
                    '  个人进度依据: '+str(t['completion_basis'])+'；勾选不代表 Canvas 提交。',
                    '  Canvas 截止适用性: '+str(t['deadline_applicability'] or '不适用')+'；有效个人 DDL 已确认: '+str(t['deadline_authoritative'] is True),
                    '  身份时效 / Identity freshness: '+str((t.get('identity_freshness') or {}).get('status','不适用'))+'；选课时效 / Enrollment freshness: '+str((t.get('enrollment_freshness') or {}).get('status','不适用')),
                    '  来源时效: '+str(t['source_trust_label'] or '个人待办')+'；Canvas 来源确认: '+str(t['source_confirmation_status'])+'；可行动状态: '+str(t['actionability_status'])+'；提交状态: '+str(t['canvas_submission']),
                    '  重要程度: '+str((t.get('policy') or {}).get('label','个人待办'))+'；依据: '+'；'.join((t.get('policy') or {}).get('evidence',[])),
                    '  来源: '+str(t['source']),'  用户备注: '+str(t['note'] or '')]
        lines+=['','中文摘要、操作流程及重要事项全文翻译：见 STUDY_BRIEFS.md 和 briefs/。总评分占比未提供时不能用 Canvas 的 points_possible 代猜。']
        out.parent.mkdir(parents=True,exist_ok=True);tmp=out.with_suffix('.tmp');tmp.write_text('\n'.join(lines), encoding="utf-8");tmp.replace(out)
        return out
