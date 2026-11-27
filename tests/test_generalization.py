"""Other-student acceptance through the actual paginated client and Store; synthetic only."""
import io,json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
import test_desktop_sync as base
from c1_live import DesktopReadClient
from desktop_files import DesktopFiles

COUNTS=(0,1,2,6,12,30)
NAMES=['现代艺术史','NURS2000 Nursing Practice','LAW-401 Constitutional Law','Field Ecology','音乐与社会','同名课程','同名课程','超长课程标题：'+('跨文化城市研究与公共政策 '*14)]

def courses(n):
 return [dict(id=830000+i,course_code=NAMES[i%len(NAMES)],name=NAMES[i%len(NAMES)],term={'id':i%3+1,'name':['2024 Fall','2026 Fall','2027 Spring'][i%3]},workflow_state='completed' if i%9==8 else 'available',enrollments=[{'enrollment_state':'active'}]) for i in range(n)]

class Generalization(unittest.TestCase):
 setUp=base.DesktopFlows.setUp
 tearDown=base.DesktopFlows.tearDown
 def client(self, catalog, fail=None, principal=42, post=42, bad_page=False):
  client=DesktopReadClient('https://canvas.example.invalid',budget=140,max_pages=50)
  calls=[];profile_reads=[0]
  class Response:
   status=200
   def __init__(self,url):
    self.url=url;self.headers={}
    if '/profile' in url:
     profile_reads[0]+=1;self.data={'id':principal if profile_reads[0]==1 else post}
    elif '/courses?' in url:
     page=int(url.rsplit('page=',1)[-1]) if '&page=' in url else 1
     if bad_page and page==2:raise OSError('later page unavailable')
     self.data=catalog[(page-1)*7:page*7]
     if page*7<len(catalog):self.headers['Link']=f'<https://canvas.example.invalid/api/v1/courses?per_page=20&opaque=course-list&page={page+1}>; rel="next"'
    else:
     cid=int(url.split('/courses/')[1].split('/')[0]);i=cid-830000
     if cid==fail:raise HTTPError(url,403,'denied',{},io.BytesIO())
     if '/assignments?' in url:
      form=['PDF','HTML','ZIP','Notebook'][i%4]
      self.data=[] if i%5==4 else [dict(id=1,course_id=cid,name=f'{form}成果 {i}',description=f'<p>Submit one {form} file. Include your explanation.</p>',due_at=None,submission_types=['online_upload'],allowed_extensions=[{'PDF':'pdf','HTML':'html','ZIP':'zip','Notebook':'ipynb'}[form]],html_url=f'https://canvas.example.invalid/courses/{cid}/assignments/1')]
     else:self.data=[] if i%3==2 else [dict(id=1,course_id=cid,title=f'老师公告 {i}',message='Please read the course material.')]
   def __enter__(self):return self
   def __exit__(self,*a):pass
   def geturl(self):return self.url
   def read(self,limit):return json.dumps(self.data).encode()
  def opened(request,timeout):calls.append(request.full_url);return Response(request.full_url)
  return client,calls,patch('c1_live.credentials.read_canvas',return_value='synthetic-only'),patch.object(client.opener,'open',side_effect=opened)
 def discover(self,catalog,**kw):
  client,calls,key,network=self.client(catalog,**kw)
  with key,network:self.sync.run_discovery(client)
  return calls
 def run_sync(self,catalog,**kw):
  client,calls,key,network=self.client(catalog,**kw)
  with key,network:self.sync.run('live',self.sync.selected(),client=client)
  return calls
 def test_empty_first_launch_uses_complete_product_projection(self):
  from rc_runtime import configure
  configure(self.wb)
  view=self.wb.overview()
  self.assertEqual(view['courses'],[])
  self.assertEqual(view['tasks'],[])

 def test_zero_one_two_six_twelve_thirty(self):
  metrics=[]
  for n in COUNTS:
   with self.subTest(courses=n):
    start=time.perf_counter();cat=courses(n);calls=self.discover(cat)
    self.assertEqual(len(self.sync.state()['course_catalog']),n)
    self.sync.select_courses({'courses':[c['id'] for c in cat]})
    if n:self.run_sync(cat)
    view=self.sync.project(self.wb.overview())
    self.assertEqual(len(view['courses']),n)
    expected=sum(i%5!=4 for i in range(n));self.assertEqual(len(view['tasks']),expected)
    self.assertEqual(len(view['announcements']),sum(i%3!=2 for i in range(n)))
    self.assertEqual(len({t['key'] for t in view['tasks']}),expected)
    metrics.append({'courses':n,'status':'PASS','tasks':expected,'discovery_pages':max(1,(n+6)//7),'seconds':round(time.perf_counter()-start,3)})
  out=os.environ.get('CAMPUSKEEP_GENERALIZATION_REPORT')
  if out:Path(out).write_text(json.dumps(metrics,indent=2))
 def test_new_account_has_no_inherited_courses_and_selection_survives_restart(self):
  self.assertEqual(self.sync.state()['course_scope'],[]);self.assertEqual(self.sync.state()['course_catalog'],[])
  self.discover(courses(12));self.assertEqual(self.sync.selected(),[])
  self.sync.select_courses({'courses':[830011]});self.run_sync(courses(12))
  self.assertEqual(self.sync.__class__(self.wb).selected(),[830011])
  view=self.sync.project(self.wb.overview());self.assertEqual(len(view['courses']),1)
  self.assertTrue(all(t['key'].startswith('course_830011/') for t in view['tasks']))
 def test_same_name_different_id_and_removed_course_keeps_personal_identity(self):
  cat=courses(8);cat[6]['course_code']=cat[5]['course_code'];self.discover(cat)
  self.sync.select_courses({'courses':[c['id'] for c in cat]});self.run_sync(cat)
  key='course_830006/assignments/1';self.wb.action({'action':'task','key':key,'patch':{'status':'doing','note':'Only course ID 830006'}})
  index=json.loads((self.root/'assistant_shared/STUDY_INDEX.json').read_text())
  paths=[c['entry_file'] for c in index['courses']]
  self.assertEqual(len(paths),len(set(paths)))
  for c in index['courses']:
   text=(self.root/'assistant_shared'/c['entry_file']).read_text()
   self.assertIn(c['scope'],c['entry_file'])
  self.sync.select_courses({'courses':[830005]})
  view=self.sync.project(self.wb.overview());self.assertEqual(len(view['courses']),1)
  self.assertEqual(self.wb.store.task_states()[key]['note'],'Only course ID 830006')
  self.sync.select_courses({'courses':[830006]});self.assertEqual(self.sync.project(self.wb.overview())['tasks'][0]['note'],'Only course ID 830006')
 def test_failure_retains_one_course_without_hiding_others(self):
  cat=courses(12);self.discover(cat);self.sync.select_courses({'courses':[c['id'] for c in cat]});self.run_sync(cat)
  self.run_sync(cat,fail=830001)
  self.assertEqual(self.sync.state()['status'],'partial');self.assertEqual(self.sync.state()['courses'],11)
  view=self.sync.project(self.wb.overview());self.assertEqual(len(view['courses']),12);self.assertEqual(len(view['tasks']),10)
 def test_partial_discovery_does_not_replace_catalog(self):
  self.discover(courses(12));prior=self.wb.store.setting('desktop_discovery')
  self.discover(courses(30),bad_page=True)
  self.assertEqual(self.sync.state()['status'],'failed');self.assertEqual(self.wb.store.setting('desktop_discovery'),prior)
 def test_account_change_rejected_before_write(self):
  self.discover(courses(2));prior=self.wb.store.setting('desktop_discovery')
  self.discover(courses(12),principal=99,post=99)
  self.assertEqual(self.sync.state()['status'],'failed');self.assertEqual(self.wb.store.setting('desktop_discovery'),prior)
  self.discover(courses(12),post=99);self.assertEqual(self.wb.store.setting('desktop_discovery'),prior)
 def test_manual_plan_uses_course_id_and_legacy_names_are_not_guessed(self):
  cat=courses(8);self.discover(cat);self.sync.select_courses({'courses':[c['id'] for c in cat]});self.run_sync(cat)
  key=self.wb.store.add_task({'title':'Personal art plan','course_scope':'course_830006'})
  self.assertEqual(self.wb.store.task_states()[key]['course_scope'],'course_830006')
  with self.assertRaisesRegex(ValueError,'invalid_course_scope'):
   self.wb.store.add_task({'title':'Invalid','course_scope':'course_1'})

 def test_thirty_course_manual_files_and_schedule_acceptance(self):
  from daily_driver import DailyDriver
  from types import SimpleNamespace
  cat=courses(30);self.discover(cat);ids=[c['id'] for c in cat];self.sync.select_courses({'courses':ids})
  with patch('threading.Thread.start'):
   self.sync.start({'mode':'live','courses':ids,'consent':True})
   self.sync.save({'status':'idle'})
   files=DesktopFiles(self.wb,self.sync);files.start({'courses':ids,'consent':True})
  idle=SimpleNamespace(state=lambda:{'status':'idle'})
  daily=DailyDriver(self.wb,self.sync,idle,idle)
  daily.configure({'mode':'launch','courses':ids,'interval':120,'consent':True})
  self.assertEqual(daily.preferences()['courses'],ids)
if __name__=='__main__':unittest.main()
