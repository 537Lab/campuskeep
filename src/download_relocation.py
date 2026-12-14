"""Explicit offline copy preparation; never opens the source SQLite database.

A fresh private destination is mandatory. Only verified download records are
rebased there. No install, server, sync, native action or evidence promotion.
"""
import collections
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import stat
import time
from pathlib import Path

from local_files import ID, SCOPE, HEX, anchored_stream, checked_path, version, history_snapshot
from reminder_local_candidates import safe_tree

MAX_FILE_BYTES = 1024 * 1024 * 1024
MAX_COPY_BYTES = 8 * 1024 * 1024 * 1024
COPY_SECONDS = 300
CHUNK = 1024 * 1024


def signature(info):
    return tuple(getattr(info, key) for key in
                 ('st_dev', 'st_ino', 'st_nlink', 'st_size', 'st_mtime_ns', 'st_ctime_ns'))


def regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _directory(path):
    directory = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in Path(path).absolute().parts[1:]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=directory)
            os.close(directory)
            directory = child
        return directory
    except BaseException:
        os.close(directory)
        raise


def _destination(source, destination):
    source, destination = Path(source).absolute(), Path(destination).absolute()
    if (not source.is_dir() or not safe_tree(source)
            or '..' in source.parts or '..' in destination.parts
            or source == destination or source in destination.parents
            or destination in source.parents or not safe_tree(destination.parent)):
        raise ValueError('relocation_unsafe_root')
    directory = _directory(destination.parent)
    try:
        os.mkdir(destination.name, 0o700, dir_fd=directory)
    finally:
        os.close(directory)
    # Never operate on an existing data directory, even if it appears empty.
    return source, destination


def _records(root):
    """Bounded per-record inspection; malformed mappings are never promoted."""
    objects, downloads, total = [], [], 0
    with history_snapshot(root) as connection:
        queries = (
            (objects, "SELECT scope,kind,id,CASE WHEN typeof(body)='text' AND length(body)<=2097152 AND length(CAST(body AS BLOB))<=2097152 THEN body ELSE NULL END AS body,hash FROM objects WHERE kind='files' OR kind GLOB 'module_file_*' OR kind GLOB 'referenced_file_*'",
             ('scope','kind','id','body','hash')),
            (downloads, 'SELECT scope,id,version,CASE WHEN length(CAST(path AS BLOB))<=4096 THEN path ELSE NULL END,hash FROM downloads',
             ('scope','id','version','path','hash')))
        for target, sql, fields in queries:
            for values in connection.execute(sql):
                if len(target) >= 50000:
                    raise ValueError('relocation_record_limit')
                total += sum(len(v.encode()) for v in values if isinstance(v,str))
                if total > 64 * 1024 * 1024:
                    raise ValueError('relocation_record_bytes_limit')
                target.append(dict(zip(fields, values)))
    return objects, downloads


def _writer(root, relative):
    """Create anchored private parents and one exclusive, no-follow file."""
    directory = _directory(root)
    try:
        for component in relative.parts[:-1]:
            try:
                os.mkdir(component, 0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=directory)
            info = os.fstat(child)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                os.close(child)
                raise ValueError('relocation_unsafe_destination')
            os.close(directory)
            directory = child
        fd = os.open(relative.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        return os.fdopen(fd, 'wb')
    finally:
        os.close(directory)


def _copy_verified(source, destination, row, size, deadline, remaining):
    path = checked_path(source, row)
    relative = path.relative_to(source)
    target = destination / relative
    if size > MAX_FILE_BYTES or size > remaining:
        raise ValueError('copy_resource_limit')
    created = False
    try:
        with anchored_stream(path) as stream:
            before = os.fstat(stream.fileno())
            if not regular(before) or signature(before) != signature(path.lstat()):
                raise ValueError('source_file_changed')
            if before.st_size != size:
                raise ValueError('file_size_mismatch')
            digest, total = hashlib.sha256(), 0
            with _writer(destination, relative) as output:
                created = True
                while True:
                    if time.monotonic() > deadline:
                        raise ValueError('copy_time_limit')
                    block = stream.read(CHUNK)
                    if not block:
                        break
                    total += len(block)
                    if total > size or total > remaining:
                        raise ValueError('file_size_mismatch')
                    digest.update(block)
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            if (total != size or digest.hexdigest() != row['hash']
                    or signature(before) != signature(os.fstat(stream.fileno()))):
                raise ValueError('content_hash_or_source_changed')
            checked_path(source, row)
            with anchored_stream(path) as current:
                if signature(before) != signature(os.fstat(current.fileno())):
                    raise ValueError('source_file_changed')
        # Written bytes must independently match, not merely the source stream.
        digest, total = hashlib.sha256(), 0
        with anchored_stream(target) as stream:
            before = os.fstat(stream.fileno())
            if not regular(before):
                raise ValueError('destination_file_unsafe')
            while True:
                if time.monotonic() > deadline:
                    raise ValueError('copy_time_limit')
                block = stream.read(CHUNK)
                if not block:
                    break
                total += len(block)
                if total > size:
                    raise ValueError('destination_file_changed')
                digest.update(block)
            if (total != size or digest.hexdigest() != row['hash']
                    or signature(before) != signature(os.fstat(stream.fileno()))):
                raise ValueError('destination_file_changed')
        return target, total
    except (OSError, ValueError):
        if created and safe_tree(target):
            target.unlink(missing_ok=True)
        raise


def prepare_download_copy(source_root, destination_root):
    """Return one classification per record; write only a freshly created copy.

    Caller owns this disposable directory and must discard it on a raised error.
    Nonverified records retain their original path, which the destination Catalog
    rejects as outside its root. No source/index freshness evidence is invented.
    """
    source, destination = _destination(source_root, destination_root)
    deadline = time.monotonic() + COPY_SECONDS
    # The only source SQL connection is to a guarded private snapshot.
    with history_snapshot(source) as source_db:
        target = destination / 'history.sqlite3'
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(target)) as target_db:
            def progress(status, remaining, total):
                if time.monotonic() > deadline:
                    raise ValueError('copy_time_limit')
            source_db.backup(target_db, pages=256, progress=progress)
    objects, downloads = _records(destination)
    duplicates = collections.Counter((r['scope'], r['id'], r['version']) for r in downloads)
    metadata = collections.defaultdict(list)
    for row in objects:
        try:
            if (not isinstance(row['body'], str) or not isinstance(row['hash'], str)
                    or hashlib.sha256(row['body'].encode()).hexdigest() != row['hash']):
                continue
            row['body'] = json.loads(row['body'])
        except (ValueError, TypeError):
            continue
        if (isinstance(row['body'], dict) and isinstance(row['scope'],str)
                and isinstance(row['id'],str) and SCOPE.fullmatch(row['scope']) and ID.fullmatch(row['id'])
                and row['kind'] in ('files', 'module_file_' + row['id'], 'referenced_file_' + row['id'])
                and str(row['body'].get('id')) == row['id']):
            metadata[(row['scope'], row['id'], version(row['body']))].append(row)
    results, updates, copied_bytes = [], [], 0
    for row in downloads:
        identity = (row['scope'], row['id'], row['version'])
        result = dict(scope=row['scope'], file_id=row['id'], version=row['version'])
        category, reason = 'UNVERIFIABLE', 'metadata_version_missing'
        if (not isinstance(row['scope'],str) or not SCOPE.fullmatch(row['scope'])
                or not isinstance(row['id'],str) or not ID.fullmatch(row['id'])
                or not isinstance(row['path'],str)):
            category, reason = 'UNSAFE', 'invalid_identity_or_path'
        elif not isinstance(row['version'],str) or not HEX.fullmatch(row['version']):
            category, reason = 'UNVERIFIABLE', 'invalid_version'
        elif duplicates[identity] != 1:
            category, reason = 'AMBIGUOUS', 'duplicate_download_identity'
        elif not isinstance(row['hash'], str) or not HEX.fullmatch(row['hash']):
            category, reason = 'UNVERIFIABLE', 'content_hash_missing'
        else:
            matches = metadata.get(identity, [])
            if len({m['hash'] for m in matches}) > 1:
                category, reason = 'AMBIGUOUS', 'conflicting_file_metadata'
            elif matches:
                size = matches[0]['body'].get('size')
                if type(size) is not int or size < 0:
                    reason = 'file_size_unverifiable'
                else:
                    try:
                        target, count = _copy_verified(source, destination, row, size,
                                                        deadline, MAX_COPY_BYTES - copied_bytes)
                        copied_bytes += count
                        updates.append((str(target), *identity))
                        category, reason = 'VERIFIED_MAPPING', 'identity_version_size_hash_verified'
                    except FileNotFoundError:
                        category, reason = 'MISSING', 'file_or_parent_missing'
                    except ValueError as error:
                        reason = str(error)
                        if reason == 'local_file_missing':
                            category = 'MISSING'
                        elif 'unsafe' in reason:
                            category = 'UNSAFE'
                    except OSError:
                        category, reason = 'UNSAFE', 'anchored_file_access_failed'
        results.append(dict(result, classification=category, reason=reason))
    with closing(sqlite3.connect(destination / 'history.sqlite3')) as connection:
        if connection.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0]:
            raise ValueError('relocation_copy_triggers_unsupported')
        connection.executemany('UPDATE downloads SET path=? WHERE scope=? AND id=? AND version=?', updates)
        for target, scope, fid, revision in updates:
            rows = connection.execute('SELECT path FROM downloads WHERE scope=? AND id=? AND version=?', (scope, fid, revision)).fetchall()
            if rows != [(target,)]:
                raise ValueError('relocation_copy_readback_failed')
        connection.commit()
        integrity = connection.execute('PRAGMA quick_check').fetchone()[0]
        if integrity != 'ok':
            raise ValueError('relocation_copy_integrity_failed')
    return {'records_total': len(results), 'counts': dict(collections.Counter(r['classification'] for r in results)),
            'reasons': dict(collections.Counter(r['reason'] for r in results)), 'copied_bytes': copied_bytes,
            'sqlite_integrity': integrity, 'records': results, 'source_written': False,
            'authority_promoted': False}
