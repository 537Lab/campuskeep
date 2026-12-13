"""Read-only timeline projection; never migrate history or infer a publication.

时间投影仅使用来源字段和已有观察；缺失值保持未知。
"""
import datetime as dt
import json
from change_feed import canonical, project, _event_id


def epoch(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.timestamp() if parsed.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def valid(value):
    return value if epoch(value) is not None else None


def source_times(connection):
    """First discovery uses ALL history, not the bounded recent-change feed.

    Content-change time is when comparable content was observed to differ,
    not the instructor's edit time. A run stamp fallback remains labelled.
    """
    times = {}
    tables = {r[0] for r in connection.execute("select name from sqlite_master where type='table'")}
    observed = {}
    if 'observation_times' in tables:
        observed = {(run, scope, kind): valid(at) for run, scope, kind, at in
                    connection.execute('select run,scope,kind,observed_at from observation_times')}
    def observation(run, scope, kind):
        at = observed.get((run, scope, kind))
        return (at, 'endpoint_observation') if at else (valid(run), 'run_started_at_fallback')
    for scope, kind, oid, body, last_seen in connection.execute('select scope,kind,id,body,last_seen from objects'):
        family = canonical(kind)
        if not family:
            continue
        key = f'{scope}/{family}/{oid}'
        raw = json.loads(body)
        if not isinstance(raw, dict):
            raise ValueError('timeline_source_invalid')
        at, basis = valid(last_seen), 'object_last_seen'
        row = times.setdefault(key, {})
        # Multiple file endpoint aliases choose the latest observation.
        if row and (epoch(row.get('last_observed_at')) or float('-inf')) > (epoch(at) or float('-inf')):
            continue
        row.update(source_published_at=valid(raw.get('posted_at')) if family == 'announcements' else None,
                   source_updated_at=valid(raw.get('updated_at')),
                   source_created_at=valid(raw.get('created_at')),
                   last_observed_at=at, last_observed_basis=basis)
    first_runs = {}
    for run, scope, kind, oid, event, before, after in connection.execute('select run,scope,kind,id,event,before,after from changes order by rowid'):
        family = canonical(kind)
        if not family:
            continue
        row = times.setdefault(f'{scope}/{family}/{oid}', {})
        at, basis = observation(run, scope, kind)
        # Read acknowledgements are semantic event IDs in the existing Store.
        # Derive them across all announcement history, independently of the
        # thirty-day detail window, without creating any new writable state.
        if family == 'announcements':
            a = json.loads(before) if isinstance(before, str) else before
            b = json.loads(after) if isinstance(after, str) else after
            if (a is None or isinstance(a, dict)) and (b is None or isinstance(b, dict)):
                historical = project(scope, kind, oid, event, a or {}, b or {})
                if historical:
                    historical['id'] = _event_id(historical, run, first_runs)
                    ids = row.setdefault('historical_event_ids', [])
                    if historical['id'] not in ids:
                        ids.append(historical['id'])
        if at is None:
            continue
        if event == 'new' and (epoch(row.get('first_seen_at')) is None or epoch(at) < epoch(row['first_seen_at'])):
            row.update(first_seen_at=at, first_seen_basis=basis)
        if event != 'updated':
            continue
        content = {'title', 'message', 'name', 'description', 'display_name', 'filename', 'size'}
        a = json.loads(before) if isinstance(before, str) else before
        b = json.loads(after) if isinstance(after, str) else after
        if not isinstance(a, dict) or not isinstance(b, dict):
            continue
        semantic = project(scope, kind, oid, event, a, b)
        comparable = (isinstance(a, dict) and isinstance(b, dict) and semantic and
                      any(field in a and field in b for field in content.intersection(semantic['changed_fields'])))
        if event == 'updated' and comparable:
            if epoch(row.get('confirmed_content_change_at')) is None or epoch(at) > epoch(row['confirmed_content_change_at']):
                row.update(confirmed_content_change_at=at, content_change_basis=basis)
    # A course's first announcement import is a baseline, even when the source
    # published it recently. Unread is a separate, persistent user state.
    baselines = {}
    for key, row in times.items():
        if '/announcements/' in key and epoch(row.get('first_seen_at')) is not None:
            scope = key.split('/')[0]
            first = row['first_seen_at']
            if scope not in baselines or epoch(first) < epoch(baselines[scope]): baselines[scope] = first
    for key, row in times.items():
        if '/announcements/' not in key: continue
        baseline = baselines.get(key.split('/')[0])
        first, changed = epoch(row.get('first_seen_at')), epoch(row.get('confirmed_content_change_at'))
        row['initial_import_at'] = baseline
        row['activity_kind'] = ('updated' if changed is not None and baseline and changed > epoch(baseline)
                                else 'new' if first is not None and baseline and first > epoch(baseline)
                                else 'history')
        row['activity_at'] = row.get('confirmed_content_change_at') if row['activity_kind'] == 'updated' else row.get('first_seen_at') if row['activity_kind'] == 'new' else None
    return times


def build_timeline(connection, announcements, changes, seen=None):
    times = source_times(connection)
    rows = {}
    # Indexed announcement fields remain the content authority. Changes supply
    # granular read state and revision history, never a second card.
    for change in changes:
        rows[change.get('group_key') or change['key']] = dict(change)
    for item in announcements:
        key = item['key']
        existing = rows.pop(key, {})
        row = dict(existing, **item)
        for field in ('events', 'event_ids', 'id', 'read', 'read_count', 'unread_count', 'change_count'):
            if field in existing:
                row[field] = existing[field]
        row.setdefault('events', [])
        row.setdefault('event_ids', [])
        row.setdefault('read', None)  # No recent event evidence is not unread.
        rows[key] = row
    result = []
    for identity, row in rows.items():
        key = row['key']
        if row.get('group_key', '').split('/')[-2:-1] == ['assignment']:
            key = row['scope'] + '/assignments/' + row['group_key'].rsplit('/', 1)[-1]
        metadata = times.get(key, {})
        if row.get('kind') == 'announcements' and seen is not None and metadata.get('historical_event_ids'):
            ids = metadata['historical_event_ids']
            row.update(event_ids=ids, id=row.get('id') or ids[-1],
                       read=all(event in seen for event in ids),
                       read_count=sum(event in seen for event in ids),
                       unread_count=sum(event not in seen for event in ids))
        for field in ('source_published_at', 'source_updated_at', 'source_created_at',
                      'first_seen_at', 'first_seen_basis', 'last_observed_at', 'last_observed_basis',
                      'confirmed_content_change_at', 'content_change_basis', 'initial_import_at', 'activity_kind', 'activity_at'):
            row[field] = metadata.get(field)
        if row.get('kind') == 'announcements':
            row['published_at'] = row['source_published_at']
        # Explicitly ignore the old posted_at OR created_at index alias.
        row['timeline_key'] = identity
        row['history_window_days'] = 30
        result.append(row)
    return result
