"""Pinned, relocatable Apple Silicon Python for the native App. / 随 App 封装的运行时。

Only the build may fetch the pinned archive; App startup never downloads anything.
The upstream Python/third-party licenses remain in the install-only distribution.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import urllib.error

REPO = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inventory(root):
    root = Path(root)
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError('runtime_symlink_not_permitted')
        if path.is_file():
            result[path.relative_to(root).as_posix()] = digest(path)
    return result


def closure(root):
    """Reject non-system absolute libraries and unresolved Mach-O relative loads."""
    root = Path(root).resolve()
    binary_paths = []
    for path in root.rglob('*'):
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            magic = stream.read(4)
        if magic in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe'):
            binary_paths.append(path)
    executable_dir = root / 'bin'
    for path in binary_paths:
        libraries = subprocess.check_output(['/usr/bin/otool', '-L', str(path)], text=True).splitlines()[1:]
        commands = subprocess.check_output(['/usr/bin/otool', '-l', str(path)], text=True).splitlines()
        rpaths = []
        install_names = set()
        for index, line in enumerate(commands):
            if line.strip() == 'cmd LC_RPATH':
                rpaths.append(commands[index+2].strip().split(' (offset')[0].removeprefix('path '))
            if line.strip() == 'cmd LC_ID_DYLIB':
                install_names.add(commands[index+2].strip().split(' (offset')[0].removeprefix('name '))
        def expand(value):
            return value.replace('@loader_path', str(path.parent)).replace('@executable_path', str(executable_dir))
        for line in libraries:
            dependency = line.strip().split(' (compatibility')[0]
            if dependency in install_names:
                continue
            if dependency.startswith(('/System/Library/', '/usr/lib/')):
                continue
            if dependency.startswith('@rpath/'):
                candidates = [Path(expand(r)) / dependency[len('@rpath/'):] for r in rpaths]
            else:
                candidates = [Path(expand(dependency))]
            if not any(p.exists() and p.resolve().is_relative_to(root) for p in candidates):
                raise ValueError('runtime_external_library:' + str(path.relative_to(root)) + ':' + dependency)
    if not binary_paths:
        raise ValueError('runtime_macho_missing')
    return len(binary_paths)


def prepare(destination, archive=None):
    spec = json.loads((REPO / 'config/python-runtime.json').read_text())
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError('runtime_destination_exists')
    # The cache is a build artifact, never an installed/runtime dependency.
    cache = REPO.parent / '.cache/campuskeep-python'
    cache.mkdir(parents=True, exist_ok=True)
    archive = Path(archive or os.environ.get('CAMPUSKEEP_PYTHON_ARCHIVE') or cache / spec['archive'])
    if not archive.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as temporary:
            pending = Path(temporary.name)
        try:
            for index, url in enumerate((spec['url'], spec['api_url'])):
                try:
                    request = urllib.request.Request(url, headers={'Accept': 'application/octet-stream'})
                    with urllib.request.urlopen(request, timeout=20 if index == 0 else 60) as response, pending.open('wb') as output:
                        shutil.copyfileobj(response, output)
                    break
                except (OSError, urllib.error.URLError):
                    if index == 1:
                        raise
            if digest(pending) != spec['sha256']:
                raise ValueError('runtime_archive_digest_mismatch')
            pending.replace(archive)
        finally:
            pending.unlink(missing_ok=True)
    if digest(archive) != spec['sha256']:
        raise ValueError('runtime_archive_digest_mismatch')
    with tempfile.TemporaryDirectory(prefix='campuskeep-python-') as temporary:
        with tarfile.open(archive, 'r:gz') as source:
            for member in source.getmembers():
                relative = Path(member.name)
                if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] != 'python':
                    raise ValueError('runtime_archive_path_invalid')
                if member.issym() or member.islnk():
                    target = Path(member.linkname)
                    if target.is_absolute() or '..' in target.parts:
                        raise ValueError('runtime_archive_link_invalid')
                elif not member.isfile() and not member.isdir():
                    raise ValueError('runtime_archive_type_invalid')
            source.extractall(temporary)
        # Materialize upstream internal links: the trust boundary accepts regular files only.
        shutil.copytree(Path(temporary) / 'python', destination, symlinks=False,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    # PBS ships pip's licensed Mozilla CA bundle. Bind it inside the App rather
    # than relying on Homebrew/OpenSSL paths that may not exist on another Mac.
    certificates = list(destination.glob('lib/python*/site-packages/pip/_vendor/certifi/cacert.pem'))
    if len(certificates) != 1:
        raise ValueError('runtime_ca_bundle_missing')
    (destination / 'ssl').mkdir()
    shutil.copy2(certificates[0], destination / 'ssl/cert.pem')
    for path in destination.rglob('*'):
        if path.is_file():
            path.chmod(0o755 if os.access(path, os.X_OK) else 0o644)
        elif path.is_dir():
            path.chmod(0o755)
    # Sign every nested Mach-O first; outer App signing then seals the inventory.
    binaries = []
    for path in destination.rglob('*'):
        if path.is_file():
            with path.open('rb') as stream:
                if stream.read(4) in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe'):
                    binaries.append(path)
    for path in binaries:
        subprocess.run(['/usr/bin/codesign', '--force', '--sign', '-', str(path)], check=True, capture_output=True)
    macho_count = closure(destination)
    result = dict(spec, files=inventory(destination), macho_files=macho_count)
    (destination.parent / 'PythonRuntime.json').write_text(json.dumps(result, indent=2) + '\n')
    return destination / spec['executable']


def verify(resources):
    resources = Path(resources)
    metadata = json.loads((resources / 'PythonRuntime.json').read_text())
    root = resources / 'python'
    if inventory(root) != metadata['files']:
        raise ValueError('runtime_inventory_mismatch')
    if closure(root) != metadata['macho_files']:
        raise ValueError('runtime_binary_inventory_mismatch')
    executable = root / metadata['executable']
    if not executable.is_file():
        raise ValueError('runtime_executable_missing')
    return executable, metadata
