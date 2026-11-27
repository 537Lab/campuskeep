#!/usr/bin/env python3
"""Apply an offline snapshot through the existing incremental store.

No Canvas request, credential read, Keychain access, subprocess or formal data
root is permitted by the trusted replay route. The Python guard is defense in
depth, not an OS sandbox (raw fd/native calls and path races remain limits). The only source of truth is the manifest under the RC2
private root; the only durable outcome is the existing local history plus
``OFFLINE_REPLAY.json``.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))


def _private_root(value):
    root = Path(value).expanduser().absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError('private_root_required')
    for path in (root, root / 'config.json', root / 'data'):
        info = path.lstat()
        if info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode) or (path != root and info.st_mode & 0o077):
            raise ValueError('private_permissions_required')
    if root.stat().st_mode & 0o077:
        raise ValueError('private_permissions_required')
    return root


def _guard(root):
    """Defense in depth for trusted replay code, NOT an OS filesystem sandbox.

    Only root holds replay data. Read-only imports come from src and the Python
    runtime. CPython omits dir_fd from open events, so os.open resolves verified
    directory descriptors before dispatch; unanchored relative opens are denied.
    Audit hooks do not mediate raw fd I/O, all native calls, or path-swap races;
    the private directory must not have a concurrent hostile writer.
    """
    import fcntl
    import sqlite3
    import sysconfig
    from urllib.parse import unquote_to_bytes, urlsplit
    import re

    root = Path(root).resolve(strict=True)
    runtime = {Path(sysconfig.get_path('stdlib')).resolve(),
               Path(sysconfig.get_path('platstdlib')).resolve(),
               (REPO / 'src').resolve()}

    def fd_path(fd):
        # fdopen is needed by Store.atomic and Checkpoint. Never trust a numeric
        # descriptor without checking the kernel's target (including hardlinks).
        if sys.platform == 'darwin':
            value = fcntl.fcntl(fd, 50, bytes(1024)).split(b'\0', 1)[0]  # F_GETPATH
            return Path(os.fsdecode(value))
        return Path(os.readlink('/proc/self/fd/' + str(fd)))

    def checked(value, *, writing=False, directory=False, traversal=False):
        if isinstance(value, int):
            try:
                info = os.fstat(value)
                if not ((directory and stat.S_ISDIR(info.st_mode)) or
                        (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                    raise PermissionError('offline_replay_descriptor_denied')
                value = fd_path(value)
            except OSError as error:
                raise PermissionError('offline_replay_descriptor_denied') from error
        try:
            path = Path(os.fsdecode(value))
            if not path.is_absolute():
                raise PermissionError('offline_replay_relative_path_denied')
            resolved = path.resolve()
        except (TypeError, ValueError, RuntimeError) as error:
            raise PermissionError('offline_replay_path_denied') from error
        # Anchored readers walk from / to the private root using O_NOFOLLOW.
        # Ancestors permit directory traversal only, never file reads or writes.
        if directory and traversal and not writing and path == resolved and path in root.parents:
            return
        if resolved.is_relative_to(root) and path.is_relative_to(root):
            current = root
            for part in path.relative_to(root).parts:
                current = current / part
                if part == '..' or current.is_symlink():
                    raise PermissionError('offline_replay_symlink_denied')
            try:
                info = path.stat()
                if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                    raise PermissionError('offline_replay_hardlink_denied')
            except FileNotFoundError:
                pass
            return
        if not writing and any(resolved.is_relative_to(base) for base in runtime):
            return
        raise PermissionError('offline_replay_filesystem_isolation')

    def anchored_path(value, fd, *, writing=False):
        try:
            info = os.fstat(fd)
            parent = fd_path(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise PermissionError('offline_replay_dirfd_denied')
            checked(parent, directory=True, traversal=True)
            current = parent.stat()
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise PermissionError('offline_replay_dirfd_denied')
            name = os.fsdecode(value)
            if name in ('', '.', '..') or '/' in name or '\0' in name:
                raise PermissionError('offline_replay_relative_path_denied')
            target = parent / name
            if writing:
                checked(target, writing=True)
            return target
        except (OSError, TypeError, ValueError) as error:
            raise PermissionError('offline_replay_dirfd_denied') from error

    # Turn trusted component-at-a-time reads into absolute audited opens. Verify
    # both the parent FD and the returned FD against the kernel's real target.
    original_open = os.open
    def open_at(path, flags, mode=0o777, *, dir_fd=None):
        writing = flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        if dir_fd is not None:
            if writing or not flags & os.O_NOFOLLOW:
                raise PermissionError('offline_replay_dirfd_denied')
            path = anchored_path(path, dir_fd)
        directory = bool(flags & os.O_DIRECTORY and flags & os.O_NOFOLLOW)
        checked(path, writing=writing, directory=directory, traversal=directory)
        fd = original_open(path, flags, mode)
        try:
            checked(fd, writing=writing, directory=stat.S_ISDIR(os.fstat(fd).st_mode), traversal=directory)
            if fd_path(fd) != Path(os.fsdecode(path)):
                raise PermissionError('offline_replay_descriptor_denied')
            return fd
        except BaseException:
            os.close(fd)
            raise
    os.open = open_at

    def no_dirfd(fd):
        if fd not in (None, -1):
            raise PermissionError('offline_replay_dirfd_denied')

    def sql_authorizer(action, arg1, arg2, database, trigger):
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_PRAGMA and str(arg1).lower() in (
                'temp_store_directory', 'data_store_directory'):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and str(arg2).lower() == 'load_extension':
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def database_path(value):
        name = os.fsdecode(value)
        if name.startswith('file:'):
            # Preserve the established read-only projection connection. Decode
            # exactly once, as SQLite does, before checking the actual target.
            if any(ord(ch) < 32 for ch in name) or re.search(r'%(?![0-9a-fA-F]{2})', name):
                raise PermissionError('offline_replay_database_uri_denied')
            uri = urlsplit(name)
            if uri.netloc or uri.fragment or uri.query != 'mode=ro':
                raise PermissionError('offline_replay_database_uri_denied')
            name = os.fsdecode(unquote_to_bytes(uri.path))
            if '\0' in name:
                raise PermissionError('offline_replay_database_uri_denied')
        if not name:
            raise PermissionError('offline_replay_database_path_denied')
        if name != ':memory:':
            checked(name, writing=True)

    def protect_connection(connection):
        connection.set_authorizer(sql_authorizer)
        connection.execute('PRAGMA temp_store=MEMORY')
        return connection

    # Python 3.9 has sqlite3.connect audit events but no connect/handle event.
    # Install on the real API used by Store/Portal as well as on newer handles.
    # This is a trusted-code boundary: malicious native extensions/cached C APIs
    # cannot be contained by replacing a Python function or by an audit hook.
    original_connect = sqlite3.connect
    def connect(database, *args, **kwargs):
        database_path(database)
        if os.fsdecode(database).startswith('file:') and kwargs.get('uri') is not True:
            raise PermissionError('offline_replay_database_uri_flag_required')
        return protect_connection(original_connect(database, *args, **kwargs))
    sqlite3.connect = connect
    sqlite3.dbapi2.connect = connect

    def audit(event, args):
        if event.startswith(('subprocess.', 'os.exec', 'os.spawn', 'os.posix_spawn')) or event in (
                'socket.__new__', 'socket.connect', 'socket.connect_ex', 'socket.getaddrinfo',
                'os.system', 'os.fork', 'os.forkpty', 'os.chdir', 'os.chroot',
                'sqlite3.load_extension', 'sqlite3.enable_load_extension', 'ctypes.dlopen'):
            raise PermissionError('offline_replay_external_operation_denied')
        if event == 'sqlite3.connect':
            database_path(args[0])
        elif event == 'sqlite3.connect/handle':
            protect_connection(args[0])
        elif event == 'open':
            mode, flags = args[1:3]
            writing = (isinstance(mode, str) and any(ch in mode for ch in 'wax+')) or \
                      (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND))
            directory = isinstance(flags, int) and flags & os.O_DIRECTORY and flags & os.O_NOFOLLOW
            checked(args[0], writing=writing, directory=bool(directory), traversal=bool(directory))
        elif event in ('os.rename', 'os.link'):
            if event == 'os.link':
                raise PermissionError('offline_replay_hardlink_denied')
            no_dirfd(args[2]); no_dirfd(args[3])
            checked(args[0], writing=True); checked(args[1], writing=True)
        elif event == 'os.symlink':
            raise PermissionError('offline_replay_symlink_denied')
        elif event in ('os.remove', 'os.rmdir'):
            # TemporaryDirectory's safe cleanup uses unlinkat/rmdirat. Validate
            # its real parent exactly as reads, retaining the private-root gate.
            target = anchored_path(args[0], args[1], writing=True) if args[1] not in (None, -1) else args[0]
            checked(target, writing=True)
        elif event in ('os.mkdir', 'os.chmod'):
            no_dirfd(args[2]); checked(args[0], writing=True)
        elif event in ('os.chown', 'os.utime'):
            no_dirfd(args[3]); checked(args[0], writing=True)
        elif event == 'os.truncate':
            checked(args[0], writing=True)
        elif event in ('os.listdir', 'os.scandir'):
            checked(args[0], directory=True)
    sys.addaudithook(audit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--inject-failure', action='append', default=[],
                        help='Acceptance-only: family or scope/family to fail without touching stored rows')
    parser.add_argument('--result', help='Optional path (inside the private root) for the JSON result')
    args = parser.parse_args()
    root = _private_root(args.root)
    manifest = Path(args.manifest).expanduser().absolute()
    if not manifest.is_relative_to(root) or not manifest.resolve().is_relative_to(root):
        raise SystemExit('manifest_outside_private_root')
    os.umask(0o077)
    _guard(root)
    tempfile.tempdir = str(root / 'tmp')
    (root / 'tmp').mkdir(mode=0o700, exist_ok=True)
    from offline_replay import replay
    status = replay(root, manifest, inject_failures=args.inject_failure)
    if args.result:
        target = Path(args.result).expanduser().absolute()
        if not target.is_relative_to(root):
            raise SystemExit('result_outside_private_root')
        target.write_text(json.dumps(status, ensure_ascii=False, indent=2))
        target.chmod(0o600)
    print(json.dumps(status, ensure_ascii=False, sort_keys=True))
    return 0 if status.get('status') == 'applied' else 2


if __name__ == '__main__':
    raise SystemExit(main())
