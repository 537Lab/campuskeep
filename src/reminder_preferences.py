"""Noncredential reminder selection policy. No native/integration actions."""
import contextlib
from platform_compat import lock_file
import hashlib
import json
import os
import stat
import threading
import uuid
from ui_preferences import directory, checked
from reminder_policy import DEFAULTS, validate as validate_values

FILE = 'reminder_policy.json'
MAX_BYTES = 4096
_PROCESS_LOCK = threading.RLock()


def read_at(directory_fd):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    except FileNotFoundError:
        return {'status': 'DEFAULT', 'values': validate_values(DEFAULTS), 'revision': 'missing', 'writable': True}
    try:
        checked(os.fstat(fd))
        raw = os.read(fd, MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('preferences_unavailable')
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != {'schema_version', 'values'} or type(record['schema_version']) is not int or record['schema_version'] != 1:
            raise ValueError('preferences_invalid')
        values = validate_values(record['values'])
        return {'status': 'SAVED', 'values': values, 'revision': hashlib.sha256(raw).hexdigest(), 'writable': True}
    finally:
        os.close(fd)


def _snapshot():
    try:
        with directory() as fd:
            return read_at(fd)
    except FileNotFoundError:
        return {'status': 'DEFAULT', 'values': validate_values(DEFAULTS), 'revision': 'missing', 'writable': True}
    except (OSError, ValueError, UnicodeError):
        return {'status': 'UNKNOWN', 'values': None, 'revision': None, 'writable': False}


def _save(payload):
    if not isinstance(payload, dict) or set(payload) != {'values', 'revision'}:
        raise ValueError('preferences_invalid')
    values = validate_values(payload['values'])
    if not isinstance(payload['revision'], str):
        raise ValueError('preferences_invalid')
    try:
        with directory(create=True) as fd:
            try:
                lock = os.open(FILE + '.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=fd)
            except FileExistsError:
                lock = os.open(FILE + '.lock', os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                checked(os.fstat(lock))
                lock_file(lock, exclusive=True, nonblocking=False)
                current = read_at(fd)
                if payload['revision'] != current['revision']:
                    raise ValueError('preferences_conflict')
                raw = (json.dumps({'schema_version': 1, 'values': values}, sort_keys=True) + '\n').encode()
                temporary = '.' + FILE + '.' + uuid.uuid4().hex
                try:
                    out = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    with os.fdopen(out, 'wb') as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    # All cooperating UI writers hold the same lock. Check again
                    # before replacement to reject a changed/unsafe destination.
                    if read_at(fd)['revision'] != current['revision']:
                        raise ValueError('preferences_conflict')
                    os.replace(temporary, FILE, src_dir_fd=fd, dst_dir_fd=fd)
                finally:
                    try: os.unlink(temporary, dir_fd=fd)
                    except FileNotFoundError: pass
                # Replacement is the commit point. A directory-flush limitation
                # cannot turn a completed save into a reported rollback.
                try: os.fsync(fd)
                except OSError: pass
                return {'status': 'SAVED', 'values': values, 'revision': hashlib.sha256(raw).hexdigest(), 'writable': True}
            finally:
                os.close(lock)
    except (OSError, UnicodeError):
        raise ValueError('preferences_unavailable') from None
    except ValueError as error:
        if str(error) == 'preferences_conflict':
            raise
        raise ValueError('preferences_unavailable') from None


def snapshot():
    with _PROCESS_LOCK:
        return _snapshot()


def save(payload):
    with _PROCESS_LOCK:
        return _save(payload)
