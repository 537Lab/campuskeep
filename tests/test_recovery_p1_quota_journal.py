"""Synthetic stdlib-only regressions. No official imports or production access."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
from typing import Any
import importlib
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
quota=importlib.import_module('task_recovery.quota')
QuotaObserver,FetchedUsage=quota.QuotaObserver,quota.FetchedUsage

class JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.journal = Path(self.tmp.name) / 'observations.sqlite3'
        self.state: dict[str,Any] = dict(stamp=1000, used=20, extras=[])
    def tearDown(self):
        self.tmp.cleanup()
    def observe(self, model='gpt-6.1-sol', credential='synthetic-A', subject='synthetic-subject-A'):
        def read(cid, requested, nonce):
            s = self.state
            snap = NS(provider='openai-codex', source='usage_api', identity=subject,
                fetched_at=datetime.fromtimestamp(s['stamp'], timezone.utc), unavailable_reason=None,
                windows=(NS(scope='account', label='Session', used_percent=s['used'], reset_at=None),),
                raw={'rate_limit':{'allowed':s['used'] < 100,'limit_reached':s['used'] >= 100},
                     'additional_rate_limits':s['extras']})
            return FetchedUsage(nonce,cid,requested,True,200,snap,origin='https://chatgpt.com')
        return QuotaObserver(read,{credential:subject},clock=lambda:1010,journal=self.journal,
            limit_models={'legacy':('gpt-5.5',),'second':('gpt-5.5',)}).observe('openai-codex',model)
    def extra(self, used):
        self.state['extras']=[{'limit_name':'legacy','rate_limit':{
            'allowed':used < 100,'limit_reached':used >= 100,
            'primary_window':{'used_percent':used,'reset_at':900}}}]
    def test_01_conflict_tombstone_survives_restart_and_original_replay(self):
        self.assertEqual(self.observe()['decision'],'READY')
        self.state['used']=100
        self.assertEqual(self.observe()['decision'],'REVIEW_REQUIRED')
        self.state['used']=20
        self.assertEqual(self.observe()['decision'],'REVIEW_REQUIRED')
    def test_02_account_highwater_crosses_model_and_credential_label(self):
        self.state.update(stamp=1005,used=100)
        self.assertEqual(self.observe('gpt-5.5')['decision'],'WAITING_QUOTA')
        self.state.update(stamp=1000,used=20)
        self.assertEqual(self.observe(credential='renamed-A')['decision'],'REVIEW_REQUIRED')
    def test_03_strictly_newer_valid_proof_recovers_tombstone(self):
        self.observe(); self.state['used']=100; self.observe()
        self.state.update(stamp=1001,used=20)
        self.assertEqual(self.observe()['decision'],'READY')
    def test_04_equal_identical_proof_is_idempotent(self):
        self.assertEqual(self.observe()['decision'],'READY')
        self.assertEqual(self.observe(credential='renamed-A')['decision'],'READY')
    def test_05_model_exhaustion_does_not_poison_account_or_other_model(self):
        self.extra(100)
        self.assertEqual(self.observe('gpt-5.5')['decision'],'WAITING_QUOTA')
        self.assertEqual(self.observe()['decision'],'READY')
        self.assertEqual(self.observe('gpt-5.5')['decision'],'WAITING_QUOTA')
    def test_06_absent_model_proof_does_not_clear_known_exhaustion(self):
        self.extra(100); self.observe('gpt-5.5')
        self.state.update(stamp=1005,extras=[])
        self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
        self.assertEqual(self.observe()['decision'],'READY')
    def test_07_explicit_newer_model_allowance_recovers(self):
        self.extra(100); self.observe('gpt-5.5')
        self.state['stamp']=1005; self.extra(20)
        self.assertEqual(self.observe('gpt-5.5')['decision'],'READY')
    def test_09_other_limit_proof_cannot_clear_missing_exhausted_scope(self):
        self.extra(100); self.observe('gpt-5.5')
        self.state.update(stamp=1005, extras=[{'limit_name':'second', 'rate_limit':{
            'allowed':True,'limit_reached':False,'primary_window':{'used_percent':20,'reset_at':900}}}])
        self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
    def test_10_unknown_model_proof_cannot_clear_exhaustion(self):
        self.extra(100); self.observe('gpt-5.5')
        self.state.update(stamp=1005, extras=[{'limit_name':'legacy','rate_limit':{}}])
        self.assertEqual(self.observe()['decision'],'READY')
        self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
    def test_11_model_conflict_does_not_taint_global_account(self):
        self.extra(20); self.assertEqual(self.observe('gpt-5.5')['decision'],'READY')
        self.extra(100); self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
        self.extra(20); self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
        self.assertEqual(self.observe()['decision'],'READY')
        self.state['stamp']=1001
        self.assertEqual(self.observe('gpt-5.5')['decision'],'READY')
    def test_12_both_scope_conflicts_commit_despite_rejected_decision(self):
        self.extra(20); self.observe('gpt-5.5')
        self.state['used']=100; self.extra(100)
        self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
        self.state.update(stamp=1001,used=20,extras=[])
        self.assertEqual(self.observe()['decision'],'READY')
        self.assertEqual(self.observe('gpt-5.5')['decision'],'REVIEW_REQUIRED')
    def test_08_legacy_journal_is_rejected_not_erased(self):
        with sqlite3.connect(self.journal) as db:
            db.execute('CREATE TABLE observed (credential TEXT, model TEXT, provider TEXT, stamp REAL, signature TEXT, PRIMARY KEY(credential,model,provider))')
            db.execute('INSERT INTO observed VALUES (?,?,?,?,?)',('old','gpt-5.5','openai-codex',1000,'synthetic'))
        self.assertEqual(self.observe()['decision'],'REVIEW_REQUIRED')
        with sqlite3.connect(self.journal) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM observed').fetchone()[0],1)

if __name__=='__main__': unittest.main(verbosity=2)
