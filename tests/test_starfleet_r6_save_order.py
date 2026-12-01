"""保存交错的真实产品脚本行为测试；标准库启动 Node，不安装依赖。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def run_behavior():
    node = shutil.which("node")
    if not node:
        raise AssertionError("必需的 Node.js 缺失，不允许跳过行为门禁")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
    result = subprocess.run(
        [node, str(ROOT / "tests/check_starfleet_r6_save_order.cjs")],
        cwd=str(ROOT), env=env, text=True, encoding="utf-8",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    receipt = json.loads(result.stdout.strip().splitlines()[-1])
    if (receipt.get("status") != "PASS"
            or receipt.get("engine") != "node:vm/full-app.js"
            or len(receipt.get("checks", [])) != 32
            or not all(item.get("pass") is True for item in receipt["checks"])
            or receipt.get("externalRequests") != 0
            or receipt.get("pendingRequests") != 0):
        raise AssertionError("无效行为回执：" + result.stdout)
    return receipt


class StarfleetR6SaveOrderTests(unittest.TestCase):
    def test_real_product_save_order_behaviors(self):
        receipt = run_behavior()
        self.assertEqual(len(receipt["checks"]), 32)
        self.assertEqual(sum(item["name"].startswith("P1 ") for item in receipt["checks"]), 12)
        self.assertIn("模拟", receipt["scope"])
        print(json.dumps(receipt, ensure_ascii=False))

    def test_missing_node_is_not_skipped(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(AssertionError):
                run_behavior()

    def test_timeout_is_not_reported_as_success(self):
        with mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 30)):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_behavior()

    def test_nonzero_or_invalid_receipt_is_rejected(self):
        for result in (
                subprocess.CompletedProcess([], 1, "", "失败"),
                subprocess.CompletedProcess([], 0, '{"status":"PASS"}', "")):
            with self.subTest(result=result), mock.patch.object(
                    shutil, "which", return_value="node"), mock.patch.object(
                    subprocess, "run", return_value=result):
                with self.assertRaises(AssertionError):
                    run_behavior()


if __name__ == "__main__":
    unittest.main()
