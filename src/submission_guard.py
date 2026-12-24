"""Read-only checks against the Canvas assignment entry selected by the student."""
import re
from collections import defaultdict


_ROLES = {
    'summary': re.compile(r'自动(?:计分|评分)汇总项?|成绩汇总项?|\b(?:auto[- ]?(?:graded?|scoring)\s+(?:(?:grade|score|marks?)\s+)?|(?:grade|score|marks?)\s+)(?:summary|aggregate)\b|\b(?:grade|score)\s+only\b', re.I),
    'backup': re.compile(r'备[用份](?:提交)?(?:入口|通道)?|\bback[- ]?up(?: submission)?(?: portal| link)?\b', re.I),
    'main': re.compile(r'主提交(?:入口|通道)?|主入口|\b(?:main|primary)(?: submission)?(?: portal| link)?\b', re.I),
}
_NAMING = re.compile(r'命名|文件名|\b(?:file\s*names?|naming|name (?:your|the) file|must be named)\b', re.I)
_QUESTION = re.compile(r'problem[ _-]*set|questions?|prompt|assignment[ _-]*spec|题目原件|题目文件', re.I)
_ANSWER = re.compile(r'solution|answer|submission|解答|答案', re.I)


def _extensions(task):
    values = task.get('allowed_extensions') or (task.get('assessment') or {}).get('allowed_extensions') or []
    return list(dict.fromkeys(v.strip().lower().lstrip('.') for v in values if isinstance(v, str) and v.strip('. ')))


def build_submission_guards(assignments):
    """Group only equal course and assignment stems after removing explicit entry labels."""
    groups = defaultdict(list)
    for item in assignments:
        title = item['title']
        text = item.get('text', '')
        role = next((name for name, pattern in _ROLES.items() if pattern.search(title)), None)
        stem = _ROLES[role].sub('', title) if role else title
        stem = re.sub(r'(?:提交入口|\bsubmission(?: portal| link)?)$', '', stem.strip(' -:：()（）[]'), flags=re.I)
        stem = re.sub(r'[\s:：()（）\[\]_-]+', '', stem.casefold())
        types = (item.get('assessment') or {}).get('submission_types') or []
        extensions = _extensions(item)
        if not role:
            if re.search(r'^(?:此项仅供(?:自动)?计分|仅作成绩汇总|for grading only|gradebook only)', text, re.I):
                role = 'summary'
            elif re.search(r'^(?:备用提交入口|backup submission)', text, re.I):
                role = 'backup'
            elif 'online_upload' in types or (extensions and not types):
                role = 'upload'
            else:
                role = 'unknown'
        entry = {'key': item['key'], 'title': title, 'role': role,
                 'observed_at': item.get('last_seen'), 'unlock_at': item.get('unlock_at'),
                 'due_at': item.get('due_at'), 'allowed_extensions': extensions,
                 'naming': [line.strip() for line in re.split(r'[。；;\n]|(?<=\.)\s+', text) if _NAMING.search(line)]}
        scope = item.get('scope') or item['key'].split('/')[0]
        groups[scope, stem or item['key']].append(entry)

    guards = {}
    for entries in groups.values():
        roles = [e['role'] for e in entries]
        if roles.count('upload') == 1 and 'main' not in roles and 'unknown' not in roles:
            entries[roles.index('upload')]['role'] = 'main'
        for entry in entries:
            guards[entry['key']] = entries
    return guards


def check_submission_candidate(task, filename, size_bytes):
    """Check metadata only. A clean result says nothing about content or submission."""
    warnings = []
    if size_bytes == 0:
        warnings.append('文件为 0 字节，请先保存并检查内容。')
    allowed = _extensions(task)
    name = filename.casefold()
    if allowed and not any(name.endswith('.' + ext) for ext in allowed):
        warnings.append('文件扩展名不符，此入口仅允许 ' + '、'.join('.' + ext for ext in allowed) + '。')
    if _QUESTION.search(name) and not _ANSWER.search(name):
        warnings.append('疑似误选题目原件，请改选你的解答文件。')
    return {'ok': not warnings, 'warnings': warnings}
