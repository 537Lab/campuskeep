"""Explainable local task triage from dates, observations and personal progress.

No title/text heuristics, transport, persistence or source-authority upgrades.
The six action classes are separate from the user's existing inbox/progress.
"""
import datetime as dt
import math

NEAR_SECONDS = 7 * 86400
HISTORY_SECONDS = 30 * 86400
CLASSES = ('near_deadline', 'overdue', 'closed', 'complete', 'actionable', 'historical')
LABELS = {
    'near_deadline': '临近截止', 'overdue': '截止已过',
    'closed': '已关闭 · 需另行处理', 'complete': '已完成',
    'actionable': '待安排', 'historical': '历史记录',
}


def _epoch(value):
    try:
        if isinstance(value, bool): return None
        if isinstance(value, (int, float)):
            return value if math.isfinite(value) else None
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.timestamp() if parsed.tzinfo else None
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None


def task_view(task, category, current, source_resolved, source_obligation):
    """Single read-only view contract for Today, Tasks, Detail and old lanes.

    Archive is a personal choice, not a waiver. Keep that choice and expose a
    separate unresolved flag; never persist this derived projection.
    """
    sub = task.get('canvas_status') or {}
    status = task.get('status', 'todo')
    manual = task.get('kind') == 'manual'
    notice = task.get('kind') == 'notice_followup'
    non_canvas = manual or notice
    state = sub.get('state', 'unknown')
    redo = sub.get('needs_resubmission') is True
    received = sub.get('received') is True or state == 'submitted'
    verify = not non_canvas and (state in ('unknown', 'external') or
                                 not current and not source_resolved)
    personal_remaining = status not in ('done', 'archived') and bool(
        non_canvas or state == 'no_online' or task.get('personal_due') is not None or
        status in ('doing', 'waiting') or task.get('personal_progress_explicit'))
    historical = category == 'historical'
    primary = ('history' if historical else 'verify' if verify else
               'pending' if source_obligation or personal_remaining else 'all')
    archived_unresolved = status == 'archived' and (source_obligation or verify)
    if manual: label = '个人任务'
    elif notice: label = '公告核对目标'
    elif redo: label = '要求重交' if current else '待核对 · 上次要求重交'
    elif state == 'excused': label = '已豁免'
    elif received: label = '已提交' if current else '已提交记录'
    elif state == 'graded': label = '有评分记录'
    elif state == 'unsubmitted': label = '未提交' if current else '待核对 · 上次未提交'
    elif state == 'no_online': label = '无需在线提交'
    elif state == 'external': label = '需在外部平台核对'
    else: label = '提交状态未知'
    legacy = ('history' if historical else 'complete' if primary == 'all' else
              'doing' if status == 'doing' else 'needs')
    return dict(schema='campuskeep.task-view.v1', primary=primary,
                pending=primary == 'pending' or bool(archived_unresolved and source_obligation),
                needs_verification=verify, history=historical, source_obligation=source_obligation,
                source_resolved=bool(source_resolved), received=received,
                personal_remaining=personal_remaining, archived_unresolved=archived_unresolved,
                canvas_label=label, legacy_group=legacy,
                strike_title=bool(non_canvas and status == 'done'))


def project(task, clock, state=None):
    """Return additive task metadata; never mutate source or personal status.

    Old undelivered work becomes history after 30 days unless an explicit
    missing/redo signal or personal active intention keeps it in consideration.
    A missing lock field and explicit null lock both leave acceptance unknown.
    An unexpired lock date alone does not establish that submissions are open.
    """
    state = state or {}
    status = task.get('status', 'todo')
    sub = task.get('canvas_status') or {}
    personal_due = _epoch(task.get('personal_due'))
    # Keep saved targets as data, but completed/archived personal work no
    # longer lends its date to source obligations or home urgency.
    active_target = personal_due if status not in ('done', 'archived') else None
    manual = task.get('kind') == 'manual'
    notice = task.get('kind') == 'notice_followup'
    non_canvas = manual or notice
    personal = active_target is not None or non_canvas
    due = active_target if active_target is not None else _epoch(task.get('due_epoch')) if non_canvas else _epoch(task.get('source_due'))
    current = bool(sub.get('current')) if not non_canvas else True
    authoritative = non_canvas or bool(task.get('deadline_authoritative'))
    # Applicability proof survives cache ageing; freshness remains separate.
    due_usable = personal or authoritative
    if not due_usable:
        due = None  # Retain the raw value on the task, not in date judgments.
    lock = _epoch(task.get('source_lock_at'))
    unlock = _epoch(task.get('source_unlock_at'))
    source_current = bool(task.get('source_current', current))
    source_proven = bool(task.get('source_verified', authoritative))
    scheduled = source_proven and unlock is not None and unlock > clock
    closed = source_proven and ((lock is not None and lock <= clock) or (task.get('source_locked_for_user') is True and not scheduled))
    needs_redo = sub.get('needs_resubmission') is True
    submitted = (sub.get('state') in ('submitted', 'excused') or
                 sub.get('state') == 'graded' and (sub.get('received') or sub.get('resolved'))) and not needs_redo
    # A source receipt closes the submission action, not a student's study plan.
    personal_remaining = bool(submitted and status not in ('done', 'archived') and (status in ('doing', 'waiting') or personal_due is not None
                                            or status == 'todo' and task.get('personal_progress_explicit') is True))
    if personal_remaining:
        personal = True
        due = personal_due
        due_usable = True
    submission_types = set(sub.get('submission_types') or [])
    online = bool(submission_types & {'online_upload', 'online_text_entry', 'online_url', 'media_recording', 'student_annotation'})
    attempts = task.get('source_allowed_attempts')
    used = sub.get('attempt')
    attempts_open = attempts in (None, -1) or (type(attempts) is int and type(used) is int and used < attempts)
    accepting = bool(current and source_current and source_proven and online and not submitted
                     and (sub.get('state') == 'unsubmitted' or needs_redo)
                     and task.get('source_locked_for_user') is False and task.get('source_lock_known')
                     and not closed and not scheduled and attempts_open)
    active_intent = non_canvas or status in ('doing', 'waiting') or active_target is not None
    history_date = due if due is not None else lock if source_proven else None
    old = history_date is not None and clock - history_date > HISTORY_SECONDS
    source_obligation = bool(not non_canvas and current and not submitted and
                             (sub.get('state') == 'unsubmitted' or sub.get('missing') is True or needs_redo))
    history = old and not active_intent and sub.get('missing') is not True and not needs_redo and not source_obligation
    reasons = []
    next_action = '查看作业要求，安排下一步'
    next_action_kind = 'review_requirements'
    timing = 'no_deadline' if due is None and (personal or (authoritative and task.get('canvas_due_state') == 'none')) else 'date_unknown' if due is None else 'later'
    basis = 'personal' if personal else 'current_source' if current else 'last_observation'

    if status == 'archived':
        category = 'historical'; reasons.append('personal_archived')
        next_action = '需要继续时，从历史记录恢复'; next_action_kind = 'restore'
    elif status == 'done' and not needs_redo and (non_canvas or submitted or sub.get('state') == 'no_online'):
        category = 'complete'; reasons.append('personal_done')
        next_action = '公告核对已完成' if notice else '个人任务已完成' if manual else '个人已完成；可在 Canvas 核对提交结果'
        next_action_kind = 'review_completion'
    elif submitted and not personal_remaining:
        category = 'complete'; reasons.append('source_' + sub['state'])
        next_action = '查看提交记录或教师反馈'; next_action_kind = 'review_submission'
    elif closed and not history and not personal_remaining:
        category = 'closed'; reasons.append('source_locked' if task.get('source_locked_for_user') is True else 'source_lock_elapsed')
        next_action = '查看课程要求；需要继续处理时联系教师'; next_action_kind = 'alternate_handling'
        timing = 'closed'
    elif history or (task.get('source_object_state') in ('missing', 'deleted') and not active_intent and not source_obligation):
        category = 'historical'; reasons.append('old_due_without_current_obligation' if history else 'source_no_longer_observed')
        next_action = '按需查阅历史；继续处理前先核对 Canvas'; next_action_kind = 'review_history'
        timing = 'past'
    elif scheduled and not personal_remaining:
        category = 'actionable'; reasons.append('future_unlock')
        next_action = '先查看要求；开放后核对提交入口'; next_action_kind = 'prepare_until_open'
        timing = 'scheduled'
    elif due is not None and due_usable and due < clock:
        category = 'overdue'; reasons.append('personal_target_elapsed' if personal else 'source_due_elapsed')
        if not personal:
            reasons.append('submission_window_open' if accepting else 'acceptance_unconfirmed')
        next_action = ('个人目标已过，调整计划或继续处理' if personal else
                       'Canvas 记录提交入口开放；查看要求后前往提交' if accepting else '查看提交记录与课程要求')
        next_action_kind = 'replan' if personal else 'review_submission_entry' if accepting else 'review_submission'
        timing = 'overdue'
    elif due is not None and due_usable and due - clock <= NEAR_SECONDS:
        category = 'near_deadline'; reasons.append('personal_target_near' if personal else 'source_due_near')
        timing = 'near'
    else:
        category = 'actionable'
        reasons.append('no_deadline' if timing == 'no_deadline' else 'future_due' if due is not None and due_usable else 'source_verification_needed')

    if current and needs_redo and category not in ('complete', 'historical'):
        reasons.append('resubmission_requested')
        if category not in ('closed', 'overdue') and timing != 'scheduled':
            next_action = '查看教师反馈并准备重新提交'; next_action_kind = 'resubmit'
    if personal_remaining and category not in ('complete', 'historical'):
        # The receipt has closed submission work. A remaining study goal is
        # never placed in the overdue-submission lane, even after its own date.
        if category == 'overdue': category = 'actionable'
        reasons.append('source_' + sub['state'])
        reasons.append('personal_plan_remaining')
        next_action = '继续个人学习目标，完成后标记个人完成'
        next_action_kind = 'continue_personal_plan'
    if sub.get('state') == 'external' and category not in ('complete', 'historical', 'closed'):
        reasons.append('external_tool_status_unknown')
        next_action = '打开作业中的外部工具核对完成与提交状态'; next_action_kind = 'check_external'
    if sub.get('state') == 'no_online' and category not in ('complete', 'historical', 'closed'):
        reasons.append('no_online_submission_required')
        next_action = '查看线下或阅读要求，并自行记录完成进度'; next_action_kind = 'check_offline_work'
    if not non_canvas and not current:
        reasons.append('source_not_current')
        if status != 'archived' and not submitted and (not personal or needs_redo):
            next_action = '先查看要求与资料；提交前在 Canvas 核对当前状态'; next_action_kind = 'verify_source'
            # A saved absence/redo/lock is a verification task, not evidence of
            # a current submission obligation. Keep its original dates below.
            if not personal and category != 'historical':
                category = 'actionable'
    if not non_canvas and sub.get('state') == 'unknown' and category not in ('complete', 'historical', 'closed'):
        reasons.append('submission_unknown')
        if not personal:
            next_action = '查看作业要求；提交状态需在 Canvas 核对'; next_action_kind = 'verify_submission'
    if not personal and not authoritative:
        reasons.append('date_applicability_unknown')
    if status == 'waiting': reasons.append('personal_waiting')
    if status == 'doing': reasons.append('personal_doing')

    reason_labels = {
        'personal_archived': '你已隐藏到历史记录', 'personal_done': '你已标记个人完成',
        'source_submitted': 'Canvas 记录已提交', 'source_graded': 'Canvas 记录已评分', 'source_excused': 'Canvas 记录已豁免',
        'source_locked': 'Canvas 返回当前学生不可提交', 'source_lock_elapsed': '已到 Canvas 记录的关闭时间',
        'old_due_without_current_obligation': '保存的截止或关闭时间已超过30天，未观察到需补交或重新提交的信号',
        'source_no_longer_observed': '当前来源已不再完整观察到此作业',
        'future_unlock': 'Canvas 记录的开放时间尚未到', 'personal_target_elapsed': '个人目标日期已过',
        'source_due_elapsed': 'Canvas 截止日期已过', 'acceptance_unconfirmed': '能否补交尚未确认',
        'submission_window_open': '当前学生的在线提交时段尚未结束',
        'personal_plan_remaining': '你的个人学习计划仍在进行',
        'submission_unknown': '尚无可确认的提交记录',
        'personal_target_near': '个人目标将在7天内到达', 'source_due_near': 'Canvas 截止日期在7天内',
        'no_deadline': '未设个人目标' if personal else 'Canvas 未设置截止日期', 'future_due': '截止尚有7天以上，可提前安排',
        'source_verification_needed': '当前行动条件需要核对', 'resubmission_requested': 'Canvas 记录要求重新提交',
        'external_tool_status_unknown': '外部工具完成状态须在工具内核对',
        'no_online_submission_required': '无需在线提交，不代表线下工作已经完成',
        'source_not_current': '提交状态尚未重新确认',
        'date_applicability_unknown': '日期对当前学生的适用性未核实',
        'personal_waiting': '你标记为等待中', 'personal_doing': '你标记为进行中',
    }
    rank = {'near_deadline': 0, 'overdue': 10, 'closed': 30, 'actionable': 40, 'complete': 80, 'historical': 100}[category]
    if category == 'actionable' and timing == 'scheduled': rank = 60
    if category == 'actionable' and not current and not personal: rank = 65
    elif not current and not personal and category not in ('complete', 'historical'): rank += 3
    if sub.get('state') == 'unknown' and not personal and category not in ('complete', 'historical'): rank += 8
    correction = state.get('action_priority', state.get('priority', task.get('action_priority_override', 'auto')))
    if correction in ('important', 'high'): rank -= 5
    elif correction in ('normal', 'low'): rank += 5
    snooze = _epoch(state.get('snooze_until', task.get('snooze_until')))
    hidden = correction == 'hidden' or bool(state.get('hide_from_home', task.get('hide_from_home', False))) or (snooze is not None and snooze > clock)
    visible = category not in ('historical', 'complete') and not hidden
    label = LABELS[category]
    if category == 'overdue' and personal: label = '公告核对已过目标' if notice else '个人目标已过'
    if category == 'actionable':
        label = ('尚未开放 · 可先准备' if timing == 'scheduled' else
                 ('未设个人目标' if personal else 'Canvas 无截止日期') if timing == 'no_deadline' else
                 '待安排 · 核对来源' if not current and not personal else '可提前安排')
    if not non_canvas and not current and status != 'archived':
        if not personal and not submitted and category != 'historical': label = '待核对提交状态'
        for reason in ('source_due_near', 'source_due_elapsed', 'source_lock_elapsed', 'future_unlock'):
            reason_labels[reason] = '按最近保存日期：' + reason_labels[reason]
        reason_labels['source_locked'] = '最近保存的 Canvas 记录显示当前学生不可提交'
    reason_text = '；'.join(reason_labels[r] for r in reasons)
    primary_reason = next((reason_labels[r] for r in reasons if r not in ('personal_doing', 'personal_waiting', 'source_not_current', 'date_applicability_unknown')), '按个人计划安排')
    if personal_remaining:
        primary_reason = ('Canvas 有评分记录；个人学习目标仍需完成' if sub.get('state') == 'graded' and not sub.get('received') else
                          'Canvas 已豁免；个人学习目标仍需完成' if sub.get('state') == 'excused' else
                          'Canvas 已有提交记录；个人学习目标仍需完成')
        label = ('个人目标已过' if personal_due is not None and personal_due<clock else
                 '个人目标临近' if category=='near_deadline' else '个人学习计划')
    button = ('恢复任务' if status == 'archived' else '查看完成记录' if category == 'complete' else
              '继续个人目标' if personal_remaining else '查看关闭后的安排' if category == 'closed' else
              '查看要求与提交记录' if next_action_kind in ('verify_source', 'verify_submission') else
              '继续任务' if status == 'doing' else '查看要求与文件')
    view = task_view(task, category, current, submitted, source_obligation)
    return dict(task_view=view, action_class=category, action_label=label, action_reason=reason_text,
                action_summary=primary_reason, next_action_label=button, personal_work_remaining=personal_remaining,
                action_reasons=reasons, next_action=next_action, next_action_kind=next_action_kind,
                home_rank=rank, home_visible=visible, action_timing=timing,
                action_basis=basis, action_scope='personal_plan' if personal else 'submission',
                action_freshness='current' if current else 'stale_or_unverified',
                action_observed_at=sub.get('observed_at'), action_priority_override=correction,
                action_policy={'near_days':7,'history_days':30},
                action_acceptance=('closed' if source_current else 'last_observed_closed') if closed else
                                  ('scheduled' if source_current else 'last_observed_scheduled') if scheduled else
                                  'open' if accepting else 'unknown')
