"""Read-only work-entry projection from exactly bound cached Canvas evidence.

要求摘录不是新的权威；不猜测日期、文件数量、文件名或跨课程关系。
"""
import html
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from html.parser import HTMLParser
from urllib.parse import urlsplit

from local_files import snapshot, consistent_source_identity
from study_portal import plain

KEY = re.compile(r'(course_([1-9][0-9]{0,19}))/(assignments|announcements)/([1-9][0-9]{0,19})')
CATEGORIES = ('deliverables', 'file_count', 'naming', 'formats')


def actionable_requirements(source):
    """Small, evidence-only output cards. Input attachments are never outputs.

    Submission lists are read in their HTML context. Every displayed card keeps
    its exact plain-text source sentence; uncertain/conditional claims abstain.
    """
    text = plain(source)
    fallback = {'outputs': [], 'status': 'SOURCE_TEXT', 'original_text': text}
    # Choices and cross-clause roles are not additive deliverables. Abstain as
    # a whole rather than silently converting an OR into an AND (including
    # list headings whose children lose that context after HTML flattening).
    if re.search(r'\b(?:either|or|one of|alternative|alternatives|instead|rather than)\b|二选一|任选|或者|或|而非|导出|转换|\b(?:pdf|docx?|ipynb)\s*/\s*(?:pdf|docx?|ipynb)\b', text, re.I):
        return fallback
    candidates = []
    class SubmissionList(HTMLParser):
        def __init__(self):
            super().__init__(); self.last = ''; self.parts = []; self.in_list = 0; self.in_item = False; self.active = False
        def handle_starttag(self, tag, attrs):
            if tag in ('ul', 'ol'):
                if not self.in_list:
                    self.active = bool(re.search(r'(?:submit|upload|zip|提交|上传)[\s\S]{0,180}(?:following|below|以下|下列)', self.last, re.I)) and not uncertain(self.last)
                self.in_list += 1
            if tag == 'li': self.parts = []; self.in_item = True
            if tag in ('p', 'div') and not self.in_list: self.parts = []
        def handle_data(self, data): self.parts.append(data)
        def handle_endtag(self, tag):
            if tag == 'li':
                if self.active: candidates.append((''.join(self.parts).strip(), True))
                self.in_item = False; self.parts = []
            if tag in ('ul', 'ol'): self.in_list = max(0, self.in_list - 1)
            if tag in ('p', 'div') and not self.in_list: self.last = ''.join(self.parts).strip()
    def uncertain(s):
        return bool(re.search(r'\b(?:not|no|never|optional|if|unless|may|could|already|submitted|uploaded|recommend|recommended|suggest|suggested)\b|\b(?:don|mustn|shouldn|needn|can|isn|aren)[\x27\u2019]t\b|不(?:必|要|需|用|得|可|能|应|准)|无[需须]|勿|禁止|如果|若|可选|建议|推荐', s, re.I))
    parser = SubmissionList(); parser.feed(source or '')
    for line in re.split(r'\n+|(?<=[.!?])\s+(?=[A-Z])', text):
        line = line.strip()
        if not line or len(line) > 1600 or uncertain(line): continue
        if re.search(r'\b(?:submit|upload)\b|提交|上传|\b(?:zip|compress)\b.{0,80}\bfor submission\b', line, re.I):
            candidates.append((line, False))
    patterns = [('Report', r'\breport\b|报告'), ('Proposal / 提案', r'\bproposal\b|提案'),
                ('Code / 程序', r'\b(?:source code|code|computer program|program files?)\b|源码|代码|程序'),
                ('ZIP', r'\b(?:zip|zipfile)\b'), ('PDF', r'\bpdf\b'), ('Notebook', r'\b(?:notebook|ipynb)\b'),
                ('Rank list', r'\brank\s*list\b'), ('Text file', r'\btext files?\b')]
    outputs = []
    for quote, listed in candidates:
        if not quote or len(quote) > 1600 or uncertain(quote.split(':', 1)[0] if listed else quote): continue
        # Recommendations about implementation languages do not erase an
        # explicit submission-list item, but never create language requirements.
        head = quote.split(':', 1)[0] if listed else quote
        if not listed:
            action = re.search(r'\b(?:submit|upload|list|save|write|create|zip|compress)\b|提交|上传', head, re.I)
            if action and re.search(r'\b(?:export|convert|generate|use)\b', head[:action.start()], re.I):
                return fallback
            if action: head = head[action.start():]
            # Only explicit output nouns after a submission verb are safe.
            # A trailing transformation or implementation clause is input
            # context, not another output requirement.
            head = re.sub(r'^(submit|upload)\s+(?:the\s+|a\s+)?(?:exported|converted|generated)\s+(PDF)\b', r'\1 \2', head, flags=re.I)
            head = re.split(r'\b(?:exported|converted|generated)\b', head, maxsplit=1, flags=re.I)[0]
            head = re.split(r'\b(?:using|from|according to|based on)\b|\bof\s+(?:your\s+|the\s+)?(?:completed\s+)?(?:notebook|ipynb)\b', head, maxsplit=1, flags=re.I)[0]
        names = re.findall(r'(?<![\w/])([A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:pdf|zip|ipynb|txt|csv|py|docx|tar\.gz))\b', head, re.I)
        labels = names or [label for label, pattern in patterns if re.search(pattern, head, re.I)]
        # A notebook used to export a PDF is an input, not a second deliverable.
        # Keep a separately requested notebook only when the source says so.
        pdf_from_notebook = re.search(r'\b(?:export(?:ed)?|convert(?:ed)?|generat(?:ed|e))\b.{0,40}\bpdf\b.{0,60}\b(?:of|from)\b.{0,60}\b(?:notebook|ipynb)\b',head,re.I)
        separate_notebook = re.search(r'\b(?:and|also)\s+(?:submit|upload)\b.{0,60}\b(?:notebook|ipynb)\b',head,re.I)
        if pdf_from_notebook and not separate_notebook:
            labels=[label for label in labels if label!='Notebook']
        if listed and not labels: continue
        for label in labels:
            item = next((r for r in outputs if r['label'] == label), None)
            if item is None:
                item = {'label': label, 'evidence': []}; outputs.append(item)
            if quote not in item['evidence']: item['evidence'].append(quote)
            conditional = re.match(r'^(For\s+[^,\n]{1,240},)\s*(?:please\s+)?(?:submit|upload)\b',quote,re.I)
            if conditional: item['condition']=conditional[1]
    # A named rank-list file and the submission-list entry describe the same
    # output. Keep both original quotes under one card.
    rank = next((o for o in outputs if o['label'] == 'Rank list'), None)
    if rank:
        for item in list(outputs):
            if item is not rank and re.search(r'\.txt$', item['label'], re.I) and any(re.search(r'\brank\s*list\b', q, re.I) for q in item['evidence']):
                rank['label'] += ' · ' + item['label']
                rank['evidence'].extend(q for q in item['evidence'] if q not in rank['evidence'])
                outputs.remove(item)
    outputs.sort(key=lambda o: 0 if o['label'] == 'ZIP' else 1)
    return {'outputs': outputs, 'status': 'EXPLICIT_SOURCE' if outputs else 'SOURCE_TEXT', 'original_text': text}


def requirements(text):
    """Conservative verbatim excerpts; accepted extensions are not deliverables."""
    result = {field: [] for field in CATEGORIES}
    submission = re.compile(r'提交|上传|\bsubmit\b|\bupload\b', re.I)
    for quote in re.split(r'\n+|(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])', text):
        quote = quote.strip()
        # Keep an unconditional named output separate from a conditional tail.
        quote = re.split(r',\s*(?:plus|and)\s+(?=[^,]*\bonly if\b)', quote, maxsplit=1, flags=re.I)[0]
        if not quote or len(quote) > 2000:
            continue
        excerpt = {'text': quote, 'quote': quote, 'status': 'EXPLICIT_SOURCE'}
        # Negated and conditional instructions remain in the full original,
        # but cannot become affirmative compact requirement claims.
        if re.search(r'不(?:要求|需要|必|用|要|可|得|能|应|准)|无[需须]|毋须|勿|禁止|没有要求|可以|建议|推荐|(?:已经|已|曾经)(?:提交|上传)|\b(?:not|optional|if|submitted|uploaded|may|could|recommend|suggest|cannot|(?:mustn|shouldn|can|don)[\u2019\x27]t)\b|如果|若', quote, re.I):
            continue
        artifact = re.search(r'(?:提交|上传)[^。]{0,160}(?:文件|报告|源码|代码|答案|PDF|ZIP|DOCX?|PPTX?|SQL)|\b(?:submit|upload)\b[^.]{0,160}\b(?:files?|report|source|code|PDF|ZIP|DOCX?|PPTX?|SQL|[A-Za-z0-9_-]+\.(?:json|md|txt|csv))\b', quote, re.I)
        if artifact:
            result['deliverables'].append(dict(excerpt))
            if re.search(r'(?:提交|上传)\s*(?:恰好|共|总共)?\s*[一二两三四五六七八九十0-9]+\s*(?:个|份)文件|\b(?:submit|upload)\s+(?:exactly\s+)?[0-9]+\s+files\b|\b(?:submit|upload)\s+(?:the|a|one)\s+(?:zip|pdf|docx?|pptx?|sql)\s+file\b', quote, re.I):
                result['file_count'].append(dict(excerpt))
            if re.search(r'\b(?:PDF|ZIP|DOCX?|PPTX?|SQL|[A-Za-z0-9_-]+\.(?:json|md|txt|csv))\b|格式', quote, re.I):
                result['formats'].append(dict(excerpt))
        if (artifact and re.search(r'\b[A-Za-z0-9_-]+\.(?:json|md|txt|csv|pdf|zip|sql)\b', quote, re.I)) or re.search(r'命名为|命名格式|文件名(?:为|应为|必须)|\b(?:filename|file name|named)\b', quote, re.I):
            result['naming'].append(dict(excerpt))
    hint = bool(submission.search(text))
    result['category_status'] = {field: 'EXPLICIT_SOURCE' if result[field] else 'NEEDS_REVIEW' if hint and field == 'deliverables' else 'NOT_STATED' for field in CATEGORIES}
    result['status'] = 'EXPLICIT_SOURCE' if any(result[field] for field in CATEGORIES) else 'NEEDS_REVIEW' if hint else 'NOT_STATED'
    return result



def evidence_review(text, extracted, attachments, binding):
    """Do not turn linked input files or permitted extensions into output duties.

    只给现有证据分型；未读取附件正文时，资料角色保持未确认。
    """
    entries = attachments.get('entries', []) if isinstance(attachments, dict) else []
    deliverable_status = ('EXPLICIT_SOURCE' if extracted.get('deliverables') else
                          'ATTACHMENT_PENDING' if entries else
                          'BODY_NOT_EXPLICIT' if text.strip() else 'SOURCE_NOT_PROVIDED')
    return {'deliverable_status': deliverable_status,
            'filename_status': 'EXPLICIT_SOURCE' if extracted.get('naming') else
                               'SOURCE_NOT_PROVIDED' if not text.strip() else 'BODY_NOT_EXPLICIT',
            'required_materials': [], 'reference_materials': [],
            'material_status': 'ATTACHMENT_PENDING' if entries else
                               'BODY_NOT_EXPLICIT' if text.strip() else 'SOURCE_NOT_PROVIDED',
            'linked_attachments': [dict(key=e.get('key'), filename=e.get('filename') or e.get('name'),
                                        role='UNCONFIRMED', body_status='NOT_REVIEWED',
                                        source_binding=dict(binding), relation='EXACT_SOURCE_FILE_ID')
                                   for e in entries],
            'note': '附件关联不等于提交物或必需资料；正文未明确时不推断。 / Attachment links do not establish deliverables or required materials.'}


def submission_fields(body):
    result = {}
    for field in ('submission_types', 'allowed_extensions'):
        value = body.get(field)
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            result[field] = list(value)
    for field in ('allowed_attempts', 'group_category_id', 'max_name_length'):
        if type(body.get(field)) is int:
            result[field] = body[field]
    for field in ('turnitin_enabled', 'vericite_enabled', 'has_submitted_submissions', 'grade_group_students_individually'):
        if type(body.get(field)) is bool:
            result[field] = body[field]
    return result


class AssignmentLinks(HTMLParser):
    def __init__(self, course, origin):
        super().__init__()
        self.course, self.origin, self.keys = course, urlsplit(origin), set()

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        href = dict(attrs).get('href')
        if not isinstance(href, str):
            return
        try:
            value = html.unescape(href)
            link = urlsplit(value)
            if link.username or link.password or link.fragment:
                return
            if link.netloc:
                if link.scheme != 'https' or (link.scheme, link.netloc) != (self.origin.scheme, self.origin.netloc):
                    return
            elif link.scheme or not value.startswith('/') or value.startswith('//'):
                return
            match = re.fullmatch(r'/(?:api/v1/)?courses/' + re.escape(self.course) + r'/assignments/([1-9][0-9]{0,19})/?', link.path)
            if match:
                self.keys.add('course_' + self.course + '/assignments/' + match[1])
        except ValueError:
            return


class OriginalLinks(HTMLParser):
    """Public-looking original HTTPS links; no availability/trust conclusion."""
    def __init__(self, origin):
        super().__init__()
        self.origin, self.entries, self.current = urlsplit(origin), [], None

    def handle_starttag(self, tag, attrs):
        if tag != 'a':
            return
        self.current = None
        href = dict(attrs).get('href')
        if not isinstance(href, str) or len(href) > 2048 or re.search(r'[\x00-\x20\x7f]', href):
            return
        try:
            link = urlsplit(href)
            if link.username or link.password:
                return
            relative = not link.scheme and not link.netloc and href.startswith('/') and not href.startswith('//')
            same_origin = (link.scheme, link.hostname, link.port or 443) == (self.origin.scheme, self.origin.hostname, self.origin.port or 443)
            # Explicit Canvas file anchors remain usable without a directory
            # result or metadata. They are source links, not local associations
            # or authorization to fetch a file. Never retain signed queries.
            if relative or same_origin:
                if self.origin.scheme != 'https' or not re.fullmatch(r'/(?:courses/[1-9][0-9]{0,19}/)?files/[1-9][0-9]{0,19}(?:/(?:download|preview|render|show))?/?', link.path):
                    return
                self.current = {'href': self.origin.geturl().rstrip('/') + link.path,
                                'label': '', 'status': 'ORIGINAL_CANVAS_FILE_LINK',
                                'relation': 'explicit_source_link_only'}
                return
            if link.hostname == self.origin.hostname:
                return
            if link.scheme != 'https' or not link.hostname or link.query or link.fragment:
                return
            if re.search(r'token|secret|signature|signed|credential|authorization|api[-_]?key|[A-Za-z0-9_-]{40,}', link.path, re.I):
                return
            self.current = {'href': href, 'label': '', 'status': 'ORIGINAL_LINK_UNVERIFIED', 'relation': 'original_link_unverified'}
        except ValueError:
            return

    def handle_data(self, data):
        if self.current is not None:
            self.current['label'] = (self.current['label'] + data)[:256]

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            self.current['label'] = self.current['label'].strip() or self.current['href']
            if not any(row['href'] == self.current['href'] for row in self.entries):
                self.entries.append(self.current)
            self.current = None


def bound_sources(root, items):
    objects, _ = snapshot(root)
    candidates = {}
    for row in objects:
        key = row['scope'] + '/' + row['kind'] + '/' + row['id']
        match = KEY.fullmatch(key)
        body = row['body']
        if not match or str(body.get('id')) != match[4]:
            continue
        content_field = 'description' if match[3] == 'assignments' else 'message'
        if body.get(content_field) is not None and not isinstance(body[content_field], str):
            continue
        if body.get('course_id') is not None and str(body['course_id']) != match[2]:
            continue
        candidates.setdefault(key, []).append(row)
    result = {}
    for key, rows in candidates.items():
        item = items.get(key)
        if len(rows) != 1 or not isinstance(item, dict) or not consistent_source_identity(key, item):
            continue
        row = rows[0]
        if (item.get('source_object_hash'), item.get('source_last_seen')) != (row['hash'], row['last_seen']):
            continue
        result[key] = row
    return result


_ATTACHMENT_REQ_CACHE = {}


def attachment_requirements(root, attachments, origin, catalog=None):
    """Existing slide/PDF text index is derived, hash-bound to the exact local file.

    Reuses the existing PDF parser on a verified stream; no download or native action.
    """
    from local_files import Catalog, anchored_stream
    from study_portal import INDEX_SCHEMA,pdf_pages
    entries=[entry for entry in attachments.get('entries',[])
             if entry.get('status')=='AVAILABLE' and str(entry.get('filename','')).lower().endswith('.pdf')]
    if not entries:return []
    catalog=catalog if catalog is not None else Catalog(root,origin);result=[]
    for entry in entries:
        try:
            index=Path(root)/'assistant_shared'/'slides'/f"{entry['scope']}_{entry['file_id']}_{entry['version'][:12]}.json"
            if not index.is_file():continue
            binding = catalog.bindings.get(entry['key'])
            cache_key = None
            if binding and binding.get('path'):
                try:
                    idx_st = index.lstat()
                    file_st = Path(binding['path']).lstat()
                    cache_key = (
                        str(root), entry['key'], entry['version'], binding.get('hash'),
                        idx_st.st_mtime_ns, idx_st.st_size,
                        file_st.st_mtime_ns, file_st.st_size, file_st.st_ino,
                    )
                except OSError:
                    cache_key = None
            if cache_key is not None and cache_key in _ATTACHMENT_REQ_CACHE:
                cached_item = _ATTACHMENT_REQ_CACHE[cache_key]
                if cached_item is not None:
                    result.append(cached_item)
                continue
            # 先轻量读取索引头，若 schema 或 version 不匹配直接短路跳过，无需昂贵的 open_verified 与 pypdf 重解析
            with anchored_stream(index) as stream:
                raw=stream.read(5_000_001)
            if len(raw)>5_000_000:
                if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                continue
            cached=json.loads(raw)
            if cached.get('index_schema')!=INDEX_SCHEMA or cached.get('source_version')!=entry['version']:
                if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                continue
            pages=cached.get('slides')
            if not isinstance(pages,list) or not 0<len(pages)<=100:
                if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                continue
            if any(not isinstance(p,dict) or type(p.get('ordinal')) is not int or not isinstance(p.get('text'),str) for p in pages):
                if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                continue
            with catalog.open_verified(entry['key'], verify_fresh=False) as verified:
                sha=hashlib.sha256(verified.stream.read()).hexdigest()
                if cached.get('source_sha256')!=sha or not verified.unchanged():
                    if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                    continue
                # A claimed source hash alone cannot authenticate derived text.
                verified.stream.seek(0)
                actual=pdf_pages(verified.stream)
                if [(p['ordinal'],p['text']) for p in actual]!=[(p['ordinal'],p['text']) for p in pages] or not verified.unchanged():
                    if cache_key is not None: _ATTACHMENT_REQ_CACHE[cache_key] = None
                    continue
                item_res = dict(file_key=entry['key'],filename=entry['filename'],role='SOURCE_TEXT_NOT_INFERRED_DELIVERABLE',
                    source_sha256=sha,source_version=entry['version'],status='VERIFIED_LOCAL_TEXT',
                    pages=[dict(page=p['ordinal'],text=p['text'],requirements=requirements(p['text'])) for p in pages])
                if cache_key is not None:
                    if len(_ATTACHMENT_REQ_CACHE) > 256:
                        _ATTACHMENT_REQ_CACHE.clear()
                    _ATTACHMENT_REQ_CACHE[cache_key] = item_res
                result.append(item_res)
        except Exception:
            if cache_key is not None:
                _ATTACHMENT_REQ_CACHE[cache_key] = None
            # Optional/corrupt derived text must never break task or file access.
            continue
    return result


def project(root, items, tasks, news, timeline, origin, catalog=None):
    """Add view fields only; no Store writes, network, date inference or native IO."""
    try:
        sources = bound_sources(root, items)
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, OverflowError):
        sources = {}
    assignments = {t['key']: t for t in tasks if KEY.fullmatch(str(t.get('key'))) and '/assignments/' in t['key']}
    links = {}
    for key, row in sources.items():
        if '/announcements/' not in key:
            continue
        parser = AssignmentLinks(KEY.fullmatch(key)[2], origin)
        parser.feed(str(row['body'].get('message') or ''))
        links[key] = sorted(target for target in parser.keys if target in assignments and target in sources)
    for key, task in assignments.items():
        raw = sources.get(key)
        task['related_announcements'] = [dict(key=notice, title=items[notice].get('title', ''), source=items[notice].get('source'), relation='exact_canvas_assignment_link') for notice, targets in links.items() if key in targets]
        if raw is None:
            task['work_entry'] = {'status': 'UNAVAILABLE_MAPPING', 'original_text': task.get('text', ''), 'submission': {}, 'requirements': requirements(''), 'attachments': task.get('local_files', {}), 'source_links': []}
            continue
        text = plain(raw['body'].get('description'))
        original_links = OriginalLinks(origin)
        original_links.feed(raw['body'].get('description') or '')
        task['work_entry'] = {'status': 'AVAILABLE', 'original_text': text,
                              'source_binding': {'key': key, 'hash': raw['hash'], 'last_seen': raw['last_seen']},
                              'submission': submission_fields(raw['body']), 'requirements': requirements(text),
                              'actionable_requirements': actionable_requirements(raw['body'].get('description') or ''),
                              'attachments': task.get('local_files', {}), 'source_links': original_links.entries}
        task['work_entry']['evidence_review'] = evidence_review(text, task['work_entry']['requirements'],
            task['work_entry']['attachments'], task['work_entry']['source_binding'])
        task['work_entry']['attachment_requirements'] = attachment_requirements(root,task['work_entry']['attachments'],origin,catalog)
        reviews=task['work_entry']['attachment_requirements']
        if reviews:
            evidence=task['work_entry']['evidence_review']
            excerpts=[p['requirements'] for review in reviews for p in review['pages']]
            if any(r['deliverables'] for r in excerpts):evidence['deliverable_status']='EXPLICIT_ATTACHMENT_SOURCE'
            if any(r['naming'] for r in excerpts):evidence['filename_status']='EXPLICIT_ATTACHMENT_SOURCE'
            reviewed={r['file_key'] for r in reviews}
            for linked in evidence['linked_attachments']:
                if linked['key'] in reviewed:linked.update(body_status='VERIFIED_LOCAL_TEXT',role='REQUIREMENTS_SOURCE')
            if all(f['body_status']=='VERIFIED_LOCAL_TEXT' for f in evidence['linked_attachments']):
                evidence['material_status']='BODY_REVIEWED_DETAILS_IN_SOURCE'

    for row in [*news, *timeline]:
        key = row.get('key')
        targets = [(target, 'exact_canvas_assignment_link') for target in links.get(key, [])]
        # Stable assignment change identity; titles and course labels never join.
        if key in assignments and row.get('kind') == 'assignments' and key in sources:
            match = KEY.fullmatch(key)
            if row.get('scope') == match[1] and str(row.get('object_id')) == match[4]:
                targets = [(key, 'exact_assignment_identity')]
        row['related_tasks'] = [dict(key=target, title=assignments[target].get('title', ''), source=assignments[target].get('source'), relation=relation) for target, relation in targets]
        row['related_deadlines'] = []
        for target, relation in targets:
            task = assignments[target]
            if not task.get('source_due_at'):
                continue
            fields = ('key', 'title', 'course', 'source', 'source_due', 'source_due_at', 'source_due_basis', 'source_due_basis_label', 'recorded_source_due_at', 'personal_due', 'deadline_authoritative', 'deadline_applicability', 'task_lane')
            date = {field: task.get(field) for field in fields}
            date.update(relation=relation, related_source_due_at=task['source_due_at'], due_epoch=task.get('source_due'), due_at=task['source_due_at'], due_basis=task.get('source_due_basis'), due_basis_label=task.get('source_due_basis_label'))
            row['related_deadlines'].append(date)
