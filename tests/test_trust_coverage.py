"""Synthetic endpoint, personal progress and wake audit; no network or credentials."""
import copy
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from trust_coverage import coverage
from test_source_freshness import fixture
from sync import Store as SyncStore, due, mark_attempt
from workbench_store import Store
from power_state import PowerGuard, Deferred
import study_portal


class Coverage(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime.now(dt.timezone.utc)
        self.stamp = self.now.isoformat()
        self.generation = {'id': 'generation', 'verified': True, 'status': 'success_with_limits'}
        self.row = {'scope': 'course_42', 'endpoint': 'assignments', 'status': 'ok',
                    'checked': self.stamp, 'last_success': self.stamp,
                    'source_confirmation': {'status': 'current', 'confirmed_in_generation': True,
                                            'source_generation_id': 'generation', 'endpoint': 'assignments',
                                            'observation_at': self.stamp, 'checked': self.stamp, 'last_success': self.stamp}}

    def status(self, row, generation=None):
        return coverage([row], generation or self.generation, self.now)['rows'][0]['coverage_status']

    def test_success_with_limits_retains_endpoint_specific_ok(self):
        bad = dict(self.row, endpoint='rubrics', status='HTTP_403')
        out = coverage([self.row, bad], self.generation, self.now)
        self.assertEqual(out['counts']['OK'], 1)
        self.assertEqual(out['counts']['UNAVAILABLE'], 1)
        self.assertIn('具体拒绝原因', out['note'])

    def test_partial_generation_is_not_current_authority(self):
        self.assertEqual(self.status(self.row, dict(self.generation, status='partial_failure')), 'PARTIAL')

    def test_failed_latest_generation_and_legacy_index_are_unknown(self):
        self.assertEqual(self.status(self.row, {'verified': False}), 'UNKNOWN')
        self.assertEqual(self.status(dict(self.row, source_confirmation={})), 'UNKNOWN')
        self.assertEqual(self.status(self.row, dict(self.generation, id='new-generation')), 'UNKNOWN')

    def test_inconsistent_success_times_never_claim_ok(self):
        old = (self.now - dt.timedelta(hours=2)).isoformat()
        self.assertEqual(self.status(dict(self.row, checked=old)), 'UNKNOWN')
        changed = dict(self.row['source_confirmation'], observation_at=old)
        self.assertEqual(self.status(dict(self.row, source_confirmation=changed)), 'UNKNOWN')
        changed = dict(self.row['source_confirmation'], endpoint='submission_2')
        self.assertEqual(self.status(dict(self.row, source_confirmation=changed)), 'UNKNOWN')

    def test_malformed_fields_remain_readable_and_unknown(self):
        for value in (['bad'], 'bad', 3, None):
            self.assertEqual(self.status(dict(self.row, source_confirmation=value)), 'UNKNOWN')
        self.assertEqual(coverage([self.row], [], self.now)['counts']['UNKNOWN'], 1)
        self.assertEqual(coverage(None, self.generation, self.now)['rows'], [])

    def test_age_is_recomputed_not_trusted_from_index(self):
        old = (self.now - dt.timedelta(hours=7)).isoformat()
        self.assertEqual(self.status(dict(self.row, checked=old, last_success=old)), 'STALE')
        self.assertEqual(self.status(dict(self.row, status='HTTP_404', checked=old)), 'STALE')
        self.assertEqual(self.status(dict(self.row, last_success=None)), 'UNKNOWN')
        self.assertEqual(self.status(dict(self.row, checked='2035-01-01T00:00:00')), 'UNKNOWN')

    def test_network_fault_keeps_cache_qualified(self):
        self.assertEqual(self.status(dict(self.row, status='network_error')), 'PARTIAL')
        self.assertEqual(self.status(dict(self.row, status='network_error', last_success=None)), 'UNKNOWN')
        old = (self.now - dt.timedelta(hours=48)).isoformat()
        self.assertEqual(self.status(dict(self.row, status='network_error', last_success=old)), 'STALE')

    def test_mixed_feature_summary_is_partial_not_complete(self):
        out = coverage([self.row, dict(self.row, endpoint='submission_2', status='HTTP_404')], self.generation, self.now)
        self.assertEqual(out['features'][0]['status'], 'PARTIAL')
        self.assertEqual(out['features'][0]['observed_endpoints'], 2)
        self.assertFalse(coverage([], self.generation, self.now)['features'])

    def test_all_endpoints_including_submission_rubrics_and_discovery_are_exported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp);stamp = fixture(root)
            db = SyncStore(root)
            db.endpoint('course_42', 'rubrics', 'HTTP_403', stamp)
            db.db.close()
            payload = study_portal.build(root)
            names = {row['endpoint'] for row in payload['source_health']}
            self.assertTrue({'assignments', 'submission_2', 'rubrics'} <= names)
            out = coverage(payload['source_health'], payload['source_generation'])
            statuses = {row['endpoint']: row['coverage_status'] for row in out['rows']}
            self.assertEqual(statuses['submission_2'], 'OK')
            self.assertEqual(statuses['rubrics'], 'UNAVAILABLE')
            result = json.loads((root/'RUN_RESULT.json').read_text())
            result['status'] = 'running'
            (root/'RUN_RESULT.json').write_text(json.dumps(result))
            generation = study_portal.completed_source_generation(root)
            self.assertEqual(coverage(payload['source_health'], generation)['counts']['OK'], 0)

    def test_personal_and_native_completion_preserve_canvas_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp);fixture(root);study_portal.build(root)
            store = Store(root);before = store.tasks()[0]
            self.assertEqual(before['completion_basis'], 'canvas_observation')
            store.edit_task(before['key'], {'status': 'todo'})
            after = store.tasks()[0]
            self.assertEqual(after['completion_basis'], 'local_manual')
            self.assertEqual(after['canvas_submission'], before['canvas_submission'])
            self.assertEqual(after['canvas_submission_value'], 'submitted')
            for name in ('STUDY_INDEX.json',):
                data = json.loads((root/'assistant_shared'/name).read_text())
                data['items'][0]['submission']['workflow_state'] = 'unsubmitted'
                (root/'assistant_shared'/name).write_text(json.dumps(data))
            store.edit_task(before['key'], {'status': 'done'})
            after = store.tasks()[0]
            self.assertEqual(after['canvas_submission_value'], 'unsubmitted')
            self.assertEqual(after['completion_basis'], 'local_manual')
            self.assertIn('勾选不代表 Canvas 提交', store.export_tasks().read_text())


class WakeAudit(unittest.TestCase):
    def test_sleep_resume_discards_connections_and_next_check_allows_open_lid(self):
        wall = iter([0, 100, 101]);mono = iter([0, 1, 2])
        guard = PowerGuard(probe=lambda: 'open', wall=lambda: next(wall), monotonic=lambda: next(mono))
        guard.check()
        with self.assertRaisesRegex(Deferred, 'system_sleep_detected'):guard.check()
        self.assertEqual(guard.check(), 'open')

    def test_closed_lid_defers_and_deferred_retry_is_due_after_open(self):
        guard = PowerGuard(probe=lambda: 'closed')
        with self.assertRaisesRegex(Deferred, 'lid_closed'):guard.check(force=True)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            class Clock(dt.datetime):
                @classmethod
                def now(cls, tz=None):return cls(2026, 10, 5, 12, 0, tzinfo=dt.timezone.utc)
            with patch('sync.dt.datetime', Clock):
                slot, needed = due(root)
                self.assertTrue(needed)
                mark_attempt(root, slot, 'deferred', [], 'lid_closed', run_id='synthetic')
                retry = json.loads((root/'RETRY_STATE.json').read_text())
                self.assertEqual(retry['attempts'], 0)
                self.assertFalse(due(root)[1])
                class Later(Clock):
                    @classmethod
                    def now(cls, tz=None):return cls(2026, 10, 5, 12, 2, tzinfo=dt.timezone.utc)
                with patch('sync.dt.datetime', Later):self.assertTrue(due(root)[1])
