"""Regression tests for the 3 Opus 5.6 milestone blind-review P1 fixes."""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tests'))

import material_ledger
import reminder_policy as policy
import reminder_preferences as preferences
import workbench_server
from native_reminders import Bridge
from sync import BIND_DOWNLOAD, Store as SourceStore, digest, packed
from test_reminder_local_candidates import fixture
from workbench_store import Store


class Opus56P1FixTests(unittest.TestCase):
    def test_p1_1_pause_alarms_propagates_managed_epochs_and_preserves_user_alarms(self):
        with tempfile.TemporaryDirectory(dir='/private/tmp') as tmp:
            root = Path(tmp)
            index, now = fixture(root)
            store = Store(root)
            bridge = Bridge(store, 'unused')
            rows = []
            applied_payloads = []
            with patch('ui_preferences.base_dir', return_value=root):
                def fake(mode, payload=None, **kwargs):
                    if mode == 'apply':
                        applied_payloads.append(copy.deepcopy(payload))
                        for wanted in payload['tasks']:
                            n = next((r for r in rows if r['key'] == wanted['key']), None)
                            if wanted.get('alarms_only'):
                                managed = wanted.get('managed_alarm_epochs')
                                self.assertIsInstance(managed, list)
                                if n:
                                    # Keep user-added alarms, strip only managed alarms
                                    n['alarms'] = [
                                        a for a in n['alarms']
                                        if not any(abs(a - m) < 2.0 for m in managed)
                                    ]
                                continue
                            if n is None:
                                n = {'key': wanted['key'], 'id': 'native-' + wanted['key'],
                                     'title': wanted['title'], 'notes': wanted['notes']}
                                rows.append(n)
                            n.update(completed=wanted['completed'], due_epoch=wanted['due_epoch'],
                                     alarms=list(wanted['alarm_epochs']))
                    return {'status': 'ready', 'calendar_id': 'fake-managed', 'account': 'local',
                            'reminders': copy.deepcopy(rows)}

                bridge.call = fake
                values = copy.deepcopy(policy.DEFAULTS)
                values.update(types=['canvas'])
                preferences.save({'values': values, 'revision': preferences.snapshot()['revision']})
                plan = bridge.plan(fake('list'))
                self.assertEqual(bridge.apply(plan['digest'], authorize_write=True)['status'], 'ready')

                # User manually adds a personal alarm alongside the managed alarm.
                user_alarm = now + 7200
                key = 'course_42/assignments/2'
                target_row = next(r for r in rows if r['key'] == key)
                self.assertTrue(target_row['alarms'])
                target_row['alarms'].append(user_alarm)

                # Source becomes stale -> pause_alarms should strip ONLY managed alarms and keep user_alarm.
                with patch('native_reminders.time.time', return_value=now + 7 * 3600):
                    pause_plan = bridge.plan(fake('list'))
                    pause_item = next(p for p in pause_plan['payloads'] if p['key'] == key)
                    self.assertTrue(pause_item['alarms_only'])
                    self.assertIn('managed_alarm_epochs', pause_item)
                    self.assertTrue(pause_item['managed_alarm_epochs'])
                    res = bridge.apply(pause_plan['digest'], authorize_write=True)
                    self.assertEqual(res['status'], 'ready')
                    self.assertEqual(target_row['alarms'], [user_alarm])

                    # Next plan sees only user alarm left -> must NOT emit another pause_alarms loop!
                    next_plan = bridge.plan(fake('list'))
                    self.assertFalse(any(p['key'] == key for p in next_plan['payloads']))

    def test_p1_2_material_ledger_handles_relocated_legacy_paths_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            old_root = base / 'old_location'
            new_root = base / 'new_location'
            old_root.mkdir()
            new_root.mkdir()
            secret_outside = old_root / 'courses' / 'course_1' / 'files' / '7' / 'v1' / 'slides.pdf'
            secret_outside.parent.mkdir(parents=True)
            secret_outside.write_bytes(b'old-location-bytes')

            store = SourceStore(new_root)
            try:
                old_body = dict(id=7, filename='slides.pdf', updated_at='2026-09-01T12:00:00Z')
                new_body = dict(id=7, filename='slides.pdf', updated_at='2026-09-02T12:00:00Z')
                store.ingest('course_1', 'files', [old_body], 'run-1', observed_at='2026-09-01T13:00:00Z')
                store.ingest('course_1', 'files', [new_body], 'run-2', observed_at='2026-09-02T13:00:00Z')
                v1 = digest(packed({k: old_body.get(k) for k in ('id', 'updated_at', 'modified_at', 'size', 'filename')}).encode())
                v2 = digest(packed({k: new_body.get(k) for k in ('id', 'updated_at', 'modified_at', 'size', 'filename')}).encode())
                new_file = new_root / 'courses' / 'course_1' / 'files' / '7' / v2 / 'slides.pdf'
                new_file.parent.mkdir(parents=True)
                new_file.write_bytes(b'new-location-bytes')
                with store.db:
                    store.db.execute(BIND_DOWNLOAD, ('course_1', '7', v1, str(secret_outside), digest(b'old-location-bytes')))
                    store.db.execute(BIND_DOWNLOAD, ('course_1', '7', v2, str(new_file), digest(b'new-location-bytes')))
            finally:
                store.db.close()

            ledger = material_ledger.build_material_ledger(new_root, course_scope='course_1')
            self.assertEqual(ledger['status'], 'ok')
            course = ledger['courses']['course_1']
            self.assertEqual(len(course['silently_replaced']), 1)
            self.assertEqual(len(course['missing_local_copy']), 1)
            self.assertEqual(course['missing_local_copy'][0]['reason'], 'outside_current_root')
            md = material_ledger.render_ledger_markdown(ledger)
            self.assertIn('记录位于旧存放目录，未跨目录核对', md)

            # Security invariant preserved: '..' path traversal still raises local_file_unsafe
            with self.assertRaisesRegex(ValueError, 'local_file_unsafe'):
                material_ledger._local_hash(new_root, '../old_location/x.pdf')

    def test_p1_3_reclaim_orphan_writer_never_kills_launchd_parent_pid_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'data'
            root.mkdir()
            lock_path = root / '.workbench-writer.lock'
            for ppid in (1, 0):
                lock_path.write_text(f'999999:{ppid}\n', encoding='ascii')
                fd = os.open(str(lock_path), os.O_RDONLY)
                try:
                    with patch.object(workbench_server, '_is_campuskeep_writer_process', return_value=True), \
                         patch('workbench_server.os.kill', side_effect=AssertionError('must never kill ppid<=1')):
                        self.assertFalse(workbench_server._reclaim_orphan_writer(root, lock_fd=fd))
                finally:
                    os.close(fd)

            # Genuine dead desktop-host parent (>1) is still safely reclaimed
            lock_path.write_text('999999:888888\n', encoding='ascii')
            fd = os.open(str(lock_path), os.O_RDONLY)
            try:
                killed = []
                def fake_kill(pid, sig):
                    if pid == 888888 and sig == 0:
                        raise ProcessLookupError()
                    if pid == 999999 and sig != 0:
                        killed.append((pid, sig))
                        return
                    if pid == 999999 and sig == 0:
                        raise ProcessLookupError()
                with patch.object(workbench_server, '_is_campuskeep_writer_process', return_value=True), \
                     patch('workbench_server.os.kill', side_effect=fake_kill):
                    self.assertTrue(workbench_server._reclaim_orphan_writer(root, lock_fd=fd))
                self.assertEqual(len(killed), 1)
                self.assertEqual(killed[0][0], 999999)
            finally:
                os.close(fd)


if __name__ == '__main__':
    unittest.main()
