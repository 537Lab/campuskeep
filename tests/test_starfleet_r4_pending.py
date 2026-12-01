"""待交分区的完整产品 VM 行为门禁；只用标准库，缺 Node 不跳过。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def run_entry(args=()):
    node = shutil.which("node")
    if not node:
        raise AssertionError("必需的 Node.js 缺失，不得跳过")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
    result = subprocess.run(
        [node, str(ROOT / "tests/check_starfleet_r4_pending.cjs")] + list(args),
        cwd=str(ROOT), env=env, text=True, encoding="utf-8",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    if not result.stdout.strip():
        raise AssertionError("未输出 JSON 回执：" + result.stderr)
    receipt = json.loads(result.stdout.strip().splitlines()[-1])
    if not isinstance(receipt.get("checks"), list) or not receipt["checks"]:
        raise AssertionError("回执缺少非空检查列表")
    return result, receipt


def require_success(result, receipt):
    if (result.returncode != 0 or receipt.get("status") != "PASS"
            or any(item.get("pass") is not True for item in receipt["checks"])
            or receipt.get("externalRequests") != 0):
        raise AssertionError(result.stdout + result.stderr)


class StarfleetR4PendingTests(unittest.TestCase):
    def test_pending_sections_dates_access_and_create_form(self):
        result, receipt = run_entry()
        require_success(result, receipt)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["engine"], "node:vm/full-app.js")
        self.assertGreaterEqual(len(receipt["checks"]), 25)
        self.assertTrue(all(item["pass"] is True for item in receipt["checks"]))
        self.assertEqual(receipt["pendingTimers"], 0)
        self.assertIn("模拟", receipt["scope"])
        print(json.dumps(receipt, ensure_ascii=False))

    def test_three_memory_mutations_die_at_the_same_behavior_oracle(self):
        expected = {
            "--mutate-hide-handled": "真实卡片勾选保存 done",
            "--mutate-miss-count": "固定夹具独立预期",
            "--mutate-official-date": "真实详情日期事实：historical",
        }
        for mutation, failed_check in expected.items():
            with self.subTest(mutation=mutation):
                result, receipt = run_entry([mutation])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(receipt["status"], "FAIL")
                self.assertEqual(receipt["mutation"], mutation)
                self.assertTrue(receipt["mutationApplied"], "不得因锚点失配误报杀死变异")
                failures = [c["name"] for c in receipt["checks"] if c["pass"] is False]
                self.assertEqual(len(failures), 1)
                self.assertIn(failed_check, failures[0])
                with self.assertRaises(AssertionError):
                    require_success(result, receipt)
                print("已杀死内存变异：" + mutation + "；断言：" + failures[0])

    def test_missing_node_and_timeout_are_hard_failures(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(AssertionError):
                run_entry()
        with mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 30)):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_entry()

    def test_empty_failed_or_external_receipts_are_rejected(self):
        for stdout in ("", "{}", '{"checks":[]}'):
            with self.subTest(stdout=stdout), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                    subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "")):
                with self.assertRaises(AssertionError):
                    run_entry()
        for bad in (
                {"status": "PASS", "checks": [{"pass": False}], "externalRequests": 0},
                {"status": "PASS", "checks": [{"pass": True}], "externalRequests": 1}):
            with self.assertRaises(AssertionError):
                require_success(subprocess.CompletedProcess([], 0, "", ""), bad)

    def test_node_environment_is_sanitized_case_insensitively(self):
        receipt = {"checks": [{"pass": True}]}
        with mock.patch.dict(os.environ, {"NODE_PATH": "poison", "node_path": "poison",
                                        "NODE_OPTIONS": "--bad", "Node_Options": "--bad"}), mock.patch.object(
                shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(receipt), "")) as run:
            run_entry()
            self.assertFalse({k for k in run.call_args.kwargs["env"]
                              if k.upper() in {"NODE_PATH", "NODE_OPTIONS"}})


if __name__ == "__main__":
    unittest.main()
