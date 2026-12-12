"""真实 CI 的受限结构合约；静态检查不是远端双平台运行证据。"""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/test.yml"
FORMAL_MIGRATION_DOCS = (
    ROOT / "docs/migration/README.md",
    ROOT / "docs/migration/provenance.json",
    ROOT / "docs/migration/validation.json",
)
GATES = (
    "test_starfleet_r1_frontend.py", "test_starfleet_r3_draft_vm.py",
    "test_starfleet_r4_pending.py", "test_starfleet_r4_theme_vm.py",
    "test_starfleet_r5_save_vm.py",
)
NEW_GATES = (
    "test_starfleet_r6_save_order.py",
    "test_starfleet_r6_recovery.py",
    "test_starfleet_r7_ux_polish.py",
    "test_starfleet_r8_startup_vm.py",
)
UNIT_MODULES = (
    "test_windows_compat test_calendar_export test_timetable_import test_semester_archive test_demo_semester "
    "test_astra_state test_astra_store test_astra_requirements test_backup "
    "test_batch_download_and_import test_macos_release_packaging test_new_user_e2e_flow "
    "test_app_updater test_v68_upgrades test_state_perf_cache test_app_updater_rollback_ready test_cloud_export_no_hardlink"
)
# 明确许可本轮测试用到的标准库；新增导入需要显式审查，不依赖 Python 3.10 属性。
PY_STDLIB = set("ast collections contextlib copy datetime functools hashlib io itertools json math os pathlib re shutil subprocess sys tempfile textwrap time traceback types typing unittest warnings".split())
NODE_BUILTINS = {"node:assert/strict", "node:assert", "node:fs", "node:path", "node:vm", "node:util"}
# 回执可如实声明未清零的历史浏览器债务；禁止的是导入与执行，不是提及名称。
FORBIDDEN = re.compile(r"\b(?:chromium|firefox|webkit|browser)\s*\.\s*(?:launch|connect|newPage)\s*\(|\b(?:npm|npx|pnpm|yarn)\s+(?:install|ci|exec|add)\b", re.I)
REQUIRE = re.compile(r"\brequire\s*\(\s*(['\"])([^'\"]+)\1\s*\)")


def checked_source(path):
    path = path.resolve()
    if ROOT not in path.parents or not path.is_file():
        raise AssertionError("本地依赖缺失或越界：" + str(path))
    source = path.read_text(encoding="utf-8")
    if FORBIDDEN.search(source):
        raise AssertionError("零外依入口不得引入浏览器或包安装：" + str(path))
    return source


def check_js_source(source):
    if FORBIDDEN.search(source):
        raise AssertionError("禁止浏览器执行或包安装")
    imports = REQUIRE.findall(source)
    # 仅接受可静态追踪的直接 require；禁止动态导入及绕过闭包的加载器。
    remainder = REQUIRE.sub("", source)
    if re.search(r"\brequire\s*\(|\bimport\s*(?:\(|[^\n]*\bfrom\b)|\b(?:createRequire|_compile|child_process)\b", remainder):
        raise AssertionError("无法审查的动态加载或子进程")
    for _, name in imports:
        if name not in NODE_BUILTINS and not name.startswith("./"):
            raise AssertionError("非许可 Node 内置或相对模块：" + name)
    return [name for _, name in imports if name.startswith("./")]


def dependency_closure(entry):
    """遍历 Python 本地导入、CJS 入口与相对 require；不执行被扫描代码。"""
    pending = [entry]
    seen = set()
    scripts = set()
    while pending:
        path = pending.pop().resolve()
        if path in seen:
            continue
        seen.add(path)
        source = checked_source(path)
        if path.suffix == ".cjs":
            scripts.add(path)
            for name in check_js_source(source):
                dependency = path.parent / name
                if not dependency.suffix:
                    dependency = dependency.with_suffix(".cjs")
                pending.append(dependency)
            continue
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    raise AssertionError("需显式审查相对 Python 导入：" + str(path))
                names = [node.module or ""]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"__import__", "eval", "exec"}:
                raise AssertionError("禁止动态 Python 加载：" + str(path))
            for name in names:
                root = name.split(".")[0]
                if root not in PY_STDLIB:
                    candidates = [ROOT / "tests" / (root + ".py"), ROOT / "src" / (root + ".py")]
                    local = next((item for item in candidates if item.is_file()), None)
                    if local is None:
                        raise AssertionError("第三方或不可达 Python 导入：" + name)
                    pending.append(local)
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                if value.endswith(".cjs") and "\n" not in value:
                    pending.append(ROOT / (value if value.startswith("tests/") else "tests/" + value))
                # 同进程 Node -e 探针内的 require 也属于可达闭包。
                if "require(" in value:
                    for name in check_js_source(value):
                        pending.append(ROOT / name)
    if not scripts:
        raise AssertionError("行为入口未连接实际 CJS 模块：" + str(entry))
    return seen


def job_blocks(source):
    # 只支持仓库当前缩进结构；结构漂移时硬失败，绝不猜测通用 YAML 语义。
    matches = list(re.finditer(r"^  ([\w-]+):\s*$", source, re.M))
    return {match.group(1): source[match.end(): matches[i + 1].start() if i + 1 < len(matches) else len(source)]
            for i, match in enumerate(matches)}


def gate_command(name):
    return 'python -m unittest discover -s tests -p "' + name + '"'


def check_job_gate_order(block, names=None):
    """逐 job 检查实际独立执行入口；注释中的文件名不能充当门禁。"""
    steps = re.split(r"^      - ", block, flags=re.M)[1:]
    runs = [re.findall(r"^        run: (.+)$", "      - " + step, re.M)
            for step in steps]
    unit_command = "python -m unittest " + UNIT_MODULES
    units = [i for i, commands in enumerate(runs) if commands == [unit_command]]
    if len(units) != 1:
        raise AssertionError("常规测试入口必须唯一")
    setup = [i for i, step in enumerate(steps)
             if step.startswith("uses: actions/setup-node@v4")]
    if len(setup) != 1:
        raise AssertionError("Node 设置入口必须唯一")
    if names is None:
        names = ("test_starfleet_r5_ci_contract.py",) + GATES + NEW_GATES
    for name in names:
        command = gate_command(name)
        located = [i for i, commands in enumerate(runs) if commands == [command]]
        # 同一步重复命令或其他步骤重复执行，也不能被唯一性检查漏掉。
        if len(located) != 1 or block.count(command) != 1:
            raise AssertionError("门禁执行入口必须唯一：" + name)
        if not setup[0] < located[0] < units[0]:
            raise AssertionError("门禁必须在 Node 设置后、常规测试前：" + name)


class StarfleetR5CiContractTests(unittest.TestCase):
    def test_real_jobs_have_node_fixed_gates_and_preserved_responsibilities(self):
        source = WORKFLOW.read_text(encoding="utf-8")
        jobs = job_blocks(source)
        self.assertEqual(set(jobs), {"test-macos", "test-windows"})
        self.assertNotRegex(source, r"continue-on-error|\bif:|\bnpm\b|\bnpx\b|\b(?:pip|pnpm|yarn)\s+install|\|\|\s*true")
        for job, runner, separator in (("test-macos", "macos-15", ":"), ("test-windows", "windows-latest", ";")):
            with self.subTest(job=job):
                block = jobs[job]
                self.assertIn("runs-on: " + runner, block)
                self.assertIn("python-version: ['3.11', '3.12']", block)
                self.assertIn("python-version: ${{ matrix.python-version }}", block)
                self.assertIn("PYTHONPATH: src" + separator + "tests", block)
                self.assertIn("run: python -m unittest " + UNIT_MODULES, block)
                self.assertIn("run: python tools/release_audit.py --tree-only --public-files-only", block)
                steps = re.split(r"^      - ", block, flags=re.M)[1:]
                setup = [i for i, step in enumerate(steps) if step.startswith("uses: actions/setup-node@v4")]
                self.assertEqual(len(setup), 1)
                self.assertRegex(steps[setup[0]], r"node-version: ['\"]22['\"]")
                for name in ("test_starfleet_r5_ci_contract.py",) + GATES:
                    command = 'run: python -m unittest discover -s tests -p "' + name + '"'
                    located = [i for i, step in enumerate(steps) if command in step]
                    self.assertEqual(len(located), 1, name)
                    self.assertLess(setup[0], located[0])
                    self.assertEqual(re.findall(r"^        run: (.+)$", "      - " + steps[located[0]], re.M), [command[5:]])

    def test_each_real_job_has_unique_gates_before_regular_tests(self):
        jobs = job_blocks(WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(set(jobs), {"test-macos", "test-windows"})
        for job in ("test-macos", "test-windows"):
            for name in ("test_starfleet_r5_ci_contract.py",) + GATES + NEW_GATES:
                with self.subTest(job=job, entry=name):
                    check_job_gate_order(jobs[job], (name,))

    def test_in_memory_removal_duplication_and_late_gate_are_rejected(self):
        jobs = job_blocks(WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(set(jobs), {"test-macos", "test-windows"})
        for job in ("test-macos", "test-windows"):
            # 仅构造内存中的完整基准；真实工作流仍由独立测试直接验收，不能借此补绿。
            baseline = jobs[job]
            anchor = re.search(r"^      - name: Run .*unit tests[^\n]*\n", baseline, re.M)
            self.assertIsNotNone(anchor, job)
            missing = "".join(
                "      - name: 内存门禁基准 " + name + "\n"
                "        run: " + gate_command(name) + "\n"
                for name in NEW_GATES if gate_command(name) not in baseline)
            baseline = baseline[:anchor.start()] + missing + baseline[anchor.start():]
            check_job_gate_order(baseline)
            for name in NEW_GATES:
                line = "        run: " + gate_command(name) + "\n"
                without = baseline.replace(line, "", 1)
                self.assertNotEqual(without, baseline)
                variants = {
                    "missing": without,
                    "duplicate": baseline + "      - name: 重复门禁\n" + line,
                    "late": without + "      - name: 延迟门禁\n" + line,
                    "comment_only": baseline.replace(line, "        # " + gate_command(name) + "\n", 1),
                }
                for mutation, source in variants.items():
                    with self.subTest(job=job, entry=name, mutation=mutation):
                        with self.assertRaisesRegex(AssertionError, re.escape(name)):
                            check_job_gate_order(source)

    def test_formal_workflow_and_migration_docs_are_present(self):
        self.assertTrue(WORKFLOW.is_file())
        source = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("jobs:", source)
        self.assertNotIn("github/workflows/test.yml", source.replace(".github/workflows/test.yml", ""))
        if (ROOT / "docs/migration").is_dir():
            for document in FORMAL_MIGRATION_DOCS:
                with self.subTest(document=document):
                    self.assertTrue(document.is_file())
                    self.assertTrue(document.read_text(encoding="utf-8").strip())
            self.assertEqual(list((ROOT / "docs/migration").glob("starfleet-*.json")), [])
            self.assertEqual(list((ROOT / "docs/migration").glob("starfleet-*.md")), [])
        self.assertFalse((ROOT / "github").exists())

    def check_entry(self, name):
        entry = ROOT / "tests" / name
        tree = ast.parse(checked_source(entry))
        self.assertTrue(any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")
                            for node in ast.walk(tree)), "禁止空测试入口：" + name)
        self.assertNotRegex(entry.read_text(encoding="utf-8"), r"@(?:unittest\.)?skip|skipTest\(")
        dependency_closure(entry)

    def test_existing_behavior_dependency_closures(self):
        for name in GATES[:-1]:
            with self.subTest(entry=name):
                self.check_entry(name)

    def test_r5_save_dependency_closure_requires_integration(self):
        self.check_entry(GATES[-1])

    def test_r6_and_r8_behavior_dependency_closures(self):
        for name in NEW_GATES:
            with self.subTest(entry=name):
                self.check_entry(name)

    def test_dependency_guard_rejects_packages_browsers_and_dynamic_loading(self):
        for source in ("require('some-third-party');", "require('playwright');", "require('node:child_process');",
                       "require(variable);", "import('node:fs');"):
            with self.subTest(source=source), self.assertRaises(AssertionError):
                check_js_source(source)
        self.assertEqual(check_js_source("require('node:vm'); require('./local.cjs');"), ["./local.cjs"])
        self.assertIsNotNone(FORBIDDEN.search("npm install"))


if __name__ == "__main__":
    unittest.main()
