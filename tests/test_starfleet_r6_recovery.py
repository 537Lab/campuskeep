"""保存失败后继续编辑、显式重试及权威读回；仅使用 Python 标准库。"""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ["focus", "settings", "plan", "save"]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def validate_receipt(receipt):
    """逐项验收行为证据，不接受只有 PASS 标签的空壳回执。"""
    require(isinstance(receipt, dict), "回执必须为 JSON 对象")
    require(receipt.get("status") == "PASS", "保存恢复回执不是 PASS")
    require(receipt.get("engine") == "node:vm/full-app.js", "回执不是完整产品 VM")
    scenarios = receipt.get("scenarios")
    require(isinstance(scenarios, list) and len(scenarios) == len(SCENARIOS), "场景列表不完整")
    require(all(isinstance(row, dict) for row in scenarios), "场景记录不合格")
    require([row.get("scenario") for row in scenarios] == SCENARIOS, "场景标识不匹配")
    require(all(row.get("status") == "PASS" and type(row.get("checks")) is int
                and row["checks"] > 0 for row in scenarios), "场景检查未全部通过")
    require(isinstance(receipt.get("migration"), list) and receipt["migration"], "缺少旧场景边界映射")
    save = receipt.get("save_fault")
    require(isinstance(save, dict) and save.get("scenario") == "save"
            and save.get("status") == "PASS", "缺少保存行为回执")
    checks = save.get("checks")
    require(isinstance(checks, list) and len(checks) >= 13, "保存行为检查不完整")
    require(all(isinstance(row, dict) and isinstance(row.get("name"), str)
                and row.get("pass") is True for row in checks), "保存行为存在失败检查")
    require(scenarios[-1]["checks"] == len(checks), "检查数量与实际回执不符")
    requests = save.get("requests")
    require(isinstance(requests, list) and len(requests) == 2, "必须恰好执行两次实际 task POST")
    require([row.get("status") for row in requests] == [503, 200], "请求必须先 503 后 200")
    initial, canonical, recovery = save["initial"], save["canonical"], save["recovery"]
    key = initial["key"]
    require(key == "course_synthetic/a b/assignments/1", "任务 key 不匹配")
    require(initial["personal_revision"] == "0" * 64, "初始 revision 不合格")
    require(canonical["personal_revision"] == "1" * 64, "成功 revision 未更新")
    for row in requests:
        body = row["body"]
        require(row.get("completed") is True and row.get("method") == "POST"
                and row.get("url") == "http://campuskeep.synthetic/api/action", "不是预期实际 POST")
        require(body.get("action") == "task" and body.get("key") == key, "保存请求绑定不合格")
        require(re.fullmatch(r"[0-9a-f]{32}", body.get("operation_id", "")) is not None, "缺少 operation_id")
        require(body.get("expected_revision") == initial["personal_revision"], "CAS revision 不匹配")
    old_note = requests[0]["body"]["patch"]["note"]
    new_note = requests[1]["body"]["patch"]["note"]
    require(new_note.startswith(old_note + "\n") and "失败后继续输入中文" in new_note, "重试没有携带后续中文编辑")
    require(canonical["note"] == new_note, "权威记录没有新内容")
    for phase in ("firstPending", "failed", "edited", "retryPending"):
        state = recovery[phase]
        require(state["canonical"] == initial and state["revision"] == initial["personal_revision"], "失败或处理中提前改写权威状态")
        require(state["dirty"] == "true" and "已保存" not in state["badge"]
                and "已保存" not in state["toast"], "失败或处理中虚报已保存")
    require(recovery["failed"]["note"] == old_note and recovery["edited"]["note"] == new_note, "失败后草稿编辑不匹配")
    for phase in ("saved", "reopened", "fresh"):
        state = recovery[phase]
        require(state["key"] == key and state["note"] == new_note
                and state["revision"] == canonical["personal_revision"], "成功或恢复读回不一致")
        require(state["dirty"] == "false" and state["badge"] == "已保存", "成功状态未确认")
    reads = recovery["readback"]
    require(isinstance(reads, list) and reads, "重开缺少权威 GET 证据")
    for read in reads:
        require(read["method"] == "GET" and read["url"] == "http://campuskeep.synthetic/api/state?view=compact", "读回不是权威 state GET")
        tasks = [task for task in read["state"]["tasks"] if task["key"] == key]
        require(tasks == [canonical], "权威 GET 读回不一致")
    return receipt


def run_entry(timeout=45):
    node = shutil.which("node")
    require(bool(node), "必需的 Node.js 不可用；不得跳过行为测试")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"NODE_OPTIONS", "NODE_PATH"}}
    try:
        result = subprocess.run(
            [node, str(ROOT / "tests" / "check_task_save_recovery.cjs")],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AssertionError("Node 保存恢复启动失败或超时：" + str(error)) from error
    require(result.returncode == 0, "Node 非零退出：" + result.stdout + result.stderr)
    require(bool(result.stdout.strip()), "Node 未输出 JSON 回执：" + result.stderr)
    try:
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        return validate_receipt(receipt)
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        raise AssertionError("Node 不合格 JSON 回执：" + str(error)) from error


class StarfleetR6RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 真正执行一次入口，其他测试仅用内存变体验证门禁拒绝错误证据。
        cls.receipt = run_entry()

    def test_failed_save_edit_retry_and_authoritative_reopen(self):
        validate_receipt(self.receipt)
        save = self.receipt["save_fault"]
        print(json.dumps({"status": self.receipt["status"], "scenarios": self.receipt["scenarios"],
                          "post_statuses": [row["status"] for row in save["requests"]],
                          "revision": save["canonical"]["personal_revision"],
                          "reopened_note": save["recovery"]["reopened"]["note"]}, ensure_ascii=False))

    def test_missing_node_and_launch_failure_are_hard_failures(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with self.assertRaisesRegex(AssertionError, "Node.js 不可用"):
                run_entry()
        for error in (FileNotFoundError("node"), subprocess.TimeoutExpired("node", 45)):
            with self.subTest(error=type(error).__name__), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(subprocess, "run", side_effect=error):
                with self.assertRaisesRegex(AssertionError, "启动失败或超时"):
                    run_entry()

    def test_nonzero_empty_and_malformed_receipts_are_hard_failures(self):
        cases = [(1, json.dumps(self.receipt)), (0, ""), (0, " \n\t"),
                 (0, "not-json"), (0, "null"), (0, "[]"), (0, "{}"), (0, '{"status":"PASS"}')]
        for code, stdout in cases:
            with self.subTest(code=code, stdout=stdout[:40]), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, stdout, "diagnostic")):
                with self.assertRaises(AssertionError):
                    run_entry()

    def test_incomplete_or_false_recovery_receipts_are_rejected(self):
        variants = []
        for phase in ("firstPending", "failed", "retryPending"):
            receipt = copy.deepcopy(self.receipt)
            receipt["save_fault"]["recovery"][phase]["badge"] = "已保存"
            variants.append(receipt)
        for phase in ("saved", "reopened", "fresh"):
            receipt = copy.deepcopy(self.receipt)
            receipt["save_fault"]["recovery"][phase]["note"] = "旧内容"
            variants.append(receipt)
        for field, value in (("requests", []), ("checks", []), ("canonical", {})):
            receipt = copy.deepcopy(self.receipt)
            receipt["save_fault"][field] = value
            variants.append(receipt)
        receipt = copy.deepcopy(self.receipt)
        receipt["save_fault"]["recovery"]["readback"] = []
        variants.append(receipt)
        for index, receipt in enumerate(variants):
            with self.subTest(variant=index), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(receipt), "")):
                with self.assertRaises(AssertionError):
                    run_entry()

    def test_environment_cleans_node_injection_case_insensitively(self):
        with mock.patch.dict(os.environ, {"node_path": "bad", "Node_Options": "--bad"}), mock.patch.object(shutil, "which", return_value="node"), mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(self.receipt), "")) as run:
            run_entry()
            self.assertFalse({"NODE_PATH", "NODE_OPTIONS"} & {key.upper() for key in run.call_args.kwargs["env"]})


if __name__ == "__main__":
    unittest.main()
