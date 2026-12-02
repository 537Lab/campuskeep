"""纯 Node VM 真实学生待交体验门禁：防止过度防御把正常作业打成待核对或滞留已处理项。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StarfleetR4PendingTests(unittest.TestCase):
    def test_clean_human_pending_experience_no_excessive_verify(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "缺少 Node.js 运行时")
        env = {k: v for k, v in os.environ.items() if k.upper() not in {"NODE_PATH", "NODE_OPTIONS"}}
        res = subprocess.run(
            [node, str(ROOT / "tests" / "check_starfleet_r4_pending.cjs")],
            cwd=str(ROOT),
            env=env,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, (res.stdout or "") + (res.stderr or ""))
        receipt = json.loads((res.stdout or "").strip().splitlines()[-1])
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["externalRequests"], 0)
        self.assertGreaterEqual(len(receipt["checks"]), 15)
        self.assertTrue(all(c["pass"] is True for c in receipt["checks"]))


if __name__ == "__main__":
    unittest.main()
