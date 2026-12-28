"""Rebuildable, evidence-only course rules from observed Canvas text."""
import datetime as dt
import re
from collections import defaultdict


_EXAM = re.compile(r'期末(?:(?:半开卷|开卷|闭卷)?(?:考试|考核|考))?|期末|\b(?:final exam(?:ination)?|finals)\b|期中(?:(?:半开卷|开卷|闭卷)?(?:考试|考核|考))?|\bmidterm\b|考试|测验|\b(?:exam(?:ination)?|quiz)\b', re.I)
_NUMBER = re.compile(r'\s*(?:exam\s*)?#?\s*([1-9])(?!\d|[:：.]\d|\s*(?:[张页月年%％/-]|小时|分钟|次|hours?\b|hrs?\b|h\b|min|single|double|handwritten|sheets?\b|A4))', re.I)
_MODE = re.compile(r'半开卷|开卷|闭卷|\b(?:semi[- ]open|open|closed)[- ]book\b', re.I)
_SHEET = re.compile(
    r'(?:\d+|[一二两三四五六七八九十])\s*[张页]\s*(?:(?:[单双]面|手写|打印)\s*)*A4(?:\s*纸)?(?:\s*[（(]?[单双]面[）)]?)?'
    r'|A4(?:\s*纸)?\s*(?:[单双]面\s*)?(?:\d+|[一二两三四五六七八九十])\s*[张页](?:\s*[单双]面)?'
    r'|\b(?:one|two|three|four|\d+)\s+(?:(?:(?:single|double)[- ]sided|handwritten)\s+)*A4(?:\s+(?:cheat\s+)?(?:sheets?|pages?))?(?:\s+(?:single|double)[- ]sided)?', re.I)
_CALC = re.compile(r'计算器|\bcalculators?\b', re.I)
_POLICY = re.compile(r'可带|可用|可携带|可使用|准许|允许|仅限|禁止|禁用|不得|不准|不能|不可以|不可|必须|\b(?:allowed|permitted|prohibited|forbidden|may|can|cannot|only|required|no)\b', re.I)
_PERCENT = r'\s*(?:成绩|考试|考核|总评|exam(?:ination)?|grade|weight)?\s*(?:占(?:总成绩|总评|比)?|权重|worth|counts? for|is)?\s*[:：=（(|]?\s*((?:100|[0-9]{1,2})(?:\.\d+)?)\s*[%％]'
_WEIGHTS = {'final_weight': re.compile(r'(?:期末|\bfinal)' + _PERCENT, re.I),
            'assignment_weight': re.compile(r'(?:作业|\b(?:assignments?|homework))' + _PERCENT, re.I)}
_MONTHS = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
_MONTH_NAME = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
_DATE = re.compile(r'(?<!\d)(?:20\d\d[-/]\d{1,2}[-/]\d{1,2}|(?:20\d\d\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日号]?)'
                   r'|\b' + _MONTH_NAME + r'\s+\d{1,2}(?:st|nd|rd|th)?\b(?:,?\s*20\d\d\b)?')
_DATE_VALUE = re.compile(r'(?:(20\d\d)\s*[-/年]\s*)?(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?')
_DATE_ENGLISH = re.compile(r'([A-Za-z]{3})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(20\d\d))?')
_TIME = re.compile(r'(?:(?:上午|下午|晚上)\s*)?(?<!\d)\d{1,2}[:：]\d\d(?:\s*(?:am|pm))?(?:\s*[-–—~至到]\s*\d{1,2}[:：]\d\d(?:\s*(?:am|pm))?)?', re.I)
_CLOCK = re.compile(r'(?:(上午|下午|晚上)\s*)?(\d{1,2})[:：](\d\d)(?:\s*(am|pm))?', re.I)
_PLACE = re.compile(r'(?:地点|考场|场地|\b(?:venue|location)\b)\s*(?:为|是|在|[:：])?\s*([^:：\s].*)|\b(?:in|at)\s+((?:room|hall|LT)\s*[\w-]+)', re.I)
_UNCERTAIN = re.compile(r'[?？]|待定|另行通知|稍后通知|另行公布|是否|可能|暂未|尚未|\b(?:TBA|TBD|tentative|maybe|might)\b', re.I)
_NOT_EXAM = re.compile(r'复习课|模拟考|答疑|报名|截止|交作业|练习题|\b(?:deadline|review session|practice exam|mock exam|due|registration)\b', re.I)
# Only explicit revision wording lets a notice outrank a syllabus whose edit time is unknown.
_REVISES = re.compile(r'更新|更正|修订|修改为|改为|调整为|不再|以本(?:公告|通知)为准|\b(?:updated?|revised|correction|changed to|instead of|supersedes?)\b', re.I)
_SOURCES = ('announcements', 'assignments', 'calendar', 'calendar_events', 'syllabus')


def _exam_label(text, context=''):
    match = _EXAM.search(text)
    if not match:
        return context
    word = match[0].lower()
    if word.startswith(('期末', 'final')):
        return '期末'
    # Midterm 1 and Midterm 2 are separate exams, not two versions of one date.
    number = _NUMBER.match(text, match.end())
    suffix = ' ' + number[1] if number else ''
    kind = '期中' if word.startswith(('期中', 'midterm')) else '测验' if word in ('测验', 'quiz') else ''
    if not kind:
        if suffix:
            return '考试' + suffix
        return context or '考试'
    return kind + suffix if suffix or not context.startswith(kind) else context


def _rules(row):
    """Yield (exam, field, value, quoted sentence)."""
    title = row['title']
    text = row.get('text', '')
    exams = {_exam_label(text[m.start():m.end() + 12]) for m in _EXAM.finditer(text)}
    context = _exam_label(title, exams.pop() if len(exams) == 1 else '')
    is_syllabus = row['kind'] == 'syllabus'
    calendar = row['kind'] in ('calendar', 'calendar_events')
    if calendar and _exam_label(title) and not (_NOT_EXAM.search(title) or _UNCERTAIN.search(title)):
        if row.get('start_at'):
            yield context, 'schedule', ' – '.join(filter(None, (row['start_at'], row.get('end_at')))), title
        if row.get('location_name'):
            yield context, 'location', row['location_name'], title

    for sentence in re.split(r'[。；;\n]|(?<=\.)\s+', title + '\n' + text):
        if _UNCERTAIN.search(sentence):
            continue
        quote = sentence.strip(' |')[:240]
        has_exam_word = bool(_EXAM.search(sentence))
        exam = _exam_label(sentence, context) or ('考试' if _MODE.search(sentence) else '')
        for part in re.split(r'[，,](?!\s*(?:[单双]面|正反面|双面打印|20\d\d\b))', sentence):
            clause = part.strip(' .|')
            for field, pattern in _WEIGHTS.items():
                for match in pattern.finditer(clause):
                    yield '', field, match[1] + '%', quote
            if not clause or _NOT_EXAM.search(clause):
                continue
            exam = _exam_label(clause, exam)
            mode = _MODE.search(clause)
            if mode and len(_MODE.findall(clause)) == 1 and not re.search(r'不|非|禁止|取消|或|\b(?:not|or|no)\b', clause, re.I):
                yield exam or '考试', 'mode', mode[0], quote
            if not (exam or mode or re.search(r'小抄|cheat sheet', clause, re.I)):
                continue
            if _SHEET.search(clause):
                # Preserve limits, exceptions and negations including "最多" and "only".
                yield exam or '考试', 'a4', clause, quote
            if _CALC.search(clause) and _POLICY.search(clause):
                yield exam or '考试', 'calculator', clause, quote
            if not exam or re.search(r'更新|发布|通知日期|作业|提交|\b(?:updated|posted|assignment|submit)\b', clause, re.I):
                continue
            if is_syllabus and not has_exam_word:
                continue
            date, time = _DATE.search(clause), _TIME.search(clause)
            if date:
                yield exam, 'date', date[0].strip(), quote
            if time:
                yield exam, 'time', time[0].strip(), quote
            place = _PLACE.search(clause)
            if place:
                yield exam, 'location', (place[1] or place[2]).strip(), quote


def _instant(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else None


def exam_date(value, reference):
    """Resolve a written exam date; a missing year comes from when it was written.

    "1月8日" read in December is next January, while "12月20日" in a notice read
    in January is last month. A semester never reaches 150 days back.
    """
    text = str(value or '').strip()
    match, english = _DATE_VALUE.fullmatch(text), _DATE_ENGLISH.fullmatch(text)
    if match:
        year, month, day = match.groups()
    elif english and english[1].lower() in _MONTHS:
        year, month, day = english[3], _MONTHS.index(english[1].lower()) + 1, english[2]
    else:
        return None
    today = reference.date()
    for candidate in ([int(year)] if year else [today.year - 1, today.year, today.year + 1]):
        try:
            found = dt.date(candidate, int(month), int(day))
        except ValueError:
            continue
        if year or found >= today - dt.timedelta(days=150):
            return found
    return None


def exam_clock(value):
    """Return ((hour, minute) start, end-or-None); None when no time is written."""
    found = []
    for period, hour, minute, suffix in _CLOCK.findall(str(value or ''))[:2]:
        hour, minute, suffix = int(hour), int(minute), suffix.lower()
        if hour > 23 or minute > 59:
            return None
        if (suffix == 'pm' or period in ('下午', '晚上')) and hour < 12:
            hour += 12
        elif (suffix == 'am' or period == '上午') and hour == 12:
            hour = 0
        found.append([(hour, minute), bool(period or suffix)])
    if not found:
        return None
    if len(found) == 2:
        (start, start_marked), (end, end_marked) = found
        # "下午2:00-4:00" and "2:00-4:00 pm" mark only one side of the range.
        if start_marked and not end_marked and end < start and end[0] < 12:
            end = (end[0] + 12, end[1])
        if end_marked and not start_marked and start[0] < 12 and (start[0] + 12, start[1]) <= end:
            start = (start[0] + 12, start[1])
        return start, end
    return found[0][0], None


def _reference(fact, tz):
    stamp = fact.get('source_at') or (fact.get('first_seen') if fact.get('kind') == 'syllabus' else None) or fact['observed_at']
    return _instant(stamp).astimezone(tz)


def _sheets(text):
    """Comparable (counts, sides, handwritten, banned) of an A4 allowance."""
    numerals = {'一': '1', '二': '2', '两': '2', '三': '3', '四': '4', 'one': '1', 'two': '2', 'three': '3', 'four': '4'}
    counts = {numerals.get(n, n) for pair in re.findall(r'(\d+|[一二两三四五六七八九十])[张页]|(one|two|three|four|\d+)(?=(?:single|double|handwritten|a4))', text)
              for n in pair if n}
    sides = {'1' if s in ('单面', 'single') else '2' for s in re.findall(r'[单双]面|single|double', text)}
    return counts, sides, bool(re.search('手写|handwritten', text)), bool(re.search(r'不|禁|\bno|not(?!e)', text))


def _same(field, a, b, tz):
    """Whether two wordings state the same rule, so spelling never looks like a conflict."""
    left, right = (re.sub(r'\s+', '', f['value']).casefold() for f in (a, b))
    if left == right:
        return True
    if field == 'mode':
        kinds = [('semi' if re.search('半|semi', v) else 'closed' if re.search('闭|closed', v) else 'open') for v in (left, right)]
        return kinds[0] == kinds[1]
    if field in ('final_weight', 'assignment_weight'):
        return float(left.rstrip('%')) == float(right.rstrip('%'))
    if field == 'a4':
        return bool(_sheets(left)[0]) and _sheets(left) == _sheets(right)
    if field == 'date':
        dates = [exam_date(f['value'], _reference(f, tz)) for f in (a, b)]
        return dates[0] is not None and dates[0] == dates[1]
    if field == 'time':
        clocks = [exam_clock(f['value']) for f in (a, b)]
        return bool(all(clocks) and clocks[0][0] == clocks[1][0]
                    and (None in (clocks[0][1], clocks[1][1]) or clocks[0][1] == clocks[1][1]))
    return False


def _revisions(fact, facts):
    """Earlier observed wordings of the same document that stated another value."""
    return [f for f in facts if f['source_key'] == fact['source_key'] and f.get('historical') and f['value'] != fact['value']]


def _known_since(fact, facts):
    """First observation of this value, ignoring edits elsewhere in the document."""
    since = _instant(fact.get('first_seen'))
    for old in sorted((f for f in facts if f['source_key'] == fact['source_key'] and f.get('historical')),
                      key=lambda f: _instant(f['observed_at']), reverse=True):
        if old['value'] != fact['value']:
            break
        since = _instant(old['observed_at'])
    return since


def _precedes(a, b, facts):
    """True only when evidence shows ``a`` was written before ``b``."""
    if a['source_key'] == b['source_key']:
        if bool(a.get('historical')) != bool(b.get('historical')):
            return bool(a.get('historical'))
        return _instant(a['observed_at']) < _instant(b['observed_at'])
    revised = _revisions(a, facts)
    # Canvas never says when a syllabus was edited, only when we first saw it.
    if b['kind'] == 'syllabus':
        # Our copy still showed other wording after the notice, so this edit came later.
        return bool(a.get('source_at') and not revised and any(
            _instant(f['observed_at']) > _instant(a['source_at']) for f in _revisions(b, facts)))
    if a['kind'] == 'syllabus':
        if not b.get('source_at'):
            return False
        since = _known_since(a, facts)
        if since and since <= _instant(b['source_at']):
            return True
        return bool(not revised and _REVISES.search(b['source_title'] + '\n' + b['quote']))
    if a.get('source_at') and b.get('source_at'):
        # An edited post no longer states its rule as of its original date.
        return not revised and _instant(a['source_at']) < _instant(b['source_at'])
    if a.get('source_at') or b.get('source_at'):
        return False
    return _instant(a['observed_at']) < _instant(b['observed_at'])


def _shown_at(fact):
    return _instant(fact.get('source_at') or fact.get('first_seen') or fact['observed_at'])


def build_exam_authority(items, tz=dt.timezone.utc):
    """Group by course, exam and field; report an update only when the order is proven.

    ``status`` is ``single``, ``updated`` (the last version replaced the others) or
    ``conflict`` (sources disagree and nothing shows which came later).
    """
    groups = defaultdict(list)
    for row in items:
        if row['kind'] not in _SOURCES:
            continue
        scope = row.get('scope')
        seen = row.get('last_seen')
        if not scope or not row['title'].strip() or not _instant(seen) or row.get('state') in ('deleted', 'hidden', 'unpublished', 'missing'):
            continue
        source_at = row.get('updated_at') or row.get('published_at')
        for exam, field, value, quote in _rules(row):
            fact = {'value': value, 'source_title': row['title'], 'source_key': row['key'], 'observed_at': seen,
                    'kind': row['kind'], 'quote': quote}
            if row.get('historical'):
                fact['historical'] = True
            elif _instant(source_at) and row['kind'] != 'syllabus':
                fact['source_at'] = source_at
            if _instant(row.get('first_seen')) and not row.get('historical'):
                fact['first_seen'] = row['first_seen']
            if str(row.get('source') or '').startswith('https://'):
                fact['source_url'] = row['source']
            group = groups[scope, exam, field]
            twin = next((f for f in group if field in ('a4', 'calculator') and f['source_key'] == fact['source_key']
                         and f['observed_at'] == seen and f.get('historical') == fact.get('historical')), None)
            if twin is None:
                group.append(fact)
            elif value not in twin['value']:
                # Two clauses of one document complement each other.
                twin['value'] += '；' + value
                if quote not in twin['quote']:
                    twin['quote'] += '；' + quote

    cards = defaultdict(list)
    for (scope, exam, field), facts in sorted(groups.items()):
        # An old version cannot supply a field removed from the indexed object.
        current = {f['source_key'] for f in facts if not f.get('historical')}
        facts = [f for f in facts if f['source_key'] in current]
        if not facts:
            continue
        live = [f for f in facts if not f.get('historical')]
        winners = [f for f in live if all(_same(field, f, other, tz) or _precedes(other, f, facts) for other in live)]
        conflict = not winners
        facts.sort(key=lambda f: (_shown_at(f), not f.get('historical'), f['source_key'], f['value']))
        if winners:
            latest = max(winners, key=lambda f: (_shown_at(f), _instant(f['observed_at']), f['source_key']))
            facts = [f for f in facts if f is not latest] + [latest]
        versions = []
        for fact in facts:
            if versions and _same(field, versions[-1], fact, tz):
                versions[-1] = fact
            elif conflict and not fact.get('historical') and any(
                    not v.get('historical') and _same(field, v, fact, tz) for v in versions):
                continue
            else:
                versions.append(fact)
        rule = {'exam': exam, 'field': field, 'versions': versions, 'conflict': conflict,
                'status': 'conflict' if conflict else 'updated' if len(versions) > 1 else 'single'}
        if rule['status'] == 'updated':
            # An edited post keeps its original date; we do not know the edit time.
            edited = versions[-1]['kind'] != 'syllabus' and _revisions(versions[-1], facts)
            rule['updated_at'] = None if edited else versions[-1].get('source_at') or versions[-1].get('first_seen')
        cards[scope].append(rule)
    return dict(cards)
