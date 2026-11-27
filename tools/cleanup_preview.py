"""Bounded read-only inventory. Nothing is removed, moved, or unregistered."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
from settings import user_home
PRUNE={'.git','node_modules','.venv','__pycache__','data','raw','courses','recordings','private','secrets','.agents','.aws'}


def size(path):
    logical=allocated=0
    for base,dirs,files in os.walk(path,followlinks=False):
        dirs[:]=[d for d in dirs if not (Path(base)/d).is_symlink()]
        for name in files:
            p=Path(base)/name
            if p.is_symlink():continue
            try:s=p.stat();logical+=s.st_size;allocated+=getattr(s,'st_blocks',0)*512
            except OSError:pass
    return {'logical_bytes':logical,'allocated_bytes':allocated}


def git(path,*args):
    return subprocess.check_output(['git','-C',str(path),*args],text=True,stderr=subprocess.DEVNULL).strip()


def fidelity(app,info):
    service=app/'Contents/Resources/service'
    path=app/'Contents/Resources/ServiceManifest.json'
    if not service.is_dir() or not path.is_file():return 'EXTERNAL_OR_UNKNOWN'
    manifest=json.loads(path.read_text());commit=manifest.get('source_commit') or info.get('CampusKeepSourceCommit')
    if not commit:return 'UNKNOWN'
    try:tree=git(REPO,'ls-tree','-r',commit,'--','src')
    except subprocess.CalledProcessError:return 'COMMIT_NOT_IN_CURRENT_HISTORY'
    checked=0
    for row in tree.splitlines():
        metadata,name=row.split('\t',1)
        relative=Path(name).relative_to('src');target=service/relative
        if not target.is_file():return 'SOURCE_MISMATCH'
        content=target.read_bytes()
        blob=hashlib.sha1(b'blob '+str(len(content)).encode()+b'\0'+content).hexdigest()
        if blob!=metadata.split()[2]:return 'SOURCE_MISMATCH'
        checked+=1
    return 'SOURCE_MATCHES_COMMIT' if checked else 'UNKNOWN'


def inventory():
    home=user_home();roots=[home/'Documents/Codex',home/'Applications',home/'.codex/worktrees']
    apps=[];repos=[];snapshots=[]
    seen=set()
    for root in roots:
        if not root.is_dir():continue
        for base,dirs,files in os.walk(root,followlinks=False):
            folder=Path(base)
            dirs[:]=[d for d in dirs if d not in PRUNE and not (folder/d).is_symlink()]
            for name in list(dirs):
                if (name.startswith('CampusKeep') or name.startswith('CityU')) and (name.endswith('.app') or '.app.previous' in name):
                    path=folder/name;dirs.remove(name)
                    if str(path) in seen:continue
                    seen.add(str(path))
                    try:
                        info=plistlib.loads((path/'Contents/Info.plist').read_bytes())
                        manifest_file=path/'Contents/Resources/ServiceManifest.json'
                        manifest=json.loads(manifest_file.read_text()) if manifest_file.is_file() else {}
                        current=info.get('CampusKeepChannel') in ('beta','stable')
                        verified=fidelity(path,info)
                        role='CURRENT_CHANNEL' if current else 'HISTORICAL_RC' if ' RC' in name else 'INSTALLED_OR_LEGACY'
                        apps.append(dict(path=str(path),role=role,bundle_id=info.get('CFBundleIdentifier'),
                            commit=manifest.get('source_commit') or info.get('CampusKeepSourceCommit'),
                            data_binding=manifest.get('root'),fidelity=verified,**size(path),
                            decision='RETAIN',later_cleanup_candidate=role=='HISTORICAL_RC' and 'RC5.3.1' not in name,
                            reason='Preserve until data bindings and exact source archive are reviewed.'))
                    except (OSError,ValueError):apps.append(dict(path=str(path),role='UNREADABLE_RETAIN',decision='RETAIN',**size(path)))
                elif name.endswith('.app'):
                    dirs.remove(name)
            if (folder/'src/workbench_server.py').is_file():
                if (folder/'.git').exists():
                    try:
                        common=git(folder,'rev-parse','--path-format=absolute','--git-common-dir')
                        role='LEGACY_PUBLIC_RELEASE' if folder.name=='public-release' else 'NESTED_SOURCE_EXPORT' if folder.name=='campuskeep-public-source' else 'PRODUCT'
                        repos.append(dict(path=str(folder),role=role,common_dir=common,head=git(folder,'rev-parse','HEAD'),
                                          branch=git(folder,'branch','--show-current'),dirty=bool(git(folder,'status','--porcelain')),
                                          registered_worktrees=git(folder,'worktree','list','--porcelain'),**size(folder),decision='RETAIN'))
                    except subprocess.CalledProcessError:pass
                else:snapshots.append(dict(path=str(folder),reason='No independent Git identity; keep source/evidence snapshot.',**size(folder)))
    candidates=[a for a in apps if a.get('later_cleanup_candidate')]
    return dict(created_at=dt.datetime.now(dt.timezone.utc).isoformat(),read_only=True,deleted=0,moved=0,
                apps=apps,repositories=repos,source_snapshots=snapshots,app_count=len(apps),
                git_checkouts=len(repos),product_checkouts=sum(r['role']=='PRODUCT' for r in repos),legacy_checkouts=sum(r['role']=='LEGACY_PUBLIC_RELEASE' for r in repos),nested_source_exports=sum(r['role']=='NESTED_SOURCE_EXPORT' for r in repos),git_object_families=len({r['common_dir'] for r in repos}),
                app_logical_bytes=sum(a['logical_bytes'] for a in apps),
                candidate_app_bytes=sum(a['logical_bytes'] for a in candidates),
                exact_rebuild_candidate_bytes=sum(a['logical_bytes'] for a in candidates if a.get('fidelity')=='SOURCE_MATCHES_COMMIT'),
                estimates='Candidate pools only. APFS shared/exclusive blocks not measured. Data roots are never deletion candidates.')
