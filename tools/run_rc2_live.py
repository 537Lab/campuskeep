#!/usr/bin/env python3
"""One human-authorized RC2 attempt. Never resumes or starts a second attempt.

Discovery is persisted for display, then this same process waits for exactly
one human selection file. No token is serialized or passed on argv.
"""
import argparse
from dataclasses import asdict
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import threading

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
import c1_preflight as g
from rc2_multicourse import LiveMulticourseSession, DISCOVERY
from desktop_sync import DesktopSync, now
from workbench_server import Workbench
from sync import atomic, packed
import keychain_setup


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], timeout=5, text=True).strip()


def create_authorization(parent, product, control, source_config, rounds=2):
    """Bind current reviewed code and explicit human permission, not an old PASS."""
    attempt = 'dual-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S')
    head = git(REPO, 'rev-parse', 'HEAD')
    canonical = Path(json.loads(g.regular_bytes(REPO / 'docs/migration/project-state.json'))['project']['repo_path'])
    identity = g.ExecutionIdentity(str(canonical), git(canonical, 'rev-parse', 'HEAD'),
        g.digest(g.regular_bytes(canonical / 'docs/migration/project-state.json')),
        git(REPO, 'rev-parse', '--path-format=absolute', '--git-common-dir')) if canonical != REPO else None
    paths = [p for p in (REPO / 'src').rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    paths += [REPO / p for p in ('AGENTS.md', 'PROJECT_EXECUTION_CONTRACT.md', 'DATA_INVARIANTS.md',
        'CANVAS_SYNC_SPEC.md', 'docs/migration/c1-canvas-20261012/bounded-acceptance.py')]
    manifest = control / 'source-manifest.json'
    atomic(manifest, packed({'repo': str(REPO), 'head': head,
        'files': {str(p.relative_to(REPO)): g.digest(g.regular_bytes(p)) for p in paths}}))
    raw_config = g.regular_bytes(source_config)
    cfg = json.loads(raw_config)
    g.require(cfg['canvas_url'] == 'https://canvas.cityu.edu.hk', 'instance_mismatch')
    config_sha = g.digest(raw_config)
    auth = g.Authorization(str(REPO), head, str(manifest), g.digest(g.regular_bytes(manifest)),
        str(source_config), config_sha, cfg['canvas_url'], config_sha, g.SERVICE,
        keychain_setup.account_name(), str(parent), str(parent / ('c1-private-' + attempt)),
        attempt, time.monotonic() + 600, (cfg['data_root'], str(Path.home() / 'Library/Application Support/CampusKeep')),
        endpoints=(g.PROFILE, DISCOVERY), mode='live', execution_identity=identity)
    binding = g.CredentialBinding(auth.config_id, auth.instance, g.SERVICE, auth.credential_account, 'KEYCHAIN')
    plan = {'decision': 'USER_APPROVED_ONCE', 'repo': str(REPO), 'head': head,
        'origin': auth.instance, 'attempt_id': attempt, 'manifest_sha256': auth.manifest_sha256,
        'config_sha256': config_sha, 'max_gets': 20, 'profile_gets': 2, 'discovery_gets': 2,
        'course_gets': 8 * rounds, 'rounds': rounds, 'courses_required': 2, 'max_pages': 2,
        'request_timeout': 10, 'attempt_seconds': 600, 'max_response_bytes': 4*1024*1024,
        'retries': 0, 'redirects': 0, 'downloads': 0, 'product_root': str(product),
        'product_config_sha256': g.digest(g.regular_bytes(product / 'config.json')),
        'execution_identity': asdict(identity) if identity else None}
    plan_path = control / 'authorization-plan.json'
    atomic(plan_path, packed(plan))
    return auth, binding, plan_path, g.digest(g.regular_bytes(plan_path))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parent', required=True)
    p.add_argument('--control', required=True)
    p.add_argument('--source-config', required=True)
    p.add_argument('--rounds', type=int, choices=(1, 2), default=2)
    p.add_argument('--courses', type=int, nargs=2, help='Exact two course IDs explicitly selected by the human for this attempt')
    p.add_argument('--user-approved-once', action='store_true', required=True)
    args = p.parse_args()
    os.umask(0o077)
    parent, control = Path(args.parent).resolve(strict=True), Path(args.control).resolve(strict=True)
    product = parent / 'product'
    # A durable outer reservation precedes code admission and all credential IO.
    with (parent / 'ATTEMPT_STARTED').open('x') as stream:
        stream.write('Human authorized once; do not restart this program.\n')
    # Also bound native credential calls if they block Python signal delivery.
    watchdog = threading.Timer(600, lambda: os._exit(124))
    watchdog.daemon = True
    watchdog.start()
    os.environ['CAMPUSKEEP_CONFIG'] = str(product / 'config.json')
    wb = Workbench(product / 'data', product / 'recordings', 'missing-helper')
    desktop = DesktopSync(wb)
    session = None
    result = {'status': 'failed', 'account_verified': False, 'courses_confirmed': [], 'requests': 0}
    try:
        auth, binding, plan, sha = create_authorization(parent, product, control, Path(args.source_config).absolute(), args.rounds)
        session = LiveMulticourseSession(auth, binding, plan, sha).admit()
        desktop.save({'mode': 'live', 'status': 'running', 'started_at': now(), 'requests': 0,
            'message': '本次有界真实验证：正在核对账户并发现课程。'})
        courses = session.discover()
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=max(0, auth.expires_monotonic-time.monotonic()))
        catalog = {'courses': courses, 'requests': session._requests,
            'expires_at': expires.isoformat(), 'attempt_id': auth.attempt_id}
        atomic(parent / 'discovered-courses.json', packed(catalog))
        if args.courses is not None:
            chosen = {'courses': args.courses}
        else:
            desktop.save({'mode': 'live', 'status': 'awaiting_confirmation', 'started_at': now(),
                'requests': session._requests, 'message': '账户起始核对通过，等待用户确认两门课程；尚未读取作业或公告。'})
            print(packed({'status': 'awaiting_confirmation', 'requests': session._requests,
                          'expires_at': expires.isoformat(), 'catalog': str(parent/'discovered-courses.json')}), flush=True)
            selection = parent / 'course-selection.json'
            while not selection.exists():
                g.require(time.monotonic() < auth.expires_monotonic, 'confirmation_expired')
                time.sleep(.25)
            chosen = json.loads(g.regular_bytes(selection))
            g.require(chosen.get('attempt_id') == auth.attempt_id and chosen.get('human_confirmed') is True,
                      'course_confirmation_invalid')
        session.confirm(chosen['courses'])
        result['courses_confirmed'] = list(session.confirmed)
        desktop.save({'mode': 'live', 'status': 'running', 'started_at': now(),
            'requests': session._requests, 'message': f'正在读取本次已确认的两门真实课程（{args.rounds} 轮，只读）。'})
        summary = session.collect(desktop)
        result.update(summary, status='success', finished_at=now())
        desktop.save(dict(summary, mode='live', status='success', finished_at=now(),
            last_success_at=now(), last_live_success_at=now(), courses_confirmed=list(session.confirmed),
            message=f'两门真实课程只读同步完成；{args.rounds} 轮采集与结束账户核对通过。' +
                (('第二轮未观察到内容变化。' if session.round_changes[1] == 0 else '两轮之间观察到来源变化。') if args.rounds == 2 else '本次仅采集一轮，未验证真实变更检测。') +
                '个人适用 DDL 和提交状态仍请在 Canvas 核对。'))
    except BaseException as error:
        code = str(error) if isinstance(error, g.Rejected) else type(error).__name__
        result.update(status='failed', error=code, finished_at=now())
        desktop.save({'mode':'live','status':'failed','requests': session._requests if session else 0,
            'finished_at':now(), 'message':'本次真实验证停止：'+code+'。已有课程、PDF 和个人进度保留；不会自动重试。'})
    finally:
        watchdog.cancel()
        if session:
            result['requests'] = session._requests
            session.close()
        atomic(parent / 'LIVE_RESULT.json', packed(result))
        print(packed(result), flush=True)
    return 0 if result['status']=='success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
