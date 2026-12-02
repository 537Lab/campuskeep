"""R7 UX 完整 app.js 行为回归；无 Node、超时或无回执均硬失败。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StarfleetR7UxPolishTests(unittest.TestCase):
    def test_full_app_ux_behaviors(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "必需的 Node.js 不可用，不得跳过")
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
        result = subprocess.run(
            [node, str(ROOT / "tests/check_starfleet_r7_ux_polish.cjs")],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(result.stdout.strip(), "行为测试必须输出回执")
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["engine"], "node:vm/full-app.js")
        self.assertIn("模拟", receipt["scope"])
        self.assertEqual(receipt["externalRequests"], 0)
        self.assertTrue(receipt["checks"])
        self.assertTrue(all(item["pass"] is True for item in receipt["checks"]), receipt)
        print(json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
