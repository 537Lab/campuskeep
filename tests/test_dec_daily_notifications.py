"""No native calls. Verify scheduling against a disposable task database."""
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from notifier import NOTIFIED_KEY, ReminderNotifier
from workbench_store import Store


class DailyNotifications(unittest.TestCase):
    now = 1803286800

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name))
        self.clock = self.enterContext(patch('notifier.time.time', return_value=self.now))
        self.send = self.enterContext(patch('notifier.send_os_notification', return_value=True))
        self.tasks = self.enterContext(patch.object(self.store, 'tasks', return_value=[]))
        self.wb = SimpleNamespace(store=self.store, lock=threading.RLock())
        self.engine = ReminderNotifier(self.wb)
        self.store.save_state('manual/one', dict(due_epoch=self.now))

    def test_no_early_delivery_or_duplicate_after_restart(self):
        self.clock.return_value -= 1
        self.assertEqual(self.engine.check_once(), 0)
        self.tasks.assert_not_called()
        self.clock.return_value += 1
        self.assertEqual(self.engine.check_once(), 1)
        self.assertEqual(ReminderNotifier(self.wb).check_once(), 0)
        self.send.assert_called_once()

    def test_receipt_retry_without_redelivery(self):
        with patch.object(self.store, 'set_setting', side_effect=sqlite3.OperationalError('busy')):
            self.assertEqual(self.engine.check_once(), 1)
        self.assertEqual(self.engine.check_once(), 0)
        self.assertEqual(self.store.setting(NOTIFIED_KEY), {f'manual/one:{self.now}': self.now})
        self.send.assert_called_once()

    def test_busy_preference_does_not_enable_delivery(self):
        with patch.object(self.store, 'setting', side_effect=sqlite3.OperationalError('busy')):
            self.assertEqual(self.engine.check_once(), 0)
        self.send.assert_not_called()

    def test_recheck_after_title_lookup(self):
        def edit():
            self.store.save_state('manual/one', dict(due_epoch=self.now, personal_due=None))
            return []
        self.tasks.side_effect = edit
        self.assertEqual(self.engine.check_once(), 0)
        self.send.assert_not_called()

    def test_disable_during_batch(self):
        self.store.save_state('manual/two', dict(due_epoch=self.now))
        def disable(*args, **kwargs):
            self.engine.set_enabled(False)
            return True
        self.send.side_effect = disable
        self.assertEqual(self.engine.check_once(), 1)
        self.send.assert_called_once()
        self.assertEqual(self.engine.recent_events(), [])

    def test_batch_retains_only_active_recent_goals(self):
        for i in range(21):
            self.store.save_state(f'manual/{i}', dict(due_epoch=self.now))
        self.store.save_state('course_1/assignments/1', dict(due_epoch=self.now))
        self.store.save_state('course_1/assignments/2', dict(personal_due=self.now - 7 * 86400 - 1))
        self.assertEqual(self.engine.check_once(), 22)
        self.store.save_state('manual/one', dict(status='done', due_epoch=self.now))
        self.store.save_state('manual/1', dict(personal_due=self.now + 1))
        self.assertEqual(len(self.engine.recent_events()), 20)
        self.clock.return_value += 90
        self.assertEqual(self.engine.recent_events(), [])
