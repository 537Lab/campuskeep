"""RC5.3.1 adapter regressions; synthetic data and mocked credentials/transport."""
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import ai_organizer as ai
from sync import Store as SourceStore
from workbench_store import Store
import ai_pdf

try:
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
except ImportError:
    PdfWriter = None


def synthetic_pdf(texts):
    """Small real PDF with independently extractable text on each page."""
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=300, height=200)
        if text:
            font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                                     NameObject('/Subtype'): NameObject('/Type1'),
                                     NameObject('/BaseFont'): NameObject('/Helvetica')})
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):
                DictionaryObject({NameObject('/F1'): writer._add_object(font)})})
            stream = DecodedStreamObject()
            escaped = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
            stream.set_data(('BT /F1 12 Tf 10 100 Td (' + escaped + ') Tj ET').encode('ascii'))
            page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def catalog_for(data, scope='course_1'):
    class Verified:
        signature = (1, 1, 1, len(data))
        def __init__(self): self.stream = io.BytesIO(data)
        def unchanged(self): return True
        def __enter__(self): return self
        def __exit__(self, *args): self.stream.close()

    class Catalog:
        entries = [{'key': 'a' * 64, 'scope': scope, 'name': 'Requirements.pdf',
                    'filename': 'Requirements.pdf', 'status': 'AVAILABLE'}]
        def __init__(self, *args): pass
        def open_verified(self, key):
            if key != 'a' * 64: raise AssertionError('unexpected file')
            return Verified()
    return Catalog


def completion(content, finish_reason='stop', **message_fields):
    return {'choices': [{'finish_reason': finish_reason,
                         'message': dict(content=content, **message_fields)}]}


class CompletionParsing(unittest.TestCase):
    def test_accepts_json_string_and_fenced_json(self):
        expected = {'summary': [], 'uncertain': []}
        for content in (json.dumps(expected), '```json\n' + json.dumps(expected) + '\n```'):
            with self.subTest(content=content):
                self.assertEqual(ai.parse_completion(completion(content)), expected)

    def test_accepts_text_content_parts_in_original_order(self):
        parts = [{'type': 'text', 'text': '{"summary":'},
                 {'type': 'text', 'text': '[],"uncertain":[]}'}]
        self.assertEqual(ai.parse_completion(completion(parts)), {'summary': [], 'uncertain': []})

    def test_truncation_is_rejected_even_if_json_is_complete(self):
        with self.assertRaisesRegex(ValueError, '^ai_output_truncated$'):
            ai.parse_completion(completion('{"summary":[]}', 'length'))

    def test_refusal_is_rejected_even_with_parseable_content(self):
        with self.assertRaisesRegex(ValueError, '^ai_refused$'):
            ai.parse_completion(completion('{"summary":[]}', refusal='Cannot assist.'))

    def test_invalid_envelopes_and_non_json_have_stable_error(self):
        bad = (None, {}, {'choices': []}, {'choices': [None]},
               {'choices': [{'message': {}}]}, completion(None),
               completion('not JSON'), completion([{'type': 'image_url', 'image_url': {}}]))
        for value in bad:
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, '^ai_invalid_result$'):
                ai.parse_completion(value)


class AdapterRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wb = type('Workbench', (), {})()
        self.wb.root = self.root
        self.wb.lock = threading.RLock()
        self.wb.store = Store(self.root)
        self.source_store = SourceStore(self.root)
        self.key = 'course_1/announcements/2'
        self.source_store.ingest('course_1', 'announcements', [{
            'id': 2, 'title': 'Registration',
            'message': '<p>Please register by October 30, 2026.</p>',
            'html_url': 'https://canvas.example.invalid/courses/1/discussion_topics/2',
        }], 'synthetic-rc531')
        self.organizer = ai.Organizer(self.wb)
        self.organizer.save({'action': 'ai_settings', 'enabled': True,
                             'provider': 'compatible', 'model': 'selected-model',
                             'base_url': 'https://api.example.invalid/v1'})
        self.result = {k: [] for k in ai.SECTIONS['announcements']}
        self.result.update(summary=[{'text': '请完成报名', 'quote': 'Please register by October 30, 2026.'}],
                           uncertain=[])
        self.secret = patch('keychain_setup.read', return_value='synthetic-not-a-real-key')
        self.secret.start()

    def tearDown(self):
        self.secret.stop()
        self.source_store.db.close()
        self.temp.cleanup()

    def summarize(self, **extra):
        body = dict(action='ai_summarize', key=self.key, consent=True, **extra)
        if 'preview_id' not in body:
            body['preview_id'] = self.organizer.preview(dict(action='ai_preview', key=self.key, pdfs=body.get('pdfs', [])))['ai_preview']['id']
        return self.organizer.summarize(body)

    def test_ready_cache_reuses_without_request_but_explicit_retry_regenerates(self):
        changed = copy.deepcopy(self.result)
        changed['summary'][0]['text'] = '请在老师给出的日期前报名'
        with patch.object(ai, 'request_json', side_effect=[completion(json.dumps(self.result)),
                                                         completion(json.dumps(changed))]) as transport:
            first = self.summarize()
            self.assertFalse(first['cache_hit'])
            self.assertTrue(self.summarize()['cache_hit'])
            refreshed = self.summarize(retry=True)
            self.assertFalse(refreshed['cache_hit'])
            self.assertEqual(refreshed['ai_summary']['result']['summary'][0]['text'], changed['summary'][0]['text'])
            self.assertEqual(refreshed['ai_summary']['result']['summary'][0]['quote'], changed['summary'][0]['quote'])
            self.assertEqual(transport.call_count, 2)

    def test_refresh_failure_preserves_ready_result_and_exposes_safe_error(self):
        with patch.object(ai, 'request_json', side_effect=[completion(json.dumps(self.result)),
                                                         ValueError('ai_timeout')]) as transport:
            previous = self.summarize()['ai_summary']
            failed = self.summarize(retry=True)
            self.assertFalse(failed['ok'])
            self.assertEqual(failed['ai_summary']['status'], 'ready')
            self.assertEqual(failed['ai_summary']['result'], previous['result'])
            self.assertEqual(failed['ai_summary']['refresh_error'], 'ai_timeout')
            self.assertEqual(self.organizer.cached(self.key)['result'], previous['result'])
            self.summarize()
            self.assertEqual(transport.call_count, 2)

    def test_selected_model_missing_fails_connection_test(self):
        with patch.object(ai, 'request_json', return_value={'data': [{'id': 'other-model'}]}):
            tested = self.organizer.test({'action': 'ai_test', 'consent': True})
        self.assertFalse(tested['ok'])
        self.assertEqual(tested['ai_settings']['connection']['status'], 'failed')
        self.assertEqual(tested['ai_settings']['connection']['message'], 'ai_model_unavailable')

    def test_selected_model_checked_before_display_list_is_truncated(self):
        models = [{'id': 'model-' + str(i)} for i in range(110)] + [{'id': 'selected-model'}]
        with patch.object(ai, 'request_json', return_value={'data': models}) as transport:
            tested = self.organizer.test({'action': 'ai_test', 'consent': True})
        self.assertTrue(tested['ok'])
        self.assertEqual(tested['ai_settings']['connection']['status'], 'connected')
        self.assertLessEqual(len(tested['ai_settings']['connection']['models']), 100)
        self.assertEqual(transport.call_args.args[1], '/models')
        self.assertEqual(transport.call_count, 1)

    def test_preview_is_local_and_source_change_blocks_confirmed_request(self):
        with patch('keychain_setup.read', side_effect=AssertionError('preview read key')), \
             patch.object(ai, 'request_json', side_effect=AssertionError('preview requested network')) as transport:
            preview = self.organizer.preview({'action': 'ai_preview', 'key': self.key, 'pdfs': []})['ai_preview']
            self.assertEqual(preview['model'], 'selected-model')
            self.assertIn('Please register', preview['canvas_body'])
            self.assertEqual(preview['documents'], [])
            self.source_store.ingest('course_1', 'announcements', [{
                'id': 2, 'title': 'Registration changed', 'message': '<p>Changed source.</p>',
            }], 'synthetic-rc531-change')
            with self.assertRaisesRegex(ValueError, '^ai_preview_changed$'):
                self.summarize(preview_id=preview['id'])
            transport.assert_not_called()

    @unittest.skipUnless(PdfWriter is not None, 'pypdf required; run with bundled workspace Python')
    def test_pdf_preview_lists_real_pages_and_changed_range_requires_new_confirmation(self):
        key = 'course_1/assignments/3'
        self.source_store.ingest('course_1', 'assignments', [{
            'id': 3, 'name': 'Lab', 'description': '<p>Read Requirements.pdf.</p>',
        }], 'synthetic-rc531-pdf')
        pdfs = [{'key': 'a' * 64, 'start': 1, 'end': 1}]
        with patch.object(ai_pdf, 'Catalog', catalog_for(synthetic_pdf(['Submit report.pdf.', 'Use at most 2 pages.']))), \
             patch('keychain_setup.read', side_effect=AssertionError('preview read key')), \
             patch.object(ai, 'request_json', side_effect=AssertionError('preview requested network')) as transport:
            preview = self.organizer.preview({'action': 'ai_preview', 'key': key, 'pdfs': pdfs})['ai_preview']
            self.assertEqual(preview['documents'][0]['pages_read'], 1)
            self.assertEqual(preview['documents'][0]['total_pages'], 2)
            self.assertTrue(preview['documents'][0]['truncated'])
            self.assertIn('Submit report.pdf.', preview['documents'][0]['pages'][0]['text'])
            with self.assertRaisesRegex(ValueError, '^ai_preview_changed$'):
                self.organizer.summarize({'action': 'ai_summarize', 'key': key, 'consent': True,
                                         'pdfs': [{'key': 'a' * 64, 'start': 2, 'end': 2}],
                                         'preview_id': preview['id']})
            transport.assert_not_called()


class PDFSelection(unittest.TestCase):
    def test_selection_rejects_ambiguous_or_excessive_input(self):
        good = {'key': 'a' * 64, 'start': 1, 'end': 2}
        bad = (None, {}, [good, good], [{'key': 'bad'}],
               [dict(good, start=True)], [dict(good, start=0)], [dict(good, end=0)],
               [dict(good, path='/tmp/untrusted.pdf')],
               [{'key': format(i, '064x')} for i in range(ai_pdf.MAX_FILES + 1)])
        for selected in bad:
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, '^ai_pdf_selection_invalid$'):
                ai_pdf.selection(selected)
        self.assertEqual(ai_pdf.selection([good]), [good])


@unittest.skipUnless(PdfWriter is not None, 'pypdf required; run with bundled workspace Python')
class PDFEvidence(unittest.TestCase):
    def setUp(self):
        self.item = {'key': 'course_1/assignments/3', 'kind': 'assignments',
                     'source': {'title': 'Lab', 'body': 'Read Requirements.pdf.'},
                     'source_hash': 'b' * 64}
        self.selection = [{'key': 'a' * 64, 'start': 1, 'end': 2}]

    def enrich(self, data, selected=None, scope='course_1'):
        with patch.object(ai_pdf, 'Catalog', catalog_for(data, scope)):
            return ai_pdf.enrich(self.item, Path('/synthetic'), 'https://canvas.example.invalid',
                                 selected if selected is not None else self.selection)

    def test_real_pdf_text_retains_page_numbers_and_exact_evidence(self):
        item = self.enrich(synthetic_pdf(['Submit report.pdf.', 'Use at most 2 pages.']))
        self.assertEqual(item['documents'][0]['pages_read'], 2)
        self.assertEqual([p['page'] for p in item['documents'][0]['pages']], [1, 2])
        self.assertFalse(item['documents'][0]['truncated'])
        self.assertEqual(item['evidence'][2]['id'], 'pdf1:p1')
        self.assertIn('Submit report.pdf.', item['evidence'][2]['text'])
        self.assertNotEqual(item['source_hash'], self.item['source_hash'])

    def test_blank_pdf_explicitly_requires_ocr(self):
        with self.assertRaisesRegex(ValueError, '^ai_pdf_ocr_required$'):
            self.enrich(synthetic_pdf(['']), [{'key': 'a' * 64, 'start': 1, 'end': 1}])

    def test_invalid_range_and_page_budget_fail_without_partial_result(self):
        data = synthetic_pdf(['One page.'])
        for selected in ([{'key': 'a' * 64, 'start': 2, 'end': 2}],
                         [{'key': 'a' * 64, 'start': 1, 'end': 2}]):
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, '^ai_pdf_page_limit$'):
                self.enrich(data, selected)
        with self.assertRaisesRegex(ValueError, '^ai_pdf_page_limit$'):
            self.enrich(synthetic_pdf(['Page.'] * (ai_pdf.MAX_PAGES + 1)),
                        [{'key': 'a' * 64, 'start': 1, 'end': ai_pdf.MAX_PAGES + 1}])

    def test_cross_course_file_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '^ai_pdf_selection_invalid$'):
            self.enrich(synthetic_pdf(['Submit report.pdf.']), scope='course_2')

    def test_quote_cannot_be_attributed_to_a_different_page(self):
        item = self.enrich(synthetic_pdf(['Submit report.pdf.', 'Use at most 2 pages.']))
        result = {k: [] for k in ai.SECTIONS['assignments']}
        result.update(uncertain=[], deliverables=[{'text': '提交 report.pdf',
                                                  'quote': 'Submit report.pdf.', 'source': 'pdf1:p2'}])
        with self.assertRaisesRegex(ValueError, '^ai_unsupported_evidence$'):
            ai.validate(result, item)
        result['deliverables'][0]['source'] = 'pdf1:p1'
        validated = ai.validate(result, item)
        self.assertIn('第 1 页', validated['deliverables'][0]['evidence_label'])


if __name__ == '__main__':
    unittest.main()
