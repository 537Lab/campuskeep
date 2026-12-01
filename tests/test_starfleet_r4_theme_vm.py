"""纯标准库主题行为门禁：缺运行时、超时、空回执及任一断言失败均硬失败。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def run_entry(args=(), timeout=20):
    node = shutil.which("node")
    if not node:
        raise AssertionError("必需的 Node.js 不可用；不得跳过主题行为门禁")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
    result = subprocess.run(
        [node, str(ROOT / "tests" / "check_theme_commit.cjs")] + list(args),
        cwd=str(ROOT), env=env, text=True, encoding="utf-8",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
    )
    if not result.stdout.strip():
        raise AssertionError("主题场景没有 JSON 回执：" + result.stderr)
    receipt = json.loads(result.stdout.strip().splitlines()[-1])
    if not isinstance(receipt.get("checks"), list) or not receipt["checks"]:
        raise AssertionError("主题回执缺少非空检查列表")
    if "模拟" not in receipt.get("scope", "") or "不等于真实布局与原生验收" not in receipt["scope"]:
        raise AssertionError("主题回执必须明确模拟边界")
    return result, receipt


def require_success(result, receipt):
    if (result.returncode != 0 or receipt.get("status") != "PASS"
            or any(item.get("pass") is not True for item in receipt["checks"])):
        raise AssertionError(result.stdout + result.stderr)


class StarfleetR4ThemeVmTests(unittest.TestCase):
    def test_same_process_positive_mutation_positive_isolation(self):
        # 不重载模块：检查真实导出夹具、VM 拦截及三次执行后的清理。
        source = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {fixture} = require('./tests/starfleet_r3_draft_harness.cjs');
const {scenario} = require('./tests/starfleet_r4_theme_harness.cjs');
const before = structuredClone(fixture);
const originalRun = vm.runInContext;
(async () => {
  const receipts = [];
  for (const mutation of [false, true, false]) {
    const receipt = await scenario(mutation);
    assert.equal(receipt.status, mutation ? 'FAIL' : 'PASS');
    assert.equal(receipt.pendingTimers, 0);
    assert.equal(receipt.externalRequests, 0);
    assert.deepEqual(fixture, before);
    assert.equal(vm.runInContext, originalRun);
    receipts.push(receipt);
  }
  // 强制加载异常也必须恢复临时 VM 拦截，不得污染下一个场景。
  const brokenRun = function () { throw Error('synthetic_vm_load_failure'); };
  vm.runInContext = brokenRun;
  try {
    await assert.rejects(scenario(true), /synthetic_vm_load_failure/);
    assert.equal(vm.runInContext, brokenRun);
  } finally { vm.runInContext = originalRun; }
  assert.deepEqual(fixture, before);
  console.log(JSON.stringify({statuses: receipts.map(r => r.status),
    fixtureUnchanged: true, vmRestored: true, pendingTimers: 0}));
})().catch(error => { console.error(error.stack || error); process.exitCode = 1; });
"""
        node = shutil.which("node")
        self.assertIsNotNone(node, "必需的 Node.js 不可用，不得跳过")
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
        result = subprocess.run([node, "-e", source], cwd=str(ROOT), env=env,
                                text=True, encoding="utf-8", stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["statuses"], ["PASS", "FAIL", "PASS"])
        self.assertTrue(receipt["fixtureUnchanged"])
        self.assertTrue(receipt["vmRestored"])
        self.assertEqual(receipt["pendingTimers"], 0)

    def test_real_theme_button_rejects_captured_old_get(self):
        result, receipt = run_entry()
        require_success(result, receipt)
        self.assertEqual(receipt["observed"], {"stored": "dark", "state": "dark", "appearance": "dark"})
        self.assertEqual(receipt["pendingTimers"], 0)
        self.assertEqual(receipt["externalRequests"], 0)
        print(json.dumps(receipt, ensure_ascii=False))

    def test_memory_mutation_is_rejected_by_same_oracle(self):
        result, receipt = run_entry(["--mutate-no-stale-protection"])
        self.assertNotEqual(result.returncode, 0, "移除防旧读保护后必须失败")
        self.assertEqual(receipt["status"], "FAIL")
        self.assertTrue(receipt["mutation"])
        self.assertEqual(receipt["observed"]["stored"], "dark")
        self.assertEqual(receipt["observed"]["state"], "light")
        with self.assertRaises(AssertionError):
            require_success(result, receipt)

    def test_missing_node_is_hard_failure(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaises(AssertionError):
                run_entry()

    def test_timeout_is_hard_failure(self):
        with mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", side_effect=subprocess.TimeoutExpired("node", 20)):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_entry()

    def test_empty_or_failed_receipts_are_hard_failures(self):
        for stdout in ("", "{}", '{"checks":[]}'):
            with self.subTest(stdout=stdout), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(
                    subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "")):
                with self.assertRaises(AssertionError):
                    run_entry()
        bad = {"status": "PASS", "checks": [{"pass": False}]}
        with self.assertRaises(AssertionError):
            require_success(subprocess.CompletedProcess([], 0, "", ""), bad)

    def test_node_environment_is_sanitized(self):
        receipt = {"checks": [{"pass": True}], "scope": "模拟证据不等于真实布局与原生验收"}
        with mock.patch.dict(os.environ, {"NODE_PATH": "poison", "NODE_OPTIONS": "--bad-option"}), mock.patch.object(
                shutil, "which", return_value="node"), mock.patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(receipt), "")) as run:
            run_entry()
            self.assertFalse({"NODE_PATH", "NODE_OPTIONS"} & set(run.call_args.kwargs["env"]))


if __name__ == "__main__":
    unittest.main()
