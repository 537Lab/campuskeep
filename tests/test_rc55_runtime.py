"""New legacy read capability, tested inside the actual offline audit process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO=Path(__file__).resolve().parents[1]

class LegacyReadBoundary(unittest.TestCase):
    def test_capability_only_admits_exact_readonly_sources(self):
        script=r'''
import os,sys,json,sqlite3
from pathlib import Path
from unittest.mock import patch
base=Path(sys.argv[1]);private=base/'beta';root=private/'data';root.mkdir(parents=True,mode=0o700);private.chmod(0o700)
config=private/'config.json';config.write_text(json.dumps({'data_root':str(root),'rc_offline':True}));config.chmod(0o600)
source=base/'old';source.mkdir();database=source/'workbench.sqlite3'
with sqlite3.connect(database) as db:db.execute('create table sentinel(value)');db.execute('insert into sentinel values(7)')
os.environ['CAMPUSKEEP_CONFIG']=str(config);sys.argv=['test','--root',str(root),'--offline-rc']
import rc_runtime
rc_runtime.activate()
def refused(fn):
 try:fn()
 except PermissionError:return True
 return False
assert refused(lambda:sqlite3.connect(str(database)))
with patch('legacy_import.allowed_source_paths',return_value=(source,)):
 with rc_runtime.legacy_source_read(source):
  with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True) as db:assert db.execute('select value from sentinel').fetchone()==(7,)
  assert refused(lambda:sqlite3.connect(str(database)))
  assert refused(lambda:sqlite3.connect(database.as_uri()+'?mode=rw',uri=True))
  assert refused(lambda:database.write_bytes(b'bad'))
 assert refused(lambda:sqlite3.connect(database.as_uri()+'?mode=ro',uri=True))
print('exact_readonly_capability_PASS')
'''
        with tempfile.TemporaryDirectory() as folder:
            env=dict(os.environ,PYTHONPATH=str(REPO/'src'),PYTHONDONTWRITEBYTECODE='1')
            result=subprocess.run([sys.executable,'-B','-c',script,str(Path(folder).resolve())],env=env,capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('exact_readonly_capability_PASS',result.stdout)

if __name__=='__main__':unittest.main()
