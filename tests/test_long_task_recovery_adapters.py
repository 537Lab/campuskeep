"""Contract seams use synthetic identities; never connect a real Gateway or load auth."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))


class AdapterTests(unittest.TestCase):
    def adapters(self):
        self.assertTrue((ROOT / 'tools/task_recovery/adapters.py').is_file(),
                        'Missing canonical Gateway/model-scoped pool adapters')
        return importlib.import_module('task_recovery.adapters')

    def test_C_official_pool_gate_passes_exact_model_and_never_uses_singleton(self):
        adapters = self.adapters()
        class Pool:
            def __init__(self):
                self.calls = []
                self.entry: object | None = type('Entry', (), {'id': 'mock-B'})()
            def select(self, *, model):
                self.calls.append(model)
                return self.entry
        pool = Pool()
        gate = adapters.ModelScopedPoolGate(pool)
        self.assertEqual(gate.select_id('gpt-6.1-sol'), 'mock-B')
        self.assertEqual(pool.calls, ['gpt-6.1-sol'])
        pool.entry = None
        self.assertIsNone(gate.select_id('gpt-6.1-sol'), 'None must remain blocked,no alternate credentials')
        with self.assertRaises(ValueError):
            gate.select_id('')

    def test_gateway_canonical_contract_exact_ref_and_receipt_not_tui_alias(self):
        adapters = self.adapters()
        target = {'profile': 'default', 'session': 'local-synthetic-lead2',
                  'provider': 'openai-codex', 'model': 'gpt-6.1-sol'}
        calls = []
        receipt = {'admission_id': 'synthetic-adm', 'ref': {'profile_id': 'default',
                    'session_id': target['session']}, 'status': 'queued', 'outcome': None}
        def rpc(method, **params):
            calls.append((method, params))
            if method == 'runtime.describe':
                return {'profile_id': 'default', 'capabilities': ['durable-admission-v1']}
            if method == 'session.resume':
                return {'session_id': target['session'], 'stored_session_id': target['session'],
                        'running': False, 'pending': [], 'prompts': [], 'pending_connection': None,
                        'info': {'desktop_protocol': 'hermes-gateway-v1', 'model': target['model']}}
            return receipt
        adapter = adapters.GatewayRPC(rpc, lambda: {'complete': True, 'writers': []})
        self.assertEqual(adapter.snapshot(target)['target'], target)
        self.assertEqual(calls[1], ('session.resume', {'session_id': target['session'], 'omit_messages': True}))
        self.assertEqual(adapter.submit(target, 'safe offline only', 'stable-test-id'), receipt)
        self.assertEqual(calls[-1], ('prompt.submit', {'session_id': target['session'],
            'text': 'safe offline only', 'submission_id': 'stable-test-id',
            'model_override': {'provider': target['provider'], 'model': target['model']}}))
        self.assertEqual(adapter.receipt(target, 'synthetic-adm'), receipt)
        self.assertEqual(calls[-1][0], 'prompt.receipt')
        self.assertNotIn('unattended', calls[-2][1], 'do not widen approvals')
        bad = adapters.GatewayRPC(lambda *a, **k: {'capabilities': []},
                                  lambda: {'complete': True, 'writers': []})
        with self.assertRaises(ValueError):
            bad.snapshot(target)

    def test_installed_pool_selection_seam_with_only_synthetic_credentials(self):
        self.run_installed_probe('pool')

    def test_installed_no_agent_runner_and_sandbox_cron_completion_retirement(self):
        self.run_installed_probe('cron')

    def run_installed_probe(self, kind):
        source = os.environ.get('CAMPUSKEEP_HERMES_SOURCE')
        python = os.environ.get('CAMPUSKEEP_HERMES_PYTHON')
        self.assertTrue(source and python, 'explicit installed-Hermes seam paths are required')
        with tempfile.TemporaryDirectory(prefix='ck-official-seam-', dir=os.environ['TMPDIR']) as tmp:
            env = {k: v for k, v in os.environ.items() if not any(
                word in k.upper() for word in ('TOKEN', 'SECRET', 'API_KEY', 'PASSWORD', 'AUTHORIZATION'))}
            env.update(HERMES_HOME=tmp, HOME=tmp, CAMPUSKEEP_RECOVERY_OFFLINE_TEST='1')
            run = subprocess.run([python, '-I', '-B', str(ROOT / 'tests/recovery_hermes_probe.py'), kind],
                                 cwd=ROOT, env=env, capture_output=True, text=True, timeout=45)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result['status'], 'PASS')
            self.assertEqual(result['new_model_requests'], 0)
            print('OFFICIAL_SEAM_RECEIPT ' + json.dumps(result, ensure_ascii=False))

    def test_production_entry_is_unconditionally_dormant_without_registration_or_network(self):
        entry = ROOT / 'tools/task_recovery/cron_entry.py'
        self.assertTrue(entry.is_file(), 'no dormant no_agent entry yet')
        run = subprocess.run([sys.executable, '-B', str(entry)], capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result['decision'], 'DORMANT')
        self.assertFalse(result['wakeAgent'])
        self.assertFalse(result['connect_gateway'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
