"""Explicit, local-only legacy personal-state import with preview and undo.

Recognized sources are opened read-only. No credentials, provider, Reminders,
Canvas, installation or authority changes occur here. A preview is a private
receipt, never permission to apply all rows. Callers select each source value.
"""
from contextlib import closing, nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
try:
    import pwd
except ImportError:
    pwd = None
import re
import sqlite3
import stat
import time
from urllib.parse import urlsplit

SOURCE_SPECS = (
    ('campuskeep', '原 CampusKeep / Original CampusKeep', 'Library/Application Support/CampusKeep/data'),
    ('cityu-study', 'CityU Study', 'Library/Application Support/CityU-Study/data'),
    ('rc531', 'CampusKeep RC5.3.1', '.local/share/campuskeep-rc531-20261024/data'),
)
PERSONAL_FIELDS = {'status', 'note', 'personal_due', 'personal_due_override', 'snooze_until',
                   'reminder_offset', 'reminder_custom', 'offsets', 'source_hash'}
MANUAL_FIELDS = {'title', 'course', 'due_epoch', 'source'}
LABELS = {'status': '个人进度 / Progress', 'note': '个人备注 / Note',
          'personal_due': '个人目标日期 / Personal goal', 'personal_due_override': '使用个人目标 / Use personal goal',
          'snooze_until': '稍后处理 / Snooze until', 'reminder_offset': '提醒偏好 / Reminder preference',
          'reminder_custom': '自定义提醒 / Custom reminder', 'offsets': '提醒间隔 / Reminder offsets',
          'title': '标题 / Title', 'course': '课程 / Course', 'due_epoch': '计划日期 / Planned date',
          'source': '来源链接 / Source link', 'source_hash': '已查看版本 / Reviewed version',
          'content': '笔记 / Note'}
STATUS_LABELS = {'already-present': '已存在 / Already present', 'safe-new': '可新增 / Safe to add',
                 'conflict': '需要选择 / Choose a value', 'unidentified': '无法确认归属 / Identity unavailable'}


def _home():
    # Test harnesses may replace HOME; installed-data recognition follows the OS user.
    if pwd is None:
        return Path.home()
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def allowed_source_paths():
    return tuple(_home() / relative for _, _, relative in SOURCE_SPECS)


def _digest(value):
    return hashlib.sha256(_encode(value).encode()).hexdigest()


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _path(value):
    path = Path(value).expanduser().absolute()
    if path.resolve() != path:
        raise ValueError('legacy_symlink_path')
    return path


def _check_db_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('legacy_unsafe_file')


def _ro(path):
    _check_db_file(path)
    db = sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True, timeout=10)
    db.execute('PRAGMA query_only=ON')
    return db


def _schema(db, table, columns):
    found = {r[1] for r in db.execute('PRAGMA table_info(' + table + ')')}
    if not set(columns).issubset(found):
        raise ValueError('legacy_unsupported_structure')


def _states(db):
    _schema(db, 'task_state', ('key', 'body', 'updated'))
    _schema(db, 'notes', ('lecture', 'segment', 'body', 'updated'))
    if db.execute('PRAGMA user_version').fetchone()[0] > 1:
        raise ValueError('legacy_newer_schema')
    if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('legacy_integrity_failed')
    tasks = {}
    for key, body, updated in db.execute('SELECT key,body,updated FROM task_state ORDER BY key'):
        value = json.loads(body)
        if not isinstance(key, str) or not isinstance(value, dict):
            raise ValueError('legacy_invalid_personal_record')
        tasks[key] = {'value': value, 'body': body, 'updated': updated}
    notes = {}
    for lecture, segment, body, updated in db.execute('SELECT lecture,segment,body,updated FROM notes ORDER BY lecture,segment'):
        value = json.loads(body)
        if not isinstance(lecture, str) or not isinstance(segment, str) or not isinstance(value, dict):
            raise ValueError('legacy_invalid_note')
        notes[_encode([lecture, segment])] = {'value': value, 'body': body, 'updated': updated}
    return {'tasks': tasks, 'notes': notes}


def _index(root):
    path = root / 'assistant_shared/STUDY_INDEX.json'
    _path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'items': [], 'decks': []}
    if not isinstance(data, dict) or not isinstance(data.get('items', []), list) or not isinstance(data.get('decks', []), list):
        raise ValueError('legacy_invalid_source_index')
    return data


def _origin(url):
    try:
        parsed = urlsplit(url)
        return parsed.scheme + '://' + parsed.netloc.lower() if parsed.scheme == 'https' and parsed.hostname and not parsed.username else None
    except (ValueError, TypeError):
        return None


def _identity(root, index, diagnostics=None):
    """Derive provenance from independently structured history, never a title."""
    result = {}
    # These labels are display-only; source identity never depends on a name.
    course_labels={row.get('scope'):row.get('course') or row.get('course_code') or row.get('name')
                   for row in index.get('courses',[]) if isinstance(row,dict)}
    for row in index.get('items',[]):
        if isinstance(row,dict) and row.get('course'):
            course_labels.setdefault(str(row.get('key','')).split('/')[0],row['course'])
    history = root / 'history.sqlite3'
    if not history.is_file():
        return result
    with closing(_ro(history)) as db:
        db.execute('BEGIN')
        _schema(db, 'objects', ('scope', 'kind', 'id', 'body', 'hash'))
        for scope, kind, oid, body, digest in db.execute("SELECT scope,kind,id,body,hash FROM objects WHERE kind IN ('assignments','announcements','files','pages')"):
            if hashlib.sha256(body.encode()).hexdigest() != digest:
                if diagnostics is not None:
                    diagnostics[scope + '/' + kind + '/' + oid] = 'source_hash_mismatch'
                continue
            raw = json.loads(body)
            if not isinstance(raw, dict) or str(raw.get('id')) != oid or not re.fullmatch(r'course_\d+', scope):
                continue
            cid = scope.removeprefix('course_')
            if raw.get('course_id') is not None and str(raw['course_id']) != cid:
                continue
            url = raw.get('html_url') or raw.get('url')
            origin = _origin(url)
            # The URL must independently bind the course and exact object id.
            parsed = urlsplit(url or '')
            kind_path = {'assignments': 'assignments', 'announcements': 'discussion_topics', 'files': 'files', 'pages': 'pages'}[kind]
            if not origin or not re.search(r'/courses/' + re.escape(cid) + '/' + kind_path + '/' + re.escape(oid) + r'(?:/|$)', parsed.path):
                continue
            key = scope + '/' + kind + '/' + oid
            result[key] = {'origin': origin, 'course_id': cid, 'kind': kind, 'object_id': oid,
                           'course_label':next(iter(re.findall(r'[A-Z]{2,5}\d{4,6}',str(course_labels.get(scope) or ''))), '课程 '+cid),
                           'title': str(raw.get('name') or raw.get('title') or '旧记录 / Legacy record'),
                           'source': origin + parsed.path}
    return result


def _read(root):
    with closing(_ro(root / 'workbench.sqlite3')) as db:
        db.execute('BEGIN')
        state = _states(db)
    index = _index(root)
    errors = {}
    identities = _identity(root, index, errors)
    payload = {'state': state, 'index': index, 'identities': identities, 'identity_errors': errors}
    return dict(payload, digest=_digest(payload))


def _source_context(root):
    import rc_runtime
    capability = getattr(rc_runtime, 'legacy_source_read', None)
    return capability(root) if capability else nullcontext()


def _personal(value, manual=False):
    fields = PERSONAL_FIELDS | (MANUAL_FIELDS if manual else set())
    result = {k: v for k, v in value.items() if k in fields}
    if result.get('status', 'todo') not in ('todo', 'doing', 'waiting', 'done', 'archived'):
        raise ValueError('legacy_invalid_progress')
    for field in ('note', 'title', 'course', 'source', 'source_hash'):
        if field in result and (not isinstance(result[field], str) or len(result[field]) > (20000 if field == 'note' else 2000)):
            raise ValueError('legacy_invalid_text')
    if manual and (not result.get('title') or not result.get('course')):
        raise ValueError('legacy_incomplete_manual_identity')
    for field in ('personal_due', 'snooze_until', 'due_epoch', 'reminder_custom'):
        val = result.get(field)
        if val is not None and (type(val) not in (int, float) or not math.isfinite(val) or val < 0 or val > 253402300799):
            raise ValueError('legacy_invalid_date')
    if 'personal_due_override' in result and type(result['personal_due_override']) is not bool:
        raise ValueError('legacy_invalid_date')
    if 'offsets' in result and (not isinstance(result['offsets'], list) or len(result['offsets']) > 10 or any(type(x) is not int or x < 0 or x > 43200 for x in result['offsets'])):
        raise ValueError('legacy_invalid_reminder')
    if result.get('reminder_offset', 'off') not in ('off', '1', '3', 'custom'):
        raise ValueError('legacy_invalid_reminder')
    return result


def _display(value):
    out = {}
    for key, val in value.items():
        if key not in LABELS:
            continue
        if key in ('personal_due', 'due_epoch', 'snooze_until') and isinstance(val, (int, float)):
            import datetime as dt
            val = dt.datetime.fromtimestamp(val, dt.timezone.utc).astimezone().isoformat()
        if key == 'status':
            val = {'todo': '未开始 / To do', 'doing': '进行中 / In progress', 'waiting': '等待 / Waiting', 'done': '已完成 / Done', 'archived': '已归档 / Archived'}.get(val, val)
        out[LABELS[key]] = val
    return out


def _source_error(exc):
    if isinstance(exc, PermissionError):
        return 'access_denied', '没有读取旧数据的权限；未导入任何数据。 / Access to old data denied; nothing imported.'
    if isinstance(exc, FileNotFoundError):
        return 'not_found', '未找到此旧版本的数据文件。 / Data files for this old version were not found.'
    if str(exc) == 'legacy_newer_schema':
        return 'newer_schema', '旧数据来自更新的数据格式；请先更新 CampusKeep。 / Data uses a newer format; update CampusKeep first.'
    if str(exc) == 'legacy_integrity_failed' or isinstance(exc, sqlite3.DatabaseError) and 'malformed' in str(exc):
        return 'integrity_failed', '旧数据库未通过完整性检查；请保留原件。 / Old database failed integrity checks; preserve the original.'
    if str(exc) in ('legacy_unsafe_file', 'legacy_symlink_path'):
        return 'unsafe_path', '旧数据路径不是可确认的普通文件；未读取。 / Old data path is not a verified regular file; not read.'
    if isinstance(exc, sqlite3.OperationalError):
        return 'read_failed', '旧数据库暂时无法读取，可能正忙或权限不足。 / Old database cannot be read; it may be busy or access restricted.'
    return 'unsupported_structure', '旧数据格式不受支持或内容不完整；未导入任何数据。 / Old data structure unsupported or incomplete; nothing imported.'


class LegacyImporter:
    def __init__(self, target, sources=None):
        self.root = _path(target if isinstance(target, (str, bytes, os.PathLike)) else target.root)
        self.path = self.root / 'workbench.sqlite3'
        self.private = self.root / 'legacy-import'
        self.specs = [(sid, label, _home() / rel) for sid, label, rel in SOURCE_SPECS]
        if sources is not None:
            # Explicit roots may select recognized sources; never grant arbitrary file access.
            selected = {_path(p) for p in sources}
            if not selected.issubset(set(allowed_source_paths())):
                raise ValueError('legacy_unrecognized_source')
            self.specs = [s for s in self.specs if s[2] in selected]
        if self.root in allowed_source_paths():
            raise ValueError('legacy_target_is_source')

    def _save(self, name, value):
        if self.private.resolve() != self.private:
            raise ValueError('legacy_symlink_path')
        self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.private / name
        if path.is_symlink():
            raise ValueError('legacy_symlink_path')
        tmp = self.private / (name + '.tmp-' + str(time.time_ns()))
        try:
            with tmp.open('x') as stream:
                os.chmod(tmp, 0o600)
                stream.write(_encode(value))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def preview(self):
        target = _read(self.root)
        records, sources, internal = [], [], {}
        for sid, label, root in self.specs:
            summary = {'id': sid, 'label': label, 'readable': False, 'count': None, 'errors': [], 'counts': {s: 0 for s in STATUS_LABELS}}
            sources.append(summary)
            try:
                _path(root)
                with _source_context(root):
                    source = _read(root)
                summary.update(readable=True, count=len(source['state']['tasks']) + len(source['state']['notes']), task_count=len(source['state']['tasks']), note_count=len(source['state']['notes']))
                for key, row in source['state']['tasks'].items():
                    value = row['value']; manual = key.startswith('manual/')
                    reason = None; reason_code = None; identity = source['identities'].get(key); target_identity = target['identities'].get(key)
                    try:
                        patch = _personal(value, manual)
                    except (ValueError, TypeError):
                        patch = {}; reason_code = 'unsupported_personal_record'; reason = '个人记录格式不支持 / Unsupported personal record'
                    if not patch:
                        reason_code = reason_code or 'reminder_metadata_only'
                        reason = reason or '仅有旧系统提醒关联，无个人进度或备注 / Reminder linkage only; no personal progress or note'
                    if manual:
                        if not re.fullmatch(r'manual/(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})', key):
                            reason_code = 'local_identity_unavailable'
                            reason = '旧版本地编号无法跨版本确认 / Local identifier cannot be matched across versions'
                        elif key in target['state']['tasks']:
                            existing = target['state']['tasks'][key]['value']
                            if (existing.get('course'), existing.get('source', '')) != (value.get('course'), value.get('source', '')):
                                reason_code = 'manual_identity_conflict'
                                reason = '个人 UUID 的课程或来源不一致 / Manual UUID has different course or source'
                    elif not identity or not target_identity or any(identity[k] != target_identity[k] for k in ('origin', 'course_id', 'kind', 'object_id')):
                        reason_code = reason_code or source.get('identity_errors', {}).get(key) or 'source_identity_unavailable'
                        reason = reason or ('旧来源校验不一致，不能确认归属 / Source checksum mismatch; identity unconfirmed' if reason_code == 'source_hash_mismatch' else '课程、原始编号和来源无法同时匹配 / Course, original ID and source cannot all be matched')
                    # Metadata-only rows are retained in the preview, never turned into tasks.
                    before_row = target['state']['tasks'].get(key)
                    before = before_row['value'] if before_row else {}
                    after = dict(before, **patch)
                    if manual and not before_row:
                        after.update(native_enabled=False, pending_native=False)
                    status = 'unidentified' if reason else 'already-present' if before_row and all(before.get(k) == v and k in before for k, v in patch.items()) else 'conflict' if any(k in before and before[k] != v for k, v in patch.items()) else 'safe-new'
                    recid = _digest([sid, 'task', key])
                    title = value.get('title') if manual else (identity or {}).get('title')
                    course = value.get('course') if manual else (identity.get('course_label') if identity else '课程未确认 / Unidentified course')
                    rec = {'id': recid, 'identity_group': _digest(['task', key]), 'source_id': sid, 'source_label': label, 'kind': 'task', 'identity_kind': 'manual_uuid' if manual else 'source_object',
                           'title': title or '旧个人记录 / Legacy personal record', 'course': course, 'status': status, 'status_label': STATUS_LABELS[status],
                           'reason': reason, 'reason_code': reason_code, 'before': _display(before), 'after': _display(after),
                           'changes': [{'label': LABELS[k], 'before': _display({k: before.get(k)}).get(LABELS[k]), 'after': _display({k: v}).get(LABELS[k])} for k, v in patch.items() if k not in before or before[k] != v],
                           'allowed_actions': ['keep_beta', 'use_source'] if status in ('safe-new', 'conflict') else ['keep_beta']}
                    records.append(rec); summary['counts'][status] += 1
                    internal[recid] = {'source_id': sid, 'source_root': str(root), 'source_digest': source['digest'], 'kind': 'task', 'key': key, 'before': before_row, 'after': after, 'status': status}
                for key, row in source['state']['notes'].items():
                    lecture, segment = json.loads(key)
                    # Notes need an exact source-object identity in both stores.
                    si = source['identities'].get(lecture); ti = target['identities'].get(lecture)
                    reason = None if si and ti and all(si[k] == ti[k] for k in ('origin', 'course_id', 'kind', 'object_id')) else '笔记关联的原始资料无法确认 / Note source identity unavailable'
                    before = target['state']['notes'].get(key)
                    status = 'unidentified' if reason else 'already-present' if before and before['value'] == row['value'] else 'conflict' if before else 'safe-new'
                    recid = _digest([sid, 'note', key])
                    records.append({'id': recid, 'identity_group': _digest(['note', key]), 'source_id': sid, 'source_label': label, 'kind': 'note', 'identity_kind': 'source_note', 'title': (si or {}).get('title', '旧笔记 / Legacy note'), 'course': 'Course ' + si['course_id'] if si else '课程未确认 / Unidentified course', 'status': status, 'status_label': STATUS_LABELS[status], 'reason': reason, 'reason_code': 'note_identity_unavailable' if reason else None,
                                    'before': _display({'content': before['value'] if before else None}), 'after': _display({'content': row['value']}),
                                    'changes': [{'label': LABELS['content'], 'before': before['value'] if before else None, 'after': row['value']}], 'allowed_actions': ['keep_beta', 'use_source'] if status in ('safe-new', 'conflict') else ['keep_beta']})
                    internal[recid] = {'source_id': sid, 'source_root': str(root), 'source_digest': source['digest'], 'kind': 'note', 'key': key, 'before': before, 'after': row['value'], 'status': status}
                    summary['counts'][status] += 1
            except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
                code, message = _source_error(exc)
                summary.update(error_code=code, errors=[message])
        # Competing source values for one identity must never silently choose a source.
        groups = {}
        for recid, row in internal.items():
            if row['status'] in ('safe-new', 'conflict'):
                groups.setdefault((row['kind'], row['key']), []).append(recid)
        for ids in groups.values():
            if len({_encode(internal[i]['after']) for i in ids}) > 1:
                for rec in records:
                    if rec['id'] in ids:
                        old = rec['status']; rec.update(status='conflict', status_label=STATUS_LABELS['conflict'], reason_code='multiple_sources_conflict', reason='旧来源之间有不同值，请选择一个来源 / Old sources differ; choose one source')
                        internal[rec['id']]['status'] = 'conflict'
                        summary = next(s for s in sources if s['id'] == rec['source_id'])
                        summary['counts'][old] -= 1; summary['counts']['conflict'] += 1
        snapshot = {'version': 1, 'target_root': str(self.root), 'target_digest': target['digest'], 'sources': sources, 'records': records, 'internal': internal}
        snapshot_id = _digest(snapshot)
        self._save('preview-' + snapshot_id + '.json', snapshot)
        return {'snapshot_id': snapshot_id, 'sources': sources, 'records': records,
                'counts': {s: sum(r['status'] == s for r in records) for s in STATUS_LABELS},
                'scope': '只预览个人数据；旧系统提醒关联与无法确认归属的资料不会导入。 / Personal-state preview only; reminder links and unidentified records cannot be imported.',
                'applied': False}

    def _preview(self, snapshot_id):
        if not re.fullmatch('[a-f0-9]{64}', str(snapshot_id)):
            raise ValueError('legacy_invalid_preview')
        path = self.private / ('preview-' + snapshot_id + '.json')
        if self.private.resolve() != self.private or path.is_symlink():
            raise ValueError('legacy_symlink_path')
        snapshot = json.loads(path.read_text(encoding='utf-8'))
        if _digest(snapshot) != snapshot_id or snapshot.get('target_root') != str(self.root):
            raise ValueError('legacy_invalid_preview')
        return snapshot

    def apply(self, snapshot_id, actions):
        if not isinstance(actions, dict) or any(v not in ('keep_beta', 'use_source') for v in actions.values()):
            raise ValueError('legacy_explicit_choices_required')
        snapshot = self._preview(snapshot_id)
        if any(k not in snapshot['internal'] for k in actions):
            raise ValueError('legacy_unknown_choice')
        selected = {k: snapshot['internal'][k] for k, action in actions.items() if action == 'use_source'}
        if any(r['status'] not in ('safe-new', 'conflict') for r in selected.values()):
            raise ValueError('legacy_unidentified_or_present')
        receipt_id = _digest([snapshot_id, actions])
        _check_db_file(_path(self.path))
        with closing(sqlite3.connect(self.path, timeout=20)) as db:
            db.execute('BEGIN IMMEDIATE')
            exists = db.execute("SELECT name FROM sqlite_master WHERE name='legacy_import_receipts'").fetchone()
            if exists:
                previous = db.execute('SELECT body FROM legacy_import_receipts WHERE id=?', (receipt_id,)).fetchone()
                if previous:
                    return dict(json.loads(previous[0]), repeated=True)
            if not selected:
                db.rollback()
                return {'receipt_id': None, 'status': 'unchanged', 'changed': 0}
            if _read(self.root)['digest'] != snapshot['target_digest']:
                raise ValueError('legacy_target_changed_preview_again')
            for root in {r['source_root'] for r in selected.values()}:
                if _path(root) not in allowed_source_paths():
                    raise ValueError('legacy_unrecognized_source')
                with _source_context(Path(root)):
                    digest = _read(Path(root))['digest']
                if any(r['source_digest'] != digest for r in selected.values() if r['source_root'] == root):
                    raise ValueError('legacy_source_changed_preview_again')
            unique = {}
            for recid, row in selected.items():
                identity = (row['kind'], row['key'])
                if identity in unique and unique[identity]['after'] != row['after']:
                    raise ValueError('legacy_choose_one_source_per_record')
                unique[identity] = row
            self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.private.resolve() != self.private:
                raise ValueError('legacy_symlink_path')
            backup = self.private / ('before-' + receipt_id + '-' + str(time.time_ns()) + '.sqlite3')
            with closing(_ro(self.path)) as reader, closing(sqlite3.connect(backup)) as dest:
                reader.backup(dest)
                if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('legacy_backup_failed')
            backup.chmod(0o600)
            db.execute('CREATE TABLE IF NOT EXISTS legacy_import_receipts(id TEXT PRIMARY KEY,body TEXT NOT NULL)')
            at = time.time(); changes = []
            for row in unique.values():
                value = row['after']; body = _encode(value)
                if row['kind'] == 'task':
                    db.execute('INSERT OR REPLACE INTO task_state(key,body,updated) VALUES(?,?,?)', (row['key'], body, at))
                else:
                    lecture, segment = json.loads(row['key'])
                    db.execute('INSERT OR REPLACE INTO notes(lecture,segment,body,updated) VALUES(?,?,?,?)', (lecture, segment, body, at))
                changes.append({'kind': row['kind'], 'key': row['key'], 'before': row['before'], 'after': {'value': value, 'body': body, 'updated': at}})
            receipt = {'receipt_id': receipt_id, 'snapshot_id': snapshot_id, 'status': 'applied', 'changed': len(changes), 'at': at, 'backup': str(backup), 'changes': changes}
            db.execute('INSERT INTO legacy_import_receipts VALUES(?,?)', (receipt_id, _encode(receipt)))
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('legacy_apply_integrity_failed')
            db.commit()
        return receipt

    def status(self):
        """Target-only result; safe for overview/restart without legacy reads."""
        with closing(_ro(self.path)) as db:
            if not db.execute("SELECT name FROM sqlite_master WHERE name='legacy_import_receipts'").fetchone():
                return {'receipt_id': None, 'status': 'never_imported', 'changed': 0, 'at': None, 'backup_available': False}
            rows = db.execute('SELECT body FROM legacy_import_receipts ORDER BY rowid DESC LIMIT 1').fetchall()
        if not rows:
            return {'receipt_id': None, 'status': 'never_imported', 'changed': 0, 'at': None, 'backup_available': False}
        value = json.loads(rows[0][0])
        backup = Path(value['backup'])
        return {**{key: value.get(key) for key in ('receipt_id', 'status', 'changed', 'at')},
                'backup_available': backup.parent == self.private and backup.is_file() and not backup.is_symlink()}

    def last_result(self):
        return self.status()

    def undo(self, receipt_id):
        if not re.fullmatch('[a-f0-9]{64}', str(receipt_id)):
            raise ValueError('legacy_invalid_receipt')
        _check_db_file(_path(self.path))
        with closing(sqlite3.connect(self.path, timeout=20)) as db:
            db.execute('BEGIN IMMEDIATE')
            _schema(db, 'legacy_import_receipts', ('id', 'body'))
            found = db.execute('SELECT body FROM legacy_import_receipts WHERE id=?', (receipt_id,)).fetchone()
            if not found:
                raise ValueError('legacy_receipt_not_found')
            receipt = json.loads(found[0])
            if receipt['status'] == 'undone':
                return dict(receipt, repeated=True)
            state = _states(db)
            for row in receipt['changes']:
                current = state['tasks' if row['kind'] == 'task' else 'notes'].get(row['key'])
                if current != row['after']:
                    raise ValueError('legacy_undo_conflict_personal_edits_preserved')
            for row in receipt['changes']:
                before = row['before']
                if row['kind'] == 'task':
                    db.execute('DELETE FROM task_state WHERE key=?', (row['key'],))
                    if before:
                        db.execute('INSERT INTO task_state VALUES(?,?,?)', (row['key'], before['body'], before['updated']))
                else:
                    lecture, segment = json.loads(row['key'])
                    db.execute('DELETE FROM notes WHERE lecture=? AND segment=?', (lecture, segment))
                    if before:
                        db.execute('INSERT INTO notes VALUES(?,?,?,?)', (lecture, segment, before['body'], before['updated']))
            receipt.update(status='undone', undone_at=time.time())
            db.execute('UPDATE legacy_import_receipts SET body=? WHERE id=?', (_encode(receipt), receipt_id))
            db.commit()
            return receipt
