"""Meaningful boundaries of local page-bound requirements; synthetic sources only."""
import copy
import io
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from assignment_intelligence import analyze, modality, deadline_checks, Intelligence
from test_rc531_ai import synthetic_pdf, catalog_for
from workbench_store import Store


def rows(value):
    return [r for g in value['groups'] for r in g['items']]


class LayoutEvidence(unittest.TestCase):
    def test_choice_stays_one_obligation_with_common_output(self):
        pages = [{'page': 1, 'text': 'Instructions\n• Submit a single PDF with a code package, or a Jupyter notebook with executed outputs. Include required outputs.\n• Do not submit input datasets.\nQuestion 1 Example\n(a) Explain the result.'}]
        result = analyze(pages)
        found = rows(result)
        self.assertEqual(len(found), 3)
        self.assertTrue(found[0]['choice'])
        self.assertIn('Include required outputs.', found[0]['text'])
        self.assertEqual(found[0]['filenames'], [])
        self.assertFalse(found[1]['choice'])
        for r in found:
            for e in r['evidence']:
                self.assertEqual(pages[e['page']-1]['text'][e['start']:e['end']], e['quote'])

    def test_file_names_and_conditional_code_are_not_conflated(self):
        found = rows(analyze([{'page': 1, 'text': 'Submission. Submit result.json and explanation.md, plus your own code only if used. No extra audit or scan is required.'}]))
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]['choice'])
        self.assertTrue(found[0]['conditional_clauses'])
        self.assertEqual(found[0]['filenames'], ['result.json', 'explanation.md'])
        self.assertIn('only if used', found[0]['text'])

    def test_modality_uses_explicit_grammar_not_topic_keywords(self):
        self.assertEqual(modality('• Optional: add a diagram.'), 'optional')
        self.assertEqual(modality('• If you use code, submit it.'), 'conditional')
        self.assertEqual(modality('• We recommend checking the results.'), 'advice')
        self.assertEqual(modality('(d) (5 marks) For each user, compute a result.'), 'required')
        self.assertEqual(modality('• Explain why an optional route can fail.'), 'required')

    def test_cross_page_part_and_nested_options_keep_restrictions(self):
        pages = [{'page': 1, 'text': 'Question 1 Model\n(a) Choose one data option:\n• Full data.\n• Subset.\nUse seed 42.'}, {'page': 2, 'text': 'Do not substitute a different metric.\n(b) Submit the evaluated results.'}]
        found = rows(analyze(pages))
        self.assertEqual(len(found), 2)
        self.assertEqual([e['page'] for e in found[0]['evidence']], [1, 2])
        self.assertIn('Do not substitute', found[0]['text'])
        self.assertIn('Subset.', found[0]['text'])

    def test_unrecognized_prose_never_becomes_deliverable(self):
        value = analyze([{'page': 1, 'text': 'The diagram shows code and a notebook. The date 2026-09-15 is a data example.'}])
        self.assertEqual(rows(value), [])
        self.assertEqual(value['dates'], [])

    def test_only_explicit_due_is_compared_never_written_to_task(self):
        value = analyze([{'page': 1, 'text': 'Instructions\nDue: Wednesday, October 28, 2026, at 11:59 pm.\n• Write an answer.'}])
        task = {'source_due_at': '2026-10-29T15:59:00Z'}
        before = copy.deepcopy(task)
        with patch('settings.timezone', return_value=__import__('datetime').timezone.utc):
            check = deadline_checks(value['dates'], task)
        self.assertEqual(check[0]['comparison'], 'different')
        self.assertEqual(check[0]['timezone'], 'unconfirmed')
        self.assertEqual(task, before)
        self.assertEqual(deadline_checks(value['dates'], {'canvas_due_state':'none'})[0]['comparison'], 'canvas_no_due')


class CompleteVerifiedPDF(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.wb = type('WB', (), {})()
        self.wb.root = self.root
        self.wb.store = Store(self.root)
        self.wb.lock = threading.RLock()
        self.engine = Intelligence(self.wb)
    def tearDown(self): self.temp.cleanup()

    def catalog(self, texts):
        catalog = catalog_for(synthetic_pdf(texts))()
        catalog.entries[0].update(file_id='7', version='v1')
        return catalog

    def test_all_pages_read_and_validated_bytes_reuse_results(self):
        c = self.catalog(['Instructions\nSubmit answer.pdf.'] + ['Question %d Example\n(a) Explain result.' % i for i in range(1, 5)])
        first = self.engine.document(c, c.entries[0])
        self.assertEqual(first['pages_read'], 5)
        self.assertEqual(first['total_pages'], 5)
        self.assertEqual(first['status'], 'COMPLETE_TEXT')
        with patch('study_portal.pdf_pages', side_effect=AssertionError('should reuse')):
            again = self.engine.document(c, c.entries[0])
        self.assertEqual(first, again)
        again['pages'].clear()
        self.assertEqual(len(first['pages']), 5)

    def test_empty_page_cannot_be_claimed_complete_text(self):
        c = self.catalog(['Submit an answer.', ''])
        value = self.engine.document(c, c.entries[0])
        self.assertEqual(value['status'], 'PARTIAL_TEXT')
        self.assertEqual(value['empty_pages'], [2])

    def test_hash_and_version_change_break_reuse(self):
        c = self.catalog(['Instructions\nSubmit old.pdf.'])
        before = self.engine.document(c, c.entries[0])
        newer = self.catalog(['Instructions\nSubmit new.pdf.'])
        newer.entries[0]['version'] = 'v2'
        after = self.engine.document(newer, newer.entries[0])
        self.assertNotEqual(before['content_hash'], after['content_hash'])
        self.assertIn('new.pdf', after['groups'][0]['items'][0]['text'])

    def test_review_is_hash_bound_separate_from_progress_and_submission(self):
        c = self.catalog(['Instructions\nSubmit answer.pdf.'])
        task = {'key':'course_1/assignments/2', 'kind':'canvas', 'status':'doing', 'canvas_status':{'state':'unsubmitted'}, 'local_files':{'entries':c.entries}}
        view = {'tasks':[task], 'desktop_sync':{'origin':'https://canvas.example.invalid'}}
        with patch('assignment_intelligence.Catalog', return_value=c):
            self.engine.project(view)
            d = task['work_entry']['intelligence']['documents'][0]
            r = d['groups'][0]['items'][0]
            self.wb.overview = lambda: view
            body = {'key':task['key'], 'file_key':d['file_key'], 'content_hash':d['content_hash'], 'item_id':r['id'], 'decision':'confirmed'}
            self.engine.action(body)
            self.assertEqual(task['status'], 'doing')
            self.assertEqual(task['canvas_status']['state'], 'unsubmitted')
            body['content_hash'] = 'changed'
            with self.assertRaisesRegex(ValueError, 'requirements_source_changed'): self.engine.action(body)
            # A version update requires recheck; old review does not migrate.
            newer = self.catalog(['Instructions\nSubmit revised.pdf.'])
            newer.entries[0]['version'] = 'v2'
            task['local_files']['entries'] = newer.entries
            with patch('assignment_intelligence.Catalog', return_value=newer): self.engine.project(view)
            newdoc = task['work_entry']['intelligence']['documents'][0]
            self.assertTrue(newdoc['version_changed'])
            self.assertIsNone(newdoc['groups'][0]['items'][0]['review'])
            self.engine.action({'key':task['key'], 'file_key':newdoc['file_key'], 'content_hash':newdoc['content_hash'], 'decision':'recheck'})
            with patch('assignment_intelligence.Catalog', return_value=newer): self.engine.project(view)
            self.assertFalse(task['work_entry']['intelligence']['documents'][0]['version_changed'])

if __name__ == '__main__': unittest.main()
