#!/usr/bin/env python3
"""Focused workbench regressions with disposable config and external guards."""
import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

parser = argparse.ArgumentParser()
parser.add_argument('report')
parser.add_argument('--stage', choices=['tasks', 'files', 'integration'], default='tasks')
args = parser.parse_args()
repo = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(repo), str(repo / 'src'), str(repo / 'tests')]
attempts = []

def deny(*unused_args, **unused_kwargs):
    attempts.append('forbidden_external_operation')
    raise AssertionError('Only offline disposable fixtures are permitted')

common = ['test_workbench.Core', 'test_runtime_freshness', 'test_source_freshness',
          'test_trust_coverage', 'test_deadline_applicability', 'test_tasks_ddl', 'test_news_timeline']
names = common
if args.stage in ['files', 'integration']:
    names += ['test_local_files', 'test_portal_files']
if args.stage == 'integration':
    names += ['test_reminder_export', 'test_reminder_local_candidates',
              'test_reminder_policy', 'test_ui_preferences', 'test_module_settings',
              'test_project_state', 'test_content_organizer', 'test_u2_preview_fixture', 'test_assignment_workflow']
with tempfile.TemporaryDirectory(prefix='campuskeep-workbench-offline-', dir='/private/tmp') as temp:
    config = Path(temp) / 'fixture-config.json'
    config.write_text(json.dumps({'canvas_url': 'https://canvas.invalid',
                                 'data_root': str(Path(temp) / 'data'),
                                 'recordings_root': str(Path(temp) / 'recordings'),
                                 'timezone': 'Asia/Shanghai',
                                 'cloud_adapter': {'type': 'disabled'}}))
    with patch.dict(os.environ, {'CAMPUSKEEP_CONFIG': str(config)}), \
            patch.object(socket, 'socket', deny), patch.object(socket, 'create_connection', deny):
        import settings, sync, keychain_setup
        with patch.object(settings, 'config_path', return_value=config), \
                patch.object(sync, 'credential', deny), patch.object(keychain_setup, 'read', deny), \
                patch.object(sync.API, 'request', deny), patch.object(sync.Sync, 'run', deny), \
                patch.object(subprocess, 'run', deny), patch.object(subprocess, 'Popen', deny), \
                patch.object(urllib.request, 'urlopen', deny), patch.object(urllib.request.OpenerDirector, 'open', deny):
            result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(names))
report = {'stage': args.stage, 'tests_run': result.testsRun,
          'failures': [(test.id(), trace) for test, trace in result.failures],
          'errors': [(test.id(), trace) for test, trace in result.errors],
          'forbidden_attempts': attempts, 'modules': names,
          'scope': 'Source/disposable fixtures only; no account, installed App or native acceptance.'}
Path(args.report).write_text(json.dumps(report, indent=2) + '\n')
raise SystemExit(not result.wasSuccessful() or bool(attempts))
