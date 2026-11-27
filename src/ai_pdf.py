"""Local, page-bound PDF input using the existing verified Catalog stream.

No download, OCR, credentials or network. A partial range is explicit input,
never a claim that the entire document was read.
"""
import hashlib
import io
import json
import re
from local_files import Catalog

MAX_FILES = 4
MAX_PAGES = 60
MAX_CHARACTERS = 60000
MAX_BYTES = 25 * 1024 * 1024


def selection(value):
    if not isinstance(value, list) or len(value) > MAX_FILES:
        raise ValueError('ai_pdf_selection_invalid')
    result = []
    for row in value:
        if (not isinstance(row, dict) or set(row) - {'key', 'start', 'end'}
                or not isinstance(row.get('key'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', row['key'])
                or type(row.get('start', 1)) is not int or row.get('start', 1) < 1
                or row.get('end') is not None and (type(row['end']) is not int or row['end'] < row.get('start', 1))):
            raise ValueError('ai_pdf_selection_invalid')
        result.append({'key': row['key'], 'start': row.get('start', 1), 'end': row.get('end')})
    if len({r['key'] for r in result}) != len(result):
        raise ValueError('ai_pdf_selection_invalid')
    return sorted(result, key=lambda r: r['key'])


def enrich(item, root, origin, pdfs):
    chosen = selection(pdfs)
    item = dict(item, documents=[], selection=[], evidence=[
        {'id': 'canvas', 'label': 'Canvas 正文', 'text': item['source']['body']},
        {'id': 'title', 'label': 'Canvas 标题', 'text': item['source']['title']}])
    if not chosen:
        return item
    if item['kind'] != 'assignments':
        raise ValueError('ai_pdf_selection_invalid')
    catalog = Catalog(root, origin)
    entries = {r['key']: r for r in catalog.entries}
    budget = MAX_CHARACTERS - sum(len(r['text']) for r in item['evidence'])
    read_pages = 0
    identities = set()
    for index, requested in enumerate(chosen, 1):
        entry = entries.get(requested['key'])
        if (not entry or entry['scope'] != item['key'].split('/')[0]
                or not entry['name'].lower().endswith('.pdf') and not entry['filename'].lower().endswith('.pdf')):
            raise ValueError('ai_pdf_selection_invalid')
        if entry['status'] != 'AVAILABLE':
            raise ValueError('ai_pdf_not_downloaded')
        identity = (entry['scope'], entry.get('file_id'), entry.get('version'))
        if all(identity):
            if identity in identities:
                raise ValueError('ai_pdf_selection_invalid')
            identities.add(identity)
        try:
            from pypdf import PdfReader
            with catalog.open_verified(entry['key']) as verified:
                if verified.signature[3] > MAX_BYTES:
                    raise ValueError('ai_pdf_too_large')
                data = verified.stream.read(MAX_BYTES + 1)
                if not verified.unchanged() or not data.startswith(b'%PDF-'):
                    raise ValueError('ai_pdf_changed')
            reader = PdfReader(io.BytesIO(data), strict=False)
            if reader.is_encrypted:
                raise ValueError('ai_pdf_encrypted')
            total = len(reader.pages)
            start = requested['start']
            end = requested['end'] if requested['end'] is not None else min(total, start + MAX_PAGES - 1)
            if start > total or end > total or end - start + 1 + read_pages > MAX_PAGES:
                raise ValueError('ai_pdf_page_limit')
            pages = []
            for number in range(start, end + 1):
                text = reader.pages[number - 1].extract_text() or ''
                # Keep paragraph/newline structure and exact strings used for evidence.
                text = text.replace('\x00', '').strip()
                if len(text) > budget:
                    raise ValueError('ai_pdf_text_limit')
                budget -= len(text)
                pages.append({'page': number, 'text': text})
                item['evidence'].append({'id': f'pdf{index}:p{number}',
                                         'label': entry['name'] + ' · 文件 ' + str(entry.get('file_id') or index) + ' · 第 ' + str(number) + ' 页', 'text': text})
            if not any(p['text'] for p in pages):
                raise ValueError('ai_pdf_ocr_required')
            read_pages += len(pages)
            normalized = {'key': entry['key'], 'start': start, 'end': end}
            item['selection'].append(normalized)
            item['documents'].append(dict(normalized, name=entry['name'], total_pages=total,
                file_id=entry.get('file_id'),course=entry.get('course'),folder_path=entry.get('folder_path'),
                pages_read=len(pages), empty_pages=[p['page'] for p in pages if not p['text']],
                truncated=start != 1 or end != total, pages=pages,
                content_hash=hashlib.sha256(data).hexdigest()))
        except ValueError as error:
            if str(error).startswith('ai_pdf_'):
                raise
            raise ValueError('ai_pdf_extract_failed') from None
        except Exception:
            raise ValueError('ai_pdf_extract_failed') from None
    binding = [item['source_hash'], [(d['key'], d['content_hash'], d['start'], d['end']) for d in item['documents']]]
    item['source_hash'] = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    return item
