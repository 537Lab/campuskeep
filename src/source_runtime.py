"""Offline read/apply-time provenance checks for derived Canvas tasks."""
import datetime as dt
import json
import os
import stat
import sys
from pathlib import Path

STATUSES = {'success', 'success_with_limits', 'partial_failure'}
LABELS = {'CURRENT': '本轮来源已确认', 'STALE': '历史记录 · 来源已过期',
          'UNKNOWN': '来源未确认 · 请核对 Canvas', 'DEGRADED': '来源覆盖受限 · 请核对 Canvas'}


def read_object(path):
    """Missing, malformed and nonregular metadata is unknown, never a fallback."""
    path = Path(path)
    try:
        if sys.platform == 'win32':
            from platform_compat import verify_safe_tree_windows
            safe_p = verify_safe_tree_windows(path)
            if not safe_p.is_file():
                return {}
            info = safe_p.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return {}
            with safe_p.open('r', encoding='utf-8') as stream:
                value = json.loads(stream.read(32 * 1024 * 1024 + 1))
            return value if isinstance(value, dict) else {}
        if path.parent.is_symlink():
            return {}
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return {}
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'r') as stream:
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)):
                return {}
            value = json.loads(stream.read(32 * 1024 * 1024 + 1))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def completed_generation(root):
    root = Path(root)
    generation = read_object(root / 'SOURCE_GENERATION.json')
    run = read_object(root / 'RUN_RESULT.json')
    identity = generation.get('id')
    runs = generation.get('valid_run_ids')
    outcome = run.get('status')
    # Cloud/reading suffixes do not change the Canvas collection outcome.
    canvas_outcome = outcome.split(';', 1)[0] if isinstance(outcome, str) else None
    valid = (isinstance(identity, str) and bool(identity)
             and run.get('source_generation_id') == identity
             and isinstance(generation.get('status'),str) and generation.get('status') in STATUSES
             and canvas_outcome == generation.get('status')
             and instant(generation.get('at')) is not None and instant(run.get('at')) is not None
             and instant(generation['at']) <= dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=5)
             and instant(run['at']) <= dt.datetime.now(dt.timezone.utc)+dt.timedelta(minutes=5)
             and isinstance(runs, list) and bool(runs)
             and all(isinstance(value, str) and value for value in runs) and identity in runs
             and generation == read_object(root / 'SOURCE_GENERATION.json')
             and run == read_object(root / 'RUN_RESULT.json'))
    return {'id': identity if valid else None,
            'status': generation.get('status') if valid else 'unknown',
            'at': generation.get('at') if valid else None,
            'started_at': generation.get('started_at') if valid else None,
            'valid_run_ids': runs if valid else [], 'verified': bool(valid),
            'reason': None if valid else 'no_matching_completed_source_generation'}


def instant(value):
    try:
        result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result if result.tzinfo is not None else None
    except (AttributeError, ValueError, TypeError):
        return None


def confirmation_at_read(item, index, generation, now, *, submission=False, stale_hours=6):
    """Reclassify a cached claim; index generation time cannot refresh evidence."""
    raw = item.get('submission_confirmation' if submission else 'source_confirmation')
    cached = raw if isinstance(raw, dict) else {}
    result = dict(cached, status='unconfirmed', confirmed_in_generation=False,
                  actionable=False, trust_status='UNKNOWN', age_hours=None,
                  evaluated_at=now.isoformat(), stale_hours=stale_hours)

    def finish(status, reason):
        result.update(trust_status=status, trust_label=LABELS[status], reason=reason)
        result['status'] = {'CURRENT': 'current', 'STALE': 'stale',
                            'UNKNOWN': 'unconfirmed', 'DEGRADED': 'confirmed_with_generation_limits'}[status]
        result['actionable'] = status == 'CURRENT'
        return result

    index_gen = index.get('source_generation')
    index_gen = index_gen if isinstance(index_gen, dict) else {}
    if (generation.get('verified') is not True or not generation.get('id')
            or index_gen.get('verified') is not True
            or index_gen.get('id') != generation['id']
            or index_gen.get('status') != generation['status']
            or cached.get('source_generation_id') != generation['id']):
        return finish('UNKNOWN', 'no_matching_completed_source_generation')
    key = item.get('key', '')
    parts = key.split('/') if isinstance(key, str) else []
    if len(parts) != 3 or parts[1] != item.get('kind'):
        return finish('UNKNOWN', 'invalid_source_identity')
    expected = {parts[1]}
    if submission:
        expected.add('submission_' + parts[2])
    endpoint = cached.get('endpoint')
    if (not isinstance(endpoint,str) or endpoint not in expected or cached.get('confirmed_in_generation') is not True
            or cached.get('status') not in ('current', 'stale', 'confirmed_with_generation_limits')):
        return finish('UNKNOWN', 'missing_or_mismatched_item_confirmation')
    health = index.get('source_health')
    rows = [row for row in health if isinstance(row, dict)
            and row.get('scope') == parts[0] and row.get('endpoint') == endpoint] if isinstance(health, list) else []
    if len(rows) != 1:
        return finish('UNKNOWN', 'missing_or_ambiguous_endpoint_coverage')
    row = rows[0]
    timestamps = [instant(cached.get(name)) for name in
                  ('observation_at', 'item_last_seen', 'checked', 'last_success')]
    timestamps += [instant(row.get(name)) for name in ('checked', 'last_success')]
    if not submission or endpoint == item.get('kind'):
        timestamps.append(instant(item.get('last_seen')))
    if any(value is None or value > now + dt.timedelta(minutes=5) for value in timestamps):
        return finish('UNKNOWN', 'invalid_observation_time')
    if (max(timestamps) - min(timestamps)).total_seconds() > 2:
        return finish('UNKNOWN', 'observation_times_do_not_match')
    age = max(0, (now - min(timestamps)).total_seconds() / 3600)
    result.update(age_hours=round(age, 2), confirmed_in_generation=True)
    if age > stale_hours:
        return finish('STALE', 'latest_successful_observation_is_stale')
    if row.get('status') != 'ok' or generation.get('status') == 'partial_failure':
        return finish('DEGRADED', 'relevant_source_coverage_limited')
    if max(timestamps) > instant(generation.get('at')) + dt.timedelta(seconds=2):
        return finish('UNKNOWN', 'observation_after_completed_generation')
    if cached.get('status') != 'current':
        return finish('UNKNOWN', 'cached_source_was_not_current')
    return finish('CURRENT', None)
