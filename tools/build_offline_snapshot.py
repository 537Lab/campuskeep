#!/usr/bin/env python3
"""Build a self-contained offline replay package inside an RC2 private root.

The real capture stays private: payloads are copied into the RC2 root and the
manifest uses only paths relative to that package. Synthetic records are
validated and must carry the visible ``【合成测试】`` marker.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil

SCHEMA = 'campuskeep.offline-replay.v1'
MARKER = '【合成测试】'


def instant(value):
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def stamp(path):
    return dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text())


def validate_records(rows, course_id, kind):
    if not isinstance(rows, list) or not rows:
        raise SystemExit(kind + '_records_required')
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('id'), int) or isinstance(row.get('id'), bool):
            raise SystemExit(kind + '_identity_invalid')
        if str(row['id']) in seen:
            raise SystemExit(kind + '_duplicate_identity')
        seen.add(str(row['id']))
        if course_id and row.get('course_id') is not None and str(row['course_id']) != str(course_id):
            raise SystemExit(kind + '_cross_course')
        url = row.get('html_url')
        if url and course_id and ('/courses/' + str(course_id) + '/') not in url:
            raise SystemExit(kind + '_source_origin')


def validate_synthetic(directory, real_course):
    course = read(directory / 'course.json')
    if not isinstance(course, dict) or not isinstance(course.get('id'), int):
        raise SystemExit('synthetic_course_invalid')
    cid = str(course['id'])
    if cid == str(real_course) or course.get('test_data') is not True:
        raise SystemExit('synthetic_course_must_be_marked_and_distinct')
    assignments = read(directory / 'assignments.json')
    announcements = read(directory / 'announcements.json')
    validate_records(assignments, cid, 'synthetic_assignments')
    validate_records(announcements, cid, 'synthetic_announcements')
    for row in assignments:
        if not str(row.get('name', '')).startswith(MARKER):
            raise SystemExit('synthetic_assignment_marker_required')
    for row in announcements:
        if not str(row.get('title', '')).startswith(MARKER):
            raise SystemExit('synthetic_announcement_marker_required')
    return course, assignments, announcements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--real-dir', required=True)
    parser.add_argument('--synthetic-dir', required=True)
    parser.add_argument('--synthetic-update-dir')
    parser.add_argument('--label', default='RC2 离线历史快照 + 合成第二课程')
    parser.add_argument('--synthetic-at', default='2026-10-19T09:00:00+08:00')
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()
    root = Path(args.root).expanduser().absolute()
    config = read(root / 'config.json')
    if config.get('rc_offline') is not True or config.get('data_root') != str(root / 'data'):
        raise SystemExit('rc_offline_root_required')
    if root.stat().st_mode & 0o077:
        raise SystemExit('private_permissions_required')
    real_dir = Path(args.real_dir).expanduser().absolute()
    assignments = read(real_dir / 'assignments.json')
    announcements = read(real_dir / 'announcements.json')
    course_ids = {str(row.get('course_id')) for row in assignments if isinstance(row, dict)}
    if len(course_ids) != 1 or not next(iter(course_ids)).isdigit():
        raise SystemExit('one_real_course_required')
    cid = next(iter(course_ids))
    validate_records(assignments, cid, 'real_assignments')
    validate_records(announcements, cid, 'real_announcements')
    files = []
    for path in sorted(real_dir.glob('file-*.json')):
        body = read(path)
        if not isinstance(body, dict) or not isinstance(body.get('id'), int):
            raise SystemExit('real_file_invalid')
        if body.get('course_id') is not None and str(body['course_id']) != cid:
            raise SystemExit('real_file_cross_course')
        files.append(body)
    synthetic_course, synthetic_assignments, synthetic_announcements = validate_synthetic(
        Path(args.synthetic_dir).expanduser().absolute(), cid)
    update = None
    if args.synthetic_update_dir:
        update_dir = Path(args.synthetic_update_dir).expanduser().absolute()
        update = (read(update_dir / 'assignments.json'), read(update_dir / 'announcements.json'))
        validate_records(update[0], str(synthetic_course['id']), 'synthetic_update_assignments')
        validate_records(update[1], str(synthetic_course['id']), 'synthetic_update_announcements')
        if [str(x['id']) for x in update[0]] != [str(x['id']) for x in synthetic_assignments]:
            raise SystemExit('synthetic_update_assignment_identity_changed')
        if [str(x['id']) for x in update[1]] != [str(x['id']) for x in synthetic_announcements]:
            raise SystemExit('synthetic_update_announcement_identity_changed')
        for row in update[0]:
            if not str(row.get('name', '')).startswith(MARKER):
                raise SystemExit('synthetic_update_marker_required')
        for row in update[1]:
            if not str(row.get('title', '')).startswith(MARKER):
                raise SystemExit('synthetic_update_marker_required')

    snapshot = root / 'offline-snapshot'
    if snapshot.exists():
        if not args.replace:
            raise SystemExit('offline_snapshot_exists')
        shutil.rmtree(snapshot)
    snapshot.mkdir(mode=0o700)
    def put(relative, body):
        target = snapshot / relative
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        target.write_text(json.dumps(body, ensure_ascii=False, indent=2))
        target.chmod(0o600)
        return relative
    put('real/assignments.json', assignments)
    put('real/announcements.json', announcements)
    for body in files:
        put('real/files/' + str(body['id']) + '.json', body)
    put('synthetic/course.json', synthetic_course)
    put('synthetic/assignments.json', synthetic_assignments)
    put('synthetic/announcements.json', synthetic_announcements)
    if update:
        put('synthetic/update-assignments.json', update[0])
        put('synthetic/update-announcements.json', update[1])

    real_observed = max([stamp(real_dir / 'assignments.json'), stamp(real_dir / 'announcements.json')] +
                        [stamp(path) for path in real_dir.glob('file-*.json')])
    real_at = real_observed
    synthetic_at = instant(args.synthetic_at)
    if synthetic_at is None:
        raise SystemExit('synthetic_at_invalid')
    synthetic_at = synthetic_at.isoformat()
    real_endpoints = [
        {'scope': 'course_' + cid, 'family': 'assignments', 'path': 'real/assignments.json',
         'observed_at': stamp(real_dir / 'assignments.json'), 'complete': True},
        {'scope': 'course_' + cid, 'family': 'announcements', 'path': 'real/announcements.json',
         'observed_at': stamp(real_dir / 'announcements.json'), 'complete': True},
    ] + [
        {'scope': 'course_' + cid, 'family': 'referenced_file_' + str(body['id']),
         'path': 'real/files/' + str(body['id']) + '.json',
         'observed_at': stamp(real_dir / ('file-' + str(body['id']) + '.json')), 'complete': True}
        for body in files
    ]
    synthetic_endpoints = [
        {'scope': 'account', 'family': 'known_courses', 'path': 'synthetic/course.json',
         'observed_at': synthetic_at, 'complete': False},
        {'scope': 'course_' + str(synthetic_course['id']), 'family': 'assignments',
         'path': 'synthetic/assignments.json', 'observed_at': synthetic_at, 'complete': True},
        {'scope': 'course_' + str(synthetic_course['id']), 'family': 'announcements',
         'path': 'synthetic/announcements.json', 'observed_at': synthetic_at, 'complete': True},
    ]
    now = dt.datetime.now(dt.timezone.utc)
    manifest = {
        'schema': SCHEMA,
        'label': args.label,
        'source_captured_at': real_at,
        'rounds': [
            {'id': 'historical-and-synthetic', 'run_id': real_at,
             'captured_at': real_at, 'endpoints': real_endpoints + synthetic_endpoints},
            {'id': 'identical-replay', 'run_id': (now + dt.timedelta(seconds=1)).isoformat(),
             'captured_at': real_at, 'endpoints': real_endpoints + synthetic_endpoints},
        ],
    }
    if update:
        manifest['rounds'].append({
            'id': 'synthetic-update', 'run_id': (now + dt.timedelta(seconds=2)).isoformat(),
            'captured_at': now.isoformat(),
            'endpoints': [
                {'scope': 'course_' + str(synthetic_course['id']), 'family': 'assignments',
                 'path': 'synthetic/update-assignments.json', 'observed_at': now.isoformat(), 'complete': True},
                {'scope': 'course_' + str(synthetic_course['id']), 'family': 'announcements',
                 'path': 'synthetic/update-announcements.json', 'observed_at': now.isoformat(), 'complete': True},
            ]})
    manifest_path = snapshot / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    manifest_path.chmod(0o600)
    print(json.dumps({'manifest': str(manifest_path), 'real_course': cid,
                      'real_assignments': len(assignments), 'real_announcements': len(announcements),
                      'real_files': len(files), 'synthetic_course': str(synthetic_course['id']),
                      'synthetic_assignments': len(synthetic_assignments),
                      'synthetic_announcements': len(synthetic_announcements),
                      'update_round': bool(update), 'network_requests': 0}, ensure_ascii=False))


if __name__ == '__main__':
    main()
