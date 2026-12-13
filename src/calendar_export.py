"""标准 RFC 5545 `.ics` 学术日历导出模块（纯标准库，跨平台零依赖）。

严格分离来源事实（Canvas 正式截止）与个人学习计划（个人目标日期）：
- Canvas 来源事件带 `[Canvas DDL]` 前缀及来源说明；
- 个人计划事件带 `[个人计划]` 前缀；
- 严禁写入任何凭据、Token 或私有本地配置路径。
"""
import datetime as dt
import hashlib
import math
from urllib.parse import parse_qsl, urlsplit


VALID_MODES = ('both', 'official', 'personal')


def _epoch(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            timestamp = float(value)
        else:
            text = str(value).strip()
            parsed = dt.datetime.fromisoformat(text.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            timestamp = parsed.timestamp()
        if not math.isfinite(timestamp) or timestamp <= 0:
            return None
        dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc)
        return timestamp
    except (TypeError, ValueError, AttributeError, OverflowError, OSError):
        return None


def _escape_ics(text):
    raw = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
    raw = raw.replace('\\', '\\\\').replace('\n', '\\n')
    raw = raw.replace(';', '\\;').replace(',', '\\,')
    return raw


def _format_utc(timestamp_sec):
    moment = dt.datetime.fromtimestamp(timestamp_sec, tz=dt.timezone.utc)
    return moment.strftime('%Y%m%dT%H%M%SZ')


def _safe_ics_url(url):
    text = str(url or '').strip()
    if not text.startswith(('http://', 'https://')):
        return ''
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return ''
    if '.example.invalid' in text or 'canvas.example.edu' in text:
        return ''
    try:
        parsed = urlsplit(text)
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return ''
        parsed.port  # Validate a user-supplied port before exporting the URI.
    except ValueError:
        return ''
    for component in (parsed.query, parsed.fragment):
        for key, _ in parse_qsl(component, keep_blank_values=True):
            key = key.lower().replace('_', '').replace('-', '')
            if key in ('auth', 'code', 'key', 'sig', 'verifier') or any(
                marker in key for marker in (
                    'token', 'secret', 'password', 'apikey', 'authorization',
                    'cookie', 'signature', 'credential',
                )
            ):
                return ''
    return text


def _ics_bytes(lines):
    """Fold content lines at 75 octets without splitting UTF-8 characters."""
    folded = []
    for line in lines:
        chunk = bytearray()
        for char in line:
            encoded = char.encode('utf-8')
            if len(chunk) + len(encoded) > 75:
                folded.append(bytes(chunk))
                chunk = bytearray(b' ')
            chunk.extend(encoded)
        folded.append(bytes(chunk))
    return b'\r\n'.join(folded) + b'\r\n'


def _source_due(task):
    # An explicit null is the current source fact, not permission to revive history.
    for field in ('source_due_at', 'source_due', 'recorded_source_due_at'):
        if field in task:
            return task[field]
    return None


def _personal_due(task):
    if task.get('personal_due') is not None or task.get('personal_due_override'):
        return task.get('personal_due')
    return task.get('due_epoch') if task.get('kind') == 'manual' else None


def _build_event(uid_seed, summary, due_epoch, description, url='', duration_minutes=30):
    uid_hash = hashlib.sha256(uid_seed.encode('utf-8')).hexdigest()[:24]
    start_ts = max(0.0, float(due_epoch) - duration_minutes * 60.0)
    now_stamp = _format_utc(dt.datetime.now(dt.timezone.utc).timestamp())
    lines = [
        'BEGIN:VEVENT',
        f'UID:{uid_hash}@campuskeep.local',
        f'DTSTAMP:{now_stamp}',
        f'DTSTART:{_format_utc(start_ts)}',
        f'DTEND:{_format_utc(float(due_epoch))}',
        f'SUMMARY:{_escape_ics(summary)}',
        f'DESCRIPTION:{_escape_ics(description)}',
    ]
    cleaned_url = _safe_ics_url(url)
    if cleaned_url:
        lines.append(f'URL:{cleaned_url}')
    lines.append('END:VEVENT')
    return lines


def export_ics_bytes(overview_payload, mode='both'):
    """从 Workbench overview 快照构建标准 iCalendar (.ics) 字节流。"""
    if mode not in VALID_MODES:
        raise ValueError('invalid_calendar_mode')
    tasks = overview_payload.get('tasks') or []
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//CampusKeep//Academic Calendar Export 6.2//ZH',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
        'X-WR-CALNAME:CampusKeep Academic Schedule',
    ]

    for task in tasks:
        key = str(task.get('key') or '')
        title = str(task.get('title') or '未命名事项')
        course = str(task.get('course') or '个人')
        safe_url = _safe_ics_url(task.get('source'))

        if mode in ('both', 'official') and task.get('kind') != 'manual':
            official_ts = _epoch(_source_due(task))
            if official_ts is not None:
                verified_note = 'Canvas 已核实截止' if task.get('deadline_authoritative') else 'Canvas 记录截止参考'
                cs = (task.get('task_view') or {}).get('canvas_label') or '请核对 Canvas'
                desc = f'{course} · {verified_note} ({cs})'
                lines.extend(_build_event(
                    uid_seed=f'official:{key}',
                    summary=f'[Canvas DDL] {course} · {title}',
                    due_epoch=official_ts,
                    description=desc,
                    url=safe_url,
                ))

        if mode in ('both', 'personal'):
            personal_ts = _epoch(_personal_due(task))
            if personal_ts is not None and task.get('status') != 'archived':
                note = str(task.get('note') or '').strip()
                desc = f'{course} · 我的学习计划目标' + (f'\n备注: {note}' if note else '')
                lines.extend(_build_event(
                    uid_seed=f'personal:{key}',
                    summary=f'[个人计划] {course} · {title}',
                    due_epoch=personal_ts,
                    description=desc,
                    url=safe_url,
                ))

    lines.append('END:VCALENDAR')
    return _ics_bytes(lines)
