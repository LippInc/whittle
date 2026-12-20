"""What shrink and diff answer, and say of it: the answer is 1-minimal, the candidates that failed another way are
counted, a control byte in the answer is not sent to the terminal, and no candidate of a diff runs twice.

Run from the repository root with only the standard library:   python -m unittest discover -s tests
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from whittlelib import runner  # noqa: E402

WHITTLE = os.path.join(os.path.dirname(HERE), 'whittle.py')
PY = sys.executable


def whittle(*args):
    """Run whittle; return (exit code, what it printed, as text with LF line ends)."""
    done = subprocess.run([PY, WHITTLE, *args], capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


class AnswerTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-test-')
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.logs = tempfile.mkdtemp(prefix='whittle-test-logs-')  # not where the input is: whittle would note a file made
        self.addCleanup(shutil.rmtree, self.logs, True)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        return path

    def read(self, name):
        with open(os.path.join(self.dir, name), 'rb') as f:
            return f.read()

    def log_of(self, name):
        """What a command appended to its log, one entry per line."""
        path = os.path.join(self.logs, name)
        if not os.path.exists(path):
            return []
        with open(path, encoding='utf-8') as f:
            return f.read().splitlines()

    def test_a_token_that_only_becomes_removable_after_the_long_word_shrinks_goes_too(self):
        # BOOM fails alone (4 bytes), or among more only with a `#`. The long run of a's is cut to nothing first,
        # and only then is the `#` free to go: the tokens must be tried again after the bytes of the run
        script = self.write('boom.py', 'import sys\ndata = open(sys.argv[1], "rb").read()\n'
                            'if b"BOOM" in data and (len(data) <= 10 or b"#" in data):\n'
                            '    raise ValueError("boom")\n')
        path = self.write('in.txt', '#-aaaaaaaaaaaaaaaaaaaaBOOM')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read('in.whittled.txt'), b'BOOM', out)

    def test_a_byte_of_a_long_run_the_comma_pass_freed_goes_too(self):
        # the comma pass drops `U` as it is, leaving the comma before `]` the answer now needs; that frees the long
        # run of q's, so the byte round must run again on the answer as it is (`b''.join`, not `glue`, which would
        # strip the comma) and shrink `[n` + 70 q + `,]` to `[n,]`
        script = self.write('batch.py', 'import sys\n'
                            's = open(sys.argv[1], encoding="utf-8").read().strip()\n'
                            'LONG = "n" + "q" * 70\n'
                            'ok_shape = s.startswith("[") and s.endswith("]")\n'
                            'path1 = (LONG + ",U") in s.replace(" ", "")\n'
                            'path2 = ",]" in s.replace(" ", "") and "n" in s\n'
                            'if ok_shape and (path1 or path2):\n'
                            '    raise SystemExit("ValueError: bad batch")\n')
        path = self.write('in.txt', '[n' + 'q' * 70 + ', U, x, y]\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        answer = self.read('in.whittled.txt')
        self.assertEqual(answer, b'[n,]', out)
        for i in range(len(answer)):  # no one-byte deletion of the answer still fails
            gone = self.write('gone.txt', answer[:i] + answer[i + 1:])
            done = subprocess.run([PY, script, gone], capture_output=True)
            self.assertEqual(done.returncode, 0, f'deleting byte {i} ({answer[i:i + 1]!r}) still fails')

    def test_candidates_that_failed_another_way_are_counted_on_their_own_line(self):
        # the original fails on its X; with the X gone, a Y fails another way: those candidates are not taken
        seen = os.path.join(self.logs, 'seen.log')
        script = self.write('two_ways.py', 'import sys\ndata = open(sys.argv[1], "rb").read()\n'
                            'if b"X" in data:\n    raise ValueError("x was here")\n'
                            'if b"Y" in data:\n    open(sys.argv[2], "a").write(data.hex() + "\\n")\n'
                            '    raise KeyError("y was here")\n')
        path = self.write('in.txt', 'aaa Y bbb\neee Y fff\nggg Y hhh\nccc X ddd\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}', seen)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read('in.whittled.txt'), b'X', out)
        other_ways = len(set(self.log_of('seen.log')))  # each candidate runs once: the answer's check has no Y
        self.assertGreater(other_ways, 1)
        self.assertIn(f'\n{other_ways} candidates failed another way and were not taken\n', out)

    def test_no_such_line_when_every_candidate_that_failed_failed_as_the_target(self):
        script = self.write('one_way.py', 'import sys\nif b"X" in open(sys.argv[1], "rb").read():\n'
                            '    raise ValueError("x was here")\n')
        path = self.write('in.txt', 'aaa\nccc X ddd\neee\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('another way', out)

    def test_diff_counts_the_candidates_that_failed_another_way(self):
        seen = os.path.join(self.logs, 'seen.log')
        script = self.write('two_ways.py', 'import sys\ntext = open(sys.argv[1]).read()\n'
                            'if "C=2" in text:\n    raise ValueError("c was here")\n'
                            'if "A=2" in text and "B=1" in text:\n'
                            '    open(sys.argv[2], "a").write(text.replace("\\n", "|") + "\\n")\n'
                            '    raise KeyError("a was here")\n')
        good = self.write('good.cfg', 'A=1\nB=1\nC=1\n')
        bad = self.write('bad.cfg', 'A=2\nB=2\nC=2\n')
        code, out = whittle('diff', good, bad, '-j', '1', '--', PY, script, '{}', seen)
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 3 changes cause it', out)
        self.assertEqual(self.log_of('seen.log'), ['A=2|B=1|C=1|'])  # GOOD with only A, once
        self.assertRegex(out, r'\n1 candidate failed another way and was not taken\n')

    def test_diff_with_one_way_to_fail_says_nothing_of_another(self):
        script = self.write('one_way.py', 'import sys\nif "A=2" in open(sys.argv[1]).read():\n'
                            '    raise ValueError("a was here")\n')
        good = self.write('good.cfg', 'A=1\nB=1\n')
        bad = self.write('bad.cfg', 'A=2\nB=2\n')
        code, out = whittle('diff', good, bad, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('another way', out)

    def test_control_bytes_in_the_answer_are_printed_as_codes_and_saved_as_they_are(self):
        wanted = b'\x1b]0;title\x07\x08\x00'
        script = self.write('controls.py', 'import sys\nif ' + repr(wanted) + ' in open(sys.argv[1], "rb").read():\n'
                            '    raise ValueError("controls")\n')
        path = self.write('in.bin', b'head\n' + wanted + b'\ntail\n')
        code, out = whittle('shrink', path, '-j', '1', '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read('in.whittled.bin'), wanted)
        shown = out.split('---\n', 1)[1]
        self.assertEqual(shown, '\\x1b]0;title\\x07\\x08\\x00\n')
        self.assertFalse(re.search('[\x00-\x08\x0b-\x1f\x7f]', out), 'a control character reached the terminal')

    def test_only_tabs_and_line_ends_stay_as_they_are_in_what_is_printed(self):
        self.assertEqual(runner.printable('a\tb\r\nc\nd'), 'a\tb\nc\nd')
        self.assertEqual(runner.printable('a\rb\x0bc\x0cd\x7fe\x85f'), 'a\\x0db\\x0bc\\x0cd\\x7fe\\x85f')
        self.assertEqual(runner.printable('caf\u00e9 \u2713 \ufffd'), 'caf\u00e9 \u2713 \ufffd')

    def test_a_revert_that_is_searched_for_runs_no_candidate_it_ran_before(self):
        # BAD minus {A} breaks another way (a SyntaxError for A=1 B=2 C=2), so the search for a clean revert runs. The
        # candidates it tries came out of the first search already: besides GOOD and BAD, which run again on purpose,
        # each runs once in the searches and once more as the check of an answer or of its revert, never a third time
        log = os.path.join(self.logs, 'runs.log')
        script = self.write('pref.py', 'import sys\ntext = open(sys.argv[1]).read()\n'
                            'open(sys.argv[2], "a").write(text.replace("\\n", "|") + "\\n")\n'
                            'if "A=2" in text:\n    raise ValueError("target boom")\n'
                            'if "A=1" in text and "B=2" in text and "C=2" in text:\n'
                            '    raise SyntaxError("broken revert")\n')
        good = self.write('good.cfg', 'A=1\nB=1\nC=1\n')
        bad = self.write('bad.cfg', 'A=2\nB=2\nC=2\n')
        code, out = whittle('diff', good, bad, '-j', '1', '--runs', '1', '--', PY, script, '{}', log)
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 3 changes cause it', out)
        counts = {}
        for text in self.log_of('runs.log'):
            counts[text] = counts.get(text, 0) + 1
        for text in ('A=1|B=1|C=1|', 'A=2|B=2|C=2|'):
            counts.pop(text)
        self.assertLessEqual(max(counts.values()), 2, counts)

    def test_the_runner_keeps_its_runs_under_one_name(self):
        self.assertFalse(hasattr(runner.Runner, 'runs'))

    def test_diff_counts_a_candidate_it_asks_about_again_once(self):
        # Two added checks; the second one is the target. The block rounds and then the line rounds ask about some
        # candidates that failed another way twice (measured on this shape: once). run.py logs every run that ends
        # in anything but the target; the search is the only one (BAD minus the answer passes), so the line must count
        # exactly the different candidates in that log.
        seen = os.path.join(self.logs, 'seen.log')
        run = self.write('run.py', 'import sys\ntext = open(sys.argv[1]).read()\ntry:\n'
                         '    exec(compile(text, sys.argv[1], "exec"), {"__name__": "__main__"})\n'
                         'except BaseException as error:\n'
                         '    if not (isinstance(error, ValueError) and "over the limit" in str(error)):\n'
                         '        open(sys.argv[2], "a").write(text.replace("\\n", "|") + "\\n")\n'
                         '    raise\n')
        tail = '    return x\n\n\nprint(check(5, 3))\n'
        good = self.write('good.py', 'def check(x, limit=None):\n' + tail)
        bad = self.write('bad.py', 'def check(x, limit=None):\n'
                         '    if limit is not None and not isinstance(limit, int):\n        raise TypeError(\n'
                         '            "limit must be an int"\n        )\n    if x > limit:\n        raise ValueError(\n'
                         '            f"{x} is over the limit"\n        )\n' + tail)
        code, out = whittle('diff', good, bad, '-j', '1', '--', PY, run, '{}', seen)
        self.assertEqual(code, 0, out)
        self.assertIn('4 of 8 changes cause it', out)
        self.assertNotIn('another way:', out)  # no clean-revert search: every logged run was a candidate of the one search
        other_ways = len(set(self.log_of('seen.log')))
        self.assertGreater(other_ways, 1)
        self.assertRegex(out, rf'\n{other_ways} candidates failed another way and were not taken\n')


class SlipCountTest(unittest.TestCase):
    def test_a_remembered_candidate_asked_about_again_is_counted_once(self):
        # diff remembers each candidate's outcome, and a later round can ask about the same changes again (measured:
        # 17 repeats across the diff tests): the line counts candidates, not questions
        counter = runner.Runner.__new__(runner.Runner)
        counter.slipping = threading.Lock()
        counter.start_search()
        for key in [(0,), (0,), (1, 2), (0,), None, None]:  # None: a candidate that runs again each time (GOOD)
            counter.count_slip('exit 1: KeyError', False, key)
        counter.count_slip('pass', False, (3,))
        counter.count_slip('exit 1: ValueError', True, (4,))
        self.assertEqual(counter.slipped, 4)
        self.assertEqual(counter.slip_line(), '4 candidates failed another way and were not taken')
        counter.start_search()  # a second search counts from none, even a key the first one counted
        counter.count_slip('exit 1: KeyError', False, (0,))
        self.assertEqual(counter.slip_line(), '1 candidate failed another way and was not taken')


if __name__ == '__main__':
    unittest.main()
