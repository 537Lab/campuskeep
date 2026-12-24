"""Read-only A4 cheat sheet Markdown starter draft exporter for CampusKeep.

Assembles observed course rules, pending/important assignments, submission
guards, recent announcements, and local material ledger alerts into Markdown
compatible with `a4-cheatsheet-studio` (`:::route` / `:::trap` blocks).
"""
import html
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


def _fmt_inline_html(text):
    """Escape text for HTML and convert minimal Markdown (**bold**, `code`) safely."""
    escaped = html.escape(str(text or ''), quote=True)
    escaped = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escaped)
    escaped = re.sub(r'`([^`]+)`', r'<code>\1</code>', escaped)
    return escaped


def _render_md_list_html(raw_lines):
    """Render flat or 1-level indented Markdown bullet lines into safe nested HTML lists."""
    parts = []
    in_outer = False
    in_inner = False

    def close_inner():
        nonlocal in_inner
        if in_inner:
            parts.append('</ul></li>')
            in_inner = False

    def close_outer():
        nonlocal in_outer
        close_inner()
        if in_outer:
            parts.append('</ul>')
            in_outer = False

    for raw in raw_lines:
        stripped = raw.strip()
        if not stripped:
            continue
        is_bullet = bool(re.match(r'^[-*]\s+', stripped))
        indent = len(raw) - len(raw.lstrip(' '))
        if is_bullet:
            body = re.sub(r'^[-*]\s+', '', stripped, count=1)
            if indent >= 2 and in_outer:
                if not in_inner:
                    # Replace closing </li> of previous outer item to nest cleanly.
                    if parts and parts[-1].endswith('</li>'):
                        parts[-1] = parts[-1][:-5]
                    parts.append('<ul class="sub-list">')
                    in_inner = True
                parts.append(f'<li>{_fmt_inline_html(body)}</li>')
            else:
                close_inner()
                if not in_outer:
                    parts.append('<ul class="item-list">')
                    in_outer = True
                parts.append(f'<li>{_fmt_inline_html(body)}</li>')
        else:
            close_outer()
            parts.append(f'<p class="note-line">{_fmt_inline_html(stripped)}</p>')
    close_outer()
    return '\n'.join(parts)


def _render_markdown_body_to_html(markdown):
    """Convert cheatsheet Markdown (including :::route / :::trap fences) to safe HTML."""
    lines = markdown.splitlines()
    title = 'A4 复习纸'
    subtitle = ''
    sections = []
    current_section = None
    i = 0

    def ensure_section():
        nonlocal current_section
        if current_section is None:
            current_section = {'heading': '', 'blocks': []}
            sections.append(current_section)
        return current_section

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith('# ') and title == 'A4 复习纸' and not sections:
            title = stripped[2:].strip()
            i += 1
            continue
        if stripped.startswith('> ') and not sections and not subtitle:
            subtitle = stripped[2:].strip()
            i += 1
            continue
        if stripped.startswith('## '):
            current_section = {'heading': stripped[3:].strip(), 'blocks': []}
            sections.append(current_section)
            i += 1
            continue
        fence_match = re.match(r'^:::(route|trap)(?:\s+(.*))?$', stripped)
        if fence_match:
            kind = fence_match.group(1)
            card_title = (fence_match.group(2) or ('解题路线' if kind == 'route' else '易错警报')).strip()
            inner_lines = []
            i += 1
            while i < len(lines) and lines[i].strip() != ':::':
                inner_lines.append(lines[i])
                i += 1
            if i < len(lines) and lines[i].strip() == ':::':
                i += 1
            ensure_section()['blocks'].append(('card', kind, card_title, inner_lines))
            continue
        if re.match(r'^[-*]\s+', stripped):
            list_lines = []
            while i < len(lines):
                cand = lines[i]
                cand_s = cand.strip()
                if not cand_s:
                    break
                if cand_s.startswith(('## ', ':::')):
                    break
                list_lines.append(cand)
                i += 1
            ensure_section()['blocks'].append(('list', list_lines))
            continue
        ensure_section()['blocks'].append(('para', stripped.replace(':::', '：：：')))
        i += 1

    rendered_sections = []
    for sec in sections:
        block_html = []
        for blk in sec['blocks']:
            if blk[0] == 'card':
                _, kind, card_title, inner_lines = blk
                cls = 'callout callout-route' if kind == 'route' else 'callout callout-trap'
                badge = '路线' if kind == 'route' else '警报'
                block_html.append(
                    f'<div class="{cls}">'
                    f'<div class="callout-head"><span class="callout-badge">{badge}</span>'
                    f'<strong>{_fmt_inline_html(card_title)}</strong></div>'
                    f'<div class="callout-body">{_render_md_list_html(inner_lines)}</div>'
                    f'</div>'
                )
            elif blk[0] == 'list':
                block_html.append(_render_md_list_html(blk[1]))
            else:
                block_html.append(f'<p class="section-text">{_fmt_inline_html(blk[1])}</p>')
        heading_html = f'<h2>{_fmt_inline_html(sec["heading"])}</h2>' if sec['heading'] else ''
        rendered_sections.append(f'<section class="sheet-section">{heading_html}{"".join(block_html)}</section>')

    return title, subtitle, '\n'.join(rendered_sections)


def _humanize_html_text(text):
    text = re.sub(r'(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2})?Z?', r'\1 \2', text)
    text = re.sub(r'课程标识：`[^`]+`\s*·\s*', '', text)
    text = re.sub(r'\s*·\s*sha:[0-9a-fA-F]{6,}', '', text)
    text = re.sub(r'→\s*本地\s*sha:[0-9a-fA-F]{6,}', '→ 本地副本已修改', text)
    for en, zh in (('urgent', '紧急'), ('high', '高'), ('medium', '中'), ('normal', '常规'), ('low', '低')):
        text = text.replace(f'优先级：{en}', f'优先级：{zh}')
    return text


def export_course_cheatsheet_html(overview, ledger, course_scope, *, nonce=''):
    """Build a self-contained, XSS-safe, print-ready A4 HTML review sheet.

    Contains zero external links or fonts. Renders ``:::route`` and ``:::trap``
    blocks into crisp blue route cards and red warning cards suitable for both
    screen preview and black-and-white A4 printing. Returns ``None`` if the
    requested ``course_scope`` is absent from ``overview``.
    """
    markdown = export_course_cheatsheet_markdown(overview, ledger, course_scope)
    if markdown is None:
        return None
    title, subtitle, body_html = _render_markdown_body_to_html(_humanize_html_text(markdown))
    safe_nonce = re.sub(r'[^A-Za-z0-9+/=_-]', '', str(nonce or ''))
    script_html = (
        f'<script nonce="{safe_nonce}">'
        'document.addEventListener("DOMContentLoaded",function(){'
        'var b=document.getElementById("print-btn");'
        'if(b){b.addEventListener("click",function(){window.print();});}'
        '});</script>'
        if safe_nonce
        else ''
    )
    subtitle_html = f'<p class="sheet-subtitle">{_fmt_inline_html(subtitle)}</p>' if subtitle else ''
    return f'''<!doctype html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title, quote=True)}</title>
<style>
  @page {{ size: A4; margin: 10mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    background: #eef1f5;
    color: #111827;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
    font-size: 9.2pt;
    line-height: 1.42;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  .print-toolbar {{
    position: sticky;
    top: 0;
    z-index: 10;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 18px;
    background: #111827;
    color: #f9fafb;
    font-size: 13px;
  }}
  .toolbar-left {{ display: flex; flex-direction: column; gap: 2px; }}
  .toolbar-left small {{ color: #d1d5db; font-size: 11.5px; }}
  .print-btn {{
    border: 0;
    border-radius: 6px;
    background: #2563eb;
    color: #ffffff;
    font-size: 13px;
    font-weight: 600;
    padding: 7px 14px;
    cursor: pointer;
    white-space: nowrap;
  }}
  .print-btn:hover {{ background: #1d4ed8; }}
  .sheet {{
    width: 210mm;
    min-height: 297mm;
    margin: 14px auto 28px;
    padding: 10mm;
    background: #ffffff;
    box-shadow: 0 6px 24px rgba(15, 23, 42, 0.12);
    border-radius: 4px;
  }}
  .sheet-header {{
    border-bottom: 1.8pt solid #111827;
    padding-bottom: 4pt;
    margin-bottom: 8pt;
  }}
  .sheet-header h1 {{
    margin: 0;
    font-size: 14pt;
    line-height: 1.25;
    letter-spacing: -0.01em;
    color: #0f172a;
  }}
  .sheet-subtitle {{
    margin: 3pt 0 0;
    font-size: 7.8pt;
    color: #374151;
  }}
  .sheet-columns {{
    column-count: 2;
    column-gap: 6mm;
    column-rule: 0.4pt solid #cbd5e1;
  }}
  .sheet-section {{
    break-inside: avoid-column;
    page-break-inside: avoid;
    margin-bottom: 8pt;
  }}
  .sheet-section h2 {{
    margin: 0 0 4pt;
    padding: 1.5pt 4pt;
    font-size: 9.6pt;
    font-weight: 700;
    color: #0f172a;
    background: #f1f5f9;
    border-left: 2.5pt solid #0f172a;
  }}
  .item-list, .sub-list {{
    margin: 2pt 0;
    padding-left: 12pt;
  }}
  .item-list li, .sub-list li {{
    margin: 1.6pt 0;
    word-break: break-word;
  }}
  .sub-list {{
    list-style-type: circle;
    color: #334155;
    font-size: 8.5pt;
  }}
  .section-text, .note-line {{
    margin: 2pt 0;
    font-size: 8.5pt;
    color: #374151;
  }}
  code {{
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 8pt;
    padding: 0 2pt;
    background: #f3f4f6;
    border: 0.4pt solid #d1d5db;
    border-radius: 2pt;
  }}
  .callout {{
    break-inside: avoid;
    page-break-inside: avoid;
    margin: 4pt 0 6pt;
    padding: 4.5pt 6pt;
    border-radius: 3pt;
  }}
  .callout-route {{
    background: #eff6ff;
    border: 0.8pt solid #2563eb;
    border-left: 3pt solid #1d4ed8;
  }}
  .callout-trap {{
    background: #fef2f2;
    border: 0.9pt dashed #dc2626;
    border-left: 3.2pt solid #b91c1c;
  }}
  .callout-head {{
    display: flex;
    align-items: center;
    gap: 4pt;
    margin-bottom: 2.5pt;
    font-size: 8.9pt;
    color: #0f172a;
  }}
  .callout-badge {{
    display: inline-block;
    font-size: 7pt;
    font-weight: 700;
    padding: 0.5pt 3.5pt;
    border-radius: 2pt;
    color: #ffffff;
    background: #1d4ed8;
    letter-spacing: 0.04em;
  }}
  .callout-trap .callout-badge {{
    background: #b91c1c;
  }}
  .sheet-footer {{
    margin-top: 8pt;
    padding-top: 4pt;
    border-top: 0.5pt solid #94a3b8;
    font-size: 7.4pt;
    color: #4b5563;
    text-align: center;
  }}
  @media print {{
    body {{ background: #ffffff; }}
    .print-toolbar {{ display: none !important; }}
    .sheet {{
      width: auto;
      min-height: auto;
      margin: 0;
      padding: 0;
      box-shadow: none;
      border-radius: 0;
    }}
    .callout-route {{
      background: #f8fafc;
      border-color: #1e3a8a;
    }}
    .callout-trap {{
      background: #fff5f5;
      border-color: #7f1d1d;
    }}
  }}
</style>
{script_html}
</head>
<body>
  <div class="print-toolbar" role="region" aria-label="打印工具栏">
    <div class="toolbar-left">
      <strong>{html.escape(title, quote=True)}</strong>
      <small>已按 A4 双栏紧凑排版优化 · 黑白打印同样清晰（也可直接按 ⌘P / Ctrl+P）</small>
    </div>
    <button type="button" id="print-btn" class="print-btn">打印 / 存为 A4 PDF</button>
  </div>
  <main class="sheet">
    <header class="sheet-header">
      <h1>{html.escape(title, quote=True)}</h1>
      {subtitle_html}
    </header>
    <div class="sheet-columns">
      {body_html}
    </div>
    <footer class="sheet-footer">CampusKeep 本地生成 · 单文件零外链 · 请以课程原文与教师最新公告为准</footer>
  </main>
</body>
</html>'''
