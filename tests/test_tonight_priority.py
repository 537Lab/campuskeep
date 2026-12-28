"""Comprehensive unit, offline /api/state, and CSP/DOM tests for tonight_priority."""
import copy
import datetime as dt
import io
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from sync import BIND_DOWNLOAD, Store as SourceStore, digest, packed
import tonight_priority
import workbench_server

# Fixed reference clock: 2026-12-24T12:00:00Z
NOW_ISO = '2026-12-24T12:00:00Z'
NOW_EPOCH = dt.datetime(2026, 12, 24, 12, 0, 0, tzinfo=dt.timezone.utc).timestamp()

REQUIRED_ITEM_KEYS = {
    'key', 'title', 'course_scope', 'course_name', 'tier', 'tier_label',
    'due_epoch', 'due_at', 'weight', 'submission_state', 'reasons',
    'target_view', 'target_key', 'action_label',
}
FORBIDDEN_EXAM_ASSERTIONS = ('一定影响考试', '必然影响考试', '确定影响考试', '将会影响考试', '必考')


def _fixture_4_courses_20_items():
    courses = [
        {
            'scope': 'course_101',
            'course_code': 'CS101',
            'course_name': '算法导论',
            'exam_authority': [
                {
                    'exam': '期末',
                    'field': 'schedule',
                    'conflict': False,
                    'versions': [{
                        'value': '2026-12-28T09:00:00+08:00 – 2026-12-28T11:00:00+08:00',
                        'source_title': '期末考场安排',
                        'observed_at': '2026-12-20T00:00:00Z',
                    }],
                },
                {
                    'exam': '期末',
                    'field': 'final_weight',
                    'conflict': False,
                    'versions': [{
                        'value': '60%',
                        'source_title': '课程大纲',
                        'observed_at': '2026-12-01T00:00:00Z',
                    }],
                },
                {
                    'exam': '期末',
                    'field': 'location',
                    'conflict': False,
                    'versions': [{
                        'value': 'LT-A',
                        'source_title': '期末考场安排',
                        'observed_at': '2026-12-20T00:00:00Z',
                    }],
                },
            ],
        },
        {
            'scope': 'course_202',
            'course_code': 'MATH202',
            'course_name': '线性代数',
            'exam_authority': [
                {
                    # Conflicting exam rule must NOT be treated as verified
                    'exam': '期末',
                    'field': 'schedule',
                    'conflict': True,
                    'versions': [
                        {'value': '2026-12-26T10:00:00Z', 'source_title': '公告 A', 'observed_at': '2026-12-20T00:00:00Z'},
                        {'value': '2026-12-27T10:00:00Z', 'source_title': '公告 B', 'observed_at': '2026-12-20T00:00:00Z'},
                    ],
                },
            ],
        },
        {
            'scope': 'course_303',
            'course_code': 'PHYS303',
            'course_name': '大学物理',
            'exam_authority': [],
        },
        {
            'scope': 'course_404',
            'course_code': 'ECON404',
            'course_name': '宏观经济学',
            'exam_authority': [],
        },
    ]

    # Exactly 20 task records (including duplicate sync records)
    tasks = [
        # t01: Tier 1, +6h Z, unsubmitted, missing weight
        {
            'key': 'course_101/assignments/1',
            'scope': 'course_101',
            'title': 'CS101 HW1',
            'source_due_at': '2026-12-24T18:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'status': 'todo',
            'observed_at': '2026-12-24T10:00:00Z',
        },
        # t02: Tier 1, +12h (2026-12-25T08:00:00+08:00 == 2026-12-25T00:00:00Z), unknown status, weight 20
        {
            'key': 'course_202/assignments/2',
            'scope': 'course_202',
            'title': 'MATH202 PS2',
            'source_due_at': '2026-12-25T08:00:00+08:00',
            'canvas_status': {'state': 'unknown'},
            'weight': 20,
            'status': 'todo',
        },
        # t03: Tier 1, +12h (2026-12-24T19:00:00-05:00 == 2026-12-25T00:00:00Z), submitted BUT needs_resubmission=True, weight 30
        {
            'key': 'course_303/assignments/3',
            'scope': 'course_303',
            'title': 'PHYS303 Lab3',
            'source_due_at': '2026-12-24T19:00:00-05:00',
            'canvas_status': {'state': 'submitted', 'received': True, 'needs_resubmission': True},
            'weight': 30,
            'status': 'todo',
        },
        # t04: Tier 1, +30h Z, unsubmitted, points_possible=100
        {
            'key': 'course_404/assignments/4',
            'scope': 'course_404',
            'title': 'ECON404 Essay1',
            'source_due_at': '2026-12-25T18:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'assessment': {'points_possible': 100},
            'status': 'todo',
        },
        # t05: Tier 1, exact +48h boundary, unknown status, missing weight
        {
            'key': 'course_101/assignments/5',
            'scope': 'course_101',
            'title': 'CS101 Quiz Boundary',
            'source_due_at': '2026-12-26T12:00:00Z',
            'canvas_status': {'state': 'unknown'},
            'status': 'todo',
        },
        # t06: Tier 2, +72h Z, unsubmitted, weight 15
        {
            'key': 'course_101/assignments/6',
            'scope': 'course_101',
            'title': 'CS101 HW2',
            'source_due_at': '2026-12-27T12:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'weight': 15,
            'status': 'todo',
        },
        # t07: Tier 2, +96h (+08:00), unknown status, missing weight
        {
            'key': 'course_202/assignments/7',
            'scope': 'course_202',
            'title': 'MATH202 PS3',
            'source_due_at': '2026-12-28T20:00:00+08:00',
            'canvas_status': {'state': 'unknown'},
            'status': 'todo',
        },
        # t08: Tier 2, exact +7d boundary (-05:00 -> 2026-12-31T12:00:00Z), unsubmitted, weight 10
        {
            'key': 'course_303/assignments/8',
            'scope': 'course_303',
            'title': 'PHYS303 HW4',
            'source_due_at': '2026-12-31T07:00:00-05:00',
            'canvas_status': {'state': 'unsubmitted'},
            'weight': 10,
            'status': 'todo',
        },
        # t09: Beyond 7d (+10d), must NOT appear in top_items or needs_attention
        {
            'key': 'course_404/assignments/9',
            'scope': 'course_404',
            'title': 'ECON404 Final Paper',
            'source_due_at': '2027-01-03T12:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'weight': 50,
            'status': 'todo',
        },
        # t10: Submitted (newer sync), excluded
        {
            'key': 'course_101/assignments/10',
            'scope': 'course_101',
            'title': 'CS101 Done Early',
            'source_due_at': '2026-12-24T14:00:00Z',
            'canvas_status': {'state': 'submitted', 'received': True},
            'status': 'todo',
            'observed_at': '2026-12-24T11:00:00Z',
        },
        # t11: Excused, excluded
        {
            'key': 'course_202/assignments/11',
            'scope': 'course_202',
            'title': 'MATH202 Excused',
            'source_due_at': '2026-12-24T15:00:00Z',
            'canvas_status': {'state': 'excused'},
            'status': 'todo',
        },
        # t12: Locally done, excluded
        {
            'key': 'course_303/assignments/12',
            'scope': 'course_303',
            'title': 'PHYS303 Local Done',
            'source_due_at': '2026-12-24T16:00:00Z',
            'canvas_status': {'state': 'unknown'},
            'status': 'done',
        },
        # t13: Archived, excluded
        {
            'key': 'course_404/assignments/13',
            'scope': 'course_404',
            'title': 'ECON404 Archived',
            'source_due_at': '2026-12-24T17:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'status': 'archived',
        },
        # t14: Overdue (-5h Z), unsubmitted, missing weight -> needs_attention
        {
            'key': 'course_101/assignments/14',
            'scope': 'course_101',
            'title': 'CS101 Overdue',
            'source_due_at': '2026-12-24T07:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'status': 'todo',
        },
        # t15: Overdue (-2d, +08:00), unknown status, weight 25 -> needs_attention
        {
            'key': 'course_202/assignments/15',
            'scope': 'course_202',
            'title': 'MATH202 Overdue Unknown',
            'source_due_at': '2026-12-22T20:00:00+08:00',
            'canvas_status': {'state': 'unknown'},
            'weight': 25,
            'status': 'todo',
        },
        # t16: No deadline (explicit null), unsubmitted, missing weight -> needs_attention
        {
            'key': 'course_303/assignments/16',
            'scope': 'course_303',
            'title': 'PHYS303 No Due',
            'source_due_at': None,
            'canvas_status': {'state': 'unsubmitted'},
            'status': 'todo',
        },
        # t17: No deadline (absent), unknown status, weight 5 -> needs_attention
        {
            'key': 'course_404/assignments/17',
            'scope': 'course_404',
            'title': 'ECON404 Reading Check',
            'canvas_status': {'state': 'unknown'},
            'weight': 5,
            'status': 'todo',
        },
        # t18: Overdue BUT submitted -> MUST NOT appear in needs_attention
        {
            'key': 'course_101/assignments/18',
            'scope': 'course_101',
            'title': 'CS101 Past Submitted',
            'source_due_at': '2026-12-23T12:00:00Z',
            'canvas_status': {'state': 'submitted', 'received': True},
            'status': 'todo',
        },
        # t19: Older duplicate sync record of t01
        {
            'key': 'course_101/assignments/1',
            'scope': 'course_101',
            'title': 'CS101 HW1 (old sync)',
            'source_due_at': '2026-12-24T18:00:00Z',
            'canvas_status': {'state': 'unknown'},
            'status': 'todo',
            'observed_at': '2026-12-24T08:00:00Z',
        },
        # t20: Older duplicate sync record of t10 (stale unsubmitted; newer t10 is submitted -> excluded!)
        {
            'key': 'course_101/assignments/10',
            'scope': 'course_101',
            'title': 'CS101 Done Early (stale)',
            'source_due_at': '2026-12-24T14:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'status': 'todo',
            'observed_at': '2026-12-24T08:00:00Z',
        },
    ]

    ledger = {
        'status': 'ok',
        'courses': {
            'course_202': {
                'silently_replaced': [
                    {
                        'reason': 'same_name',
                        'old': {'id': '10', 'name': 'lec2.pdf', 'version': '1111aaaa'},
                        'new': {'id': '11', 'name': 'lec2.pdf', 'version': '2222bbbb'},
                    },
                    # Duplicate record in ledger
                    {
                        'reason': 'same_name',
                        'old': {'id': '10', 'name': 'lec2.pdf', 'version': '1111aaaa'},
                        'new': {'id': '11', 'name': 'lec2.pdf', 'version': '2222bbbb'},
                    },
                ],
                'local_hash_drift': [],
            },
            'course_303': {
                'silently_replaced': [],
                'local_hash_drift': [
                    {'id': '20', 'name': 'lab3_notes.pdf', 'version': '3333cccc', 'actual_hash8': 'deadbeef'},
                ],
            },
        },
    }
    return courses, tasks, ledger


class TonightPriorityCoreTests(unittest.TestCase):
    def test_4_course_20_item_ranking_cross_tz_and_dedupe(self):
        courses, tasks, ledger = _fixture_4_courses_20_items()
        self.assertEqual(len(courses), 4)
        self.assertEqual(len(tasks), 20)

        res = tonight_priority.build_tonight_priority(
            tasks, courses, material_ledger=ledger, now=NOW_ISO, last_sync_at='2026-12-24T11:30:00Z',
        )
        self.assertTrue(res['offline_ready'])
        self.assertEqual(res['canvas_requests'], 0)
        self.assertEqual(res['last_sync_at'], '2026-12-24T11:30:00Z')
        self.assertEqual(res['generated_at'], NOW_ISO)

        top = res['top_items']
        self.assertEqual(len(top), 3)
        # Strict ordering:
        # 1. t01 (+6h, weight None — missing weight does NOT zero out!)
        # 2. t03 (+12h -05:00 -> 2026-12-25T00:00:00Z, weight 30, needs_resubmission=True)
        # 3. t02 (+12h +08:00 -> 2026-12-25T00:00:00Z, weight 20, unknown status)
        self.assertEqual(
            [item['key'] for item in top],
            ['course_101/assignments/1', 'course_303/assignments/3', 'course_202/assignments/2'],
        )
        self.assertTrue(all(item['tier'] == 1 for item in top))
        self.assertEqual(top[0]['title'], 'CS101 HW1')  # newer duplicate won
        self.assertIsNone(top[0]['weight'])
        self.assertEqual(top[1]['due_epoch'], top[2]['due_epoch'])

        # Excluded items NEVER appear in top_items or needs_attention
        excluded_keys = {
            'course_101/assignments/10',
            'course_202/assignments/11',
            'course_303/assignments/12',
            'course_404/assignments/13',
            'course_101/assignments/18',
            'course_404/assignments/9',
        }
        all_keys = {item['key'] for item in res['top_items'] + res['needs_attention']}
        self.assertTrue(all_keys.isdisjoint(excluded_keys), all_keys & excluded_keys)

        # needs_attention has overdue (t15, t14) + no-due (t17, t16)
        self.assertEqual(
            [item['key'] for item in res['needs_attention']],
            [
                'course_202/assignments/15',
                'course_101/assignments/14',
                'course_404/assignments/17',
                'course_303/assignments/16',
            ],
        )

    def test_determinism_under_repeated_runs_and_input_reordering(self):
        courses, tasks, ledger = _fixture_4_courses_20_items()
        a = tonight_priority.build_tonight_priority(tasks, courses, material_ledger=ledger, now=NOW_ISO)
        b = tonight_priority.build_tonight_priority(list(reversed(tasks)), list(reversed(courses)), material_ledger=ledger, now=NOW_ISO)
        self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False), json.dumps(b, sort_keys=True, ensure_ascii=False))

    def test_tier2_exams_and_tier3_never_displace_tier1_or_tier2(self):
        courses, _, ledger = _fixture_4_courses_20_items()
        # Only 1 Tier 2 task -> top_items should have: [CS101 exam (Dec 28 01:00Z), t06 (Dec 27 12:00Z), Tier 3 material]
        single_t2 = [{
            'key': 'course_101/assignments/6',
            'scope': 'course_101',
            'title': 'CS101 HW2',
            'source_due_at': '2026-12-27T12:00:00Z',
            'canvas_status': {'state': 'unsubmitted'},
            'weight': 15,
            'status': 'todo',
        }]
        res = tonight_priority.build_tonight_priority(single_t2, courses, material_ledger=ledger, now=NOW_ISO)
        self.assertEqual(len(res['top_items']), 2)
        self.assertEqual(res['top_items'][0]['key'], 'course_101/assignments/6')
        self.assertEqual(res['top_items'][0]['tier'], 2)
        # Verified exam from course_101 (conflict=False); conflicting course_202 exam must NOT appear
        self.assertTrue(res['top_items'][1]['key'].startswith('exam:course_101:'))
        self.assertEqual(res['top_items'][1]['tier'], 2)
        self.assertEqual(res['top_items'][1]['weight'], 60.0)
        self.assertEqual(res['top_items'][1]['target_view'], 'courses')
        self.assertFalse(any('course_202' in item['key'] and item['key'].startswith('exam:') for item in res['top_items']))
        # Material changes live in dedicated material_changes channel, never displacing top_items
        t3 = res['material_changes'][0]
        self.assertEqual(t3['tier'], 3)
        self.assertEqual(t3['target_view'], 'materials')
        joined_t3 = ' '.join(t3['reasons'])
        self.assertIn('本地记录检测到课件变动，建议核对是否影响作业或复习', joined_t3)
        self.assertIn('疑似替换 1 项', joined_t3)  # duplicate deduplicated!
        for bad in FORBIDDEN_EXAM_ASSERTIONS:
            self.assertNotIn(bad, t3['title'] + ' ' + joined_t3)

        # Now provide 1 Tier 1 + 2 Tier 2 items -> Tier 3 MUST NOT displace any of them
        t1_plus_t2 = [
            {
                'key': 'course_404/assignments/101',
                'scope': 'course_404',
                'title': 'Urgent T1',
                'source_due_at': '2026-12-25T00:00:00Z',
                'canvas_status': {'state': 'unknown'},
                'status': 'todo',
            },
            single_t2[0],
        ]
        res2 = tonight_priority.build_tonight_priority(t1_plus_t2, courses, material_ledger=ledger, now=NOW_ISO)
        self.assertTrue(all(item['tier'] in (1, 2) for item in res2['top_items']))
        self.assertEqual(res2['top_items'][0]['tier'], 1)

    def test_traceable_reasons_and_explicit_unknown_labels(self):
        courses, tasks, ledger = _fixture_4_courses_20_items()
        res = tonight_priority.build_tonight_priority(tasks, courses, material_ledger=ledger, now=NOW_ISO)
        for item in res['top_items'] + res['needs_attention']:
            self.assertEqual(REQUIRED_ITEM_KEYS - set(item.keys()), set())
            self.assertIn(item['target_view'], ('tasks', 'courses', 'materials'))
            self.assertIsInstance(item['reasons'], list)
            self.assertTrue(item['reasons'])
            joined = ' '.join(item['reasons'])
            if item['submission_state'] == 'unknown':
                self.assertIn('未知', joined, item['key'])
            if item['weight'] is None:
                self.assertIn('未知', joined, item['key'])
            if item['tier'] == 3:
                self.assertIn('本地记录检测到课件变动，建议核对是否影响作业或复习', joined)
                for bad in FORBIDDEN_EXAM_ASSERTIONS:
                    self.assertNotIn(bad, item['title'] + ' ' + joined)

        # Also check Tier 3 material changes channel has required schema + wording
        res_t3 = tonight_priority.build_tonight_priority([], courses, material_ledger=ledger, now=NOW_ISO)
        t3_items = [x for x in res_t3['material_changes'] if x['tier'] == 3]
        self.assertEqual(len(t3_items), 2)
        for item in t3_items:
            self.assertEqual(REQUIRED_ITEM_KEYS - set(item.keys()), set())
            joined = ' '.join(item['reasons'])
            self.assertIn('本地记录检测到课件变动，建议核对是否影响作业或复习', joined)
            self.assertIn('未知', joined)
            for bad in FORBIDDEN_EXAM_ASSERTIONS:
                self.assertNotIn(bad, item['title'] + ' ' + joined)

    def test_same_timestamp_tie_breaker_is_key_ascending_when_weight_equal(self):
        tasks = [
            {'key': 'course_1/assignments/b', 'scope': 'course_1', 'title': 'B', 'source_due_at': '2026-12-25T00:00:00Z', 'weight': 10},
            {'key': 'course_1/assignments/a', 'scope': 'course_1', 'title': 'A', 'source_due_at': '2026-12-25T00:00:00Z', 'weight': 10},
        ]
        res = tonight_priority.build_tonight_priority(tasks, [], now=NOW_ISO)
        self.assertEqual([x['key'] for x in res['top_items']], ['course_1/assignments/a', 'course_1/assignments/b'])

    def test_zero_weight_does_not_drop_and_none_follows_numeric_weight(self):
        tasks = [
            {'key': 'course_1/assignments/none', 'scope': 'course_1', 'title': 'NoneW', 'source_due_at': '2026-12-25T00:00:00Z'},
            {'key': 'course_1/assignments/zero', 'scope': 'course_1', 'title': 'ZeroW', 'source_due_at': '2026-12-25T00:00:00Z', 'weight': 0},
        ]
        res = tonight_priority.build_tonight_priority(tasks, [], now=NOW_ISO)
        self.assertEqual([x['key'] for x in res['top_items']], ['course_1/assignments/zero', 'course_1/assignments/none'])


class TonightPriorityServerAndUiTests(unittest.TestCase):
    def test_offline_api_state_zero_network_and_exposes_last_sync_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'assistant_shared').mkdir(parents=True, exist_ok=True)
            due_iso = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=10)).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
            index = {
                'courses': [{'scope': 'course_101', 'id': 101, 'course_code': 'CS101', 'course_name': '算法导论'}],
                'items': [{
                    'key': 'course_101/assignments/1',
                    'scope': 'course_101',
                    'kind': 'assignments',
                    'title': 'Offline HW1',
                    'due_at': due_iso,
                    'last_seen': NOW_ISO,
                    'course': 'CS101',
                    'course_state': 'available',
                    'state': 'active',
                    'enrollments': [{'enrollment_state': 'active'}],
                    'submission': {'workflow_state': 'unsubmitted'},
                    'assessment': {'points_possible': 20},
                }],
                'decks': [],
                'source_health': [],
            }
            (root / 'assistant_shared' / 'STUDY_INDEX.json').write_text(json.dumps(index), encoding='utf-8')
            (root / 'LAST_COMPLETED_RUN.json').write_text(json.dumps({'at': '2026-12-24T09:15:00Z'}), encoding='utf-8')

            # Seed history.sqlite3 with a local hash drift to test ledger integration
            src_store = SourceStore(root)
            try:
                body = dict(id=7, filename='lec1.pdf', updated_at='2026-12-20T12:00:00Z')
                src_store.ingest('course_101', 'files', [body], 'r1', observed_at='2026-12-20T13:00:00Z')
                ver = digest(packed({k: body.get(k) for k in ('id', 'updated_at', 'modified_at', 'size', 'filename')}).encode())
                fp = root / 'courses' / 'course_101' / 'files' / '7' / ver / 'lec1.pdf'
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(b'changed')
                with src_store.db:
                    src_store.db.execute(BIND_DOWNLOAD, ('course_101', '7', ver, str(fp), digest(b'original')))
            finally:
                src_store.db.close()

            from workbench_store import Store as WbStore
            wb = workbench_server.Workbench.__new__(workbench_server.Workbench)
            wb.root = root
            wb.store = WbStore(root)
            wb.token = 'tok-offline'
            wb.feed_cache = (None, [])
            wb.recordings_snapshot = lambda: {'rows': [], 'error': None, 'state': 'ready'}
            wb.jobs = lambda: []
            wb.briefs = SimpleNamespace(status=lambda: {})
            wb.bridge = SimpleNamespace(binary='/nonexistent')
            wb.news = lambda: []

            h = workbench_server.Handler.__new__(workbench_server.Handler)
            h.path = '/api/state'
            h.headers = {'Host': '127.0.0.1:18591'}
            h.server = SimpleNamespace(wb=wb, no_background=True, _state_epoch=0, server_port=18591)
            replies = []
            h.reply_state = lambda entry: replies.append(json.loads(entry[0].decode('utf-8')))

            def forbid_network(*args, **kwargs):
                raise AssertionError('network request attempted during offline /api/state')

            with patch.object(workbench_server, 'OFFLINE_RC', True), \
                 patch('urllib.request.urlopen', side_effect=forbid_network):
                h.do_GET()

            self.assertEqual(len(replies), 1)
            payload = replies[0]
            self.assertIn('tonight_priority', payload)
            tp = payload['tonight_priority']
            self.assertTrue(tp['offline_ready'])
            self.assertEqual(tp['canvas_requests'], 0)
            self.assertEqual(tp['last_sync_at'], '2026-12-24T09:15:00Z')
            self.assertTrue(any(item['key'] == 'course_101/assignments/1' for item in tp['top_items']))
            self.assertTrue(any(item['tier'] == 3 for item in tp['material_changes']))

            # Compact view preserves tonight_priority
            compact = workbench_server.compact_state_view(payload)
            self.assertEqual(compact['tonight_priority'], tp)

    def test_app_js_zero_inline_csp_and_dom_mount(self):
        app_js = (ROOT / 'src/web/app.js').read_text(encoding='utf-8')
        # Static check: no inline event handler attributes anywhere in app.js
        inline_handler = re.search(r'\bon(?:click|change|input|submit|mouseover|onerror|onload|keydown|keyup)\s*=\s*["\']', app_js, re.I)
        self.assertIsNone(inline_handler, f'inline event handler found: {inline_handler.group(0) if inline_handler else ""}')

        # Slice our new functions and verify ZERO innerHTML / inline style=
        start = app_js.index('function navigateTonightItem(')
        end = app_js.index('function renderDuePage(')
        block = app_js[start:end]
        self.assertNotIn('innerHTML', block)
        self.assertNotIn('outerHTML', block)
        self.assertNotIn('style=', block)
        self.assertIn('document.createElement', block)
        self.assertIn('textContent', block)
        self.assertIn('addEventListener', block)

        node = shutil.which('node')
        self.assertIsNotNone(node, 'node is required')
        chk = subprocess.run([node, '--check', str(ROOT / 'src/web/app.js')], text=True, capture_output=True, timeout=15)
        self.assertEqual(chk.returncode, 0, chk.stderr + chk.stdout)

        script = r"""
const assert = require('node:assert/strict');
const {Host, fixture, base} = require('./tests/starfleet_frontend_harness.cjs');

async function drain(host) {
  for (let i = 0; i < 80; i += 1) {
    await host.micro();
    if (host.tasks.length) { await host.step(); continue; }
    host.clock.runDue();
    await host.micro();
    if (!host.tasks.length) return;
  }
}

(async () => {
  const state = structuredClone(fixture);
  state.courses = [{scope: 'course_101', code: 'CS101', name: '算法导论'}];
  state.local_files = {entries: []};
  state.app_update = {policy: 'manual'};
  state.tasks = [{
    key: 'course_101/assignments/1',
    scope: 'course_101',
    kind: 'canvas',
    title: 'CS101 HW1',
    source_due_at: new Date(Date.now() + 6 * 3600 * 1000).toISOString(),
    canvas_status: {state: 'unsubmitted', current: true},
    status: 'todo',
  }];
  state.tonight_priority = {
    top_items: [{
      key: 'course_101/assignments/1',
      title: 'CS101 <img onerror=alert(1)> HW1',
      course_scope: 'course_101',
      course_name: '算法导论',
      tier: 1,
      tier_label: '48 小时内未确认提交',
      due_epoch: Math.floor(Date.now() / 1000) + 21600,
      due_at: state.tasks[0].source_due_at,
      weight: null,
      submission_state: 'unknown',
      reasons: ['提交状态：未知（本地记录未确认是否已提交）', '权重/分值：未知'],
      target_view: 'tasks',
      target_key: 'course_101/assignments/1',
      action_label: '立即核对',
    }],
    needs_attention: [{
      key: 'course_101/assignments/99',
      title: '过期作业',
      course_scope: 'course_101',
      course_name: '算法导论',
      tier: null,
      tier_label: '已过截止 · 待确认',
      due_epoch: Math.floor(Date.now() / 1000) - 3600,
      due_at: new Date(Date.now() - 3600 * 1000).toISOString(),
      weight: null,
      submission_state: 'unsubmitted',
      reasons: ['提交状态：未提交', '权重/分值：未知'],
      target_view: 'tasks',
      target_key: 'course_101/assignments/99',
      action_label: '核对补交',
    }],
    last_sync_at: '2026-12-24T09:15:00Z',
    generated_at: '2026-12-24T12:00:00Z',
    offline_ready: true,
    canvas_requests: 0,
  };

  const fetch = async (url) => {
    const parsed = new URL(url, base);
    if (parsed.pathname === '/api/ping') return {ok: true, status: 200, json: async () => ({ok: true})};
    if (parsed.pathname === '/api/state') return {ok: true, status: 200, json: async () => structuredClone(state)};
    throw new Error('Unexpected fetch: ' + url);
  };

  const host = new Host({state, fetch});
  await drain(host);
  host.location.hash = '#due';
  await drain(host);

  const slot = host.document.querySelector('#tonight-priority-slot');
  assert.ok(slot, 'slot exists');
  const card = slot.querySelector('.tonight-card');
  assert.ok(card, 'tonight card mounted');
  assert.equal(card.querySelector('.tonight-title').textContent, '今晚先做什么');
  assert.equal(card.querySelectorAll('img').length, 0, 'XSS escaped via textContent');
  assert.ok(card.querySelector('.tonight-item-title').textContent.includes('<img onerror=alert(1)>'));
  assert.ok(card.querySelector('.tonight-sync-meta').textContent.includes('上次同步'));
  assert.ok(card.querySelector('.tonight-attention'), 'needs_attention section rendered');

  // Direct-jump button opens task drawer
  const jumpBtn = card.querySelector('.tonight-action-btn');
  assert.ok(jumpBtn);
  jumpBtn.dispatchEvent({type: 'click', bubbles: true});
  await drain(host);
  assert.ok(host.document.querySelector('#drawer-layer .drawer'), 'clicking jump button opens task drawer');
})();
"""
        run = subprocess.run([node, '-e', script], cwd=str(ROOT), text=True, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)


if __name__ == '__main__':
    unittest.main()
