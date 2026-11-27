"""Representative fictional Canvas-format objects -> actual portal projection.

固定虚构课程内容，不直接拼装最终 UI 卡片。
"""
import datetime as dt
import hashlib
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch


def seed(repo, root):
    data = json.loads((Path(repo)/'tests/fixtures/u2-course-content.json').read_text())
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.fromisoformat(data['clock'])
    stamp = data['clock']
    db = sqlite3.connect(root/'history.sqlite3')
    db.executescript('''
    CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,last_seen TEXT,first_missing TEXT,state TEXT,reason TEXT);
    CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);
    CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);
    CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);
    CREATE TABLE observation_times(run TEXT,scope TEXT,kind TEXT,observed_at TEXT);
    ''')
    def obj(scope, kind, body, seen=stamp):
        raw = json.dumps(body, sort_keys=True, ensure_ascii=False)
        db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',(scope,kind,str(body['id']),raw,hashlib.sha256(raw.encode()).hexdigest(),seen,None,'visible','offline_demo'))
        return raw
    for course in data['courses']:
        obj('account','known_courses',course)
    for family in ('announcements','assignments'):
        for item in data[family]:
            body = {k:v for k,v in item.items() if k not in ('course_id','case','read')}
            scope = 'course_'+str(item['course_id'])
            body['html_url']='https://canvas.example/courses/'+str(item['course_id'])+'/'+family+'/'+str(item['id'])
            body['published']=True
            raw = obj(scope,family,body,seen=None if item.get('case')=='empty_insufficient' else stamp)
            if family=='announcements' and item.get('case')!='empty_insufficient':
                observed = '2026-10-14T11:00:00+08:00' if item.get('posted_at') is None else item.get('posted_at',stamp)
                db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',(observed,scope,family,str(item['id']),'new',None,raw))
                db.execute('INSERT INTO observation_times VALUES(?,?,?,?)',(observed,scope,family,observed))
    for course in data['courses']:
        scope='course_'+str(course['id'])
        for family in ('announcements','assignments','files','folders'):
            db.execute('INSERT INTO endpoints VALUES(?,?,?,?,?)',(scope,family,'ok',stamp,stamp))
            db.execute('INSERT INTO observation_times VALUES(?,?,?,?)',(stamp,scope,family,stamp))
    content='虚构实验二字段说明：Student(id, name)；Enrollment(student_id, course_id)。\n'.encode()
    file_body={'id':201,'display_name':'实验二字段说明.txt','filename':'实验二字段说明.txt','updated_at':'2026-10-13T16:00:00+08:00','size':len(content),'folder_id':10}
    obj('course_1','files',file_body)
    obj('course_1','folders',{'id':10,'name':'实验资料','context_type':'Course','context_id':1,'parent_folder_id':None})
    from local_files import version
    revision=version(file_body)
    path=root/'courses/course_1/files/201'/revision/file_body['filename']
    path.parent.mkdir(parents=True);path.write_bytes(content)
    db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',('course_1','201',revision,str(path),hashlib.sha256(content).hexdigest()))
    db.commit();db.close()
    generation={'id':stamp,'at':stamp,'status':'success','verified':True,'valid_run_ids':[stamp]}
    for name in ('SOURCE_GENERATION','RUN_RESULT','LAST_COMPLETED_RUN'):
        (root/(name+'.json')).write_text(json.dumps(generation | {'source_generation_id':stamp}))
    from study_portal import build
    with patch('study_portal.now',return_value=now):
        build(root)
    from workbench_store import Store, epoch
    store=Store(root)
    for item in data['personal_tasks']:
        store.save_state('manual/'+item['id'],{'title':item['title'],'course':item['course'],'due_epoch':epoch(item['due_at']),'note':item['note'],'status':item['status'],'native_enabled':False,'source':''})
    store.edit_task('course_2/assignments/302',{'personal_due':epoch('2026-10-18T20:00:00+08:00'),'native_enabled':False})
    from change_feed import project
    seen=[]
    for item in data['announcements']:
        if item.get('read') is True:
            raw={k:v for k,v in item.items() if k not in ('course_id','case','read')};raw['html_url']='https://canvas.example/courses/'+str(item['course_id'])+'/announcements/'+str(item['id']);raw['published']=True
            row=project('course_'+str(item['course_id']),'announcements',str(item['id']),'new',{},raw)
            seen.append(row['id'])
    store.set_setting('seen_news',seen)
    return data
