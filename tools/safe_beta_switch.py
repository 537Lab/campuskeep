#!/usr/bin/env python3
"""Personal Beta App rotation; default read-only. Never launches or restores data.

离线确认只是操作员声明 / offline confirmation does not isolate networking.
Context injection and fault callbacks are library-only; CLI has no bypass flags.
"""
import argparse
import contextlib
from dataclasses import dataclass
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import uuid


def codesign(app):
    subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)],
                   check=True, capture_output=True)


@dataclass(frozen=True)
class Context:
    preparation: Path
    root: Path
    target: Path
    verify: object = codesign


def stop(message):
    raise RuntimeError('拒绝操作 / STOP: ' + message)


def safe(path, required=False, private=False):
    """Validate lexically before resolving; never follow symlink ancestors."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or path != Path(os.path.abspath(path)):
        stop('unsafe absolute path')
    for item in reversed((path,) + tuple(path.parents)):
        try:
            s = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(s.st_mode) or s.st_uid not in (0, os.getuid()):
            stop('symlink or non-owned path: ' + str(item))
        if s.st_uid == os.getuid() and s.st_mode & 0o022:
            stop('writable unsafe path: ' + str(item))
        if not (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)):
            stop('special path refused')
        if stat.S_ISREG(s.st_mode) and s.st_nlink != 1:
            stop('hardlink refused')
    if path.exists():
        s = path.lstat()
        if s.st_uid != os.getuid() or (private and s.st_mode & 0o077):
            stop('non-owned or non-private path')
    elif required:
        stop('missing path: ' + str(path))
    return path


def digest(path):
    safe(path, required=True)
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def tree(root):
    root = safe(root, required=True)
    if not root.is_dir():
        stop('directory required')
    result = {}
    for p in sorted(root.rglob('*')):
        safe(p, required=True)
        if p.is_file():
            s = p.stat()
            result[str(p.relative_to(root))] = [digest(p), s.st_mode & 0o777, s.st_size]
    return result


def fingerprint(app):
    return hashlib.sha256(json.dumps(tree(app), sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


def verified_fingerprint(ctx, app):
    value = fingerprint(app)
    ctx.verify(Path(app))
    if fingerprint(app) != value:
        stop('App fingerprint changed during signature verification')
    return value


def seal(ctx, app, expected):
    value = verified_fingerprint(ctx, app)
    if value != expected:
        stop('App fingerprint mismatch; refresh preparation')
    return value


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ-') + uuid.uuid4().hex


def fsync_dir(path):
    fd = os.open(str(safe(path, required=True)), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def durable_tree(path):
    for p in sorted(Path(path).rglob('*')):
        safe(p, required=True)
        if p.is_file():
            fd = os.open(str(p), os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    for p in sorted((p for p in Path(path).rglob('*') if p.is_dir()), reverse=True):
        fsync_dir(p)
    fsync_dir(path)
    fsync_dir(Path(path).parent)


def hit(fault, event):
    if fault is not None:
        fault(event)


def atomic_json(path, value, fault=None, label='record'):
    path = safe(path)
    safe(path.parent, required=True, private=True)
    if path.exists():
        safe(path, required=True, private=True)
    temp = path.parent / ('.' + path.name + '-' + uuid.uuid4().hex + '.tmp')
    fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n')
            stream.flush(); os.fsync(stream.fileno())
        hit(fault, label + ':temp_fsynced')
        safe(path)
        os.replace(temp, path)
        hit(fault, label + ':replaced')
        fsync_dir(path.parent)
        hit(fault, label + ':durable')
    finally:
        if temp.exists():
            temp.unlink()


def lifecycle():
    # Lazy import: importing this module neither resolves user roots nor opens DBs.
    source = str(Path(__file__).resolve().parents[1] / 'src')
    if source not in sys.path:
        sys.path.insert(0, source)
    import data_lifecycle
    return data_lifecycle


@contextlib.contextmanager
def lease(root):
    root = safe(root, required=True)
    paths = (root.parent / ('.' + root.name + '.channel.lock'),
             root / 'data/.native-application.lock', root / 'data/.workbench-writer.lock')
    with contextlib.ExitStack() as stack:
        for path in paths:
            safe(path, required=True, private=True)
            fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW)
            handle = stack.enter_context(os.fdopen(fd, 'rb'))
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != os.getuid() or s.st_mode & 0o077:
                stop('unsafe channel lock')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                stop('Beta busy; quit normally / Beta仍运行，请正常退出')
        yield


def backup_locked(root, destination):
    """Under all three locks, run existing lifecycle backup against frozen DB/WAL.

    Original SQLite files are never opened through SQLite. Explicit comparisons
    remain active under python -O. No credential API is invoked.
    """
    root, destination = safe(root, required=True), safe(destination)
    before = tree(root)
    life = lifecycle()
    normal_ro, normal_lease = life._ro, life._source_lease
    with tempfile.TemporaryDirectory(prefix='.frozen-db-', dir=destination.parent) as tmp:
        cold = Path(tmp)
        for source in life._files(root / 'data'):
            if not life._database(source):
                continue
            for suffix in ('', '-wal', '-shm', '-journal'):
                p = Path(str(source) + suffix)
                if p.exists():
                    safe(p, required=True)
                    q = cold / p.relative_to(root)
                    q.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    shutil.copyfile(p, q); q.chmod(0o600)

        @contextlib.contextmanager
        def copied_ro(path, *, immutable=False):
            path = Path(path)
            if path.is_relative_to(root):
                path = cold / path.relative_to(root)
                if not path.is_file():
                    stop('frozen database missing')
                with contextlib.closing(sqlite3.connect(str(path), timeout=10)) as c:
                    yield c
            else:
                with normal_ro(path, immutable=immutable) as c:
                    yield c

        @contextlib.contextmanager
        def owned(*args, **kwargs):
            yield 'exclusive_existing_writer_lock'

        try:
            life._ro, life._source_lease = copied_ro, owned
            receipt = life.backup(root, destination)
            _, manifest = life._verify_snapshot(destination)
            for relative, expected in manifest['databases'].items():
                if life._counts(root / relative) != expected:
                    stop('frozen backup database consistency mismatch')
        finally:
            life._ro, life._source_lease = normal_ro, normal_lease
    if tree(root) != before:
        stop('source changed during frozen backup')
    durable_tree(destination)
    return {'snapshot': str(destination), 'manifest_sha256': digest(destination / 'MANIFEST.json'),
            'file_count': receipt['file_count'], 'source_unchanged': True,
            'sqlite_versions': {p: v['user_version'] for p, v in manifest['databases'].items()}}


def identity(ctx):
    for p in (ctx.preparation, ctx.root, ctx.target.parent):
        safe(p, required=True)
    isolated = (ctx.preparation, ctx.root, ctx.target)
    if any(a == b or a in b.parents or b in a.parents
           for i, a in enumerate(isolated) for b in isolated[i + 1:]):
        stop('context paths overlap')
    expected = json.loads(safe(ctx.preparation / 'switch-identity.json', required=True).read_text())
    for key in ('old_tree_sha256', 'candidate_tree_sha256'):
        value = expected.get(key)
        if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            stop('invalid sealed identity')
    if expected['old_tree_sha256'] == expected['candidate_tree_sha256']:
        stop('ambiguous identical App identities')
    seal(ctx, ctx.preparation / 'private/rollback/CampusKeep Beta.app', expected['old_tree_sha256'])
    seal(ctx, ctx.preparation / 'private/candidate/CampusKeep Beta.app', expected['candidate_tree_sha256'])
    return expected


def paths(ctx, run):
    return {'run': str(run), 'root': str(ctx.root), 'target': str(ctx.target),
            'incoming': str(ctx.target.parent / ('.CampusKeep-Beta-incoming-' + run.name + '.app')),
            'previous': str(run / 'previous/CampusKeep Beta.app'),
            'failed_new': str(run / 'failed-new/CampusKeep Beta.app'),
            'backup': str(run / 'formal-data-backup')}


def phase(run, journal, value, fault):
    journal['history'].append(value)
    atomic_json(run / 'journal.json', journal, fault, 'journal:' + value)


def move(source, target, fault, label):
    safe(source, required=True); safe(target)
    if target.exists():
        stop('destination exists; preserve rollback material')
    if source.stat().st_dev != target.parent.stat().st_dev:
        stop('same-volume rename required')
    hit(fault, label + ':before')
    source.rename(target)
    hit(fault, label + ':renamed')
    fsync_dir(source.parent); fsync_dir(target.parent)
    hit(fault, label + ':durable')


def plan(ctx):
    expected = identity(ctx)
    seal(ctx, ctx.target, expected['old_tree_sha256'])
    return {'status': 'PREPARATION_ONLY', 'applied': False, 'never_launches': True,
            'target': str(ctx.target), 'data_action': 'unchanged',
            'requires': '--apply --offline-confirmed; offline is an operator declaration only'}


def switch(ctx, *, apply=False, offline=False, fault=None):
    if not apply:
        return plan(ctx)
    if not offline:
        stop('explicit --offline-confirmed required / 需明确离线声明')
    expected = identity(ctx)
    with lease(ctx.root):
        seal(ctx, ctx.target, expected['old_tree_sha256'])
        run = ctx.preparation / 'private/switch-runs' / stamp()
        safe(run)
        run.mkdir(parents=True, mode=0o700)
        (run / 'previous').mkdir(mode=0o700); (run / 'failed-new').mkdir(mode=0o700)
        p = paths(ctx, run)
        incoming, previous = Path(p['incoming']), Path(p['previous'])
        for dest in (incoming, previous, Path(p['failed_new'])):
            safe(dest)
            if dest.exists():
                stop('reserved destination exists')
        if ctx.target.parent.stat().st_dev != previous.parent.stat().st_dev:
            stop('same-volume rotation required')
        backup = backup_locked(ctx.root, Path(p['backup']))
        shutil.copytree(ctx.preparation / 'private/candidate/CampusKeep Beta.app', incoming)
        seal(ctx, incoming, expected['candidate_tree_sha256']); durable_tree(incoming)
        journal = {'version': 1, 'paths': p, 'identity': expected,
                   'preparation': str(ctx.preparation), 'backup': backup, 'history': []}
        # All recovery paths and hashes are durable BEFORE the first App rename.
        fsync_dir(run / 'previous'); fsync_dir(run / 'failed-new'); fsync_dir(run)
        fsync_dir(run.parent); fsync_dir(run.parent.parent)
        phase(run, journal, 'prepared', fault)
        move(ctx.target, previous, fault, 'switch:old')
        phase(run, journal, 'old_moved', fault)
        move(incoming, ctx.target, fault, 'switch:new')
        phase(run, journal, 'new_active', fault)
        seal(ctx, ctx.target, expected['candidate_tree_sha256'])
        result = {'run': str(run), 'applied': True, 'data_action': 'unchanged',
                  'launched': False, 'offline_confirmed_by_operator': True, 'backup': backup}
        atomic_json(run / 'receipt.json', result, fault, 'receipt')
        return result


def read_journal(ctx, run):
    expected = identity(ctx)
    run = safe(run, required=True, private=True)
    allowed = ctx.preparation / 'private/switch-runs'
    if run.parent != allowed or not run.name or run.name.startswith('.'):
        stop('run outside preparation')
    journal = json.loads(safe(run / 'journal.json', required=True, private=True).read_text())
    if (journal.get('version') != 1 or journal.get('paths') != paths(ctx, run)
            or journal.get('identity') != expected or journal.get('preparation') != str(ctx.preparation)
            or not isinstance(journal.get('history'), list) or not journal['history']
            or journal['history'][0] != 'prepared'):
        stop('invalid journal identity or paths')
    transitions = {'prepared': {'old_moved', 'recovery_ready'},
                   'old_moved': {'new_active', 'recovery_ready'},
                   'new_active': {'recovery_ready'},
                   'recovery_ready': {'recovery_ready', 'new_retained', 'old_restored'},
                   'new_retained': {'recovery_ready', 'old_restored'},
                   'old_restored': {'recovery_ready'}}
    for before, after in zip(journal['history'], journal['history'][1:]):
        if not isinstance(before, str) or not isinstance(after, str) or after not in transitions.get(before, ()):
            stop('invalid journal phase history')
    for value in journal['paths'].values():
        safe(value)
    saved = journal.get('backup', {})
    if (saved.get('snapshot') != journal['paths']['backup']
            or digest(run / 'formal-data-backup/MANIFEST.json') != saved.get('manifest_sha256')):
        stop('journal backup hash mismatch')
    return journal


def classify(ctx, journal):
    expected = journal['identity']
    observed = []
    for key in ('target', 'previous', 'incoming', 'failed_new'):
        p = safe(journal['paths'][key])
        if not p.exists():
            observed.append(None)
            continue
        value = verified_fingerprint(ctx, p)
        if value == expected['old_tree_sha256']:
            observed.append('old')
        elif value == expected['candidate_tree_sha256']:
            observed.append('new')
        else:
            stop('unknown or mixed App fingerprint')
    states = {('old', None, 'new', None): 'old_target',
              (None, 'old', 'new', None): 'old_moved',
              ('new', 'old', None, None): 'new_active',
              (None, 'old', None, 'new'): 'new_retained',
              ('old', None, None, 'new'): 'restored'}
    state = states.get(tuple(observed))
    if state is None:
        stop('ambiguous App layout')
    return state


def recover_plan(ctx, run):
    run = Path(run)
    journal = read_journal(ctx, run)
    return {'run': str(run), 'state': classify(ctx, journal), 'applied': False,
            'data_action': 'unchanged', 'launched': False}


def recover(ctx, run, *, apply=False, offline=False, fault=None):
    if not apply:
        return recover_plan(ctx, run)
    if not offline:
        stop('explicit --offline-confirmed required / 需明确离线声明')
    run = Path(run)
    with lease(ctx.root):
        journal = read_journal(ctx, run)
        state = classify(ctx, journal)
        saved = backup_locked(ctx.root, run / ('pre-recovery-data-' + stamp()))
        if any(v > 1 for v in saved['sqlite_versions'].values()):
            stop('future schema; old App must not be restored')
        phase(run, journal, 'recovery_ready', fault)
        p = {k: Path(v) for k, v in journal['paths'].items()}
        if state == 'new_active':
            move(p['target'], p['failed_new'], fault, 'recover:new')
            phase(run, journal, 'new_retained', fault)
            state = 'new_retained'
        if state in ('old_moved', 'new_retained'):
            move(p['previous'], p['target'], fault, 'recover:old')
            phase(run, journal, 'old_restored', fault)
        seal(ctx, ctx.target, journal['identity']['old_tree_sha256'])
        result = {'run': str(run), 'applied': True, 'state': classify(ctx, journal),
                  'data_action': 'unchanged', 'launched': False, 'backup': saved,
                  'offline_confirmed_by_operator': True}
        atomic_json(run / ('recovery-receipt-' + stamp() + '.json'), result, fault, 'recovery_receipt')
        return result


def formal_context(preparation):
    """Use the same frozen channel/root/install APIs as develop.install_preview.

    No HOME environment override, invented channel_paths contract or formal reads
    are needed to compose these paths. App identity and locks are checked later.
    """
    preparation = safe(preparation, required=True)
    import importlib
    develop = importlib.import_module('tools.develop')
    required = ('channel_root', 'channel_config', 'user_home')
    if any(not callable(getattr(develop, name, None)) for name in required):
        stop('source-owner path API unavailable / 缺少既有通道路径接口')
    channel = develop.channel_config('beta')
    root = develop.channel_root('beta')
    target = develop.user_home() / 'Applications' / (channel['name'] + '.app')
    return Context(preparation, root, target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', nargs='?', default='plan',
                        choices=('plan', 'switch', 'recover-plan', 'recover', 'rollback-app'))
    parser.add_argument('--preparation', required=True, type=Path)
    parser.add_argument('--run', type=Path)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--offline-confirmed', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.operation in ('recover-plan', 'recover', 'rollback-app') and args.run is None:
            stop('--run required')
        # Importing as tools namespace requires only the repository, not user config.
        repo = str(Path(__file__).resolve().parents[1])
        if repo not in sys.path:
            sys.path.insert(0, repo)
        ctx = formal_context(args.preparation)
        if args.operation == 'plan':
            result = plan(ctx)
        elif args.operation == 'switch':
            result = switch(ctx, apply=args.apply, offline=args.offline_confirmed)
        else:
            result = recover(ctx, args.run, apply=args.apply and args.operation != 'recover-plan',
                             offline=args.offline_confirmed)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as error:
        print(json.dumps({'status': 'STOP', 'error': str(error),
                          'recovery': 'retain run; recover-plan --run does not require receipt'},
                         ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
