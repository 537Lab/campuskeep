"""Disposable synced-file fixtures; all native opens mocked, no account access."""
import hashlib,io,json,os,sqlite3,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,Mock
_fixture=tempfile.TemporaryDirectory(prefix='campuskeep-local-files-config-')
_config=Path(_fixture.name)/'config.json';_config.write_text(json.dumps({'canvas_url':'https://canvas.invalid','timezone':'Asia/Hong_Kong','data_dir':_fixture.name,'courses':[]}))
_previous=os.environ.get('CAMPUSKEEP_CONFIG');os.environ['CAMPUSKEEP_CONFIG']=str(_config)
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src')]
from local_files import Catalog,version,opaque
from workbench_server import Workbench,Handler
if _previous is None:os.environ.pop('CAMPUSKEEP_CONFIG',None)
else:os.environ['CAMPUSKEEP_CONFIG']=_previous
class LocalFiles(unittest.TestCase):
 def setUp(self):
  self.env=patch.dict(os.environ,{'CAMPUSKEEP_CONFIG':str(_config)});self.env.start();self.addCleanup(self.env.stop)
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.origin='https://canvas.invalid'
  shared=self.root/'assistant_shared';shared.mkdir();(shared/'STUDY_INDEX.json').write_text(json.dumps({'items':[],'courses':[]}))
  self.db=sqlite3.connect(self.root/'history.sqlite3');self.addCleanup(self.db.close)
  self.db.executescript('CREATE TABLE objects(scope TEXT,kind TEXT,id TEXT,body TEXT,hash TEXT,last_seen TEXT,state TEXT,first_missing TEXT,reason TEXT);CREATE TABLE downloads(scope TEXT,id TEXT,version TEXT,path TEXT,hash TEXT);CREATE TABLE endpoints(scope TEXT,name TEXT,status TEXT,checked TEXT,last_success TEXT);CREATE TABLE changes(run TEXT,scope TEXT,kind TEXT,id TEXT,event TEXT,before TEXT,after TEXT);')
  self.body={'id':7,'filename':'Lab.zip','display_name':'Lab.zip','size':7,'updated_at':'2030-01-01T00:00:00Z'}
  self.revision=version(self.body);self.path=self.root/'courses/course_42/files/7'/self.revision/'Lab.zip';self.path.parent.mkdir(parents=True);self.path.write_bytes(b'fixture')
  self.object('course_42','files','7',self.body);self.download()
 def object(self,scope,kind,id,body,state='visible',seen='2030-01-01T00:00:00Z'):
  raw=json.dumps(body,ensure_ascii=False,sort_keys=True);self.db.execute('INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?)',(scope,kind,id,raw,hashlib.sha256(raw.encode()).hexdigest(),seen,state,None,'synthetic'));self.db.commit()
 def download(self,scope='course_42',id='7',revision=None,path=None):
  self.db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',(scope,id,revision or self.revision,str(path or self.path),hashlib.sha256(b'fixture').hexdigest()));self.db.commit()
 def catalog(self):return Catalog(self.root,self.origin)
 def test_all_file_types_and_exact_verified_copy(self):
  catalog=self.catalog();self.assertEqual(catalog.status,'READY');self.assertEqual(catalog.entries[0]['status'],'AVAILABLE');self.assertEqual(catalog.entries[0]['name'],'Lab.zip');self.assertEqual(catalog.resolve(catalog.entries[0]['key']),self.path)
 def test_catalog_does_not_hash_library(self):
  with patch('local_files.anchored_stream',side_effect=AssertionError('catalog must not read course bytes')):self.assertEqual(self.catalog().status,'READY')
 def test_changed_file_refuses_action(self):
  key=self.catalog().entries[0]['key'];self.path.write_bytes(b'changed');self.assertEqual(self.catalog().entries[0]['status'],'AVAILABLE')
  with self.assertRaisesRegex(ValueError,'local_file_changed'):self.catalog().resolve(key)
 def test_source_missing_retains_local_copy(self):
  self.db.execute("UPDATE objects SET state='missing'");self.db.commit();c=self.catalog();self.assertTrue(c.entries[0]['retained']);self.assertEqual(c.entries[0]['status'],'AVAILABLE')
 def test_missing_and_version_not_downloaded_distinct(self):
  self.path.unlink();self.assertEqual(self.catalog().entries[0]['status'],'MISSING_LOCAL');self.db.execute('DELETE FROM downloads');self.db.commit();self.assertEqual(self.catalog().entries[0]['status'],'VERSION_NOT_DOWNLOADED')
 def test_current_metadata_does_not_bind_old_download(self):
  body=dict(self.body,updated_at='2031-01-01T00:00:00Z');self.object('course_42','referenced_file_7','7',body,seen='2031-01-01T00:00:00Z');self.assertEqual(self.catalog().entries[0]['status'],'VERSION_NOT_DOWNLOADED')
 def test_same_time_conflicting_metadata_refuses(self):
  self.object('course_42','referenced_file_7','7',dict(self.body,filename='Other.zip'));c=self.catalog();self.assertEqual(c.entries[0]['status'],'AMBIGUOUS')
  with self.assertRaisesRegex(ValueError,'ambiguous'):c.resolve(c.entries[0]['key'])
 def test_matching_duplicate_metadata_deduplicates(self):
  self.object('course_42','referenced_file_7','7',self.body);self.assertEqual(len(self.catalog().entries),1);self.assertEqual(self.catalog().entries[0]['status'],'AVAILABLE')
 def bound(self,key):
  catalog=self.catalog();binding=catalog.source_bindings.get(key)
  return catalog.association(key,{'source_object_hash':binding[0],'source_last_seen':binding[1]} if binding else {})
 def test_references_join_exact_same_course_raw_html(self):
  html='<a href="/courses/42/files/7/download">Lab</a><a href="https://evil.invalid/courses/42/files/8">bad</a><a href="/courses/43/files/9">other</a>'
  self.object('course_42','assignments','2',{'id':2,'description':html});self.object('course_42','announcements','3',{'id':3,'message':html})
  for key in ('course_42/assignments/2','course_42/announcements/3'):
   mapping=self.bound(key);self.assertEqual(mapping['status'],'CURRENT_ATTACHMENTS');self.assertEqual([e['file_id'] for e in mapping['entries']],['7']);self.assertIn('historical event versions',mapping['note'])
 def test_no_filename_or_cross_course_or_group_item_guessing(self):
  self.object('course_43','assignments','2',{'id':2,'description':'Lab.zip /courses/42/files/7'});self.object('group_4','assignments','2',{'id':2,'description':'<a href="/courses/42/files/7">file</a>'})
  self.assertEqual(self.bound('course_43/assignments/2')['entries'],[]);self.assertEqual(self.bound('group_4/assignments/2')['entries'],[])
 def test_missing_reference_metadata_is_explicit(self):
  self.object('course_42','assignments','2',{'id':2,'description':'<a href="/courses/42/files/8">x</a>'});self.assertEqual(self.bound('course_42/assignments/2')['entries'][0]['status'],'VERSION_NOT_DOWNLOADED')
 def test_body_links_create_single_fetchable_identity_without_directory_metadata(self):
  body='<a title="HW.pdf" href="/courses/42/files/8/download" data-api-endpoint="https://canvas.invalid/api/v1/courses/42/files/8">HW.pdf</a>'
  self.object('course_42','assignments','2',{'id':2,'name':'Homework','description':body+body})
  self.object('course_42','announcements','3',{'id':3,'title':'Reminder','message':body})
  c=self.catalog();a=self.bound('course_42/assignments/2')['entries']
  self.assertEqual(len(a),1);self.assertEqual(a[0]['name'],'HW.pdf');self.assertRegex(a[0]['key'],r'^[a-f0-9]{64}$')
  self.assertEqual(a[0]['metadata_status'],'SOURCE_LINK_ONLY');self.assertEqual(a[0]['source'],self.origin+'/courses/42/files/8')
  self.assertEqual(len([e for e in c.entries if e['file_id']=='8']),1)
  self.assertEqual(len(a[0]['reference_sources']),2)
 def test_same_name_different_file_ids_and_courses_never_merge(self):
  self.object('course_42','assignments','2',{'id':2,'description':'<a href="/courses/42/files/8">HW.pdf</a><a href="/courses/42/files/9">HW.pdf</a><a href="https://evil.invalid/courses/42/files/10">HW.pdf</a>'})
  self.object('course_43','assignments','2',{'id':2,'description':'<a href="/courses/43/files/8">HW.pdf</a>'})
  rows=[e for e in self.catalog().entries if e['name']=='HW.pdf']
  self.assertEqual(len(rows),3);self.assertEqual(len({e['key'] for e in rows}),3)
 def test_path_symlink_hardlink_directory_fifo_and_escape_refuse(self):
  for kind in ('symlink','hardlink','directory','fifo'):
   with self.subTest(kind=kind):
    self.path.unlink();other=self.root/'other';other.write_bytes(b'fixture')
    if kind=='symlink':self.path.symlink_to(other)
    elif kind=='hardlink':os.link(other,self.path)
    elif kind=='directory':self.path.mkdir()
    else:os.mkfifo(self.path)
    self.assertEqual(self.catalog().entries[0]['status'],'UNSAFE_PATH')
    if kind=='directory':self.path.rmdir();self.path.write_bytes(b'fixture')
    else:self.path.unlink();self.path.write_bytes(b'fixture')
  for target in (self.root/'other',self.path.parent/'..'/self.path.parent.name/self.path.name,self.root/'courses/course_99/files/7'/self.revision/'Lab.zip'):
   self.db.execute('UPDATE downloads SET path=?',(str(target),));self.db.commit();self.assertEqual(self.catalog().entries[0]['status'],'UNSAFE_PATH')
 def test_db_symlink_hardlink_journal_and_drift_unavailable(self):
  with patch('local_files.history_snapshot',side_effect=ValueError('local_state_changed')):self.assertEqual(self.catalog().status,'UNAVAILABLE')
  journal=self.root/'history.sqlite3-journal';journal.write_bytes(b'busy');self.assertEqual(self.catalog().status,'UNAVAILABLE');journal.unlink()
  os.link(self.root/'history.sqlite3',self.root/'alias');self.assertEqual(self.catalog().status,'UNAVAILABLE')
 def test_live_committed_wal_is_read_from_disposable_copy(self):
  self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("UPDATE objects SET state='missing'");self.db.commit();self.assertTrue((self.root/'history.sqlite3-wal').is_file());catalog=self.catalog();self.assertEqual(catalog.status,'READY');self.assertTrue(catalog.entries[0]['retained'])
 def test_byte_drift_after_snapshot_refuses(self):
  import history_snapshot
  original=history_snapshot._digest;calls=0
  def drift(*args,**kw):
   nonlocal calls
   value=original(*args,**kw);calls+=1
   return value+b'drift' if calls==2 else value
  with patch('history_snapshot._digest',side_effect=drift):self.assertEqual(self.catalog().status,'UNAVAILABLE')
 def test_large_synced_file_streams_without_metadata_size_cap(self):
  self.db.execute('DELETE FROM objects');self.db.execute('DELETE FROM downloads');body=dict(self.body,size=65*1024*1024);revision=version(body);path=self.root/'courses/course_42/files/7'/revision/'Lab.zip';path.parent.mkdir(parents=True)
  with path.open('wb') as stream:stream.truncate(body['size'])
  digest=hashlib.sha256()
  with path.open('rb') as stream:
   for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
  self.object('course_42','files','7',body);self.db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)',('course_42','7',revision,str(path),digest.hexdigest()));self.db.commit();catalog=self.catalog();self.assertEqual(catalog.resolve(catalog.entries[0]['key']),path)
 def test_portal_projects_existing_open_close_without_authority(self):
  import study_portal
  self.object('account','known_courses','42',{'id':42,'course_code':'DEMO1001','name':'Synthetic','enrollments':[{'enrollment_state':'active'}]})
  self.object('course_42','assignments','2',{'id':2,'name':'Synthetic task','due_at':'2030-01-02T00:00:00Z','unlock_at':'2030-01-01T00:00:00Z','lock_at':'2030-01-03T00:00:00Z'})
  study_portal.build(self.root);items=json.loads((self.root/'assistant_shared/STUDY_INDEX.json').read_text())['items'];row=next(x for x in items if x['key']=='course_42/assignments/2');self.assertEqual(row['unlock_at'],'2030-01-01T00:00:00Z');self.assertEqual(row['lock_at'],'2030-01-03T00:00:00Z');self.assertFalse(row['deadline_authoritative']);self.assertEqual(row['source_last_seen'],'2030-01-01T00:00:00Z');self.assertEqual(row['source_object_hash'],self.catalog().source_bindings[row['key']][0])
 def test_no_canonical_sqlite_query(self):
  real=sqlite3.connect
  def connect(path,*a,**k):self.assertNotEqual(Path(path),self.root/'history.sqlite3');return real(path,*a,**k)
  with patch('local_files.sqlite3.connect',side_effect=connect):self.assertEqual(self.catalog().status,'READY')
 def test_old_or_changed_index_binding_refuses_even_same_plain_text(self):
  key='course_42/assignments/2';body={'id':2,'description':'<a href="/courses/42/files/7">Lab</a>'};self.object('course_42','assignments','2',body);catalog=self.catalog();binding=catalog.source_bindings[key]
  self.assertEqual(catalog.association(key)['status'],'UNAVAILABLE_MAPPING');self.assertEqual(catalog.association(key,{'source_object_hash':binding[0],'source_last_seen':binding[1]})['entries'][0]['file_id'],'7')
  changed=dict(body,description='<a href="/courses/42/files/8">Lab</a>');raw=json.dumps(changed,ensure_ascii=False,sort_keys=True);self.db.execute("UPDATE objects SET body=?,hash=? WHERE kind='assignments'",(raw,hashlib.sha256(raw.encode()).hexdigest()));self.db.commit();self.assertEqual(self.catalog().association(key,{'source_object_hash':binding[0],'source_last_seen':binding[1]})['status'],'UNAVAILABLE_MAPPING')
 def test_unrelated_path_prefix_cannot_associate(self):
  self.object('course_42','assignments','2',{'id':2,'description':'<a href="/unrelated/courses/42/files/7">bad</a>'});self.assertEqual(self.bound('course_42/assignments/2')['entries'],[])
 def test_malformed_sqlite_body_hash_and_schema_are_unavailable(self):
  for raw in ('123','[]','null'):
   self.db.execute('UPDATE objects SET body=?,hash=?',(raw,hashlib.sha256(raw.encode()).hexdigest()));self.db.commit();self.assertEqual(self.catalog().status,'UNAVAILABLE')
  self.db.execute('DROP TABLE downloads');self.db.commit();self.assertEqual(self.catalog().status,'UNAVAILABLE')
 def test_binding_deletion_during_hash_refuses(self):
  import local_files
  catalog=self.catalog();real=local_files.anchored_stream;changed=False
  class Reader:
   def __init__(this,stream):this.stream=stream
   def fileno(this):return this.stream.fileno()
   def read(this,n):
    nonlocal changed
    data=this.stream.read(n)
    if not changed:changed=True;self.db.execute('DELETE FROM downloads');self.db.commit()
    return data
   def close(this):this.stream.close()
  with patch('local_files.anchored_stream',side_effect=lambda path:Reader(real(path))):
   with self.assertRaisesRegex(ValueError,'changed'):catalog.resolve(catalog.entries[0]['key'])
 def test_verified_descriptor_survives_path_symlink_swap_without_serving_outside(self):
  catalog=self.catalog()
  with catalog.open_verified(catalog.entries[0]['key']) as verified:
   outside=self.root/'private.txt';outside.write_bytes(b'outside secret')
   def swap():self.path.rename(self.path.with_suffix('.old'));self.path.symlink_to(outside)
   handler=Handler.__new__(Handler);handler.headers={};handler.wfile=io.BytesIO();handler.send_response=Mock();handler.send_header=Mock();handler.end_headers=Mock(side_effect=swap);handler.stream(verified.path,attachment=True,verified=verified);self.assertEqual(handler.wfile.getvalue(),b'fixture');self.assertNotIn(b'outside',handler.wfile.getvalue())
 def test_parent_directory_swap_anchored_open_cannot_read_outside(self):
  import local_files
  real=os.open;swapped=False;outside=self.root/'private';outside.mkdir();(outside/'Lab.zip').write_bytes(b'outside secret')
  def swap(path,*args,**kw):
   nonlocal swapped
   if str(path)=='Lab.zip' and 'dir_fd' in kw and not swapped:
    swapped=True;parent=self.path.parent;parent.rename(parent.with_name(parent.name+'-old'));parent.symlink_to(outside,target_is_directory=True)
   return real(path,*args,**kw)
  with patch('local_files.os.open',side_effect=swap):
   with self.assertRaisesRegex(ValueError,'changed'):self.catalog().resolve(self.catalog().entries[0]['key'])
 def test_group_files_supported_without_group_refs(self):
  body=dict(self.body,id=8);revision=version(body);path=self.root/'courses/group_4/files/8'/revision/'Lab.zip';path.parent.mkdir(parents=True);path.write_bytes(b'fixture');self.object('group_4','files','8',body);self.download('group_4','8',revision,path);self.assertEqual(self.catalog().association('group_4/files/8')['entries'][0]['status'],'AVAILABLE')
 def workbench(self):return Workbench(self.root,self.root/'recordings','missing-native')
 def test_key_only_actions_hash_verify_and_mock_open(self):
  wb=self.workbench();key=self.catalog().entries[0]['key']
  with patch('workbench_server.subprocess.run',return_value=SimpleNamespace(returncode=0)) as native,patch('workbench_server.sys.platform','darwin'):
   wb.action({'action':'open_local_file','key':key});self.assertEqual(native.call_args.args[0],['/usr/bin/open',str(self.path)])
   wb.action({'action':'reveal_local_file','key':key});self.assertEqual(native.call_args.args[0],['/usr/bin/open','-R',str(self.path)])
   self.assertEqual(wb.action({'action':'copy_local_file','key':key})['path'],str(self.path));self.assertEqual(native.call_count,2)
   with self.assertRaisesRegex(ValueError,'invalid_action'):wb.action({'action':'open_local_file','key':key,'path':'/private/file'})
   with self.assertRaisesRegex(ValueError,'not_found'):wb.action({'action':'open_local_file','key':str(self.path)})
   self.path.write_bytes(b'changed')
   with self.assertRaisesRegex(ValueError,'changed'):wb.action({'action':'open_local_file','key':key})
   self.assertEqual(native.call_count,2)
 def test_invalid_legacy_kind_and_forged_deck_refuse_route(self):
  self.db.execute('DELETE FROM objects');self.db.execute('DELETE FROM downloads');self.body.update(filename='Lecture.pdf',display_name='Lecture.pdf');self.revision=version(self.body);self.path=self.root/'courses/course_42/files/7'/self.revision/'Lecture.pdf';self.path.parent.mkdir(parents=True);self.path.write_bytes(b'fixture');self.object('course_42','files','7',self.body);self.download()
  wb=self.workbench();shared=self.root/'assistant_shared';shared.mkdir(exist_ok=True);index=shared/'STUDY_INDEX.json';deck={'key':'course_42/7','version':self.revision,'path':str(self.path)};index.write_text(json.dumps({'decks':[deck]}));self.assertEqual(wb.file_path('deck',deck['key']),self.path)
  deck['path']=str(self.root/'private.txt');index.write_text(json.dumps({'decks':[deck]}))
  with self.assertRaisesRegex(ValueError,'unsafe'):wb.file_path('deck',deck['key'])
  with patch('workbench_server.subprocess.run') as native:
   with self.assertRaisesRegex(ValueError,'invalid_file_kind'):wb.action({'action':'open','kind':'forged','key':'x'})
   native.assert_not_called()
  handler=Handler.__new__(Handler);handler.path='/file?key=course_42%2F7';handler.headers={'Host':'localhost:18474'};handler.server=SimpleNamespace(wb=wb,server_port=18474);handler.reply=Mock();handler.stream=Mock();handler.do_GET();handler.stream.assert_not_called();self.assertEqual(handler.reply.call_args.args[0],400)
 def overview_without_recordings(self,wb):
  with patch.object(wb,'recordings_snapshot',return_value={'rows':[],'error':None,'state':'ready'}):return wb.overview()
 def test_corrupt_source_database_overview_retains_personal_tasks(self):
  wb=self.workbench();key=wb.store.add_task({'title':'My personal target'});self.db.close();(self.root/'history.sqlite3').write_bytes(b'not a SQLite database')
  overview=self.overview_without_recordings(wb);self.assertEqual(overview['local_files']['status'],'UNAVAILABLE');self.assertEqual(overview['news_status']['status'],'UNAVAILABLE');self.assertEqual(overview['news'],[]);self.assertTrue(any(t['key']==key for t in overview['tasks']));self.assertIn('not empty',overview['news_status']['note'])
 def test_available_source_news_can_be_empty(self):
  overview=self.overview_without_recordings(self.workbench());self.assertEqual(overview['news_status']['status'],'AVAILABLE');self.assertEqual(overview['news'],[]);self.assertEqual(overview['local_files']['status'],'READY')
 def test_overview_wal_and_canonical_files_are_untouched(self):
  self.db.execute('PRAGMA journal_mode=WAL');self.db.execute("UPDATE objects SET state='missing'");self.db.commit();wb=self.workbench()
  paths=[self.root/('history.sqlite3'+suffix) for suffix in ('','-wal','-shm')]
  def capture():return [(p.read_bytes(),p.stat().st_ino,p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ctime_ns) for p in paths]
  before=capture();real=sqlite3.connect
  def connect(path,*args,**kw):
   self.assertNotIn(str(self.root/'history.sqlite3'),str(path));return real(path,*args,**kw)
  with patch('sqlite3.connect',side_effect=connect):overview=self.overview_without_recordings(wb)
  self.assertEqual(overview['local_files']['status'],'READY');self.assertEqual(overview['news_status']['status'],'AVAILABLE');self.assertEqual(capture(),before)
 def test_news_snapshot_drift_returns_unavailable(self):
  import history_snapshot
  real=history_snapshot._digest;calls=0
  def read(*args,**kw):
   nonlocal calls
   value=real(*args,**kw);calls+=1
   return value+b'drift' if calls==2 else value
  with patch('history_snapshot._digest',side_effect=read):overview=self.overview_without_recordings(self.workbench())
  self.assertEqual(overview['news_status']['status'],'UNAVAILABLE');self.assertIn('not empty',overview['news_status']['note'])
 def test_same_process_corruption_with_unchanged_run_retains_historical_news(self):
  import datetime as dt
  at=dt.datetime.now(dt.timezone.utc).isoformat();(self.root/'LAST_COMPLETED_RUN.json').write_text(json.dumps({'at':at}));self.db.execute('INSERT INTO changes VALUES(?,?,?,?,?,?,?)',(at,'course_42','files','7','new',None,json.dumps(self.body)));self.db.commit();wb=self.workbench();before=self.overview_without_recordings(wb);self.assertEqual(before['news_status']['status'],'AVAILABLE');self.assertEqual(len(before['news']),1)
  self.db.close();(self.root/'history.sqlite3').write_bytes(b'corrupt same-process fixture');key=wb.store.add_task({'title':'New goal after source corruption'});after=self.overview_without_recordings(wb);self.assertEqual(after['news_status']['status'],'UNAVAILABLE');self.assertEqual(after['local_files']['status'],'UNAVAILABLE');self.assertEqual(len(after['news']),1);self.assertEqual(after['news'][0]['id'],before['news'][0]['id']);self.assertTrue(any(t['key']==key for t in after['tasks']));self.assertEqual(json.loads((self.root/'LAST_COMPLETED_RUN.json').read_text())['at'],at)
 def test_unreadable_index_preserves_personal_state_and_independent_catalog(self):
  index=self.root/'assistant_shared/STUDY_INDEX.json';wb=self.workbench();key=wb.store.add_task({'title':'Intact personal task'})
  cases=[None,'corrupt JSON',[],{}, {'items':123}, {'items':[],'courses':123}, {'items':[{'kind':'assignments','title':'Missing identity'}]}, {'items':[],'source_health':'bad'}, {'items':[],'decks':[123]}, {'items':[],'courses':[{'course':123}]}, {'items':[],'source_health':[{'scope':[]}]}, {'items':[{'key':'course_1/assignments/2','kind':'assignments','title':'Malformed enrollment','enrollments':123}]}]
  for value in cases:
   with self.subTest(value=value):
    if value is None:index.unlink(missing_ok=True)
    elif isinstance(value,str):index.write_text(value)
    else:index.write_text(json.dumps(value))
    overview=self.overview_without_recordings(wb);self.assertEqual(overview['source_index_status']['status'],'UNAVAILABLE');self.assertEqual(overview['local_files']['status'],'READY');self.assertEqual(overview['candidates'],[]);self.assertTrue(any(t['key']==key for t in overview['tasks']));self.assertEqual(overview['news_status']['status'],'UNAVAILABLE');wb.store.edit_task(key,{'note':'Personal state editable'});self.assertEqual(next(t for t in wb.store.tasks() if t['key']==key)['note'],'Personal state editable')
  added=wb.store.add_task({'title':'Added with unreadable source'});self.assertTrue(any(t['key']==added for t in self.overview_without_recordings(wb)['tasks']))
 def test_minimal_legacy_index_is_local_scope_not_completeness(self):
  (self.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps({'items':[]}));overview=self.overview_without_recordings(self.workbench());self.assertEqual(overview['source_index_status']['status'],'AVAILABLE');self.assertEqual(overview['source_index_status']['scope'],'LOCAL_INDEX_RECORDS_ONLY');self.assertIn('no global completeness',overview['source_index_status']['note'])
 def test_unavailable_catalog_mapping_only_for_recognized_sources(self):
  with patch('local_files.history_snapshot',side_effect=ValueError('unavailable')):catalog=self.catalog()
  self.assertEqual(catalog.association('manual/a')['status'],'NO_EXACT_REFERENCES');self.assertEqual(catalog.association('unbound')['status'],'NO_EXACT_REFERENCES');self.assertEqual(catalog.association('course_42/assignments/2')['status'],'UNAVAILABLE');self.assertEqual(catalog.association('group_4/files/8')['status'],'UNAVAILABLE')
 def test_handler_sqlite_failure_has_safe_error_shape(self):
  handler=Handler.__new__(Handler);handler.path='/api/state';handler.headers={'Host':'localhost:18474'};handler.server=SimpleNamespace(wb=SimpleNamespace(overview=Mock(side_effect=sqlite3.DatabaseError('/private/secret database contents'))),server_port=18474);handler.reply=Mock();handler.do_GET();self.assertEqual(handler.reply.call_args.args,(400,{'error':'local_source_unavailable'}))
 def test_action_route_requires_token_and_origin(self):
  handler=Handler.__new__(Handler);handler.path='/api/action';handler.headers={'Host':'localhost:18474','Origin':'https://evil.invalid','X-Canvas-Study-Token':'wrong'};handler.server=SimpleNamespace(wb=self.workbench(),server_port=18474);handler.reply=Mock();handler.do_POST();self.assertEqual(handler.reply.call_args.args[0],403)
if __name__=='__main__':unittest.main()
