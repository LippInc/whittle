"""What whittle's exit code says: one test per row of the README's table "Exit codes", each running whittle as a program.

    0 a verified answer (check: one way)   1 an answer that is NOT verified (check: more ways than one)
    2 a usage error   3 refused: because of what the command does   4 a file or folder problem
    70 a bug in whittle   128 + N stopped by signal N

Run from the repository root:   python -m unittest discover -s tests -p test_exit_codes.py
"""
import os
import signal
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from test_cli import DRIFTS, PY, WHITTLE, CliTest, fixture, whittle  # noqa: E402


class ExitCodeTest(CliTest):
    def failing_input(self, name='in.txt'):
        return self.write(name, 'a\nb\nBOOM\nc\n')

    def assertExits(self, code, out, wanted, said=None):
        self.assertEqual(code, wanted, out)
        self.assertNotIn('Traceback', out)
        if said is not None:
            self.assertIn(said, out)

    # 0
    def test_a_verified_answer_is_0_and_named_whittled(self):
        path = self.failing_input()
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 0, 'verified: fails as the target')
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'in.whittled.txt')), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.unverified.txt')), out)

    def test_a_verified_diff_is_0(self):
        good, bad = self.write('good.txt', 'a\nb\n'), self.write('bad.txt', 'a\nb\nBOOM\n')
        code, out = whittle('diff', good, bad, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 0, 'verified')

    def test_a_max_runs_stop_that_checked_out_is_still_0_and_named_whittled(self):
        # the name follows `verified` and nothing else: a stop at --max-runs can still be verified
        lines = ''.join(f'line {i}\n' for i in range(100)) + 'BOOM\n'
        path = self.write('big.txt', lines)
        code, out = whittle('shrink', path, '--max-runs', '6', '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'big.whittled.txt')), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'big.unverified.txt')), out)

    def test_a_check_whose_runs_all_end_alike_is_0(self):
        code, out = whittle('check', '--runs', '2', '--', PY, '-c', 'pass')
        self.assertExits(code, out, 0)

    # 1
    def test_an_answer_that_is_not_verified_is_1_and_named_unverified(self):
        script, log = self.write('drifts.py', DRIFTS), self.write('seen.log', '')
        path = self.write('in.txt', 'x\nBAD\ny\n')
        code, out = whittle('shrink', path, '--runs', '2', '-j', '1', '--', PY, script, '{}', log)
        self.assertExits(code, out, 1, 'NOT verified')
        self.assertTrue(os.path.isfile(os.path.join(self.dir, 'in.unverified.txt')), out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'in.whittled.txt')), out)
        self.assertIn('in.unverified.txt', out)  # the `saved to` line names the real file

    def test_a_check_whose_runs_end_in_more_than_one_way_is_1(self):
        counter = self.write('counter.txt', '0')
        code, out = whittle('check', '--runs', '4', '-j', '1', '--', PY, fixture('flaky.py'), counter)
        self.assertExits(code, out, 1)

    # 2
    def test_a_usage_error_is_2(self):
        for argv in (['shrink', '--', PY], ['check', '--runs', '0', '--', PY], ['check', '--no-such-option', '--', PY],
                     ['shrink', 'in.txt', '--match', '(', '--', PY]):
            code, out = whittle(*argv)
            self.assertExits(code, out, 2)

    # 3
    def test_a_command_that_passes_is_refused_with_3(self):
        code, out = whittle('shrink', self.failing_input(), '--', PY, '-c', 'pass')
        self.assertExits(code, out, 3, 'passes in all 3 runs')
        self.assertEqual([name for name in os.listdir(self.dir) if 'whittled' in name or 'unverified' in name], [])

    def test_a_flaky_command_is_refused_with_3(self):
        counter = self.write('counter.txt', '0')
        code, out = whittle('shrink', self.failing_input(), '-j', '1', '--', PY, fixture('flaky.py'), counter)
        self.assertExits(code, out, 3, 'ends in more than one way')

    def test_a_match_that_is_never_found_is_refused_with_3(self):
        code, out = whittle('shrink', self.failing_input(), '--match', 'NEVER_MENTIONED', '--', PY,
                            fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 3, 'was not found')

    def test_good_failing_too_is_refused_with_3(self):
        good, bad = self.write('good.txt', 'BOOM\n'), self.write('bad.txt', 'BOOM\nmore\n')
        code, out = whittle('diff', good, bad, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 3, 'GOOD fails the same way too')

    # 4
    def test_a_missing_input_is_4(self):
        code, out = whittle('shrink', os.path.join(self.dir, 'missing.txt'), '--', PY, '-c', 'pass')
        self.assertExits(code, out, 4)

    def test_a_folder_where_a_file_is_needed_is_4(self):
        code, out = whittle('shrink', self.dir, '--', PY, '-c', 'pass')
        self.assertExits(code, out, 4, 'is a folder')

    def test_a_command_that_cannot_start_is_4(self):
        code, out = whittle('shrink', self.failing_input(), '--', 'no-such-program-whittle-test', '{}')
        self.assertExits(code, out, 4)

    def test_an_answer_that_cannot_be_written_is_4(self):
        path = self.failing_input()
        os.makedirs(os.path.join(self.dir, 'in.whittled.txt'))  # a folder where the answer goes
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 4, 'in the way')

    def test_another_whittle_running_there_is_4(self):
        path = self.failing_input()
        self.write('in.txt.whittle-backup', 'held by another whittle\n')
        code, out = whittle('shrink', path, '--', PY, fixture('contains.py'), '{}', 'BOOM')
        self.assertExits(code, out, 4, 'another whittle')

    # 70
    def test_a_bug_in_whittle_is_70(self):
        script = ('import sys\nfrom unittest import mock\nimport whittlelib.cli as cli\n'
                  'with mock.patch.object(cli, "check", side_effect=RuntimeError("boom")):\n'
                  '    sys.exit(cli.main(["check", "--", sys.executable, "-c", "pass"]))\n')
        done = subprocess.run([PY, '-c', script], cwd=ROOT, capture_output=True)
        out = (done.stdout + done.stderr).decode('utf-8', 'replace')
        self.assertExits(done.returncode, out, 70, 'internal error (RuntimeError: boom)')
        for line in out.splitlines():  # the traceback is in a file the sentence names
            if 'details in ' in line:
                os.remove(line.split('details in ', 1)[1])

    # 128 + N
    def test_a_signal_is_128_plus_its_number(self):
        hang = self.write('hang.py', 'import time\nopen(__import__("sys").argv[1], "w").close()\ntime.sleep(60)\n')
        started = os.path.join(self.dir, 'started')
        how = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
        proc = subprocess.Popen([PY, WHITTLE, 'check', '--runs', '1', '--', PY, hang, started],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **how)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        deadline = time.monotonic() + 30
        while not os.path.exists(started) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(os.path.exists(started), 'the command never started')
        number = getattr(signal, 'SIGBREAK', None) if os.name == 'nt' else signal.SIGINT
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGINT)
        out = proc.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertExits(proc.returncode, out, 128 + number)

    def test_a_stop_during_the_check_leaves_no_file_named_whittled(self):
        # the search is over and the check runs the answer at FILE.whittled.EXT: a stop there (Ctrl-C, a CI timeout's
        # SIGTERM) must leave the unchecked answer under the not-verified name and put the user's earlier file back
        path = self.failing_input()
        earlier = os.path.join(self.dir, 'in.whittled.txt')
        with open(earlier, 'w') as f:
            f.write('an earlier answer\n')
        checking = os.path.join(self.dir, 'checking')
        hang = self.write('hang_in_check.py', (
            'import os, sys, time\n'
            'path, mark = sys.argv[1], sys.argv[2]\n'
            'text = open(path).read()\n'
            'if ".whittled." in os.path.basename(path) and not os.path.exists(mark):\n'
            '    open(mark, "w").close()\n'
            '    time.sleep(60)\n'
            'if "BOOM" in text:\n'
            '    print("BOOM found")\n'
            '    sys.exit(1)\n'))
        how = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
        proc = subprocess.Popen([PY, WHITTLE, 'shrink', path, '--', PY, hang, '{}', checking],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **how)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        deadline = time.monotonic() + 60
        while not os.path.exists(checking) and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.1)
        self.assertTrue(os.path.exists(checking), 'the check never ran the answer at FILE.whittled.EXT')
        number = getattr(signal, 'SIGBREAK', None) if os.name == 'nt' else signal.SIGINT
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGINT)
        out = proc.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertExits(proc.returncode, out, 128 + number, 'not verified, is in')
        with open(os.path.join(self.dir, 'in.unverified.txt')) as f:
            self.assertIn('BOOM', f.read(), out)
        with open(earlier) as f:
            self.assertEqual(f.read(), 'an earlier answer\n', out)


if __name__ == '__main__':
    unittest.main()
