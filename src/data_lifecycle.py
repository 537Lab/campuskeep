"""Explicit local snapshots, fresh-root restore, and small compatible migrations.

No credentials, network, App installation, authority switch, or source writes.
Snapshots are private portable data artifacts; channel selection is explicit.
"""
import contextlib
import datetime as dt
from platform_compat import lock_file
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
from urllib.parse import quote

VERSION = 1
SCHEMA_VERSIONS = {'history': 1, 'workbench': 1}
CHANNELS = ('beta', 'stable')
SKIP_DIRS = {'tmp', 'logs', 'code-staging', '__pycache__'}
ROOT_FILES = {'config.json', 'ui_preferences.json', 'reminder_policy.json', 'translation_config.json'}
SECRET_KEYS = {'api_key', 'apikey', 'token', 'access_token', 'refresh_token', 'password', 'secret', 'authorization', 'client_secret', 'credential', 'credentials', 'cookie', 'cookies', 'key'}


def _json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n', encoding="utf-8")
    path.chmod(0o600)


def _hash(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if not _secret_key(k)}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value



def _secret_key(key):
    key = str(key).lower().replace('-', '_')
    return key in SECRET_KEYS or key.endswith(('_token', '_password', '_secret', '_api_key'))


def _root(value):
    value = Path(value).expanduser().absolute()
    if value.resolve() != value:
        raise ValueError('lifecycle_symlink_root')
    return value


def _safe_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('lifecycle_unsafe_file')
    return info


def _source(value):
    root = _root(value)
    config = json.loads((root / 'config.json').read_text(encoding="utf-8"))
    data = _root(config.get('data_root', root / 'data'))
    if data != root / 'data' or not data.is_dir():
        raise ValueError('lifecycle_private_layout_required')
    return root, data, config


def _external_libraries(root, config):
    """Never label an unselected external recording library as backed up."""
    value = config.get('recordings_root')
    if not value:
        return []
    from settings import expand_user_path
    path = expand_user_path(value).absolute()
    if path != root / 'recordings':
        return [{'kind': 'recordings', 'path': str(path), 'status': 'SEPARATE_EXPLICIT_BACKUP_REQUIRED'}]
    return []


@contextlib.contextmanager
def _ro(path, *, immutable=False):
    connection = sqlite3.connect('file:' + quote(str(path)) + '?mode=ro' + ('&immutable=1' if immutable else ''), uri=True, timeout=10)
    try:
        yield connection
    finally:
        connection.close()


@contextlib.contextmanager
def _write(path):
    connection = sqlite3.connect(path, timeout=10)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _is_course_download(rel):
    return rel.parts[:2] == ('data', 'courses')


def _database(path, root=None):
    if root is not None and _is_course_download(path.relative_to(root)):
        return False
    if path.suffix in ('.sqlite3', '.sqlite', '.db'):
        return True
    with path.open('rb') as stream:
        return stream.read(16) == b'SQLite format 3\0'


def _excluded(path):
    # Paths are relative to the private root, both before and after staging.
    if _is_course_download(path):
        return False
    return (any(x in SKIP_DIRS for x in path.parts) or path.name.endswith(('-wal', '-shm', '-journal', '.lock'))
            or path.name.startswith('.') or path.suffix == '.pyc')


def _files(root, subdir='.'):
    folder = _root(root / subdir)
    result = []
    for path in sorted(folder.rglob('*')):
        rel = path.relative_to(root)
        if _excluded(rel):
            continue
        if path.is_symlink():
            raise ValueError('lifecycle_symlink_file')
        if path.is_file():
            _safe_file(path)
            result.append(path)
    return result


def _signature(private):
    """Include WAL metadata in source change detection."""
    result = {}
    for folder in (private / 'data', private / 'preferences', private / 'recordings'):
        if folder.exists():
            for p in sorted(folder.rglob('*')):
                rel = p.relative_to(private)
                if _excluded(rel) and not (not _is_course_download(rel) and p.name.endswith(('-wal', '-journal'))):
                    continue
                if p.is_file():
                    s = _safe_file(p)
                    result[str(rel)] = [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]
    for name in ROOT_FILES:
        p = private / name
        if p.exists():
            s = _safe_file(p)
            result[name] = [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]
    return result


@contextlib.contextmanager
def _source_lease(data, allow_running=False):
    path = data / '.workbench-writer.lock'
    handle = None
    state = 'no_existing_lock_change_detection'
    try:
        if path.exists():
            _safe_file(path)
            handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                lock_file(handle, exclusive=True, nonblocking=True)
                state = 'exclusive_existing_writer_lock'
            except (BlockingIOError, OSError):
                if not allow_running:
                    raise RuntimeError('lifecycle_source_busy') from None
                state = 'running_source_change_detection'
        yield state
    finally:
        if handle is not None:
            os.close(handle)


def guard_database(connection, kind):
    """Call before any Store DDL; future versions fail before writes."""
    if kind not in SCHEMA_VERSIONS:
        raise ValueError('lifecycle_unknown_database_kind')
    value = connection.execute('PRAGMA user_version').fetchone()[0]
    if value > SCHEMA_VERSIONS[kind]:
        raise RuntimeError(kind + '_database_created_by_newer_version')
    return value


def _counts(path):
    with _ro(path) as c:
        check = c.execute('PRAGMA integrity_check').fetchone()[0]
        if check != 'ok':
            raise RuntimeError('lifecycle_database_integrity_failed')
        tables = {}
        for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            quoted = '"' + table.replace('"', '""') + '"'
            rows = c.execute('SELECT * FROM ' + quoted).fetchall()
            ordered = sorted(json.dumps(r, ensure_ascii=False, default=str, separators=(',', ':')) for r in rows)
            tables[table] = {'count': len(rows), 'logical_sha256': hashlib.sha256('\n'.join(ordered).encode()).hexdigest()}
        return {'integrity': check, 'user_version': c.execute('PRAGMA user_version').fetchone()[0], 'tables': tables}


def preflight(source_private):
    root, data, config = _source(source_private)
    files = _files(root, 'data')
    databases = {str(p.relative_to(root)): _counts(p) for p in files if _database(p, root)}
    for relative, info in databases.items():
        kind = Path(relative).stem
        if kind in SCHEMA_VERSIONS and info['user_version'] > SCHEMA_VERSIONS[kind]:
            raise RuntimeError(kind + '_database_created_by_newer_version')
    try:
        with _source_lease(data):
            writer = 'available'
    except RuntimeError:
        writer = 'busy'
    return {'version': VERSION, 'source_private': str(root), 'databases': databases,
            'writer': writer, 'files': len(files), 'source_written': False,
            'authority_switch': False, 'external_libraries': _external_libraries(root, config),
            'credentials': 'excluded; Keychain never accessed'}


def _download_manifest(snapshot, original_data):
    path = snapshot / 'data/history.sqlite3'
    if not path.exists():
        return []
    from local_files import version
    with _ro(path) as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'downloads', 'objects'} <= tables:
            return []
        meta = {}
        for scope, kind, fid, body, expected in c.execute("SELECT scope,kind,id,body,hash FROM objects WHERE kind='files' OR kind GLOB 'module_file_*' OR kind GLOB 'referenced_file_*'"):
            try:
                value = json.loads(body)
                if (hashlib.sha256(body.encode()).hexdigest() == expected and str(value.get('id')) == fid
                        and kind in ('files', 'module_file_' + fid, 'referenced_file_' + fid)):
                    meta.setdefault((scope, fid, version(value)), []).append((expected, value.get('size')))
            except (ValueError, TypeError, AttributeError):
                pass
        result = []
        for scope, fid, revision, location, digest in c.execute('SELECT scope,id,version,path,hash FROM downloads'):
            row = {'scope': scope, 'id': fid, 'version': revision, 'classification': 'UNAVAILABLE', 'original_path': location}
            try:
                rel = Path(location).relative_to(original_data)
                if '..' in rel.parts:
                    raise ValueError()
                copied = snapshot / 'data' / rel
                metadata = meta.get((scope, fid, revision), [])
                if (copied.is_file() and len({m[0] for m in metadata}) == 1
                        and len({m[1] for m in metadata}) == 1
                        and type(metadata[0][1]) is int and copied.stat().st_size == metadata[0][1]
                        and _hash(copied) == digest):
                    row.update(classification='VERIFIED_MAPPING', relative_path='data/' + rel.as_posix(), sha256=digest, bytes=copied.stat().st_size)
            except (ValueError, TypeError, OSError):
                pass
            result.append(row)
        return result


def backup(source_private, destination, *, allow_running=False):
    """Create one new complete portable snapshot; no overwrite or source writes."""
    root, data, config = _source(source_private)
    if _external_libraries(root, config):
        raise ValueError('lifecycle_external_library_needs_explicit_backup')
    destination = _root(destination)
    if destination.exists() or root == destination or root in destination.parents or destination in root.parents:
        raise ValueError('lifecycle_new_external_snapshot_required')
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _source_lease(data, allow_running) as lease:
        before = _signature(root)
        with tempfile.TemporaryDirectory(prefix='.snapshot-', dir=destination.parent) as temp:
            stage = Path(temp) / 'snapshot'
            stage.mkdir(mode=0o700)
            databases = {}
            for name in ('data', 'preferences', 'recordings'):
                folder = root / name
                if not folder.exists():
                    continue
                for source in _files(root, name):
                    relative = source.relative_to(root)
                    target = stage / relative
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    if _database(source, root):
                        # SQLite can create sidecars even for mode=ro. Open a
                        # private copy, including committed WAL or recovery data;
                        # the source signature below rejects concurrent changes.
                        with tempfile.TemporaryDirectory(prefix='.database-', dir=temp) as scratch:
                            copied = Path(scratch) / source.name
                            shutil.copyfile(source, copied)
                            for suffix in ('-wal', '-journal'):
                                sidecar = Path(str(source) + suffix)
                                if sidecar.exists():
                                    _safe_file(sidecar)
                                    shutil.copyfile(sidecar, Path(str(copied) + suffix))
                            with _ro(copied) as read, _write(target) as write:
                                read.backup(write)
                                write.execute('PRAGMA journal_mode=DELETE')
                        for suffix in ('-wal', '-shm', '-journal'):
                            Path(str(target) + suffix).unlink(missing_ok=True)
                        databases[relative.as_posix()] = _counts(target)
                    else:
                        shutil.copyfile(source, target)
                    target.chmod(0o600)
            for name in ROOT_FILES:
                source = root / name
                if source.is_file():
                    _json(stage / name, _clean(json.loads(source.read_text(encoding="utf-8"))))
            if _signature(root) != before:
                raise RuntimeError('lifecycle_source_changed_retry_when_idle')
            manifest = {'version': VERSION, 'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                        'source_private': str(root), 'source_written': False, 'source_lease': lease,
                        'config': _clean(config), 'databases': databases,
                        'downloads': _download_manifest(stage, data),
                        'files': [{'path': p.relative_to(stage).as_posix(), 'sha256': _hash(p), 'bytes': p.stat().st_size} for p in _files(stage)],
                        'credentials': 'excluded; Keychain not copied', 'authority_switch': False}
            _json(stage / 'MANIFEST.json', manifest)
            stage.rename(destination)
    return {'snapshot': str(destination), 'databases': databases, 'file_count': len(manifest['files']), 'source_written': False}


def _verify_snapshot(snapshot):
    snapshot = _root(snapshot)
    manifest = json.loads((snapshot / 'MANIFEST.json').read_text(encoding="utf-8"))
    if manifest.get('version') != VERSION:
        raise ValueError('lifecycle_snapshot_version_unsupported')
    expected = set()
    for row in manifest['files']:
        rel = Path(row['path'])
        if rel.is_absolute() or '..' in rel.parts or row['path'] in expected:
            raise ValueError('lifecycle_snapshot_unsafe_manifest')
        expected.add(row['path'])
        file = snapshot / rel
        _safe_file(file)
        if file.resolve() != file or file.stat().st_size != row['bytes'] or _hash(file) != row['sha256']:
            raise ValueError('lifecycle_snapshot_hash_mismatch')
    files = _files(snapshot)
    actual = {p.relative_to(snapshot).as_posix() for p in files} - {'MANIFEST.json'}
    if actual != expected:
        raise ValueError('lifecycle_snapshot_inventory_mismatch')
    if set(manifest['databases']) - expected:
        raise ValueError('lifecycle_snapshot_unsafe_manifest')
    databases = {p.relative_to(snapshot).as_posix() for p in files if _database(p, snapshot)}
    # Older snapshots also inventoried SQLite course files. Verify those
    # entries below, but only non-course databases must be declared.
    if not databases.issubset(manifest['databases']):
        raise ValueError('lifecycle_snapshot_database_inventory_mismatch')
    for relative, info in manifest['databases'].items():
        if _counts(snapshot / relative) != info:
            raise ValueError('lifecycle_snapshot_database_mismatch')
    return snapshot, manifest


def _target(new_private, channel, allow_test_root):
    if channel not in CHANNELS:
        raise ValueError('lifecycle_invalid_channel')
    target = _root(new_private)
    from app_channels import channel_root
    expected = channel_root(channel)
    if not allow_test_root and target != expected:
        raise ValueError('lifecycle_explicit_channel_target_required')
    if target.exists():
        raise ValueError('lifecycle_target_exists_no_overwrite')
    return target


def migrate_schema(root):
    """Migrate a target while retaining pre-migration SQLite backups on failure."""
    root = _root(root)
    data = root / 'data' if (root / 'data').is_dir() else root
    changes = {}
    planned = []
    for kind in SCHEMA_VERSIONS:
        path = data / (kind + '.sqlite3')
        if path.exists():
            with _ro(path) as c:
                old = guard_database(c, kind)
            if old < SCHEMA_VERSIONS[kind]:
                planned.append((kind, path, old))
    if not planned:
        return changes
    saved = data.parent / ('pre-migration-backup-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    saved.mkdir(mode=0o700, exist_ok=False)
    for kind, path, old in planned:
        with _ro(path) as read, _write(saved / path.name) as write:
            read.backup(write)
            write.execute('PRAGMA journal_mode=DELETE')
        for suffix in ('-wal', '-shm', '-journal'):
            Path(str(saved / path.name) + suffix).unlink(missing_ok=True)
    try:
        for kind, path, old in planned:
            with _write(path) as c:
                c.execute('BEGIN IMMEDIATE')
                guard_database(c, kind)
                if kind == 'workbench':
                    c.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL, description TEXT NOT NULL)')
                    c.execute('INSERT OR IGNORE INTO schema_migrations VALUES(1,?,?)', (dt.datetime.now(dt.timezone.utc).isoformat(), 'Version metadata; existing task/state schema retained'))
                c.execute('PRAGMA user_version=1')
            changes[kind] = {'from': old, 'to': 1}
    except BaseException:
        for kind, path, old in planned:
            with _ro(saved / path.name) as read, _write(path) as write:
                read.backup(write)
        raise
    return changes


def _safety_settings(root):
    path = root / 'data/workbench.sqlite3'
    changes = {}
    if path.exists():
        with _write(path) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
                for key, raw in c.execute('SELECT key,body FROM settings').fetchall():
                    try:
                        value = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    replacement = None
                    if key == 'rc53_ai_settings' and isinstance(value, dict):
                        replacement = dict(value, enabled=False, credential_status='not_checked', connection={'status': 'untested'})
                    elif key in ('rc5_auto_sync', 'rc5_automation', 'rc51_automation', 'automation_settings', 'desktop_automation') and isinstance(value, dict):
                        replacement = dict(value, mode='manual', enabled=False, check_on_open=False, notifications_enabled=False)
                    if replacement is not None and replacement != value:
                        changes[key] = {'original': _clean(value), 'restored': replacement}
                        c.execute('UPDATE settings SET body=? WHERE key=?', (json.dumps(replacement, ensure_ascii=False), key))
    return changes


def restore(snapshot, new_private, channel, *, allow_test_root=False):
    """Restore to one fresh channel root. Promotion remains a separate user action."""
    snapshot, manifest = _verify_snapshot(snapshot)
    target = _target(new_private, channel, allow_test_root)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _channel_locks(target), tempfile.TemporaryDirectory(prefix='.restore-', dir=target.parent) as temp:
        if target.exists():
            raise ValueError('lifecycle_target_exists_no_overwrite')
        stage = Path(temp) / 'private'
        stage.mkdir(mode=0o700)
        for row in manifest['files']:
            rel = Path(row['path'])
            dest = stage / rel
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(snapshot / rel, dest)
            dest.chmod(0o600)
            if dest.stat().st_size != row['bytes'] or _hash(dest) != row['sha256']:
                raise ValueError('lifecycle_snapshot_hash_mismatch')
        for name in ('data', 'logs', 'tmp', 'preferences', 'recordings'):
            (stage / name).mkdir(exist_ok=True, mode=0o700)
        # Only the exact verified downloads row may receive a new path.
        db = stage / 'data/history.sqlite3'
        mapped = 0
        if db.exists() and manifest['downloads']:
            with _write(db) as c:
                for row in manifest['downloads']:
                    location = row['original_path']
                    if row['classification'] == 'VERIFIED_MAPPING':
                        relative = Path(row['relative_path'])
                        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0] != 'data':
                            raise ValueError('lifecycle_download_relative_path_unsafe')
                        candidate = stage / relative
                        if candidate.stat().st_size != row['bytes'] or _hash(candidate) != row['sha256']:
                            raise ValueError('lifecycle_download_hash_mismatch')
                        location = str(target / relative)
                        mapped += 1
                    cursor = c.execute('UPDATE downloads SET path=? WHERE scope=? AND id=? AND version=? AND path=?', (location, row['scope'], row['id'], row['version'], row['original_path']))
                    if cursor.rowcount != 1:
                        raise ValueError('lifecycle_download_identity_conflict')
        config = dict(_clean(manifest['config']), data_root=str(target / 'data'), recordings_root=str(target / 'recordings'), app_channel=channel,
                      rc_offline=True, rc2_desktop=True, automatic_sync_enabled=False, notifications_enabled=False)
        _json(stage / 'config.json', config)
        _json(stage / 'channel.json', {'version': 1, 'channel': channel})
        schema = migrate_schema(stage)
        settings = _safety_settings(stage)
        receipt = {'version': 1, 'channel': channel, 'snapshot': str(snapshot), 'schema_migrations': schema,
                   'downloads_rebased': mapped, 'downloads_unavailable': len(manifest['downloads']) - mapped,
                   'settings_changes': settings, 'authority_switch': False, 'source_written': False,
                   'original_noncredential_config': manifest['config']}
        _json(stage / 'RESTORE.json', receipt)
        files = _files(stage, 'data')
        databases = {str(p.relative_to(stage)): _counts(p) for p in files if _database(p, stage)}
        stage.rename(target)
    return dict(receipt, target=str(target), databases=databases)


def migrate(source_private, new_private, channel, *, allow_running=False, allow_test_root=False):
    target = _target(new_private, channel, allow_test_root)
    snapshot = target.parent / (target.name + '-migration-backup-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup(source_private, snapshot, allow_running=allow_running)
    return restore(snapshot, target, channel, allow_test_root=allow_test_root)


@contextlib.contextmanager
def _channel_locks(private, create=False):
    from app_channels import channel_root
    handles = []
    try:
        paths = []
        # This location survives renaming the entire channel root. Native startup
        # must acquire it before creating the channel directory or config.
        if any(private == _root(channel_root(channel)) for channel in CHANNELS):
            paths.append((private.parent / ('.' + private.name + '.channel.lock'), True))
        paths.extend((private / 'data' / name, create) for name in ('.native-application.lock', '.workbench-writer.lock'))
        for path, may_create in paths:
            if not path.exists() and not may_create:
                continue
            handle = os.open(path, os.O_RDWR | os.O_NOFOLLOW | (os.O_CREAT if may_create else 0), 0o600)
            handles.append(handle)
            info = _safe_file(path)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('lifecycle_unsafe_channel_lock')
            try:
                lock_file(handle, exclusive=True, nonblocking=True)
            except (BlockingIOError, OSError):
                raise RuntimeError('lifecycle_channel_in_use_close_app_first') from None
        yield
    finally:
        for handle in handles:
            os.close(handle)


def _rebase_prepared(prepared, final):
    """Rebase only portable runtime configuration and exact download paths."""
    config = json.loads((prepared / 'config.json').read_text(encoding="utf-8"))
    config.update(data_root=str(final / 'data'), recordings_root=str(final / 'recordings'))
    _json(prepared / 'config.json', config)
    path = prepared / 'data/history.sqlite3'
    if path.exists():
        with _write(path) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='downloads'").fetchone():
                for scope, fid, revision, location in c.execute('SELECT scope,id,version,path FROM downloads').fetchall():
                    try:
                        relative = Path(location).relative_to(prepared / 'data')
                    except ValueError:
                        continue
                    if '..' in relative.parts:
                        raise ValueError('lifecycle_prepared_download_unsafe')
                    c.execute('UPDATE downloads SET path=? WHERE scope=? AND id=? AND version=? AND path=?',
                              (str(final / 'data' / relative), scope, fid, revision, location))


def activate_restore(snapshot, channel='beta', *, apply=False):
    """Plan or explicitly restore an existing closed Beta, preserving both copies.

    Stable is always plan-only. Fixed channel paths only; no arbitrary swap target.
    Both native and service locks stay held through backup, preparation and switch.
    """
    from app_channels import channel_root
    if channel not in CHANNELS:
        raise ValueError('lifecycle_invalid_channel')
    snapshot, manifest = _verify_snapshot(snapshot)
    target = _root(channel_root(channel))
    if snapshot == target or target in snapshot.parents:
        raise ValueError('lifecycle_snapshot_must_be_outside_channel')
    plan = {'operation': 'activate_restore', 'channel': channel, 'target': str(target),
            'snapshot': str(snapshot), 'applied': False, 'requires_closed_app': True,
            'preserves_current_data': True, 'stable_apply_allowed': False}
    if not apply:
        return plan
    if channel != 'beta':
        raise ValueError('lifecycle_stable_activation_not_authorized')
    if not target.is_dir():
        raise ValueError('lifecycle_existing_beta_required')
    marker = json.loads((target / 'channel.json').read_text(encoding="utf-8"))
    config = json.loads((target / 'config.json').read_text(encoding="utf-8"))
    if marker != {'version': 1, 'channel': channel} or config.get('app_channel') != channel:
        raise ValueError('lifecycle_channel_identity_mismatch')
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    previous = target.parent / ('Beta-before-restore-' + stamp)
    saved = target.parent / ('Beta-restore-backup-' + stamp)
    prepared = target.parent / ('.Beta-restored-' + stamp)
    with _channel_locks(target):
        # The lock is ours; backup still checks the source signature for changes.
        backup(target, saved, allow_running=True)
        try:
            restore(snapshot, prepared, channel, allow_test_root=True)
            _rebase_prepared(prepared, target)
            result = dict(plan, applied=True, previous_private=str(previous), pre_restore_backup=str(saved))
            _json(prepared / 'ACTIVATION.json', result)
            with _channel_locks(prepared, create=True):
                target.rename(previous)
                try:
                    prepared.rename(target)
                except BaseException:
                    previous.rename(target)
                    raise
        except BaseException:
            if prepared.exists():
                shutil.rmtree(prepared)
            raise
    return result
