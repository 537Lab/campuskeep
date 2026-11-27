"""Bounded foreground recovery; synthetic Store/clock, never real Canvas."""
import unittest
from test_rc55_automation import Automation


class Recovery(unittest.TestCase):
    setUp = Automation.setUp
    new_scheduler = Automation.new_scheduler
    def enable(self, mode='periodic'):
        return self.scheduler.configure(dict(mode=mode, courses=[1, 2], interval=30, consent=True, recovery_consent=True))
    def test_transient_failure_retries_after_five_minutes_without_new_consent(self):
        self.enable()
        self.scheduler.tick(True)
        self.desktop.value.update(status='failed', started_at=self.clock(), finished_at=self.clock()+1,
                                  retryable=True, failure_code='canvas_network_failed')
        self.clock.advance(299)
        self.assertEqual(self.scheduler.tick()['status'], 'retry_wait')
        self.assertEqual(len(self.desktop.calls), 1)
        self.clock.advance(2)
        self.assertEqual(self.new_scheduler('restart').tick()['status'], 'running')
        self.assertEqual(len(self.desktop.calls), 2)
        self.assertEqual(self.desktop.calls[-1]['courses'], [1, 2])

    def test_persisted_backoff_survives_long_offline_then_recovers_once(self):
        self.enable('launch'); self.scheduler.tick(True)
        for index, delay in enumerate((300, 900, 3600), 1):
            self.clock.advance(1)
            self.desktop.value.update(status='failed', finished_at=self.clock(), retryable=True)
            self.assertEqual(self.scheduler.tick()['status'], 'retry_wait')
            self.clock.advance(delay)
            self.assertEqual(self.new_scheduler(str(index)).tick()['status'], 'running')
            self.assertEqual(len(self.desktop.calls), index+1)
            self.assertNotEqual(self.scheduler.tick()['status'], 'running')
        self.clock.advance(1)
        self.desktop.value.update(status='failed', finished_at=self.clock(), retryable=True)
        self.assertEqual(self.scheduler.tick()['status'], 'retry_wait')
        self.assertEqual(self.scheduler.preferences()['retry_at'], self.clock()+3600)
        self.clock.advance(86400)
        self.assertEqual(self.new_scheduler('after-sleep').tick(True)['status'], 'running')
        self.assertNotEqual(self.scheduler.tick()['status'], 'running')
        self.desktop.value.update(status='success', retryable=False)
        self.clock.advance(3600); self.scheduler.tick(True)
        self.assertEqual(self.scheduler.preferences()['retry_count'], 0)

    def test_revoke_during_dispatch_is_not_overwritten_by_old_claim(self):
        self.enable()
        def dispatch(body):
            self.new_scheduler('settings').configure(dict(mode='manual',interval=60))
            self.assertEqual(self.scheduler.preferences()['mode'],'manual')
            return {'ok':True}
        self.desktop.start=dispatch
        self.scheduler.tick(True)
        self.assertEqual(self.scheduler.preferences()['mode'],'manual')
        self.assertEqual(self.scheduler.tick(True)['status'],'disabled')

    def test_dispatch_error_cannot_pause_a_new_authorization(self):
        self.enable()
        def dispatch(body):
            self.new_scheduler('settings').configure(dict(mode='launch',courses=[1],interval=60,consent=True))
            raise RuntimeError('synthetic dispatch failure')
        self.desktop.start=dispatch
        self.scheduler.tick(True)
        p=self.scheduler.preferences()
        self.assertEqual(p['mode'],'launch');self.assertEqual(p['courses'],[1])
        self.assertIsNone(p['paused_reason'])

    def test_backward_finish_time_still_recovers_launch_failure(self):
        self.enable('launch');self.scheduler.tick(True)
        started=self.clock();self.clock.advance(-3600)
        self.desktop.value.update(status='failed',started_at=started,finished_at=self.clock(),retryable=True)
        self.assertEqual(self.scheduler.tick()['status'],'retry_wait')
        self.clock.advance(300)
        self.assertEqual(self.scheduler.tick()['status'],'running')
        self.assertNotEqual(self.scheduler.tick()['status'],'running')

    def test_legacy_consent_keeps_original_interval_without_short_retry(self):
        Automation.enable(self)
        self.scheduler.tick(True); self.clock.advance(1)
        self.desktop.value.update(status='failed', finished_at=self.clock(), retryable=True)
        self.clock.advance(301)
        self.assertEqual(self.scheduler.tick()['status'], 'cooldown')
        self.assertIsNone(self.scheduler.preferences().get('recovery_policy'))
        self.assertEqual(len(self.desktop.calls), 1)

    def test_partial_retry_and_clock_rollback_do_not_duplicate_claims(self):
        self.enable(); self.scheduler.tick(True); self.clock.advance(1)
        self.desktop.value.update(status='partial', finished_at=self.clock(), retryable=True)
        self.assertEqual(self.scheduler.tick()['status'], 'retry_wait')
        self.clock.advance(-100)
        self.assertEqual(self.scheduler.tick()['status'], 'retry_wait')
        self.clock.advance(500)
        self.assertEqual(self.scheduler.tick()['status'], 'running')
        self.assertEqual(self.new_scheduler('parallel').tick(True)['status'], 'cooldown')
        self.assertEqual(len(self.desktop.calls), 2)

    def test_retry_never_bypasses_manual_connection_scope_or_safety_stop(self):
        self.enable(); self.scheduler.tick(True); self.clock.advance(1)
        self.desktop.value.update(status='failed', finished_at=self.clock(), retryable=True)
        self.scheduler.configure(dict(mode='manual', interval=60))
        self.clock.advance(4000)
        self.assertEqual(self.scheduler.tick(True)['status'], 'disabled')
        self.enable(); self.desktop.configured=False
        self.assertEqual(self.scheduler.tick(True)['status'], 'connection_required')
        self.desktop.configured=True; self.desktop.value['automatic_stop']='account or rate limit'
        self.assertEqual(self.scheduler.tick(True)['status'], 'paused')
        self.assertEqual(len(self.desktop.calls), 1)


class TransportRecovery(unittest.TestCase):
    from test_desktop_sync import DesktopFlows
    setUp = DesktopFlows.setUp
    tearDown = DesktopFlows.tearDown

    def test_prior_network_retry_flag_does_not_survive_local_save_failure(self):
        from unittest.mock import patch
        from test_rc3_p2 import SixCourseFlows, COURSES
        cid=next(iter(COURSES))
        self.sync.save(dict(status='failed',course_results={str(cid):dict(status='failed',retryable=True)}))
        with patch.object(self.sync,'apply_batches',side_effect=OSError('synthetic local disk failure')):
            state,_,_=SixCourseFlows.collect(self)
        self.assertEqual(state['status'],'failed')
        self.assertFalse(state['retryable'])
        self.assertTrue(all(r.get('retryable') is False for r in state['course_results'].values()))

    def test_http_failure_classification_never_retries_auth_or_rate_limit(self):
        import io
        from urllib.error import HTTPError
        from unittest.mock import patch
        from c1_live import DesktopReadClient
        for code in (503, 401, 429, 403):
            with self.subTest(code=code):
                self.sync.save(dict(status='idle'))
                client=DesktopReadClient('https://canvas.example.invalid')
                error=HTTPError('https://canvas.example.invalid/api/v1/users/self/profile', code, 'synthetic', {}, io.BytesIO(b''))
                with patch('c1_live.credentials.read_canvas', return_value='synthetic-only'), patch('c1_live.credentials.forget_canvas'), patch.object(client.opener, 'open', side_effect=error) as opened:
                    self.sync.run('live', [88], client=client)
                state=self.sync.state()
                self.assertEqual(state['retryable'], code==503)
                self.assertEqual(opened.call_count, 1)
                if code in (401, 429): self.assertTrue(state.get('automatic_stop'))

    def test_network_failure_is_retryable_but_does_not_change_last_success(self):
        class Offline:
            used=1
            terminal=False
            def get(self, path): raise ValueError('canvas_network_failed')
        self.sync.save(dict(status='success', last_live_success_at='2026-10-28T01:13:21Z'))
        self.sync.run('live', [88], client=Offline())
        state=self.sync.state()
        self.assertTrue(state.get('retryable'))
        self.assertEqual(state.get('failure_code'), 'canvas_network_failed')
        self.assertEqual(state['last_live_success_at'], '2026-10-28T01:13:21Z')
        self.assertFalse(state.get('automatic_stop'))


if __name__ == '__main__':
    unittest.main()
