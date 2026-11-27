#!/usr/bin/env python3
"""Separate RC2 cache copy; preserves source and personal progress."""
import json,os,shutil,sqlite3
from pathlib import Path
os.umask(0o077)
import argparse
p=argparse.ArgumentParser(description='Create a separate RC2 desktop cache from an existing RC cache. No Canvas requests.')
p.add_argument('--source',required=True)
p.add_argument('--root',required=True)
a=p.parse_args()
source=Path(a.source).expanduser().resolve(strict=True)
target=Path(a.root).expanduser().absolute()
from build_mac_rc import unsafe_private_root
if target.exists() or target.resolve()!=target or unsafe_private_root(target):raise ValueError('new_isolated_root_required')
if not __import__('json').loads((source/'config.json').read_text()).get('rc_offline'):raise ValueError('rc_source_required')
target.mkdir(mode=0o700)
for name in ('data','preferences','recordings'):
 src=source/name
 if src.exists():shutil.copytree(src,target/name,ignore=shutil.ignore_patterns('*.sqlite3','*.sqlite3-*','*.lock'))
 else:(target/name).mkdir(exist_ok=True)
for src in (source/'data').rglob('*.sqlite3'):
 dst=target/src.relative_to(source);dst.parent.mkdir(parents=True,exist_ok=True)
 before={str(p):p.stat().st_mtime_ns for p in (src,Path(str(src)+'-wal')) if p.exists()}
 raw=src.read_bytes();dst.write_bytes(raw)
 wal=Path(str(src)+'-wal')
 if wal.exists():Path(str(dst)+'-wal').write_bytes(wal.read_bytes())
 assert before=={str(p):p.stat().st_mtime_ns for p in (src,wal) if p.exists()}, 'source changed during copy'
 with sqlite3.connect(dst) as b:
  for table, in b.execute("select name from sqlite_master where type='table'").fetchall():
   for col in b.execute('pragma table_info("'+table+'")').fetchall():
    if col[2].upper() in ('TEXT',''):
     name=col[1];b.execute('update "'+table+'" set "'+name+'"=replace("'+name+'",?,?) where typeof("'+name+'")="text" and instr("'+name+'",?)>0',(str(source),str(target),str(source)))
  assert b.execute('pragma integrity_check').fetchone()[0]=='ok'
for p in (target/'data').rglob('*.json'):
 text=p.read_text();p.write_text(text.replace(str(source),str(target)))
cfg={k:v for k,v in json.loads((source/'config.json').read_text()).items() if k in ('canvas_url','timezone','cloud_adapter','rc_offline')};cfg['cloud_adapter']={'type':'disabled'};cfg.update(data_root=str(target/'data'),recordings_root=str(target/'recordings'),rc2_desktop=True)
(target/'config.json').write_text(json.dumps(cfg))
for name in ('logs','tmp'):(target/name).mkdir(mode=0o700)
for p in [target,*target.rglob('*')]:p.chmod(0o700 if p.is_dir() else 0o600)
print('RC2 candidate private cache prepared; original cache unchanged')
