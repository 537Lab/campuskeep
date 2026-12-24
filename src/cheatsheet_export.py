"""Read-only A4 cheat sheet Markdown starter draft exporter for CampusKeep.

Assembles observed course rules, pending/important assignments, submission
guards, recent announcements, and local material ledger alerts into Markdown
compatible with `a4-cheatsheet-studio` (`:::route` / `:::trap` blocks).
"""
import re


_FIELD_LABELS = {
    'mode': '考试形式',
    'a4': 'A4 速查纸',
    'calculator': '计算器',
    'schedule': '考试日程',
    'date': '日期',
    'time': '时间',
    'location': '地点',
    'final_weight': '期末占比',
    'assignment_weight': '作业占比',
}

_ROLE_LABELS = {
    'main': '主提交入口',
    'backup': '备用入口',
    'summary': '计分汇总项',
    'upload': '上传入口',
    'unknown': '用途未标明',
}

_MISSING_REASON_LABELS = {
    'path_missing': '下载路径已不存在',
    'not_downloaded': '尚未下载到本地',
}

_REPLACE_REASON_LABELS = {
    'same_name': '同名替换（ID 变化）',
    'same_id': '同 ID 新版',
}

_PRIORITY_RANK = {'urgent': 0, 'must': 0, 'high': 1, 'critical': 0, 'important': 1, 'medium': 2, 'normal': 3, 'low': 4}


def _inline(text, limit=0):
    cleaned = re.sub(r'\s+', ' ', str(text or '')).strip()
    if not cleaned:
        return ''
    # Prevent user text from accidentally closing or opening studio fences.
    cleaned = cleaned.replace(':::', '：：：')
    if limit and len(cleaned) > limit:
        return cleaned[:limit - 1].rstrip() + '…'
    return cleaned


def _course_matches(item, course_scope):
    if not isinstance(item, dict):
        return False
    if item.get('scope') == course_scope:
        return True
    key = str(item.get('key') or '')
    return key.startswith(course_scope + '/')


def _course_code(course, course_scope):
    return _inline(course.get('course_code') or course.get('code') or course.get('course') or course_scope)


def _course_title(course, code):
    raw = _inline(course.get('course_name') or course.get('name') or code)
    if raw.lower().startswith(code.lower()):
        stripped = re.sub(r'^[\s\-·:：]+', '', raw[len(code):]).strip()
        if stripped:
            return stripped
    return raw


def _stamp_of(item, *fields):
    for field in fields:
        value = item.get(field)
        if value:
            return str(value).strip()
    return ''


def _due_text(task):
    for field in ('source_due_at', 'recorded_source_due_at', 'source_due', 'due_at', 'personal_due'):
        value = task.get(field)
        if value:
            return _inline(value)
    return '未标明'


def _is_pending_or_important(task):
    status = str(task.get('status') or '').strip().lower()
    canvas_state = str((task.get('canvas_status') or {}).get('state') or '').strip().lower()
    priority = str(task.get('priority') or '').strip().lower()
    is_important = bool(
        task.get('pinned')
        or task.get('important')
        or priority in ('urgent', 'must', 'high', 'critical', 'important')
        or task.get('submission_guard')
    )
    if is_important:
        return True
    if status in ('done', 'archived', 'completed', 'dismissed'):
        return False
    if canvas_state in ('submitted', 'graded'):
        return False
    return True


def _announcement_snippet(item):
    brief = item.get('brief')
    if isinstance(brief, dict):
        text = brief.get('summary') or brief.get('text') or ''
    elif isinstance(brief, str):
        text = brief
    else:
        text = ''
    if not text:
        text = item.get('summary') or item.get('text') or ''
    return _inline(text, limit=160)


def _file_ref(item):
    if not isinstance(item, dict):
        return '未知文件'
    name = _inline(item.get('name') or '未命名')
    fid = _inline(item.get('id') or '?')
    ver = _inline(item.get('version') or '')[:8]
    hash8 = _inline(item.get('hash8') or '')
    parts = [f'{name}（ID {fid}']
    if ver:
        parts.append(f'v:{ver}')
    if hash8:
        parts.append(f'sha:{hash8}')
    return ' · '.join(parts) + '）'


def export_course_cheatsheet_markdown(overview, ledger, course_scope):
    """Build an exam-ready A4 cheat sheet starter draft for one course.

    Returns UTF-8 Markdown text, or None if ``course_scope`` is absent from
    ``overview.get('courses', [])``.
    """
    if not isinstance(overview, dict) or not isinstance(course_scope, str) or not course_scope:
        return None
    courses = overview.get('courses') or []
    course = next((c for c in courses if isinstance(c, dict) and c.get('scope') == course_scope), None)
    if course is None:
        return None

    code = _course_code(course, course_scope)
    title = _course_title(course, code)
    heading = f'{code} · {title}' if title and title.lower() != code.lower() else code
    lines = [
        f'# {heading} — A4 速查底稿',
        '',
        f'> 课程标识：`{course_scope}` · 来源：Canvas 本地同步记录（导出时未重新联网核实，请以课程原文为准）。',
        '',
    ]

    # 1. 官方考试与评分规则
    rules = [r for r in (course.get('exam_authority') or []) if isinstance(r, dict)]
    lines.extend(['## 官方考试与评分规则', ''])
    conflicts = []
    if rules:
        lines.append(':::route 考规与评分速查')
        for rule in rules:
            exam = _inline(rule.get('exam') or '考试')
            field = str(rule.get('field') or '')
            field_label = _FIELD_LABELS.get(field, _inline(field) or '规则')
            versions = [v for v in (rule.get('versions') or []) if isinstance(v, dict)]
            latest = versions[-1] if versions else {}
            latest_value = _inline(latest.get('value') or '未提供')
            source_title = _inline(latest.get('source_title') or '未注明来源')
            stamp = _inline(_stamp_of(latest, 'source_at', 'observed_at'))
            suffix = f'（《{source_title}》{(" · " + stamp) if stamp else ""}）'
            conflict_flag = ' [存在记录冲突]' if rule.get('conflict') else ''
            lines.append(f'- **{exam} · {field_label}**：{latest_value}{conflict_flag} {suffix}')
            if rule.get('conflict') or len(versions) > 1:
                detail_items = []
                for ver in versions:
                    v_val = _inline(ver.get('value') or '')
                    v_src = _inline(ver.get('source_title') or '')
                    v_at = _inline(_stamp_of(ver, 'source_at', 'observed_at'))
                    detail_items.append(f'{v_val}（《{v_src}》{(" " + v_at) if v_at else ""}）')
                if rule.get('conflict'):
                    conflicts.append(f'- **{exam} · {field_label}** 记录冲突：' + ' ／ '.join(detail_items))
                else:
                    lines.append('  - 历史演变：' + ' → '.join(detail_items))
        lines.append(':::')
        lines.append('')
        if conflicts:
            lines.extend([':::trap 考规冲突预警（务必核对原文）', *conflicts, ':::', ''])
    else:
        lines.extend(['暂未从本地 Canvas 记录中提取到明确的考试或评分规则，请核对课程大纲与公告。', ''])

    # 2. 课件变动与本地差异提醒（仅在 ledger 存在本课异常时输出）
    course_ledger = ((ledger or {}).get('courses') or {}).get(course_scope) if isinstance(ledger, dict) else None
    course_ledger = course_ledger if isinstance(course_ledger, dict) else {}
    replaced = [x for x in (course_ledger.get('silently_replaced') or []) if isinstance(x, dict)]
    drifts = [x for x in (course_ledger.get('local_hash_drift') or []) if isinstance(x, dict)]
    missing = [x for x in (course_ledger.get('missing_local_copy') or []) if isinstance(x, dict)]
    if replaced or drifts or missing:
        lines.extend(['## 课件变动与本地差异提醒', '', ':::trap 课件版本核对告警'])
        note = _inline((ledger or {}).get('note') or '')
        if note:
            lines.append(note)
        if replaced:
            lines.append(f'- **疑似静默替换（{len(replaced)} 项）**：')
            for change in replaced:
                reason = _REPLACE_REASON_LABELS.get(change.get('reason'), _inline(change.get('reason') or '版本变动'))
                lines.append(f'  - [{reason}] 旧：{_file_ref(change.get("old"))} → 新：{_file_ref(change.get("new"))}')
        if drifts:
            lines.append(f'- **本地批注/文件差异（{len(drifts)} 项）**：')
            for item in drifts:
                actual = _inline(item.get('actual_hash8') or '未知')
                lines.append(f'  - {_file_ref(item)} → 本地 sha:{actual}（请先保留个人批注再核对原件）')
        if missing:
            lines.append(f'- **缺失本地副本（{len(missing)} 项）**：')
            for item in missing:
                reason = _MISSING_REASON_LABELS.get(item.get('reason'), _inline(item.get('reason') or '本地缺失'))
                lines.append(f'  - {_file_ref(item)} · {reason}')
        lines.extend([':::', ''])

    # 3. 待交/重点作业与提交守卫
    course_tasks = [t for t in (overview.get('tasks') or []) if _course_matches(t, course_scope) and _is_pending_or_important(t)]
    course_tasks.sort(key=lambda t: (
        _PRIORITY_RANK.get(str(t.get('priority') or '').lower(), 5),
        _due_text(t) == '未标明',
        _due_text(t),
        _inline(t.get('title') or ''),
    ))
    lines.extend(['## 待交与重点作业 / 提交守卫', ''])
    guard_traps = []
    if course_tasks:
        for task in course_tasks:
            t_title = _inline(task.get('title') or '未命名作业')
            due = _due_text(task)
            c_label = _inline((task.get('canvas_status') or {}).get('label') or task.get('status') or '')
            prio = _inline(task.get('priority') or '')
            meta = [f'截止：{due}']
            if c_label:
                meta.append(f'状态：{c_label}')
            if prio:
                meta.append(f'优先级：{prio}')
            lines.append(f'- **{t_title}**（{" · ".join(meta)}）')
            guards = [g for g in (task.get('submission_guard') or []) if isinstance(g, dict)]
            for entry in guards:
                role_key = str(entry.get('role') or 'unknown')
                role_label = _ROLE_LABELS.get(role_key, _inline(role_key))
                current_mark = '当前 · ' if entry.get('key') == task.get('key') else ''
                e_title = _inline(entry.get('title') or '')
                exts = [f'.{str(ext).lstrip(".")}' for ext in (entry.get('allowed_extensions') or []) if str(ext).strip('. ')]
                ext_part = f'；允许格式：{"、".join(exts)}' if exts else ''
                lines.append(f'  - 提交入口（{current_mark}{role_label}）：{e_title}{ext_part}')
                for naming_line in (entry.get('naming') or []):
                    cleaned_rule = _inline(naming_line, limit=180)
                    if cleaned_rule:
                        lines.append(f'    - 命名要求：{cleaned_rule}')
                        guard_traps.append(f'- **{t_title}** 命名要求：{cleaned_rule}')
                if role_key in ('backup', 'summary'):
                    guard_traps.append(f'- **{t_title}** 存在「{role_label}」（{e_title}），提交前确认主入口。')
        lines.append('')
        if guard_traps:
            deduped_traps = list(dict.fromkeys(guard_traps))
            lines.extend([':::trap 提交防踩坑检查', *deduped_traps, ':::', ''])
    else:
        lines.extend(['当前暂无待交或重点作业记录。', ''])

    # 4. 近期课程公告要点（最多 8 条）
    course_news = [a for a in (overview.get('announcements') or []) if _course_matches(a, course_scope)]
    course_news.sort(
        key=lambda a: _stamp_of(a, 'published_at', 'updated_at', 'posted_at', 'last_seen'),
        reverse=True,
    )
    lines.extend(['## 近期课程公告要点', ''])
    if course_news:
        for ann in course_news[:8]:
            a_title = _inline(ann.get('title') or '未命名公告')
            stamp = _inline(_stamp_of(ann, 'published_at', 'updated_at', 'posted_at', 'last_seen'))
            snippet = _announcement_snippet(ann)
            head = f'- **{a_title}**' + (f'（{stamp}）' if stamp else '')
            lines.append(f'{head}：{snippet}' if snippet else head)
        lines.append('')
    else:
        lines.extend(['暂未同步到本课程的公告记录。', ''])

    # 5. 可直接导入 a4-cheatsheet-studio 的留白结构
    lines.extend([
        '## 核心题型路由与易错坑（待补充）',
        '',
        ':::route 高频题型 → 解法模板',
        '- 识别信号：在此填写题目关键词、条件与第一步公式',
        '- 适用前提：写明公式成立条件、符号含义与边界情形',
        ':::',
        '',
        ':::trap 考前高频易错点',
        '- 单位/符号/边界：在此补充最容易失分的反例与核查项',
        ':::',
        '',
    ])
    return '\n'.join(lines)
