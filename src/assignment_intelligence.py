"""Local, evidence-preserving reading aid. No model, download, or source-state writes.

Only explicit layout (instruction bullets, numbered question parts, Submission)
creates checklist rows. Other prose stays context, never inferred deliverables.
Rows retain whole clauses, including alternatives, exceptions and conditions.
"""
import copy
import datetime as dt
import hashlib
import io
import re
from collections import OrderedDict

from ai_pdf import MAX_BYTES, MAX_CHARACTERS, MAX_PAGES
from local_files import Catalog

VERSION = 'layout-evidence-1'
QUESTION = re.compile(r'^(?:Question|T\s*ask)\s+(\d+)[. :]+(.+)', re.I)
PART = re.compile(r'^\(([a-z])\)\s*(.*)', re.I)


def compact(text):
    return re.sub(r'\s+', ' ', text).strip()


def modality(text):
    """Classify only explicit leading grammar; mixed clauses remain intact."""
    text = re.sub(r'^\([a-z]\)\s*(?:\(\d+ marks?\)\s*)?', '', re.sub(r'^[•●]\s*|^Submission[.:]\s*', '', compact(text), flags=re.I), flags=re.I)
    if re.match(r'^(?:If\b|Unless\b|Only if\b)', text, re.I):
        return 'conditional'
    if re.match(r'^(?:Optional\b|You may\b|You can optionally\b)', text, re.I):
        return 'optional'
    if re.match(r'^(?:We recommend\b|Recommended\b|It is recommended\b|Consider\b|Suggested\b)', text, re.I):
        return 'advice'
    return 'required'


def analyze(pages):
    """Group source spans, not semantic summaries. Exact offsets authenticate rows.

    Unrecognized layouts still expose ALL pages and a manual confirmation path.
    A question may span pages; subsequent unmarked prose remains with its part.
    """
    groups = OrderedDict()
    groups['instructions'] = {'id': 'instructions', 'title': '通用要求', 'items': [], 'context': []}
    current = 'instructions'
    pending = None
    active = False
    instruction_lines = False
    repeated = {}
    for page in pages:
        for line in page['text'].splitlines()[:3]:
            normalized = re.sub(r'\d+', '#', compact(line))
            if normalized: repeated[normalized] = repeated.get(normalized, 0) + 1

    def flush():
        nonlocal pending
        if pending is None: return
        text = '\n'.join(p['quote'] for p in pending['evidence']).strip()
        if not text: pending = None; return
        row = dict(pending)
        row['id'] = hashlib.sha256(repr((current, row['evidence'])).encode()).hexdigest()[:20]
        row['text'] = compact(text)
        row['modality'] = modality(text) if row['kind'] != 'context' else 'review'
        # A disjunction is one indivisible submission instruction, never two
        # independent mandatory outputs. We do not enumerate guessed file counts.
        first_sentence = re.split(r'(?<=[.!?])\s+(?=[A-Z])', re.sub(r'^Submission[.:]\s*', '', row['text'], flags=re.I), maxsplit=1)[0]
        row['choice'] = row['kind'] == 'submission' and bool(re.search(r',?\s+or\s+(?:a|an|one|the)\s+(?:Jupyter\s+)?(?:notebook|PDF|report|code|ZIP)\b', first_sentence, re.I))
        row['conditional_clauses'] = bool(re.search(r'\bonly if\b|(?:^|[.!?]\s+)If\b', row['text'], re.I))
        row['filenames'] = re.findall(r'(?<![\w/])\w[\w.-]*\.(?:json|md|pdf|zip|ipynb|txt|csv|py)\b', row['text'], re.I) if row['kind'] == 'submission' else []
        groups[current]['context' if row['kind'] == 'context' else 'items'].append(row)
        pending = None

    for page in pages:
        offset = 0
        for raw in page['text'].splitlines(keepends=True):
            line = raw.strip()
            start = offset + len(raw) - len(raw.lstrip())
            offset += len(raw)
            if not line: continue
            norm = re.sub(r'\d+', '#', compact(line))
            # Remove repeated running furniture from grouped excerpts only;
            # untouched complete page text always remains available below.
            if (len(pages) > 1 and repeated.get(norm, 0) >= len(pages) and (line == page['text'].splitlines()[0].strip() or re.search(r'Department of|^\d+$', line))):
                continue
            if re.match(r'^Copyright\s*©', line):
                flush(); continue
            heading = QUESTION.match(line)
            if heading:
                flush(); current = 'question-' + heading[1]
                groups.setdefault(current, {'id': current, 'title': compact(line), 'items': [], 'context': []})
                active = True; instruction_lines = False
                continue
            if re.fullmatch(r'Instructions\s*', line, re.I):
                active = True; instruction_lines = True; continue
            if current == 'instructions' and re.match(r'^(?:Question\s+Topic\s+Marks|Dataset sources:|Chapter\s+\d+:|Deadlines and submission)', line, re.I):
                flush(); pending = {'kind': 'context', 'part': None, 'evidence': []}
            is_submission = re.match(r'^(?:Submission[.:]\s*)?(?:Submit|Upload)\b', line, re.I)
            if re.match(r'^Submission[.:]', line, re.I):
                flush(); current = 'submission'
                groups.setdefault(current, {'id': current, 'title': '提交方式', 'items': [], 'context': []})
                active = True
            bullet = re.match(r'^[•●]\s+', line)
            part = PART.match(line)
            # Sub-bullets within a question part belong to that entire part;
            # this preserves data-option alternatives and their shared rules.
            marker = bool(part or (bullet and current == 'instructions') or is_submission)
            if marker or (not active and re.match(r'^(?:Individual work\.|Complete both tasks\b|Use the supplied\b)', line, re.I)):
                flush(); active = True
                pending = {'kind': 'submission' if is_submission or re.match(r'^[•●]\s*(?:Submit|Upload)\b', line, re.I) else 'task' if part else 'instruction', 'part': part[1] if part else None, 'evidence': []}
            elif active and pending is None:
                pending = {'kind': 'context', 'part': None, 'evidence': []}
            if not active: continue
            ev = {'page': page['page'], 'start': start, 'end': start + len(line), 'quote': line}
            if pending['evidence'] and pending['evidence'][-1]['page'] == page['page']:
                previous = pending['evidence'][-1]
                # Keep exact original whitespace between wrapped PDF lines.
                previous['end'] = ev['end']
                previous['quote'] = page['text'][previous['start']:previous['end']]
            else:
                pending['evidence'].append(ev)
        # Do not flush at a page boundary: parts and conditions can continue.
    flush()
    result = list(groups.values())
    # Submission and general rules precede the detailed numbered questions.
    result.sort(key=lambda g: 0 if g['id'] == 'submission' else 1 if g['id'] == 'instructions' else 2)
    dates = []
    pattern = re.compile(r'\bDue:\s*((?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4}),\s+at\s+(\d{1,2}):(\d{2})\s*(am|pm))', re.I)
    for page in pages:
        for match in pattern.finditer(page['text']):
            try:
                value = dt.datetime.strptime(compact(match[1]).title(), '%A, %B %d, %Y, At %I:%M %p')
            except ValueError: continue
            dates.append({'text': compact(match[1]), 'local_time': value.isoformat(timespec='minutes'), 'page': page['page'], 'quote': match[0], 'timezone': 'unconfirmed'})
    return {'groups': result, 'dates': dates, 'item_count': sum(len(g['items']) for g in result),
            'method': 'LAYOUT_BOUND_VERBATIM', 'semantic_completeness': 'MANUAL_REVIEW_AVAILABLE'}


class Intelligence:
    def __init__(self, wb):
        self.wb = wb
        self.cache = OrderedDict()

    def document(self, catalog, entry):
        with catalog.open_verified(entry['key']) as verified:
            if verified.signature[3] > MAX_BYTES: raise ValueError('ai_pdf_too_large')
            data = verified.stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES or not verified.unchanged() or not data.startswith(b'%PDF-'):
                raise ValueError('ai_pdf_changed')
        digest = hashlib.sha256(data).hexdigest()
        identity = (entry['scope'], str(entry.get('file_id')), entry.get('version'), digest, VERSION)
        if identity in self.cache:
            self.cache.move_to_end(identity)
            return copy.deepcopy(self.cache[identity])
        # Same PDF engine as ai_pdf; unlike the optional AI page selection this
        # path never accepts a partial range as a complete checklist.
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted: raise ValueError('ai_pdf_encrypted')
        total = len(reader.pages)
        if not 0 < total <= MAX_PAGES: raise ValueError('ai_pdf_page_limit')
        from study_portal import pdf_pages
        pages = [{'page': p['ordinal'], 'text': p['text']} for p in pdf_pages(io.BytesIO(data))]
        if sum(len(p['text']) for p in pages) > MAX_CHARACTERS: raise ValueError('ai_pdf_text_limit')
        empty = [p['page'] for p in pages if not p['text'].strip()]
        result = dict(analyze(pages), file_key=entry['key'], name=entry['name'], scope=entry['scope'],
                      file_id=entry.get('file_id'), version=entry.get('version'), content_hash=digest,
                      total_pages=total, pages_read=len(pages), pages=pages, empty_pages=empty,
                      status='PARTIAL_TEXT' if empty else 'COMPLETE_TEXT', parser_version=VERSION)
        self.cache[identity] = result
        while len(self.cache) > 32: self.cache.popitem(last=False)
        return copy.deepcopy(result)

    def project(self, view):
        catalog = Catalog(self.wb.root, view.get('desktop_sync', {}).get('origin') or 'https://canvas.example.invalid')
        heads = self.wb.store.setting('assignment_intelligence_heads', {})
        reviews = self.wb.store.setting('assignment_requirement_reviews', {})
        changed = False
        for task in view.get('tasks', []):
            if task.get('kind') != 'canvas': continue
            documents = []
            for entry in task.get('local_files', {}).get('entries', []):
                if not str(entry.get('name') or entry.get('filename') or '').lower().endswith('.pdf'): continue
                if entry.get('status') != 'AVAILABLE':
                    documents.append({'file_key': entry.get('key'), 'name': entry.get('name'), 'status': 'SOURCE_UNAVAILABLE'})
                    continue
                try:
                    doc = self.document(catalog, entry)
                    headkey = entry['scope'] + '/' + str(entry.get('file_id'))
                    fingerprint = (entry.get('version') or '') + ':' + doc['content_hash']
                    if headkey not in heads:
                        heads[headkey] = fingerprint; changed = True
                    doc['version_changed'] = heads[headkey] != fingerprint
                    doc['fingerprint'] = fingerprint
                    doc['head_key'] = headkey
                    for group in doc['groups']:
                        for row in group['items'] + group['context']:
                            row['review'] = reviews.get(doc['content_hash'] + ':' + row['id'])
                    doc['page_reviews'] = {str(p['page']): reviews.get(doc['content_hash'] + ':page-' + str(p['page'])) for p in doc['pages']}
                    doc['deadline_checks'] = deadline_checks(doc['dates'], task)
                    documents.append(doc)
                except Exception:
                    # Optional PDF processing is isolated from primary task/file access.
                    documents.append({'file_key': entry.get('key'), 'name': entry.get('name'), 'status': 'EXTRACTION_UNAVAILABLE'})
            task.setdefault('work_entry', {})['intelligence'] = {'documents': documents, 'non_authoritative': True}
        if changed: self.wb.store.set_setting('assignment_intelligence_heads', heads)
        return view

    def action(self, body, view=None):
        with self.wb.lock:
            if not (isinstance(body.get('content_hash'), str) and bool(body['content_hash'])):
                raise ValueError('requirements_source_changed')
            if view is None:
                view = self.wb.overview()
            task = next((t for t in view.get('tasks', []) if t['key'] == body.get('key')), None)
            docs = (task or {}).get('work_entry', {}).get('intelligence', {}).get('documents', [])
            doc = next((d for d in docs if d.get('file_key') == body.get('file_key') and d.get('content_hash') == body.get('content_hash')), None)
            if not doc: raise ValueError('requirements_source_changed')
            if body.get('decision') == 'recheck':
                heads = self.wb.store.setting('assignment_intelligence_heads', {})
                heads[doc['head_key']] = doc['fingerprint']
                self.wb.store.set_setting('assignment_intelligence_heads', heads)
            else:
                if body.get('decision') not in ('confirmed', 'needs_review'): raise ValueError('requirements_invalid_review')
                ids = {r['id'] for g in doc['groups'] for r in g['items'] + g['context']} | {'page-' + str(p['page']) for p in doc['pages']}
                if body.get('item_id') not in ids: raise ValueError('requirements_invalid_review')
                reviews = self.wb.store.setting('assignment_requirement_reviews', {})
                reviews[doc['content_hash'] + ':' + body['item_id']] = {'decision': body['decision'], 'at': dt.datetime.now(dt.timezone.utc).isoformat()}
                self.wb.store.set_setting('assignment_requirement_reviews', reviews)
        return {'ok': True}


def deadline_checks(dates, task):
    from settings import timezone
    result = []
    official = task.get('source_due_at')
    for value in dates:
        row = dict(value, comparison='unconfirmed', canvas_due_at=official)
        if task.get('deadline_authoritative') is not True:
            result.append(row)
            continue
        try:
            parsed = dt.datetime.fromisoformat(str(official).replace('Z', '+00:00'))
            local = parsed.astimezone(timezone()).replace(tzinfo=None).isoformat(timespec='minutes')
            row['comparison'] = 'same_local_time' if local == value['local_time'] else 'different'
        except (TypeError, ValueError):
            if task.get('canvas_due_state') == 'none': row['comparison'] = 'canvas_no_due'
        row['canvas_due_at'] = official
        result.append(row)
    return result
