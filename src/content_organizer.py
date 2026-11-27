"""Non-authoritative, opt-in content organization. Offline simulation only.

No provider transport, credentials, file IO, workers or canonical state writes.
Source text is untrusted data; output is strictly extractive and evidence-bound.
"""
import copy
import hashlib
import html
from html.parser import HTMLParser
import json
import re
import time
import threading

SCHEMA_VERSION = 1
PROMPT_VERSION = 'u2-extractive-2'
MAX_SOURCE_CHARS = 12000
MAX_OUTPUT_BYTES = 8192
MAX_ATTEMPTS = 3
TIMEOUT_SECONDS = 2
FIELDS = {'short_title', 'summary', 'action_required', 'action_items',
          'dates_mentioned', 'uncertainties', 'source_evidence'}
UNKNOWN = '行动与适用性需核对原文 / Confirm actions and applicability in the source.'
EMPTY = '正文未提供 / Source body unavailable.'
UNTRUSTED = '文本含指令式内容，未整理 / Instruction-like content; organization withheld.'
INJECTION = re.compile(r'ignore\s+(?:all\s+)?(?:previous|prior)|system\s+prompt|developer\s+message|execute\s+(?:this|command)|忽略.{0,8}(?:指令|规则)|执行.{0,8}(?:命令|脚本)', re.I)
ACTION = re.compile(r'^(?:Students (?:must|are required to)\s|Please (?:submit|complete|upload|register|read)\b|学生(?:必须|须)|请(?:提交|完成|上传|报名|阅读))', re.I)
CONDITIONAL = re.compile(r'\b(?:optional|voluntary|if|may|might|not|unless)\b|自愿|可选|如果|无需|不必|不用', re.I)
DATES = re.compile(r'\b\d{4}-\d{2}-\d{2}\b|\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+\d{1,2}(?:,?\s+\d{4})?\b|\d{1,2}\s*月\s*\d{1,2}\s*日', re.I)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.parts = []; self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'): self.hidden += 1
        elif tag in ('p', 'div', 'br', 'li'): self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag in ('script', 'style'): self.hidden = max(0, self.hidden - 1)
        elif tag in ('p', 'div', 'li'): self.parts.append('\n')
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def source_text(source):
    if type(source) is not dict or set(source) != {'title', 'body'}:
        raise ValueError('source_invalid')
    if any(type(source[k]) is not str for k in source): raise ValueError('source_invalid')
    if sum(len(x) for x in source.values()) > MAX_SOURCE_CHARS: raise ValueError('source_budget_exceeded')
    parser = _Text(); parser.feed(source['body']); parser.close()
    return {'title': html.unescape(source['title']).strip(),
            'body': '\n'.join(x.strip() for x in ''.join(parser.parts).splitlines() if x.strip())}


def content_hash(source, provider_config=None):
    source_text(source)
    config = {'id': 'offline', 'adapter': 'simulation', 'model': 'extractive'} if provider_config is None else provider_config
    if type(config) is not dict or set(config) != {'id', 'adapter', 'model'} or any(type(v) is not str or len(v) > 100 for v in config.values()):
        raise ValueError('provider_config_invalid')
    bound = {'source': source, 'schema_version': SCHEMA_VERSION, 'prompt_version': PROMPT_VERSION, 'provider_config': config}
    return hashlib.sha256(json.dumps(bound, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _string(value, limit):
    if type(value) is not str or len(value) > limit: raise ValueError('output_invalid')


def validate_result(result, source):
    """Reject schema drift and every unsupported claim, including quoted inventions.

    This conservative U2 validator accepts extractive output only. General model
    paraphrases require a separately evaluated entailment policy in future work.
    """
    text = source_text(source)
    if type(result) is not dict or set(result) != FIELDS: raise ValueError('output_invalid')
    _string(result['short_title'], 80); _string(result['summary'], 600)
    if result['action_required'] is not None and type(result['action_required']) is not bool: raise ValueError('output_invalid')
    for key, cap in [('action_items', 5), ('dates_mentioned', 8), ('uncertainties', 3), ('source_evidence', 16)]:
        if type(result[key]) is not list or len(result[key]) > cap: raise ValueError('output_invalid')
    for uncertainty in result['uncertainties']:
        if type(uncertainty) is not str or uncertainty not in (UNKNOWN, EMPTY, UNTRUSTED): raise ValueError('unsupported_uncertainty')
    evidence = {}
    for entry in result['source_evidence']:
        if type(entry) is not dict or set(entry) != {'field', 'quote', 'source'}: raise ValueError('output_invalid')
        _string(entry['field'], 40); _string(entry['quote'], 600)
        if type(entry['source']) is not str or entry['source'] not in text or not entry['quote'] or entry['quote'] not in text[entry['source']]: raise ValueError('ungrounded_evidence')
        if entry['field'] in evidence: raise ValueError('output_invalid')
        evidence[entry['field']] = entry
    claims = {'short_title': result['short_title'], 'summary': result['summary']}
    for i, action in enumerate(result['action_items']):
        _string(action, 400)
        if not ACTION.match(action) or INJECTION.search(action) or CONDITIONAL.search(action): raise ValueError('unsupported_action')
        claims['action_items.' + str(i)] = action
    for i, date in enumerate(result['dates_mentioned']):
        if type(date) is not dict or set(date) != {'text', 'quote', 'authority'}: raise ValueError('output_invalid')
        _string(date['text'], 40); _string(date['quote'], 600)
        if date['authority'] != 'mention_only' or not DATES.fullmatch(date['text']) or date['text'] not in date['quote']: raise ValueError('date_authority_invalid')
        claims['dates_mentioned.' + str(i)] = date['quote']
    required = {k: v for k, v in claims.items() if v}
    if set(evidence) != set(required): raise ValueError('evidence_binding_invalid')
    for key, claim in required.items():
        if (key != 'short_title' and evidence[key]['source'] != 'body') or evidence[key]['quote'] != claim: raise ValueError('unsupported_claim')
    if result['summary'] and evidence['summary']['source'] != 'body': raise ValueError('unsupported_claim')
    if result['action_required'] is not (True if result['action_items'] else None): raise ValueError('unsupported_action')
    if INJECTION.search(text['title'] + '\n' + text['body']) and required: raise ValueError('untrusted_source')
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_OUTPUT_BYTES: raise ValueError('output_budget_exceeded')
    return result


def _excerpt(value, cap, preferred_min, sentence=False):
    """Take an exact contiguous prefix, preferring natural boundaries."""
    value = value.strip()
    if len(value) <= cap: return value
    prefix = value[:cap]
    marks = r'[.!?。！？]' if sentence else r'[,;:，；：。！？]'
    endings = [match.end() for match in re.finditer(marks, prefix) if match.end() >= preferred_min]
    if endings: return prefix[:endings[-1]].rstrip()
    # Avoid splitting an English word; Chinese text needs no whitespace boundary.
    if cap < len(value) and prefix[-1].isascii() and prefix[-1].isalpha() and value[cap].isalpha():
        boundary = prefix.rfind(' ')
        if boundary >= preferred_min: return prefix[:boundary].rstrip()
    return prefix.rstrip()


def _display_title(text):
    title = text['title']
    vague = re.fullmatch(r'(?:important\s+)?(?:update|updates|notice|announcement|information)|course\s+update|重要(?:通知|更新)|通知|公告', title, re.I)
    readable = bool(re.search(r'[A-Za-z\u4e00-\u9fff]', title))
    if not title or vague or not readable:
        # First visible heading/clause is the strongest available extractive topic.
        first = text['body'].splitlines()[0]
        return _excerpt(first, 28, 12), 'body'
    return _excerpt(title, 28, 12), 'title'


def simulate(source):
    text = source_text(source)
    result = dict(short_title='', summary='', action_required=None, action_items=[], dates_mentioned=[], uncertainties=[], source_evidence=[])
    if INJECTION.search(text['title'] + '\n' + text['body']):
        result['uncertainties'] = [UNTRUSTED]; return validate_result(result, source)
    if not text['body']:
        result['uncertainties'] = [EMPTY]; return validate_result(result, source)
    def add(field, quote, origin):
        result['source_evidence'].append(dict(field=field, quote=quote, source=origin))
    result['short_title'], title_source = _display_title(text)
    if result['short_title']: add('short_title', result['short_title'], title_source)
    result['summary'] = _excerpt(text['body'], 120, 60, sentence=True); add('summary', result['summary'], 'body')
    sentences = re.split(r'(?<=[.!?。！？])\s+|\n', text['body'])
    for sentence in sentences:
        if len(result['action_items']) < 5 and len(sentence) <= 400 and ACTION.match(sentence) and not CONDITIONAL.search(sentence):
            index = len(result['action_items']); result['action_items'].append(sentence); add('action_items.' + str(index), sentence, 'body')
    result['action_required'] = True if result['action_items'] else None
    for match in list(DATES.finditer(text['body']))[:8]:
        value = match.group(); index = len(result['dates_mentioned'])
        result['dates_mentioned'].append(dict(text=value, quote=value, authority='mention_only')); add('dates_mentioned.' + str(index), value, 'body')
    result['uncertainties'] = [UNKNOWN]
    return validate_result(result, source)


class Organizer:
    """In-memory preview cache; at most 3 explicit attempts per content/config hash.

    Failures never auto-retry. An explicit retry is required after each failure.
    Disabled requests cannot read cached summaries. Production IO is absent.
    """
    def __init__(self):
        self.records = {}
        self.lock = threading.RLock()
    def organize(self, source, **kwargs):
        with self.lock:
            return self._organize(source, **kwargs)
    def _organize(self, source, *, enabled=False, requested=False, retry=False, provider_config=None):
        if any(type(v) is not bool for v in (enabled, requested, retry)): raise ValueError('request_invalid')
        key = content_hash(source, provider_config)
        response = dict(status='idle', result=None, content_hash=key, attempts=0, can_retry=False, reason=None, mode='offline_simulation')
        if not enabled: return dict(response, status='disabled')
        previous = self.records.get(key)
        if previous and previous['status'] in ('ready', 'abstained'): return copy.deepcopy(previous)
        if not requested: return copy.deepcopy(previous or response)
        if previous and previous['attempts'] >= MAX_ATTEMPTS: return dict(previous, status='exhausted', can_retry=False)
        if previous and not retry: return copy.deepcopy(previous)
        response['attempts'] = (previous or response)['attempts'] + 1
        started = time.monotonic()
        try:
            result = simulate(source)
            if time.monotonic() - started > TIMEOUT_SECONDS: raise ValueError('timeout')
            response.update(status='ready' if result['summary'] else 'abstained', result=result)
        except (ValueError, TypeError, UnicodeError):
            response.update(status='failed', reason='organization_failed', can_retry=response['attempts'] < MAX_ATTEMPTS)
        self.records[key] = copy.deepcopy(response)
        return copy.deepcopy(response)


def organize(source, *, state=None, **kwargs):
    """Pass an Organizer as state for bounded cache/retry behavior across requests."""
    return (Organizer() if state is None else state).organize(source, **kwargs)
