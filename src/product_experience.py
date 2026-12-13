"""Local activity priority and library usage; no network or model calls."""
import hashlib
import json
import re
import time
from announcement_time import temporal
from student_state import epoch


def library_entries(entries):
    """Fold display aliases only for the same exact action/version/cache identity.

    Keep every source alias in the projection. This never writes source history,
    resolves older bytes as current, or merges an unverified link with a version.
    """
    from local_files import opaque
    groups={};result=[]
    for entry in entries:
        identity=(entry.get('scope'),entry.get('file_id'),entry.get('version'),entry.get('key'),entry.get('status'))
        if (not all(identity) or not re.fullmatch(r'(?:course|group)_[1-9][0-9]{0,19}',str(identity[0]))
                or not re.fullmatch(r'[1-9][0-9]{0,19}',str(identity[1]))
                or not re.fullmatch(r'[0-9a-f]{64}',str(identity[2]))
                or identity[3]!=opaque(identity[0],identity[1],identity[2])):
            result.append(entry);continue
        group=groups.setdefault(identity,[]);group.append(entry)
    for group in groups.values():
        verified={e.get('folder_key') for e in group if e.get('folder_status')=='VERIFIED'}
        if len(group)==1 or len(verified)>1:
            result.extend(group);continue
        chosen=next((e for e in group if e.get('folder_status')=='VERIFIED'),group[0])
        row=dict(chosen)
        for field in ('reference_sources','related_tasks','source_aliases'):
            values=[];seen=set()
            for entry in group:
                sources=entry.get(field,[]) if field!='source_aliases' else entry.get(field) or [{k:v for k,v in entry.items() if k!='source_aliases'}]
                for source in sources:
                    token=json.dumps(source,sort_keys=True,ensure_ascii=False)
                    if token not in seen:seen.add(token);values.append(source)
            row[field]=values
        result.append(row)
    return result


def signature(row):
    fields={k:row.get(k) for k in ('title','text','change_ids','date_after')}
    if row.get('event_ids'):fields['event_ids']=sorted(set(row['event_ids']))
    return hashlib.sha256(json.dumps(fields,sort_keys=True).encode()).hexdigest()


def priority(row, correction=None, now=None, timezone=None):
    now = time.time() if now is None else now
    title=row.get('title') or ''; text=row.get('text') or ''
    labels=row.get('change_labels',[])
    rules=[
        ('截止日期变化',r'\b(?:deadline|due date)\b.{0,60}\b(?:extend|chang|revis|postpon)',r'\b(?:deadline|due date)\b.{0,100}\b(?:extend|chang|revis|postpon)|\b(?:extend|chang|revis|postpon)\w*.{0,100}\b(?:deadline|due date)\b|截止.{0,20}(?:延长|调整|变更)'),
        ('课程评价问卷',r'\bcourse evaluations?\b|课程评价|评教',r'\bcourse evaluations?\b|\b(?:complete|fill in)\b.{0,60}\b(?:evaluation|survey)\b|课程评价|评教'),
        ('课程评分安排',r'\b(?:grading|assessment) (?:policy|scheme|breakdown)\b',r'\b(?:grading|assessment) (?:policy|scheme|breakdown)\b'),
        ('考试安排',r'\b(?:exam(?:ination)?|midterm|final exam)\b|考试',r'\b(?:exam(?:ination)?|midterm)\s+(?:schedule|date|time|venue|arrangements?)\b|\b(?:midterm|final exam)\b.{0,70}\b(?:on|at|scheduled|will be)\b|考试.{0,20}(?:安排|时间|地点)'),
        ('小组报名',r'\b(?:group|team)\s+(?:formation|registration|sign.up|membership|confirmation)\b|小组.{0,10}(?:报名|组队)',r'\b(?:join|form|create)\s+(?:(?:an?|the|your|our|existing|project|student)\s+){0,4}(?:group|team)s?\b|\b(?:group|team)\s+(?:formation|registration|sign.up|membership)\b|\bregister\s+(?:by\s+)?(?:selecting\s+)?(?:an?\s+|the\s+|your\s+)?(?:pre-generated\s+)?(?:group|team)\b|小组.{0,20}(?:报名|组队)'),
        ('课程项目',r'\bproject\b|课程项目',r'\bproject\b.{0,60}\b(?:submit|proposal|report|presentation|requirement|deadline)\b|课程项目'),
        ('需要行动',r'\b(?:action required|required action)\b',r'\b(?:you (?:must|need to)|please (?:submit|register|complete|upload|choose)|required to|must (?:submit|register|complete))\b|请.{0,20}(?:提交|报名|完成|选择)'),
    ]
    category=None; evidence=None; body_evidence=False
    if any(label in labels for label in ('截止日期变化','作业要求修改','开放时间变化')):
        category=next(label for label in labels if label in ('截止日期变化','作业要求修改','开放时间变化'))
    sentences=re.split(r'\n+|(?<=[.!?。])\s+',text)
    for label,title_pattern,body_pattern in rules:
        if category: break
        body=next((q.strip() for q in sentences if re.search(body_pattern,q,re.I)),None)
        matching=body or (title if re.search(title_pattern,title,re.I) else None)
        if matching:
            category=label; evidence=matching; body_evidence=bool(body)
    actions=[]
    for sentence in re.split(r'\n+|(?<=[.!?。])\s+',text):
        if re.search(r'\b(?:must|please|submit|register|upload|deadline|due|form a group|join a group)\b|请|截止',sentence,re.I):
            sentence=sentence.strip()
            if sentence and sentence not in actions: actions.append(sentence[:700])
        if len(actions)>=3: break
    timing=temporal(row,now,timezone)
    changed=any(label in labels for label in ('截止日期变化','作业要求修改','开放时间变化'))
    recent=timing['publication_age_days'] is not None and 0 <= timing['publication_age_days'] <= 14
    change_at=epoch(row.get('changed_at'))
    fresh_change=changed and change_at is not None and 0 <= now-change_at <= 14*86400
    # A topic word supplies a category, not an enduring obligation. Explicit
    # future event dates, body actions and fresh source changes add evidence.
    automatic=bool(category) and bool(body_evidence or actions or timing['temporal_status']=='CURRENT_OR_FUTURE' or fresh_change)
    reason=category or '普通课程通知'
    if timing['expired']:
        automatic=False;reason='原文中明确的活动或行动日期已过'
    elif automatic and timing['temporal_status']=='CURRENT_OR_FUTURE':
        reason=(category or '需要关注')+' · 原文日期尚未结束'
    elif automatic and not fresh_change and timing['publication_age_days'] is not None and not recent:
        automatic=False;reason='发布已超过 14 天，未确认仍适用的日期；不代表活动已结束'
    elif category and not automatic:
        reason='仅有主题或资料信息，未确认当前行动要求'
    elif automatic and timing['temporal_status']=='UNKNOWN':
        reason=(category or '需要行动')+' · 日期未明确'
    important=automatic if correction not in ('important','normal') else correction=='important'
    return {'important':important,'category':category or '课程通知','evidence':evidence,
            'actions':actions,'automatic':automatic,'correction':correction or 'auto',
            **timing,
            'temporal_reason': '原文中明确的活动或行动日期已过' if timing['expired'] else reason,
            'reason':'你标记为重要' if correction=='important' else '你设为普通' if correction=='normal' else reason}


def project(wb,view):
    from settings import timezone
    local_timezone=timezone()
    by_key={}
    for row in list(view.get('announcements',[]))+[r for r in view.get('news_timeline',[]) if r.get('kind')=='announcements']:
        key=row.get('key')
        if key: by_key[key]={**by_key.get(key,{}),**row}
    for row in by_key.values():
        if 'source_published_at' in row:
            row['published_at']=row['source_published_at']
    taskmap={t['key']:t for t in view.get('tasks',[])}
    for change in view.get('recent_changes',[]):
        key=change['key']
        if change['kind']=='announcements':
            if key not in by_key: continue
            row=by_key[key]
        else:
            task=taskmap.get(key)
            if not task: continue
            row=by_key.setdefault(key,dict(task,kind='assignment_change',read=True))
        row.setdefault('change_ids',[]).append(change['id'])
        # Retain each source observation rather than collapsing older dates over
        # newer edits. This is a derived view, never a second history writer.
        row.setdefault('source_changes',[]).append(dict(change))
        row['change_labels']=list(dict.fromkeys(row.get('change_labels',[])+change['labels']))
        if change.get('event') != 'new':
            if epoch(row.get('changed_at')) is None or (epoch(change['at']) is not None and epoch(change['at'])>epoch(row['changed_at'])):
                row['changed_at']=change['at']
        row['read']=row.get('read') is True and change.get('read') is True
    reads=wb.store.setting('rc52_activity_reads',{})
    corrections=wb.store.setting('rc52_activity_priorities',{})
    for key,row in by_key.items():
        row['source_changes']=sorted(row.get('source_changes',[]),key=lambda c:(epoch(c.get('at')) is not None,epoch(c.get('at')) or 0),reverse=True)
        due_change=next((c for c in row['source_changes'] if 'due_at' in c.get('changed_fields',[])),None)
        row['date_before']=due_change.get('date_before') if due_change else None
        row['date_after']=due_change.get('date_after') if due_change else None
        row['signature']=signature(row)
        saved=reads.get(key,{})
        if saved.get('signature')==row['signature']: row['read']=saved.get('read') is True
        else: row['read']=row.get('read') is True
        row['priority']=priority(row,corrections.get(key),timezone=local_timezone)
        row['activity_time']=row.get('changed_at') or row.get('source_published_at') or row.get('published_at')
        row['urgent']=False
        # Only an actual assignment deadline can establish time-based urgency.
        if row.get('kind')=='assignment_change' and row['priority']['important']:
            due=epoch(row.get('date_after'))
            task=taskmap.get(key,{})
            row['urgent']=bool(due and task.get('deadline_authoritative') is True
                               and task.get('source_current') is not False
                               and (task.get('canvas_status') or {}).get('current') is True
                               and due==epoch(task.get('source_due_at'))
                               and 0<=due-time.time()<=3*86400)
    view['activities']=sorted(by_key.values(),key=lambda r:(epoch(r.get('activity_time')) is not None,epoch(r.get('activity_time')) or 0),reverse=True)
    recent=wb.store.setting('rc52_recent_files',{})
    favorites=wb.store.setting('rc52_favorite_files',[])
    catalog=view.get('local_files',{})
    related={}
    for task in view.get('tasks',[]):
        for attachment in (task.get('local_files') or {}).get('entries',[]):
            related.setdefault(attachment.get('key'),[]).append({'key':task['key'],'title':task['title']})
    folders={f['key']:f for f in catalog.get('folders',[])}
    for row in catalog.get('entries',[]):
        row['last_opened_at']=recent.get(row['key'])
        row['favorite']=row['key'] in favorites
        row['related_tasks']=related.get(row['key'],[])
        labels=[];node=folders.get(row.get('folder_key'));visited=set()
        while node and node['key'] not in visited and len(visited)<64:
            visited.add(node['key'])
            if node.get('parent_key'): labels.insert(0,node['name'])
            node=folders.get(node.get('parent_key'))
        row['folder_path']=' / '.join(labels) if labels else ('课程文件' if row.get('folder_status')=='VERIFIED' else '历史附件')
    catalog['entries']=library_entries(catalog.get('entries',[]))
    view['student_state_version']='rc52'


def action(wb,body):
    name=body.get('action');key=body.get('key')
    with wb.lock:
        if name in ('activity_read','activity_priority'):
            if name=='activity_read' and isinstance(body.get('keys'), list):
                if type(body.get('read')) is not bool: raise ValueError('invalid_read_state')
                req_keys=[k for k in body['keys'] if isinstance(k,str) and k][:500]
                if not req_keys: return {'ok':True,'updated':0}
                by_key={r['key']:r for r in wb.overview().get('activities',[]) if r.get('key')}
                values=wb.store.setting('rc52_activity_reads',{})
                updated=0
                for k in req_keys:
                    cur=by_key.get(k)
                    if cur is not None:
                        values[k]={'signature':cur['signature'],'read':body['read']}
                        updated+=1
                wb.store.set_setting('rc52_activity_reads',values)
                return {'ok':True,'updated':updated}
            current=next((r for r in wb.overview().get('activities',[]) if r['key']==key),None)
            if current is None: raise ValueError('activity_not_found')
            if name=='activity_read':
                if type(body.get('read')) is not bool: raise ValueError('invalid_read_state')
                values=wb.store.setting('rc52_activity_reads',{})
                values[key]={'signature':current['signature'],'read':body['read']}
                wb.store.set_setting('rc52_activity_reads',values)
            else:
                value=body.get('value')
                if value not in ('auto','important','normal'): raise ValueError('invalid_priority')
                values=wb.store.setting('rc52_activity_priorities',{})
                if value=='auto': values.pop(key,None)
                else: values[key]=value
                wb.store.set_setting('rc52_activity_priorities',values)
        elif name=='favorite_file':
            if type(body.get('favorite')) is not bool: raise ValueError('invalid_favorite')
            from local_files import Catalog
            from settings import canvas_url
            if not any(r['key']==key for r in Catalog(wb.root,canvas_url()).entries): raise ValueError('local_file_not_found')
            values=set(wb.store.setting('rc52_favorite_files',[]))
            if body['favorite']: values.add(key)
            else: values.discard(key)
            wb.store.set_setting('rc52_favorite_files',sorted(values))
        else: raise ValueError('unknown_action')
    return {'ok':True}
