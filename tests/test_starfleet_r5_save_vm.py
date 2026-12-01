"""纯标准库保存恢复门禁启动器；Node 缺失/超时/空回执均硬失败。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def run_entry(timeout=45):
    node = shutil.which("node")
    if not node:
        raise AssertionError("必需的 Node.js 不可用；不得跳过保存恢复行为测试")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
    result = subprocess.run(
        [node, str(ROOT / "tests" / "check_task_save_recovery.cjs")],
        cwd=str(ROOT), env=env, text=True, encoding="utf-8",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
    )
    if not result.stdout.strip():
        raise AssertionError("保存恢复入口没有 JSON 回执：" + result.stderr)
    receipt = json.loads(result.stdout.strip().splitlines()[-1])
    if not isinstance(receipt.get("scenarios"), list) or not receipt["scenarios"]:
        raise AssertionError("保存恢复回执缺少非空场景列表")
    if not isinstance(receipt.get("migration"), list) or not receipt["migration"]:
        raise AssertionError("旧场景缺少迁移映射")
    return result, receipt


class StarfleetR5SaveVmTests(unittest.TestCase):
    def test_all_vm_draft_and_save_scenarios_pass(self):
        result, receipt = run_entry()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(receipt.get("status"), "PASS", json.dumps(receipt, ensure_ascii=False))
        self.assertEqual([row["scenario"] for row in receipt["scenarios"]],
                         ["focus", "settings", "plan", "save"])
        save = receipt["save_fault"]
        self.assertTrue(save["requests"], "保存故障场景必须返回非空真实请求记录")
        self.assertTrue(any(request["method"] == "POST"
                            and request["url"].endswith("/api/action")
                            and request["body"].get("action") == "task"
                            for request in save["requests"]))

    def test_missing_runtime_timeout_and_empty_receipt_are_hard_failures(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaisesRegex(AssertionError, "Node.js 不可用"):
                run_entry()
        with mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 45)):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_entry()
        for stdout in ("", "{}", '{"scenarios":[]}'):
            with self.subTest(stdout=stdout), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                    subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "diagnostic")):
                with self.assertRaises(AssertionError):
                    run_entry()

    def test_environment_cleans_node_options_case_insensitively(self):
        receipt = {"scenarios": [{"scenario": "focus"}], "migration": [{"legacy": "x"}]}
        completed = subprocess.CompletedProcess([], 0, json.dumps(receipt), "")
        with mock.patch.dict(os.environ, {"node_path": "bad", "Node_Options": "--bad"}), mock.patch.object(
                shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", return_value=completed) as run:
            run_entry()
            keys = {key.upper() for key in run.call_args.kwargs["env"]}
            self.assertFalse({"NODE_PATH", "NODE_OPTIONS"} & keys)


if __name__ == "__main__":
    unittest.main()
