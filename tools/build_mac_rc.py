#!/usr/bin/env python3
"""Build a local, separately identified RC; never installs agents or production code."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import subprocess
import shutil
import importlib.util
from importlib import metadata

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO/'src'))
from build_native import build
from service_resources import resource_files, resource_digest

def unsafe_private_root(path):
    """RC private data must not need an interactive TCC grant or formal data.

    A first read under Desktop/Documents/Downloads/iCloud can block the spawned
    service behind a folder authorization it cannot answer, so readiness expires
    before the page loads. Application Support is the formal app's data root and
    is refused by the service's own write/read audit hook.
    """
    home = Path.home()
    protected = [home/'Desktop', home/'Documents', home/'Downloads',
                 home/'Library'/'Mobile Documents', Path('/Volumes'),
                 home/'Library'/'Application Support']
    target = Path(path).resolve()
    return any(target == p.resolve() or p.resolve() in target.parents for p in protected)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--private-root', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--sdk')
    p.add_argument('--port', type=int, default=18593, help='Separate RC2 candidate port')
    p.add_argument('--revision', choices=('1','1.1','2','3','3.2','4','4.1','5','5.1','5.2','5.3','5.3.1'), default='1')
    p0_python = '/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app/Contents/MacOS/Python'
    p.add_argument('--python', default=p0_python, help='P0 real interpreter image; do not bind a launcher shim')
    a = p.parse_args()
    private = Path(a.private_root).resolve(strict=True)
    if unsafe_private_root(private):
        raise ValueError('private_root_must_be_isolated')
    output = Path(a.output).absolute()
    expected_name = {'1': 'CampusKeep RC1.app', '1.1': 'CampusKeep RC1.1.app', '2': 'CampusKeep RC2.app', '3': 'CampusKeep RC3.app', '3.2': 'CampusKeep RC3-P2.app', '4': 'CampusKeep RC4.app', '4.1': 'CampusKeep RC4.1.app', '5': 'CampusKeep RC5.app', '5.1': 'CampusKeep RC5.1.app', '5.2': 'CampusKeep RC5.2.app', '5.3': 'CampusKeep RC5.3.app', '5.3.1': 'CampusKeep RC5.3.1.app'}[a.revision]
    if output.name != expected_name or output.exists():
        raise ValueError('new_rc_app_destination_required')
    config = private/'config.json'
    data = private/'data'
    if not json.loads(config.read_text()).get('rc_offline') or any(p.stat().st_mode & 0o077 for p in (private,config,data)):
        raise ValueError('private_offline_data_required')
    for name in ('logs', 'tmp', 'preferences', 'recordings'):
        (private / name).mkdir(mode=0o700, exist_ok=True)
    staging = private/'code-staging'
    if staging.exists():
        shutil.rmtree(staging)
    shutil.copytree(REPO/'src', staging, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    # The accepted PDF parser is pure Python. Seal it with the RC code while
    # retaining P0's native-compatible interpreter, rather than launching Codex's runtime.
    for name in ('pypdf', 'typing_extensions'):
        spec = importlib.util.find_spec(name)
        if spec is None or spec.origin is None:
            raise ValueError('existing_pdf_dependency_required_no_download')
        source = Path(spec.origin)
        if spec.submodule_search_locations is not None:
            shutil.copytree(source.parent, staging/name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        else:
            shutil.copy2(source, staging/(name+'.py'))
        distribution = metadata.distribution(name)
        licenses = [f for f in distribution.files or [] if '/licenses/' in str(f)]
        if not licenses:
            raise ValueError('dependency_license_required')
        for f in licenses:
            target = staging/'third_party'/(name+'-'+Path(f).name)
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(distribution.locate_file(f), target)
    (staging/'docs').mkdir(exist_ok=True)
    for name in ('setup.md','modules.md','features-and-dependencies.md','privacy.md'):
        shutil.copy2(REPO/'docs'/name, staging/'docs'/name)
    files = resource_files(staging)
    release = output/'Contents/Resources/service'
    python = Path(a.python).resolve(strict=True)
    digest = lambda value: hashlib.sha256(value).hexdigest()
    manifest = dict(version=1, python_executable=str(python), python_sha256=digest(python.read_bytes()),
        release_directory=str(release), files=files, code_resources_sha256=resource_digest(files),
        root=str(data), root_identity=digest(str(data).encode()), root_device=data.stat().st_dev,
        root_inode=data.stat().st_ino, config_path=str(config), config_identity=digest(str(config).encode()),
        server_sha256=files['workbench_server.py'], source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip())
    path = private/'rc-service-manifest.json'
    path.write_text(json.dumps(manifest, indent=2));path.chmod(0o600)
    build(output, a.sdk, path, offline_rc=True, service_source=staging, rc_revision=a.revision,
          manual_sync_rc=a.revision in ('2','3','3.2','4','4.1','5','5.1','5.2','5.3','5.3.1') and json.loads(config.read_text()).get('rc2_desktop') is True,
          rc2_port=a.port)
    print('RC_APP_BUILT='+str(output))

if __name__ == '__main__':main()
