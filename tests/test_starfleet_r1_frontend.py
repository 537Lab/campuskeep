"""标准库 Python 与内置 Node VM 验证真实产品脚本的草稿导航。"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]



class FrontendRouteStateTests(unittest.TestCase):
    def run_browser_scenario(self, scenario):
        node = shutil.which("node")
        self.assertIsNotNone(node, "行为验收需要 Node.js，缺少 Node 必须失败，不能跳过")
        result = subprocess.run(
            [node, str(ROOT / "tests" / "starfleet_frontend_harness.cjs"), scenario],
            cwd=str(ROOT),
            env=dict(os.environ),
            text=True,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, (result.stdout or "") + (result.stderr or ""))
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["scenario"], scenario)
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["pendingTimers"], 0)
        self.assertEqual(receipt["externalRequests"], 0)
        self.assertEqual(receipt["actions"], [])
        print("Node VM 回执：" + json.dumps(receipt, ensure_ascii=False))

    def test_back_cancel_then_discard_preserves_history(self):
        self.run_browser_scenario("back")

    def test_forward_cancel_then_discard_preserves_history(self):
        self.run_browser_scenario("forward")

    def test_internal_navigation_guards_once_and_commits_once(self):
        self.run_browser_scenario("internal")

    def test_route_parameters_survive_guard_and_roundtrip(self):
        self.run_browser_scenario("parameters")

    def test_multi_entry_back_restores_exact_history_position(self):
        self.run_browser_scenario("multi_step")

    def test_reload_keeps_history_guard_positions(self):
        self.run_browser_scenario("reload")

    def test_navigation_while_history_restoration_is_pending(self):
        self.run_browser_scenario("race")

    def test_polling_preserves_nodes_focus_selection_and_composition(self):
        self.run_browser_scenario("polling")

    def test_unknown_history_direction_and_restore_timeout_behavior(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "行为验收需要 Node.js，缺少 Node 必须失败，不能跳过")
        result = subprocess.run(
            [node, str(ROOT / "tests/check_starfleet_r6_save_order.cjs"), "--routes"],
            cwd=str(ROOT),
            env={key: value for key, value in os.environ.items()
                 if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}},
            text=True, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
        )
        self.assertEqual(result.returncode, 0, (result.stdout or "") + (result.stderr or ""))
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["engine"], "node:vm/full-app.js")
        self.assertEqual(len(receipt["checks"]), 5)
        self.assertTrue(all(item["pass"] is True for item in receipt["checks"]))
        self.assertEqual(receipt["externalRequests"], 0)
        self.assertEqual(receipt["pendingRequests"], 0)
        print("Node VM 回执：" + json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
