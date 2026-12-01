"""用标准库启动 Node.js VM 启动行为门禁，不安装任何前端依赖。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "tests" / "check_beta561_startup.cjs"
MIN_STARTUP_CHECKS = 11


def _clean_node_environment():
    """移除会改变 Node 模块解析或启动行为的注入变量。"""
    return {key: value for key, value in os.environ.items()
            if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}


def _receipt_from(stdout, stderr):
    lines = [line for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError("行为运行器未输出 JSON 回执：" + stderr)
    try:
        receipt = json.loads(lines[-1])
    except (TypeError, json.JSONDecodeError) as error:
        raise AssertionError("行为运行器输出无效 JSON：" + stdout + stderr) from error
    if not isinstance(receipt, dict):
        raise AssertionError("行为回执必须是 JSON 对象")
    return receipt


def _validate_success(result, receipt):
    if result.returncode != 0:
        raise AssertionError("Node 行为门禁非零退出：\n" + result.stdout + result.stderr)
    checks = receipt.get("checks")
    if (receipt.get("status") != "PASS"
            or receipt.get("engine") != "node:vm/full-app.js"
            or not isinstance(checks, list)
            or len(checks) < MIN_STARTUP_CHECKS
            or any(not isinstance(item, dict) or item.get("pass") is not True for item in checks)
            or receipt.get("externalRequests") != 0
            or receipt.get("pendingRequests") != 0
            or receipt.get("readyMessages") != {"warm": 1, "cold": 1}):
        raise AssertionError("无效或不完整行为回执：" + json.dumps(receipt, ensure_ascii=False))


def run_behavior():
    node = shutil.which("node")
    if not node:
        raise AssertionError("必需的 Node.js 缺失，不允许跳过行为门禁")
    try:
        result = subprocess.run(
            [node, str(ENTRY)],
            cwd=str(ROOT),
            env=_clean_node_environment(),
            text=True,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
    except subprocess.TimeoutExpired as error:
        raise AssertionError("Node 行为门禁超时，拒绝报告为通过") from error
    except OSError as error:
        raise AssertionError("Node 行为门禁无法执行：" + str(error)) from error
    receipt = _receipt_from(result.stdout, result.stderr)
    _validate_success(result, receipt)
    return receipt


class StarfleetR8StartupVmTests(unittest.TestCase):
    def test_startup_state_failure_retry_and_refresh_merge(self):
        receipt = run_behavior()
        self.assertGreaterEqual(len(receipt["checks"]), MIN_STARTUP_CHECKS)
        self.assertIn("完整 src/web/app.js", receipt["scope"])
        print(json.dumps(receipt, ensure_ascii=False))

    def test_missing_node_is_hard_failure(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(AssertionError):
                run_behavior()

    def test_timeout_is_hard_failure(self):
        with mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 30)):
            with self.assertRaises(AssertionError):
                run_behavior()

    def test_nonzero_and_invalid_receipts_are_rejected(self):
        valid_receipt = {
            "status": "PASS",
            "engine": "node:vm/full-app.js",
            "checks": [{"name": str(index), "pass": True} for index in range(MIN_STARTUP_CHECKS)],
            "externalRequests": 0,
            "pendingRequests": 0,
            "readyMessages": {"warm": 1, "cold": 1},
        }
        cases = (
            subprocess.CompletedProcess([], 1, json.dumps(valid_receipt), "失败"),
            subprocess.CompletedProcess([], 0, '{"status":"PASS","checks":[]}', ""),
            subprocess.CompletedProcess([], 0, "{}", ""),
            subprocess.CompletedProcess([], 0, "不是 JSON", ""),
            subprocess.CompletedProcess([], 0, "", "没有回执"),
        )
        for result in cases:
            with self.subTest(result=result), mock.patch.object(
                    shutil, "which", return_value="node"), mock.patch.object(
                    subprocess, "run", return_value=result):
                with self.assertRaises(AssertionError):
                    run_behavior()

    def test_node_injection_environment_is_removed_case_insensitively(self):
        receipt = {
            "status": "PASS",
            "engine": "node:vm/full-app.js",
            "checks": [{"name": str(index), "pass": True} for index in range(MIN_STARTUP_CHECKS)],
            "externalRequests": 0,
            "pendingRequests": 0,
            "readyMessages": {"warm": 1, "cold": 1},
        }
        result = subprocess.CompletedProcess([], 0, json.dumps(receipt), "")
        with mock.patch.dict(os.environ, {
                "NODE_PATH": "injected", "node_path": "injected",
                "NODE_OPTIONS": "--require=bad", "Node_Options": "--require=bad"}), \
                mock.patch.object(shutil, "which", return_value="node"), \
                mock.patch.object(subprocess, "run", return_value=result) as run:
            run_behavior()
            passed_env = run.call_args.kwargs["env"]
            self.assertFalse({key for key in passed_env
                              if key.upper() in {"NODE_PATH", "NODE_OPTIONS"}})


if __name__ == "__main__":
    unittest.main()
