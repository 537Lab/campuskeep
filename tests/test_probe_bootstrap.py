"""Synthetic isolated context without pre-existing collection authority."""
import copy, datetime as dt, json, os, sqlite3, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import probe_admission as probe
import test_probe_admission as fixture

class Bootstrap(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(dir='/private/tmp',prefix='isolated-bootstrap-');self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
  self.dbpath=self.root/'history.sqlite3'
  with sqlite3.connect(self.dbpath) as db:
   db.execute('CREATE TABLE protected_state(body TEXT)');db.execute('INSERT INTO protected_state VALUES(?)',('synthetic user state',))
  self.dbpath.chmod(0o600);self.private=self.root/'private';self.private.mkdir(mode=0o700);self.path=self.private/'probe.json';self.now=dt.datetime.now(dt.timezone.utc);self.e=fixture.evidence(self.now)
 def admit(self,e=None):
  self.path.write_text(json.dumps(self.e if e is None else e));self.path.chmod(0o600)
  return probe.admit_bootstrap(self.root,self.path,42,2,'https://canvas.example',self.now)
 def read(self,c=42,a=2,o='https://canvas.example',now=None):return probe.bootstrap_at_read(self.root,c,a,o,now or self.now)
 def test_no_collection_or_cached_principal_needed(self):
  with patch.object(probe,'canonical',side_effect=AssertionError('legacy read')),patch.object(probe,'completed_generation',side_effect=AssertionError('collection read')),patch.object(probe,'confirmation_at_read',side_effect=AssertionError('collection read')):
   self.assertEqual(self.admit()['status'],'VERIFIED');r=self.read()
  self.assertEqual(r['status'],'CURRENT');self.assertTrue(r['authoritative']);self.assertEqual(r['effective_due_at'],self.e['normalized']['due_at']);self.assertEqual(r['source_generation_id'],'isolated:'+self.e['probe_id'])
  for p in ('SOURCE_GENERATION.json','RUN_RESULT.json','raw','assistant_shared'):self.assertFalse((self.root/p).exists())
 def test_stale_collection_is_preserved_and_irrelevant(self):
  old=b'{"status":"partial_failure","id":"expired"}'
  for p in ('SOURCE_GENERATION.json','RUN_RESULT.json'):(self.root/p).write_bytes(old)
  self.admit();self.assertEqual(self.read()['status'],'CURRENT')
  for p in ('SOURCE_GENERATION.json','RUN_RESULT.json'):self.assertEqual((self.root/p).read_bytes(),old)
 def test_only_exact_seed_target_origin(self):
  self.admit()
  for args in ((43,2,'https://canvas.example'),(42,3,'https://canvas.example'),(42,2,'https://other.example')):self.assertFalse(self.read(*args)['authoritative'])
 def test_null_no_fallback(self):
  self.e['steps']['assignment']['raw']['due_at']=None;fixture.relink(self.e);self.admit();r=self.read();self.assertTrue(r['authoritative']);self.assertIsNone(r['effective_due_at']);self.assertEqual(r['normalized']['due_at_state'],'PRESENT_NULL')
 def test_independent_clock_expiry(self):
  self.admit();expiry=dt.datetime.fromisoformat(self.read()['expires_at']);self.assertTrue(self.read(now=expiry)['authoritative']);self.assertFalse(self.read(now=expiry+dt.timedelta(microseconds=1))['authoritative'])
 def test_reuse_rollback_history(self):
  self.admit();before=self.read();self.admit();self.e['steps']['assignment']['raw']['due_at']=None;fixture.relink(self.e)
  with self.assertRaisesRegex(ValueError,'probe_id_reuse'):self.admit()
  self.assertEqual(self.read(),before);self.e=fixture.evidence(self.now);self.admit()
  with sqlite3.connect(self.dbpath) as db:self.assertEqual(db.execute('SELECT count(*) FROM isolated_probe_contexts').fetchone()[0],2)
 def test_no_product_activation_or_user_state_change(self):
  self.admit()
  with sqlite3.connect(self.dbpath) as db:
   tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")};self.assertNotIn('probe_targets',tables);self.assertNotIn('probe_observations',tables);self.assertEqual(db.execute('SELECT body FROM protected_state').fetchone()[0],'synthetic user state')
  self.assertIsNone(probe.at_read(self.root,{'scope':'course_42','key':'course_42/assignments/2','kind':'assignments'},{},{},'https://canvas.example',self.now,{'status':'UNKNOWN'}))
 def test_rehash_cannot_bypass_validation(self):
  self.admit()
  with sqlite3.connect(self.dbpath) as db:
   r=json.loads(db.execute('SELECT body FROM isolated_probe_contexts').fetchone()[0]);r['evidence']['steps']['post_profile']['raw']['id']=902;fixture.relink(r['evidence']);db.execute('UPDATE isolated_probe_contexts SET body=?,hash=?',(probe.packed(r),probe.sha(r)))
  self.assertFalse(self.read()['authoritative'])
 def test_hash_tamper(self):
  self.admit()
  with sqlite3.connect(self.dbpath) as db:db.execute('UPDATE isolated_probe_contexts SET hash=?',('0'*64,))
  self.assertFalse(self.read()['authoritative'])
 def test_nonobject_invalid_ids(self):
  for v in ([],False,'x'):
   with self.assertRaises(ValueError):self.admit(v)
  self.assertFalse(self.read(a=True)['authoritative'])
 def test_unsafe_receipt_store(self):
  self.admit();self.path.chmod(0o644)
  with self.assertRaises(ValueError):probe.admit_bootstrap(self.root,self.path,42,2,'https://canvas.example',self.now)
  self.path.unlink();os.mkfifo(self.path,0o600)
  with self.assertRaises(ValueError):probe.admit_bootstrap(self.root,self.path,42,2,'https://canvas.example',self.now)
  self.dbpath.chmod(0o644);self.assertFalse(self.read()['authoritative'])
 def test_stale_receipt_no_write(self):
  before=self.dbpath.read_bytes();self.e=fixture.evidence(self.now-dt.timedelta(hours=7))
  with self.assertRaisesRegex(ValueError,'observation_stale'):self.admit()
  self.assertEqual(self.dbpath.read_bytes(),before)

def reject(name,change,relink=False):
 def test(self):
  before=self.dbpath.read_bytes();e=copy.deepcopy(self.e);change(e)
  if relink:fixture.relink(e)
  with self.assertRaises(ValueError):self.admit(e)
  self.assertEqual(self.dbpath.read_bytes(),before);self.assertFalse(self.read()['authoritative'])
 setattr(Bootstrap,'test_reject_'+name,test)
reject('403',lambda e:e['steps']['assignment']['pages'][0].update(status=403))
reject('404',lambda e:e['steps']['assignment']['pages'][0].update(status=404))
reject('post_identity',lambda e:e['steps']['post_profile']['raw'].update(id=902),True)
reject('seed_assignment',lambda e:e['steps']['assignment']['raw'].update(id=3),True)
reject('seed_course',lambda e:e['steps']['assignment']['raw'].update(course_id=43),True)
reject('other_user',lambda e:e['steps']['enrollments']['raw'][0].update(user_id=902),True)
reject('inactive',lambda e:e['steps']['enrollments']['raw'][0].update(enrollment_state='completed'),True)
reject('section_missing',lambda e:e['steps']['enrollments']['raw'][0].pop('course_section_id'),True)
reject('raw_hash',lambda e:e.update(raw_object_hash='0'*64))
reject('normalized_hash',lambda e:e.update(normalized_hash='0'*64))
reject('missing_due',lambda e:e['steps']['assignment']['raw'].pop('due_at'),True)
reject('naive_due',lambda e:e['steps']['assignment']['raw'].update(due_at='2026-10-08T12:00:00'),True)
reject('false_mode',lambda e:e['steps']['assignment']['params'].update(override_assignment_dates='false'))
reject('redirect',lambda e:e['steps']['assignment']['pages'][0].update(redirected=True))
reject('partial',lambda e:e['steps']['enrollments']['pages'][0].update(has_next=True))
reject('session',lambda e:e['steps']['post_profile'].update(session_ref='different'))
reject('generation',lambda e:e.update(source_generation_id='collection'))
if __name__=='__main__':unittest.main()
