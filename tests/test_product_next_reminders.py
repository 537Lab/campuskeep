"""The eight specifically authorized legacy fake-Reminders regressions only.

All native calls remain the existing in-memory bridge; no EventKit or permission.
"""
import unittest
import test_workbench as support

NAMES = (
    'test_multiple_alarm_readback_and_idempotence',
    'test_native_completion_import',
    'test_native_due_keeps_canvas_due',
    'test_native_removed_not_recreated',
    'test_ui_edit_wins_pending',
    'test_snooze_is_extra_alarm',
    'test_undated_snooze_creates_alarm',
    'test_positive_optional_keeps_priority_and_personal_goal_alarms',
)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(support.Core(name) for name in NAMES)


if __name__ == '__main__':
    unittest.main()
