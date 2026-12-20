"""A weak basis: whittle read no error message, so it compares an exit code and at most one line (the `target:` line
says `compared by exit code only`, `... and summary line only` or `... and last line only`). A wrapper (npm, make, a
bash or .bat script) or a checker that prints plain sentences can then hide an inner error that changed or vanished:
an answer that fails for another reason, or an empty one that fails because there is nothing to check, reads as the
target and was called verified. Such an answer is not verified: whittle says what it compared, names the lost line
(or that the answer is empty) and prints the command to run again with `--match`.

Run from the repository root:   python -m unittest tests.test_weak_basis -v
"""
import ctypes
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WHITTLE = os.path.join(ROOT, 'whittle.py')
PY = sys.executable


def whittle(*args, cwd=None):
    """Run whittle; return (exit code, combined output with LF line ends)."""
    done = subprocess.run([PY, WHITTLE, *args], cwd=cwd, capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def write(folder, name, data, newline='\n'):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline=newline) as f:
        f.write(data)
    return path


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def arguments(command):
    """The arguments of a command line whittle prints to run again, as a shell would pass them."""
    if os.name != 'nt':
        return shlex.split(command)
    from ctypes import wintypes
    parse, free = ctypes.windll.shell32.CommandLineToArgvW, ctypes.windll.kernel32.LocalFree
    parse.restype, parse.argtypes = ctypes.POINTER(wintypes.LPWSTR), [wintypes.LPCWSTR,
                                                                      ctypes.POINTER(ctypes.c_int)]
    free.restype, free.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    count = ctypes.c_int()
    argv = parse(command, ctypes.byref(count))
    words = [argv[i] for i in range(count.value)]
    free(ctypes.cast(argv, ctypes.c_void_p))
    return words


def quoted(word):
    """`word` as one argument for the shell of this system."""
    if os.name == 'nt':
        return '"' + word.replace('"', '\\"') + '"'
    return "'" + word.replace("'", "'\\''") + "'"


def padded(culprit, tail=''):
    """A row that breaks a rule, with ten rows of padding before it."""
    return ''.join(f'item={i}\n' for i in range(10)) + culprit + '\n' + tail


# ---- The projects, each built by a function so that a run elsewhere can build the same. Each returns whittle's
# whole command line, options to go before its `--` ----

NODE_CHECK = (
    'const fs = require("fs");\n'
    'const text = fs.readFileSync(process.argv[2], "utf8");\n'
    'if (text.includes("price=-5")) console.error("rule broken: negative price");\n'
    'if (!text.trim() || text.includes("price=-5")) {\n'
    '  console.error("check failed");\n'
    '  process.exit(1);\n'
    '}\n'
)


def npm_project(folder):
    """`npm run check` wraps a node checker; an empty input prints its `check failed` too, without the rule's line."""
    write(folder, 'package.json', json.dumps({
        'name': 'demo',
        'version': '1.0.0',
        'scripts': {'check': 'node check.js'},
    }))
    write(folder, 'check.js', NODE_CHECK)
    write(folder, 'orders.txt', padded('price=-5', 'item=99\n'))
    return ['shrink', 'orders.txt', '--', 'npm', 'run', 'check', '--', '{}']


def make_project(folder):
    """`make check` wraps a checker that fails silently on an empty input; make's own line is all whittle reads."""
    write(folder, 'Makefile', 'check:\n\t@$(PY) check.py "$(INPUT)"\n')
    write(folder, 'check.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'if not text.strip():\n'
        '    sys.exit(1)\n'
        'if "rate=999" in text:\n'
        '    print("rule broken: rate above ceiling")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'rates.cfg', padded('rate=999', 'item=99\n'))
    # forward slashes: Windows make runs the recipe in sh, which eats the backslashes of C:\...\python.exe
    return ['shrink', 'rates.cfg', '--', 'make', 'check', f'PY={PY.replace(os.sep, "/")}', 'INPUT={}']


def windows_make_project(folder):
    """make_project's output as GNU make prints it on Windows (`make.EXE: ***`), from a stand-in that needs no make."""
    make_project(folder)
    write(folder, 'winmake.py', (
        'import subprocess, sys\n'
        'code = subprocess.call([sys.executable, "check.py", sys.argv[1]])\n'
        'if code:\n'
        '    sys.stdout.flush()\n'
        '    sys.stderr.write("make.EXE: *** [Makefile:2: check] Error %d\\n" % code)\n'
        '    sys.exit(2)\n'
    ))
    return ['shrink', 'rates.cfg', '--', PY, 'winmake.py', '{}']


BASH_WRAPPER = (
    '#!/usr/bin/env bash\n'
    '"$1" check.py "$2"\n'
    'if [ $? -ne 0 ]; then\n'
    '  echo "check failed" >&2\n'
    '  exit 1\n'
    'fi\n'
)


def bash_project(folder):
    """`bash run.sh` wraps a checker that prints plain sentences and then prints `check failed` itself. `mode=strict`
    alone fails for another reason (no `amount=` row to check) with that same summary line."""
    write(folder, 'run.sh', BASH_WRAPPER)
    write(folder, 'check.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'if "mode=strict" not in text:\n'
        '    sys.exit(0)\n'
        'print("checking strict policy")\n'
        'if "amount=-5" in text:\n'
        '    print("rule broken: negative amount")\n'
        '    sys.exit(1)\n'
        'if "amount=" not in text:\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'ledger.cfg', 'mode=strict\n' + padded('amount=-5'))
    return ['shrink', 'ledger.cfg', '--', 'bash', 'run.sh', PY, '{}']


def bat_project(folder):
    """A .bat wraps a checker that fails silently on an empty input; `check failed` is all whittle reads."""
    write(folder, 'check.bat', (
        '@echo off\n'
        '"%~1" "%~dp0check.py" "%~2"\n'
        'if errorlevel 1 (\n'
        '  (echo check failed) 1>&2\n'
        '  exit /b 1\n'
        ')\n'
    ), newline='\r\n')
    write(folder, 'check.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'if not text.strip():\n'
        '    sys.exit(1)\n'
        'if "discount=150" in text:\n'
        '    print("policy rejected: discount above ceiling")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'promo.cfg', padded('discount=150', 'item=99\n'))
    return ['shrink', 'promo.cfg', '--', 'cmd', '/c', '.\\check.bat', PY, '{}']


PLAIN_CHECKER = (
    'import sys\n'
    'text = open(sys.argv[1], encoding="utf-8").read()\n'
    'print("loading policy")\n'
    'if "tax=99" in text:\n'
    '    print("rule broken: tax rate above ceiling")\n'
    '    print("stopping")\n'
    '    sys.exit(1)\n'
    'if not text.strip():\n'
    '    print("stopping")\n'
    '    sys.exit(1)\n'
    'print("stopping")\n'
)


def plain_project(folder):
    """No wrapper and no word whittle knows as an error: the basis is the last line, `stopping`, which an empty
    input prints too."""
    write(folder, 'checker.py', PLAIN_CHECKER)
    write(folder, 'tax.cfg', padded('tax=99', 'item=99\n'))
    return ['shrink', 'tax.cfg', '--', PY, 'checker.py', '{}']


def silent_project(folder):
    """A silent checker that exits 1 on the bad row and on an empty input alike."""
    write(folder, 'silent.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'sys.exit(1 if not text.strip() or "BAD" in text else 0)\n'
    ))
    write(folder, 'data.txt', padded('BAD', 'item=99\n'))
    return ['shrink', 'data.txt', '--', PY, 'silent.py', '{}']


def silent_wrapped_project(folder):
    """A wrapper around that silent checker: the empty answer prints `check failed` as the original does, and
    nothing is lost to see."""
    write(folder, 'run.sh', '#!/usr/bin/env bash\n"$1" check.py "$2" || { echo "check failed" >&2; exit 1; }\n')
    write(folder, 'check.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'sys.exit(1 if not text.strip() or "price=-5" in text else 0)\n'
    ))
    write(folder, 'orders.txt', padded('price=-5', 'item=99\n'))
    return ['shrink', 'orders.txt', '--', 'bash', 'run.sh', PY, '{}']


def counted_project(folder):
    """A checker that says which file and row it read before the rule's line; both move as the input shrinks."""
    write(folder, 'counter.py', (
        'import sys\n'
        'lines = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
        'print(f"reading {sys.argv[1]} ({len(lines)} lines)")\n'
        'for n, line in enumerate(lines, 1):\n'
        '    if line.startswith("amount=") and int(line[7:]) < 0:\n'
        '        print(f"rule broken: row {n} has a negative amount")\n'
        '        print("check failed")\n'
        '        sys.exit(1)\n'
        'if not lines:\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'amounts.cfg', padded('amount=-5'))
    return ['shrink', 'amounts.cfg', '--', PY, 'counter.py', '{}']


def diff_project(folder):
    """`whittle diff` with bash_project's checker: `mode=strict` alone fails for another reason with the same
    summary line."""
    write(folder, 'check.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'if "mode=strict" not in text:\n'
        '    sys.exit(0)\n'
        'print("checking strict policy")\n'
        'if "amount=-5" in text:\n'
        '    print("rule broken: negative amount")\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
        'if "amount=" not in text:\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'good.cfg', 'item=1\nitem=2\n')
    write(folder, 'bad.cfg', 'mode=strict\nitem=1\nitem=2\namount=-5\n')
    return ['diff', 'good.cfg', 'bad.cfg', '--', PY, 'check.py', '{}']


# ---- Three right answers on a weak basis: the inner error stays in each ----

def right_summary_project(folder):
    """Only the summary is read; the answer keeps the rule's line before it."""
    write(folder, 'r1.py', (
        'import sys\n'
        'if "price=-5" in open(sys.argv[1], encoding="utf-8").read():\n'
        '    print("rule broken: negative price")\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'r1.cfg', padded('price=-5'))
    return ['shrink', 'r1.cfg', '--', PY, 'r1.py', '{}']


def right_last_line_project(folder):
    """Only the last line is read; the answer's rows, its bad row's number and its name all move, and whittle
    masks them, so nothing is lost."""
    write(folder, 'r2.py', (
        'import sys\n'
        'lines = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
        'for n, line in enumerate(lines, 1):\n'
        '    if "BAD" in line:\n'
        '        print(f"reading {sys.argv[1]} ({len(lines)} lines)")\n'
        '        print(f"rule broken: row {n} has bad value")\n'
        '        print("done")\n'
        '        sys.exit(1)\n'
    ))
    write(folder, 'r2.txt', padded('BAD', 'item=99\n'))
    return ['shrink', 'r2.txt', '--', PY, 'r2.py', '{}']


def right_progress_project(folder):
    """Only the summary is read and the rule's line stays, but one line per passing row goes with the rows: a loop's
    progress about items the answer dropped, which the guard lets go (it was the guard's cost)."""
    write(folder, 'r3.py', (
        'import sys\n'
        'for line in open(sys.argv[1], encoding="utf-8").read().splitlines():\n'
        '    if line == "price=-5":\n'
        '        print("rule broken: negative price")\n'
        '        print("check failed")\n'
        '        sys.exit(1)\n'
        '    if line.strip():\n'
        '        print(f"item ok: {line}")\n'
    ))
    write(folder, 'r3.cfg', 'ok_1\nok_2\nprice=-5\n')
    return ['shrink', 'r3.cfg', '--', PY, 'r3.py', '{}']


def strong_project(folder):
    """Whittle reads this error, so it is no weak basis: an answer may print fewer lines."""
    write(folder, 'strong.py', (
        'import sys\n'
        'text = open(sys.argv[1], encoding="utf-8").read()\n'
        'if "extra" in text:\n'
        '    print("optional preamble")\n'
        'if "BOOM" in text:\n'
        '    raise ValueError("real strong failure")\n'
    ))
    write(folder, 'strong.txt', 'extra\nrow1\nBOOM\nrow2\n')
    return ['shrink', 'strong.txt', '--', PY, 'strong.py', '{}']


class WeakBasisTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-weak-basis-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_project(self, build, *options):
        """Run whittle on a project built in a folder of its own; (exit code, output, the folder)."""
        folder = tempfile.mkdtemp(prefix='whittle-weak-basis-case-')
        self.addCleanup(shutil.rmtree, folder, True)
        argv = build(folder)
        split = argv.index('--')
        code, out = whittle(*argv[:split], *options, *argv[split:], cwd=folder)
        return code, out, folder

    def assertVerified(self, code, out, label):
        self.assertEqual(code, 0, out)
        self.assertIn(f'{label}: fails as the target in 2/2 runs', out)
        self.assertNotIn('NOT verified', out)

    def assertRefused(self, code, out, basis, lost=(), empty=False, pinned=None):
        """An answer whittle does not verify on a weak basis: exit 1, `NOT verified`, what was compared, the lost
        lines (or that the answer is empty), the command to run again with `--match` holding on to the last of them
        (`pinned`: to that pattern instead), and no word that the failure needs none of the input. Returns the
        command."""
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified', out)
        self.assertNotIn('\nverified', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertIn(f'compared the runs by {basis}', out)
        if empty:
            self.assertIn('is empty', out)
        else:
            self.assertNotIn('is empty', out)
        for line in lost:
            self.assertIn(f'\n  original: {line}\n', out)
        commands = [line.strip() for line in out.splitlines()
                    if line.strip().startswith('whittle ') and ' --match ' in line]
        self.assertEqual(len(commands), 1, 'expected exactly one command to run again:\n' + out)
        if lost:
            self.assertIn(f' --match {quoted(pinned or lost[-1])} -- ', commands[0], out)
        return commands[0]

    def rerun(self, command, folder):
        return whittle(*arguments(command)[1:], cwd=folder)

    # ---- Wrong answers that were called verified ----

    @unittest.skipUnless(shutil.which('npm') and shutil.which('node'), 'npm and node are required')
    def test_an_npm_script_hiding_a_plain_error_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(npm_project, '--runs', '2', '-j', '2', '--timeout', '60')
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost=['rule broken: negative price'], empty=True)
        self.assertEqual(read(os.path.join(folder, 'orders.unverified.txt')), b'')

    @unittest.skipUnless(shutil.which('make'), 'make is required')
    def test_a_make_target_hiding_a_plain_error_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(make_project, '--runs', '2', '-j', '2', '--timeout', '60')
        self.assertRefused(code, out, 'exit code and summary line only', lost=['rule broken: rate above ceiling'],
                           empty=True)
        self.assertEqual(read(os.path.join(folder, 'rates.unverified.cfg')), b'')

    def test_windows_make_exe_driver_line_is_weak_too(self):
        code, out, folder = self.run_project(windows_make_project, '--runs', '2', '-j', '2', '--timeout', '60')
        self.assertRefused(code, out, 'exit code and summary line only', lost=['rule broken: rate above ceiling'],
                           empty=True)
        self.assertEqual(read(os.path.join(folder, 'rates.unverified.cfg')), b'')

    @unittest.skipUnless(shutil.which('bash'), 'bash is required')
    def test_a_bash_wrapper_losing_the_inner_error_on_a_nonempty_answer_is_not_verified(self):
        code, out, folder = self.run_project(bash_project, '--runs', '2', '-j', '2')
        self.assertRefused(code, out, 'exit code and summary line only', lost=['rule broken: negative amount'])
        self.assertEqual(read(os.path.join(folder, 'ledger.unverified.cfg')).strip(), b'mode=strict')

    @unittest.skipUnless(os.name == 'nt', 'Windows .bat wrapper')
    def test_a_bat_wrapper_hiding_a_plain_error_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(bat_project, '--runs', '2', '-j', '2')
        self.assertRefused(code, out, 'exit code and summary line only', lost=['policy rejected: discount above ceiling'],
                           empty=True)
        self.assertEqual(read(os.path.join(folder, 'promo.unverified.cfg')), b'')

    def test_a_plain_sentence_error_lost_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(plain_project, '--runs', '2', '-j', '2')
        self.assertRefused(code, out, 'exit code and last line only', lost=['rule broken: tax rate above ceiling'],
                           empty=True)
        self.assertEqual(read(os.path.join(folder, 'tax.unverified.cfg')), b'')

    def test_a_silent_checker_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(silent_project, '--runs', '2', '-j', '2')
        command = self.assertRefused(code, out, 'exit code only', empty=True)
        self.assertEqual(read(os.path.join(folder, 'data.unverified.txt')), b'')
        self.assertIn('printed nothing else', out)
        self.assertIn('--match ' + quoted('what the real failure prints'), command)

    @unittest.skipUnless(shutil.which('bash'), 'bash is required')
    def test_a_silent_checker_inside_a_wrapper_on_an_empty_answer_is_not_verified(self):
        code, out, folder = self.run_project(silent_wrapped_project, '--runs', '2', '-j', '2')
        self.assertRefused(code, out, 'exit code and summary line only', empty=True)
        self.assertEqual(read(os.path.join(folder, 'orders.unverified.txt')), b'')

    def test_a_diff_whose_wrapper_loses_the_inner_error_is_not_verified(self):
        code, out, folder = self.run_project(diff_project, '--runs', '2', '-j', '2')
        self.assertRefused(code, out, 'exit code and summary line only', lost=['rule broken: negative amount'])
        self.assertIn('NOT verified: GOOD + these fails as the target 2/2', out)
        self.assertIn('+ mode=strict', out)

    # ---- The refusal helps: its command verifies ----

    def test_the_printed_command_holds_on_to_the_lost_line_and_verifies(self):
        code, out, folder = self.run_project(plain_project, '--runs', '2', '-j', '2')
        command = self.assertRefused(code, out, 'exit code and last line only',
                                     lost=['rule broken: tax rate above ceiling'], empty=True)
        code, out = self.rerun(command, folder)
        self.assertVerified(code, out, 'verified')
        self.assertEqual(read(os.path.join(folder, 'tax.whittled.cfg')).strip(), b'tax=99', out)

    def test_the_printed_command_lets_a_row_number_and_the_inputs_name_move(self):
        code, out, folder = self.run_project(counted_project, '--runs', '2', '-j', '2')
        # the line that says the file and its row count is masked alike on both sides: only the rule's line is lost
        command = self.assertRefused(code, out, 'exit code and summary line only',
                                     lost=['rule broken: row 11 has a negative amount'], empty=True,
                                     pinned=r'rule broken: row \d+ has a negative amount')
        code, out = self.rerun(command, folder)
        self.assertVerified(code, out, 'verified')
        self.assertEqual(read(os.path.join(folder, 'amounts.whittled.cfg')).strip(), b'amount=-5', out)

    def test_the_match_pattern_frees_what_moves_and_the_pattern_is_quoted_as_one_word(self):
        sys.path.insert(0, ROOT)
        from whittlelib import checking
        from whittlelib.fingerprint import Lines
        from whittlelib.scope import InputScope
        lines = Lines([], None, InputScope(self.dir, names=['orders.txt', 'orders.whittled.txt']))
        line = 'rule [E1]: fee (150%) + tax for row 12, see orders.txt (12 rows) and E0425 and x_1 and 1.5 s'
        pattern = lines.pin(line)
        self.assertEqual(pattern, r'rule \[E1\]: fee \(\d+%\) \+ tax for row \d+, see \S+ \(\d+ rows\) and E0425'
                                  r' and x_1 and \d+(?:\.\d+)? s')
        self.assertIsNotNone(re.fullmatch(pattern, line))
        self.assertIsNotNone(re.fullmatch(pattern, 'rule [E1]: fee (7%) + tax for row 1, see orders.whittled.txt '
                                                   '(1 rows) and E0425 and x_1 and 2.25 s'))
        self.assertIsNone(re.fullmatch(pattern, 'rule [E1]: fee (7%) + tax for row 1, see orders.whittled.txt '
                                                '(1 rows) and E0308 and x_1 and 2.25 s'))
        self.assertEqual(checking.quote_arg('rule broken: negative price'), quoted('rule broken: negative price'))
        self.assertEqual(checking.quote_arg('say "hi"'), quoted('say "hi"'))

    # ---- What the guard costs, and what it does not touch ----

    def test_right_answers_stay_verified_and_strong_targets_are_untouched(self):
        for build, label in ((right_summary_project, 'verified (by exit code and summary line only)'),
                             (right_last_line_project, 'verified (by exit code and last line only)')):
            code, out, folder = self.run_project(build, '--runs', '2', '-j', '2')
            self.assertVerified(code, out, label)
        # a line per passing row goes with the rows: a loop's progress about items the answer dropped, no lost line
        # (class WS round, tests/test_ws.py; it was the guard's cost, refused)
        code, out, folder = self.run_project(right_progress_project, '--runs', '2', '-j', '2')
        self.assertVerified(code, out, 'verified (by exit code and summary line only)')
        self.assertEqual(read(os.path.join(folder, 'r3.whittled.cfg')).strip(), b'price=-5', out)
        # an error whittle reads: an answer may print fewer lines
        code, out, folder = self.run_project(strong_project, '--runs', '2', '-j', '2')
        self.assertVerified(code, out, 'verified')
        self.assertEqual(read(os.path.join(folder, 'strong.whittled.txt')).strip(), b'BOOM', out)
        # --any-failure asks for the exit code alone: an empty answer is still said to need none of the input
        code, out, folder = self.run_project(silent_project, '--runs', '2', '-j', '2', '--any-failure')
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        self.assertIn('an empty input fails the same way, so this failure does not depend on the input', out)


if __name__ == '__main__':
    unittest.main()
