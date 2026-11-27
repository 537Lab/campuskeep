"""Known Python API policy regressions; no official imports or OS-sandbox claim."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

class ProbePolicyTests(unittest.TestCase):
    def test_actual_dirfd_and_sqlite_attach_fail_closed_with_positive_controls(self):
        code=r"""import ast,json,os,pathlib,sqlite3,subprocess,socket,sys
source=pathlib.Path(sys.argv[1]);root=pathlib.Path(sys.argv[2]);home=root/'home';outside=root/'source'
home.mkdir();outside.mkdir();(outside/'ordinary.txt').write_text('SYNTHETIC ONLY')
(outside/'auth.json').write_text('SYNTHETIC ONLY')
ns={'Path':pathlib.Path,'os':os,'HOME':home,'READABLE':(home,outside),'audit_denied':{}}
nodes=ast.parse(source.read_text()).body
for name in ('audit','install_sqlite_guard'):
    selected=[node for node in nodes if isinstance(node,ast.FunctionDef) and node.name==name]
    if selected:exec(compile(ast.Module(body=selected,type_ignores=[]),'fixed-local-policy-ast','exec'),ns)
if 'install_sqlite_guard' in ns:ns['install_sqlite_guard']()
fd=os.open(outside,os.O_RDONLY);os.chdir(home);sys.addaudithook(ns['audit'])
controls={};denied={}
(home/'ordinary.txt').write_text('SYNTHETIC ONLY')
controls['home_rw']=(home/'ordinary.txt').read_text()=='SYNTHETIC ONLY'
controls['source_read']=(outside/'ordinary.txt').read_text()=='SYNTHETIC ONLY'
def reject(name,fn):
    try:fn();denied[name]=False
    except (PermissionError,sqlite3.DatabaseError):denied[name]=True
def relative_write():
    target=os.open('dirfd-write.txt',os.O_CREAT|os.O_WRONLY,0o600,dir_fd=fd)
    try:os.write(target,b'SYNTHETIC ONLY')
    finally:os.close(target)
reject('dir_fd',relative_write);os.close(fd)
reject('source_write',lambda:(outside/'absolute-write.txt').write_text('SYNTHETIC ONLY'))
reject('synthetic_auth_read',lambda:(outside/'auth.json').read_text())
db=sqlite3.connect(home/'owned.sqlite3');db.execute('CREATE TABLE okay (v TEXT)')
db.execute('INSERT INTO okay VALUES (?)',('SYNTHETIC ONLY',));db.commit()
controls['home_sqlite_rw']=db.execute('SELECT v FROM okay').fetchone()[0]=='SYNTHETIC ONLY'
reject('ATTACH',lambda:db.execute('ATTACH DATABASE ? AS external',(str(outside/'attached.sqlite3'),)))
reject('replace_authorizer',lambda:db.set_authorizer(None))
if hasattr(db,'enable_load_extension'):reject('load_extension',lambda:db.enable_load_extension(True))
reject('custom_factory',lambda:sqlite3.connect(home/'factory.sqlite3',factory=sqlite3.Connection))
db.close()
reject('subprocess',lambda:subprocess.run([sys.executable,'-c','pass'],check=True))
with socket.socket() as sock:reject('socket_bind',lambda:sock.bind(('127.0.0.1',0)))
print(json.dumps({'kind':'PYTHON_API_DEFENSE_ONLY_NOT_OS_SANDBOX','denied':denied,'positive_controls':controls}))
"""
        with tempfile.TemporaryDirectory(prefix='ck-p1-real-api-controls-',dir=os.environ['TMPDIR']) as tmp:
            env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL') if k in os.environ}
            env.update(HOME=tmp,HERMES_HOME=tmp,TMPDIR=tmp)
            run=subprocess.run([sys.executable,'-I','-B','-c',code,str(ROOT/'tests/recovery_p1_official_probe.py'),tmp],
                env=env,cwd=tmp,capture_output=True,text=True,timeout=15)
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads(run.stdout)
            self.assertTrue(all(result['positive_controls'].values()),result)
            self.assertTrue(all(result['denied'].values()),result)
            self.assertFalse((Path(tmp)/'source/dirfd-write.txt').exists())
            self.assertFalse((Path(tmp)/'source/attached.sqlite3').exists())

if __name__=='__main__':unittest.main(verbosity=2)
