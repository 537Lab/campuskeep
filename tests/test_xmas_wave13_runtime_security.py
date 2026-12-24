"""Offline security & integrity regressions for Wave 13: rc_runtime, probe_admission, c1_live."""
import copy
import datetime as dt
import json
import os
import sqlite3
import ssl
import sys
import tempfile
import unittest
import urllib.error
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import c1_live
import probe_admission
import rc_runtime
from assignment_provenance import sha


def _make_probe_evidence(now_dt, due_iso, probe_id=None):
    pid = probe_id or str(uuid.uuid4())
    sid = str(uuid.uuid4())
    gen = 'isolated:' + pid
    origin = 'https://canvas.example.edu'
    t0 = (now_dt - dt.timedelta(seconds=20)).isoformat()
    t1 = (now_dt - dt.timedelta(seconds=15)).isoformat()
    t2 = (now_dt - dt.timedelta(seconds=10)).isoformat()
    t3 = (now_dt - dt.timedelta(seconds=5)).isoformat()
    t4 = now_dt.isoformat()

    def step(endpoint, params, req_t, resp_t, raw):
        return {
            'method': 'GET',
            'source_origin': origin,
            'endpoint': endpoint,
            'params': params,
            'source_run_id': t0,
            'source_generation_id': gen,
            'session_ref': sid,
            'complete': True,
            'pages': [{
                'requested_at': req_t,
                'responded_at': resp_t,
                'status': 200,
                'redirected': False,
                'tls_verified': True,
                'final_origin': origin,
                'final_endpoint': endpoint,
                'final_params': params,
                'has_next': False,
            }],
            'raw': raw,
            'raw_hash': sha(raw),
        }

    assignment_raw = {
        'id': 2, 'course_id': 42, 'due_at': due_iso,
        'unlock_at': None, 'lock_at': None,
        'has_overrides': False, 'only_visible_to_overrides': False,
    }
    normalized = {'course_id': '42', 'assignment_id': '2', 'due_at': due_iso, 'due_at_state': 'PRESENT_VALID_TZ'}
    return {
        'schema': probe_admission.SCHEMA,
        'probe_id': pid,
        'source_run_id': t0,
        'source_generation_id': gen,
        'source_origin': origin,
        'course_id': '42',
        'assignment_id': '2',
        'principal_id': '7',
        'account_ref': probe_admission.account_ref(origin, '7'),
        'session_ref': sid,
        'completed_at': t4,
        'complete': True,
        'steps': {
            'pre_profile': step('/api/v1/users/self/profile', {'per_page': 100}, t0, t1, {'id': 7}),
            'enrollments': step('/api/v1/courses/42/enrollments', {'user_id': '7', 'state[]': ['active'], 'per_page': 100}, t1, t2, [
                {'id': 1, 'user_id': 7, 'course_id': 42, 'course_section_id': 9, 'type': 'StudentEnrollment', 'enrollment_state': 'active'}
            ]),
            'assignment': step('/api/v1/courses/42/assignments/2', {'override_assignment_dates': 'true', 'per_page': 100}, t2, t3, assignment_raw),
            'post_profile': step('/api/v1/users/self/profile', {'per_page': 100}, t3, t4, {'id': 7}),
        },
        'normalized': normalized,
        'normalized_hash': sha(normalized),
        'raw_object_hash': sha(assignment_raw),
    }


class Wave13RcRuntimeSecurityTests(unittest.TestCase):
    def test_safe_cloud_folder_blocks_system_and_sensitive_subtrees(self):
        home = Path.home().resolve()
        bad_targets = [
            '/Library/LaunchAgents/CampusKeep-Probe',
            '/usr/local/CampusKeep-Probe',
            '/etc/CampusKeep-Probe',
            '/private/etc/CampusKeep-Probe',
            str(home / '.ssh' / 'CampusKeep-Probe'),
            str(home / 'Library' / 'Keychains' / 'CampusKeep-Probe'),
        ]
        for target in bad_targets:
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'cloud_folder_unavailable'):
                rc_runtime._safe_cloud_folder(target)

        with tempfile.TemporaryDirectory() as tmp:
            safe_dir = Path(tmp).resolve() / 'CampusKeep-Mirror'
            self.assertEqual(rc_runtime._safe_cloud_folder(str(safe_dir)), safe_dir)

    def test_detect_active_cloud_provider_never_executes_rclone_or_reads_foreign_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            foreign = root / 'outside.conf'
            foreign.write_text('[evil]\ntype = drive\n', encoding='utf-8')
            priv = root / 'priv'
            priv.mkdir()
            with patch.object(rc_runtime.subprocess, 'run', side_effect=AssertionError('unconsented_exec')):
                # Foreign rclone_config and arbitrary rclone_bin must NOT be read or executed
                detected = rc_runtime.detect_active_cloud_provider(
                    {'type': 'rclone', 'remote': 'evil:Folder', 'rclone_bin': '/bin/sh', 'rclone_config': str(foreign)},
                    private_root=priv,
                )
                self.assertEqual(detected, '')
                # Allowed private_root/rclone.conf IS parsed safely without subprocess
                (priv / 'rclone.conf').write_text('[myremote]\ntype = onedrive\n', encoding='utf-8')
                detected_ok = rc_runtime.detect_active_cloud_provider(
                    {'type': 'rclone', 'remote': 'myremote:CampusKeep', 'rclone_bin': '/bin/sh'},
                    private_root=priv,
                )
                self.assertEqual(detected_ok, 'onedrive')

    def test_check_launch_enforces_rclone_subcommand_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp).resolve() / 'rclone'
            fake_bin.write_text('#!/bin/sh\n', encoding='utf-8')
            rc_runtime._launch.cloud_rclone_bin = str(fake_bin)
            try:
                rc_runtime.check_launch(str(fake_bin), [str(fake_bin), 'lsf', 'remote:'])
                rc_runtime.check_launch(str(fake_bin), [str(fake_bin), '--config', '/tmp/c', 'mkdir', 'remote:'])
                rc_runtime.check_launch(str(fake_bin), [str(fake_bin), '--config', '/tmp/c', 'config', 'create', 'r', 'drive'])
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch(str(fake_bin), [str(fake_bin), '-c', 'id'])
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch(str(fake_bin), [str(fake_bin), 'delete', 'remote:'])
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch(str(fake_bin), [str(fake_bin), 'lsf', '--password-command=id', 'remote:'])
                with self.assertRaises(PermissionError):
                    rc_runtime.check_launch(str(fake_bin), [str(fake_bin), 'config', 'password'])
            finally:
                rc_runtime._launch.cloud_rclone_bin = None


class Wave13ProbeAdmissionTests(unittest.TestCase):
    def test_connect_supports_special_uri_chars_and_blocks_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / 'OneDrive - School #1?100%'
            root.mkdir(mode=0o700)
            db_path = root / 'history.sqlite3'
            conn = sqlite3.connect(db_path)
            conn.execute('CREATE TABLE t(x INT)')
            conn.commit()
            conn.close()
            os.chmod(db_path, 0o600)

            # connect() must handle #, ?, % cleanly in ro & rw modes
            with probe_admission.connect(root, writable=False) as ro:
                self.assertEqual(ro.execute('SELECT count(*) FROM t').fetchone()[0], 0)

            # Rollback guard in admit_bootstrap
            receipt_dir = Path(tmp).resolve() / 'receipts'
            receipt_dir.mkdir(mode=0o700)
            now = dt.datetime(2026, 10, 1, 12, 0, tzinfo=dt.timezone.utc)
            older = _make_probe_evidence(now - dt.timedelta(minutes=20), '2026-10-20T23:59:00Z')
            newer = _make_probe_evidence(now - dt.timedelta(minutes=5), '2026-10-25T23:59:00Z')
            p_old = receipt_dir / 'old.json'
            p_new = receipt_dir / 'new.json'
            p_old.write_text(json.dumps(older), encoding='utf-8')
            p_new.write_text(json.dumps(newer), encoding='utf-8')
            os.chmod(p_old, 0o600)
            os.chmod(p_new, 0o600)

            origin = 'https://canvas.example.edu'
            res_new = probe_admission.admit_bootstrap(root, p_new, '42', '2', origin, now=now)
            self.assertEqual(res_new['status'], 'VERIFIED')
            # Idempotent replay of same newest receipt succeeds
            res_same = probe_admission.admit_bootstrap(root, p_new, '42', '2', origin, now=now)
            self.assertEqual(res_same['status'], 'VERIFIED')
            # Older valid receipt within 6h MUST be rejected as rollback
            with self.assertRaisesRegex(ValueError, 'probe_rollback_rejected'):
                probe_admission.admit_bootstrap(root, p_old, '42', '2', origin, now=now)
            # Even 1 second earlier different probe_id MUST be rejected as rollback
            one_sec_old = _make_probe_evidence(now - dt.timedelta(minutes=5, seconds=1), '2026-10-18T23:59:00Z')
            p_1s_old = receipt_dir / 'one_sec_old.json'
            p_1s_old.write_text(json.dumps(one_sec_old), encoding='utf-8')
            os.chmod(p_1s_old, 0o600)
            with self.assertRaisesRegex(ValueError, 'probe_rollback_rejected'):
                probe_admission.admit_bootstrap(root, p_1s_old, '42', '2', origin, now=now)
            # Active target must still point to newer due_at
            at_read = probe_admission.bootstrap_at_read(root, '42', '2', origin, now=now)
            self.assertEqual(at_read['effective_due_at'], '2026-10-25T23:59:00Z')


class Wave13C1LiveTlsTests(unittest.TestCase):
    def test_tls_error_fails_closed_as_terminal_canvas_tls_failed(self):
        for err in (
            ssl.SSLCertVerificationError('certificate verify failed'),
            urllib.error.URLError(ssl.SSLCertVerificationError('hostname mismatch')),
        ):
            with self.subTest(err=type(err).__name__):
                client = c1_live.DesktopReadClient('https://canvas.example.edu')
                try:
                    with patch.object(c1_live.credentials, 'read_canvas', return_value='synthetic-token'), \
                            patch.object(client.opener, 'open', side_effect=err):
                        with self.assertRaisesRegex(ValueError, '^canvas_tls_failed$'):
                            client.get('/api/v1/users/self/profile')
                    self.assertTrue(client.terminal)
                finally:
                    client.close()

        # SSL read timeout must remain retryable canvas_timeout, not terminal canvas_tls_failed
        client = c1_live.DesktopReadClient('https://canvas.example.edu')
        try:
            with patch.object(c1_live.credentials, 'read_canvas', return_value='synthetic-token'), \
                    patch.object(client.opener, 'open', side_effect=ssl.SSLError('The read operation timed out')):
                with self.assertRaisesRegex(ValueError, '^canvas_timeout$'):
                    client.get('/api/v1/users/self/profile')
            self.assertFalse(client.terminal)
        finally:
            client.close()


class Wave15NotifierPowerShellSafetyTests(unittest.TestCase):
    def test_windows_notification_passes_curly_quotes_via_env_not_script(self):
        import notifier
        seen = {}

        def fake_run(argv, **kwargs):
            seen['argv'] = argv
            seen['env'] = kwargs.get('env') or {}
            return SimpleNamespace(returncode=0)

        payload_title = "Don\u2019t)); Start-Process calc.exe; #"
        payload_body = "Line1\nLine2\u2018\u2019\u201a\u201b\\path\"quoted\""
        with patch.object(notifier.sys, 'platform', 'win32'), \
                patch.object(notifier.subprocess, 'run', side_effect=fake_run):
            self.assertTrue(notifier.send_os_notification(payload_title, payload_body))
        script = seen['argv'][-1]
        self.assertIn('$env:CK_NOTIFY_TITLE', script)
        self.assertIn('$env:CK_NOTIFY_BODY', script)
        self.assertNotIn('Start-Process', script)
        self.assertNotIn('\u2019', script)
        self.assertEqual(seen['env']['CK_NOTIFY_TITLE'], payload_title)
        self.assertEqual(seen['env']['CK_NOTIFY_BODY'], "Line1 Line2\u2018\u2019\u201a\u201b\\path\"quoted\"")


if __name__ == '__main__':
    unittest.main()
