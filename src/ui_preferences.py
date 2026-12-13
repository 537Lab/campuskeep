"""Noncredential display preferences: one app-owned file, no integration config."""
import contextlib
import hashlib
import json
import os
import stat
import sys
import threading
import uuid
import copy
from platform_compat import lock_file, unlock_file, verify_safe_tree_windows
from settings import base_dir

MODULE_DEFAULTS = {'overview': True, 'news': True, 'tasks': True, 'files': True,
                   'classroom': False, 'ai': False}
DEFAULTS = {'news_initial_count': 50, 'timeline_initial_count': 30, 'timeline_highlights_only': False,
            'module_visibility': MODULE_DEFAULTS, 'ai_announcement_enabled': False}
FILE = 'ui_preferences.json'
MAX_BYTES = 4096
_PROCESS_LOCK = threading.RLock()


def validate_values(value):
    base = set(DEFAULTS) - {'module_visibility', 'ai_announcement_enabled'}
    allowed = (base, base | {'module_visibility'}, base | {'ai_announcement_enabled'}, set(DEFAULTS))
    if not isinstance(value, dict) or set(value) not in allowed:
        raise ValueError('preferences_invalid')
    for key in ('news_initial_count', 'timeline_initial_count'):
        if type(value[key]) is not int or not 10 <= value[key] <= 100:
            raise ValueError('preferences_invalid')
    if type(value['timeline_highlights_only']) is not bool:
        raise ValueError('preferences_invalid')
    modules = value.get('module_visibility', MODULE_DEFAULTS)
    if not isinstance(modules, dict) or set(modules) != set(MODULE_DEFAULTS) or any(type(v) is not bool for v in modules.values()):
        raise ValueError('preferences_invalid')
    if type(value.get('ai_announcement_enabled', False)) is not bool:
        raise ValueError('preferences_invalid')
    return dict(value, module_visibility=dict(modules), ai_announcement_enabled=value.get('ai_announcement_enabled', False))


@contextlib.contextmanager
def directory(create=False):
    # Fixed application root only; never a path supplied by browser/config.
    root = base_dir().absolute()
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in root.parts[1:]:
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try: os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError: pass
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        if os.fstat(fd).st_uid != os.getuid() or os.fstat(fd).st_mode & 0o022:
            raise ValueError('preferences_unavailable')
        yield fd
    finally:
        os.close(fd)


def checked(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_size > MAX_BYTES):
        raise ValueError('preferences_unavailable')


def read_at(directory_fd):
    try:
        fd = os.open(FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    except FileNotFoundError:
        return {'status': 'DEFAULT', 'values': copy.deepcopy(DEFAULTS), 'revision': 'missing', 'writable': True}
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
    if sys.platform == 'win32':
        try:
            root = verify_safe_tree_windows(base_dir())
            p = root / FILE
            if not p.is_file():
                return {'status': 'DEFAULT', 'values': copy.deepcopy(DEFAULTS), 'revision': 'missing', 'writable': True}
            raw = p.read_bytes()
            if len(raw) > MAX_BYTES:
                raise ValueError('preferences_unavailable')
            record = json.loads(raw)
            if not isinstance(record, dict) or set(record) != {'schema_version', 'values'} or type(record['schema_version']) is not int or record['schema_version'] != 1:
                raise ValueError('preferences_invalid')
            return {'status': 'SAVED', 'values': validate_values(record['values']), 'revision': hashlib.sha256(raw).hexdigest(), 'writable': True}
        except (OSError, ValueError, UnicodeError):
            return {'status': 'UNKNOWN', 'values': None, 'revision': None, 'writable': False}
    try:
        with directory() as fd:
            return read_at(fd)
    except FileNotFoundError:
        return {'status': 'DEFAULT', 'values': copy.deepcopy(DEFAULTS), 'revision': 'missing', 'writable': True}
    except (OSError, ValueError, UnicodeError):
        return {'status': 'UNKNOWN', 'values': None, 'revision': None, 'writable': False}


def _save(payload):
    if not isinstance(payload, dict) or set(payload) != {'values', 'revision'}:
        raise ValueError('preferences_invalid')
    values = validate_values(payload['values'])
    explicit_modules = 'module_visibility' in payload['values']
    explicit_ai = 'ai_announcement_enabled' in payload['values']
    if not isinstance(payload['revision'], str):
        raise ValueError('preferences_invalid')
    if sys.platform == 'win32':
        root = verify_safe_tree_windows(base_dir())
        root.mkdir(parents=True, exist_ok=True)
        lock_p = root / (FILE + '.lock')
        with lock_p.open('a+b') as lfh:
            if not lfh.tell(): lfh.write(b'\x00'); lfh.flush()
            lock_file(lfh, exclusive=True)
            try:
                current = _snapshot()
                if current['status'] == 'UNKNOWN': raise ValueError('preferences_unavailable')
                if payload['revision'] != current['revision']: raise ValueError('preferences_conflict')
                if not explicit_modules: values['module_visibility'] = dict(current['values']['module_visibility'])
                if not explicit_ai: values['ai_announcement_enabled'] = current['values']['ai_announcement_enabled']
                raw = (json.dumps({'schema_version': 1, 'values': values}, sort_keys=True) + '\n').encode()
                tmp = root / ('.' + FILE + '.' + uuid.uuid4().hex)
                try:
                    tmp.write_bytes(raw)
                    tmp.replace(root / FILE)
                finally:
                    try: tmp.unlink()
                    except FileNotFoundError: pass
                return {'status': 'SAVED', 'values': values, 'revision': hashlib.sha256(raw).hexdigest(), 'writable': True}
            finally:
                unlock_file(lfh)
    try:
        with directory(create=True) as fd:
            try:
                lock = os.open(FILE + '.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=fd)
            except FileExistsError:
                lock = os.open(FILE + '.lock', os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                checked(os.fstat(lock))
                lock_file(lock, exclusive=True)
                current = read_at(fd)
                if payload['revision'] != current['revision']:
                    raise ValueError('preferences_conflict')
                if not explicit_modules:
                    values['module_visibility'] = dict(current['values']['module_visibility'])
                if not explicit_ai:
                    values['ai_announcement_enabled'] = current['values']['ai_announcement_enabled']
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
