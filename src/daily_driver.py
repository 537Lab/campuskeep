"""RC5 local planning, observed changes and opt-in foreground scheduling.

个人状态只写本机 Store；首次观察是历史基线，自动联网必须先获持续授权。
"""
import datetime as dt
import json
import sqlite3
import threading
import time
import uuid

STATUSES = ('todo', 'doing', 'waiting', 'done', 'archived')


def changes(root, seen):
    from daily_automation import project_changes
    return project_changes(root, seen)


class DailyDriver:
    def __init__(self, wb, desktop, files, download):
        self.wb, self.desktop, self.files, self.download = wb, desktop, files, download
        self.guard = threading.Lock()
        self.launch_checked = False
        self.last_tick = 0
        self.session = uuid.uuid4().hex
        from daily_automation import Scheduler, ReminderLifecycle
        self.scheduler=Scheduler(wb,desktop,files,download,clock=lambda:time.time(),session=self.session)
        self.guard=self.scheduler.guard
        self.reminders=ReminderLifecycle(wb.store,clock=lambda:time.time(),channel=getattr(desktop,'config',{}).get('app_channel') or 'legacy')

    def preferences(self):
        return self.scheduler.preferences()

    def configure(self, body):
        return self.scheduler.configure(body)

    def tick(self, launch=False):
        return self.scheduler.tick(launch)

    def pulse(self, launch=False):
        """One app-owned check; works while the window is closed or minimized."""
        result=self.tick(launch)
        with self.wb.lock:
            self.reminders.reconcile(self.wb.store.tasks())
        return result

    def run(self, wait=None):
        # This is tied to the native service lifetime, not a daemon/launch job.
        # The default remains manual and the Scheduler guards fresh consent.
        wait=wait or time.sleep
        launch=True
        while not getattr(self.wb,'closed',False):
            try:
                result=self.pulse(launch)
                # A busy service or unavailable connection has not consumed the
                # launch check. Keep it pending until the scheduler can claim it.
                if result.get('status') not in ('busy','connection_required','cooldown'):
                    launch=False
            except (OSError,ValueError,sqlite3.Error) as error:
                self.wb.store.set_setting('rc55_automation_health',{'status':'unavailable','reason':type(error).__name__})
            wait(30)

    def bulk(self, body):
        keys,status=body.get('keys'),body.get('status')
        if not isinstance(keys,list) or not 1<=len(keys)<=300 or len(set(keys))!=len(keys) or status not in STATUSES: raise ValueError('invalid_bulk')
        with self.wb.lock:
            current={t['key']:t for t in self.wb.store.tasks()}
            if not set(keys)<=current.keys(): raise ValueError('task_not_found')
            undo={}
            with self.wb.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                for key in keys:
                    row=db.execute('select body from task_state where key=?',(key,)).fetchone()
                    undo[key]=json.loads(row[0]) if row else None
                    value=dict(undo[key] or {},status=status,ui_updated_at=time.time(),pending_native=True)
                    db.execute('insert or replace into task_state values(?,?,?)',(key,json.dumps(value,ensure_ascii=False),time.time()))
                    db.execute('insert into events values(?,?,?,?)',(time.time(),'rc5_bulk',key,json.dumps(value)))
                receipt={'id':uuid.uuid4().hex,'before':undo,'status':status,'at':time.time()}
                db.execute('insert or replace into settings values(?,?)',('rc5_undo',json.dumps(receipt)))
            result={'ok':True,'undo_id':receipt['id'],'count':len(keys)}
            try:self.wb.store.export_tasks()
            except (OSError, ValueError, sqlite3.Error):result['warning']='task_export_pending'
        return result

    def edit(self, body):
        """Save one personal edit with its atomic, recoverable operation receipt."""
        with self.wb.lock:
            return self.wb.store.save_task(body)

    def undo(self, body):
        with self.wb.lock:
            undo=self.wb.store.setting('rc5_undo',{})
            if undo.get('id') != body.get('id'): raise ValueError('undo_expired')
            with self.wb.store.db() as db:
                db.execute('BEGIN IMMEDIATE')
                for key,before in undo['before'].items():
                    current=db.execute('select body from task_state where key=?',(key,)).fetchone()
                    value=json.loads(current[0]) if current else {}
                    if 'after' in undo and value != undo['after'].get(key): raise ValueError('undo_conflict')
                    # Do not overwrite a plan edited since the batch operation.
                    if value.get('ui_updated_at',0)>undo['at']: raise ValueError('undo_conflict')
                    if before is None: db.execute('delete from task_state where key=?',(key,))
                    else: db.execute('insert or replace into task_state values(?,?,?)',(key,json.dumps(before),time.time()))
                db.execute('delete from settings where key=?',('rc5_undo',))
            self.wb.store.export_tasks()
        return {'ok':True}

    def project(self, view):
        states=self.wb.store.task_states()
        now=time.time()
        from student_state import enabled
        for t in view['tasks']:
            state=states.get(t['key'],{})
            # Existing explicit local plans remain explicit. Canvas presence
            # without applicable evidence never implies personal obligation.
            if not enabled(self.wb.root) and t.get('kind')=='canvas' and 'status' not in state and t.get('deadline_authoritative') is not True and t['status']!='done': t['status']='waiting'
            t['personal_focus']=t['status'] in ('todo','doing')
            t['historical_unknown']=t.get('kind')=='canvas' and t['status']=='waiting' and t.get('source_due') is not None and t['source_due']<time.time()
        view['reminder_lifecycle']=self.reminders.reconcile(view['tasks'],states)
        try:
            view['recent_changes']=changes(self.wb.root,set(self.wb.store.setting('rc5_seen_changes',[])))
            if 'courses' in view:
                from demo_semester import enabled as demo_enabled
                visible={c['scope'] for c in view['courses'] if not c.get('test_data') or demo_enabled(self.wb.root)}
                view['recent_changes']=[c for c in view['recent_changes'] if c['scope'] in visible]
            view['changes_status']='available'
        except (sqlite3.Error,ValueError,KeyError):view['recent_changes']=[];view['changes_status']='unavailable'
        view['auto_sync']=self.preferences()
        if 'desktop_sync' in view:
            view['desktop_sync']['automatic_sync']=view['auto_sync']['mode']!='manual' and not view['auto_sync'].get('paused_reason') and not view['auto_sync'].get('connection_required')
        view['undo_batch']=self.wb.store.setting('rc5_undo',{})
        if enabled(self.wb.root):
            from product_experience import project
            project(self.wb,view)
        return view
