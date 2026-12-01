"""当前草稿 VM 入口的标准库发现式回归；缺 Node 或场景失败均为硬失败。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class StarfleetR3DraftVmTests(unittest.TestCase):
    def run_entry(self, script):
        node = shutil.which("node")
        self.assertIsNotNone(node, "必需的 Node.js 不可用；不得跳过行为测试")
        env = dict(os.environ)
        env.pop("NODE_PATH", None)
        env.pop("NODE_OPTIONS", None)
        result = subprocess.run(
            [node, str(ROOT / "tests" / script)], cwd=str(ROOT), env=env,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = result.stdout.strip().splitlines()
        self.assertTrue(lines, f"{script} 未输出 JSON 回执（exit=0）；stderr: {result.stderr}")
        receipt = json.loads(lines[-1])
        self.assertEqual(receipt["status"], "PASS", json.dumps(receipt, ensure_ascii=False))
        self.assertTrue(receipt["checks"])
        self.assertTrue(all(item["pass"] for item in receipt["checks"]), json.dumps(receipt, ensure_ascii=False))
        self.assertIn("模拟", receipt["scope"])
        return receipt

    def test_current_detail_focus_escape_and_host_contracts(self):
        receipt = self.run_entry("check_r1_focus.cjs")
        self.assertEqual(receipt["scenario"], "focus")

    def test_successful_exit_without_receipt_is_a_hard_failure(self):
        for stdout in ("", " \n\t\n"):
            with self.subTest(stdout=repr(stdout)):
                result = subprocess.CompletedProcess([], 0, stdout, "launcher diagnostic")
                with mock.patch.object(shutil, "which", return_value="node"), \
                        mock.patch.object(subprocess, "run", return_value=result):
                    with self.assertRaisesRegex(AssertionError, "未输出 JSON 回执.*launcher diagnostic"):
                        self.run_entry("check_r1_focus.cjs")

    def test_settings_draft_survives_inflight_refresh(self):
        self.run_entry("check_beta57_settings_drafts.cjs")

    def test_plan_draft_survives_inflight_refresh(self):
        self.run_entry("check_beta59_plan_drafts.cjs")


if __name__ == "__main__":
    unittest.main()
