"""C1 admission and request boundary. Live C1 execution remains suspended.

Only a deterministic, in-memory HTTP simulator is wired in this revision.
No credential reader, Connector, Store, socket or HTTP library is imported.
Reviewed expectations are inputs, never repaired from observed candidate bytes.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit


PROFILE = '/api/v1/users/self/profile?per_page=100'
SERVICE = 'io.github.537lab.campuskeep.canvas-token'
_LOADED_CODE = sys._getframe().f_code


class Rejected(RuntimeError):
    """Fixed codes only; never stringify upstream errors or private inputs."""


def require(ok, code):
    if not ok:
        raise Rejected(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def regular_bytes(path):
    path = Path(path)
    require(path.is_absolute() and '..' not in path.parts, 'path_invalid')
    require(not any(p.is_symlink() for p in (path, *path.parents)), 'path_alias')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, 'file_alias')
        raw = stream.read(8 * 1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
        # Reading may update atime; it is not a content or identity mutation.
        fields = ('st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_gid', 'st_nlink',
                  'st_size', 'st_mtime_ns', 'st_ctime_ns')
        require(all(getattr(before, k) == getattr(after, k) for k in fields)
                and len(raw) <= 8 * 1024 * 1024, 'file_changed')
    current = path.lstat()
    require((current.st_dev, current.st_ino) == (before.st_dev, before.st_ino), 'file_changed')
    return raw


def directory(path, private=False):
    path = Path(path)
    require(path.is_absolute() and '..' not in path.parts, 'directory_invalid')
    require(not any(p.is_symlink() for p in (path, *path.parents)), 'directory_alias')
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid(), 'directory_owner')
    if private:
        require(info.st_mode & 0o077 == 0, 'directory_permissions')
    return (info.st_dev, info.st_ino)


def _overlaps(parent, parent_id, roots):
    """Compare each directory to the other's ancestors, including case aliases."""
    def identity(path):
        info = path.stat()
        return info.st_dev, info.st_ino

    ancestors = {parent_id, *(identity(p) for p in parent.parents)}
    for root in roots:
        root = Path(root).absolute()
        if identity(root) in ancestors or any(identity(p) == parent_id for p in root.parents):
            return True
    return False


@dataclass(frozen=True)
class ExecutionIdentity:
    """Explicit reviewed linked-worktree binding; never a canonical bypass."""
    canonical_repo: str
    canonical_head: str
    canonical_state_sha256: str
    git_common_dir: str


@dataclass(frozen=True)
class Authorization:
    # Trusted reviewer input. Not a token and not a persisted PASS receipt.
    repo: str
    head: str
    manifest: str
    manifest_sha256: str
    config: str
    config_sha256: str
    instance: str
    config_id: str
    credential_service: str
    credential_account: str
    isolated_parent: str
    isolated_root: str
    attempt_id: str
    expires_monotonic: float
    protected_roots: tuple
    endpoints: tuple = (PROFILE,)
    method: str = 'GET'
    formal_writes: bool = False
    mode: str = 'offline'
    execution_identity: ExecutionIdentity | None = None


@dataclass(frozen=True)
class CredentialBinding:
    config_id: str
    instance: str
    service: str
    account: str
    # Mock-only. No live secret is accepted by this gate implementation.
    secret: str = field(repr=False)


class MockHTTP:
    """Offline test transport; there is no real opener hidden behind it."""
    def __init__(self, outcome=200):
        self.outcome = outcome
        self.calls = []

    def _send(self, method, endpoint, timeout):
        self.calls.append((method, endpoint, timeout))
        if self.outcome == 'timeout':
            raise TimeoutError()
        return self.outcome


class Session:
    """One process, one attempt, one serialized request; failure is terminal.

Reservation is atomic and remains after failure/completion, across processes.
Every dispatch redoes all checks. No child process or old PASS can use this
session. Collection/database writes have no path in the current admission.
"""
    def __init__(self, authorization, binding, transport):
        require(type(authorization) is Authorization and type(binding) is CredentialBinding,
                'authorization_invalid')
        require(type(transport) is MockHTTP, 'live_transport_suspended')
        require(type(authorization.protected_roots) is tuple
                and all(type(p) is str for p in authorization.protected_roots),
                'protected_roots_invalid')
        self._auth = authorization
        self._binding = binding
        self._transport = transport
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._state = 'new'
        self._snapshot = None
        self._requests = 0

    def _check(self):
        a = self._auth
        require(os.getpid() == self._pid, 'process_changed')
        require(time.monotonic() < a.expires_monotonic, 'authorization_expired')
        self._policy_check()
        repo = Path(a.repo)
        repo_id = directory(repo)
        result = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--show-toplevel', 'HEAD'],
                                capture_output=True, timeout=5, check=True)
        lines = result.stdout.decode().splitlines()
        require(lines == [str(repo), a.head] and re.fullmatch('[0-9a-f]{40}', a.head),
                'canonical_version_changed')
        state_raw = regular_bytes(repo / 'docs/migration/project-state.json')
        project = json.loads(state_raw)['project']
        require(project['name'] == 'CampusKeep'
                and project['canonical_path'] == 'docs/migration/project-state.json',
                'canonical_identity_changed')
        self._repository_identity_check(project)
        manifest_raw = regular_bytes(a.manifest)
        require(digest(manifest_raw) == a.manifest_sha256, 'manifest_hash_mismatch')
        manifest = json.loads(manifest_raw)
        require(manifest['head'] == a.head and manifest['repo'] == a.repo, 'manifest_identity')
        files = manifest['files']
        # Full current source inventory, plus both C1 entry/boundary files and contracts.
        required = {str(p.relative_to(repo)) for p in (repo / 'src').rglob('*')
                    if p.is_file() and '__pycache__' not in p.parts}
        required |= {'AGENTS.md', 'PROJECT_EXECUTION_CONTRACT.md', 'DATA_INVARIANTS.md',
                     'CANVAS_SYNC_SPEC.md', 'docs/migration/c1-canvas-20261012/bounded-acceptance.py'}
        require(type(files) is dict and set(files) == required, 'source_inventory_changed')
        for relative, expected in files.items():
            require(re.fullmatch('[0-9a-f]{64}', expected), 'source_expectation_invalid')
            require(digest(regular_bytes(repo / relative)) == expected, 'source_hash_mismatch')
        # Detect imported-code/disk divergence, not just current file hash equality.
        loaded_path = Path(__file__).absolute()
        require(loaded_path == repo / 'src/c1_preflight.py', 'loaded_source_identity')
        require(compile(regular_bytes(loaded_path), str(loaded_path), 'exec',
                        dont_inherit=True, optimize=sys.flags.optimize) == _LOADED_CODE,
                'loaded_source_changed')
        cfg_raw = regular_bytes(a.config)
        require(digest(cfg_raw) == a.config_sha256, 'config_changed')
        cfg = json.loads(cfg_raw)
        parsed = urlsplit(a.instance)
        require(parsed.scheme == 'https' and parsed.hostname and not parsed.username
                and not parsed.password and not parsed.path and not parsed.query
                and not parsed.fragment and a.instance == cfg['canvas_url'], 'instance_mismatch')
        self._config_identity_check(cfg, cfg_raw)
        b = self._binding
        require((b.config_id, b.instance, b.service, b.account) ==
                (a.config_id, a.instance, a.credential_service, a.credential_account),
                'credential_binding_mismatch')
        self._credential_check()
        protected = tuple(Path(p) for p in a.protected_roots)
        require(protected and Path(cfg['data_root']) in protected, 'protected_roots_missing')
        parent = Path(a.isolated_parent)
        target = Path(a.isolated_root)
        parent_id = directory(parent, private=True)
        require(target.parent == parent and re.fullmatch('c1-private-[a-z0-9-]+', target.name),
                'isolation_invalid')
        self._target_check(target)
        require(not _overlaps(parent, parent_id, (*protected, repo)), 'isolation_overlaps')
        require(not any(p.is_symlink() for root in protected for p in (root, *root.parents)),
                'protected_alias')
        require(not parent.samefile(Path(a.config).parent) and not parent.samefile(Path(a.manifest).parent),
                'isolation_inputs_overlap')
        return (repo_id, parent_id, digest(state_raw), digest(manifest_raw), digest(cfg_raw))

    def _repository_identity_check(self, project):
        a = self._auth
        binding = a.execution_identity
        if binding is None:
            require(project['repo_path'] == a.repo, 'canonical_identity_changed')
            return
        require(type(binding) is ExecutionIdentity and binding.canonical_repo != a.repo
                and project['repo_path'] == binding.canonical_repo, 'execution_binding_invalid')
        canonical = Path(binding.canonical_repo)
        directory(canonical)
        raw = regular_bytes(canonical / 'docs/migration/project-state.json')
        require(digest(raw) == binding.canonical_state_sha256
                and json.loads(raw)['project'] == project, 'canonical_identity_changed')
        def git(repo, *args):
            return subprocess.check_output(['git', '-C', str(repo), *args], timeout=5).decode().strip()
        require(git(canonical, 'rev-parse', '--show-toplevel', 'HEAD').splitlines() ==
                [str(canonical), binding.canonical_head], 'canonical_version_changed')
        common = binding.git_common_dir
        require(git(canonical, 'rev-parse', '--path-format=absolute', '--git-common-dir') == common
                and git(a.repo, 'rev-parse', '--path-format=absolute', '--git-common-dir') == common,
                'execution_repository_changed')
        directory(common)
        entries = git(canonical, 'worktree', 'list', '--porcelain').split('\n\n')
        require(any(entry.splitlines()[:2] == ['worktree ' + a.repo, 'HEAD ' + a.head]
                    for entry in entries), 'execution_worktree_unregistered')

    def _policy_check(self):
        a = self._auth
        require(a.mode == 'offline', 'live_execution_suspended')
        require(a.method == 'GET' and a.endpoints == (PROFILE,) and a.formal_writes is False,
                'scope_invalid')

    def _config_identity_check(self, cfg, raw):
        require(cfg['config_id'] == self._auth.config_id, 'config_identity_changed')

    def _credential_check(self):
        require(self._auth.credential_service == SERVICE and self._auth.credential_account
                and self._binding.secret == 'MOCK_ONLY', 'credential_source_invalid')

    def _target_check(self, target):
        require(not target.exists() and not target.is_symlink(), 'isolation_exists')

    def admit(self):
        with self._lock:
            require(self._state == 'new', 'attempt_terminal')
            self._state = 'failed'
            try:
                a = self._auth
                # Reservation first: failure cannot be revived by another task/process.
                parent_identity = directory(a.isolated_parent, private=True)
                require(re.fullmatch('[a-z0-9-]{1,64}', a.attempt_id), 'attempt_id_invalid')
                parent = Path(a.isolated_parent)
                # Even a bad/missing protected-root declaration must not reserve
                # inside the actual configured formal data directory.
                cfg_root = Path(json.loads(regular_bytes(a.config))['data_root'])
                require(not _overlaps(parent, parent_identity, (*a.protected_roots, a.repo, cfg_root)),
                        'reservation_overlaps')
                # Pin the already checked directory, so path replacement cannot
                # redirect the sole control write into a different data root.
                parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    info = os.fstat(parent_fd)
                    require((info.st_dev, info.st_ino) == parent_identity, 'reservation_parent_changed')
                    fd = os.open('c1-attempt-' + a.attempt_id + '.lock',
                                 os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                 0o600, dir_fd=parent_fd)
                    os.close(fd)
                    require(directory(parent, private=True) == parent_identity,
                            'reservation_parent_changed')
                finally:
                    os.close(parent_fd)
                self._snapshot = self._check()
                require(self._snapshot[1] == parent_identity, 'reservation_parent_changed')
                self._state = 'ready'
            except Exception:
                raise Rejected('preflight_rejected') from None
        return self

    def request(self, endpoint=PROFILE, method='GET', data=None):
        with self._lock:
            require(self._state == 'ready', 'attempt_terminal')
            self._state = 'failed'
            try:
                require(self._check() == self._snapshot, 'authorization_state_changed')
                require(method == 'GET' and data is None and endpoint == PROFILE,
                        'request_scope_rejected')
                require(self._requests == 0, 'request_cap')
                self._requests += 1
                # Only in-memory dispatch. Immutable endpoint/snapshot; no reread config.
                require(time.monotonic() < self._auth.expires_monotonic, 'authorization_expired')
                status = self._transport._send('GET', PROFILE, 5)
                require(type(status) is int and status == 200, 'authentication_stopped')
                self._state = 'complete'
                return {'status': 'COMPLETE_OFFLINE', 'requests': 1, 'collection_started': False}
            except Exception:
                raise Rejected('request_stopped') from None

    def __getstate__(self):
        raise Rejected('authorization_not_transferable')
