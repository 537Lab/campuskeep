"""The native diagnostic must never exit green for partial acceptance."""
import ast
from pathlib import Path
import unittest


class NativeCompletionGate(unittest.TestCase):
    def test_native_exit_tracks_full_status_not_just_process_success(self):
        tree = ast.parse((Path(__file__).with_name('run_student_workflow_native.py')).read_text())
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
        final_return = main.body[-1]
        if not isinstance(final_return, ast.Return) or final_return.value is None:
            self.fail('native main must end with its explicit completion gate')
        expression = compile(ast.Expression(final_return.value), '<native-completion-gate>', 'eval')
        for status, run_exit, unchanged, expected in [
            ('PARTIAL_SCOPED', 0, True, 2),
            ('FAIL', 0, True, 2),
            ('PASS_SCOPED', 0, True, 0),
            ('PASS_SCOPED', 2, True, 2),
            ('PASS_SCOPED', 0, False, 2),
        ]:
            with self.subTest(status=status, run_exit=run_exit, unchanged=unchanged):
                summary = dict(status=status, run_exit=run_exit, source_hashes_unchanged=unchanged)
                self.assertEqual(eval(expression, {'summary': summary}), expected)


if __name__ == '__main__':
    unittest.main()
