"""Rebuildable, evidence-only course rules from observed Canvas text."""
import datetime as dt
import re
from collections import defaultdict


_EXAM = re.compile(r'期末(?:考试|考核|考)|\b(?:final exam(?:ination)?|finals)\b|期中(?:考试|考)?|\bmidterm\b|考试|测验|\b(?:exam(?:ination)?|quiz)\b', re.I)
_MODE = re.compile(r'半开卷|开卷|闭卷|\b(?:semi[- ]open|open|closed)[- ]book\b', re.I)
_SHEET = re.compile(
    r'(?:\d+|[一二两三四五六七八九十])\s*[张页]\s*(?:[单双]面\s*)?A4(?:\s*纸)?(?:\s*[（(]?[单双]面[）)]?)?'
    r'|A4(?:\s*纸)?\s*(?:[单双]面\s*)?(?:\d+|[一二两三四五六七八九十])\s*[张页](?:\s*[单双]面)?'
    r'|\b(?:one|two|three|four|\d+)\s+(?:(?:single|double)[- ]sided\s+)?A4(?:\s+(?:cheat\s+)?(?:sheets?|pages?))?(?:\s+(?:single|double)[- ]sided)?', re.I)
_CALC = re.compile(r'计算器|\bcalculators?\b', re.I)
_POLICY = re.compile(r'可带|可用|可携带|可使用|准许|允许|仅限|禁止|禁用|不得|不准|不能|不可以|不可|必须|\b(?:allowed|permitted|prohibited|forbidden|may|can|cannot|only|required|no)\b', re.I)
_PERCENT = r'\s*(?:成绩|考试|考核|总评|exam(?:ination)?|grade|weight)?\s*(?:占(?:总成绩|总评|比)?|权重|worth|counts? for|is)?\s*[:：=（(]?\s*((?:100|[0-9]{1,2})(?:\.\d+)?)\s*[%％]'
_WEIGHTS = {'final_weight': re.compile(r'(?:期末|\bfinal)' + _PERCENT, re.I),
            'assignment_weight': re.compile(r'(?:作业|\b(?:assignments?|homework))' + _PERCENT, re.I)}
_DATE = re.compile(r'(?<!\d)(?:20\d\d[-/]\d{1,2}[-/]\d{1,2}|(?:20\d\d年)?\d{1,2}月\d{1,2}[日号]?)')
_TIME = re.compile(r'(?:(?:上午|下午|晚上)\s*)?(?<!\d)\d{1,2}[:：]\d\d(?:\s*(?:am|pm))?(?:\s*[-–—~至到]\s*\d{1,2}[:：]\d\d(?:\s*(?:am|pm))?)?', re.I)
_PLACE = re.compile(r'(?:地点|考场|场地|\b(?:venue|location)\b)\s*(?:为|是|在|[:：])?\s*([^:：\s].*)|\b(?:in|at)\s+((?:room|hall|LT)\s*[\w-]+)', re.I)
_UNCERTAIN = re.compile(r'[?？]|待定|另行通知|稍后通知|另行公布|是否|可能|暂未|尚未|\b(?:TBA|TBD|tentative|maybe|might)\b', re.I)
_NOT_EXAM = re.compile(r'复习课|模拟考|答疑|报名|截止|交作业|练习题|\b(?:deadline|review session|practice exam|mock exam|due|registration)\b', re.I)


def _exam_label(text, context=''):
    match = _EXAM.search(text)
    if not match:
        return context
    word = match[0].lower()
    if word.startswith(('期末', 'final')):
        return '期末'
    if word.startswith(('期中', 'midterm')):
        return '期中'
    return '测验' if word in ('测验', 'quiz') else context or '考试'


def _rules(row):
    title = row['title']
    text = row.get('text', '')
    exams = {_exam_label(m[0]) for m in _EXAM.finditer(text)}
    context = _exam_label(title, exams.pop() if len(exams) == 1 else '')
    calendar = row['kind'] in ('calendar', 'calendar_events')
    if calendar and _exam_label(title) and not (_NOT_EXAM.search(title) or _UNCERTAIN.search(title)):
        if row.get('start_at'):
            yield context, 'schedule', ' – '.join(filter(None, (row['start_at'], row.get('end_at'))))
        if row.get('location_name'):
            yield context, 'location', row['location_name']

    for sentence in re.split(r'[。；;\n]|(?<=\.)\s+', title + '\n' + text):
        if _UNCERTAIN.search(sentence):
            continue
        exam = _exam_label(sentence, context) or ('考试' if _MODE.search(sentence) else '')
        for part in re.split(r'[，,](?!\s*(?:[单双]面|正反面|双面打印))', sentence):
            clause = part.strip(' .')
            for field, pattern in _WEIGHTS.items():
                for match in pattern.finditer(clause):
                    yield '', field, match[1] + '%'
            if not clause or _NOT_EXAM.search(clause):
                continue
            exam = _exam_label(clause, exam)
            mode = _MODE.search(clause)
            if mode and len(_MODE.findall(clause)) == 1 and not re.search(r'不|非|禁止|取消|或|\b(?:not|or|no)\b', clause, re.I):
                yield exam or '考试', 'mode', mode[0]
            if not (exam or mode or re.search(r'小抄|cheat sheet', clause, re.I)):
                continue
            if _SHEET.search(clause):
                # Preserve limits, exceptions and negations including "最多" and "only".
                yield exam or '考试', 'a4', clause
            if _CALC.search(clause) and _POLICY.search(clause):
                yield exam or '考试', 'calculator', clause
            if not exam or re.search(r'更新|发布|通知日期|作业|提交|\b(?:updated|posted|assignment|submit)\b', clause, re.I):
                continue
            date, time = _DATE.search(clause), _TIME.search(clause)
            if date:
                yield exam, 'date', date[0]
            if time:
                yield exam, 'time', time[0].strip()
            place = _PLACE.search(clause)
            if place:
                yield exam, 'location', (place[1] or place[2]).strip()


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else None


def build_exam_authority(items):
    """Group by course, exam and field. Equal-time contradictions stay unordered."""
    groups = defaultdict(list)
    for row in items:
        if row['kind'] not in ('announcements', 'assignments', 'calendar', 'calendar_events'):
            continue
        scope = row.get('scope')
        seen = row.get('last_seen')
        observed = _instant(seen)
        if not scope or not row['title'].strip() or not observed or row.get('state') in ('deleted', 'hidden', 'unpublished', 'missing'):
            continue
        source_at = row.get('updated_at') or row.get('published_at')
        for exam, field, value in _rules(row):
            fact = {'value': value, 'source_title': row['title'], 'source_key': row['key'], 'observed_at': seen}
            if row.get('historical'):
                fact['historical'] = True
            elif _instant(source_at):
                fact['source_at'] = source_at
            groups[scope, exam, field].append(fact)

    cards = defaultdict(list)
    for (scope, exam, field), facts in sorted(groups.items()):
        # An old version cannot supply a field removed from the indexed object.
        live = {f['source_key'] for f in facts if not f.get('historical')}
        facts = [f for f in facts if f['source_key'] in live]
        if not facts:
            continue
        # Repeated syncs may observe several announcements at exactly the same instant.
        order = 'source_at' if all('source_at' in f for f in facts) else 'observed_at'
        facts.sort(key=lambda f: (_instant(f[order]), f['source_key'], f['value']))
        versions = []
        conflict = False
        for fact in facts:
            if versions and versions[-1]['value'] == fact['value']:
                versions[-1] = fact
                continue
            if versions and _instant(versions[-1][order]) == _instant(fact[order]):
                conflict = True
            versions.append(fact)
        cards[scope].append({'exam': exam, 'field': field, 'versions': versions, 'conflict': conflict})
    return dict(cards)
