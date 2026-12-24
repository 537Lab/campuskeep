"""Semantic change projection. Original history remains intact."""
import contextlib
import hashlib,json,sqlite3,time,re
from settings import canvas_url
from html.parser import HTMLParser
class Plain(HTMLParser):
    def __init__(self):super().__init__();self.parts=[]
    def handle_data(self,data):self.parts.append(data)
    def handle_starttag(self,tag,attrs):
        if tag in ('p','br','div','li'):self.parts.append('\n')
def plain(value):
    parser=Plain();parser.feed(value);return ''.join(parser.parts).strip()
from pathlib import Path
from workbench_store import load,short_course,epoch
FIELDS={
 'announcements':['title','message','posted_at','delayed_post_at','published','workflow_state'],
 'files':['display_name','filename','size','content-type','modified_at','updated_at','locked','hidden','locked_for_user','hidden_for_user'],
 'assignments':['name','description','due_at','lock_at','unlock_at','points_possible','submission_types','allowed_extensions','published','workflow_state','overrides','all_dates','group_category_id'],
 'assignment_groups':['name','group_weight','rules'],
 'submissions':['assignment_id','score','grade','workflow_state','late','missing','excused','submitted_at','posted_at'],
 'groups':['name','description','members_count','join_level','group_category_id'],
 'members':['name','display_name','role','user_id'],
}
def canonical(kind):
    if kind in FIELDS:return kind
    if re.fullmatch(r'referenced_file_\d+',kind):return 'files'
    for family in FIELDS:
        if re.fullmatch(re.escape(family.rstrip('s'))+r'_\d+',kind):return family
    return None

def project(scope,kind,oid,event,before,after,origin=None):
    family=canonical(kind)
    if not family:return None
    a=json.loads(before) if isinstance(before,str) else (before or {})
    b=json.loads(after) if isinstance(after,str) else (after or {})
    pa={k:a.get(k) for k in FIELDS[family]};pb={k:b.get(k) for k in FIELDS[family]}
    changed=[k for k in FIELDS[family] if pa[k]!=pb[k]]
    if event=='updated' and not changed:return None
    key=f'{scope}/{family}/{oid}'
    signature=hashlib.sha256(json.dumps([key,event,pa,pb],sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]
    item=b or a
    return {'id':signature,'key':key,'scope':scope,'kind':family,'object_id':oid,'event':event,
            'original_title':item.get('title') or item.get('name') or item.get('display_name') or item.get('filename') or '',
            'title':item.get('title') or item.get('name') or item.get('display_name') or item.get('filename') or (('提交/成绩状态 · 作业 '+str(item.get('assignment_id'))) if family=='submissions' else str(oid)),
            'before':pa,'after':pb,'changed_fields':changed,
            'text':plain(item.get('message') or item.get('description') or ''),
            'source':item.get('html_url') or ((origin or canvas_url())+'/courses/'+scope[7:]+('/assignments/'+str(item.get('assignment_id')) if family=='submissions' else '/assignments' if family=='assignment_groups' else '/'+family+'/'+str(oid)) if scope.startswith('course_') else None),
            'published_at':item.get('posted_at') if family=='announcements' else item.get('posted_at') or item.get('created_at'),
            'reason':'unknown' if 'missing' in event else None}

def _event_id(event,run,first_runs):
    """Keep legacy reads on the first occurrence, separate later recurrences."""
    signature=event['id']
    if event['event']!='updated':return signature
    previous=first_runs.get(event['key'])
    if previous and previous[0]==signature:return previous[1]
    first=first_runs.setdefault(signature,run)
    identifier=signature if run==first else hashlib.sha256(json.dumps([signature,run]).encode()).hexdigest()[:24]
    first_runs[event['key']]=(signature,identifier)
    return identifier

def _logical_item_key(item):
    """Group revisions of one Canvas object; submissions join their assignment."""
    scope=item.get('scope','')
    kind=item.get('kind')
    if kind=='assignments':
        return f'{scope}/assignment/{item.get("object_id")}'
    if kind=='submissions':
        before=item.get('before') or {};after=item.get('after') or {}
        assignment=after.get('assignment_id') or before.get('assignment_id')
        if assignment is not None:return f'{scope}/assignment/{assignment}'
    return item.get('key') or f'{scope}/{kind}/{item.get("object_id")}'

def coalesce(items):
    """Fold repeat cards for one logical item while retaining every event row."""
    groups={}
    for item in items:groups.setdefault(_logical_item_key(item),[]).append(item)
    result=[]
    for key,events in groups.items():
        events.sort(key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True)
        latest=events[0]
        # Assignment metadata gives the shared card its useful course title and
        # canonical Canvas source even when the latest event is a submission.
        assignment=next((e for e in events if e.get('kind')=='assignments'),None)
        display=dict(latest)
        if assignment:
            display['title']=assignment.get('title') or latest.get('title')
            display['source']=assignment.get('source') or latest.get('source')
            display['published_at']=assignment.get('published_at')
        elif latest.get('kind')!='announcements':
            display['published_at']=next((e.get('published_at') for e in reversed(events) if e.get('published_at')),None)
        display['id']=latest['id']
        display['observed_at']=latest.get('observed_at')
        display['event_ids']=[e['id'] for e in events]
        # Keep the complete source events for the UI and for granular read state.
        display['events']=events
        display['change_count']=len(events)
        display['group_key']=key
        result.append(display)
    return sorted(result,key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True)

def feed(root,runs=None,days=30,connection=None):
    root=Path(root);path=root/'history.sqlite3'
    if connection is None and not path.exists():return []
    index=load(root/'assistant_shared/STUDY_INDEX.json')
    courses={c['scope']:short_course(c['course']) for c in index.get('courses',[])}
    origin=canvas_url()
    assignment_items={}
    for item in index.get('items',[]):
        if item.get('kind')!='assignments':continue
        key=item.get('key','')
        scope=item.get('scope') or (key.rsplit('/',2)[0] if key.count('/')>=2 else None)
        assignment_id=key.rsplit('/',1)[-1] if key else None
        if scope and assignment_id is not None:
            assignment_items[(str(scope),str(assignment_id))]=item

    def attach_current_confirmation(event):
        """Attach current index evidence without altering historical change values."""
        if event.get('kind')=='assignments':
            assignment_id=event.get('object_id')
        elif event.get('kind')=='submissions':
            before=event.get('before') or {};after=event.get('after') or {}
            assignment_id=after.get('assignment_id') or before.get('assignment_id')
        else:
            return event
        indexed=assignment_items.get((str(event.get('scope') or ''),str(assignment_id)))
        default={'status':'unconfirmed','confirmed_in_generation':False,
                 'reason':'assignment_not_present_in_latest_study_index'}
        event['source_confirmation']=dict((indexed or {}).get('source_confirmation') or default)
        event['due_basis']='canvas_due_at_unverified_for_user'
        event['due_basis_label']=('Canvas 课程默认日期；尚未核实是否适用于当前账户、section 或 group override。')
        event['due_actionable']=False
        event['actionability_status']='due_applicability_unverified'
        if event.get('kind')=='submissions':
            event['submission_confirmation']=dict((indexed or {}).get('submission_confirmation') or default)
        return event

    with contextlib.nullcontext(connection) if connection is not None else contextlib.closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as c:
        # Assign recurrence identities against all history so narrowing the
        # display window cannot turn a new edit into an old acknowledged ID.
        rows=c.execute('select run,scope,kind,id,event,before,after from changes order by rowid')
        cutoff=time.time()-days*86400 if runs is None else None
        out={};first_runs={}
        for run,*row in rows:
            event=project(*row,origin=origin)
            if event:event['id']=_event_id(event,run,first_runs)
            if runs is not None:
                if run not in runs:continue
            elif epoch(run) is None or epoch(run)<cutoff:continue
            if event and event['id'] not in out:
                event.update(observed_at=run,course=courses.get(row[0],row[0]))
                out[event['id']]=attach_current_confirmation(event)
    return coalesce(list(out.values()))

def enqueue(root,title,body,route='health',identifier=None):
    root=Path(root);folder=root/'desktop_outbox';folder.mkdir(exist_ok=True)
    identifier=identifier or hashlib.sha256((title+body+str(int(time.time()//7200))).encode()).hexdigest()[:24]
    p=folder/(identifier+'.json')
    if not p.exists():
        tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps({'id':identifier,'title':title,'body':body,'route':route,'at':time.time()},ensure_ascii=False), encoding="utf-8");tmp.replace(p)
    return True

def notify_changes(root,runs):
    items=feed(root,runs=runs)
    if not items:return False
    def events(item):return item.get('events') or [item]
    index=load(Path(root)/'assistant_shared/STUDY_INDEX.json')
    assignment_points={}
    for row in index.get('items',[]):
        if row.get('kind')!='assignments':continue
        scope=row.get('scope');key=row.get('key','')
        assignment_id=key.rsplit('/',1)[-1] if key else None
        points=(row.get('assessment') or {}).get('points_possible')
        if scope and assignment_id and isinstance(points,(int,float)) and not isinstance(points,bool):
            assignment_points[(scope,str(assignment_id))]=points
    def indexed_positive(item):
        for event in events(item):
            scope=event.get('scope') or item.get('scope')
            before=event.get('before') or {};after=event.get('after') or {}
            assignment_id=(event.get('object_id') if event.get('kind')=='assignments' else None) or after.get('assignment_id') or before.get('assignment_id')
            if assignment_id is None:continue
            points=assignment_points.get((scope,str(assignment_id)))
            if isinstance(points,(int,float)) and not isinstance(points,bool) and points>0:return True
        return False
    def positive(item):
        assignments=[e for e in events(item) if e.get('kind')=='assignments']
        # Use the latest assignment snapshot. The latest grouped event may be
        # only a submission status and therefore has no points_possible field.
        candidates=sorted(assignments,key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True) or events(item)
        points=None
        for event in candidates:
            state=event.get('after') or {};previous=event.get('before') or {}
            points=state.get('points_possible')
            if points is None:points=previous.get('points_possible')
            if points is not None:break
        return (isinstance(points,(int,float)) and not isinstance(points,bool) and points>0) or indexed_positive(item)
    def latest_due(item):
        return next((e for e in sorted(events(item),key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True) if 'due_at' in e.get('changed_fields',[])),None)
    items.sort(key=lambda x: (not positive(x),latest_due(x) is None,x['kind']!='announcements',x['id']))
    first=items[0];body=first['course']+' · '+first['title'];notices=[]
    due=latest_due(first)
    if due:
        from workbench_store import iso
        body+='；DDL → '+str(iso(epoch(due['after'].get('due_at'))))
        notices.append('课程默认日期的个人适用性尚未核实（账户/section/group override）')
        if (due.get('source_confirmation') or {}).get('status')!='current':
            notices.append('作业来源本轮未确认，前后值仍是历史记录')
    submission_events=[e for e in events(first) if e.get('kind')=='submissions']
    if submission_events:
        latest_submission=max(submission_events,key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0))
        confirmation=latest_submission.get('submission_confirmation') or {}
        notices.append('提交/成绩来源本轮已确认' if confirmation.get('status')=='current'
                       else '提交/成绩状态本轮未确认，历史变化仅供参考')
    elif any(e.get('kind')=='assignments' for e in events(first)) and not due:
        latest_assignment=max((e for e in events(first) if e.get('kind')=='assignments'),
                              key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0))
        if (latest_assignment.get('source_confirmation') or {}).get('status')!='current':
            notices.append('作业来源本轮未确认，历史变化仅供参考')
    if len(items)>1:body+='；另有 '+str(len(items)-1)+' 项变化'
    if notices:
        suffix='；'+'；'.join(notices)
        body=(body[:max(0,229-len(suffix))]+'…' if len(body)+len(suffix)>230 else body)+suffix
    ids=sorted(i['id'] for i in items);ident=hashlib.sha256(json.dumps(ids).encode()).hexdigest()[:24]
    target=due or next((e for e in sorted(events(first),key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True) if e.get('kind')=='assignments'),None) or sorted(events(first),key=lambda e:(epoch(e.get('observed_at')) is not None,epoch(e.get('observed_at')) or 0),reverse=True)[0]
    return enqueue(root,('最高优先 · Canvas 正分值' if positive(first) else '课程更新')+' · '+str(len(items))+' 项',body[:230],'news?event='+target['id'],ident)
