"""Beta5.7 notification capability and real Swift coordinator with injected center.
No OS authorization request, notification, user data or credentials are used.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO/'src'))


class NotificationChannel(unittest.TestCase):
    def test_beta_is_the_only_notification_capable_channel(self):
        config = json.loads((REPO/'config/channels.json').read_text())
        self.assertTrue(config['channels']['beta']['notifications'])
        self.assertFalse(config['channels']['stable']['notifications'])
        import app_channels
        with patch.object(app_channels, 'configured_channel', return_value='beta'):
            self.assertEqual(app_channels.runtime_info('/synthetic')['notifications'], 'user_opt_in')
        with patch.object(app_channels, 'configured_channel', return_value='stable'):
            self.assertEqual(app_channels.runtime_info('/synthetic')['notifications'], 'disabled_for_channel')


class SwiftCoordinator(unittest.TestCase):
    def test_explicit_test_disable_with_exact_async_callbacks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp/'main.swift').write_bytes((REPO/'tests/notification_explicit_test.swift').read_bytes())
            compiled = subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'cache'),
                str(REPO/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],
                text=True,capture_output=True)
            self.assertEqual(compiled.returncode,0,compiled.stdout+compiled.stderr)
            run = subprocess.run([str(tmp/'check')],cwd=tmp,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            print(run.stdout)

    def test_product_coordinator_with_injected_notification_center(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp/'main.swift').write_bytes((REPO/'tests/notification_coordinator.swift').read_bytes())
            result = subprocess.run(['xcrun','swiftc','-module-cache-path',str(tmp/'cache'),
                str(REPO/'macos/NativeNotifications.swift'),str(tmp/'main.swift'),'-o',str(tmp/'check')],
                text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            run = subprocess.run([str(tmp/'check')],text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            print(run.stdout)
            self.assertIn('OS_DELIVERY=NOT_TESTED',run.stdout)


if __name__ == '__main__':
    unittest.main()
