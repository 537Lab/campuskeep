#!/usr/bin/env python3
"""Guarded synthetic audit: no network, real configuration, credentials, or sync."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/'src'), str(root/'tests')]
attempts = []
def deny(*args, **kwargs):
    attempts.append('forbidden_external_operation')
    raise AssertionError('External operation forbidden in offline source-chain audit')

with tempfile.TemporaryDirectory() as temp:
    config = Path(temp)/'config.json'
    config.write_text(json.dumps({'canvas_url': 'https://canvas.example', 'data_root': str(Path(temp)/'data'), 'timezone': 'Asia/Shanghai', 'cloud_adapter': {'type': 'disabled'}}))
    with patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(config)}), patch.object(socket, 'socket', deny), patch.object(socket, 'create_connection', deny):
        import sync
        import keychain_setup
        import settings
        with patch.object(sync, 'credential', deny), patch.object(keychain_setup, 'read', deny), patch.object(sync.API, 'request', deny), patch.object(sync.Sync, 'run', deny), patch.object(settings, 'config_path', return_value=config), patch.object(subprocess, 'run', deny), patch.object(subprocess, 'Popen', deny), patch.object(urllib.request, 'urlopen', deny), patch.object(urllib.request.OpenerDirector, 'open', deny):
            names = ['test_probe_bootstrap', 'test_probe_admission', 'test_identity_authority', 'test_assignment_provenance', 'test_adjusted_date_source_chain', 'test_effective_deadline_contract', 'test_deadline_applicability', 'test_runtime_freshness', 'test_source_freshness', 'test_trust_coverage', 'test_workbench.Core', 'test_project_state', 'test_canvas_protocol.ProtocolTests.test_opaque_next_url_and_all_pages_are_consumed', 'test_canvas_protocol.ProtocolTests.test_incomplete_second_page_never_returns_partial_list', 'test_canvas_protocol.ProtocolTests.test_cross_origin_pagination_is_rejected', 'test_canvas_protocol.ProtocolTests.test_redirect_never_forwards_canvas_token_to_another_origin', 'test_sync.AtomicIngest', 'test_sync.ReferencedCanvasFiles']
            result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
report = {'tests_run': result.testsRun, 'failures': [(t.id(), s) for t,s in result.failures], 'errors': [(t.id(), s) for t,s in result.errors], 'forbidden_attempts': attempts, 'modules': names, 'scope': 'Synthetic temporary storage; API.request only replaced by memory responses; no real account or installed acceptance.'}
Path(sys.argv[1]).write_text(json.dumps(report, indent=2)+'\n')
raise SystemExit(not result.wasSuccessful() or bool(attempts))
