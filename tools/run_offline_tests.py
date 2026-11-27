#!/usr/bin/env python3
"""Explicitly partition existing regression tests by loopback requirement.

This runner never changes OS/network permissions. The default runs only tests
that do not bind a local server. --suite loopback requires separately approved
loopback permission; it must not be used to escalate the full suite.
"""

import argparse
import json
import sys
import unittest
from pathlib import Path


LOOPBACK_TESTS = frozenset({
    "test_workbench.HTTP.test_arbitrary_file_not_served",
    "test_workbench.HTTP.test_other_site_cannot_mutate",
    "test_workbench.HTTP.test_positive_points_cannot_be_demoted_by_manual_override",
    "test_workbench.HTTP.test_rebinding_host_denied",
    "test_workbench.HTTP.test_valid_ui_can_save",
})


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("offline", "loopback"), default="offline")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--report", help="write local structured test results")
    args = parser.parse_args()
    if args.report:
        try:
            Path(args.report).unlink(missing_ok=True)
        except OSError as error:
            print("Cannot reset test report; no tests run: %s" % error, file=sys.stderr)
            return 2
    root = Path(__file__).resolve().parents[1]
    tests = list(flatten(unittest.defaultTestLoader.discover(str(root / "tests"), pattern="test_*.py")))
    actual_loopback = {test.id() for test in tests if test.id().startswith("test_workbench.HTTP.")}
    if actual_loopback != LOOPBACK_TESTS:
        raise SystemExit("Loopback partition changed: review the exact test list before running")
    selected = [test for test in tests if (test.id() in LOOPBACK_TESTS) == (args.suite == "loopback")]
    print("suite=%s selected=%s total=%s" % (args.suite, len(selected), len(tests)), flush=True)
    if not selected:
        print("No tests selected for suite=%s; refusing an empty test run" % args.suite, file=sys.stderr)
        return 2
    if args.list:
        print("\n".join(test.id() for test in selected))
        return 0
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(selected))
    if args.report:
        report = {"suite": args.suite, "selected": len(selected), "discovered": len(tests),
                  "tests_run": result.testsRun, "passed": result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
                  "skipped": [{"test": t.id(), "reason": why} for t, why in result.skipped],
                  "failures": [{"test": t.id(), "traceback": trace} for t, trace in result.failures],
                  "errors": [{"test": t.id(), "traceback": trace} for t, trace in result.errors],
                  "selected_tests": [test.id() for test in selected],
                  "excluded_loopback_tests": sorted(LOOPBACK_TESTS) if args.suite == "offline" else [],
                  "permissions_changed_by_runner": False}
        Path(args.report).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
