"""Read-only course material comparisons from a private history snapshot."""
import argparse
from collections import OrderedDict, defaultdict
import hashlib
import json
import os
from pathlib import Path
import stat

from history_snapshot import history_snapshot
from local_files import anchored_stream, version

ISSUES = ('silently_replaced', 'local_hash_drift', 'missing_local_copy')
NOTICE = '依据本地同步历史，未向 Canvas 重新确认最新状态或老师是否已通知。'


def _local_hash(root, path):
    path = root / path
    if not path.is_relative_to(root) or '..' in path.parts:
        raise ValueError('local_file_unsafe')
    try:
        with anchored_stream(path) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('local_file_unsafe')
            checksum = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                checksum.update(block)
            return checksum.hexdigest()
    except FileNotFoundError:
        return None


def _course(root, downloads, changes, objects):
    issues = {kind: [] for kind in ISSUES}
    revisions = OrderedDict()
    for fid, rev, path, checksum in downloads:
        revisions[fid, rev] = dict(id=fid, version=rev, name=Path(path).name,
                                   path=path, hash8=checksum[:8])

    # Download versions are opaque hashes. Replay changes in insertion order
    # so that a late download of an old version cannot reverse a known update.
    def observe(fid, raw, **evidence):
        body = json.loads(raw)
        if str(body['id']) != fid:
            raise ValueError('file_identity_mismatch')
        rev = version(body)
        item = revisions.setdefault((fid, rev), dict(id=fid, version=rev, hash8=None))
        item.update(name=body.get('display_name') or body.get('filename') or item.get('name'),
                    folder_id=body.get('folder_id'), updated_at=body.get('updated_at'),
                    size=body.get('size'), **evidence)
        return item

    for fid, run, before, after in changes:
        if before:
            observe(fid, before)
        if after:
            item = observe(fid, after, run=run)
            revisions.move_to_end((fid, item['version']))

    for fid, body, state, last_seen in objects:
        item = observe(fid, body, state=state, last_seen=last_seen)
        if state == 'visible' and 'path' not in item:
            issues['missing_local_copy'].append(dict(item, reason='not_downloaded'))

    for fid, rev, path, checksum in downloads:
        item = revisions[fid, rev]
        raw_path = Path(path)
        if raw_path.is_absolute() and '..' not in raw_path.parts and not raw_path.is_relative_to(root):
            # 迁移存放位置或备份恢复后，旧版下载记录可能仍指向旧目录；绝不跨目录读取，仅标为旧位置待核对。
            issues['missing_local_copy'].append(dict(item, reason='outside_current_root'))
            continue
        actual = _local_hash(root, path)
        if actual is None:
            issues['missing_local_copy'].append(dict(item, reason='path_missing'))
        elif actual != checksum:
            issues['local_hash_drift'].append(dict(item, actual_hash8=actual[:8]))

    by_id = defaultdict(list)
    by_name = {}
    for item in revisions.values():
        fid, name = item['id'], item['name']
        by_id[fid].append(item)
        if not name:
            continue
        key = item.get('folder_id'), name
        old = by_name.get(key)
        by_name[key] = item
        if not old or old['id'] == fid:
            continue
        if old.get('state') == item.get('state') == 'visible' and old['last_seen'] == item['last_seen']:
            continue
        issues['silently_replaced'].append(dict(reason='same_name', old=old, new=item))

    for items in by_id.values():
        copies = [item for item in items if 'path' in item]
        if len(copies) >= 2:
            old, new = copies[-2:]
        elif len(items) >= 2 and items[-1]['name'] and items[-1]['name'] == items[-2]['name']:
            old, new = items[-2:]
        else:
            continue
        issues['silently_replaced'].append(dict(reason='same_id', old=old, new=new))
    return issues


def build_material_ledger(root, *, course_scope=None) -> dict:
    """Compare recorded versions and local bytes without refreshing Canvas."""
    requested_root = Path(root).absolute()
    root = requested_root.resolve()
    summary = dict.fromkeys(ISSUES, 0)
    courses = {}
    ledger = dict(status='empty', summary=summary, courses=courses, note=NOTICE)
    try:
        (root / 'history.sqlite3').lstat()
    except FileNotFoundError:
        return ledger

    condition = "scope GLOB 'course_?*'"
    params = ()
    if course_scope is not None:
        condition += ' AND scope=?'
        params = (course_scope,)

    # Finish the bounded snapshot before streaming potentially large datasets.
    rows = defaultdict(lambda: defaultdict(list))
    with history_snapshot(root) as db:
        for table, fields in (
            ('downloads', 'id,version,path,hash'),
            ('changes', 'id,run,before,after'),
            ('objects', 'id,body,state,last_seen'),
        ):
            sql = f'SELECT scope,{fields} FROM {table} WHERE {condition}'
            if table != 'downloads':
                sql += " AND kind='files'"
            for scope, *values in db.execute(sql + ' ORDER BY rowid', params):
                rows[scope][table].append(values)

    for scope, data in sorted(rows.items()):
        # Only canonicalize the caller's root (e.g. macOS /var). Keep
        # no-follow checks on every component supplied by the database.
        if requested_root != root:
            for row in data['downloads']:
                path = Path(row[2])
                if path.is_relative_to(requested_root):
                    row[2] = str(root / path.relative_to(requested_root))
        course = _course(root, data['downloads'], data['changes'], data['objects'])
        courses[scope] = course
        for kind in ISSUES:
            summary[kind] += len(course[kind])
    if courses:
        ledger['status'] = 'ok'
    return ledger


def _label(item):
    name = ' '.join((item['name'] or '未命名').splitlines()).replace('|', r'\|')
    return f"{name}（ID {item['id']}）"


def _revision(item):
    stamp = item.get('updated_at') or ''
    checksum = f"SHA-256 {item['hash8']}" if item['hash8'] else '无下载记录'
    return f"{stamp} 版本 {item['version'][:8]} · {checksum}".strip()


def render_ledger_markdown(ledger) -> str:
    counts = ledger['summary']
    lines = ['# 课件变更速报', '', ledger['note'], '',
             f"疑似静默替换 {counts['silently_replaced']} 项 · "
             f"本地哈希漂移 {counts['local_hash_drift']} 项 · "
             f"缺失本地副本 {counts['missing_local_copy']} 项"]
    if ledger['status'] == 'empty':
        lines.append('暂无可核对的课程文件历史。')
    for scope, course in ledger['courses'].items():
        lines.extend(['', f'## {scope}', ''])
        if not any(course.values()):
            lines.append('本次本地核对未发现上述异常。')
        if course['silently_replaced']:
            lines.extend(['| 旧版课件 | 旧版摘要 | 新版课件 | 新版摘要 |',
                          '| --- | --- | --- | --- |'])
            for change in course['silently_replaced']:
                old, new = change['old'], change['new']
                lines.append(f'| {_label(old)} | {_revision(old)} | {_label(new)} | {_revision(new)} |')
            lines.append('')
        if course['local_hash_drift']:
            lines.append('**本地哈希漂移** 可能有修改或损坏，请先保留个人批注，再核对原件。')
            for item in course['local_hash_drift']:
                lines.append(f"- {_label(item)} · {_revision(item)} → 本地 {item['actual_hash8']}")
        for item in course['missing_local_copy']:
            reason_map = {
                'path_missing': '下载路径已不存在',
                'outside_current_root': '记录位于旧存放目录，未跨目录核对',
            }
            reason = reason_map.get(item['reason'], '上次可见的版本尚未下载')
            lines.append(f'- {_label(item)} · {reason} · {_revision(item)}')
    return '\n'.join(lines).rstrip() + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='只读核对课程课件版本与本地副本')
    parser.add_argument('data_root', type=Path)
    parser.add_argument('--course', metavar='course_1')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    ledger = build_material_ledger(args.data_root, course_scope=args.course)
    if args.json:
        print(json.dumps(ledger, ensure_ascii=False, indent=2))
    else:
        print(render_ledger_markdown(ledger), end='')
