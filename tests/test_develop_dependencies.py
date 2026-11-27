import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tools import develop


class DependencyPythonTests(unittest.TestCase):
    def test_configured_python_wins_over_current_environment(self):
        with mock.patch.dict(develop.os.environ, {'CAMPUSKEEP_DEPENDENCY_PYTHON': '/chosen/python'}), \
             mock.patch.object(develop.importlib.util, 'find_spec', return_value=object()) as find_spec, \
             mock.patch.object(Path, 'is_file', return_value=True), \
             mock.patch.object(develop.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(develop.dependency_python(), '/chosen/python')
            find_spec.assert_not_called()
            run.assert_called_once_with(['/chosen/python', '-B', '-c', 'import pypdf,typing_extensions'], capture_output=True)

    def test_invalid_config_never_falls_back(self):
        for configured, exists, result in [('/missing', False, None), ('/broken', True, 1), ('', False, None)]:
            with self.subTest(configured=configured), \
                 mock.patch.dict(develop.os.environ, {'CAMPUSKEEP_DEPENDENCY_PYTHON': configured}), \
                 mock.patch.object(develop.importlib.util, 'find_spec', return_value=object()) as find_spec, \
                 mock.patch.object(Path, 'is_file', return_value=exists), \
                 mock.patch.object(develop.subprocess, 'run', return_value=subprocess.CompletedProcess([], result)):
                with self.assertRaises(RuntimeError):
                    develop.dependency_python()
                find_spec.assert_not_called()

    def test_unexecutable_config_never_falls_back(self):
        with mock.patch.dict(develop.os.environ, {'CAMPUSKEEP_DEPENDENCY_PYTHON': '/bad/python'}), \
             mock.patch.object(Path, 'is_file', return_value=True), \
             mock.patch.object(develop.importlib.util, 'find_spec', return_value=object()) as find_spec, \
             mock.patch.object(develop.subprocess, 'run', side_effect=OSError('cannot execute')):
            with self.assertRaises(RuntimeError):
                develop.dependency_python()
            find_spec.assert_not_called()

    def test_unconfigured_uses_current_python_first(self):
        with mock.patch.dict(develop.os.environ, {}, clear=True), \
             mock.patch.object(develop.importlib.util, 'find_spec', return_value=object()), \
             mock.patch.object(develop.subprocess, 'run') as run:
            self.assertEqual(develop.dependency_python(), develop.sys.executable)
            run.assert_not_called()

    def test_unconfigured_cache_fallback_uses_no_bytecode(self):
        with mock.patch.dict(develop.os.environ, {}, clear=True), \
             mock.patch.object(develop.importlib.util, 'find_spec', return_value=None), \
             mock.patch.object(develop, 'user_home', return_value=Path('/home/example')), \
             mock.patch.object(Path, 'is_file', return_value=True), \
             mock.patch.object(develop.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            expected = '/home/example/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3'
            self.assertEqual(develop.dependency_python(), expected)
            run.assert_called_once_with([expected, '-B', '-c', 'import pypdf,typing_extensions'], capture_output=True)

    def test_vendor_probe_uses_no_bytecode(self):
        with mock.patch.object(develop, 'dependency_python', return_value='/chosen/python'), \
             mock.patch.object(develop.subprocess, 'check_output', return_value=json.dumps({})) as output:
            self.assertEqual(develop.vendor_dependencies(Path('/unused')), {})
            args, kwargs = output.call_args
            self.assertEqual(args[0][:3], ['/chosen/python', '-B', '-c'])
            self.assertTrue(kwargs['text'])


if __name__ == '__main__':
    unittest.main()
