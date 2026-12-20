"""Weak-basis guard: when whittle compares only an exit code, summary line or last line, a wrapper
(npm, make, bash, .bat) or a plain-sentence checker can hide a changed or vanished inner error and
still match. An empty answer or one that lost a line the original printed must not be called
verified; instead whittle says what was compared, names the lost line (or that the answer is empty),
and prints the command to run again with --match.

Run from the repository root:   python -m unittest tests.test_weak_basis -v
"""
import json
import os
import re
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


def whittle(*args, cwd=None):
    """Run whittle; return (exit code, combined output with LF line ends)."""
    done = subprocess.run([PY, WHITTLE, *args], cwd=cwd, capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def remove(path):
    shutil.rmtree(path, **{'onexc' if sys.version_info >= (3, 12) else 'onerror':
                           lambda func, p, _: (os.chmod(p, stat.S_IWRITE), func(p))})


def quote_match(pattern):
    """How the refusal quotes `--match <pattern>` for the current shell."""
    if os.name == 'nt':
        return '"' + pattern.replace('"', '\\"') + '"'
    quoted = shlex.quote(pattern)
    return quoted if quoted.startswith("'") else f"'{quoted}'"


def extract_rerun(out):
    """Extract the suggested `whittle ... --match ... -- ...` command line from a refusal."""
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith('whittle ') and '--match ' in stripped and ' -- ' in stripped:
            return stripped
    return None


class WeakBasisTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-weak-basis-')
        self.addCleanup(remove, self.dir)

    def write(self, name, data, newline='\n'):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(data, bytes):
            with open(path, 'wb') as f:
                f.write(data)
        else:
            with open(path, 'w', encoding='utf-8', newline=newline) as f:
                f.write(data)
        return path

    def assertRefused(self, code, out, basis, lost=None, empty=False):
        """Assert a helpful weak-basis refusal: exit 1, not verified, names basis and lost/empty,
        prints a quoted --match rerun command, and never claims independence from the input."""
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertIn(basis, out)
        if empty:
            self.assertIn('answer is empty', out)
        cmd = extract_rerun(out)
        self.assertIsNotNone(cmd, 'expected a runnable --match command:\n' + out)
        if lost is not None:
            self.assertIn(lost, out)
            self.assertIn(f'--match {quote_match(lost)}', cmd, out)
        return cmd

    # ---- Repros: wrapper or plain-sentence checker hides a vanished inner error ----

    @unittest.skipUnless(shutil.which('npm') and shutil.which('node'), 'npm and node are required')
    def test_npm_wrapper_hiding_plain_error_is_not_verified(self):
        self.write('package.json', json.dumps({
            'name': 'demo',
            'version': '1.0.0',
            'scripts': {'check': 'node check.js'},
        }))
        self.write('check.js', (
            'const fs = require("fs");\n'
            'const text = fs.readFileSync(process.argv[2], "utf8");\n'
            'if (!text.trim()) {\n'
            '  console.error("check failed");\n'
            '  process.exit(1);\n'
            '}\n'
            'if (text.includes("price=-5")) {\n'
            '  console.error("rule broken: negative price");\n'
            '  console.error("check failed");\n'
            '  process.exit(1);\n'
            '}\n'
        ))
        lines = ''.join(f'item={i}\n' for i in range(10)) + 'price=-5\nitem=99\n'
        self.write('orders.txt', lines)
        code, out = whittle('shrink', 'orders.txt', '--runs', '2', '-j', '2',
                            '--', 'npm', 'run', 'check', '--', '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost='rule broken: negative price', empty=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'orders.whittled.txt')), out)

    @unittest.skipUnless(shutil.which('make'), 'make is required')
    def test_make_wrapper_hiding_plain_error_is_not_verified(self):
        self.write('Makefile', 'check:\n\t@$(PY) check.py "$(INPUT)"\n')
        self.write('check.py', (
            'import sys\n'
            'text = open(sys.argv[1], encoding="utf-8").read()\n'
            'if not text.strip():\n'
            '    sys.exit(1)\n'
            'if "rate=999" in text:\n'
            '    print("rule broken: rate above ceiling")\n'
            '    sys.exit(1)\n'
        ))
        lines = ''.join(f'row={i}\n' for i in range(10)) + 'rate=999\nrow=99\n'
        self.write('rates.cfg', lines)
        code, out = whittle('shrink', 'rates.cfg', '--runs', '2', '-j', '2',
                            '--', 'make', 'check', f'PY={PY}', 'INPUT={}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost='rule broken: rate above ceiling', empty=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'rates.whittled.cfg')), out)

    @unittest.skipUnless(shutil.which('bash'), 'bash is required')
    def test_bash_wrapper_losing_inner_error_on_nonempty_answer_is_not_verified(self):
        # Non-empty wrong answer: empty input passes, `mode=strict` alone fails silently for
        # missing `amount=`, dropping `rule broken: negative amount` while the wrapper prints
        # the same `check failed` summary.
        self.write('run.sh', (
            '#!/usr/bin/env bash\n'
            '"$1" check.py "$2"\n'
            'if [ $? -ne 0 ]; then\n'
            '  echo "check failed" >&2\n'
            '  exit 1\n'
            'fi\n'
        ))
        self.write('check.py', (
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
        lines = 'mode=strict\n' + ''.join(f'row={i}\n' for i in range(10)) + 'amount=-5\n'
        self.write('ledger.cfg', lines)
        code, out = whittle('shrink', 'ledger.cfg', '--runs', '2', '-j', '2',
                            '--', 'bash', 'run.sh', PY, '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost='rule broken: negative amount', empty=False)
        saved = os.path.join(self.dir, 'ledger.whittled.cfg')
        self.assertTrue(os.path.exists(saved), out)
        self.assertGreater(len(read(saved)), 0, 'expected non-empty saved answer')

    @unittest.skipUnless(os.name == 'nt', 'Windows .bat wrapper')
    def test_bat_wrapper_hiding_plain_error_is_not_verified(self):
        self.write('check.bat', (
            '@echo off\n'
            '"%~1" "%~dp0check.py" "%~2"\n'
            'if errorlevel 1 (\n'
            '  (echo check failed) 1>&2\n'
            '  exit /b 1\n'
            ')\n'
        ), newline='\r\n')
        self.write('check.py', (
            'import sys\n'
            'text = open(sys.argv[1], encoding="utf-8").read()\n'
            'if not text.strip():\n'
            '    sys.exit(1)\n'
            'if "discount=150" in text:\n'
            '    print("policy rejected: discount above ceiling")\n'
            '    sys.exit(1)\n'
        ))
        lines = ''.join(f'sku={i}\n' for i in range(10)) + 'discount=150\nsku=99\n'
        self.write('promo.cfg', lines)
        code, out = whittle('shrink', 'promo.cfg', '--runs', '2', '-j', '2',
                            '--', 'cmd', '/c', '.\\check.bat', PY, '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost='policy rejected: discount above ceiling', empty=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'promo.whittled.cfg')), out)

    def test_plain_sentence_inner_error_lost_is_not_verified(self):
        # No error-looking word anywhere: basis is exit code and last line only (`stopping`).
        self.write('checker.py', (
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
        ))
        lines = ''.join(f'line={i}\n' for i in range(10)) + 'tax=99\nline=99\n'
        self.write('tax.cfg', lines)
        code, out = whittle('shrink', 'tax.cfg', '--runs', '2', '-j', '2',
                            '--', PY, 'checker.py', '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and last line only',
                           lost='rule broken: tax rate above ceiling', empty=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'tax.whittled.cfg')), out)

    def test_silent_exit_code_only_empty_answer_is_not_verified(self):
        # Silent checker: fails with no output both on BAD and on an empty file.
        self.write('silent_check.py', (
            'import sys\n'
            'text = open(sys.argv[1], encoding="utf-8").read()\n'
            'if not text.strip() or "BAD" in text:\n'
            '    sys.exit(1)\n'
        ))
        lines = ''.join(f'row={i}\n' for i in range(10)) + 'BAD\nrow=99\n'
        self.write('data.txt', lines)
        code, out = whittle('shrink', 'data.txt', '--runs', '2', '-j', '2',
                            '--', PY, 'silent_check.py', '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code only', lost=None, empty=True)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'data.whittled.txt')), out)

    def test_diff_wrapper_losing_inner_error_is_not_verified(self):
        self.write('check.py', (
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
        self.write('good.cfg', 'row=1\nrow=2\n')
        self.write('bad.cfg', 'mode=strict\nrow=1\nrow=2\namount=-5\n')
        code, out = whittle('diff', 'good.cfg', 'bad.cfg', '--runs', '2', '-j', '2',
                            '--', PY, 'check.py', '{}', cwd=self.dir)
        self.assertRefused(code, out, 'exit code and summary line only',
                           lost='rule broken: negative amount', empty=False)

    def test_refusal_match_command_pins_the_lost_line_and_verifies(self):
        self.write('checker.py', (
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
        ))
        self.write('tax.cfg', ''.join(f'line={i}\n' for i in range(10)) + 'tax=99\n')
        code, out = whittle('shrink', 'tax.cfg', '--runs', '2', '-j', '2',
                            '--', PY, 'checker.py', '{}', cwd=self.dir)
        cmd = self.assertRefused(code, out, 'exit code and last line only',
                                 lost='rule broken: tax rate above ceiling', empty=True)
        # Re-run using the exact arguments suggested by the refusal (replacing leading `whittle`).
        argv = shlex.split(cmd, posix=(os.name != 'nt'))[1:]
        if os.name == 'nt':
            argv = [a[1:-1] if len(a) >= 2 and a[0] == a[-1] == '"' else a for a in argv]
        code2, out2 = whittle(*argv, cwd=self.dir)
        self.assertEqual(code2, 0, out2)
        self.assertIn('verified: fails as the target in 2/2 runs', out2)
        self.assertEqual(read(os.path.join(self.dir, 'tax.whittled.cfg')).strip(), b'tax=99', out2)

    # ---- Three RIGHT weak-basis cases: measure what the guard preserves vs refuses ----

    def test_right_weak_basis_cases_and_lost_progress_line(self):
        # RIGHT 1: summary-only basis where the inner error stays identical -> verified.
        self.write('r1.py', (
            'import sys\n'
            'if "price=-5" in open(sys.argv[1], encoding="utf-8").read():\n'
            '    print("rule broken: negative price")\n'
            '    print("check failed")\n'
            '    sys.exit(1)\n'
        ))
        self.write('r1.cfg', ''.join(f'item={i}\n' for i in range(10)) + 'price=-5\n')
        code1, out1 = whittle('shrink', 'r1.cfg', '--runs', '2', '-j', '2',
                              '--', PY, 'r1.py', '{}', cwd=self.dir)
        self.assertEqual(code1, 0, out1)
        self.assertIn('verified (by exit code and summary line only): fails as the target in 2/2 runs', out1)
        self.assertEqual(read(os.path.join(self.dir, 'r1.whittled.cfg')).strip(), b'price=-5')

        # RIGHT 2: last-line basis whose counts, line numbers and filename change as it shrinks -> verified.
        self.write('r2.py', (
            'import sys\n'
            'lines = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
            'for n, line in enumerate(lines, 1):\n'
            '    if "BAD" in line:\n'
            '        print(f"reading {sys.argv[1]} ({len(lines)} lines)")\n'
            '        print(f"rule broken: row {n} has bad value")\n'
            '        print("done")\n'
            '        sys.exit(1)\n'
        ))
        self.write('r2.txt', ''.join(f'ok_{i}\n' for i in range(10)) + 'BAD\nok_99\n')
        code2, out2 = whittle('shrink', 'r2.txt', '--runs', '2', '-j', '2',
                              '--', PY, 'r2.py', '{}', cwd=self.dir)
        self.assertEqual(code2, 0, out2)
        self.assertIn('verified (by exit code and last line only): fails as the target in 2/2 runs', out2)
        self.assertEqual(read(os.path.join(self.dir, 'r2.whittled.txt')).strip(), b'BAD')

        # RIGHT 3: summary-only basis that prints per-item status lines for passing items that shrink away;
        # the inner error is kept, but the lost per-item line triggers the guard with a --match hint.
        self.write('r3.py', (
            'import sys\n'
            'for line in open(sys.argv[1], encoding="utf-8").read().splitlines():\n'
            '    if line == "price=-5":\n'
            '        print("rule broken: negative price")\n'
            '        print("check failed")\n'
            '        sys.exit(1)\n'
            '    if line.strip():\n'
            '        print(f"item ok: {line}")\n'
        ))
        self.write('r3.cfg', 'ok_1\nok_2\nprice=-5\n')
        code3, out3 = whittle('shrink', 'r3.cfg', '--runs', '2', '-j', '2',
                              '--', PY, 'r3.py', '{}', cwd=self.dir)
        self.assertRefused(code3, out3, 'exit code and summary line only',
                           lost='item ok: ok_1', empty=False)

    def test_lost_line_with_regex_metacharacters_is_escaped_and_strong_targets_untouched(self):
        # 1. A lost line with regex metacharacters (`[E1]`, `(150%)`, `+`) must be escaped in
        #    the suggested `--match` command so re-running it works without a regex error.
        self.write('meta.py', (
            'import sys\n'
            'text = open(sys.argv[1], encoding="utf-8").read()\n'
            'if not text.strip():\n'
            '    print("check failed")\n'
            '    sys.exit(1)\n'
            'if "fee=150" in text:\n'
            '    print("rule [E1]: fee (150%) + tax")\n'
            '    print("check failed")\n'
            '    sys.exit(1)\n'
        ))
        self.write('fees.cfg', ''.join(f'row={i}\n' for i in range(8)) + 'fee=150\n')
        code, out = whittle('shrink', 'fees.cfg', '--runs', '2', '-j', '2',
                            '--', PY, 'meta.py', '{}', cwd=self.dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('rule [E1]: fee (150%) + tax', out)
        cmd = extract_rerun(out)
        self.assertIsNotNone(cmd, out)
        argv = shlex.split(cmd, posix=(os.name != 'nt'))[1:]
        if os.name == 'nt':
            argv = [a[1:-1] if len(a) >= 2 and a[0] == a[-1] == '"' else a for a in argv]
        code2, out2 = whittle(*argv, cwd=self.dir)
        self.assertEqual(code2, 0, out2)
        self.assertIn('verified: fails as the target in 2/2 runs', out2)
        self.assertEqual(read(os.path.join(self.dir, 'fees.whittled.cfg')).strip(), b'fee=150', out2)

        # 2. A strong target that prints fewer lines when shrunk is NEVER refused by the weak-basis guard.
        self.write('strong.py', (
            'import sys\n'
            'text = open(sys.argv[1], encoding="utf-8").read()\n'
            'if "extra" in text:\n'
            '    print("optional preamble")\n'
            'if "BOOM" in text:\n'
            '    raise ValueError("real strong failure")\n'
        ))
        self.write('strong.txt', 'extra\nrow1\nBOOM\nrow2\n')
        code3, out3 = whittle('shrink', 'strong.txt', '--runs', '2', '-j', '2',
                              '--', PY, 'strong.py', '{}', cwd=self.dir)
        self.assertEqual(code3, 0, out3)
        self.assertIn('verified: fails as the target in 2/2 runs', out3)
        self.assertEqual(read(os.path.join(self.dir, 'strong.whittled.txt')).strip(), b'BOOM', out3)


if __name__ == '__main__':
    unittest.main()
