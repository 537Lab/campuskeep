#!/usr/bin/env python3
"""Prepare a full-fidelity RC2 private cache from a captured Canvas response set.

This is a data-staging tool, not a sync client. It uses the existing
``sync.Store`` schema and the existing Study Index projection. It never makes a
network request, reads a credential, or writes a formal application root.
"""
import argparse
from contextlib import closing
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))


def private_dir(path):
    path = Path(path).absolute()
    if path.resolve() != path or not stat.S_ISDIR(path.lstat().st_mode) or path.stat().st_mode & 0o077:
        raise ValueError('private_directory_required')
    return path


def safe_root(path):
    root = Path(path).expanduser().absolute()
    if root.exists() or root.resolve() != root:
        raise ValueError('new_private_root_required')
    protected = [Path.home() / 'Desktop', Path.home() / 'Documents', Path.home() / 'Downloads',
                 Path.home() / 'Library' / 'Mobile Documents', Path('/Volumes'),
                 Path.home() / 'Library' / 'Application Support']
    if any(root == p.resolve() or p.resolve() in root.parents for p in protected):
        raise ValueError('private_root_must_be_isolated')
    return root


def read(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1:
        raise ValueError('private_regular_file_required')
    return json.loads(path.read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True)
    parser.add_argument('--root', required=True)
    parser.add_argument('--pdf-inspection', required=True)
    args = parser.parse_args()
    os.umask(0o077)
    source = private_dir(args.source)
    root = safe_root(args.root)
    root.mkdir(mode=0o700)
    (root / 'tmp').mkdir(mode=0o700)
    (root / 'logs').mkdir(mode=0o700)
    (root / 'preferences').mkdir(mode=0o700)
    (root / 'recordings').mkdir(mode=0o700)
    tempfile.tempdir = str(root / 'tmp')
    data = root / 'data'
    data.mkdir(mode=0o700)
    raw = {n: read(source / f'response-{n:02d}.json') for n in range(1, 8)}
    assignments, announcements = raw[3], raw[4]
    ids = {str(row['course_id']) for row in assignments}
    if len(ids) != 1:
        raise ValueError('one_collected_course_required')
    cid = next(iter(ids))
    if not cid.isdigit() or not any(str(course.get('id')) == cid for course in raw[2]):
        raise ValueError('historical_course_binding')
    course = next(course for course in raw[2] if str(course['id']) == cid)
    link = urlsplit(assignments[0]['html_url'])
    if link.scheme != 'https' or link.username or link.password:
        raise ValueError('invalid_source_origin')
    origin = 'https://' + link.netloc
    config = root / 'config.json'
    config.write_text(json.dumps({'canvas_url': origin, 'data_root': str(data),
                                  'recordings_root': str(root / 'recordings'),
                                  'timezone': 'Asia/Shanghai',
                                  'cloud_adapter': {'type': 'disabled'},
                                  'rc_offline': True}, ensure_ascii=False))
    config.chmod(0o600)
    os.environ['CAMPUSKEEP_CONFIG'] = str(config)

    def audit(event, call_args):
        if event in ('socket.connect', 'socket.connect_ex', 'socket.getaddrinfo',
                     'subprocess.Popen', 'os.system'):
            raise PermissionError('offline_prepare_external_operation_denied')
        if event == 'sqlite3.connect' and call_args[0] != ':memory:':
            name = os.fsdecode(call_args[0])
            if name.startswith('file:'):
                name = urlsplit(name).path
            if not Path(name).resolve().is_relative_to(root):
                raise PermissionError('offline_prepare_database_isolation')
        if event == 'open' and isinstance(call_args[0], (str, bytes)):
            path = Path(os.fsdecode(call_args[0])).absolute()
            if '/Library/Application Support/' in str(path) or 'CityU-Study' in str(path):
                raise PermissionError('offline_prepare_formal_data_denied')
            mode, flags = call_args[1:3]
            writing = (isinstance(mode, str) and any(ch in mode for ch in 'wax+')) or \
                      (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
            if writing and not path.resolve().is_relative_to(root):
                raise PermissionError('offline_prepare_write_isolation')
    sys.addaudithook(audit)

    from sync import Store
    store = Store(data)
    scope = 'course_' + cid
    def observed(n):
        return dt.datetime.fromtimestamp((source / f'response-{n:02d}.json').stat().st_mtime,
                                         dt.timezone.utc).isoformat()
    # The course label is a bounded view; assignment/announcement/file payloads
    # stay full-fidelity so a later incremental replay compares like with like.
    course_view = {key: course[key] for key in ('id', 'name', 'course_code', 'workflow_state') if key in course}
    course_view['enrollments'] = [{key: item[key] for key in ('type', 'enrollment_state') if key in item}
                                  for item in course.get('enrollments', [])]
    store.ingest('account', 'known_courses', course_view, observed(2), complete=False, observed_at=observed(2))
    store.ingest(scope, 'assignments', assignments, observed(3), complete=False, observed_at=observed(3))
    store.ingest(scope, 'announcements', announcements, observed(4), complete=False, observed_at=observed(4))
    for n in (5, 6, 7):
        body = raw[n]
        if body.get('course_id') is not None and str(body['course_id']) != cid:
            raise ValueError('file_course_mismatch')
        store.ingest(scope, 'referenced_file_' + str(body['id']), body, observed(n),
                     complete=False, observed_at=observed(n))
    store.endpoint(scope, 'assignments', 'ok', observed(3))
    store.endpoint(scope, 'announcements', 'ok', observed(4))

    # Reuse the already inspected PDF bytes and text; no fresh parse or download.
    inspection_path = Path(args.pdf_inspection).absolute()
    inspection = read(inspection_path)
    if inspection.get('safe_for_local_preview') is not True or inspection.get('active_features') != []:
        raise ValueError('prior_pdf_safety_required')
    metadata = [raw[n] for n in (5, 6, 7)]
    from local_files import anchored_stream, version, opaque, Catalog
    matched = [item for item in metadata if opaque(scope, str(item['id']), version(item)) == inspection.get('catalog_key')]
    if len(matched) != 1:
        raise ValueError('pdf_metadata_binding_required')
    meta = matched[0]
    fid = str(meta['id'])
    revision = version(meta)
    filename = meta['filename']
    if not isinstance(filename, str) or Path(filename).name != filename or '/' in filename or '\\' in filename or filename in ('', '.', '..'):
        raise ValueError('pdf_filename_rejected')
    original = Path(inspection['pdf_file']).absolute()
    if '..' in original.parts or not original.is_relative_to(src_root := inspection_path.parent / 'data'):
        raise ValueError('pdf_original_isolation_required')
    with anchored_stream(original) as stream:
        raw_bytes = stream.read(10_000_001)
        info = os.fstat(stream.fileno())
    sha = hashlib.sha256(raw_bytes).hexdigest()
    if info.st_nlink != 1 or len(raw_bytes) != meta['size'] or len(raw_bytes) > 10_000_000 or sha != inspection['pdf_sha256']:
        raise ValueError('pdf_hash_size_required')
    pages = inspection['pages']
    if not isinstance(pages, list) or not 0 < len(pages) <= 100 or any(
            not isinstance(page, dict) or type(page.get('page')) is not int or not isinstance(page.get('text'), str)
            for page in pages):
        raise ValueError('pdf_existing_text_required')
    target = data / 'courses' / scope / 'files' / fid / revision / filename
    target.parent.mkdir(parents=True, mode=0o700)
    target.write_bytes(raw_bytes)
    target.chmod(0o600)
    with closing(sqlite3.connect(data / 'history.sqlite3')) as db:
        with db:
            db.execute('INSERT INTO downloads VALUES(?,?,?,?,?)', (scope, fid, revision, str(target), sha))
    from study_portal import INDEX_SCHEMA, write
    index = data / 'assistant_shared' / 'slides' / f'{scope}_{fid}_{revision[:12]}.json'
    write(index, json.dumps({'index_schema': INDEX_SCHEMA, 'source_version': revision, 'source_sha256': sha,
                             'slides': [{'ordinal': page['page'], 'title': 'PDF', 'text': page['text']}
                                        for page in pages]}, ensure_ascii=False))
    with Catalog(data, origin).open_verified(inspection['catalog_key']) as verified:
        if not verified.unchanged():
            raise ValueError('prepared_pdf_binding_changed')
    store.db.close()
    from study_portal import build
    build(data)
    print(json.dumps({'status': 'PREPARED', 'root': str(root), 'course': cid,
                      'assignments': len(assignments), 'announcements': len(announcements),
                      'files': len(metadata), 'pdf': filename, 'network_requests': 0}, ensure_ascii=False))


if __name__ == '__main__':
    main()
