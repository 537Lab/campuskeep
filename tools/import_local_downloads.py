#!/usr/bin/env python3
"""安全导入旧版 CampusKeep 本机已下载课件到目标通道（只读源目录、SHA-256 核验、普通拷贝 st_nlink==1）。"""
import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
import uuid
from contextlib import closing
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))


def sha256_file(path: Path) -> str:
    """流式计算文件 SHA-256 校验和。"""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def copy_verified_file(src: Path, dst: Path) -> tuple[int, str]:
    """普通文件流式复制（确保 st_nlink == 1，严禁硬链接）并返回字节数与 SHA-256。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + '.import-' + uuid.uuid4().hex)
    digest = hashlib.sha256()
    total = 0
    try:
        with src.open('rb') as inp, tmp.open('xb') as out:
            while True:
                chunk = inp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dst)
        tmp = None
        return total, digest.hexdigest()
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def import_downloads(source_roots, target_root: Path, canvas_origin: str = 'https://canvas.cityu.edu.hk', dry_run: bool = False) -> dict:
    """将多个 source_roots/history.sqlite3 中与 target_root 版本精确匹配的本机已下载文件安全导入。"""
    from local_files import Catalog
    from sync import safe

    if isinstance(source_roots, (str, Path)):
        source_roots = [source_roots]
    resolved_sources = [Path(s).expanduser().resolve() for s in source_roots]
    target_root = Path(target_root).expanduser().resolve()
    if any(s == target_root for s in resolved_sources):
        raise ValueError('source_and_target_must_differ')

    dst_db_path = target_root / 'history.sqlite3'
    if not dst_db_path.is_file():
        raise ValueError('history_database_missing')

    # 按传入顺序只读扫描多个源库 downloads 记录（先传的优先），绝不改动源目录
    src_map = {}
    for sroot in resolved_sources:
        src_db_path = sroot / 'history.sqlite3'
        if not src_db_path.is_file():
            continue
        with closing(sqlite3.connect(f'file:{src_db_path}?mode=ro', uri=True)) as src_db:
            src_db.row_factory = sqlite3.Row
            for row in src_db.execute('SELECT scope, id, version, path, hash FROM downloads'):
                key = (row['scope'], str(row['id']), row['version'])
                if key not in src_map:
                    src_map[key] = dict(row)
    if not src_map:
        raise ValueError('history_database_missing')

    catalog = Catalog(target_root, canvas_origin)
    if catalog.status != 'READY':
        raise ValueError('target_catalog_unavailable')

    matched = []
    skipped_already = 0
    skipped_missing_src = 0
    skipped_hash_mismatch = 0

    for entry in catalog.entries:
        if entry['status'] == 'AVAILABLE':
            skipped_already += 1
            continue
        if entry['status'] in ('AMBIGUOUS', 'UNSAFE_PATH') or not entry.get('version'):
            continue
        identity = (entry['scope'], str(entry['file_id']), entry['version'])
        rec = src_map.get(identity)
        if not rec:
            continue
        src_path = Path(rec['path'])
        try:
            info = src_path.lstat()
        except OSError:
            skipped_missing_src += 1
            continue
        if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            skipped_missing_src += 1
            continue
        matched.append((entry, rec, src_path))

    imported = 0
    bytes_copied = 0

    if not dry_run and matched:
        with closing(sqlite3.connect(dst_db_path)) as dst_db:
            dst_db.execute('BEGIN IMMEDIATE')
            try:
                for entry, rec, src_path in matched:
                    fname = safe(entry.get('name') or entry.get('filename') or src_path.name or 'file')
                    dst_path = target_root / 'courses' / entry['scope'] / 'files' / str(entry['file_id']) / entry['version'] / fname
                    if dst_path.exists():
                        actual_hash = sha256_file(dst_path)
                        if actual_hash != rec['hash']:
                            skipped_hash_mismatch += 1
                            continue
                        size = dst_path.stat().st_size
                    else:
                        size, actual_hash = copy_verified_file(src_path, dst_path)
                        if actual_hash != rec['hash']:
                            dst_path.unlink(missing_ok=True)
                            skipped_hash_mismatch += 1
                            continue
                    dst_db.execute(
                        'INSERT OR REPLACE INTO downloads(scope, id, version, path, hash) VALUES(?,?,?,?,?)',
                        (entry['scope'], str(entry['file_id']), entry['version'], str(dst_path), actual_hash),
                    )
                    imported += 1
                    bytes_copied += size
                dst_db.commit()
            except BaseException:
                dst_db.rollback()
                raise

    after_catalog = Catalog(target_root, canvas_origin) if not dry_run else catalog
    available_after = sum(1 for e in after_catalog.entries if e['status'] == 'AVAILABLE')
    return {
        'dry_run': dry_run,
        'matched': len(matched),
        'imported': imported,
        'bytes_copied': bytes_copied,
        'skipped_already': skipped_already,
        'skipped_missing_src': skipped_missing_src,
        'skipped_hash_mismatch': skipped_hash_mismatch,
        'available_after': available_after,
        'total_entries': len(after_catalog.entries),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, action='append', required=True, help='源数据目录（可多次指定，按先后顺序优先匹配）')
    parser.add_argument('--target', type=Path, required=True, help='目标通道数据目录（如 Stable/data）')
    parser.add_argument('--origin', default='https://canvas.cityu.edu.hk', help='Canvas 域名')
    parser.add_argument('--dry-run', action='store_true', help='仅统计可匹配数量，不复制写入')
    args = parser.parse_args()
    result = import_downloads(args.source, args.target, args.origin, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
