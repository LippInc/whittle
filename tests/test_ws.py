"""Class WS: a last line that names no cause (`RESULT: FAILED`, `check step failed`) and a build driver's line that only
says its child command failed (MSBuild's Exec `error MSB3073: The command "..." exited with code 2.`, gradle's `>
Task :run FAILED`) are weak evidence: two paths of a program print them alike. The `target:` and `verified:` lines say
so, and the weak-basis guard applies: an answer that loses a line the original printed is not verified. A short line
that names its cause (`error: no such file: x.cfg`, `KeyError: 'price'`) stays an error whittle read.

And the guard's cost, item 4: a loop's progress about input items (`ok alpha`, `[1/4] loading alpha.mjs`), which
goes with the items the answer rightly dropped, neither refuses that answer nor is offered as the `--match` pin; a lost
line that may carry the cause (`row 1: price must be positive`, `checked gadget: stock below zero`) still refuses, and
so does an empty answer.

Run from the repository root:   python -m unittest tests.test_ws -v
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WHITTLE = os.path.join(ROOT, 'whittle.py')
PY = sys.executable
sys.path.insert(0, ROOT)

from whittlelib.fingerprint import Lines, failure, render  # noqa: E402
from whittlelib.masking import Source  # noqa: E402
from whittlelib.scope import InputScope  # noqa: E402

WEAK = ('code', 'summary', 'last')
SUMMARY_BASIS = 'exit code and summary line only'


def whittle(*args, cwd=None):
    """Run whittle; return (exit code, combined output with LF line ends)."""
    done = subprocess.run([PY, WHITTLE, *args], cwd=cwd, capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def write(folder, name, data, newline='\n'):
    path = os.path.join(folder, name)
    with open(path, 'w', encoding='utf-8', newline=newline) as f:
        f.write(data)
    return path


def read(path):
    with open(path, 'rb') as f:
        return f.read()


def quoted(word):
    """`word` as one argument for the shell of this system."""
    if os.name == 'nt':
        return '"' + word.replace('"', '\\"') + '"'
    return "'" + word.replace("'", "'\\''") + "'"


# ---- What one run's output says: shapes read by failure() alone ----

# a last line that names no cause, after lines that do not look like an error
GENERIC_LAST = [
    'loading rows\nrow 1 ok\nRESULT: FAILED\n',
    'check step failed\n',
    'running checks\nChecks failed\n',
    'reading config\nValidation failed.\n',
    'Status: FAILURE\n',
    'error: build failed\n',
    'Error: check step failed\n',
    '*** pipeline FAILED ***\n',
    'job failed with exit code 3\n',
    'running\nFAILED\n',  # bare error markers
    'FAILED\n  price must be positive\n',  # a bare marker keeps the reason under it from making it a target
    'checking\n==58==ABORTING\n',
]
# short lines that name their cause: a file, a key, a field, a row, a value
SPECIFIC = [
    'error: no such file: x.cfg\n',
    "KeyError: 'price'\n",
    'price check failed: row 7 negative\n',
    'failed: missing field qty\n',
    'fatal: config x.cfg unreadable\n',
    'Error: cannot open orders.csv\n',
    'check failed for invoice_42\n',
    'Error: Not Found\n',  # a lookup that missed (review M3)
    'error: test not found\n',
    # a line that names no cause, with its cause under it: indented, or after its colon
    'check step failed\n  price must be positive\n',
    'ERROR: deploy aborted:\nfailed to apply migration 0042: relation "orders" does not exist\n',
]
# MSBuild's Exec task, as dotnet msbuild 9.0.311 printed it with its output redirected (captured on this machine)
MSBUILD = ('  checking rows\n  row 4: price is zero\n'
           'C:\\w\\msb\\run.proj(3,5): error MSB3073: The command "python check.py data.txt" exited with code 2.\n')
# gradle's `run` task whose java child exited 1 with no exception (gradle's usual wording; gradle is not on this
# machine, so this shape is not captured)
GRADLE = ("> Task :run FAILED\n\nFAILURE: Build failed with an exception.\n\n* What went wrong:\n"
          "Execution failed for task ':run'.\n> Process 'command 'C:\\jdk\\bin\\java.exe'' finished with non-zero exit"
          " value 1\n\n* Try:\n> Run with --stacktrace option to get the stack trace.\n\nBUILD FAILED in 2s\n"
          "2 actionable tasks: 1 executed, 1 up-to-date\n")
DRIVER_ONLY = {
    'msbuild exec': MSBUILD,
    'msbuild exec, no child output': MSBUILD.split('\n', 2)[2],
    'gradle run task': GRADLE,
    'gradle run task of a subproject': GRADLE.replace(':run', ':app:run'),
    'cargo run': ("    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.02s\n     Running `target\\debug"
                  "\\app.exe`\nchecking\nerror: process didn't exit successfully: `target\\debug\\app.exe` (exit code:"
                  " 2)\n"),
    'npm (npm 6)': 'npm ERR! code ELIFECYCLE\nnpm ERR! errno 1\nnpm ERR! demo@1.0.0 check: `node check.js`\nnpm ERR! Exit status 1\n',
    'make': 'python check.py x\nmake: *** [Makefile:2: check] Error 1\n',
    'shell wrapper': 'step 2 of 3\nstep failed\n',
}
# lines that look like an error and are none (review H1's nine, and a located one)
NOISE = [
    'connection error, using cached prices',
    'retry 1 after timeout error',
    'ignoring errors in optional section',
    'loaded error codes table',
    'INFO error budget: 3 left',
    'DEBUG: on_error handler installed',
    'warning: deprecated field, will fail in v3',
    'npm warn deprecated foo@1: error-prone',
    '2024-01-01 12:00:00 ERROR telemetry: upload failed',
    'Using fallback: telemetry upload failed',
    'cache.py:12: info: cache error, refetching',
]
CHILD = 'price check failed: row 4 is zero'
DRIVER_AND_CHILD = {
    'msbuild exec': MSBUILD.replace('row 4: price is zero', CHILD),
    'gradle run task': f'> Task :run\n{CHILD}\n\n' + GRADLE,
    'cargo run': f'     Running `target\\debug\\app.exe`\n{CHILD}\nerror: process didn\'t exit successfully: '
                 '`target\\debug\\app.exe` (exit code: 1)\n',
}


class ReadTest(unittest.TestCase):
    def test_generic_last_lines_are_weak(self):
        for text in GENERIC_LAST:
            with self.subTest(text=text):
                self.assertIn(failure(text).form, WEAK, render(failure(text)))

    def test_a_task_failed_line_under_makes_error_line_stays_off_the_target(self):
        # gradle's `> Task :run FAILED` names no cause, so it never becomes the error line: make's line above it
        # (the last one that names a place) stays it (read as telling, the driver's line below became the target)
        parsed = failure('make: *** [Makefile:2: check] Error 1\n> Task :run FAILED\n')
        self.assertIn(parsed.form, WEAK, render(parsed))
        self.assertEqual(render(parsed), 'make: *** [Makefile:N: check] Error N')

    def test_noise_above_a_no_cause_line_is_no_target(self):
        # review H1: with the last line out of `telling`, a line above it that only looks like an error became the
        # strong target, and an answer printing that line alone was verified
        for noise in NOISE:
            for last in ('RESULT: FAILED', 'check step failed', 'Build failed', 'Error: 1 test failed'):
                with self.subTest(noise=noise, last=last):
                    parsed = failure(f'start\n{noise}\nchecking rows\n{last}\n')
                    self.assertIn(parsed.form, WEAK, render(parsed))
                    self.assertNotIn(render(failure(noise + '\n')), render(parsed))

    def test_short_specific_lines_are_not_weak(self):
        for text in SPECIFIC:
            with self.subTest(text=text):
                self.assertNotIn(failure(text).form, WEAK, render(failure(text)))

    def test_driver_only_outputs_are_weak(self):
        for name, text in DRIVER_ONLY.items():
            with self.subTest(name=name):
                self.assertIn(failure(text).form, WEAK, render(failure(text)))

    def test_a_driver_line_with_the_childs_error_reads_the_childs(self):
        for name, text in DRIVER_AND_CHILD.items():
            with self.subTest(name=name):
                parsed = failure(text)
                self.assertNotIn(parsed.form, WEAK, render(parsed))
                self.assertEqual(render(parsed), 'price check failed: row N is zero')


# ---- Lines.lost: what a lost progress line is ----

class LostTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-ws-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def lost(self, original, answer_bytes, answer_output, source=None):
        source = source if source is not None else original_input
        lines = Lines([original], Source(source, False), InputScope(self.dir, names=['in.txt', 'in.whittled.txt']))
        return lines.lost([answer_output], answer_bytes)

    def test_a_loops_progress_about_dropped_items_is_not_lost(self):
        self.assertEqual(self.lost('ok alpha\nok beta\ncheck failed\n', b'bad_x', 'check failed\n'), [])
        self.assertEqual(self.lost('[1/3] loading alpha.mjs\n[2/3] loading beta.mjs\n1 error\n', b'bad.mjs',
                                   '1 error\n', 'alpha.mjs\nbeta.mjs\nbad.mjs\n'), [])

    def test_a_lost_diagnostic_is_lost_still(self):
        self.assertEqual(self.lost('ok alpha\nok beta\nrow 3: price must be positive\ncheck failed\n', b'price=',
                                   'check failed\n'), ['row 3: price must be positive'])
        self.assertEqual(self.lost('checked alpha\nchecked beta: stock below zero\nchecked gamma\nRESULT: FAILED\n',
                                   b'=', 'RESULT: FAILED\n'), ['checked beta: stock below zero'])
        # a diagnostic printed for two items or more, with no error word: a loop's too, but no progress
        self.assertEqual(self.lost('alpha: no price\nbeta: no price\ncheck failed\n', b'gamma', 'check failed\n'),
                         ['alpha: no price'])
        self.assertEqual(self.lost('checked alpha: stock below zero\nchecked beta: stock below zero\nRESULT: FAILED\n',
                                   b'gamma', 'RESULT: FAILED\n'), ['checked alpha: stock below zero'])
        # an error word, with progress words only around it
        self.assertEqual(self.lost('ok alpha\nok beta\nloading alpha failed\nloading beta failed\ncheck failed\n',
                                   b'x', 'check failed\n'), ['loading alpha failed'])

    def test_progress_is_lost_when_the_answer_keeps_the_item_or_is_empty_or_printed_once(self):
        # the answer holds alpha and beta, yet printed no `ok` line: another path of the program
        self.assertEqual(self.lost('ok alpha\nok beta\ncheck failed\n', b'alpha\nbeta\nbad_x', 'check failed\n'),
                         ['ok alpha'])
        # the answer holds alpha and beta (gamma went) and printed no `ok` line: every item must be gone (review M2)
        self.assertEqual(self.lost('ok alpha\nok beta\nok gamma\ncheck failed\n', b'alpha\nbeta\nbad_x',
                                   'check failed\n'), ['ok alpha'])
        # an empty answer
        self.assertEqual(self.lost('ok alpha\nok beta\ncheck failed\n', b'', 'check failed\n'), ['ok alpha'])
        # one item's line alone is no loop's
        self.assertEqual(self.lost('loaded alpha\ncheck failed\n', b'bad_x', 'check failed\n'), ['loaded alpha'])
        # diff's answer is no bytes: nothing to tell an item by
        self.assertEqual(self.lost('ok alpha\nok beta\ncheck failed\n', [1, 2], 'check failed\n'), ['ok alpha'])


original_input = 'alpha\nbeta\ngamma\nprice=-5\nbad_x\nrow\n'


# ---- Whole runs: each project returns whittle's command line ----

def py_result_failed(folder):
    """Python: `RESULT: FAILED` after a row's line for a zero price; a price with no value fails by another path that
    prints `RESULT: FAILED` alone (the class's shape: a row with no value against one whose value is 0)."""
    write(folder, 'chk.py', (
        'import sys\n'
        'rows = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
        'for n, row in enumerate(rows, 1):\n'
        '    if row.startswith("price="):\n'
        '        value = row[6:]\n'
        '        if value == "":\n'
        '            print("RESULT: FAILED"); sys.exit(1)\n'
        '        if float(value) == 0:\n'
        '            print(f"row {n}: price is zero")\n'
        '            print("RESULT: FAILED"); sys.exit(1)\n'
    ))
    write(folder, 'data.txt', 'item=1\nitem=2\nitem=3\nprice=0\nitem=4\n')
    return ['shrink', 'data.txt', '--', PY, 'chk.py', '{}']


def wrapper_swallows_child(folder):
    """A bash wrapper that swallows its child's output and prints `check step failed`: the child exits 2 on a zero
    price and 3 on a price with no value."""
    write(folder, 'run.sh', '#!/usr/bin/env bash\n"$1" check.py "$2" >/dev/null 2>&1 || { echo "check step failed"; exit 1; }\n')
    write(folder, 'check.py', (
        'import sys\n'
        'for row in open(sys.argv[1], encoding="utf-8").read().splitlines():\n'
        '    if row == "price=":\n'
        '        sys.exit(3)\n'
        '    if row.startswith("price=") and float(row[6:]) == 0:\n'
        '        print("price is zero")\n'
        '        sys.exit(2)\n'
    ))
    write(folder, 'data.txt', 'item=1\nitem=2\nprice=0\nitem=3\n')
    return ['shrink', 'data.txt', '--', 'bash', 'run.sh', PY, '{}']


NODE_CHECKS = (
    'const lines = require("fs").readFileSync(process.argv[2], "utf8").split("\\n");\n'
    'let bad = false;\n'
    'lines.forEach((line, i) => {\n'
    '  if (line === "qty=") bad = true;\n'
    '  else if (line.startsWith("qty=") && Number(line.slice(4)) === 0) {\n'
    '    console.log(`order ${i + 1}: quantity below minimum`);\n'
    '    bad = true;\n'
    '  }\n'
    '});\n'
    'if (bad) { console.log("Checks failed"); process.exit(1); }\n'
)


def node_checks_failed(folder):
    """Node: `Checks failed` after an order's line for a zero quantity; `qty=` with no value fails silently."""
    write(folder, 'check.js', NODE_CHECKS)
    write(folder, 'orders.txt', 'sku=1\nsku=2\nqty=0\nsku=3\n')
    return ['shrink', 'orders.txt', '--', 'node', 'check.js', '{}']


MSBUILD_PROJ = (
    '<Project DefaultTargets="Check">\n'
    '  <Target Name="Check">\n'
    '    <Exec Command="&quot;$(Py)&quot; check.py &quot;$(Input)&quot;" />\n'
    '  </Target>\n'
    '</Project>\n'
)


def msbuild_exec(folder):
    """MSBuild's Exec runs a checker that exits 2 on a zero price, with a row's line, and 2 on a price with no value,
    silently: MSB3073's line is the same for both."""
    write(folder, 'run.proj', MSBUILD_PROJ)
    write(folder, 'check.py', (
        'import sys\n'
        'for n, row in enumerate(open(sys.argv[1], encoding="utf-8").read().splitlines(), 1):\n'
        '    if row == "price=":\n'
        '        sys.exit(2)\n'
        '    if row.startswith("price=") and float(row[6:]) == 0:\n'
        '        print(f"row {n}: price is zero")\n'
        '        sys.exit(2)\n'
    ))
    write(folder, 'data.txt', 'item=1\nitem=2\nprice=0\nitem=3\n')
    return ['shrink', 'data.txt', '--', 'dotnet', 'msbuild', 'run.proj', '-nologo', '-nodeReuse:false', f'-p:Py={PY}',
            '-p:Input={}']


def py_loop_progress(folder):
    """Python: `ok <name>` for each good item, then `check failed` at the bad one; an empty input passes."""
    write(folder, 'loop.py', (
        'import sys\n'
        'for name in open(sys.argv[1], encoding="utf-8").read().split():\n'
        '    if name.startswith("bad_"):\n'
        '        print("check failed")\n'
        '        sys.exit(1)\n'
        '    print(f"ok {name}")\n'
    ))
    write(folder, 'names.txt', 'alpha\nbeta\ngamma\nbad_delta\nepsilon\n')
    return ['shrink', 'names.txt', '--', PY, 'loop.py', '{}']


def node_launcher_progress(folder):
    """Node: a launcher that loads each module a manifest names (`[i/n] loading <file>`) and stops at the broken one
    with `1 error`."""
    write(folder, 'launch.js', (
        'const names = require("fs").readFileSync(process.argv[2], "utf8").split(/\\s+/).filter(Boolean);\n'
        'names.forEach((name, i) => {\n'
        '  if (name.includes("broken")) { console.error("1 error"); process.exit(1); }\n'
        '  console.log(`[${i + 1}/${names.length}] loading ${name}`);\n'
        '});\n'
    ))
    write(folder, 'manifest.txt', 'alpha.mjs\nbeta.mjs\ngamma.mjs\nbroken.mjs\nomega.mjs\n')
    return ['shrink', 'manifest.txt', '--', 'node', 'launch.js', '{}']


def py_lost_row_line(folder):
    """Python: a row's diagnostic, then `loaded <name>` for each later item, then `check failed`; a price with no value
    fails by another path that prints `check failed` alone. The progress lines come after the diagnostic, so the base's
    pin, the last lost line, was a progress line."""
    write(folder, 'rows.py', (
        'import sys\n'
        'bad = False\n'
        'for n, row in enumerate(open(sys.argv[1], encoding="utf-8").read().splitlines(), 1):\n'
        '    name, _, value = row.partition("=")\n'
        '    if name == "price":\n'
        '        if value == "":\n'
        '            bad = True\n'
        '        elif float(value) <= 0:\n'
        '            print(f"row {n}: price must be positive")\n'
        '            bad = True\n'
        '        continue\n'
        '    if name:\n'
        '        print(f"loaded {name}")\n'
        'if bad:\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'rows.txt', 'price=-5\nalpha=1\nbeta=2\ngamma=3\n')
    return ['shrink', 'rows.txt', '--', PY, 'rows.py', '{}']


def node_lost_checked_line(folder):
    """Node: `checked <name>` for each item, `checked <name>: stock below zero` for the bad one (no error word), then
    `RESULT: FAILED`; an item with no value fails silently."""
    write(folder, 'stock.js', (
        'const rows = require("fs").readFileSync(process.argv[2], "utf8").split("\\n").filter(Boolean);\n'
        'let bad = false;\n'
        'for (const row of rows) {\n'
        '  const [name, value] = row.split("=");\n'
        '  if (value === undefined || value === "") { bad = true; continue; }\n'
        '  if (Number(value) < 0) { console.log(`checked ${name}: stock below zero`); bad = true; continue; }\n'
        '  console.log(`checked ${name}`);\n'
        '}\n'
        'if (bad) { console.log("RESULT: FAILED"); process.exit(1); }\n'
    ))
    write(folder, 'stock.txt', 'widget=4\ngadget=-2\nsprocket=7\nflange=1\n')
    return ['shrink', 'stock.txt', '--', 'node', 'stock.js', '{}']


def py_progress_empty(folder):
    """Python: `ok <name>` for each item; an empty input fails with the same `check failed`."""
    write(folder, 'loop.py', (
        'import sys\n'
        'names = open(sys.argv[1], encoding="utf-8").read().split()\n'
        'for name in names:\n'
        '    if name.startswith("bad_"):\n'
        '        print("check failed")\n'
        '        sys.exit(1)\n'
        '    print(f"ok {name}")\n'
        'if not names:\n'
        '    print("check failed")\n'
        '    sys.exit(1)\n'
    ))
    write(folder, 'names.txt', 'alpha\nbeta\ngamma\nbad_delta\n')
    return ['shrink', 'names.txt', '--', PY, 'loop.py', '{}']


def noise_above_result(folder):
    """Review H1: `connection error, using cached prices` on every run, then `RESULT: FAILED` on a negative price; a
    row with no value exits 1 silently."""
    write(folder, 'chk.py', (
        'import sys\n'
        'print("connection error, using cached prices")\n'
        'for row in open(sys.argv[1], encoding="utf-8").read().splitlines():\n'
        '    name, eq, v = row.partition("=")\n'
        '    if not eq:\n'
        '        continue\n'
        '    if v == "":\n'
        '        sys.exit(1)\n'
        '    if float(v) < 0:\n'
        '        print("RESULT: FAILED")\n'
        '        sys.exit(1)\n'
    ))
    write(folder, 'data.txt', 'item=1\nitem=2\nprice=-5\nitem=3\n')
    return ['shrink', 'data.txt', '--', PY, 'chk.py', '{}']


def not_found_lookup(folder):
    """Review M3: a lookup prints `<name> -> N` per hit and `Error: Not Found` on a miss."""
    write(folder, 'look.py', (
        'import sys\n'
        'table = {"alpha": 1, "beta": 2, "gamma": 3}\n'
        'for name in open(sys.argv[1], encoding="utf-8").read().split():\n'
        '    if name not in table:\n'
        '        print("Error: Not Found")\n'
        '        sys.exit(1)\n'
        '    print(f"{name} -> {table[name]}")\n'
    ))
    write(folder, 'names.txt', 'alpha\nbeta\nzeta\ngamma\n')
    return ['shrink', 'names.txt', '--', PY, 'look.py', '{}']


class RunTest(unittest.TestCase):
    def run_project(self, build, *options):
        folder = tempfile.mkdtemp(prefix='whittle-ws-case-')
        self.addCleanup(shutil.rmtree, folder, True)
        argv = build(folder)
        split = argv.index('--')
        code, out = whittle(*argv[:split], '--runs', '2', '-j', '2', *options, *argv[split:], cwd=folder)
        return code, out, folder

    def assertWeakTarget(self, out, basis=SUMMARY_BASIS):
        target = next((line for line in out.splitlines() if line.startswith('target:')), '')
        self.assertIn(f'compared by {basis}', target, out)

    def assertRefused(self, code, out, lost, pin, basis=SUMMARY_BASIS, not_lost=()):
        """NOT verified on a weak basis: the lost lines shown, the `--match` pin holding on to `pin`, and no line of
        `not_lost` among the lost."""
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified', out)
        self.assertIn(f'compared the runs by {basis}', out)
        for line in lost:
            self.assertIn(f'\n  original: {line}\n', out)
        for line in not_lost:
            self.assertNotIn(f'\n  original: {line}\n', out)
        commands = [line.strip() for line in out.splitlines() if line.strip().startswith('whittle ') and ' --match ' in line]
        self.assertEqual(len(commands), 1, out)
        self.assertIn(f' --match {quoted(pin)} -- ', commands[0], out)

    def assertVerifiedWeak(self, code, out, basis=SUMMARY_BASIS):
        self.assertEqual(code, 0, out)
        self.assertIn(f'verified (by {basis}): fails as the target in 2/2 runs', out)
        self.assertNotIn('NOT verified', out)
        self.assertWeakTarget(out, basis)

    # ---- items 1-2: a generic last line, a driver's line: weak, and the guard applies ----

    def test_python_result_failed_on_another_path_is_not_verified(self):
        code, out, folder = self.run_project(py_result_failed)
        self.assertWeakTarget(out)
        self.assertRefused(code, out, ['row 4: price is zero'], r'row \d+: price is zero')

    @unittest.skipUnless(shutil.which('bash'), 'bash is required')
    def test_a_wrapper_that_swallows_its_child_says_its_line_is_weak(self):
        code, out, folder = self.run_project(wrapper_swallows_child)
        self.assertVerifiedWeak(code, out)

    @unittest.skipUnless(shutil.which('node'), 'node is required')
    def test_node_checks_failed_on_another_path_is_not_verified(self):
        code, out, folder = self.run_project(node_checks_failed)
        self.assertWeakTarget(out)
        self.assertRefused(code, out, ['order 3: quantity below minimum'], r'order \d+: quantity below minimum')

    @unittest.skipUnless(shutil.which('dotnet'), 'dotnet is required')
    def test_msbuild_exec_line_is_weak_and_its_lost_row_line_refuses(self):
        code, out, folder = self.run_project(msbuild_exec, '--timeout', '120')
        self.assertWeakTarget(out)
        self.assertRefused(code, out, ['row 3: price is zero'], r'row \d+: price is zero')

    def test_noise_above_result_failed_is_no_target(self):
        code, out, folder = self.run_project(noise_above_result)
        self.assertVerifiedWeak(code, out)
        self.assertIn('target: exit 1: RESULT: FAILED', out)
        self.assertIn(b'-5', read(os.path.join(folder, 'data.whittled.txt')), out)

    def test_not_found_names_its_cause(self):
        code, out, folder = self.run_project(not_found_lookup)
        self.assertEqual(code, 0, out)
        self.assertIn('\nverified: fails as the target in 2/2 runs', out)
        self.assertEqual(read(os.path.join(folder, 'names.whittled.txt')).strip(), b'zeta', out)

    # ---- item 4: progress about dropped items neither refuses nor is pinned; a lost diagnostic still refuses ----

    def test_a_python_loops_progress_lines_do_not_refuse_the_right_answer(self):
        code, out, folder = self.run_project(py_loop_progress)
        self.assertVerifiedWeak(code, out)
        self.assertTrue(read(os.path.join(folder, 'names.whittled.txt')).startswith(b'bad_'), out)

    @unittest.skipUnless(shutil.which('node'), 'node is required')
    def test_a_node_launchers_progress_lines_do_not_refuse_the_right_answer(self):
        code, out, folder = self.run_project(node_launcher_progress)
        self.assertVerifiedWeak(code, out)
        self.assertIn(b'broken', read(os.path.join(folder, 'manifest.whittled.txt')), out)

    def test_a_lost_row_line_still_refuses_and_is_the_pin_not_a_progress_line(self):
        code, out, folder = self.run_project(py_lost_row_line)
        self.assertWeakTarget(out)
        self.assertRefused(code, out, ['row 1: price must be positive'], r'row \d+: price must be positive',
                           not_lost=['loaded alpha'])

    @unittest.skipUnless(shutil.which('node'), 'node is required')
    def test_a_lost_checked_line_without_an_error_word_still_refuses(self):
        code, out, folder = self.run_project(node_lost_checked_line)
        self.assertWeakTarget(out)
        self.assertRefused(code, out, ['checked gadget: stock below zero'], 'checked gadget: stock below zero',
                           not_lost=['checked widget'])

    def test_an_empty_answer_still_refuses_and_pins_no_progress_line(self):
        code, out, folder = self.run_project(py_progress_empty)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified', out)
        self.assertIn('is empty', out)
        self.assertIn('\n  original: ok alpha\n', out)
        self.assertEqual(read(os.path.join(folder, 'names.unverified.txt')), b'')  # not verified: its own name
        self.assertFalse(os.path.exists(os.path.join(folder, 'names.whittled.txt')))
        # but the progress line is not the pin: holding on to it would keep a good item, not the cause
        self.assertIn('to hold on to what the real failure prints:', out)
        self.assertIn(' --match ' + quoted('what the real failure prints') + ' -- ', out)


if __name__ == '__main__':
    unittest.main()
