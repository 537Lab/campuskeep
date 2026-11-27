"""Synthetic navigation evidence only; no installed data, network or native actions."""
import hashlib,json,os,unittest
from unittest.mock import patch
import test_local_files as fixtures
from local_files import Catalog,folder_key,MAX_FOLDER_DEPTH,MAX_FOLDER_LABEL

class FileNavigation(unittest.TestCase):
 setUp=fixtures.LocalFiles.setUp
 object=fixtures.LocalFiles.object
 download=fixtures.LocalFiles.download
 catalog=fixtures.LocalFiles.catalog
 def folder(self,fid,parent=None,scope='course_42',**extra):
  body={'id':fid,'context_type':'Course' if scope.startswith('course_') else 'Group','context_id':int(scope.split('_')[1]),'name':'Folder '+str(fid),'parent_folder_id':parent}
  body.update(extra);self.object(scope,'folders',str(fid),body)
 def file_folder(self,fid):
  body=dict(self.body,folder_id=fid);raw=json.dumps(body,ensure_ascii=False,sort_keys=True)
  self.db.execute("UPDATE objects SET body=?,hash=? WHERE kind='files'",(raw,hashlib.sha256(raw.encode()).hexdigest()));self.db.commit()
 def association(self,**extra):
  key='course_42/assignments/2';item={'key':key,'scope':'course_42','course_id':'42','course':'Untrusted display label'};item.update(extra)
  return self.catalog().association(key,item)
 def test_verified_graph_preserves_source_hierarchy_and_file_open(self):
  self.folder(10,name='<svg/onload=attack>');self.folder(11,10);self.file_folder(11)
  catalog=self.catalog();entry=catalog.entries[0];folders={f['key']:f for f in catalog.view()['folders']}
  self.assertEqual(entry['folder_key'],folder_key('course_42','11'));self.assertEqual(entry['folder_status'],'VERIFIED')
  self.assertEqual(folders[entry['folder_key']]['parent_key'],folder_key('course_42','10'));self.assertEqual(folders[folder_key('course_42','10')]['name'],'<svg/onload=attack>')
  self.assertEqual(catalog.resolve(entry['key']),self.path)
  with self.assertRaisesRegex(ValueError,'not_found'):catalog.resolve(entry['folder_key'])
 def test_no_managed_path_or_filename_guessing(self):
  entry=self.catalog().entries[0];self.assertEqual(entry['folder_status'],'UNKNOWN');self.assertEqual(self.catalog().folders[0]['status'],'UNKNOWN')
  self.assertNotIn(str(self.path),json.dumps(self.catalog().view()))
 def test_same_id_other_course_cannot_supply_parent_or_membership(self):
  self.folder(10,scope='course_43');self.folder(11,10);self.file_folder(11)
  self.assertEqual(self.catalog().entries[0]['folder_status'],'UNKNOWN')
  self.file_folder(10);self.assertEqual(self.catalog().entries[0]['folder_status'],'UNKNOWN')
 def test_cycle_and_descendants_unknown(self):
  self.folder(10,11);self.folder(11,10);self.folder(12,11);self.file_folder(12)
  c=self.catalog();self.assertEqual(c.entries[0]['folder_status'],'UNKNOWN');self.assertTrue(all(f['status']=='UNKNOWN' for f in c.folders))
 def test_missing_conflict_and_scope_mismatch_unknown(self):
  for label,rows in [('missing',[(10,99,{})]),('conflict',[(10,None,{}),(10,None,{'name':'Conflict'})]),('mismatch',[(10,None,{'context_id':43})]),('type',[(10,None,{'context_type':'Group'})]),('direct',[(10,None,{'course_id':43})])]:
   with self.subTest(label=label):
    self.db.execute("DELETE FROM objects WHERE kind='folders'");self.db.commit()
    for fid,parent,extra in rows:self.folder(fid,parent,**extra)
    self.file_folder(10);self.assertEqual(self.catalog().entries[0]['folder_status'],'UNKNOWN')
 def test_file_metadata_folder_conflict_unknown_and_open_rejected(self):
  self.folder(10);self.folder(11);self.file_folder(10);self.object('course_42','referenced_file_7','7',dict(self.body,folder_id=11))
  c=self.catalog();self.assertEqual(c.entries[0]['folder_status'],'UNKNOWN');self.assertEqual(c.entries[0]['status'],'AMBIGUOUS')
  with self.assertRaisesRegex(ValueError,'ambiguous'):c.resolve(c.entries[0]['key'])
 def test_latest_verified_file_metadata_controls_folder(self):
  self.folder(10);self.folder(11);self.file_folder(10)
  self.object('course_42','referenced_file_7','7',dict(self.body,folder_id=11),seen='2031-01-01T00:00:00Z')
  self.assertEqual(self.catalog().entries[0]['folder_key'],folder_key('course_42','11'))
 def test_group_graph_separate_without_course_fallback(self):
  self.folder(10,scope='group_4');self.assertEqual(self.catalog().folders[0]['scope'],'group_4')
  mapping=self.catalog().association('group_4/assignments/2',{'key':'group_4/assignments/2','course_id':42});self.assertIsNone(mapping['course_scope'])
 def test_depth_and_label_bounds(self):
  for fid in range(1,MAX_FOLDER_DEPTH+2):self.folder(fid,fid-1 if fid>1 else None,name='X'*1000)
  self.file_folder(MAX_FOLDER_DEPTH+1);c=self.catalog();self.assertEqual(c.entries[0]['folder_status'],'UNKNOWN');self.assertTrue(all(len(f['name'])<=MAX_FOLDER_LABEL for f in c.folders))
 def test_missing_hash_binding_keeps_unknown_with_exact_course_fallback(self):
  self.object('course_42','assignments','2',{'id':2,'description':'<a href="/courses/42/files/7">Lab</a>'})
  mapping=self.association();self.assertEqual(mapping['status'],'UNAVAILABLE_MAPPING');self.assertEqual(mapping['entries'],[]);self.assertEqual(mapping['course_scope'],'course_42')
  binding=self.catalog().source_bindings['course_42/assignments/2']
  self.assertEqual(self.association(source_object_hash=binding[0],source_last_seen=binding[1])['status'],'CURRENT_ATTACHMENTS')
  self.assertEqual(self.association(source_object_hash='0'*64,source_last_seen=binding[1])['status'],'UNAVAILABLE_MAPPING')
 def test_fallback_conflicts_manual_and_absent_identity_refused(self):
  for extra in ({'course_id':43},{'scope':'course_43'},{'key':'course_43/assignments/2'},{'source_key':'manual/a'}):
   with self.subTest(extra=extra):self.assertIsNone(self.association(**extra)['course_scope'])
  for key,item in [('manual/a',{'course':'course_42'}),('course_42/assignments/2',None),('course_42/assignments/2',{'course':'DEMO'}),('group_4/files/7',{'key':'group_4/files/7'})]:
   self.assertIsNone(self.catalog().association(key,item)['course_scope'])
 def test_conflicting_item_identity_refuses_even_matching_hash(self):
  self.object('course_42','assignments','2',{'id':2,'description':'<a href="/courses/42/files/7">Lab</a>'});binding=self.catalog().source_bindings['course_42/assignments/2']
  result=self.association(source_object_hash=binding[0],source_last_seen=binding[1],scope='course_43');self.assertEqual(result['status'],'UNAVAILABLE_MAPPING');self.assertEqual(result['entries'],[])
 def test_folder_hash_corruption_catalog_unavailable(self):
  self.folder(10);self.db.execute("UPDATE objects SET hash=? WHERE kind='folders'",('0'*64,));self.db.commit();self.assertEqual(self.catalog().status,'UNAVAILABLE')
 def test_symlink_and_hash_open_rejections_remain(self):
  self.folder(10);self.file_folder(10);key=self.catalog().entries[0]['key'];self.path.write_bytes(b'changed')
  with self.assertRaisesRegex(ValueError,'changed'):self.catalog().resolve(key)
  self.path.unlink();outside=self.root/'outside';outside.write_bytes(b'fixture');self.path.symlink_to(outside);self.assertEqual(self.catalog().entries[0]['status'],'UNSAFE_PATH')
 def test_bounded_folder_rows_use_existing_limits(self):
  self.folder(10)
  with patch('local_files.MAX_CATALOG_RECORDS',1):self.assertEqual(self.catalog().status,'UNAVAILABLE')

if __name__=='__main__':unittest.main()
