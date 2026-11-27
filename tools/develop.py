#!/usr/bin/env python3
"""Repeatable local builds and upgrades. Never promotes to the installed App."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import uuid

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO/'src'))
from app_channels import CHANNELS, channel_root
from settings import user_home
from service_resources import resource_files, resource_digest

SERVICE_DOCS = ('setup.md', 'modules.md', 'features-and-dependencies.md', 'privacy.md')
BUILD_INPUTS = ('src', 'macos', 'config/channels.json', 'build_native.py', 'install.py',
                'tools/develop.py', 'tools/bundle_python.py', 'config/python-runtime.json', 'campuskeep-dev') + tuple('docs/'+name for name in SERVICE_DOCS)


def git(*args):
    return subprocess.check_output(['git', *args], cwd=REPO, text=True).strip()


def committed_tree(commit, *paths):
    """Read the captured Git tree, including modes, without local ignored files."""
    raw=subprocess.check_output(['git','ls-tree','-r','-z',commit,'--',*paths],cwd=REPO)
    entries={}
    for entry in raw.split(b'\0'):
        if not entry:continue
        details,name=entry.split(b'\t',1)
        mode,kind,oid=details.decode('ascii').split()
        if kind!='blob' or mode not in ('100644','100755'):
            raise ValueError('build_input_not_a_regular_file:'+os.fsdecode(name))
        entries[os.fsdecode(name)]=(mode,oid)
    return entries


def committed_bytes(oid):
    return subprocess.check_output(['git','cat-file','blob',oid],cwd=REPO)


def stage_service_sources(commit, service):
    service=Path(service)
    entries=committed_tree(commit,'src',*('docs/'+name for name in SERVICE_DOCS))
    sources={}
    for name,(mode,oid) in entries.items():
        if name.startswith('src/'):
            relative=name[len('src/'):]
            if '__pycache__' in Path(relative).parts or relative.endswith('.pyc'):
                raise ValueError('committed_bytecode_not_a_build_input:'+name)
        else:
            relative=name
        data=committed_bytes(oid)
        target=service/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data);target.chmod(int(mode,8)&0o777)
        if name.startswith('src/'):sources[relative]=hashlib.sha256(data).hexdigest()
    if not sources:raise ValueError('committed_source_missing')
    for name in SERVICE_DOCS:
        if 'docs/'+name not in entries:raise ValueError('committed_service_document_missing:'+name)
    return sources


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def channel_config(channel):
    value=json.loads((REPO/'config/channels.json').read_text())['channels'][channel]
    frozen=CHANNELS[channel]
    if any(value[k]!=frozen[k] for k in ('name','bundle_id','scheme')) or value['data_directory']!=frozen['directory']:
        raise ValueError('frozen_channel_identity_changed')
    return value


def app_path(channel):
    return REPO/'dist'/channel/(CHANNELS[channel]['name']+'.app')


@contextlib.contextmanager
def replacement_lease(channel):
    root=channel_root(channel)/'data'
    handles=[]
    try:
        paths=[root.parent.parent/('.'+root.parent.name+'.channel.lock'),root/'.native-application.lock',root/'.workbench-writer.lock']
        for path in paths:
            if not path.exists(): continue
            handle=path.open('rb');handles.append(handle)
            try: fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise RuntimeError('channel_running_close_before_replacement') from None
        yield
    finally:
        for handle in handles: handle.close()


def dependency_python():
    """Use an installed build dependency; never downloads packages implicitly."""
    configured=os.environ.get('CAMPUSKEEP_DEPENDENCY_PYTHON')
    if configured is None:
        if importlib.util.find_spec('pypdf'):
            return sys.executable
        candidates=[user_home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3']
    else:
        candidates=[Path(configured)] if configured else []
    for executable in candidates:
        if executable.is_file():
            try:
                check=subprocess.run([str(executable),'-B','-c','import pypdf,typing_extensions'],capture_output=True)
            except OSError:
                if configured is None: raise
                break
            if check.returncode==0: return str(executable)
    raise RuntimeError('pypdf_build_dependency_missing_set_CAMPUSKEEP_DEPENDENCY_PYTHON')


def vendor_dependencies(staging):
    executable=dependency_python()
    script="""import importlib.util,json,importlib.metadata as m
out={}
for name in ('pypdf','typing_extensions'):
 s=importlib.util.find_spec(name);d=m.distribution(name)
 out[name]={'path':s.origin,'package':s.submodule_search_locations is not None,'version':d.version,'licenses':[str(d.locate_file(f)) for f in d.files or [] if '/licenses/' in str(f)]}
print(json.dumps(out))
"""
    packages=json.loads(subprocess.check_output([executable,'-B','-c',script],text=True))
    for name,package in packages.items():
        source=Path(package['path'])
        if package['package']: shutil.copytree(source.parent,staging/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        else: shutil.copy2(source,staging/(name+'.py'))
        if not package['licenses']:raise ValueError('dependency_license_missing')
        for license_path in package['licenses']:
            target=staging/'third_party'/(name+'-'+Path(license_path).name)
            target.parent.mkdir(exist_ok=True);shutil.copy2(license_path,target)
    return {name:package['version'] for name,package in packages.items()}


def verify_app(path):
    path=Path(path).resolve(strict=True)
    info=plistlib.loads((path/'Contents/Info.plist').read_bytes())
    channel=info.get('CampusKeepChannel')
    if channel not in CHANNELS:raise ValueError('not_a_managed_channel_build')
    profile=channel_config(channel)
    if info['CFBundleIdentifier']!=profile['bundle_id']:raise ValueError('bundle_channel_mismatch')
    resources=path/'Contents/Resources'
    manifest=json.loads((resources/'ServiceManifest.json').read_text())
    metadata=json.loads((resources/'BuildInfo.json').read_text())
    files=resource_files(resources/'service')
    if manifest['version']!=2 or manifest['release_directory']!='service':raise ValueError('relocatable_manifest_required')
    if files!=manifest['files'] or resource_digest(files)!=manifest['code_resources_sha256']:raise ValueError('resource_inventory_mismatch')
    if metadata['commit']!=manifest['source_commit'] or metadata['commit']!=info['CampusKeepSourceCommit']:raise ValueError('source_commit_mismatch')
    if metadata!=json.loads((resources/'service/build-info.json').read_text()):raise ValueError('build_metadata_mismatch')
    for name in ('web/index.html','web/app.js','web/app.css','web/command-palette.js','web/favicon.svg','workbench_server.py','pypdf/__init__.py','typing_extensions.py'):
        if name not in files:raise ValueError('required_resource_missing:'+name)
    source_files=metadata['source_files']
    committed_sources=committed_tree(metadata['commit'],'src')
    if set(source_files)!={name[len('src/'):] for name in committed_sources}:
        raise ValueError('committed_source_inventory_mismatch')
    for relative,digest in source_files.items():
        packaged=resources/'service'/relative
        if hashlib.sha256(packaged.read_bytes()).hexdigest()!=digest:raise ValueError('packaged_source_mismatch:'+relative)
        # Git objects prove which committed bytes produced the App, even after edits.
        expected=committed_bytes(committed_sources['src/'+relative][1])
        if hashlib.sha256(expected).hexdigest()!=digest:raise ValueError('committed_source_mismatch:'+relative)
    subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(path)],check=True,capture_output=True)
    runtime = None
    if not manifest['python_executable'].startswith('/'):
        from tools.bundle_python import verify
        executable, runtime = verify(resources)
        if str(executable.relative_to(resources)) != manifest['python_executable'] or hashlib.sha256(executable.read_bytes()).hexdigest()!=manifest['python_sha256']:
            raise ValueError('runtime_manifest_mismatch')
    return dict(ok=True,app=str(path),channel=channel,bundle_id=info['CFBundleIdentifier'],version=metadata['version'],
                commit=metadata['commit'],source_files=len(source_files),resources=len(files),signature='ad-hoc verified',
                data_root=str(channel_root(channel)/'data'),relocatable=runtime is not None,
                standalone_runtime=runtime is not None,python_version=runtime['version'] if runtime else 'external-historical')


def build(channel='beta',sdk=None,python=None):
    if sys.platform!='darwin':raise ValueError('native_build_requires_macos')
    if git('status','--porcelain','--untracked-files=normal'):raise ValueError('commit_changes_before_build')
    if python is not None:raise ValueError('external_python_not_supported_use_pinned_bundled_runtime')
    profile=channel_config(channel)
    commit=git('rev-parse','HEAD')
    stamp=dt.datetime.now(dt.timezone.utc)
    config=json.loads((REPO/'config/channels.json').read_text())
    destination=app_path(channel)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.build-',dir=destination.parent) as tmp:
        tmp=Path(tmp);service=tmp/'service'
        source_files=stage_service_sources(commit,service)
        dependencies=vendor_dependencies(service)
        metadata=dict(version=config['version'],build_number=stamp.strftime('%Y%m%d%H%M%S'),commit=commit,
                      branch=git('branch','--show-current'),channel=channel,built_at=stamp.isoformat(),
                      dependencies=dependencies,source_files=source_files,notification_delivery=False,notification_capability=bool(profile.get('notifications')))
        (service/'build-info.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2))
        files=resource_files(service)
        # build_native replaces these fields with the signed bundled runtime digest.
        manifest=dict(version=2,python_executable='python/bin/python3.13',python_sha256='',
                      release_directory='service',files=files,code_resources_sha256=resource_digest(files),root='',root_identity='',
                      root_device=0,root_inode=0,config_path='',config_identity='',server_sha256=files['workbench_server.py'],source_commit=commit)
        manifest_path=tmp/'manifest.json';manifest_path.write_text(json.dumps(manifest,indent=2))
        candidate=tmp/destination.name
        from build_native import build as native_build
        native_build(candidate,sdk,manifest_path,offline_rc=True,service_source=service,channel_profile=profile,build_metadata=metadata)
        verified=verify_app(candidate)
        with replacement_lease(channel):
            previous=destination.parent/'previous'/destination.name
            previous.parent.mkdir(exist_ok=True)
            if destination.exists():
                existing=verify_app(destination)
                if existing['channel']!=channel:raise ValueError('replacement_channel_mismatch')
                if previous.exists():
                    if verify_app(previous)['channel']!=channel:raise ValueError('previous_channel_mismatch')
                    archive=destination.parent/'archive'/(stamp.strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8])
                    archive.mkdir(parents=True)
                    previous.rename(archive/previous.name)
                destination.rename(previous)
            try: candidate.rename(destination)
            except BaseException:
                if previous.exists() and not destination.exists():previous.rename(destination)
                raise
        result=verify_app(destination)
        (destination.parent/'build-receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
        return result


def release_check(channel):
    result=verify_app(app_path(channel))
    head=git('rev-parse','HEAD')
    changes=subprocess.check_output(['git','diff','--name-only','-z',result['commit'],head,'--',*BUILD_INPUTS],cwd=REPO)
    changed=[os.fsdecode(name) for name in changes.split(b'\0') if name]
    result.update(working_tree_clean=not bool(git('status','--porcelain')),installed=False,
                  promotion_requires_user=True,public_distribution='not_signed_or_notarized',
                  head_commit=head,commit_matches_head=result['commit']==head,
                  source_matches_head=not changed,changed_build_inputs=changed)
    return result


def install_preview(channel):
    result=verify_app(app_path(channel))
    target=user_home()/'Applications'/(CHANNELS[channel]['name']+'.app')
    result.update(target=str(target),target_exists=target.exists(),applied=False,
                  steps=['Quit the destination channel.', 'Back up and verify its data with data_lifecycle.py.',
                         'Keep the prior App for rollback. Copy this verified build only after user promotion.',
                         'Use the same channel root. Never point stable and beta at one writable data directory.'])
    return result


def rollback_beta(apply=False):
    current=app_path('beta');previous=current.parent/'previous'/current.name
    before,after=verify_app(current),verify_app(previous)
    plan=dict(applied=False,channel='beta',from_commit=before['commit'],to_commit=after['commit'],
              data_action='unchanged; restore a compatible snapshot separately when required')
    if not apply:return plan
    import sqlite3
    for name in ('history','workbench'):
        path=channel_root('beta')/'data'/(name+'.sqlite3')
        if path.exists():
            from urllib.parse import quote
            with contextlib.closing(sqlite3.connect('file:'+quote(str(path))+'?mode=ro',uri=True)) as db:
                if db.execute('PRAGMA user_version').fetchone()[0]>1:raise ValueError('restore_compatible_data_before_app_rollback')
    with replacement_lease('beta'):
        swap=current.parent/('.app-swap-'+uuid.uuid4().hex)
        current.rename(swap)
        try:
            previous.rename(current)
            swap.rename(previous)
        except BaseException:
            if current.exists() and not previous.exists() and swap.exists():current.rename(previous)
            if swap.exists() and not current.exists():swap.rename(current)
            raise
    return dict(plan,applied=True,active=verify_app(current))


def smoke(channel):
    import urllib.request
    result=verify_app(app_path(channel))
    runtime=json.loads((channel_root(channel)/'logs/runtime.json').read_text())
    process_visibility='visible'
    try:os.kill(runtime['pid'],0)
    except PermissionError:process_visibility='restricted; service identity checked below'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def read(path):
        with opener.open('http://127.0.0.1:'+str(runtime['port'])+path,timeout=30) as response:return json.load(response)
    identity=read('/api/identity')
    manifest=json.loads((app_path(channel)/'Contents/Resources/ServiceManifest.json').read_text())
    if identity['code_resources_sha256']!=manifest['code_resources_sha256'] or identity['root_identity']!=runtime['root_identity']:
        raise ValueError('running_service_does_not_match_build')
    state=read('/api/state')
    result.update(courses=len(state.get('courses',[])),canvas_tasks=sum(t.get('kind')=='canvas' for t in state.get('tasks',[])),
                  total_tasks=len(state.get('tasks',[])),announcements=sum(n.get('kind')=='announcements' for n in state.get('news',[])),
                  auto_sync=state.get('auto_sync',{}).get('mode'),ai=state.get('ai_settings',{}).get('enabled'),
                  cached_files=sum(f.get('status')=='AVAILABLE' for f in state.get('local_files',{}).get('entries',[])),
                  running_port=runtime['port'],process_visibility=process_visibility,native_visual_acceptance='separate')
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=('build-beta','build-stable','run-beta','test-smoke','verify','release-check','install-preview','rollback-beta','cleanup-preview'))
    parser.add_argument('--channel',choices=('beta','stable'),default='beta')
    parser.add_argument('--app');parser.add_argument('--sdk');parser.add_argument('--python');parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    if args.command.startswith('build-'):result=build(args.command.split('-')[1],args.sdk,args.python)
    elif args.command=='run-beta':
        result=verify_app(app_path('beta'));subprocess.run(['/usr/bin/open',str(app_path('beta'))],check=True)
        result['launch_requested']=True
    elif args.command=='verify':result=verify_app(args.app or app_path(args.channel))
    elif args.command=='test-smoke':result=smoke(args.channel)
    elif args.command=='release-check':result=release_check(args.channel)
    elif args.command=='install-preview':result=install_preview(args.channel)
    elif args.command=='rollback-beta':result=rollback_beta(args.apply)
    else:
        from cleanup_preview import inventory
        result=inventory()
    emit(result)


if __name__=='__main__':
    try:main()
    except (OSError,ValueError,RuntimeError,subprocess.CalledProcessError) as error:
        emit({'ok':False,'error':str(error)});sys.exit(1)
