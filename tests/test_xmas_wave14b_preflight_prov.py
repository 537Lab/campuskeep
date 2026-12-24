"""Offline regressions for evidence reads and C1 request boundaries."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import assignment_provenance as provenance
import c1_live as live
import c1_preflight as gate
import platform_compat
import test_c1_preflight


class WindowsEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / 'raw.json'
        self.path.write_bytes(b'[]\r\n')
        self.enterContext(patch.object(sys, 'platform', 'win32'))
        for name in ('O_NOFOLLOW', 'O_NONBLOCK'):
            if hasattr(os, name):
                self.addCleanup(setattr, os, name, getattr(os, name))
                delattr(os, name)

    def test_binary_read_without_posix_flags(self):
        with patch.object(platform_compat, 'verify_safe_tree_windows',
                          wraps=platform_compat.verify_safe_tree_windows) as verify:
            self.assertEqual(provenance.regular_bytes(self.path, self.root), b'[]\r\n')
            verify.assert_called_once_with(self.path)

    def test_hard_link_rejected(self):
        os.link(self.path, self.root / 'alias')
        with self.assertRaisesRegex(ValueError, 'unsafe_evidence'):
            provenance.regular_bytes(self.path, self.root)

    def test_replaced_file_rejected(self):
        other = self.root / 'other'
        other.write_bytes(b'{}')
        with patch.object(os, 'fstat', return_value=other.stat()):
            with self.assertRaisesRegex(ValueError, 'unsafe_evidence'):
                provenance.regular_bytes(self.path, self.root)


class C1BoundaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        # Seed the existing disposable repository fixture without migration docs.
        source = self.root / 'src/c1_preflight.py'
        source.parent.mkdir()
        source.write_bytes(Path(gate.__file__).read_bytes())
        entry = self.root / 'docs/migration/c1-canvas-20261012/bounded-acceptance.py'
        entry.parent.mkdir(parents=True)
        entry.write_text('# offline fixture\n')
        with patch.object(test_c1_preflight, 'REPO', self.root):
            self.auth, self.binding = test_c1_preflight.fixture(self.root)
        loaded = Path(self.auth.repo) / 'src/c1_preflight.py'
        self.enterContext(patch.object(gate, '__file__', str(loaded)))
        self.enterContext(patch.object(gate, '_LOADED_CODE',
                                       compile(loaded.read_bytes(), str(loaded), 'exec', dont_inherit=True)))
        self.http = gate.MockHTTP()

    def test_case_alias_rejected_before_reservation_and_on_recheck(self):
        control = self.root / 'control'
        alias = self.root / 'CONTROL'
        child = control / 'nested'
        child.mkdir(mode=0o700)
        if not alias.exists():
            # Model case-insensitive lookup on case-sensitive test volumes.
            original = Path.stat
            def lookup(path, **kwargs):
                if path.is_relative_to(alias):
                    path = control / path.relative_to(alias)
                return original(path, **kwargs)
            self.enterContext(patch.object(Path, 'stat', lookup))
        self.assertTrue(alias.samefile(control))
        for parent, protected in ((control, alias), (child, alias), (control, alias / 'nested')):
            with self.subTest(parent=parent, protected=protected):
                auth = replace(self.auth, isolated_parent=str(parent),
                               isolated_root=str(parent / 'c1-private-test'),
                               protected_roots=(*self.auth.protected_roots, str(protected)))
                with self.assertRaises(gate.Rejected):
                    gate.Session(auth, self.binding, self.http).admit()
                self.assertFalse((parent / 'c1-attempt-once.lock').exists())
                with self.assertRaisesRegex(gate.Rejected, 'isolation_overlaps'):
                    gate.Session(auth, self.binding, self.http)._check()

    def test_expired_during_offline_check_never_sends(self):
        session = gate.Session(self.auth, self.binding, self.http).admit()
        deadline = self.auth.expires_monotonic
        with patch.object(gate, 'time') as clock:
            clock.monotonic.side_effect = [deadline - 1, deadline]
            with self.assertRaisesRegex(gate.Rejected, 'request_stopped'):
                session.request()
        self.assertEqual(self.http.calls, [])

    def test_expired_during_wire_reservation_never_opens(self):
        auth = replace(self.auth, mode='live')
        session = live.LiveSession(auth, replace(self.binding, secret='KEYCHAIN'))
        session._state = 'ready'
        meta = {'status': 'present', 'account': auth.credential_account}
        with patch.object(session, '_check', return_value=session._snapshot), \
                patch.object(live.credentials, 'inspect_credential', return_value=meta), \
                patch.object(live.credentials, 'read', return_value='synthetic'), \
                patch.object(session._opener, 'open') as opened, patch.object(live, 'time') as clock:
            clock.monotonic.return_value = auth.expires_monotonic - 1
            def reserve():
                clock.monotonic.return_value = auth.expires_monotonic + 1
            with patch.object(session, '_reserve_wire', side_effect=reserve):
                with self.assertRaisesRegex(gate.Rejected, 'authorization_expired'):
                    session.request()
            opened.assert_not_called()
