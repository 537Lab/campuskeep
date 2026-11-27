"""Synthetic source-chain gap reproductions, never account acceptance."""
import copy
import io
import json
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'src'),
                str(Path(__file__).resolve().parent)]
import sync
import study_portal
import test_deadline_applicability as baseline


class Response(io.BytesIO):
    def __init__(self, body, link=''):
        super().__init__(json.dumps(body).encode())
        self.headers = {'Link': link}


class AdjustedDateSourceChain(unittest.TestCase):
    def setUp(self):
        self.h = baseline.DeadlineApplicability()
        self.h.setUp()
        self.addCleanup(self.h.tearDown)

    def assert_unknown(self, row):
        self.assertEqual(row['deadline_applicability'], 'UNKNOWN')
        self.assertFalse(row['deadline_authoritative'])
        self.assertEqual(row['bucket'], 'review')

    def api(self, responses):
        api = sync.API.__new__(sync.API)
        api.base = 'https://canvas.example'
        api.check_budget = lambda: None
        urls = []
        def request(url):
            urls.append(url)
            value = responses.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        api.request = request
        return api, urls

    def test_exact_assignment_construction_and_detail_is_not_task_source(self):
        calls = []
        job = sync.Sync.__new__(sync.Sync)
        job.enrollments = None
        job.metadata_only = True
        job.fetch = lambda scope, kind, path, params=None: calls.append((scope, kind, path, params)) or ([{'id': 2}] if kind == 'assignments' else [])
        job.pages = lambda *args: None
        job.discussions = lambda *args: None
        job.s = self.h.source
        with patch.object(sync, 'now', return_value=self.h.run):
            job.course({'id': 42})
        listing = next(c for c in calls if c[1] == 'assignments')
        detail = next(c for c in calls if c[1] == 'assignment_2')
        self.assertEqual(listing[2:], ('courses/42/assignments', {'include[]': ['submission', 'assignment_visibility', 'overrides']}))
        self.assertEqual(detail[2:], ('courses/42/assignments/2', {'include[]': ['submission', 'assignment_visibility']}))
        self.h.source.ingest('course_42', 'assignment_2', dict(self.h.assignment, due_at='2035-04-01T00:00:00Z'), self.h.run)
        _, item, row = self.h.build()
        self.assertEqual(item['due_at'], self.h.assignment['due_at'])
        self.assert_unknown(row)

    def test_default_mode_inference_has_no_persisted_receipt(self):
        api, urls = self.api([Response([{'id': 2}])])
        self.assertEqual(api.get('courses/42/assignments', {'include[]': ['submission', 'overrides']}), [{'id': 2}])
        query = parse_qs(urlsplit(urls[0]).query)
        self.assertEqual(query['per_page'], ['100'])
        self.assertEqual(query['include[]'], ['submission', 'overrides'])
        self.assertNotIn('override_assignment_dates', query)
        columns = {r[1] for r in self.h.source.db.execute('PRAGMA table_info(observations)')}
        self.assertEqual(columns, {'run', 'scope', 'kind', 'snapshot_hash'})

    def test_opaque_next_page_preserved_and_merged_snapshot_loses_page_envelopes(self):
        nxt = 'https://canvas.example/api/v1/courses/42/assignments?cursor=opaque'
        api, urls = self.api([Response([{'id': 2}], '<'+nxt+'>; rel="next"'), Response([{'id': 3}])])
        body = api.get('courses/42/assignments')
        self.assertEqual(urls[1], nxt)
        self.h.source.ingest('course_42', 'assignments', body, self.h.run)
        sha = self.h.source.db.execute('SELECT snapshot_hash FROM observations WHERE run=? AND scope=? AND kind=?', (self.h.run, 'course_42', 'assignments')).fetchone()[0]
        raw = (self.h.root/'raw/course_42/assignments'/ (sha+'.json')).read_text()
        self.assertEqual(json.loads(raw), [{'id': 2}, {'id': 3}])
        self.assertNotIn('cursor', raw)

    def test_later_page_failure_never_commits_partial_response(self):
        nxt = 'https://canvas.example/api/v1/courses/42/assignments?cursor=opaque'
        api, _ = self.api([Response([{'id': 999}], '<'+nxt+'>; rel="next"'), sync.Failure('HTTP_403')])
        job = sync.Sync({}, api, self.h.source)
        before = self.h.source.objects('course_42', 'assignments')
        with patch.object(sync, 'ensure_awake', return_value=None), patch.object(job, 'progress'), patch.object(job, 'discover_referenced_files'):
            self.assertIsNone(job.fetch('course_42', 'assignments', 'courses/42/assignments'))
        self.assertEqual(self.h.source.objects('course_42', 'assignments'), before)
        self.assertEqual(self.h.source.db.execute('SELECT status FROM endpoints WHERE scope=? AND name=?', ('course_42', 'assignments')).fetchone()[0], 'HTTP_403')

    def test_sanitized_snapshot_hash_and_normalized_body_join(self):
        self.h.assignment.update(course_id=42, access_token='synthetic-secret', due_at='2035-04-01T00:00:00-04:00', unlock_at='2035-03-01T00:00:00Z', lock_at='2035-04-02T00:00:00Z')
        self.h.build()
        sha = self.h.source.db.execute('SELECT snapshot_hash FROM observations WHERE run=? AND scope=? AND kind=?', (self.h.run, 'course_42', 'assignments')).fetchone()[0]
        raw = (self.h.root/'raw/course_42/assignments'/ (sha+'.json')).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
        stored, objhash, seen = self.h.source.db.execute('SELECT body,hash,last_seen FROM objects WHERE scope=? AND kind=? AND id=?', ('course_42', 'assignments', '2')).fetchone()
        self.assertEqual(json.loads(raw)[0], json.loads(stored))
        self.assertEqual(hashlib.sha256(stored.encode()).hexdigest(), objhash)
        self.assertEqual(seen, self.h.run)
        self.assertEqual(json.loads(stored)['access_token'], '[REDACTED]')
        self.assertEqual(json.loads(stored)['due_at'], '2035-04-01T00:00:00-04:00')
        self.assertEqual(json.loads(stored)['lock_at'], '2035-04-02T00:00:00Z')

    def test_profile_swap_not_bound_to_assignment_consumer(self):
        for uid in (901, 902):
            self.h.source.ingest('account', 'profile', {'id': uid}, self.h.run)
            self.h.source.endpoint('account', 'profile', 'ok', self.h.run)
            _, item, row = self.h.build()
            self.assertNotIn('request_principal_id', item)
            self.assertEqual(row['source_trust'], 'CURRENT')
            self.assert_unknown(row)

    def test_missing_null_distinct_in_source_index_and_task(self):
        for present in (True, False):
            self.h.assignment.pop('due_at', None)
            if present:
                self.h.assignment['due_at'] = None
            _, item, row = self.h.build()
            self.assertEqual('due_at' in self.h.source.objects('course_42', 'assignments')[0], present)
            self.assertIn('due_at', item)
            self.assertIsNone(item['due_at'])
            self.assertEqual(item['due_at_state'],'PRESENT_NULL' if present else 'MISSING')
            self.assertEqual(row['due_at_state'],'PRESENT_NULL' if present else 'MISSING')
            self.assertIsNone(row['source_due'])
            self.assert_unknown(row)

    def test_missing_raw_snapshot_not_checked_by_current_date_consumer(self):
        _, _, row = self.h.build()
        self.assertEqual(row['source_trust'], 'CURRENT')
        for p in (self.h.root/'raw/course_42/assignments').glob('*.json'):
            p.unlink()
        study_portal.build(self.h.root)
        row = self.h.store.tasks()[0]
        self.assertEqual(row['source_trust'], 'CURRENT')
        self.assert_unknown(row)

    def test_injected_receipt_and_date_cannot_promote_adjusted_authority(self):
        index, item, _ = self.h.build()
        item.update(due_at='2035-04-01T00:00:00Z', request_principal_id=901,
                    override_assignment_dates=True, deadline_authoritative=True,
                    deadline_applicability='VERIFIED')
        (self.h.root/'assistant_shared/STUDY_INDEX.json').write_text(json.dumps(index))
        row = self.h.store.tasks()[0]
        self.assertEqual(row['source_trust'], 'CURRENT')
        self.assert_unknown(row)
        self.assertIn('有效个人 DDL 已确认: False', self.h.store.export_tasks().read_text())


if __name__ == '__main__':
    unittest.main()
