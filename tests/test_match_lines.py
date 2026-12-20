"""--match must answer for what the answer prints, too: under --match the target's Lines (every line the original
printed) are built from the trust runs' outputs, so an answer that prints a line the original never did (a syntax
error echoing a shrunk-away word, another assertion's message) is not called verified; and the nothing-to-find
messages (a passing case, a --match that found nothing) get a second line saying how to measure how often the
failure comes up. Python-only fixtures: no other tool needed.

Run from the repository root:   python -m unittest tests.test_match_lines -v
"""
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WHITTLE = os.path.join(os.path.dirname(HERE), 'whittle.py')
PY = sys.executable


def whittle(*args):
    """Run whittle; return (exit code, everything it printed)."""
    done = subprocess.run([PY, WHITTLE, *args], capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def typed(*words):
    """The command as a person types it after `whittle check --runs 20 --`."""
    return subprocess.list2cmdline(words) if os.name == 'nt' else shlex.join(words)


def remove(path):
    shutil.rmtree(path, **{'onexc' if sys.version_info >= (3, 12) else 'onerror':
                           lambda func, p, _: (os.chmod(p, stat.S_IWRITE), func(p))})


class MatchLinesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-match-lines-')
        self.addCleanup(remove, self.dir)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data if isinstance(data, bytes) else data.encode())
        return path

    # a tiny language: `value NAME = N` defines, `check NAME == N` asserts; anything else is a
    # syntax error whose message echoes the offending line (rustc quoting a shrunk-away test name)
    ECHO_TOOL = (
        'import sys\n'
        '\n'
        'def die(msg):\n'
        '    sys.stderr.write(msg + chr(10))\n'
        '    sys.exit(2)\n'
        '\n'
        'values = {}\n'
        'for line in open(sys.argv[1]).read().splitlines():\n'
        '    parts = line.split()\n'
        '    if len(parts) == 4 and parts[0] == "value" and parts[2] == "=" and parts[3].isdigit():\n'
        '        values[parts[1]] = int(parts[3])\n'
        '    elif len(parts) == 4 and parts[0] == "check" and parts[2] == "==":\n'
        '        if parts[1] not in values:\n'
        '            die("error: syntax error near: " + line)\n'
        '        if values[parts[1]] != int(parts[3]):\n'
        '            die("check failed: " + parts[1] + " is " + str(values[parts[1]]) + ", not " + parts[3])\n'
        '    else:\n'
        '        die("error: syntax error near: " + line)\n'
    )

    # two assertions: the input's `alpha` makes the first fail; any candidate without `alpha`
    # (even `{}`, since the second reads it with .get) makes the other fail, with another message
    TWO_ASSERTS = (
        'import json, sys\n'
        'cfg = json.load(open(sys.argv[1]))\n'
        "if 'alpha' in cfg:\n"
        "    assert cfg['alpha'] == 1, 'ALPHA: wrong alpha'\n"
        'else:\n'
        "    assert cfg.get('beta') == 2, 'BETA: wrong beta'\n"
    )

    def test_an_echoed_word_alone_is_not_verified(self):
        # c33c: --match on a word of the input; the smallest candidate is the word alone, which the
        # "compiler" rejects with `syntax error near: <word>` -- the echo matches the pattern, but it
        # prints lines the original never did, so the answer must not be verified by the echo alone.
        original = b'value total = 5\ncheck total == 6\n'
        path = self.write('app.cfg', original)
        tool = self.write('tool.py', self.ECHO_TOOL)
        code, out = whittle('shrink', path, '--match', 'total', '--runs', '1', '--', PY, tool, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('NOT verified', out)
        self.assertIn('verified', out)
        # the answer keeps what makes `check total` fail as the original did (value total = 5): not the word alone
        answer = read(os.path.join(self.dir, 'app.whittled.cfg')).strip()
        self.assertEqual(answer, original.strip(), out)

    def test_the_other_assertions_failure_is_not_verified(self):
        # c33b: two assertions share a word (`wrong`); --match on it accepts the other assertion's
        # failure, which prints a line the original never did. The answer must fail the first
        # assertion again, or whittle must say not verified.
        path = self.write('cfg.json', '{"alpha": 0, "beta": 9}')
        checks = self.write('checks.py', self.TWO_ASSERTS)
        code, out = whittle('shrink', path, '--match', 'wrong', '--runs', '1', '--', PY, checks, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(read(os.path.join(self.dir, 'cfg.whittled.json')), b'{"alpha":0}', out)

    def test_a_plain_match_case_still_gives_the_same_answer(self):
        # from tests/test_cli.py (test_match_anchors_work_with_crlf_and_no_match_says_so): the answer
        # was BOOM, and must stay BOOM once the outputs are kept under --match.
        path = self.write('m.txt', 'keep\nBOOM\n')
        script = self.write('crlf_err.py',
                            'import sys\n'
                            "if 'BOOM' in open(sys.argv[1]).read():\n"
                            "    sys.stdout.buffer.write(b'ERROR_42\\r\\n')\n"
                            '    sys.exit(1)\n')
        code, out = whittle('shrink', '--match', '^ERROR_42$', path, '--', PY, script, '{}')
        self.assertEqual(code, 0, out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(read(os.path.join(self.dir, 'm.whittled.txt')), b'BOOM')

    def test_a_passing_case_says_how_to_measure_the_flake(self):
        prog = self.write('passes.py', 'import sys\nopen(sys.argv[1]).read()\n')
        path = self.write('p.txt', 'anything\n')
        code, out = whittle('shrink', path, '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('passes in all 3 runs, so there is nothing to find\nif it fails', out)  # the second line
        self.assertIn('if it fails for you only sometimes, '  # check gives no input: {} is the file, ready to run
                      f'`whittle check --runs 20 -- {typed(PY, prog, path)}` shows how often', out)
        self.assertNotIn('Traceback', out)

    def test_a_command_reading_stdin_gets_no_hint_check_could_not_run(self):
        prog = self.write('reads.py', 'import sys\nsys.stdin.read()\n')
        path = self.write('p.txt', 'anything\n')
        code, out = whittle('shrink', path, '--', PY, prog)
        self.assertEqual(code, 1, out)
        self.assertIn('so there is nothing to find', out)
        self.assertNotIn('whittle check --runs 20', out)  # check would feed it an empty stdin
        self.assertNotIn('Traceback', out)

    def test_a_match_that_found_nothing_says_how_to_measure_the_flake(self):
        prog = self.write('boom.py', 'import sys\nprint("boom")\nsys.exit(1)\n')
        path = self.write('p.txt', 'anything\n')
        code, out = whittle('shrink', path, '--match', 'NEVER_MENTIONED', '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('was not found in the output of', out)
        self.assertIn('so there is nothing to find\nif it fails', out)  # the second line
        self.assertIn('if it fails for you only sometimes, '
                      f'`whittle check --runs 20 -- {typed(PY, prog, path)}` shows how often', out)
        self.assertNotIn('Traceback', out)


if __name__ == '__main__':
    unittest.main()
