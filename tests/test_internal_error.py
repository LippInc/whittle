"""A bug in whittle ends in one sentence, a saved traceback and exit code 70, never a raw traceback; Ctrl-C still ends
with 130.

Run from the repository root with only the standard library:   python -m unittest tests.test_internal_error -v
"""
import contextlib
import io
import os
import re
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.cli import main  # noqa: E402
from whittlelib.runner import Runner  # noqa: E402

INPUT = b'line one\nline two\nline three\n'
SAVED = re.compile(r'details in (.+)$')


class InternalError(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, 'input.txt')
        with open(self.path, 'wb') as f:
            f.write(INPUT)

    def run_main(self, mode, args, failure, run_as=None):
        """main() with `failure` raised by `mode`, a name in whittlelib.cli: a mode, or a setup step with the mode
        `run_as`: (what it exited with, what it printed to stderr)."""
        stderr = io.StringIO()
        with mock.patch(f'whittlelib.cli.{mode}', side_effect=failure), contextlib.redirect_stderr(stderr):
            try:
                code = main([run_as or mode, *args, '--', sys.executable, '-c', 'pass'])
            except SystemExit as stop:
                code = stop.code
        return code, stderr.getvalue()

    def assert_one_sentence(self, mode, args, failure, name, message, run_as=None):
        code, said = self.run_main(mode, args, failure, run_as)
        self.assertEqual(code, 70, said)
        lines = said.splitlines()
        self.assertEqual(len(lines), 1, said)
        self.assertTrue(lines[0].startswith(f'whittle: internal error ({name}: {message});'), said)
        self.assertIn('this is a bug in whittle, not in your command', said)
        self.assertNotIn('Traceback', said)
        saved = SAVED.search(lines[0])
        self.assertTrue(saved, said)
        self.addCleanup(os.remove, saved.group(1))
        with open(saved.group(1), encoding='utf-8') as f:
            details = f.read()
        self.assertIn('Traceback (most recent call last)', details)
        self.assertIn(f'{name}: {message}', details)
        self.assertIn('Python: ' + sys.version, details)
        self.assertIn(run_as or mode, details.split('whittle arguments:')[1])
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), INPUT)  # the user's file is as it was

    def test_a_bug_in_shrink_is_one_sentence_and_70(self):
        self.assert_one_sentence('shrink', [self.path], RuntimeError('boom\nsecond line'), 'RuntimeError', 'boom')

    def test_a_bug_in_check_is_one_sentence_and_70(self):
        self.assert_one_sentence('check', [], ValueError('bad value'), 'ValueError', 'bad value')

    def test_a_long_message_is_cut_at_200_characters(self):
        code, said = self.run_main('shrink', [self.path], ValueError('k' * 500))
        self.addCleanup(os.remove, SAVED.search(said).group(1))
        self.assertEqual(code, 70)
        self.assertIn('(ValueError: ' + 'k' * 200 + ');', said)

    def test_a_report_that_cannot_be_written_still_says_it(self):
        with mock.patch('tempfile.mkstemp', side_effect=PermissionError(13, 'Permission denied')):
            code, said = self.run_main('shrink', [self.path], RuntimeError('boom'))
        self.assertEqual(code, 70, said)
        self.assertEqual(len(said.splitlines()), 1, said)
        self.assertIn('whittle: internal error (RuntimeError: boom);', said)
        self.assertIn('the details could not be saved', said)

    def test_a_sentence_of_no_class_ends_with_3_never_1(self):
        # 1 says that there is an answer and it is not verified; a bare SystemExit with a sentence has no answer
        code, said = self.run_main('shrink', [self.path], SystemExit('whittle: that is not something to shrink'))
        self.assertEqual((code, said), (3, 'whittle: that is not something to shrink\n'))

    def test_a_bug_in_the_cleanup_is_one_sentence_and_70_and_the_answer_stays_printed(self):
        closes = Runner.close

        def close_then_break(runner):
            closes(runner)  # the work folders go, as they must even here
            runner.workspace.not_put_back.append('whittle: a line the end says of the user folders')
            raise RuntimeError('close broke')
        handlers = {name: signal.getsignal(getattr(signal, name)) for name in ('SIGTERM', 'SIGINT')}
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(Runner, 'close', close_then_break), contextlib.redirect_stderr(stderr), \
                contextlib.redirect_stdout(stdout):
            try:
                code = main(['check', '--runs', '1', '--', sys.executable, '-c', 'pass'])
            except SystemExit as stop:
                code = stop.code
        said = stderr.getvalue()
        self.assertEqual(code, 70, said)
        self.assertNotIn('Traceback', said)
        self.assertIn('whittle: internal error (RuntimeError: close broke);', said)
        match = SAVED.search(said.splitlines()[-1])
        self.assertTrue(match, said)
        self.addCleanup(os.remove, match.group(1))
        with open(match.group(1), encoding='utf-8') as f:
            self.assertIn('RuntimeError: close broke', f.read())
        self.assertIn('whittle: a line the end says of the user folders', said)  # the restore lines still ran
        self.assertIn('x  ', stdout.getvalue())  # the answer printed before stays printed
        for name, before in handlers.items():  # the signal handlers are back
            self.assertEqual(signal.getsignal(getattr(signal, name)), before)

    def test_ctrl_c_still_ends_with_130(self):
        code, said = self.run_main('shrink', [self.path], KeyboardInterrupt())
        self.assertEqual(code, 130, said)
        self.assertNotIn('internal error', said)

    def test_a_bug_while_starting_is_one_sentence_and_70(self):
        # before any run: reading what an earlier whittle left (recover), starting the runner
        self.assert_one_sentence('recover', [self.path], RuntimeError('setup broke'), 'RuntimeError', 'setup broke',
                                 run_as='shrink')

    def test_a_folder_whittle_cannot_use_while_starting_is_one_sentence_and_4(self):
        code, said = self.run_main('recover', [self.path], PermissionError(13, 'Permission denied', 'locked'), 'shrink')
        self.assertEqual((code, said), (4, 'whittle: Permission denied: locked\n'))


if __name__ == '__main__':
    unittest.main()

