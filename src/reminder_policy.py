"""Pure selection over existing Store.tasks rows. Never imports a native bridge."""
import math
import re
from study_policy import LABELS

TYPES = {'canvas': 'Canvas 作业 / Assignments', 'notice_followup': '公告核对目标 / Notice review goals', 'manual': '个人待办 / Personal tasks'}
DEFAULTS = {'categories': ['graded', 'important', 'review'], 'types': list(TYPES),
            'excluded_course_ids': [], 'exclude_submitted': True, 'exclude_local_done': True}
REASONS = {
    'category': '重要程度未选中 / Importance not selected',
    'category_unknown': '重要程度未知 / Importance unknown',
    'type': '事项类型未选中 / Type not selected',
    'type_unknown': '事项类型未知 / Type unknown',
    'course': '课程已排除 / Course excluded',
    'course_unknown': '课程身份未确认，无法可靠选择课程 / Course identity unknown',
    'submitted': 'Canvas 本轮确认已提交、已评分、待评阅或豁免 / Canvas-confirmed submitted, graded, pending review or excused',
    'submission_unknown': 'Canvas 提交状态未确认 / Canvas submission not confirmed',
    'local_done': '个人进度已完成，不代表 Canvas 提交 / Personal progress complete; not Canvas submission',
    'source_unknown': 'Canvas 来源未知、过期或降级 / Canvas source unknown, stale or degraded',
    'date_unknown': 'Canvas 日期适用性未核实；预览不启用日期权威 / Canvas date applicability unverified; preview does not activate date authority',
    'inactive': '当前来源未确认可行动 / Source not confirmed actionable',
    'disabled': '此事项已单独停用提醒 / Reminders disabled for this item',
    'archived': '此事项已归档 / Task archived',
    'no_target': '没有可靠个人目标或提醒时间 / No reliable personal target or reminder time',
    'policy_unknown': '策略未能安全读取 / Policy unavailable',
}

def validate(value):
    if not isinstance(value, dict) or set(value) != set(DEFAULTS):
        raise ValueError('preferences_invalid')
    for key, allowed in [('categories', set(LABELS)), ('types', set(TYPES))]:
        values = value[key]
        if not isinstance(values, list) or any(type(v) is not str or v not in allowed for v in values) or len(values) != len(set(values)):
            raise ValueError('preferences_invalid')
    courses = value['excluded_course_ids']
    if not isinstance(courses, list) or len(courses) > 50 or any(type(v) is not str or not re.fullmatch(r'[1-9][0-9]{0,19}', v) for v in courses) or len(courses) != len(set(courses)):
        raise ValueError('preferences_invalid')
    if any(type(value[key]) is not bool for key in ('exclude_submitted', 'exclude_local_done')):
        raise ValueError('preferences_invalid')
    return {key: list(v) if isinstance(v, list) else v for key, v in value.items()}

def course_id(row):
    # Store keys preserve exact course identity; short display labels can collide.
    match = re.fullmatch(r'(?:notice/)?course_([1-9][0-9]{0,19})/(?:assignments|announcements)/[^/]+', str(row.get('key', '')))
    return match[1] if match else None

def current(confirmation):
    return isinstance(confirmation, dict) and confirmation.get('status') == 'current' and confirmation.get('confirmed_in_generation') is True and confirmation.get('trust_status') == 'CURRENT'

def finite(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0

def preview(rows, policy, *, now):
    policy = validate(policy) if policy is not None else None
    output = []
    for row in rows:
        reasons = []
        kind = row.get('kind')
        category = (row.get('policy') or {}).get('category')
        identity = course_id(row)
        if policy is None:
            reasons.append('policy_unknown')
        else:
            if kind not in TYPES: reasons.append('type_unknown')
            elif kind not in policy['types']: reasons.append('type')
            # Manual tasks have no importance classifier: never invent a tier.
            if kind != 'manual':
                if category not in LABELS: reasons.append('category_unknown')
                elif category not in policy['categories']: reasons.append('category')
                if identity is None: reasons.append('course_unknown')
                elif identity in policy['excluded_course_ids']: reasons.append('course')
            if policy['exclude_local_done'] and row.get('status') == 'done' and row.get('completion_basis') == 'local_manual':
                reasons.append('local_done')
            if kind == 'canvas':
                confirmed = current(row.get('submission_confirmation')) and row.get('canvas_submission_status') == 'confirmed'
                state = row.get('canvas_submission_value')
                if not confirmed or state not in ('unsubmitted', 'submitted', 'graded', 'pending_review', 'excused'):
                    reasons.append('submission_unknown')
                elif policy['exclude_submitted'] and (
                        state == 'excused' or row.get('canvas_submission') == '本轮确认：已豁免' or
                        state in ('submitted', 'graded', 'pending_review') and not row.get('submission_outstanding')):
                    reasons.append('submitted')
                # No deadline authority activation/probe in this slice. A personal
                # target stays personal, even when a cached authority flag is true.
                if row.get('due_basis') != 'personal_due_override': reasons.append('date_unknown')
            if kind in ('canvas', 'notice_followup'):
                if row.get('native_source_trust') != 'CURRENT' or not current(row.get('source_confirmation')):
                    reasons.append('source_unknown')
                if row.get('eligible') is not True or row.get('actionable') is not True: reasons.append('inactive')
            if row.get('native_enabled') is not True: reasons.append('disabled')
            if row.get('status') == 'archived': reasons.append('archived')
            if not finite(row.get('due_epoch')) and not (finite(row.get('snooze_until')) and row['snooze_until'] > now):
                reasons.append('no_target')
        output.append({'key': str(row.get('key', ''))[:200], 'title': str(row.get('title', ''))[:250],
                       'course': str(row.get('course', ''))[:100], 'course_id': identity,
                       'source_trust': 'PERSONAL' if kind == 'manual' else row.get('native_source_trust') if row.get('native_source_trust') in ('CURRENT', 'STALE', 'DEGRADED') else 'UNKNOWN',
                       'submission_trust': (row.get('submission_confirmation') if isinstance(row.get('submission_confirmation'), dict) else {}).get('trust_status', 'UNKNOWN') if kind == 'canvas' else 'NOT_APPLICABLE',
                       'completion_basis': row.get('completion_basis', 'local_default'),
                       'kind': kind if kind in TYPES else 'unknown', 'category': category if category in LABELS else None,
                       'included': not reasons, 'reasons': reasons, 'reason_labels': [REASONS[r] for r in reasons]})
    included = sum(row['included'] for row in output)
    reasons = {key: sum(key in row['reasons'] for row in output) for key in REASONS}
    return {'total': len(output), 'included': included, 'excluded': len(output) - included,
            'reason_counts': {k: v for k, v in reasons.items() if v}, 'items': output,
            'external_writes': False, 'policy_applied_to_native': False}

def examples(now):
    """Deliberately synthetic Store-task shape; no actual user data or secrets."""
    proof = {'status': 'current', 'confirmed_in_generation': True, 'trust_status': 'CURRENT'}
    base = {'key': 'course_9001/assignments/1', 'title': '示例：重要作业个人目标', 'course': 'DEMO1001',
            'kind': 'canvas', 'policy': {'category': 'important'}, 'status': 'todo', 'completion_basis': 'local_default',
            'native_enabled': True, 'native_source_trust': 'CURRENT', 'source_confirmation': proof,
            'eligible': True, 'actionable': True, 'submission_confirmation': proof,
            'canvas_submission_status': 'confirmed', 'canvas_submission_value': 'unsubmitted',
            'due_basis': 'personal_due_override', 'due_epoch': now + 86400}
    rows = [base]
    for number, patch in enumerate([
        {'title': '示例：Canvas 有正分值', 'policy': {'category': 'graded'}},
        {'title': '示例：一般学习资料', 'policy': {'category': 'routine'}},
        {'title': '示例：自愿活动', 'policy': {'category': 'optional'}},
        {'title': '示例：重要程度待核实', 'policy': {'category': 'review'}},
        {'title': '示例：另一课程的重要事项', 'course': 'DEMO1002'},
        {'title': '示例：Canvas 已提交', 'canvas_submission_value': 'submitted'},
        {'title': '示例：仅个人勾选完成', 'status': 'done', 'completion_basis': 'local_manual'},
        {'title': '示例：提交状态未知', 'submission_confirmation': {}, 'canvas_submission_status': 'last_known_unconfirmed'},
        {'title': '示例：来源降级', 'native_source_trust': 'DEGRADED', 'source_confirmation': {}, 'actionable': False},
        {'title': '示例：未经核实的 Canvas 日期', 'due_basis': 'canvas_due_at_unverified_for_user'},
        {'title': '示例：个人待办', 'kind': 'manual', 'policy': None},
        {'title': '示例：公告核对目标', 'kind': 'notice_followup', 'due_basis': 'system_review_goal'},
    ], 2):
        key = ('manual/demo' if patch.get('kind') == 'manual' else 'notice/course_9001/announcements/13' if patch.get('kind') == 'notice_followup' else f"course_{9002 if number == 6 else 9001}/assignments/{number}")
        rows.append(dict(base, key=key, **patch))
    return rows
