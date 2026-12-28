"""Pure stdlib, zero-LLM, zero-network local tiered tonight-priority builder."""
import datetime as dt
import json
import math
import re
import time

import settings
from exam_authority import exam_clock, exam_date

TIER1_SECONDS = 48 * 3600
TIER2_SECONDS = 7 * 86400

RESUBMIT_LABEL = '老师要求重交'
TIER1_LABEL = '48 小时内未确认提交'
TIER2_LABEL = '7 天内截止或考试'
TIER3_LABEL = '近期课件变动待核对'
OVERDUE_LABEL = '已过截止 · 待确认'
NO_DUE_LABEL = '无截止日期 · 待确认'

TIER3_REASON_TEXT = '本地记录检测到课件变动，建议核对是否影响作业或复习'

_EXCLUDED_SOURCE_STATES = frozenset({'deleted', 'hidden', 'unpublished'})
_PERCENT_NUM_RE = re.compile(r'(\d+(?:\.\d+)?)\s*[%％]')
_RANGE_SPLIT_RE = re.compile(r'\s*[–—]\s*|\s+-\s+')


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _fmt_num(value):
    if _is_number(value):
        return str(int(value)) if float(value).is_integer() else f'{float(value):g}'
    return str(value)


def _epoch_to_iso(epoch_value):
    return (
        dt.datetime.fromtimestamp(float(epoch_value), tz=dt.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace('+00:00', 'Z')
    )


def _parse_instant(value):
    """Return (epoch_float, tzinfo_or_none, canonical_iso) for aware ISO, datetime, or finite epoch."""
    if value is None or isinstance(value, bool):
        return None, None, None
    if _is_number(value):
        epoch_val = float(value)
        try:
            return epoch_val, dt.timezone.utc, _epoch_to_iso(epoch_val)
        except (OSError, OverflowError, ValueError):
            return None, None, None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            return None, None, None
        epoch_val = value.timestamp()
        return epoch_val, value.tzinfo, value.isoformat()
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None, None, None
        normalized = raw[:-1] + '+00:00' if raw.endswith(('Z', 'z')) else raw
        try:
            parsed = dt.datetime.fromisoformat(normalized)
        except ValueError:
            return None, None, None
        if parsed.tzinfo is None:
            return None, None, None
        try:
            epoch_val = parsed.timestamp()
        except (OSError, OverflowError, ValueError):
            return None, None, None
        if not math.isfinite(epoch_val):
            return None, None, None
        return epoch_val, parsed.tzinfo, raw
    return None, None, None


def _resolve_now(now, tz=None):
    """An epoch carries no zone, so written exam times then follow the course timezone."""
    if now is None:
        now = time.time()
    epoch_val, tz_info, iso_text = _parse_instant(now)
    if epoch_val is None:
        raise ValueError('invalid_now_timestamp')
    if tz is None:
        tz = settings.timezone() if _is_number(now) else tz_info
    return epoch_val, tz, iso_text


def _scope_of_course(course):
    scope = course.get('scope') or course.get('course_scope')
    if isinstance(scope, str) and scope.strip():
        return scope.strip()
    cid = course.get('id') or course.get('course_id')
    if cid is not None and not isinstance(cid, bool) and str(cid).strip():
        return f'course_{str(cid).strip()}'
    return ''


def _course_label(course, fallback=''):
    if isinstance(course, dict):
        for field in ('course_name', 'name', 'course_code', 'code', 'course'):
            val = course.get(field)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return fallback or '未知课程'


def _build_course_map(courses):
    course_map = {}
    for course in courses or ():
        if not isinstance(course, dict):
            continue
        scope = _scope_of_course(course)
        if scope and scope not in course_map:
            course_map[scope] = course
    return course_map


def _task_scope(task):
    for field in ('scope', 'course_scope'):
        val = task.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    key = str(task.get('source_key') or task.get('key') or '').strip()
    if key.startswith('notice/'):
        key = key[7:]
    if '/' in key:
        head = key.split('/', 1)[0]
        if head.startswith(('course_', 'group_')):
            return head
    return ''


def _task_course_name(task, course_map, scope):
    course = course_map.get(scope)
    if course is not None:
        return _course_label(course, scope)
    for field in ('course_name', 'course', 'course_code'):
        val = task.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return scope or '个人'


def _extract_due(task):
    """Return (due_epoch, due_iso, due_basis_text)."""
    personal_due = task.get('personal_due')
    local_status = str(task.get('status') or 'todo').strip().lower()
    if personal_due is not None and local_status not in ('done', 'archived'):
        ep, _, iso_str = _parse_instant(personal_due)
        if ep is not None:
            return ep, iso_str, '个人目标日期'

    raw_epoch = task.get('due_epoch')
    if _is_number(raw_epoch):
        ep = float(raw_epoch)
        iso_str = None
        for iso_field in ('source_due_at', 'due_at', 'recorded_source_due_at'):
            cand_ep, _, cand_iso = _parse_instant(task.get(iso_field))
            if cand_ep is not None and abs(cand_ep - ep) < 1.0:
                iso_str = cand_iso
                break
        if iso_str is None:
            iso_str = _epoch_to_iso(ep)
        return ep, iso_str, '课程截止记录'

    # Respect explicit null source_due_at when no other due field is set.
    has_explicit_null_source = (
        'source_due_at' in task and task['source_due_at'] is None
    )
    due_fields = (
        ('due_at', 'recorded_source_due_at', 'source_due')
        if has_explicit_null_source
        else ('source_due_at', 'due_at', 'recorded_source_due_at', 'source_due')
    )
    for field in due_fields:
        val = task.get(field)
        ep, _, iso_str = _parse_instant(val)
        if ep is not None:
            return ep, iso_str, f'本地截止记录（{field}）'
    return None, None, '无截止日期记录'


def _extract_weight(task):
    """Return (numeric_value_or_none, source_kind)."""
    assessment = task.get('assessment') if isinstance(task.get('assessment'), dict) else {}
    policy = task.get('policy') if isinstance(task.get('policy'), dict) else {}
    candidates = (
        (task.get('weight'), 'weight'),
        (assessment.get('group_weight'), 'group_weight'),
        (policy.get('group_weight'), 'group_weight'),
        (assessment.get('points_possible'), 'points_possible'),
        (task.get('points_possible'), 'points_possible'),
        (policy.get('points'), 'points_possible'),
    )
    for val, kind in candidates:
        if _is_number(val) and float(val) >= 0:
            return float(val), kind
    return None, 'unknown'


def _extract_submission(task):
    """Return (submission_state, needs_resubmission, is_excluded)."""
    cs = task.get('canvas_status') if isinstance(task.get('canvas_status'), dict) else {}
    raw = cs.get('raw') if isinstance(cs.get('raw'), dict) else {}
    sub_obj = task.get('submission') if isinstance(task.get('submission'), dict) else {}

    needs_resubmission = (
        cs.get('needs_resubmission') is True
        or raw.get('redo_request') is True
        or task.get('needs_resubmission') is True
    )

    state = None
    for candidate in (
        cs.get('state'),
        raw.get('workflow_state'),
        task.get('submission_state'),
        task.get('canvas_submission_value'),
        sub_obj.get('workflow_state'),
    ):
        if isinstance(candidate, str) and candidate.strip():
            state = candidate.strip().lower()
            break

    if raw.get('excused') is True or task.get('excused') is True or sub_obj.get('excused') is True:
        state = 'excused'
    elif (cs.get('received') is True) and (not state or state == 'unknown'):
        state = 'submitted'
    elif not state:
        state = 'unknown'

    local_status = str(task.get('status') or 'todo').strip().lower()
    source_state = str(task.get('source_state') or '').strip().lower()
    action_priority = task.get('action_priority')
    ap_category = (
        str(action_priority.get('category') or '').strip().lower()
        if isinstance(action_priority, dict)
        else ''
    )

    is_submitted = (
        state == 'submitted'
        or cs.get('received') is True
        or (state == 'graded' and (cs.get('received') is True or cs.get('resolved') is True))
    )
    is_excused = state == 'excused'
    is_done_or_archived = local_status in ('done', 'archived') or ap_category == 'complete'
    is_removed = source_state in _EXCLUDED_SOURCE_STATES

    excluded = (not needs_resubmission) and (is_excused or is_submitted or is_done_or_archived or is_removed)
    return state, needs_resubmission, excluded


def _dedupe_tasks(tasks):
    """Deduplicate duplicate sync records by key deterministically."""
    chosen = {}
    for idx, task in enumerate(tasks or ()):
        if not isinstance(task, dict):
            continue
        key = str(task.get('key') or task.get('source_key') or '').strip()
        if not key:
            continue
        obs_ep, _, _ = _parse_instant(task.get('observed_at') or task.get('last_seen'))
        upd_ep, _, _ = _parse_instant(task.get('updated_at'))
        state, needs_resub, excluded = _extract_submission(task)
        due_ep, _, _ = _extract_due(task)
        weight, _ = _extract_weight(task)
        # Prefer fresher observation, then resolved/excluded state over stale unknown,
        # then richer metadata, then canonical payload tie-breaker.
        try:
            canon = json.dumps(task, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            canon = str(idx)
        score = (
            obs_ep if obs_ep is not None else float('-inf'),
            upd_ep if upd_ep is not None else float('-inf'),
            1 if needs_resub else 0,
            1 if excluded else 0,
            0 if state == 'unknown' else 1,
            1 if due_ep is not None else 0,
            1 if weight is not None else 0,
            canon,
        )
        prev = chosen.get(key)
        if prev is None or score > prev[0]:
            chosen[key] = (score, task)
    return [chosen[k][1] for k in sorted(chosen)]


def _submission_reason(state, needs_resubmission):
    if needs_resubmission:
        return '提交状态：要求重交'
    if state == 'unknown':
        return '提交状态：未知（本地记录未确认是否已提交）'
    if state == 'unsubmitted':
        return '提交状态：未提交'
    if state == 'external':
        return '提交状态：未知（需在外部平台核对）'
    if state == 'no_online':
        return '提交状态：无需在线提交'
    if state == 'graded':
        return '提交状态：有评分记录但未确认回执'
    return f'提交状态：{state}（本地记录）'


def _weight_reason(weight, weight_kind):
    if weight is None:
        return '权重/分值：未知'
    num = _fmt_num(weight)
    if weight_kind == 'group_weight':
        return f'所属作业组占 {num}%（不是这一份作业的占比）'
    if weight_kind == 'weight':
        return f'任务记录的占比：{num}%'
    return f'分值：{num} 分（不等同总评占比）'


def _task_headline(label, state, needs_resubmission):
    """One plain sentence; every technical basis stays in ``reasons``."""
    if needs_resubmission:
        return {
            RESUBMIT_LABEL: '老师让你重交，原截止时间已过，先确认现在还能不能交',
            NO_DUE_LABEL: '老师让你重交，但没写截止时间，先问清楚',
        }.get(label, '老师让你重交，还没到截止时间')
    status = {
        'unsubmitted': '还没提交',
        'no_online': '不用在线提交，确认做完就行',
        'external': '要到外部平台确认有没有交',
        'graded': '有评分，但没查到提交回执',
    }.get(state, '还没确认交没交')
    when = {TIER1_LABEL: '48 小时内截止', TIER2_LABEL: '一周内截止', OVERDUE_LABEL: '截止时间已过'}
    return f"{when.get(label, '老师没写截止日期')}，{status}"


def _build_task_item(task, course_map, *, tier, tier_label, due_ep, due_iso, due_basis,
                     weight, weight_kind, state, needs_resubmission, action_label):
    key = str(task.get('key') or task.get('source_key') or '').strip()
    title = str(task.get('title_zh') or task.get('title') or key).strip()
    scope = _task_scope(task)
    course_name = _task_course_name(task, course_map, scope)
    reasons = [
        _submission_reason(state, needs_resubmission),
        _weight_reason(weight, weight_kind),
        f'时间依据：{due_basis}',
    ]
    action_priority = task.get('action_priority')
    if isinstance(action_priority, dict) and action_priority.get('category') == 'closed':
        reasons.append('本地状态：入口已关闭，需核对课程要求')
    if task.get('deadline_authoritative') is False and due_ep is not None:
        reasons.append('截止适用性：待核实')
    return {
        'key': key,
        'title': title,
        'course_scope': scope,
        'course_name': course_name,
        'tier': tier,
        'tier_label': tier_label,
        'due_epoch': due_ep,
        'due_at': due_iso,
        'weight': weight,
        'submission_state': state,
        'headline': _task_headline(tier_label, state, needs_resubmission),
        'reasons': reasons,
        'target_view': 'tasks',
        'target_key': key,
        'action_label': action_label,
    }


def _exam_slot(field, fact, clock_text, now_dt):
    """Resolve one recorded exam fact to a local slot, or None when it is unreadable."""
    tz_info = now_dt.tzinfo
    raw = str(fact.get('value') or '').strip()
    if field == 'schedule':
        start, end = [_parse_instant(part.strip())[0] for part in (_RANGE_SPLIT_RE.split(raw, maxsplit=1) + [''])[:2]]
        if start is None:
            return None
        start_dt = dt.datetime.fromtimestamp(start, tz=tz_info)
        end_dt = dt.datetime.fromtimestamp(end, tz=tz_info) if end is not None else None
        clock = True
    else:
        written, _, _ = _parse_instant(
            fact.get('source_at')
            or (fact.get('first_seen') if fact.get('kind') == 'syllabus' else None)
            or fact.get('observed_at')
        )
        reference = dt.datetime.fromtimestamp(written, tz=tz_info) if written is not None else now_dt
        day = exam_date(raw, reference)
        if day is None:
            return None
        clock = exam_clock(clock_text)
        start_dt = dt.datetime.combine(day, dt.time(*(clock[0] if clock else (0, 0))), tzinfo=tz_info)
        end_dt = dt.datetime.combine(day, dt.time(*clock[1]), tzinfo=tz_info) if clock and clock[1] else None
    span = ''
    if clock:
        span = start_dt.strftime('%H:%M')
        if end_dt and end_dt > start_dt and end_dt.date() == start_dt.date():
            span += end_dt.strftime('–%H:%M')
    return {
        'start': start_dt,
        'time_known': bool(clock),
        'clock': span,
        # With no written time the exam stays ahead until its day is over.
        'last': start_dt if clock else start_dt + dt.timedelta(days=1),
        'title': str(fact.get('source_title') or '').strip(),
        'written_at': _parse_instant(fact.get('source_at'))[0],
    }


def _exam_slots(fields, now_dt):
    """Return (slots, conflict); several slots mean the sources disagree on the day."""
    time_rule = fields.get('time')
    clock_text = '' if not time_rule or time_rule.get('conflict') is True else time_rule['versions'][-1].get('value')
    slots, conflict = [], False
    for field in ('schedule', 'date'):
        rule = fields.get(field)
        if not rule:
            continue
        disputed = rule.get('conflict') is True
        facts = [v for v in rule['versions'] if not v.get('historical')] if disputed else rule['versions'][-1:]
        found = [slot for slot in (_exam_slot(field, fact, clock_text, now_dt) for fact in facts) if slot]
        conflict = conflict or (disputed and bool(found))
        slots.extend(found)
    if conflict or len(slots) < 2 or slots[0]['start'].date() == slots[1]['start'].date():
        return (slots if conflict else slots[:1]), conflict
    # The calendar and a notice name different days: only a proven later source wins.
    if None in (slots[0]['written_at'], slots[1]['written_at']) or slots[0]['written_at'] == slots[1]['written_at']:
        return slots, True
    return [max(slots, key=lambda slot: slot['written_at'])], False


def _extract_exam_items(courses, now_ep, tz_info):
    """List every upcoming exam recorded in exam_authority, nearest first."""
    now_dt = dt.datetime.fromtimestamp(now_ep, tz=tz_info)
    seen = set()
    items = []
    for course in sorted((c for c in (courses or ()) if isinstance(c, dict)), key=_scope_of_course):
        scope = _scope_of_course(course)
        if not scope:
            continue
        course_name = _course_label(course, scope)
        rules = course.get('exam_authority')
        if not isinstance(rules, list):
            continue

        by_exam = {}
        final_weight = None
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            versions = rule.get('versions')
            if not isinstance(versions, list) or not versions or not all(isinstance(v, dict) for v in versions):
                continue
            field = str(rule.get('field') or '').strip()
            exam_name = str(rule.get('exam') or '').strip() or '考试'
            if field == 'final_weight' and rule.get('conflict') is not True and final_weight is None:
                m_pct = _PERCENT_NUM_RE.search(str(versions[-1].get('value') or ''))
                if m_pct:
                    final_weight = float(m_pct.group(1))
            by_exam.setdefault(exam_name, {})[field] = rule

        for exam_name in sorted(by_exam):
            fields = by_exam[exam_name]
            slots, date_conflict = _exam_slots(fields, now_dt)
            if not slots or max(slot['last'] for slot in slots) < now_dt:
                continue
            slot = min((s for s in slots if s['last'] >= now_dt), key=lambda s: s['start'])
            due_ep = slot['start'].timestamp()
            dedupe_key = (scope, exam_name, int(round(due_ep)))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            weight = final_weight if exam_name == '期末' else None
            titles = list(dict.fromkeys(s['title'] for s in slots if s['title']))
            reasons = [
                '来源：考试日程' + ''.join(f'《{title}》' for title in titles),
                '提交状态：不适用（考试日程）',
                f'期末占比：{_fmt_num(weight)}%' if weight is not None else '权重/分值：未知',
            ]
            if date_conflict:
                reasons.append('日期：两处说法不一，尚未确认哪个有效')
            elif not slot['time_known']:
                reasons.append('时间：来源没有写明具体几点')
            location = ''
            loc_rule = fields.get('location')
            if loc_rule and loc_rule.get('conflict') is not True:
                location = str(loc_rule['versions'][-1].get('value') or '').strip()
            if location:
                reasons.append(f'地点：{location}')
            items.append({
                'exam': exam_name,
                'day': slot['start'].date().isoformat(),
                'clock': slot['clock'],
                'time_known': slot['time_known'],
                'date_conflict': date_conflict,
                'conflict_days': sorted({s['start'].date().isoformat() for s in slots}) if date_conflict else [],
                'location': location,
                'headline': '一周内考试' + (f'，占总评 {_fmt_num(weight)}%' if weight is not None else '，先看考规和考试范围'),
                'key': f'exam:{scope}:{exam_name}:{int(round(due_ep))}',
                'title': f'{course_name} · {exam_name}',
                'course_scope': scope,
                'course_name': course_name,
                'tier': 2,
                'tier_label': TIER2_LABEL,
                'due_epoch': due_ep,
                'due_at': slot['start'].isoformat(),
                'weight': weight,
                'submission_state': 'not_applicable',
                'reasons': reasons,
                'target_view': 'courses',
                'target_key': scope,
                'action_label': '看考规',
            })
    return sorted(items, key=_sort_key)


def _file_version(label, record):
    text = f"{label}：ID {record.get('id') or '未知'} · 版本 {str(record.get('version') or '未知')[:8]}"
    return text + (f" · SHA-256 {record['hash8']}" if record.get('hash8') else '')


def _extract_material_items(material_ledger, course_map):
    """Build at most one summary item per course with replaced or drifted local materials."""
    if not isinstance(material_ledger, dict):
        return []
    ledger_courses = material_ledger.get('courses')
    if not isinstance(ledger_courses, dict):
        return []
    items = []
    for scope in sorted(ledger_courses):
        entry = ledger_courses[scope]
        if not isinstance(entry, dict):
            continue
        replaced_seen = set()
        replaced_names = []
        files = []
        for change in entry.get('silently_replaced') or ():
            if not isinstance(change, dict):
                continue
            old = change.get('old') if isinstance(change.get('old'), dict) else {}
            new = change.get('new') if isinstance(change.get('new'), dict) else {}
            sig = (str(old.get('id') or ''), str(old.get('version') or ''), str(new.get('id') or ''), str(new.get('version') or ''))
            if sig in replaced_seen:
                continue
            replaced_seen.add(sig)
            name = str(new.get('name') or old.get('name') or '未命名课件').strip()
            if name not in replaced_names:
                replaced_names.append(name)
            files.append({'name': name, 'change': '老师更新', 'changed_at': new.get('updated_at') or None,
                          'details': [_file_version('旧', old), _file_version('新', new)]})

        drift_seen = set()
        drift_names = []
        for drift in entry.get('local_hash_drift') or ():
            if not isinstance(drift, dict):
                continue
            sig = (str(drift.get('id') or ''), str(drift.get('version') or ''), str(drift.get('actual_hash8') or ''))
            if sig in drift_seen:
                continue
            drift_seen.add(sig)
            name = str(drift.get('name') or '未命名课件').strip()
            if name not in drift_names:
                drift_names.append(name)
            files.append({'name': name, 'change': '本机文件和下载时不同', 'changed_at': None,
                          'details': [_file_version('记录', drift), f"本机 SHA-256 {drift.get('actual_hash8') or '未知'}"]})

        if not replaced_seen and not drift_seen:
            continue
        course_name = _course_label(course_map.get(scope), scope)
        sample_names = list(dict.fromkeys(replaced_names + drift_names))[:3]
        detail_parts = []
        if replaced_seen:
            detail_parts.append(f'疑似替换 {len(replaced_seen)} 项')
        if drift_seen:
            detail_parts.append(f'本地哈希差异 {len(drift_seen)} 项')
        reasons = [
            TIER3_REASON_TEXT,
            f"来源：material_ledger（{'，'.join(detail_parts)}）",
            '提交状态：不适用（课件变动记录）',
            '权重/分值：未知',
        ]
        if sample_names:
            reasons.append(f"涉及文件：{'、'.join(sample_names)}")
        items.append({
            'key': f'material:{scope}:changes',
            'title': f'{course_name} · 课件变动待核对（{len(replaced_seen) + len(drift_seen)} 项）',
            'course_scope': scope,
            'course_name': course_name,
            'tier': 3,
            'tier_label': TIER3_LABEL,
            'due_epoch': None,
            'due_at': None,
            'weight': None,
            'submission_state': 'material_changed',
            'files': files,
            'reasons': reasons,
            'target_view': 'materials',
            'target_key': scope,
            'action_label': '核对课件',
        })
    return items


def _sort_key(item):
    due_ep = item['due_epoch']
    weight = item['weight']
    return (
        (0, float(due_ep)) if due_ep is not None else (1, 0.0),
        (0, -float(weight)) if weight is not None else (1, 0.0),
        str(item['key']),
    )


def build_tonight_priority(tasks, courses, material_ledger=None, *, now=None, last_sync_at=None, tz=None) -> dict:
    """Build deterministic tonight-priority, exam countdown and material-change data purely offline."""
    now_ep, tz_info, generated_at = _resolve_now(now, tz)
    course_map = _build_course_map(courses)
    sync_at = last_sync_at.strip() if isinstance(last_sync_at, str) and last_sync_at.strip() else None

    resubmit = []
    tier1 = []
    tier2 = []
    needs_attention = []

    for task in _dedupe_tasks(tasks):
        state, needs_resubmission, excluded = _extract_submission(task)
        if excluded:
            continue
        due_ep, due_iso, due_basis = _extract_due(task)
        weight, weight_kind = _extract_weight(task)

        settled = (str(task.get('status') or 'todo').strip().lower() in ('done', 'archived')
                   or str(task.get('source_state') or '').strip().lower() in _EXCLUDED_SOURCE_STATES)
        if needs_resubmission and not settled and (due_ep is None or due_ep < now_ep):
            # A passed deadline never hides work the teacher has asked for again.
            resubmit.append(_build_task_item(
                task, course_map,
                tier=1, tier_label=RESUBMIT_LABEL if due_ep is not None else NO_DUE_LABEL,
                due_ep=due_ep, due_iso=due_iso, due_basis=due_basis,
                weight=weight, weight_kind=weight_kind,
                state=state, needs_resubmission=True,
                action_label='去重交',
            ))
            continue

        if due_ep is None:
            needs_attention.append(_build_task_item(
                task, course_map,
                tier=None, tier_label=NO_DUE_LABEL,
                due_ep=None, due_iso=None, due_basis=due_basis,
                weight=weight, weight_kind=weight_kind,
                state=state, needs_resubmission=needs_resubmission,
                action_label='查看作业',
            ))
            continue

        delta = due_ep - now_ep
        if delta < 0:
            needs_attention.append(_build_task_item(
                task, course_map,
                tier=None, tier_label=OVERDUE_LABEL,
                due_ep=due_ep, due_iso=due_iso, due_basis=due_basis,
                weight=weight, weight_kind=weight_kind,
                state=state, needs_resubmission=needs_resubmission,
                action_label='核对补交',
            ))
        elif delta <= TIER1_SECONDS:
            tier1.append(_build_task_item(
                task, course_map,
                tier=1, tier_label=TIER1_LABEL,
                due_ep=due_ep, due_iso=due_iso, due_basis=due_basis,
                weight=weight, weight_kind=weight_kind,
                state=state, needs_resubmission=needs_resubmission,
                action_label='立即核对',
            ))
        elif delta <= TIER2_SECONDS:
            tier2.append(_build_task_item(
                task, course_map,
                tier=2, tier_label=TIER2_LABEL,
                due_ep=due_ep, due_iso=due_iso, due_basis=due_basis,
                weight=weight, weight_kind=weight_kind,
                state=state, needs_resubmission=needs_resubmission,
                action_label='查看安排',
            ))

    exams = _extract_exam_items(courses, now_ep, tz_info)
    tier2.extend(exam for exam in exams
                 if not exam['date_conflict'] and exam['due_epoch'] - now_ep <= TIER2_SECONDS)

    resubmit.sort(key=_sort_key)
    tier1.sort(key=_sort_key)
    tier2.sort(key=_sort_key)
    needs_attention.extend(resubmit[3:])
    needs_attention.sort(key=_sort_key)

    return {
        'top_items': (resubmit + tier1 + tier2)[:3],
        'exams': exams,
        'material_changes': _extract_material_items(material_ledger, course_map),
        'needs_attention': needs_attention,
        'last_sync_at': sync_at,
        'generated_at': generated_at,
        'offline_ready': True,
        'canvas_requests': 0,
    }
