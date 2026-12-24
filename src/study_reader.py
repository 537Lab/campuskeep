"""Offline reading center; derived reports only. No network, credentials or LLM."""
import datetime as dt, html, json, re, sqlite3, os, sys, hashlib, tempfile
from pathlib import Path
from settings import timezone
TZ=timezone()
def stamp(v):
    if not v:return '未提供'
    try:return dt.datetime.fromisoformat(v.replace('Z','+00:00')).astimezone(TZ).strftime('%Y-%m-%d %H:%M')
    except (ValueError,TypeError):return str(v)
from study_portal import plain, file_objects
def safe(v):return re.sub(r'[^\w.() -]','_',str(v))[:140].rstrip(' .') or '_'
def write(p,text):
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=p.parent,prefix=p.name+'.',suffix='.tmp',delete=False) as f:
        f.write(text);tmp=Path(f.name)
    try:os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
def load(p):
    try:return json.loads(p.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {}
def build(root):
    root=Path(root);out=root/'阅读中心';out.mkdir(exist_ok=True)
    c=sqlite3.connect((root/'history.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)
    try:
        c.execute('BEGIN')
        objs=[dict(zip(['scope','kind','id','body','last_seen','first_missing','state','reason'],r)) for r in c.execute('SELECT scope,kind,id,body,last_seen,first_missing,state,reason FROM objects')]
        for r in objs:r['body']=json.loads(r['body'])
        names={r['id']:r['body'].get('course_code',r['id']) for r in objs if r['scope']=='account' and r['kind']=='known_courses'}
        memberships={r['id']:r for r in objs if r['scope']=='account' and r['kind']=='known_courses'}
        group_map={}
        for r in objs:
            if (r['scope']=='account' and r['kind']=='groups') or (r['scope'].startswith('group_') and r['kind']=='group'):
                group_map.setdefault(r['id'],{}).update({k:v for k,v in r['body'].items() if v is not None})
        def course_id(scope):return str(group_map.get(scope[6:],{}).get('course_id') or '') if scope.startswith('group_') else scope.removeprefix('course_')
        def label(r):return names.get(course_id(r['scope']),r['scope'])+(' · '+group_map.get(r['scope'][6:],{}).get('name',r['scope']) if r['scope'].startswith('group_') else '')
        def state(r):
            m=memberships.get(course_id(r['scope']),{})
            b=m.get('body',{});term=b.get('term') or {}
            return '学期='+str(term.get('name','unknown'))+'；课程状态='+str(b.get('workflow_state','unknown'))+'；选课状态='+','.join(str(e.get('enrollment_state',e.get('type','unknown'))) for e in b.get('enrollments',[]))+'；资源状态='+r['state']+'；课程发现状态='+m.get('state','unknown')+'；最近看到='+stamp(r['last_seen'])+'；首次缺失='+stamp(r['first_missing'])+'；原因='+str(r['reason'])
        eps=c.execute('SELECT scope,name,status,checked,last_success FROM endpoints').fetchall()
        run=load(root/'RUN_RESULT.json');cloud=load(root/'CLOUD_RESULT.json');schedule=load(root/'SCHEDULE_STATE.json');retry=load(root/'RETRY_STATE.json')
        from study_portal import (endpoint_freshness, completed_source_generation,
                                  generation_observations, endpoint_confirmation,
                                  submission_label)
        endpoints={(s,k):{'scope':s,'name':k,'status':st,'checked':ch,'last_success':ok}
                   for s,k,st,ch,ok in eps}
        source_generation=completed_source_generation(root)
        observations=generation_observations(c,source_generation)
        def confirm(scope,kind,last_seen):
            return endpoint_confirmation(scope,kind,last_seen,endpoints,observations,source_generation)
        stale=[(s,k,endpoint_freshness(dict(status=st,checked=ch,last_success=ok))) for s,k,st,ch,ok in eps if k in ('announcements','assignments','files')]
        attention=[(s,k,f) for s,k,f in stale if f['warning']]
        head='生成时间（配置的本地时区）: '+stamp(dt.datetime.now(dt.timezone.utc).isoformat())+'\n数据来自最近本地同步，并非实时 Canvas。失败时保留旧副本；发布时间、截止时间与同步时间不同。\n'
        write(out/'00先看这里.txt',head+'''\n日常入口：在本机打开 http://127.0.0.1:18474/ 查看待办、公告原文、课程资料和课堂时间轴。原生 macOS 应用与苹果提醒事项需要另行构建和授权；安装源码本身不代表这些功能已启用。\n下列文本为本地阅读副本；课程文件目录内可打开原文件。Canvas 链接需登录学校账号。\n01重要通知：按关键词筛选的候选，并非完整通知。\n02全部公告：按发布时间倒序。\n03作业与截止日期：未来、过去、无日期分组；含提交状态及来源确认信息。\n04最近变化：最近同步记录的变化，不等于全部未读。\n05同步健康：失败接口及最后成功时间。\n06文件索引：文件创建/修改时间、状态及当前版本路径。\n课程文件：按课程浏览保留版本；名称含版本编号，不能按文件夹排序判断最新版。\n\n同步与联网：安装并启用 macOS 定时任务后，默认 08:00—24:00 每两小时检查一次，每分钟做轻量补检查；睡眠或关机期间不会获取新数据。醒来联网后需检查最近同步状态。\n查看课程原文需核对资源状态、所属学期；旧课程和历史文件有意保留。若另外启用云桥与 ChatGPT 连接，应从云端 GPT_START_HERE.md 核对原文和来源时间；云端不包含本地完整历史与小组成员名单。邮件是独立的可选来源，本阅读中心不自动读取或合并邮箱。不要编辑这些派生摘要，下一轮会重建。\n''')
        announcements=[r for r in objs if r['kind']=='announcements'];announcements.sort(key=lambda r:r['body'].get('posted_at') or r['body'].get('created_at') or '',reverse=True)
        allparts=[];important=[]
        for r in announcements:
            b=r['body'];text=f"\n{'='*55}\n{label(r)} | {b.get('title','')}\n发布时间: {stamp(b.get('posted_at') or b.get('created_at'))}；计划发布时间: {stamp(b.get('delayed_post_at'))}\n{state(r)}\n{b.get('html_url','')}\n{plain(b.get('message'))}\n"
            allparts.append(text)
            if re.search(r'deadline|due|assignment|exam|quiz|cancel|reschedul|venue|room|group|submission|mandatory|截止|作业|考试|取消|分组|必修|地点',b.get('title','')+' '+plain(b.get('message')),re.I):important.append(text)
        write(out/'01重要通知.txt',head+'关键词筛选候选；仍须查看全部公告，规则可能漏判。过去通知保留，注意日期。\n'+''.join(important))
        write(out/'02全部公告.txt',head+''.join(allparts))
        groups={'未来日期记录（适用性未核实）':[],'过去日期记录（不代表个人逾期）':[],'未提供截止时间':[]};today=dt.datetime.now(dt.timezone.utc)
        for r in objs:
            if r['kind']!='assignments':continue
            b=r['body'];due=b.get('due_at');cat='未提供截止时间'
            if due:
                try:cat='未来日期记录（适用性未核实）' if dt.datetime.fromisoformat(due.replace('Z','+00:00'))>=today else '过去日期记录（不代表个人逾期）'
                except ValueError:pass
            assignment_confirmation=confirm(r['scope'],'assignments',r['last_seen'])
            record=next((x for x in objs if x['scope']==r['scope'] and x['kind']=='submission_'+r['id']),None)
            nested=b.get('submission') or {}
            if record:
                sub=record['body'];sub_confirmation=confirm(r['scope'],'submission_'+r['id'],record['last_seen'])
            else:
                sub=nested;sub_confirmation=confirm(r['scope'],'submission_'+r['id'],None)
            if sub_confirmation.get('status')!='current' and nested and assignment_confirmation.get('status')=='current':
                sub=nested;sub_confirmation=dict(assignment_confirmation,endpoint='assignments',reason='submission_in_current_assignment_response')
            submission_text=submission_label(sub,sub_confirmation)
            due_confirmation=('本轮观察到 Canvas 日期记录；个人适用性 UNKNOWN' if assignment_confirmation.get('status')=='current'
                              else '上次同步的 Canvas 日期记录；本轮未确认来源')
            assessment_lines=[]
            if b.get('all_dates') is not None:
                assessment_lines.append('Canvas 原始 all_dates（个人/小组适用性未核实）: '+json.dumps(b['all_dates'],ensure_ascii=False))
            if b.get('overrides') is not None:
                assessment_lines.append('Canvas 原始 overrides（适用对象未核实）: '+json.dumps(b['overrides'],ensure_ascii=False))
            groups[cat].append((due or '9999',f"\n{label(r)} | {b.get('name','')}\nDDL（配置的本地时区）: {stamp(due)}；{due_confirmation}；仍需核对是否适用于当前账户、section 或 group。开放: {stamp(b.get('unlock_at'))}；锁定: {stamp(b.get('lock_at'))}\n提交状态: {submission_text}；提交时间: {stamp(sub.get('submitted_at'))}\n"+'\n'.join(assessment_lines)+('\n' if assessment_lines else '')+f"{state(r)}\n{b.get('html_url','')}\n{plain(b.get('description'))}\n"))
        write(out/'03作业与截止日期.txt',head+'due_at 是 Canvas 日期记录（authority=false），个人账户、section 或 group override 的适用性未核实；all_dates 与 overrides 原始值会保留。提交状态只有与本轮完成的 Canvas 来源观察匹配时才标为本轮确认，否则标为上次同步记录或本轮未确认。过去截止不代表漏交；无日期不代表无任务。\n'+''.join('\n### '+k+'\n'+''.join(t for _,t in sorted(v)) for k,v in groups.items()))
        write(out/'04最近变化.txt',head+((root/'LATEST_CHANGES.txt').read_text(encoding="utf-8") if (root/'LATEST_CHANGES.txt').exists() else '尚无已完成同步的变更摘要；不能据此认定无变化。'))
        health=head+'本轮: '+str(run.get('status','unknown'))+'；结果记录时间: '+stamp(run.get('at'))+'\n云桥: '+str(cloud.get('status','unknown'))+'；时间: '+stamp(cloud.get('at'))+'\n状态文件/课程接口各自时间独立；cloud config.status 是历史配置，不能当作当前成功。\n\n失败接口（403/404 不能证明删除）：\n'+ '\n'.join(f'{s} | {k} | {st} | 本轮标记 {stamp(ch)} | 最后成功 {stamp(ok)}' for s,k,st,ch,ok in eps if st!='ok')
        health+='\n\n调度状态: '+str(schedule.get('state','unknown'))+'；原因: '+str(schedule.get('reason') or '无')+'\n下一次重试: '+stamp(retry.get('retry_at'))+'（合盖期间暂停；开盖后补检查）\ndeferred 是正常暂停；failed / partial_failure 需要查看实际原因。\n'
        health+='\n\n公告/作业/文件时效提醒（成功记录超过 6 小时也会列出）：\n'+'\n'.join(s+' | '+k+' | '+f['status']+' | 最后成功 '+stamp(f['last_success'])+' | '+str(f['warning']) for s,k,f in attention)
        write(out/'05同步健康.txt',health)
        maintenance=Path(__file__).parent/'SYSTEM_MAINTENANCE.md'
        if maintenance.is_file():write(out/'09同步与GPT维护.md',maintenance.read_text(encoding="utf-8"))
        index=[]
        for r in sorted(file_objects(objs),key=lambda r:r['body'].get('updated_at') or '',reverse=True):
            b=r['body'];version=hashlib.sha256(json.dumps({k:b.get(k) for k in ['id','updated_at','modified_at','size','filename']},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            row=c.execute('SELECT path FROM downloads WHERE scope=? AND id=? AND version=?',(r['scope'],r['id'],version)).fetchone()
            index.append(f"\n{label(r)} | {b.get('display_name',b.get('filename',''))}\n创建: {stamp(b.get('created_at'))}；更新: {stamp(b.get('updated_at'))}（不是公告发布时间）\n{state(r)}\n数据接口: {r['kind']}\n当前元数据版本文件: {row[0] if row else '未下载或版本不可用；不能用历史版冒充'}\n")
        write(out/'06文件索引.txt',head+''.join(index))
        links=out.resolve()/'课程文件';links.mkdir(exist_ok=True)
        for scope,fid,ver,path in c.execute('SELECT scope,id,version,path FROM downloads'):
            p=Path(path)
            if not p.is_file():continue
            folder=links/safe(names.get(course_id(scope),scope))
            link=folder/(safe(p.stem)+'__'+safe(fid)+'__'+safe(ver[:12])+(safe(p.suffix) if p.suffix else ''))
            if link.is_symlink() or links not in link.resolve().parents:continue
            folder.mkdir(exist_ok=True)
            if not link.exists():
                try:link.symlink_to(p)
                except OSError:
                    if sys.platform!='win32':raise
    finally:c.close()
    from study_portal import build as portal_build
    portal_build(root)
    return out
if __name__=='__main__':print(build(Path(__file__).resolve().parent.parent/'data'))
