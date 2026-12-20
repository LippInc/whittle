"""Class FM (held-out breaks of the stack 5279326, set 3-D): frame and message from two different traces.

A run prints an earlier, complete stack trace that is NOT the failure that ends the run — an exception the program
caught and printed (Python's `logging.exception()`, `traceback.print_exc()`, java.util.logging SEVERE with the
throwable, `printStackTrace()`, node's `console.error(err)`, .NET's `Console.Error.WriteLine(e)`), or another
thread's — and then fails. Three rules:
- the target's frame comes from the same trace as its message: the trace that ends the run. The earlier one is no
  part of the target, and Java's `Exception in thread "main"` is the failure wherever a worker's trace was printed;
- the check of every line (fingerprint.Lines) keeps the first error of the trace that ends the run, not the first
  line of the output that looks like one (the handled trace's), so the smallest answer, which drops the row that
  triggered the handled trace, is not set aside for a bigger one that keeps it;
- a stack separator or a frame-only line (.NET's `--- End of stack trace from previous location ---`, `at x.y(File:1)`,
  `  File "x.py", line 3`) is never the target message.

The fixtures are real captures (Python 3.13, OpenJDK 21, node 24, .NET 9) of one program per runtime: it sums
`<currency> <amount>` rows; a row it cannot parse is printed with its stack and skipped (handled), an unknown
currency raises uncaught. The input holds the decoy `bad x` and the failure `XXX 7`.

Run from the repository root:   python -m unittest discover -s tests -p "test_fm.py"
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.cli import main  # noqa: E402
from whittlelib.errors import error_lines  # noqa: E402
from whittlelib.fingerprint import Lines, Source, first_error, signature, strict  # noqa: E402
from whittlelib.scope import InputScope  # noqa: E402

SCOPE = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-fmtest01'), names=['input.txt', 'input.whittled.txt'])
SOURCE = 'USD 10\nbad x\nXXX 7\n'  # the input as the programs read it: the decoy row, then the failing row

# --- Python: logging.exception() of the handled row (stderr), then the uncaught KeyError
PY_LOGGED = (
    'ERROR:root:row 2 is malformed, skipped\n'
    'Traceback (most recent call last):\n'
    '  File "C:\\repro\\prog.py", line 25, in load\n'
    '    amount = int(parts[1])\n'
    "ValueError: invalid literal for int() with base 10: 'x'\n"
    'reading input.txt\n'
    'Traceback (most recent call last):\n'
    '  File "C:\\repro\\prog.py", line 46, in <module>\n'
    "    print('total', total(items))\n"
    '  File "C:\\repro\\prog.py", line 14, in rate_of\n'
    '    return RATES[code]\n'
    "KeyError: 'XXX'\n"
)
# --- Python: traceback.print_exc() after a plain print, no logger header
PY_PRINT = PY_LOGGED.replace('ERROR:root:row 2 is malformed, skipped', 'row 2 is malformed, skipped')
UNCAUGHT = {'py': PY_LOGGED[PY_LOGGED.index('reading input.txt'):],  # the run without the decoy row
            'java': ('Exception in thread "main" java.lang.IllegalStateException: no rate for XXX\n'
                     '\tat Prog.rateOf(Prog.java:19)\n'
                     '\tat Prog.total(Prog.java:61)\n'
                     '\tat Prog.main(Prog.java:100)\n'),
            'node': ('C:\\repro\\prog.js\n'
                     '  if (!(code in RATES)) throw new RangeError(`no rate for ${code}`);\n'
                     '                        ^\n'
                     '\n'
                     'RangeError: no rate for XXX\n'
                     '    at rateOf (C:\\repro\\prog.js:9:31)\n'
                     '    at total (C:\\repro\\prog.js:42:16)\n'
                     '    at Object.<anonymous> (C:\\repro\\prog.js:46:31)\n'
                     '\n'
                     'Node.js v24.14.0\n'),
            'dotnet': ('Unhandled exception. System.InvalidOperationException: no rate for XXX\n'
                      '   at Program.RateOf(String code) in C:\\repro\\prog.cs:line 18\n'
                      '   at Program.Total(List`1 items) in C:\\repro\\prog.cs:line 73\n'
                      '   at Program.Main(String[] args) in C:\\repro\\prog.cs:line 82\n')}

# --- Java: java.util.logging SEVERE with the throwable, then the uncaught exception of the main thread
JUL = (
    'Dec 20, 2026 10:00:01 AM Prog main\n'
    'INFO: reading input.txt\n'
    'Dec 20, 2026 10:00:01 AM Prog report\n'
    'SEVERE: row 2 is malformed, skipped\n'
    'java.lang.NumberFormatException: For input string: "x"\n'
    '\tat java.base/java.lang.Integer.parseInt(Integer.java:778)\n'
    '\tat Prog.parseAmount(Prog.java:25)\n'
    '\tat Prog.load(Prog.java:48)\n'
    '\tat Prog.main(Prog.java:100)\n'
    '\n' + UNCAUGHT['java']
)
JAVA_PRINT = ('row 2 is malformed, skipped\n' + JUL[JUL.index('java.lang.NumberFormatException'):])

# --- Node: console.error(err) of the handled error, then the uncaught one
NODE_CONSOLE = (
    'reading input.txt\n'
    'TypeError: not a number: x\n'
    '    at parseAmount (C:\\repro\\prog.js:14:34)\n'
    '    at load (C:\\repro\\prog.js:21:9)\n'
    '    at Object.<anonymous> (C:\\repro\\prog.js:46:37)\n'
    '    at Module._compile (node:internal/modules/cjs/loader:1812:14)\n' + UNCAUGHT['node']
)
NODE_MESSAGE = NODE_CONSOLE.replace(
    'TypeError: not a number: x\n',
    'row 2 is malformed, skipped TypeError: not a number: x\n')  # console.error('row ...', err) on one line

# --- .NET: Console.Error.WriteLine(e) of the handled exception, then the uncaught one
DOTNET_ERR = (
    'row 2 is malformed, skipped\n'
    "System.FormatException: The input string 'x' was not in a correct format.\n"
    '   at System.Int32.Parse(String s)\n'
    '   at Program.ParseAmount(String text) in C:\\repro\\prog.cs:line 25\n'
    '   at Program.Load(String path) in C:\\repro\\prog.cs:line 56\n' + UNCAUGHT['dotnet']
)
# --- .NET with async methods: every stack is cut by .NET's separator, printed at the margin
DOTNET_ASYNC = (
    'row 2 is malformed, skipped\n'
    "System.FormatException: The input string 'x' was not in a correct format.\n"
    '   at System.Int32.Parse(String s)\n'
    '   at Program.<>c__DisplayClass1_0.<ParseAmount>b__0() in C:\\repro\\prog.cs:line 27\n'
    '   at System.Threading.Tasks.Task`1.InnerInvoke()\n'
    '--- End of stack trace from previous location ---\n'
    '   at System.Threading.Tasks.Task.ExecuteWithThreadLocal(Task& currentTaskSlot, Thread threadPoolThread)\n'
    '--- End of stack trace from previous location ---\n'
    '   at Program.ParseAmount(String text) in C:\\repro\\prog.cs:line 27\n'
    '   at Program.Load(String path) in C:\\repro\\prog.cs:line 42\n'
    'Unhandled exception. System.InvalidOperationException: no rate for XXX\n'
    ' ---> System.ArgumentException: unknown code XXX\n'
    '   --- End of inner exception stack trace ---\n'
    '   at Program.<>c__DisplayClass1_0.<RateOf>b__0() in C:\\repro\\prog.cs:line 17\n'
    '   at System.Threading.Tasks.Task`1.InnerInvoke()\n'
    '--- End of stack trace from previous location ---\n'
    '   at Program.RateOf(String code) in C:\\repro\\prog.cs:line 17\n'
    '   at Program.Total(List`1 items) in C:\\repro\\prog.cs:line 62\n'
    '   at Program.Main(String[] args) in C:\\repro\\prog.cs:line 82\n'
)
DOTNET_ASYNC_ANSWER = DOTNET_ASYNC[DOTNET_ASYNC.index('Unhandled exception.'):]

# --- Java threads: `W 3` makes a worker die with its own trace; the main thread's uncaught exception ends the run
WORKER = ('Exception in thread "worker-1" java.lang.NumberFormatException: worker could not parse W 3\n'
          '\tat Prog.lambda$worker$0(Prog.java:40)\n'
          '\tat java.base/java.lang.Thread.run(Thread.java:1583)\n')
WORKER_BEFORE = JUL.replace('\n' + UNCAUGHT['java'], '\n' + WORKER + UNCAUGHT['java'])
WORKER_AFTER = JUL.replace('\n' + UNCAUGHT['java'], '\n' + UNCAUGHT['java'] + WORKER)
SHUTDOWN_HOOK = JUL.replace('\n' + UNCAUGHT['java'],
                            '\n' + UNCAUGHT['java'] + 'shutdown: could not flush the audit log\n'
                            'java.io.IOException: disk full\n'
                            '\tat Prog.lambda$main$1(Prog.java:88)\n'
                            '\tat java.base/java.lang.Thread.run(Thread.java:1583)\n')

RUNS = {  # (with the decoy, without it): one handled-then-uncaught shape per runtime and wording
    'python logging.exception': PY_LOGGED,
    'python traceback.print_exc': PY_PRINT,
    'java util.logging SEVERE': JUL,
    'java printStackTrace': JAVA_PRINT,
    'node console.error(err)': NODE_CONSOLE,
    'node console.error(message, err)': NODE_MESSAGE,
    'dotnet Console.Error.WriteLine(e)': DOTNET_ERR,
}
HEADS = {'python logging.exception': "KeyError: 'XXX' in rate_of (prog.py:14)",
         'python traceback.print_exc': "KeyError: 'XXX' in rate_of (prog.py:14)",
         'java util.logging SEVERE': 'IllegalStateException: no rate for XXX in Prog.rateOf (Prog.java:19)',
         'java printStackTrace': 'IllegalStateException: no rate for XXX in Prog.rateOf (Prog.java:19)',
         'node console.error(err)': 'RangeError: no rate for XXX in rateOf (prog.js:9)',
         'node console.error(message, err)': 'RangeError: no rate for XXX in rateOf (prog.js:9)',
         'dotnet Console.Error.WriteLine(e)': 'InvalidOperationException: no rate for XXX in Program.RateOf'}
TAILS = {'python logging.exception': UNCAUGHT['py'], 'python traceback.print_exc': UNCAUGHT['py'],
         'java util.logging SEVERE': UNCAUGHT['java'], 'java printStackTrace': UNCAUGHT['java'],
         'node console.error(err)': UNCAUGHT['node'],
         'node console.error(message, err)': UNCAUGHT['node'],
         'dotnet Console.Error.WriteLine(e)': UNCAUGHT['dotnet']}


class FrameFromTheEndingTraceTest(unittest.TestCase):
    """Rule 1: the message and the frame are the trace that ends the run's; the handled one before it is nothing."""

    def test_handled_then_uncaught_reads_the_uncaught_one_with_its_own_frame(self):
        # Already so on the base 38a7d4d for these (Lane A round 4's frames_under): pinned here, with the place
        for name, text in RUNS.items():
            with self.subTest(shape=name):
                self.assertTrue(signature(text, SCOPE).startswith(HEADS[name]), signature(text, SCOPE))
                self.assertEqual(signature(text, SCOPE), signature(TAILS[name], SCOPE))
                self.assertEqual(signature(text), signature(TAILS[name]))  # with no scope to tell files apart
        for handled, frame in (("ValueError: invalid literal", 'load'), ('NumberFormatException', 'parseAmount'),
                               ('TypeError: not a number', 'parseAmount'), ('FormatException', 'ParseAmount')):
            self.assertNotIn(handled, signature(PY_LOGGED + JUL + NODE_CONSOLE + DOTNET_ERR, SCOPE))
        self.assertNotIn('load', signature(PY_LOGGED, SCOPE))
        self.assertNotIn('parseAmount', signature(JUL, SCOPE))

    def test_two_different_uncaught_failures_still_read_as_two(self):
        # the frame is what tells two failures with one message apart: read from the handled trace, they were one
        def py_at(statement, fn, line):
            return (PY_LOGGED[:PY_LOGGED.index('Traceback', 1)] + 'Traceback (most recent call last):\n'
                    '  File "C:\\repro\\prog.py", line 14, in rate_of\n    return RATES[code]\n'
                    f'  File "C:\\repro\\prog.py", line {line}, in {fn}\n    go(code)\n' + statement + '\n')
        a, b = py_at("KeyError: 'XXX'", 'total', 40), py_at("KeyError: 'XXX'", 'audit', 51)
        self.assertEqual(signature(a, SCOPE), "KeyError: 'XXX' in total (prog.py:40)")
        self.assertEqual(signature(b, SCOPE), "KeyError: 'XXX' in audit (prog.py:51)")
        # the handled exception of one run and another uncaught one of the next: never one failure
        self.assertNotEqual(signature(PY_LOGGED, SCOPE), signature(py_at('TypeError: rows are not iterable', 'total', 40), SCOPE))
        self.assertEqual(signature(JUL, SCOPE), signature(
            JUL.replace('SEVERE: row 2 is malformed, skipped', 'SEVERE: row 1 is malformed, skipped'), SCOPE))
        self.assertNotEqual(signature(JUL, SCOPE), signature(
            JUL.replace('no rate for XXX', 'negative amount -7'), SCOPE))
        self.assertNotEqual(signature(JUL, SCOPE), signature(
            JUL.replace('Prog.rateOf(Prog.java:19)', 'Prog.audit(Prog.java:70)'), SCOPE))
        self.assertNotEqual(signature(NODE_CONSOLE, SCOPE), signature(
            NODE_CONSOLE.replace('RangeError: no rate for XXX', 'TypeError: rates are frozen').replace('RangeError', 'TypeError'), SCOPE))
        self.assertNotEqual(signature(DOTNET_ERR, SCOPE), signature(
            DOTNET_ERR.replace('InvalidOperationException: no rate for XXX', 'NullReferenceException: rates is null'), SCOPE))

    def test_javas_main_thread_crash_is_the_failure_wherever_a_workers_trace_is_printed(self):
        # `Exception in thread "main"` ended the run; the worker's thread died while the JVM was closing (a race, so
        # either order). Read as the last statement in the output, the worker's NumberFormatException was the target
        # and the main thread's failure was not in it: the `W 3` row had to stay, and two different crashes of the
        # main thread (no rate for XXX, no rate for YYY) read as one.
        self.assertEqual(signature(WORKER_BEFORE, SCOPE), signature(JUL, SCOPE))
        self.assertTrue(signature(WORKER_AFTER, SCOPE).startswith('IllegalStateException: no rate for XXX in '
                                                                  'Prog.rateOf (Prog.java:19)'), signature(WORKER_AFTER, SCOPE))
        self.assertEqual(signature(WORKER_AFTER, SCOPE), signature(JUL, SCOPE))
        self.assertEqual(signature(WORKER_AFTER), signature(JUL))
        self.assertNotEqual(signature(WORKER_AFTER, SCOPE),
                            signature(WORKER_AFTER.replace('no rate for XXX', 'no rate for YYY'), SCOPE))
        self.assertNotEqual(signature(WORKER_AFTER, SCOPE), signature(
            WORKER_AFTER.replace('Prog.rateOf(Prog.java:19)', 'Prog.audit(Prog.java:70)'), SCOPE))
        self.assertEqual(signature(WORKER_AFTER.replace('W 3', 'W 4'), SCOPE), signature(WORKER_AFTER, SCOPE))
        self.assertNotEqual(strict(WORKER_AFTER, SOURCE, SCOPE), strict(
            WORKER_AFTER.replace('no rate for XXX', 'no rate for YYY'), SOURCE, SCOPE))

    def test_a_shutdown_hooks_own_error_after_main_thread_crash_is_not_the_failure(self):
        self.assertEqual(signature(SHUTDOWN_HOOK, SCOPE), signature(JUL, SCOPE))
        self.assertNotIn('IOException', signature(SHUTDOWN_HOOK, SCOPE))

    def test_a_threads_error_under_the_programs_own_is_still_a_cause(self):
        # the rule that was (test_core): `RuntimeError: worker pool finished with 1 failed` over the worker's
        # KeyError; a 0-byte answer whose thread raised EOFError was verified before it
        thread = ('Exception in thread Thread-2 (ingest_worker):\nTraceback (most recent call last):\n'
                  '  File "C:\\repro\\pool.py", line 15, in ingest_worker\n    row["account_id"]\n'
                  "KeyError: 'account_id'\n"
                  'Traceback (most recent call last):\n  File "C:\\repro\\pool.py", line 28, in main\n'
                  '    raise RuntimeError("worker pool finished with 1 failed worker thread")\n'
                  'RuntimeError: worker pool finished with 1 failed worker thread\n')
        self.assertIn("(from KeyError: 'account_id')", signature(thread, SCOPE))
        other = thread.replace("KeyError: 'account_id'", 'EOFError: event stream is empty')
        self.assertNotEqual(signature(thread, SCOPE), signature(other, SCOPE))
        self.assertNotEqual(Lines([thread], Source(''), SCOPE).new([other]), '')  # nor by every line
        # the thread's error is the first error of that run: an answer without it loses it
        net = Lines([thread], Source(''), SCOPE)
        lost = net.new([thread[thread.rindex('Traceback'):]])  # the main thread's traceback alone
        self.assertIn("does not print the original's first error:\n  original: KeyError: 'account_id'", lost)


class FirstErrorOfTheEndingTraceTest(unittest.TestCase):
    """Rule 2: the first error an answer must keep is the failure that ended the run's."""

    def test_an_answer_that_drops_the_handled_row_is_accepted(self):
        # on the base: "does not print the original's first error: original: <the handled exception's line>", so
        # the right smallest answer was set aside and a bigger one that kept the decoy verified
        for name, text in RUNS.items():
            with self.subTest(shape=name):
                verdict = Lines([text], Source(SOURCE), SCOPE).new([TAILS[name]])
                self.assertEqual(verdict, '', f'{name}: {verdict}')

    def test_the_first_error_is_read_from_the_uncaught_failure_on(self):
        net = Lines([PY_LOGGED], Source(SOURCE), SCOPE)
        lines, _ = net.lines(PY_LOGGED, True)
        self.assertEqual([plain for plain, _ in lines][:2],
                         ['ERROR:root:row 2 is malformed, skipped', 'Traceback (most recent call last):'])
        self.assertIsNone(net.first)  # not read before it is needed
        self.assertEqual(net.new([]), '')
        self.assertEqual(net.first, ['KeyError:<in>'])  # not the handled `ERROR:root:row 2 ...` line
        # read from the output's first line that looks like an error (as the base did), it is the handled trace's
        self.assertEqual(first_error(lines)[0], 'ERROR:root:rowNimalformed,skipped')
        # in every runtime: the uncaught failure's own line first (and the lines under it, to four), never the
        # handled trace's (`ERROR:root:row 2 ...`, `SEVERE: row 2 ...`, `TypeError: not a number: x`, `System.FormatException`)
        firsts = {'python': ['KeyError:<in>'],
                  'java': ['Exceptioninthread"main"java.lang.IllegalStateException:noratefor<in>'] + [
                      f'atProg.{fn}(Prog.java:N)' for fn in ('rateOf', 'total', 'main')],
                  'node': ['RangeError:noratefor<in>', 'atrateOf(<path>:N:N)', 'attotal(<path>:N:N)',
                           'atObject.<anonymou>(<path>:N:N)'],
                  'dotnet': ['Unhandledexception.System.InvalidOperationException:noratefor<in>',
                             'atProgram.RateOf(Stringcode)in<path>:lineN', 'atProgram.Total(List`Nitem)in<path>:lineN',
                             'atProgram.Main(String[]arg)in<path>:lineN']}
        for name, text in RUNS.items():
            with self.subTest(shape=name):
                net = Lines([text], Source(SOURCE), SCOPE)
                net.new([])
                self.assertEqual(net.first, firsts[name.split()[0]])

    def test_another_failure_and_a_missing_one_are_still_not_accepted(self):
        # another way to fail under the same handled trace: a line the original never printed, not accepted
        others = {'py': "TypeError: rows are not iterable", 'java': 'UnsupportedOperationException: rates are read-only',
                  'node': 'TypeError: rates are frozen', 'dotnet': 'NullReferenceException: rates were never loaded'}
        for name, text in RUNS.items():
            with self.subTest(shape=name):
                net = Lines([text], Source(SOURCE), SCOPE)
                good = TAILS[name]
                self.assertEqual(net.new([good, good]), '')
                self.assertEqual(net.new([text]), '')  # with the decoy kept: nothing new (the search wants it small)
                key = {'python': 'py', 'java': 'java', 'node': 'node', 'dotnet': 'dotnet'}[name.split()[0]]
                said = {'py': "KeyError: 'XXX'", 'java': 'IllegalStateException: no rate for XXX',
                        'node': 'RangeError: no rate for XXX', 'dotnet': 'InvalidOperationException: no rate for XXX'}[key]
                self.assertIn(said, good)
                self.assertNotEqual(net.new([good.replace(said, others[key])]), '')
                self.assertNotEqual(signature(text, SCOPE), signature(text.replace(said, others[key]), SCOPE))
                # the uncaught failure gone (the program exits 1 without it, the handled trace printed only)
                verdict = net.new([text[:text.index(TAILS[name])]])
                self.assertIn("does not print the original's first error", verdict)

    def test_two_different_failures_do_not_read_as_one_by_either_check(self):
        # the H-5 shape, kept strict: a logged exception in one run, another uncaught one in the next
        a = PY_LOGGED.replace("KeyError: 'XXX'", "TypeError: rows are not iterable")
        b = PY_LOGGED.replace("ValueError: invalid literal for int() with base 10: 'x'", "ValueError: row is blank")
        self.assertNotEqual(signature(a, SCOPE), signature(b, SCOPE))
        self.assertNotEqual(Lines([a], Source(SOURCE), SCOPE).new([b]), '')
        self.assertNotEqual(Lines([b], Source(SOURCE), SCOPE).new([a]), '')
        jul_a = JUL.replace('no rate for XXX', 'negative amount -7')
        jul_b = JUL.replace('For input string: "x"', 'For input string: ""')
        self.assertNotEqual(signature(jul_a, SCOPE), signature(jul_b, SCOPE))
        self.assertNotEqual(Lines([jul_a], Source(SOURCE), SCOPE).new([jul_b]), '')

    def test_what_was_the_first_error_before_stays_so_where_no_trace_is_read(self):
        # an audit tool's error lines, valgrind's first error, a compiler's first error: the first line that looks
        # like one (test_core pins these too)
        audit = "banner\nerror: record 17: negative amount: -5\nerror: record 33: unknown unit 'xx'\nend\n"
        self.assertIn("first error:\n  original: error: record 17: negative amount: -5",
                      Lines([audit], Source(''), SCOPE).new(["banner\nerror: record 1: unknown unit 'xx'\nend\n"]))
        grind = ('==58== Invalid read of size 4\n==58==    at 0x1: get_cell (prog.c:24)\n==58==    by 0x2: main '
                 '(prog.c:52)\n==58==\n==58== Invalid read of size 4\n==58==    at 0x3: sum_row (prog.c:28)\n')
        self.assertIn('get_cell', Lines([grind], Source(''), SCOPE).new(
            ['==61== Invalid read of size 4\n==61==    at 0x5: sum_row (prog.c:28)\n==61==    by 0x2: main '
             '(prog.c:52)\n']))
        gcc = 'main.c:3:5: error: expected \';\' before \'}\'\nmain.c:9:1: error: expected declaration\n'
        self.assertIn("first error", Lines([gcc], Source(''), SCOPE).new(['main.c:9:1: error: expected declaration\n']))


class SeparatorAndFrameLinesTest(unittest.TestCase):
    """Rule 3: a stack separator or a frame-only line is never the target message."""

    def test_dotnets_separator_is_part_of_the_stack_not_the_message(self):
        # on the base: `--- End of stack trace from previous location --- in Program.ParseAmount` was the target of
        # every crash after an await (the statement of the frames under the separator), and the decoy-free answer
        # read `--- End of stack trace from previous location --- in Program.RateOf`: two failures, one fingerprint
        sig = signature(DOTNET_ASYNC, SCOPE)
        self.assertTrue(sig.startswith('InvalidOperationException: no rate for XXX'), sig)
        self.assertNotIn('End of stack trace', sig)
        self.assertNotIn('End of inner exception', sig)
        self.assertIn('Program.<>c__DisplayClass1_0.<RateOf>b__0 (prog.cs:17)', sig)
        self.assertNotIn('ParseAmount', sig)  # the handled exception's frame
        self.assertNotIn('inner exception stack trace', strict(DOTNET_ASYNC, SOURCE, SCOPE))
        self.assertEqual(Lines([DOTNET_ASYNC], Source(SOURCE), SCOPE).new([DOTNET_ASYNC_ANSWER]), '')
        self.assertEqual(signature(DOTNET_ASYNC, SCOPE), signature(DOTNET_ASYNC_ANSWER, SCOPE))
        self.assertNotEqual(signature(DOTNET_ASYNC, SCOPE),
                            signature(DOTNET_ASYNC.replace('no rate for XXX', 'no rate for YYY'), SCOPE))
        # the same without the async cut: plain frames
        self.assertTrue(signature(DOTNET_ERR, SCOPE).startswith('InvalidOperationException: no rate for XXX'))

    def test_a_separator_is_never_a_statement(self):
        above = ('--- End of stack trace from previous location ---\n'
                 '   at Program.Main(String[] args) in C:\\repro\\prog.cs:line 82\n')
        self.assertNotIn('End of stack trace', signature(above, SCOPE))
        self.assertNotIn('End of stack trace', signature(above))
        between = ('System.Exception: boom\n'
                   '   at Program.A() in C:\\repro\\prog.cs:line 3\n'
                   '   --- End of inner exception stack trace ---\n')
        self.assertTrue(signature(between, SCOPE).startswith('Exception: boom'), signature(between, SCOPE))
        self.assertNotIn('End of', signature(between, SCOPE))

    def test_a_frame_or_a_separator_is_never_the_error_line_nor_the_last_one(self):
        # on the base: the copied source line under a frame (`raise ValueError("boom")`) was the error line; a frame
        # with an error word in a name (`at ErrorHandler.run(App.java:12)`) too, a frame alone was the last line
        for lines, kind in ((
                ['ok', '  File "C:\\repro\\errors.py", line 3, in validate', '    raise ValueError("boom")'], 'last'),
                (['ok', '   at ErrorHandler.run(App.java:12)', '   at App.main(App.java:9)'], 'last'),
                (['ok', '   at Program.Load(String path) in C:\\p\\prog.cs:line 12',
                  '--- End of stack trace from previous location ---'], 'last'),
                (['   at x.y(File:1)', '  File "x.py", line 3'], 'code')):
            with self.subTest(lines=lines):
                self.assertEqual(error_lines(lines), (['ok'], kind) if kind == 'last' else (['(only a stack trace)'], 'code'))
        self.assertEqual(error_lines(['row 1 ok', '  File "x.py", line 3, in f', 'FATAL: no rate for XXX']),
                         (['FATAL: no rate for XXX'], 'line'))
        self.assertEqual(error_lines(['', '   ']), (['(no output)'], 'code'))
        # a line that only looks like the Elixir frame form is a message still (a Go test's own line)
        self.assertEqual(error_lines(['cart_test.go:12: Total = 150, want 100']),
                         (['cart_test.go:12: Total = 150, want 100'], 'last'))
        self.assertEqual(error_lines(['denied: requested access to the resource is denied']),
                         (['denied: requested access to the resource is denied'], 'last'))  # so it was on the base
        # through signature(): a separator as the last line was the target (weak: exit code and last line only)
        self.assertEqual(signature('done\n--- End of stack trace from previous location ---\n', SCOPE), 'done')
        self.assertEqual(signature('rows loaded\n--- End of inner exception stack trace ---\n', SCOPE), 'rows loaded')


# --- round 2 (native builder): the failure that ends the run printed no stack of its own. Real captures (node 24,
# OpenJDK 21, rustc 1.94) of the programs below, paths cut to C:\repro.
NODE_THROWN = (  # console.error(err) of the handled row, then `throw `no rate for ${code}`` (a string, no Error)
    'TypeError: not a number: x\n'
    '    at parseAmount (C:\\repro\\str.js:8:34)\n'
    '    at Object.<anonymous> (C:\\repro\\str.js:15:31)\n'
    '    at Module._compile (node:internal/modules/cjs/loader:1812:14)\n'
    '    at node:internal/main/run_main_module:33:47\n'
    '\n'
    'C:\\repro\\str.js:4\n'
    '  if (!(code in RATES)) throw `no rate for ${code}`;\n'
    '                        ^\n'
    'no rate for XXX\n'
    '(Use `node --trace-uncaught ...` to show where the exception was thrown)\n'
    '\n'
    'Node.js v24.14.0\n')
NODE_THROWN_ALONE = NODE_THROWN[NODE_THROWN.index('C:\\repro\\str.js:4'):]
NODE_OBJECT = (NODE_THROWN.replace('throw `no rate for ${code}`;', 'throw { code: "E_RATE", currency: code };')
               .replace('no rate for XXX\n(Use `node --trace-uncaught ...` to show where the exception was thrown)\n',
                        "{ code: 'E_RATE', currency: 'XXX' }\n"))
NODE_OBJECT_ALONE = NODE_OBJECT[NODE_OBJECT.index('C:\\repro\\str.js:4'):]
JAVA_STACKLESS = (  # JUL SEVERE with the handled throwable, then main's exception that fills in no stack
    'Dec 20, 2026 6:14:54 PM Prog main\n'
    'SEVERE: row is malformed, skipped\n'
    'java.lang.NumberFormatException: For input string: "x"\n'
    '\tat java.base/java.lang.NumberFormatException.forInputString(NumberFormatException.java:67)\n'
    '\tat java.base/java.lang.Integer.parseInt(Integer.java:662)\n'
    '\tat java.base/java.lang.Integer.parseInt(Integer.java:778)\n'
    '\tat Prog.main(Prog.java:30)\n'
    '\n'
    'Exception in thread "main" Prog$RateMissing: no rate for XXX\n')
JAVA_STACKLESS_ALONE = 'Exception in thread "main" Prog$RateMissing: no rate for XXX\n'
JAVA_STACKLESS_PRINT = JAVA_STACKLESS.replace('Dec 20, 2026 6:14:54 PM Prog main\nSEVERE: ', '')  # printStackTrace()
RUST_THREADS = (  # a worker thread panics on the bad row (main joins it and goes on), then main panics
    "\nthread 'worker-1' (4644) panicked at main.rs:12:40:\n"
    'worker could not parse: ParseIntError { kind: InvalidDigit }\n'
    'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
    "\nthread 'main' (25476) panicked at main.rs:19:61:\n"
    'no rate for XXX\n')
RUST_MAIN_ALONE = ("\nthread 'main' (16392) panicked at main.rs:19:61:\nno rate for XXX\n"
                   'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n')
ENDS = {  # (with the decoy, the run without it): the shapes whose ending failure has no stack of its own
    'node throw of a string': (NODE_THROWN, NODE_THROWN_ALONE),
    'node throw of an object': (NODE_OBJECT, NODE_OBJECT_ALONE),
    'java stackless main after JUL SEVERE': (JAVA_STACKLESS, JAVA_STACKLESS_ALONE),
    'java stackless main after printStackTrace': (JAVA_STACKLESS_PRINT, JAVA_STACKLESS_ALONE),
    'rust worker panic, then main': (RUST_THREADS, RUST_MAIN_ALONE),
}


class EndingFailureWithNoStackOfItsOwnTest(unittest.TestCase):
    """Rule 1 where the failure that ends the run printed no stack of its own (a value thrown that is no Error, a
    Java exception that fills in no stack, a Rust panic, whose place is on its own line): on the base the earlier,
    handled trace (or the other thread's panic) was the target, message and frame, or its message was."""

    def test_the_ending_failure_is_the_target_not_the_handled_trace(self):
        # on the base: `TypeError: not a number: x in parseAmount (str.js:8)` for node (the decoy-free run read
        # `(Use <str> to show where the exception was thrown)`), `NumberFormatException: For input string: "x" in
        # ...forInputString (...)` for Java, `ParseIntError in main.rs:19` for Rust (the worker's message, main's place)
        heads = {'node throw of a string': 'no rate for XXX in str.js:4',
                 'node throw of an object': "{ code: 'E_RATE', currency: 'XXX' } in str.js:4",
                 'java stackless main after JUL SEVERE': 'Exception in thread "main" Prog$RateMissing: no rate for XXX',
                 'java stackless main after printStackTrace': 'Exception in thread "main" Prog$RateMissing: no rate for XXX',
                 'rust worker panic, then main': "thread 'main' (N) panicked at main.rs:N:N: no rate for XXX at main.rs:19"}
        for name, (text, alone) in ENDS.items():
            with self.subTest(shape=name):
                self.assertEqual(signature(text, SCOPE), heads[name])
                self.assertEqual(signature(text, SCOPE), signature(alone, SCOPE))
                self.assertEqual(signature(text), signature(alone))
                for handled in ('not a number', 'parseAmount', 'NumberFormatException', 'parseInt', 'Prog.main',
                                'ParseIntError', 'worker'):
                    self.assertNotIn(handled, signature(text, SCOPE))

    def test_an_answer_that_drops_the_decoy_is_accepted_by_every_line(self):
        # on the base: "does not print the original's first error: original: <the handled trace's line>"
        for name, (text, alone) in ENDS.items():
            with self.subTest(shape=name):
                self.assertEqual(Lines([text], Source(SOURCE), SCOPE).new([alone]), '')
                self.assertEqual(Lines([text], Source(SOURCE), SCOPE).new([text]), '')

    def test_another_ending_failure_still_reads_as_another(self):
        cut = {'node': 'C:\\repro\\str.js:4', 'java': 'Exception in thread "main"', 'rust': "\nthread 'main'"}
        others = {'node throw of a string': ('no rate for XXX', 'negative amount -7'),
                  'node throw of an object': ("{ code: 'E_RATE', currency: 'XXX' }", '{ status: 404 }'),
                  'java stackless main after JUL SEVERE': ('Prog$RateMissing: no rate', 'Prog$Negative: negative'),
                  'java stackless main after printStackTrace': ('no rate for XXX', 'negative amount -7'),
                  'rust worker panic, then main': ('no rate for XXX', 'negative amount -7')}
        for name, (text, alone) in ENDS.items():
            old, new = others[name]
            with self.subTest(shape=name):
                self.assertNotEqual(signature(text, SCOPE), signature(text.replace(old, new), SCOPE))
                self.assertNotEqual(Lines([text], Source(SOURCE), SCOPE).new([alone.replace(old, new)]), '')
                # the ending failure gone, the handled trace alone left: not the failure
                gone = text[:text.index(cut[name.split()[0]])]
                self.assertNotEqual(strict(gone, SOURCE, SCOPE), strict(text, SOURCE, SCOPE))
                if name != 'node throw of an object':  # a value printed as an object holds no line that looks like an error
                    self.assertNotEqual(Lines([text], Source(SOURCE), SCOPE).new([gone]), '')
        # the place is the thrown line's: thrown from another line, another failure
        self.assertNotEqual(signature(NODE_THROWN, SCOPE), signature(NODE_THROWN.replace('str.js:4\n', 'str.js:40\n'), SCOPE))
        # Rust: another worker's panic over the same main panic is no line the original printed
        self.assertNotEqual(Lines([RUST_THREADS], Source(SOURCE), SCOPE).new(
            [RUST_THREADS.replace('kind: InvalidDigit', 'kind: Empty')]), '')

    def test_a_panic_of_main_ends_the_run_wherever_another_thread_panicked(self):
        after = RUST_MAIN_ALONE + RUST_THREADS[:RUST_THREADS.index("\nthread 'main'")]  # the worker's printed after
        self.assertEqual(signature(after, SCOPE), signature(RUST_MAIN_ALONE, SCOPE))
        # main's second panic (while it unwound) is not the failure either; one thread alone reads as before
        twice = RUST_MAIN_ALONE + "thread 'main' panicked at library/core/src/panicking.rs:221:5:\npanic in a destructor during cleanup\n"
        self.assertEqual(signature(twice, SCOPE), signature(RUST_MAIN_ALONE, SCOPE))
        no_main = RUST_THREADS.replace("thread 'main' (25476)", "thread 'tests::total' (25476)")
        self.assertIn('no rate for XXX', signature(no_main, SCOPE))  # no main thread: the last panic


# --- the failure that ended the run, two more shapes: real captures, node 24 and rustc 1.94 on Windows (node
# writes its uncaught block with CRLF there), paths cut to C:\repro, a forced backtrace cut to three frames
ESM_THROWN = (  # an ES module (.mjs): console.error(err) of the handled row, then `throw `no rate for ${code}``
    'TypeError: not a number: x\n'
    '    at parseAmount (file:///C:/repro/esm.mjs:8:34)\n'
    '    at file:///C:/repro/esm.mjs:15:31\n'
    '    at ModuleJob.run (node:internal/modules/esm/module_job:430:25)\n'
    '    at async onImport.tracePromise.__proto__ (node:internal/modules/esm/loader:661:26)\n'
    '    at async asyncRunEntryPointWithESMLoader (node:internal/modules/run_main:101:5)\n'
    '\r\nnode:internal/modules/run_main:107\r\n    triggerUncaughtException(\r\n    ^\r\n'
    'no rate for XXX\r\n(Use `node --trace-uncaught ...` to show where the exception was thrown)\r\n\r\n'
    'Node.js v24.14.0\r\n')
ESM_THROWN_ALONE = ESM_THROWN[ESM_THROWN.index('\r\nnode:internal'):]
ESM_OBJECT = ESM_THROWN.replace('no rate for XXX\r\n(Use `node --trace-uncaught ...` to show where the exception was '
                                'thrown)\r\n', "{ code: 'E_RATE', currency: 'XXX' }\r\n")
ESM_OBJECT_ALONE = ESM_OBJECT[ESM_OBJECT.index('\r\nnode:internal'):]
FORCED = ('stack backtrace:\n'
          '   0:     0x7ff77ff406d2 - std::backtrace_rs::backtrace::win64::trace\n'
          '                               at /rustc/4a4ef493e3a1488c6e321570238084b38948f6db/library\\std\\src\\..\\..\\'
          'backtrace\\src\\backtrace\\win64.rs:85\n'
          '  14:     0x7ff77ff325d5 - cu::main::h0976bd290e3b1278\n'
          '  53:     0x7ffaadd79c6c - RtlUserThreadStart\n')
RUST_CAUGHT = (  # main catches the bad row's panic (catch_unwind; the hook prints it), then panics uncaught
    "\nthread 'main' (16600) panicked at cu.rs:16:65:\n"
    'row is malformed: ParseIntError { kind: InvalidDigit }\n'
    'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
    'row skipped\n'
    "\nthread 'main' (16600) panicked at cu.rs:23:81:\nno rate for XXX\n")
RUST_CAUGHT_ALONE = ("\nthread 'main' (31532) panicked at cu.rs:23:81:\nno rate for XXX\n"
                     'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n')
DESTRUCTOR = "\nthread 'main' (40716) panicked at cu.rs:5:46:\nflush failed while unwinding\n" + FORCED  # while unwinding
RUST_CAUGHT_DOUBLE = RUST_CAUGHT.replace('(16600)', '(40716)') + DESTRUCTOR
RUST_DOUBLE_ALONE = RUST_CAUGHT_ALONE + DESTRUCTOR


class FixRound2Test(unittest.TestCase):
    """Two more shapes of the failure that ended the run: node under ES modules names its own line, not the program's, above a value
    thrown; a panic main caught is printed by the hook all the same: main's last panic ends the run."""

    def test_a_value_thrown_under_es_modules_ends_the_run(self):
        # on f1ef598: `TypeError: not a number: x in parseAmount (esm.mjs:8)` (the handled error), and the decoy-free
        # run read `(Use <str> to show where the exception was thrown)` / `triggerUncaughtException(`
        for text, alone, head in ((ESM_THROWN, ESM_THROWN_ALONE, 'no rate for XXX'),
                                  (ESM_OBJECT, ESM_OBJECT_ALONE, "{ code: 'E_RATE', currency: 'XXX' }")):
            with self.subTest(head=head):
                self.assertEqual(signature(text, SCOPE), head)  # node's own line is no place
                self.assertEqual(signature(alone, SCOPE), head)
                self.assertEqual(signature(text), signature(alone))
                self.assertEqual(Lines([text], Source(SOURCE), SCOPE).new([alone]), '')
        self.assertNotEqual(signature(ESM_THROWN, SCOPE),
                            signature(ESM_THROWN.replace('no rate for XXX', 'negative amount -7'), SCOPE))
        self.assertNotEqual(Lines([ESM_THROWN], Source(SOURCE), SCOPE).new(
            [ESM_THROWN_ALONE.replace('no rate for XXX', 'negative amount -7')]), '')
        self.assertNotEqual(strict(ESM_THROWN[:ESM_THROWN.index('\r\nnode:')], SOURCE, SCOPE), strict(ESM_THROWN, SOURCE, SCOPE))

    def test_a_panic_main_caught_is_not_the_failure(self):
        # on f1ef598: `ParseIntError in cu.rs:16` (main's first panic, the one it caught: message and place)
        head = "thread 'main' (N) panicked at cu.rs:N:N: no rate for XXX at cu.rs:23"
        for text, alone in ((RUST_CAUGHT, RUST_CAUGHT_ALONE), (RUST_CAUGHT_DOUBLE, RUST_DOUBLE_ALONE)):
            with self.subTest(destructor=text is RUST_CAUGHT_DOUBLE):
                self.assertEqual(signature(text, SCOPE), head)
                self.assertEqual(signature(alone, SCOPE), head)
                self.assertEqual(signature(text), signature(alone))
                self.assertEqual(Lines([text], Source(SOURCE), SCOPE).new([alone]), '')
                self.assertNotEqual(signature(text, SCOPE), signature(text.replace('no rate for XXX', 'negative amount -7'), SCOPE))
        # a destructor's panic while main unwound (the runtime forced its backtrace) is not the failure; one panic
        # alone, or a forced backtrace under the panic of a run that set RUST_BACKTRACE, reads as before
        self.assertNotIn('flush failed', signature(RUST_DOUBLE_ALONE, SCOPE))
        self.assertEqual(signature(RUST_CAUGHT_ALONE, SCOPE), head)
        traced = RUST_CAUGHT.replace('note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n', FORCED)
        self.assertEqual(signature(traced + FORCED, SCOPE), head)  # RUST_BACKTRACE=1: every panic prints one


# --- the programs the end-to-end runs use (the fixtures above are their real captures)
PY_PROG = '''import sys, logging
logging.basicConfig(level=logging.INFO, format='%(levelname)s:%(name)s:%(message)s')
RATES = {'USD': 1.0, 'GBP': 1.27, 'EUR': 1.09}


def rate_of(code):
    return RATES[code]


def load(path):
    items = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            parts = line.split()
            if not parts:
                continue
            try:
                amount = int(parts[1])
            except (ValueError, IndexError):
                logging.exception('row %d is malformed, skipped', n)
                continue
            items.append((parts[0], amount))
    return items


def total(items):
    return sum(amount * rate_of(code) for code, amount in items)


if __name__ == '__main__':
    print('reading', sys.argv[1])
    print('total', total(load(sys.argv[1])))
'''
JAVA_PROG = '''import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.logging.Level;
import java.util.logging.Logger;

public class Prog {
    static final Logger LOG = Logger.getLogger("prog");
    static final Map<String, Double> RATES = Map.of("USD", 1.0, "GBP", 1.27, "EUR", 1.09);

    static double rateOf(String code) {
        Double rate = RATES.get(code);
        if (rate == null) {
            throw new IllegalStateException("no rate for " + code);
        }
        return rate;
    }

    static List<String[]> load(String path) throws Exception {
        List<String[]> items = new ArrayList<>();
        for (String line : Files.readAllLines(Paths.get(path))) {
            String[] parts = line.trim().split("\\\\s+");
            if (parts.length < 2 || parts[0].isEmpty()) {
                continue;
            }
            try {
                Integer.parseInt(parts[1]);
            } catch (NumberFormatException e) {
                LOG.log(Level.SEVERE, "row is malformed, skipped", e);
                continue;
            }
            items.add(parts);
        }
        return items;
    }

    static double total(List<String[]> items) {
        double sum = 0;
        for (String[] item : items) {
            sum += Integer.parseInt(item[1]) * rateOf(item[0]);
        }
        return sum;
    }

    public static void main(String[] args) throws Exception {
        LOG.info("reading " + args[0]);
        System.out.println("total " + total(load(args[0])));
    }
}
'''
NODE_PROG = '''const fs = require('fs');
const RATES = { USD: 1.0, GBP: 1.27, EUR: 1.09 };

function rateOf(code) {
  if (!(code in RATES)) throw new RangeError(`no rate for ${code}`);
  return RATES[code];
}

function parseAmount(text) {
  if (!/^\\d+$/.test(text)) throw new TypeError(`not a number: ${text}`);
  return Number(text);
}

function load(path) {
  const items = [];
  for (const line of fs.readFileSync(path, 'utf8').split('\\n')) {
    const parts = line.trim().split(/\\s+/);
    if (parts.length < 2 || !parts[0]) continue;
    try {
      items.push([parts[0], parseAmount(parts[1])]);
    } catch (error) {
      console.error(error);
    }
  }
  return items;
}

const items = load(process.argv[2]);
process.stdout.write(`total ${items.reduce((sum, [code, amount]) => sum + amount * rateOf(code), 0)}\\n`);
'''
DOTNET_PROG = '''using System;
using System.Collections.Generic;
using System.IO;

class Program
{
    static readonly Dictionary<string, double> Rates = new Dictionary<string, double>
    {
        { "USD", 1.0 }, { "GBP", 1.27 }, { "EUR", 1.09 }
    };

    static double RateOf(string code)
    {
        if (!Rates.TryGetValue(code, out double rate))
        {
            throw new InvalidOperationException($"no rate for {code}");
        }
        return rate;
    }

    static void Main(string[] args)
    {
        var items = new List<string[]>();
        foreach (string line in File.ReadAllLines(args[0]))
        {
            var parts = line.Trim().Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 2) continue;
            try
            {
                int.Parse(parts[1]);
            }
            catch (FormatException e)
            {
                Console.Error.WriteLine(e);
                continue;
            }
            items.Add(parts);
        }
        double sum = 0;
        foreach (var item in items)
        {
            sum += int.Parse(item[1]) * RateOf(item[0]);
        }
        Console.WriteLine($"total {sum}");
    }
}
'''
CSPROJ = '''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net9.0</TargetFramework>
    <Nullable>disable</Nullable>
    <ImplicitUsings>disable</ImplicitUsings>
    <AssemblyName>prog</AssemblyName>
    <InvariantGlobalization>true</InvariantGlobalization>
  </PropertyGroup>
</Project>
'''


def have(*tools):
    return unittest.skipUnless(all(shutil.which(tool) for tool in tools), f'{", ".join(tools)} not installed')


class ShrinkEndToEndTest(unittest.TestCase):
    """`whittle shrink` on the real programs: the answer drops the row that triggers only the handled trace."""

    def shrink(self, folder, command, runs='2'):
        os.makedirs(folder)
        path = os.path.join(folder, 'input.txt')
        with open(path, 'w', newline='\n') as f:
            f.write(SOURCE)
        work = os.path.join(folder, 'work')
        os.makedirs(work)
        out = io.StringIO()
        with mock.patch.object(tempfile, 'tempdir', work), contextlib.redirect_stdout(out):
            code = main(['shrink', path, '--runs', runs, '-j', '1', '--', *command, '{}'])
        with open(os.path.join(folder, 'input.whittled.txt'), encoding='utf-8') as f:
            return code, out.getvalue(), f.read()

    def assertDropsTheDecoy(self, out, answer):
        # on the base: "fails as the target, but the answer does not print the original's first error" set the right
        # answer aside, and whittle verified one that still held `bad x`
        self.assertIn('\nverified:', out, out)
        self.assertNotIn('searches again', out, out)
        self.assertNotIn('first error', out, out)
        self.assertEqual(answer, 'XXX 7', out)  # the failing row alone (5 bytes)

    def test_python_logging_exception_then_uncaught(self):
        with tempfile.TemporaryDirectory(prefix='whittle-test-') as tmp:
            prog = os.path.join(tmp, 'prog.py')
            with open(prog, 'w', newline='\n') as f:
                f.write(PY_PROG)
            code, out, answer = self.shrink(os.path.join(tmp, 'in'), [sys.executable, prog])
            self.assertEqual(code, 0, out)
            self.assertDropsTheDecoy(out, answer)

    @have('java', 'javac')
    def test_java_util_logging_then_uncaught(self):
        with tempfile.TemporaryDirectory(prefix='whittle-test-') as tmp:
            with open(os.path.join(tmp, 'Prog.java'), 'w', newline='\n') as f:
                f.write(JAVA_PROG)
            built = subprocess.run(['javac', '-d', tmp, 'Prog.java'], cwd=tmp, capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            code, out, answer = self.shrink(os.path.join(tmp, 'in'), ['java', '-cp', tmp, 'Prog'])
            self.assertEqual(code, 0, out)
            self.assertDropsTheDecoy(out, answer)

    @have('node')
    def test_node_console_error_then_uncaught(self):
        with tempfile.TemporaryDirectory(prefix='whittle-test-') as tmp:
            prog = os.path.join(tmp, 'prog.js')
            with open(prog, 'w', newline='\n') as f:
                f.write(NODE_PROG)
            code, out, answer = self.shrink(os.path.join(tmp, 'in'), ['node', prog])
            self.assertEqual(code, 0, out)
            self.assertDropsTheDecoy(out, answer)

    @have('dotnet')
    def test_dotnet_console_error_writeline_then_uncaught(self):
        with tempfile.TemporaryDirectory(prefix='whittle-test-') as tmp:
            for name, text in (('prog.cs', DOTNET_PROG), ('prog.csproj', CSPROJ)):
                with open(os.path.join(tmp, name), 'w', newline='\n') as f:
                    f.write(text)
            out_dir = os.path.join(tmp, 'out')
            built = subprocess.run(['dotnet', 'build', '-o', out_dir, '-v', 'q', '-nologo'], cwd=tmp,
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            code, out, answer = self.shrink(os.path.join(tmp, 'in'), ['dotnet', os.path.join(out_dir, 'prog.dll')])
            self.assertEqual(code, 0, out)
            self.assertDropsTheDecoy(out, answer)


if __name__ == '__main__':
    unittest.main()
