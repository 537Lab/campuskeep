"""Conservative source-date hints for notices, never assignment deadline authority.

Only explicit calendar dates in event/action sentences are evaluated. A missing
year uses source publication, never the current year. Unknown syntax abstains.
"""
import datetime as dt
import re

MONTH = r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?'
DAY = r'\d{1,2}(?:st|nd|rd|th)?'
SEP = r'\s*(?:[-–—~～]|\bto\b|至|到)\s*'
MONTHS = {name: i for i, name in enumerate(('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'), 1)}
ACTION = re.compile(r'\b(?:exam(?:ination)?|midterm|quiz|registration|register|sign.up|deadline|due|submit|upload|presentation|meeting|workshop|event|evaluation|survey|formation|join|complete|scheduled|held|take place)\b|考试|报名|截止|提交|活动|评价|问卷|组队|举行', re.I)
FUTURE = re.compile(r'\b(?:will|upcoming|next|by|until|deadline|register|submit)\b|将|报名|截止|提交', re.I)


def _published(row, now, tz):
    # Neither ingestion nor a content-change timestamp establishes publication.
    fields = ('source_published_at',) if 'source_published_at' in row else ('published_at',)
    for field in fields:
        try:
            value = dt.datetime.fromisoformat(row[field].replace('Z', '+00:00'))
            if value.tzinfo and value.timestamp() <= now + 86400:
                return value.astimezone(tz)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            pass
    return None


def temporal(row, now, timezone=None):
    tz = timezone or dt.timezone.utc
    publication = _published(row, now, tz)
    title = str(row.get('title') or '')[:2000]
    text = str(row.get('text') or '')[:30000]
    mentions = []
    uncertain = False
    # Do not split month abbreviations (Oct.) at their period.
    sentences = re.split(r'\n+|(?<=[!?。])\s*|(?<=\.)\s+(?=[A-Z])', title + '\n' + text)
    patterns = [
        # Month-first ranges, including a repeated month/year at the end.
        ('en_range', re.compile(r'(?P<m1>' + MONTH + r')\s+(?P<d1>' + DAY + r')(?:,?\s+(?P<y1>20\d{2}))?' + SEP + r'(?:(?P<m2>' + MONTH + r')\s+)?(?P<d2>' + DAY + r')(?:,?\s+(?P<y2>20\d{2}))?', re.I)),
        ('en_range', re.compile(r'(?P<d1>' + DAY + r')(?:\s+(?P<m1>' + MONTH + r')(?:,?\s+(?P<y1>20\d{2}))?)?' + SEP + r'(?P<d2>' + DAY + r')\s+(?P<m2>' + MONTH + r')(?:,?\s+(?P<y2>20\d{2}))?', re.I)),
        ('zh_range', re.compile(r'(?:(?P<y1>20\d{2})年)?(?P<m1>\d{1,2})月(?P<d1>\d{1,2})[日号]?' + SEP + r'(?:(?P<y2>20\d{2})年)?(?:(?P<m2>\d{1,2})月)?(?P<d2>\d{1,2})[日号]')),
        ('single', re.compile(r'\b(?P<m1>' + MONTH + r')\s+(?P<d1>' + DAY + r')(?:,?\s+(?P<y1>20\d{2}))?\b', re.I)),
        ('single', re.compile(r'\b(?P<d1>' + DAY + r')\s+(?P<m1>' + MONTH + r')(?:,?\s+(?P<y1>20\d{2}))?\b', re.I)),
        ('single', re.compile(r'(?:(?P<y1>20\d{2})年)?(?P<m1>\d{1,2})月(?P<d1>\d{1,2})[日号]')),
        ('single', re.compile(r'\b(?P<y1>20\d{2})-(?P<m1>\d{2})-(?P<d1>\d{2})\b')),
    ]
    for sentence in sentences[:250]:
        if len(sentence) > 4000 or len(mentions) >= 32:
            uncertain = True
            continue
        if not (ACTION.search(sentence) or ACTION.search(title)):
            continue
        occupied = []
        for kind, pattern in patterns:
            for match in pattern.finditer(sentence):
                if any(match.start() < end and match.end() > start for start, end in occupied):
                    continue
                occupied.append(match.span())
                bits = match.groupdict()
                try:
                    month = lambda s: MONTHS[s[:3].lower()] if s and s[0].isalpha() else int(s)
                    m1 = month(bits.get('m1') or bits.get('m2'))
                    m2 = month(bits.get('m2') or bits.get('m1'))
                    year = bits.get('y1') or bits.get('y2')
                    if not year and publication is None:
                        uncertain = True
                        continue
                    y1 = int(year) if year else publication.year
                    if not bits.get('y1') and bits.get('y2') and m2 < m1:
                        y1 -= 1
                    # A near-boundary future date can cross New Year. Other
                    # absent-year dates stay tied to the publication year.
                    if not year and publication.month - m1 > 6 and FUTURE.search(sentence):
                        y1 += 1
                    y2 = int(bits['y2']) if bits.get('y2') else y1 + (1 if m2 < m1 else 0)
                    start = dt.datetime(y1, m1, int(re.match(r'\d+', bits['d1'])[0]), tzinfo=tz)
                    end = dt.datetime(y2, m2, int(re.match(r'\d+', bits.get('d2') or bits['d1'])[0]), tzinfo=tz)
                    if end < start:
                        uncertain = True
                        continue
                    mentions.append({'quote': match[0], 'start': start.date().isoformat(),
                                     'end': end.date().isoformat(),
                                     'end_at': (end + dt.timedelta(days=1)).isoformat(),
                                     'year_basis': 'EXPLICIT' if year else 'SOURCE_PUBLICATION_YEAR'})
                except (ValueError, TypeError, KeyError, OverflowError):
                    uncertain = True
        # Unsupported numeric dates or relative dates prevent a false ended
        # conclusion alongside an otherwise recognized past date.
        remaining = list(sentence)
        for start, end in occupied:
            remaining[start:end] = ' ' * (end-start)
        rest = ''.join(remaining)
        if re.search(r'\b\d{1,2}[/-]\d{1,2}\b|\b(?:tomorrow|next (?:week|month|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday))\b|明天|下周|下月', rest, re.I):
            uncertain = True
    expired = bool(mentions) and not uncertain and all(dt.datetime.fromisoformat(m['end_at']).timestamp() <= now for m in mentions)
    future = any(dt.datetime.fromisoformat(m['end_at']).timestamp() > now for m in mentions)
    age = (now - publication.timestamp()) / 86400 if publication else None
    return {'expired': expired, 'event_mentions': mentions[:20],
            'temporal_status': 'ENDED' if expired else 'CURRENT_OR_FUTURE' if future else 'UNKNOWN',
            'date_uncertain': uncertain, 'publication_age_days': age}
