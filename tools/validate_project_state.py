#!/usr/bin/env python3
"""Read-only schema/evidence check; never promotes claims or contacts services."""
import datetime as dt
import hashlib
import json
import re
import stat
from pathlib import Path

STATUSES = {'VERIFIED', 'UNKNOWN', 'STALE', 'PARTIAL', 'BLOCKED'}
STATE_PATH = 'docs/migration/project-state.json'


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('state/evidence must be a regular non-aliased file')
    return path


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError('timestamp must be a string')
    date = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if date.tzinfo is None or date > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
        raise ValueError('timestamp must have timezone and not be in the future')


def validate(root):
    root = Path(root).resolve()
    state = json.loads(regular(root / STATE_PATH).read_text())
    required = {'schema_version', 'project', 'updated_at', 'last_verified_worktree',
                'status_definitions', 'safety_constraints', 'roadmap', 'capabilities',
                'feedback_backlog', 'validation_results', 'unresolved_unknowns',
                'next_p0_task', 'history'}
    if not isinstance(state, dict) or not required <= state.keys() or state['schema_version'] != 1:
        raise ValueError('missing required state fields or unsupported schema')
    timestamp(state['updated_at'])
    project = state['project']
    if (not isinstance(project, dict) or project.get('name') != 'CampusKeep'
            or not isinstance(project.get('repo_path'), str)
            or project.get('canonical_path') != STATE_PATH):
        raise ValueError('invalid project identity')
    if not isinstance(state['status_definitions'], dict) or set(state['status_definitions']) != STATUSES:
        raise ValueError('invalid status enum')
    for key in ('safety_constraints', 'roadmap', 'capabilities', 'feedback_backlog',
                'validation_results', 'unresolved_unknowns', 'history'):
        if not isinstance(state[key], list):
            raise ValueError('expected list: ' + key)
    for key in ('safety_constraints', 'roadmap', 'capabilities', 'history'):
        if not state[key]:
            raise ValueError('empty required collection: ' + key)
    if not isinstance(state['next_p0_task'], str) or not state['next_p0_task'].strip():
        raise ValueError('next_p0_task must be nonempty')
    worktree = state['last_verified_worktree']
    if not isinstance(worktree, dict) or not re.fullmatch('[0-9a-f]{40}', worktree.get('base_commit', '')) or not isinstance(worktree.get('starting_clean'), bool) or not worktree.get('scope'):
        raise ValueError('invalid worktree provenance')
    effective = {}
    ids = set()
    for fact in state['capabilities']:
        if not isinstance(fact, dict) or not {'id', 'status', 'claim', 'scope', 'verified_at', 'evidence', 'freshness', 'history'} <= fact.keys():
            raise ValueError('invalid fact fields')
        if fact['status'] not in STATUSES or not isinstance(fact['id'], str) or fact['id'] in ids:
            raise ValueError('invalid/duplicate fact identity or status')
        ids.add(fact['id'])
        if any(not isinstance(fact[k], str) or not fact[k] for k in ('claim', 'scope', 'freshness')) or not isinstance(fact['history'], list) or not isinstance(fact['evidence'], list):
            raise ValueError('invalid fact content')
        if fact['verified_at'] is not None:
            timestamp(fact['verified_at'])
        if fact['status'] == 'VERIFIED' and (not fact['evidence'] or fact['verified_at'] is None):
            raise ValueError('VERIFIED requires dated evidence')
        changed = []
        for evidence in fact['evidence']:
            if not isinstance(evidence, dict) or not isinstance(evidence.get('path'), str) or not re.fullmatch('[0-9a-f]{64}', evidence.get('sha256', '')):
                raise ValueError('invalid evidence')
            relative = Path(evidence['path'])
            path = root / relative
            if relative.is_absolute() or '..' in relative.parts or not path.resolve().is_relative_to(root):
                raise ValueError('evidence outside repository')
            try:
                digest = hashlib.sha256(regular(path).read_bytes()).hexdigest()
            except (OSError, ValueError):
                digest = None
            if digest != evidence['sha256']:
                changed.append(evidence['path'])
        effective[fact['id']] = {'status': 'STALE' if changed else fact['status'], 'changed_evidence': changed}
    for item in state['feedback_backlog']:
        if not isinstance(item, dict) or item.get('status') not in STATUSES or any(not isinstance(item.get(k), str) or not item[k] for k in ('id', 'request', 'provenance', 'resolution')):
            raise ValueError('invalid feedback record')
    for item in state['history']:
        if not isinstance(item, dict) or not isinstance(item.get('event'), str):
            raise ValueError('invalid history record')
        timestamp(item.get('at'))
    return {'schema': 'PASS', 'facts': effective,
            'freshness': 'STALE' if any(f['changed_evidence'] for f in effective.values()) else 'PASS',
            'repository_identity_matches': Path(project['repo_path']).resolve() == root}


if __name__ == '__main__':
    try:
        result = validate(Path(__file__).resolve().parents[1])
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result['freshness'] == 'PASS' else 1)
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(json.dumps({'schema': 'FAIL', 'error': str(error)}))
        raise SystemExit(2)
