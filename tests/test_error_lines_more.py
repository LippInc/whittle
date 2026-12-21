"""Lane A tests (attack-fresh3 Breaks 1, 2, 3, and 7 parts 1-2):
- a launcher's or driver's own exception (`Error: Command failed`, `subprocess.CalledProcessError`,
  Ruby/Java/execa equivalents) is never the target while the child's own failure is in the output;
- a runtime's message line directly above its stack header (GHC `CallStack`, Lua `stack traceback`,
  Julia `Stacktrace`, generic `Backtrace`) is the message, not a frame line below it;
- cargo's `error: process didn't exit successfully:` trailer does not shadow a Rust panic or child error;
- Unicode box-drawing gutters (`│`, `╵`, `┃`, `║`, `·`) are read as source echo/markers like ASCII `|`;
- `bun test` failure blocks (`(fail) suite > test` after their body) are read as a test suite.

Round 4 (review 3): an earlier logged, handled exception is never the failure — Python's logging
record header above its traceback (ERROR/INFO alike), a log4j record line, or a stack logged earlier
where errors are printed above their frames (Java, JavaScript, C#) is noise, never head or place;
`Command failed with status FAILED:`/`status (<n>)` split a business status from a launcher's;
a colon head's `command failed`/`npm error` continuation line is payload; a bare Node
`Error: Command failed:` is a launcher only with child_process evidence in the output; a generic
`Stack trace:`/`Backtrace:` with no frames of a known form and no R/rlang heading above keeps the
message, with the first frame line that has a word as its place.

Run from the repository root:   python -m unittest tests.test_error_lines_more -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.fingerprint import Lines, as_printed, failing_tests, failure, kept_tests, signature, strict  # noqa: E402
from whittlelib.masking import Source  # noqa: E402
from whittlelib.scope import InputScope  # noqa: E402
from whittlelib.errors import notes  # noqa: E402
from whittlelib.suites import test_failures as failure_blocks  # noqa: E402


# Real captured output from `npx esbuild bad.ts --bundle --outfile=out.js` (T02_esbuild_syntax)
ESBUILD_SYNTAX_NPX = (
    'X [ERROR] Unexpected ";"\n\n'
    '    bad.ts:41:41:\n'
    '      41 \u2502   const adjusted: number = (base + fee * ;\n'
    '         \u2575                                          ^\n\n'
    '1 error\n'
    'node:child_process:964\n'
    '    throw err;\n'
    '    ^\n\n'
    'Error: Command failed: C:\\proj\\node_modules\\@esbuild\\win32-x64\\esbuild.exe bad.ts --bundle --outfile=out.js\n'
    '    at genericNodeError (node:internal/errors:985:15)\n'
    '    at wrappedFn (node:internal/errors:539:14)\n'
    '    at checkExecSyncError (node:child_process:925:11)\n'
    '    at Object.execFileSync (node:child_process:961:15)\n'
    '    at Object.<anonymous> (C:\\proj\\node_modules\\esbuild\\bin\\esbuild:222:28)\n'
    '    at Module._compile (node:internal/modules/cjs/loader:1812:14) {\n'
    '  status: 1,\n'
    '  signal: null,\n'
    '  output: [ null, null, null ],\n'
    '  pid: 194572,\n'
    '  stdout: null,\n'
    '  stderr: null\n'
    '}\n\n'
    'Node.js v24.14.0\n'
)

# Real captured output from `npx esbuild src/entry.ts --bundle --outfile=out.js` (T03_esbuild_bundle)
ESBUILD_BUNDLE_NPX = (
    'X [ERROR] Could not resolve "./missing_gateway"\n\n'
    '    src/entry.ts:2:28:\n'
    "      2 \u2502 import { sendInvoice } from './missing_gateway';\n"
    '        \u2575                             ~~~~~~~~~~~~~~~~~~~\n\n'
    '1 error\n'
    'node:child_process:964\n'
    '    throw err;\n'
    '    ^\n\n'
    'Error: Command failed: C:\\proj\\node_modules\\@esbuild\\win32-x64\\esbuild.exe src/entry.ts --bundle --outfile=out.js\n'
    '    at genericNodeError (node:internal/errors:985:15)\n'
    '    at Object.execFileSync (node:child_process:961:15) {\n'
    '  status: 1,\n'
    '  pid: 180304\n'
    '}\n\n'
    'Node.js v24.14.0\n'
)

# Real captured output from `runghc Main.hs` (T12_ghc_runtime, stdout + '\n' + stderr as Runner joins them)
GHC_RUNTIME = (
    'Final balance: \n'
    'Main.hs: negative balance for account A42\n'
    'CallStack (from HasCallStack):\n'
    '  error, called at Main.hs:9:13 in main:Main\n'
)

# Real captured output from `cargo run` (T14_cargo_panic)
CARGO_PANIC_T14 = (
    '   Compiling demo_app v0.1.0 (C:\\proj\\demo)\n'
    '    Finished `dev` profile [unoptimized + debuginfo] target(s) in 1.80s\n'
    '     Running `target\\debug\\demo_app.exe`\n'
    'Summary\n\n'
    "thread 'main' (227592) panicked at src\\ledger.rs:3:9:\n"
    'cannot split order across zero buckets\n'
    'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
    "error: process didn't exit successfully: `target\\debug\\demo_app.exe` (exit code: 101)\n"
)

# Real captured output from `cargo run -- orders.txt` (T27b_cargo_two_panics_default)
CARGO_PANIC_T27B = (
    '    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.05s\n'
    '     Running `target\\debug\\two_panics.exe orders.txt`\n\n'
    "thread 'main' (233988) panicked at src\\main.rs:17:13:\n"
    'unsupported currency ZZZ\n'
    'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
    "error: process didn't exit successfully: `target\\debug\\two_panics.exe orders.txt` (exit code: 101)\n"
)

# Real captured output from `bun test calc.test.ts` (T07_bun_test)
BUN_SINGLE_FAIL = (
    'bun test v1.3.11 (af24e281)\n\n'
    'calc.test.ts:\n'
    "27 |   test('parses decimal rate', () => {\n"
    "28 |     expect(parseRate('0.25')).toBe(0.25);\n"
    '29 |   });\n'
    '30 | \n'
    "31 |   test('parses percentage rate', () => {\n"
    "32 |     expect(parseRate('12%')).toBe(0.12);\n"
    '                                  ^\n'
    'error: expect(received).toBe(expected)\n\n'
    'Expected: 0.12\n'
    'Received: 12\n\n'
    '      at <anonymous> (C:\\proj\\calc.test.ts:32:30)\n'
    '(fail) billing utils > parses percentage rate\n\n'
    ' 5 pass\n'
    ' 1 fail\n'
    ' 6 expect() calls\n'
    'Ran 6 tests across 1 file. [330.00ms]\n'
)

# Real captured output from `bun test` with 3 distinct failing tests, durations, passing and skipped tests
BUN_MULTI_FAIL = (
    'bun test v1.3.11 (af24e281)\n\n'
    'probe.test.ts:\n'
    "1 | import { describe, test, expect } from 'bun:test';\n"
    '2 | \n'
    "3 | test('top level fails', () => {\n"
    '4 |   expect(1 + 1).toBe(3);\n'
    '                    ^\n'
    'error: expect(received).toBe(expected)\n\n'
    'Expected: 3\n'
    'Received: 2\n\n'
    '      at <anonymous> (C:\\proj\\probe.test.ts:4:17)\n'
    '(fail) top level fails\n'
    ' 5 | });\n'
    ' 6 | \n'
    " 7 | describe('outer', () => {\n"
    " 8 |   describe('inner', () => {\n"
    " 9 |     test('throws error', () => {\n"
    "10 |       throw new TypeError('bad currency ZZZ');\n"
    '                                                 ^\n'
    'TypeError: bad currency ZZZ\n'
    '      at <anonymous> (C:\\proj\\probe.test.ts:10:45)\n'
    '(fail) outer > inner > throws error\n'
    '12 |     test(\'deep equal fails\', () => {\n'
    '13 |       expect({ a: 1 }).toEqual({ a: 2 });\n'
    '                            ^\n'
    'error: expect(received).toEqual(expected)\n\n'
    '  {\n'
    '-   "a": 2,\n'
    '+   "a": 1,\n'
    '  }\n\n'
    '- Expected  - 1\n'
    '+ Received  + 1\n\n'
    '      at <anonymous> (C:\\proj\\probe.test.ts:13:24)\n'
    '(fail) outer > inner > deep equal fails [16.00ms]\n\n'
    ' 1 pass\n'
    ' 1 skip\n'
    ' 3 fail\n'
    ' 3 expect() calls\n'
    'Ran 5 tests across 1 file. [367.00ms]\n'
)


class LauncherExceptionTest(unittest.TestCase):
    def setUp(self):
        self.scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test01'), names=['bad.ts', 'entry.ts'])

    def test_node_launcher_exception_does_not_hide_esbuild_diagnostic(self):
        parsed = failure(ESBUILD_SYNTAX_NPX, self.scope)
        sig = signature(ESBUILD_SYNTAX_NPX, self.scope)
        self.assertEqual(parsed.form, 'diagnostic')
        self.assertIn('Unexpected', sig)
        self.assertNotIn('Command failed', sig)
        self.assertNotIn('genericNodeError', sig)

        bundle_sig = signature(ESBUILD_BUNDLE_NPX, self.scope)
        self.assertIn('Could not resolve', bundle_sig)
        self.assertNotIn('Command failed', bundle_sig)
        self.assertIn('./missing_gateway', as_printed(failure(ESBUILD_BUNDLE_NPX, self.scope)))

    def test_python_ruby_java_and_execa_launchers_do_not_hide_child_failures(self):
        # Python subprocess.CalledProcessError over a gcc diagnostic
        py_gcc = (
            "foo.c:3:5: error: expected ';' before '}' token\n"
            'Traceback (most recent call last):\n'
            '  File "build.py", line 12, in <module>\n'
            '    subprocess.run(["gcc", "foo.c"], check=True)\n'
            '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
            '    raise CalledProcessError(retcode, process.args)\n'
            "subprocess.CalledProcessError: Command '['gcc', 'foo.c']' returned non-zero exit status 1.\n"
        )
        self.assertEqual(signature(py_gcc), 'error: expected <str> before <str> token')

        # Python CalledProcessError over a Python child's own traceback
        py_child = (
            'Traceback (most recent call last):\n'
            '  File "child.py", line 4, in parse\n'
            '    raise ValueError("invalid rate")\n'
            'ValueError: invalid rate\n'
            'Traceback (most recent call last):\n'
            '  File "runner.py", line 8, in <module>\n'
            '    subprocess.check_call(["python", "child.py"])\n'
            "subprocess.CalledProcessError: Command '['python', 'child.py']' returned non-zero exit status 1.\n"
        )
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test02'), names=['data.csv'])
        py_child_sig = signature(py_child, scope)
        self.assertIn('ValueError: invalid rate in parse (child.py:4)', py_child_sig)
        self.assertTrue(py_child_sig.startswith('ValueError: invalid rate in parse (child.py:4)'), py_child_sig)

        # Python CalledProcessError over a Node child's stack trace
        py_node = (
            'TypeError: unsupported currency: ZZZ\n'
            '    at checkCurrency (app.js:9:11)\n'
            'Traceback (most recent call last):\n'
            '  File "run.py", line 5, in <module>\n'
            '    subprocess.run(["node", "app.js"], check=True)\n'
            "subprocess.CalledProcessError: Command '['node', 'app.js']' returned non-zero exit status 1.\n"
        )
        py_node_sig = signature(py_node, scope)
        self.assertIn('TypeError: unsupported currency: ZZZ in checkCurrency (app.js:9)', py_node_sig)
        self.assertTrue(py_node_sig.startswith('TypeError: unsupported currency: ZZZ in checkCurrency (app.js:9)'), py_node_sig)

        # Node execa / child_process wrapper over a Node child's exception
        node_node = (
            'TypeError: unsupported currency: ZZZ\n'
            '    at checkCurrency (app.js:9:11)\n'
            'ExecaError: Command failed with exit code 1: node app.js\n'
            '    at getFinalError (node_modules/execa/lib/return/final-error.js:6:9)\n'
        )
        node_node_sig = signature(node_node, scope)
        self.assertIn('TypeError: unsupported currency: ZZZ in checkCurrency (app.js:9)', node_node_sig)
        self.assertTrue(node_node_sig.startswith('TypeError: unsupported currency: ZZZ in checkCurrency (app.js:9)'), node_node_sig)

        # Ruby Rake sh wrapper over tsc diagnostic (with scope so RUBY_FRAME_LOC runs in extract_frames)
        rake_tsc = (
            "src/service.ts(6,9): error TS2322: Type 'string' is not assignable to type 'number'.\n"
            'rake aborted!\n'
            'RuntimeError: Command failed with status (2): [tsc --noEmit]\n'
            '  /app/Rakefile:4:in `block in <top (required)>\'\n'
        )
        self.assertEqual(signature(rake_tsc, scope), "error TS2322: Type 'string' is not assignable to type 'number'.")

        # Java/Gradle ExecException over javac diagnostic
        gradle_javac = (
            'Pricing.java:4: error: incompatible types: String cannot be converted to int\n'
            "org.gradle.process.internal.ExecException: Process 'command javac' finished with non-zero exit value 1\n"
            '\tat org.gradle.process.internal.DefaultExecHandle$ExecResultImpl.assertNormalExitValue(DefaultExecHandle.java:417)\n'
        )
        self.assertEqual(signature(gradle_javac), 'error: incompatible types: String cannot be converted to int')

        # Unframed CalledProcessError after a compiler diagnostic
        unframed = (
            'main.c:9:3: error: undeclared identifier\n'
            "subprocess.CalledProcessError: Command '['cc', 'main.c']' returned non-zero exit status 1.\n"
        )
        self.assertEqual(signature(unframed), 'error: undeclared identifier')

    def test_launcher_exception_stays_when_child_printed_no_failure(self):
        # Child prints a non-error banner and exits 99 -> CalledProcessError keeps its exit status
        bare_child = (
            'INTERNAL COMPILER ICE!\n'
            'Traceback (most recent call last):\n'
            '  File "run_tool.py", line 7, in <module>\n'
            '    subprocess.run(["tool.py"], check=True)\n'
            "subprocess.CalledProcessError: Command '['tool.py']' returned non-zero exit status 99.\n"
        )
        self.assertIn('returned non-zero exit status 99.', signature(bare_child))

        # A real application exception whose message contains 'failed to' is never peeled
        app_err = (
            'foo.c:1:1: error: earlier note\n'
            'Traceback (most recent call last):\n'
            '  File "app.py", line 5, in load\n'
            '    raise ValueError("failed to parse JSON")\n'
            'ValueError: failed to parse JSON\n'
        )
        self.assertIn('ValueError: failed to parse JSON', signature(app_err))

    def test_launcher_peel_rejects_log_noise_and_keeps_own_exceptions(self):
        # A WARNING: or bare INFO log line containing "error" above a real launcher traceback
        # is never taken as the child's failure
        for log_line in (
            'WARNING: cache disabled, error reports will be slow',
            'INFO retrying charge after error 502',
        ):
            under_log = (
                f'{log_line}\n'
                'Traceback (most recent call last):\n'
                '  File "deploy.py", line 9, in <module>\n'
                '    subprocess.run(["rsync", "-a", "src/", "host:/srv"], check=True)\n'
                '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
                '    raise CalledProcessError(retcode, process.args)\n'
                "subprocess.CalledProcessError: Command '['rsync', '-a', 'src/', 'host:/srv']'"
                ' returned non-zero exit status 23.\n'
            )
            sig = signature(under_log)
            self.assertIn('CalledProcessError', sig, log_line)
            self.assertNotIn('WARNING:', sig, log_line)
            self.assertNotIn('INFO ', sig, log_line)

        # A program's own exception mentioning "process" and "failed with status" is NOT a launcher
        own_exc = (
            'INFO retrying charge after error 502\n'
            'Traceback (most recent call last):\n'
            '  File "pay.py", line 20, in charge\n'
            '    raise RuntimeError(f"payment process failed with status {code}")\n'
            'RuntimeError: payment process failed with status 402\n'
        )
        own_sig = signature(own_exc)
        self.assertIn('RuntimeError: payment process failed with status', own_sig)
        self.assertIn('in charge', own_sig)
        self.assertNotIn('INFO', own_sig)

        # Even above a real diagnostic line, a generic RuntimeError with process+status words is not peeled
        own_over_diag = (
            'billing.c:4:1: error: earlier warning note\n'
            'Traceback (most recent call last):\n'
            '  File "pay.py", line 20, in charge\n'
            '    raise RuntimeError("payment process failed with status 402")\n'
            'RuntimeError: payment process failed with status 402\n'
        )
        self.assertIn('RuntimeError: payment process failed with status', signature(own_over_diag))

        # A real launcher exception above a genuine (non-log-noise) child error line still peels
        real_line_child = (
            'fatal: bad checksum in ledger.csv\n'
            'Traceback (most recent call last):\n'
            '  File "run.py", line 4, in <module>\n'
            '    subprocess.run(["check", "ledger.csv"], check=True)\n'
            "subprocess.CalledProcessError: Command '['check', 'ledger.csv']' returned non-zero exit status 1.\n"
        )
        self.assertEqual(signature(real_line_child), 'fatal: bad checksum in ledger.csv')

    def test_non_launcher_command_exceptions_and_messages_are_not_peeled(self):
        # Salt CommandExecutionError after an earlier error log keeps the exception, not the log line
        salt_a = (
            '[ERROR   ] Unable to load grains module network\n'
            'Traceback (most recent call last):\n'
            '  File "/srv/salt/_modules/app.py", line 30, in deploy\n'
            '    raise CommandExecutionError("target dir missing")\n'
            'salt.exceptions.CommandExecutionError: target dir missing\n'
        )
        salt_b = (
            '[ERROR   ] Unable to load grains module network\n'
            'Traceback (most recent call last):\n'
            '  File "/srv/salt/_modules/app.py", line 41, in deploy\n'
            '    raise CommandExecutionError("disk full")\n'
            'salt.exceptions.CommandExecutionError: disk full\n'
        )
        self.assertIn('CommandExecutionError: target dir missing', signature(salt_a))
        self.assertNotIn('Unable to load grains', signature(salt_a))
        self.assertNotEqual(signature(salt_a), signature(salt_b))

        # Django CommandError after a non-wrapper error line keeps CommandError
        django_a = (
            'Operations to perform:\n'
            '  Apply all migrations: admin, auth, shop\n'
            'Error reading fixture cache, rebuilding\n'
            'CommandError: Conflicting migrations detected; multiple leaf nodes in the migration graph.\n'
        )
        django_b = (
            'Operations to perform:\n'
            '  Apply all migrations: admin, auth, shop\n'
            'Error reading fixture cache, rebuilding\n'
            "CommandError: Database shop_test couldn't be flushed.\n"
        )
        self.assertIn('CommandError: Conflicting migrations', signature(django_a))
        self.assertNotIn('Error reading fixture cache', signature(django_a))
        self.assertNotEqual(signature(django_a), signature(django_b))

        # Java MongoCommandException (`Command failed with error N`) after a logged retry is not peeled
        logged_retry = (
            'Dec 20, 2026 10:00:01 AM com.example.Retry attempt\n'
            'WARNING: attempt 1 failed, retrying\n'
            'java.net.SocketTimeoutException: Read timed out\n'
            '\tat java.base/sun.nio.ch.NioSocketImpl.timedRead(NioSocketImpl.java:288)\n'
            '\tat com.example.Retry.attempt(Retry.java:14)\n\n'
        )
        mongo_a = (
            logged_retry
            + 'Exception in thread "main" com.mongodb.MongoCommandException: '
            + "Command failed with error 13 (Unauthorized): 'command insert requires authentication' on server localhost:27017.\n"
            + '\tat com.example.App.main(App.java:21)\n'
        )
        mongo_b = (
            logged_retry
            + 'Exception in thread "main" com.mongodb.MongoCommandException: '
            + "Command failed with error 11000 (DuplicateKey): 'E11000 duplicate key error' on server localhost:27017.\n"
            + '\tat com.example.App.main(App.java:21)\n'
        )
        self.assertIn('MongoCommandException', signature(mongo_a))
        self.assertNotIn('SocketTimeoutException', signature(mongo_a))
        self.assertNotEqual(signature(mongo_a), signature(mongo_b))

        # Application RuntimeException with `Command failed:` domain message is not peeled
        cqrs_a = (
            logged_retry
            + 'Exception in thread "main" java.lang.RuntimeException: Command failed: PlaceOrder rejected, insufficient stock\n'
            + '\tat com.example.Bus.dispatch(Bus.java:30)\n'
        )
        cqrs_b = (
            logged_retry
            + 'Exception in thread "main" java.lang.RuntimeException: Command failed: PlaceOrder rejected, card declined\n'
            + '\tat com.example.Bus.dispatch(Bus.java:30)\n'
        )
        self.assertIn('RuntimeException: Command failed: PlaceOrder rejected', signature(cqrs_a))
        self.assertNotIn('SocketTimeoutException', signature(cqrs_a))
        self.assertNotEqual(signature(cqrs_a), signature(cqrs_b))

    def test_launcher_peel_rejects_warning_lines(self):
        # A Python DeprecationWarning above a silent child's CalledProcessError is never taken as the child's error
        dep_warn = (
            '/app/deploy.py:5: DeprecationWarning: datetime.datetime.utcnow() is deprecated\n'
            '  stamp = datetime.utcnow()\n'
        )
        cpe_23 = (
            'Traceback (most recent call last):\n'
            '  File "/app/deploy.py", line 12, in <module>\n'
            '    subprocess.run(cmd, check=True, capture_output=True)\n'
            '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
            '    raise CalledProcessError(retcode, process.args,\n'
            "subprocess.CalledProcessError: Command '['rsync', '-a', 'src/', 'host:/srv']' returned non-zero exit status 23.\n"
        )
        cpe_12 = cpe_23.replace('exit status 23.', 'exit status 12.')
        sig_23 = signature(dep_warn + cpe_23)
        sig_12 = signature(dep_warn + cpe_12)
        self.assertIn('CalledProcessError', sig_23)
        self.assertNotIn('DeprecationWarning', sig_23)
        self.assertNotEqual(sig_23, sig_12)

        # A Python UserWarning above a silent child's CalledProcessError is also rejected
        user_warn = (
            '/app/job.py:8: UserWarning: pandas only supports SQLAlchemy connectable\n'
            '  df = pd.read_sql(q, conn)\n'
        )
        dump_a = user_warn + cpe_23.replace("['rsync', '-a', 'src/', 'host:/srv']", "['pg_dump', 'shop']")
        dump_b = user_warn + cpe_23.replace("['rsync', '-a', 'src/', 'host:/srv']", "['pg_restore', 'shop']")
        self.assertIn('CalledProcessError', signature(dump_a))
        self.assertNotIn('UserWarning', signature(dump_a))
        self.assertNotEqual(signature(dump_a), signature(dump_b))

        # A compiler lowercase `warning:` line above a silent child's CalledProcessError is also rejected
        cc_warn = "app.c:4:1: warning: unused variable 'x'\n"
        self.assertIn('CalledProcessError', signature(cc_warn + cpe_23))
        self.assertNotIn('unused variable', signature(cc_warn + cpe_23))
        self.assertNotEqual(signature(cc_warn + cpe_23), signature(cc_warn + cpe_12))

    def test_launcher_peel_keeps_launcher_cause_over_earlier_logged_exception(self):
        # An earlier logged and handled exception above a launcher's traceback is never the failure (the
        # program caught it and went on), so the launcher's own statement names the run's failure — round 3
        # kept the logged ConnectionError as the head with the launcher statement as its cause; review 3's
        # a retry logged in some runs only made one stable failure read as two, and shrink refused to start.
        logged = (
            'ERROR:root:upload attempt 1 failed, retrying\n'
            'Traceback (most recent call last):\n'
            '  File "/app/sync.py", line 20, in upload\n'
            '    s3.put(obj)\n'
            'ConnectionError: Connection reset by peer\n'
        )
        cpe_23 = (
            'Traceback (most recent call last):\n'
            '  File "/app/deploy.py", line 12, in <module>\n'
            '    subprocess.run(cmd, check=True, capture_output=True)\n'
            '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
            '    raise CalledProcessError(retcode, process.args,\n'
            "subprocess.CalledProcessError: Command '['rsync', '-a', 'src/', 'host:/srv']' returned non-zero exit status 23.\n"
        )
        cpe_12 = cpe_23.replace('exit status 23.', 'exit status 12.')
        sig_a = signature(logged + cpe_23)
        sig_b = signature(logged + cpe_12)
        self.assertNotIn('ConnectionError', sig_a)  # the logged, handled exception never leads
        self.assertNotIn('upload attempt', sig_a)
        self.assertIn('CalledProcessError', sig_a)  # the launcher's own failure is still named
        self.assertIn('exit status 23', sig_a)
        self.assertIn('exit status 12', sig_b)
        self.assertNotEqual(sig_a, sig_b)  # N30: another child exit is another failure
        self.assertNotEqual(strict(logged + cpe_23, ''), strict(logged + cpe_12, ''))
        # review 4, LOW-1: the place is the launcher's own too, never the logged exception's (its plant P3: launcher
        # leads, place `in upload` taken from the logged traceback, passed this test; mutant `the logged traceback is
        # the launcher's place`), with rsync and with a command that is no known tool (`./deploy.sh`).
        self.assertNotIn(' in upload', sig_a)
        self.assertNotIn('sync.py', sig_a)
        script = cpe_23.replace("['rsync', '-a', 'src/', 'host:/srv']", "['./deploy.sh', '--all']")
        sig_c = signature(logged + script)
        self.assertEqual(sig_c, signature(script))
        self.assertIn('CalledProcessError', sig_c)
        self.assertNotIn('ConnectionError', sig_c)
        self.assertNotIn(' in upload', sig_c)
        self.assertNotIn('sync.py', sig_c)

        # A child that printed its own failure still leads, with the launcher statement kept as its cause —
        # the one `(from ...)` target left (LOW-3: the logged exception is neither its head nor its place)
        child_tb = (
            'Traceback (most recent call last):\n'
            '  File "/app/child.py", line 4, in parse\n'
            '    raise ValueError("invalid rate")\n'
            'ValueError: invalid rate\n'
        )
        mixed = signature(logged + child_tb + cpe_23.replace(
            "['rsync', '-a', 'src/', 'host:/srv']", "['python', 'child.py']").replace(
            '"/app/deploy.py", line 12', '"/app/runner.py", line 8'))
        self.assertIn('ValueError: invalid rate', mixed)
        self.assertIn('(from CalledProcessError', mixed)
        self.assertNotIn('ConnectionError', mixed)
        self.assertNotIn('sync.py', mixed)

    def test_a_childs_own_crash_after_a_log_line_is_its_failure(self):
        # a log line right above a child's traceback is often the child's last progress line or a
        # log-and-reraise, not a handled exception. When the exception was raised in a file the launcher's command
        # names, it is the child's own failure: two different child crashes must read as two (D-40, D-41, D-41b, D-56),
        # while a retry the parent logged (S-13) stays noise.
        def cpe(cmd="['python', 'child.py']"):
            return ('Traceback (most recent call last):\n'
                    '  File "/app/runner.py", line 8, in <module>\n'
                    '    subprocess.run(cmd, check=True)\n'
                    '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
                    '    raise CalledProcessError(retcode, process.args,\n'
                    f"subprocess.CalledProcessError: Command '{cmd}' returned non-zero exit status 1.\n")

        def child(exc, fn, line, head):
            return (head + 'Traceback (most recent call last):\n'
                    '  File "/app/child.py", line 30, in <module>\n    main()\n'
                    f'  File "/app/child.py", line {line}, in {fn}\n    raise X\n' + exc + '\n')

        for head in ('INFO:root:loading rates from rates.csv\n',  # D-40: the last progress line, then uncaught
                     'ERROR:etl.load:batch 7 failed\n',  # D-41: log.error, then re-raise
                     '2026-12-20 10:00:01,123 ERROR etl.load batch 7 failed\n',  # D-41b
                     ''):  # D-40b: no log line (control)
            a = signature(child('ValueError: invalid rate', 'parse', 4, head) + cpe())
            b = signature(child("KeyError: 'EUR'", 'lookup', 9, head) + cpe())
            self.assertNotEqual(a, b, head)
            self.assertIn('ValueError', str(a), head)

        def node_child(exc, fn):
            return ('[10:00:01] ERROR sync failed\n' f'{exc}\n    at {fn} (/app/child.js:9:11)\n'
                    '    at main (/app/child.js:20:3)\n')
        a = signature(node_child('TypeError: unsupported currency: ZZZ', 'checkCurrency') + cpe("['node', 'child.js']"))
        b = signature(node_child('RangeError: amount out of range', 'checkAmount') + cpe("['node', 'child.js']"))
        self.assertNotEqual(a, b)  # D-56

    def test_logged_exception_above_a_silent_child_is_not_the_failure(self):
        # The launcher's own statement is the failure whatever the run logged before it:
        # a retry logged in only some runs, another exception type, or another retry count is noise, and
        # one stable failure must never read as two (shrink refuses to start on two).
        logged_retry = (
            'ERROR:root:upload attempt 1 failed, retrying\n'
            'Traceback (most recent call last):\n'
            '  File "/app/sync.py", line 20, in upload\n'
            '    s3.put(obj)\n'
            'ConnectionError: Connection reset by peer\n'
        )
        cpe_23 = (
            'Traceback (most recent call last):\n'
            '  File "/app/deploy.py", line 12, in <module>\n'
            '    subprocess.run(cmd, check=True, capture_output=True)\n'
            '  File "/usr/lib/python3.12/subprocess.py", line 571, in run\n'
            '    raise CalledProcessError(retcode, process.args,\n'
            "subprocess.CalledProcessError: Command '['rsync', '-a', 'src/', 'host:/srv']' returned non-zero exit status 23.\n"
        )
        plain = signature(cpe_23)
        self.assertEqual(signature(logged_retry + cpe_23), plain)  # S-13: the retry logged in A only
        other_type = logged_retry.replace('ConnectionError: Connection reset by peer', 'TimeoutError: timed out')
        self.assertEqual(signature(other_type + cpe_23), plain)  # S-12: the logged exception's type varies
        twice = logged_retry + logged_retry.replace('attempt 1', 'attempt 2')
        self.assertEqual(signature(twice + cpe_23), plain)  # S-13b: the retry count varies
        log4j = logged_retry.replace(
            'ERROR:root:upload attempt 1 failed, retrying',
            '2026-12-20 10:00:01,123 ERROR root upload attempt 1 failed, retrying')
        self.assertEqual(signature(log4j + cpe_23), plain)  # a log4j record header is a logger's line too
        info = logged_retry.replace('ERROR:root:', 'INFO:root:')
        self.assertEqual(signature(info + cpe_23), plain)  # so is an INFO record: nothing failed there

        # The same rule where the error is printed above its frames (Node, Java, C#): a stack logged
        # earlier — an exception the program caught — is not the place of the error below it, or one
        # failure reads as two whenever the log shows up (its frames are the ones under its statement)
        node_log = (
            '2026-12-20T10:00:01.123Z ERROR cache stale, rebuilding\n'
            'TypeError: cache stale\n'
            '    at readCache (/app/cache.js:5:11)\n\n'
        )
        child_js = (
            '/app/child.js:9\n'
            "    throw new TypeError('unsupported currency: ZZZ');\n"
            '    ^\n\n'
            'TypeError: unsupported currency: ZZZ\n'
            '    at checkCurrency (/app/child.js:9:11)\n\n'
            'Node.js v20.11.0\n'
        )
        self.assertEqual(signature(node_log + child_js), signature(child_js))
        self.assertIn('checkCurrency', signature(child_js))
        self.assertNotIn('readCache', signature(child_js))

    def test_the_same_statement_logged_then_raised_ends_the_run_at_the_raise(self):
        # A loader prints a bad row's exception and goes on (`traceback.print_exc()`), then the same statement is
        # raised for good on a later row. The run's failure begins at the raise, the LAST line that reads like the
        # statement: the logged trace and the line printed under it are no part of the first error, so the right
        # smallest answer, which drops the logged row, is verified (blind planted bug: the first such line taken).
        statement = "ValueError: invalid literal for int() with base 10: ''"
        logged = ('Traceback (most recent call last):\n'
                  '  File "/app/load.py", line 7, in <module>\n'
                  '    qty = int(qty)\n'
                  f'{statement}\n'
                  'skipped row 3\n')
        raised = ('Traceback (most recent call last):\n'
                  '  File "/app/load.py", line 11, in <module>\n'
                  '    total = int(last)\n'
                  f'{statement}\n')
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test06'), names=['rows.csv'])

        def lines():
            return Lines([logged + raised], Source('name,qty\napples,5\npears,\ntotal,\n'), scope)
        self.assertEqual(lines().new([raised]), '')
        self.assertIn("first error", lines().new(['skipped row 3\n']))  # control: losing the raise is still lost

    def test_application_status_exception_is_not_a_launcher(self):
        # `Command failed with status FAILED: ...` — a business status in those words — is the application's
        # own exception, not a launcher: the launcher heads are `Command failed with exit code <n>` (execa,
        # yarn, pnpm) and `Command failed with status (<n>)` (Rake) only (Rake stays covered
        # by the lane test above).
        py_status = (
            'ERROR:root:cache warmup failed, continuing\n'
            'Traceback (most recent call last):\n'
            '  File "/app/flow.py", line 40, in run\n'
            '    raise WorkflowError(f"Command failed with status {st}: {why}")\n'
            'app.errors.WorkflowError: Command failed with status FAILED: payment declined\n'
        )
        sig_a = signature(py_status)
        self.assertIn('WorkflowError: Command failed with status FAILED: payment declined', sig_a)
        self.assertNotIn('cache warmup', sig_a)  # the logged, handled exception above is not taken
        self.assertNotEqual(sig_a, signature(py_status.replace('payment declined', 'address invalid')))
        # Java's CommandRejectedException keeps its own message and its own frame under it — not the frame
        # of the SocketTimeoutException the program caught and logged above (review 3, D-02)
        java_status = (
            'Dec 20, 2026 10:00:01 AM com.example.Retry attempt\n'
            'WARNING: attempt 1 failed, retrying\n'
            'java.net.SocketTimeoutException: Read timed out\n'
            '\tat com.example.Retry.attempt(Retry.java:14)\n\n'
            'Exception in thread "main" com.example.bus.CommandRejectedException: '
            'Command failed with status REJECTED: insufficient stock\n'
            '\tat com.example.bus.Bus.dispatch(Bus.java:30)\n'
            '\tat com.example.App.main(App.java:21)\n'
        )
        java_sig = signature(java_status)
        self.assertIn('CommandRejectedException: Command failed with status REJECTED: insufficient stock', java_sig)
        self.assertIn('Bus.dispatch', java_sig)  # its own frame, under its own statement
        self.assertNotIn('SocketTimeoutException', java_sig)  # the logged one is neither its head nor its place
        self.assertNotIn('Retry.attempt', java_sig)
        self.assertNotEqual(java_sig, signature(java_status.replace('insufficient stock', 'card declined')))

    def test_colon_error_keeps_command_failed_and_npm_payload_lines(self):
        # The first line under a colon head is payload, however much it looks like a driver's own
        # `command failed` / `npm error` trailer: two different failures stay two.
        colon_a = signature(
            'ERROR: release aborted:\n'
            'command failed: docker push registry.example.com/app:1.2: '
            'denied: requested access to the resource is denied\n')
        self.assertIn('command failed: docker push', colon_a)
        self.assertIn('denied: requested access to the resource is denied', colon_a)
        self.assertNotEqual(colon_a, signature(
            'ERROR: release aborted:\n'
            'command failed: docker push registry.example.com/app:1.2: '
            'unauthorized: authentication required\n'))
        # an `npm error` line under a hook's colon error is payload too (review 3, D-15)
        npm_a = signature('Error: hook "pre-push" failed:\nnpm error Missing script: "lint"\n')
        self.assertIn('npm error Missing script: "lint"', npm_a)
        self.assertNotEqual(npm_a, signature(
            'Error: hook "pre-push" failed:\nnpm error Missing script: "test"\n'))

    def test_node_apps_own_command_failed_error_is_not_a_launcher(self):
        # A Node app's own `Error: Command failed: ...` (a CQRS bus here) is a launcher statement only where
        # the output shows node's child_process — its frames, or the error's `status:`/`cmd:` property line;
        # a `console.error` line above is never the failure either way.
        node_a = (
            'Error reading fixture cache, rebuilding\n'
            '/app/bus.js:30\n'
            '    throw new Error(`Command failed: ${cmd.type} rejected, ${reason}`);\n'
            '    ^\n\n'
            'Error: Command failed: PlaceOrder rejected, insufficient stock\n'
            '    at Bus.dispatch (/app/bus.js:30:11)\n'
            '    at main (/app/index.js:12:7)\n\n'
            'Node.js v20.11.0\n'
        )
        sig_a = signature(node_a)
        self.assertIn('Error: Command failed: PlaceOrder rejected, insufficient stock', sig_a)
        self.assertIn('Bus.dispatch', sig_a)
        self.assertNotIn('fixture cache', sig_a)
        self.assertNotEqual(sig_a, signature(node_a.replace('insufficient stock', 'card declined')))
        # the real execSync launcher (node's own `at checkExecSyncError (node:child_process:...)` frames and
        # `status:` properties) still peels to the child's own error (review 3's D-05 control)
        exec_sync = (
            'node:child_process:966\n'
            '    throw err;\n'
            '    ^\n\n'
            'Error: Command failed: node child.js\n'
            '/app/child.js:9\n'
            "    throw new TypeError('unsupported currency: ZZZ');\n"
            '    ^\n\n'
            'TypeError: unsupported currency: ZZZ\n'
            '    at checkCurrency (/app/child.js:9:11)\n'
            '    at Object.<anonymous> (/app/child.js:20:1)\n\n'
            'Node.js v20.11.0\n'
        )
        exec_sig = signature(exec_sync)
        self.assertIn('TypeError: unsupported currency: ZZZ', exec_sig)
        self.assertIn('checkCurrency', exec_sig)
        self.assertNotIn('Command failed', exec_sig)


class StackHeaderTest(unittest.TestCase):
    def setUp(self):
        self.hs_scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test03'), names=['Main.hs'])
        self.data_scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test03'), names=['orders.csv'])

    def test_ghc_callstack_takes_the_message_above_the_header(self):
        sig = signature(GHC_RUNTIME, self.hs_scope)
        self.assertIn('negative balance for account', sig)
        self.assertNotIn('called at', sig)
        self.assertNotIn('Final balance', sig)
        self.assertFalse(sig.startswith('hs:'), sig)

        # Different message on the same CallStack line is a different failure
        short_msg = GHC_RUNTIME.replace('negative balance for account A42', 'A')
        self.assertNotEqual(sig, signature(short_msg, self.hs_scope))

        # Moving line numbers in the input Main.hs stays the same failure
        moved = GHC_RUNTIME.replace('Main.hs:9:13', 'Main.hs:2:7')
        self.assertEqual(sig, signature(moved, self.hs_scope))

        # When Main.hs is the fixed program (not the input), its file:line is kept
        prog_sig = signature(GHC_RUNTIME, self.data_scope)
        self.assertIn('(Main.hs:9)', prog_sig)
        self.assertNotEqual(prog_sig, signature(moved, self.data_scope))

        # Multi-line GHC error keeps both lines
        multi = (
            'Final balance: \n'
            'Main.hs: negative balance\n'
            'account A42\n'
            'CallStack (from HasCallStack):\n'
            '  error, called at Main.hs:9:13 in main:Main\n'
        )
        multi_sig = signature(multi, self.hs_scope)
        self.assertIn('negative balance', multi_sig)
        self.assertIn('account', multi_sig)
        self.assertNotIn('Final balance', multi_sig)

        # GHC base library frames are skipped in favour of user frame
        head_err = (
            '<interactive>: Prelude.head: empty list\n'
            'CallStack (from HasCallStack):\n'
            '  error, called at libraries/base/GHC/List.hs:1646:3 in base:GHC.List\n'
            '  head, called at src/Ledger.hs:14:5 in main:Ledger\n'
        )
        head_sig = signature(head_err, self.data_scope)
        self.assertIn('head: empty list', head_sig)
        self.assertIn('head (Ledger.hs:14)', head_sig)

    def test_other_runtimes_with_stack_headers_take_the_message_above(self):
        # Lua: message above `stack traceback:` (not `[C]: in function 'error'`)
        lua = (
            'lua: app.lua:12: negative balance for account A42\n'
            'stack traceback:\n'
            "\t[C]: in function 'error'\n"
            "\tapp.lua:12: in function 'debit'\n"
            '\tapp.lua:25: in main chunk\n'
        )
        lua_sig = signature(lua, self.data_scope)
        self.assertIn('negative balance for account', lua_sig)
        self.assertIn('debit (app.lua:12)', lua_sig)
        self.assertNotIn("function 'error'", lua_sig)
        self.assertNotEqual(lua_sig, signature(lua.replace('negative balance for account A42', 'overflow'), self.data_scope))

        # Julia: message above `Stacktrace:` (not `[1] error(s::String)`)
        julia = (
            'ERROR: negative balance for account A42\n'
            'Stacktrace:\n'
            ' [1] error(s::String)\n'
            '   @ Base ./error.jl:35\n'
        )
        julia_sig = signature(julia, self.data_scope)
        self.assertIn('negative balance for account', julia_sig)
        self.assertNotIn('error(s::String)', julia_sig)

        # C# `Stack Trace:` with `at` frames still keeps its `at` frame via stacked_chain/extract_frames
        csharp_st = (
            'Unhandled exception. System.InvalidOperationException: Batch cannot contain empty SKU\n'
            'Stack Trace:\n'
            '   at Demo.Validator.CheckSku(String sku) in C:\\proj\\Validator.cs:line 12\n'
        )
        self.assertIn('in Demo.Validator.CheckSku', signature(csharp_st, self.data_scope))

        # A generic `Backtrace:` with no frames of a known form keeps the message above it, with the first
        # frame line that has a word as its place (round 2 pinned this and round 3 deferred it away, losing
        # the message; a later round restored it: the message is the failure, the frame may be in the target)
        bt_a = (
            'Loaded 10 records\n'
            'budget underflow for account A42\n'
            'Backtrace:\n'
            '  0: abort_on_error\n'
        )
        bt_sig = signature(bt_a, self.data_scope)
        self.assertIn('budget underflow for account', bt_sig)
        self.assertIn('abort_on_error', bt_sig)  # the first frame line is the place, in the target
        self.assertNotEqual(bt_sig, signature(bt_a.replace('underflow', 'overflow'), self.data_scope))

    def test_generic_stack_trace_keeps_message_and_first_frame_as_place(self):
        # `Stack trace:` with `#0 func at file.c:NN` frames of no known form and no R/rlang heading above:
        # the message is the failure and the first frame line that has a word is its place:
        # read by its last line alone, two different messages over the same frames were one failure.
        st_a = (
            'starting ledger check\n'
            'ledger mismatch: debit 40 != credit 41\n'
            'Stack trace:\n'
            '  #0 ledger_check at ledger.c:40\n'
            '  #1 main at main.c:12\n'
        )
        sig = signature(st_a, self.data_scope)
        self.assertIn('ledger mismatch: debit', sig)
        self.assertIn('#N ledger_check at ledger.c:40', sig)  # the place: first frame, its numbers masked
        self.assertNotEqual(sig, signature(
            st_a.replace('ledger mismatch: debit 40 != credit 41', 'ledger mismatch: account A42 missing'),
            self.data_scope))
        # the input file's own line number moves as the input shrinks, so it is not kept; another file's stays
        ledger_scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test03'), names=['ledger.c'])
        input_sig = signature(st_a, ledger_scope)
        self.assertNotIn('ledger.c:40', input_sig)
        moved = signature(
            st_a.replace('  #0 ledger_check at ledger.c:40', '  #0 ledger_check at ledger.c:17'), ledger_scope)
        self.assertEqual(input_sig, moved)  # a moving line number does not split one failure
        # an address in the frame is masked: two runs that crashed at different addresses are one failure
        addr_a = (
            'Loaded 10 records\n'
            'ledger mismatch: debit 40 != credit 41\n'
            'Stack trace:\n'
            '  #0  0x0000556468a2b1c9 in ledger_check /app/ledger.c:40\n'
            '  #1  0x0000556468a2a1e0 in main /app/main.c:12\n'
        )
        self.assertEqual(signature(addr_a, self.data_scope), signature(
            addr_a.replace('0x0000556468a2b1c9', '0x00007f1a3c9d2e40'), self.data_scope))

    def test_generic_backtrace_with_unparsed_frames_defers_to_base_reader(self):
        # R/rlang error above a generic `Backtrace:` defers so its heading and frames distinguish failures
        rlang_a = (
            'Error in `mutate()`:\n'
            '\u2139 In argument: `y = log(x)`.\n'
            'Caused by error in `log()`:\n'
            '! non-numeric argument to mathematical function\n'
            'Backtrace:\n'
            '    \u2586\n'
            ' 1. \u251c\u2500dplyr::mutate(df, y = log(x))\n'
            ' 2. \u2514\u2500dplyr:::mutate.data.frame(df, y = log(x))\n'
            'Execution halted\n'
        )
        rlang_b = rlang_a.replace('mutate', 'filter')
        self.assertIn('dplyr::mutate', signature(rlang_a))
        self.assertIn('dplyr::filter', signature(rlang_b))
        self.assertNotEqual(signature(rlang_a), signature(rlang_b))
        self.assertNotEqual(strict(rlang_a, ''), strict(rlang_b, ''))

        # Same outer function and message with a different inner cause still differs in strict
        rlang_sqrt = rlang_a.replace('`log()`', '`sqrt()`')
        self.assertNotEqual(strict(rlang_a, ''), strict(rlang_sqrt, ''))

        # A late generic `Backtrace:` after an earlier compiler diagnostic does not override the diagnostic
        gcc_bt = (
            "x.c:3:5: error: use of undeclared identifier 'n'\n"
            'make: *** [Makefile:4: x] Error 1\n'
            'runner: test harness crashed\n'
            'Backtrace:\n'
            '  #0 harness_main at harness.c:40\n'
        )
        self.assertEqual(failure(gcc_bt).form, 'diagnostic')
        self.assertEqual(signature(gcc_bt), "error: use of undeclared identifier 'n'")

    def test_stack_header_defers_to_named_errors_and_native_frames(self):
        # Julia MethodError separated from `Stacktrace:` by `Closest candidates are:` and blank lines
        jl_a = (
            'ERROR: LoadError: MethodError: no method matching f(::String)\n\n'
            'Closest candidates are:\n'
            '  f(::Int64)\n'
            '   @ Main /tmp/x.jl:1\n\n'
            'Stacktrace:\n'
            ' [1] top-level scope\n'
            '   @ /tmp/x.jl:3\n'
            'in expression starting at /tmp/x.jl:3\n'
        )
        jl_b = jl_a.replace('f(::String)', 'f(::Nothing)')
        self.assertIn('MethodError: no method matching f(::String)', signature(jl_a))
        self.assertNotIn('Closest candidates', signature(jl_a))
        self.assertNotEqual(signature(jl_a), signature(jl_b))

        # PHP Fatal error with a blank line inside its message above `Stack trace:`
        php_a = (
            'PHP Fatal error:  Uncaught InvalidArgumentException: Invalid configuration\n\n'
            'port: must be positive in /x.php:3\n'
            'Stack trace:\n'
            '#0 /x.php(5): check()\n'
        )
        php_b = (
            'PHP Fatal error:  Uncaught DomainException: other\n\n'
            'port: must be positive in /x.php:3\n'
            'Stack trace:\n'
            '#0 /x.php(5): check()\n'
        )
        self.assertIn('InvalidArgumentException', signature(php_a))
        self.assertIn('port: must be positive', signature(php_a))
        self.assertNotEqual(signature(php_a), signature(php_b))

        # ExUnit `stacktrace:` keeps its Elixir frame instead of dropping it in stack_header_failure
        ex_a = (
            '  1) test parses rate (ParserTest)\n'
            '     test/parser_test.exs:4\n'
            '     ** (ArgumentError) invalid rate: "12%"\n'
            '     stacktrace:\n'
            '       lib/parser.ex:10: Parser.parse_rate/1\n'
            '       test/parser_test.exs:5: (test)\n'
        )
        ex_b = ex_a.replace('lib/parser.ex:10: Parser.parse_rate/1', 'lib/parser.ex:20: Parser.parse_amount/1')
        self.assertIn('Parser.parse_rate/1', signature(ex_a))
        self.assertNotEqual(signature(ex_a), signature(ex_b))

        # Even a custom Elixir struct (no SAID Error/Exception suffix) above `stacktrace:` defers for native frames
        ex_custom_a = ex_a.replace('ArgumentError', 'BadState')
        ex_custom_b = ex_b.replace('ArgumentError', 'BadState')
        self.assertIn('Parser.parse_rate/1', signature(ex_custom_a))
        self.assertNotEqual(signature(ex_custom_a), signature(ex_custom_b))


class CargoPanicTest(unittest.TestCase):
    def setUp(self):
        self.scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test04'), names=['orders.txt'])

    def test_cargo_driver_trailer_does_not_shadow_rust_panic(self):
        t14 = signature(CARGO_PANIC_T14, self.scope)
        self.assertIn('cannot split order across zero buckets', t14)
        self.assertIn('at ledger.rs:3', t14)
        self.assertNotIn("process didn't exit successfully", t14)

        t27b = signature(CARGO_PANIC_T27B, self.scope)
        self.assertIn('unsupported currency ZZZ', t27b)
        self.assertIn('at main.rs:17', t27b)
        self.assertNotIn("process didn't exit successfully", t27b)

        empty_panic = CARGO_PANIC_T27B.replace('src\\main.rs:17:13', 'src\\main.rs:6:9').replace(
            'unsupported currency ZZZ', 'empty batch is not allowed'
        )
        self.assertNotEqual(t27b, signature(empty_panic, self.scope))

        # An earlier error-ish log line before the panic still does not beat the Rust panic
        noisy = 'Checking error handlers...\n' + CARGO_PANIC_T27B
        self.assertEqual(signature(noisy, self.scope), t27b)

    def test_cargo_driver_trailer_does_not_shadow_non_panic_error_and_alone_is_weak(self):
        # Non-panic binary failure followed by cargo's trailer
        non_panic = (
            '     Running `target\\debug\\app.exe`\n'
            'config error: missing currency field\n'
            "error: process didn't exit successfully: `target\\debug\\app.exe` (exit code: 1)\n"
        )
        sig = signature(non_panic, self.scope)
        self.assertIn('config error: missing currency field', sig)
        self.assertNotIn("process didn't exit successfully", sig)

        # A colon-ended error line does not swallow cargo's trailer right underneath it
        colon = (
            'fatal: bad ledger entry:\n'
            '  missing currency\n'
            "error: process didn't exit successfully: `target\\debug\\app.exe` (exit code: 1)\n"
        )
        self.assertNotIn("process didn't exit successfully", signature(colon, self.scope))
        self.assertIn('missing currency', signature(colon, self.scope))

        # Alone, cargo's trailer is a weak summary target
        alone = "error: process didn't exit successfully: `target\\debug\\app.exe` (exit code: 101)\n"
        self.assertEqual(failure(alone).form, 'summary')

    def test_rust_panic_keeps_message_containing_wrapper_words(self):
        # `.expect("failed to ...")` panic messages must not be cut off by WRAPPER's unanchored `failed to`
        expect_a = (
            "thread 'main' panicked at src/main.rs:5:10:\n"
            'failed to read orders.csv: Os { code: 2, kind: NotFound, message: "No such file or directory" }\n'
            'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
        )
        expect_b = (
            "thread 'main' panicked at src/main.rs:5:10:\n"
            'failed to read orders.csv: Os { code: 13, kind: PermissionDenied, message: "Permission denied" }\n'
            'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
        )
        sig_a, sig_b = signature(expect_a), signature(expect_b)
        self.assertIn('NotFound', sig_a)
        self.assertNotIn('RUST_BACKTRACE', sig_a)
        self.assertNotEqual(sig_a, sig_b)

        # Panic message with `exited with status` directly above cargo's trailer (no `note:` line)
        no_note_a = (
            "thread 'main' panicked at src/worker.rs:12:5:\n"
            'worker exited with status 1: bad checksum\n'
            "error: process didn't exit successfully: `target/debug/app` (exit code: 101)\n"
        )
        no_note_b = no_note_a.replace('bad checksum', 'timeout')
        self.assertIn('bad checksum', signature(no_note_a))
        self.assertNotIn("process didn't exit successfully", signature(no_note_a))
        self.assertNotEqual(signature(no_note_a), signature(no_note_b))

    def test_error_line_keeps_indented_continuation_with_wrapper_words(self):
        # Indented continuation containing `exited with code` under `ERROR: ...:` stays part of the error
        mig_a = 'ERROR: migration 0042 failed:\n  psql exited with code 3: relation "orders" does not exist\n'
        mig_b = 'ERROR: migration 0042 failed:\n  psql exited with code 3: column "x" does not exist\n'
        self.assertIn('relation "orders" does not exist', signature(mig_a))
        self.assertNotEqual(signature(mig_a), signature(mig_b))

        # Indented continuation containing `failed to` under `fatal: ...:` stays part of the error
        led_a = 'fatal: could not load ledger:\n    failed to parse row 7: invalid amount "abc"\n'
        led_b = 'fatal: could not load ledger:\n    failed to open ledger.db: locked\n'
        self.assertIn('failed to parse row', signature(led_a))
        self.assertNotEqual(signature(led_a), signature(led_b))

        # Driver trailer at or left of the target's indentation still stops continuation
        both = (
            '  fatal: could not load ledger:\n'
            '    failed to parse row 7: invalid amount "abc"\n'
            "error: process didn't exit successfully: `target/debug/app` (exit code: 1)\n"
        )
        self.assertIn('failed to parse row', signature(both))
        self.assertNotIn("process didn't exit successfully", signature(both))

    def test_error_line_keeps_same_indent_continuation_with_wrapper_words(self):
        # Unindented continuation containing `failed to` under a colon error is not cut
        dep_a = 'ERROR: deploy aborted:\nfailed to apply migration 0042: relation "orders" does not exist\n'
        dep_b = 'ERROR: deploy aborted:\nfailed to apply migration 0042: column "x" does not exist\n'
        self.assertIn('relation "orders" does not exist', signature(dep_a))
        self.assertNotEqual(signature(dep_a), signature(dep_b))

        # Unindented continuation containing `non-zero exit` under a colon error is not cut
        job_a = 'ERROR: job "nightly" failed:\nstep 3 returned non-zero exit (2): disk quota exceeded\n'
        job_b = 'ERROR: job "nightly" failed:\nstep 3 returned non-zero exit (2): network unreachable\n'
        self.assertIn('disk quota exceeded', signature(job_a))
        self.assertNotEqual(signature(job_a), signature(job_b))

        # Cargo build-script stderr indented at the same level as its panic header keeps wrapper words
        bs_head = (
            'error: failed to run custom build command for `openssl-sys v0.9.103`\n\n'
            'Caused by:\n'
            "  process didn't exit successfully: `/app/target/debug/build/openssl-sys-1/build-script-main` (exit status: 101)\n"
            '  --- stderr\n'
            "  thread 'main' panicked at build.rs:10:5:\n"
        )
        bs_a = bs_head + '  failed to find OpenSSL: pkg-config exited with status code 1\n'
        bs_b = bs_head + '  failed to find OpenSSL: OPENSSL_DIR is set but empty\n'
        self.assertIn('pkg-config exited with status code 1', signature(bs_a))
        self.assertNotEqual(signature(bs_a), signature(bs_b))

        # An anchored driver trailer at the same indent still stops continuation
        with_make = (
            'ERROR: deploy aborted:\n'
            'failed to apply migration 0042: relation "orders" does not exist\n'
            'make: *** [Makefile:9: deploy] Error 1\n'
        )
        self.assertIn('relation "orders" does not exist', signature(with_make))
        self.assertNotIn('make: ***', signature(with_make))


class UnicodeGutterTest(unittest.TestCase):
    def test_unicode_box_drawing_gutter_is_skipped_like_ascii(self):
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-a3test05'), names=['entry.ts'])
        orig = (
            'X [ERROR] Could not resolve "./missing_gateway"\n\n'
            '    src/entry.ts:2:28:\n'
            "      2 \u2502 import { sendInvoice } from './missing_gateway';\n"
            '        \u2575                             ~~~~~~~~~~~~~~~~~~~\n\n'
            '1 error\n'
        )
        shrunk = (
            'X [ERROR] Could not resolve "./missing_gateway"\n\n'
            '    src/entry.ts:1:24:\n'
            "      1 \u2502 import{sendInvoice}from'./missing_gateway'\n"
            '        \u2575                        ~~~\n\n'
            '1 error\n'
        )
        lines = Lines([orig], Source("import { sendInvoice } from './missing_gateway';\n"), scope)
        self.assertEqual(lines.new([shrunk]), '')

        # Miette/oxc/biome Unicode gutters: source echo and bare markers skipped, labels kept
        miette_lines = [
            '  2 \u2502 let x = bad;',
            '    \u00b7         \u2500\u252c\u2500',
            '    \u00b7          \u2570\u2500\u2500 expected int',
        ]
        self.assertEqual(notes(miette_lines), ['expected int'])
        miette_orig = 'error: type mismatch\n' + '\n'.join(miette_lines) + '\n'
        miette_shrunk = (
            'error: type mismatch\n'
            '  1 \u2502 x=bad\n'
            '    \u00b7   \u2500\u252c\u2500\n'
            '    \u00b7    \u2570\u2500\u2500 expected int\n'
        )
        m_lines = Lines([miette_orig], Source('let x = bad;\n'), scope)
        self.assertEqual(m_lines.new([miette_shrunk]), '')
        # Changing the label after the Unicode gutter IS detected as a new line
        self.assertNotEqual(m_lines.new([miette_shrunk.replace('expected int', 'expected bool')]), '')


class BunTestSuiteTest(unittest.TestCase):
    def setUp(self):
        self.scope = InputScope(
            os.path.join(tempfile.gettempdir(), 'whittle-a3test06'),
            paths=['C:\\proj\\calc.test.ts', 'C:\\proj\\probe.test.ts'],
            names=['calc.test.ts', 'probe.test.ts'],
        )

    def test_bun_test_reader_names_each_failing_test_and_its_error(self):
        parsed = failure(BUN_SINGLE_FAIL, self.scope)
        self.assertEqual(parsed.form, 'tests')
        self.assertEqual([name for name, _ in parsed.said], ['billing utils > parses percentage rate'])
        sig = signature(BUN_SINGLE_FAIL, self.scope)
        self.assertIn('billing utils > parses percentage rate:', sig)
        self.assertIn('expect(received).toBe(expected)', sig)
        self.assertIn('Expected: 0.12', strict(BUN_SINGLE_FAIL, '', self.scope))
        self.assertIn('Received: 12', strict(BUN_SINGLE_FAIL, '', self.scope))

        # Shrinking or dropping the test name changes the failure
        unnamed = BUN_SINGLE_FAIL.replace('(fail) billing utils > parses percentage rate', '(fail)')
        renamed = BUN_SINGLE_FAIL.replace('(fail) billing utils > parses percentage rate', '(fail) utils > rate')
        self.assertNotEqual(sig, signature(unnamed, self.scope))
        self.assertNotEqual(sig, signature(renamed, self.scope))

    def test_bun_test_multi_failures_durations_and_kept_tests(self):
        blocks = failure_blocks(BUN_MULTI_FAIL.split('\n'))
        self.assertEqual([name for name, _ in blocks], [
            'top level fails',
            'outer > inner > throws error',
            'outer > inner > deep equal fails',
        ])
        parsed = failure(BUN_MULTI_FAIL, self.scope)
        self.assertEqual(parsed.form, 'tests')
        sig = signature(BUN_MULTI_FAIL, self.scope)
        self.assertIn('top level fails:', sig)
        self.assertIn('outer > inner > throws error: TypeError: bad currency ZZZ', sig)
        self.assertIn('outer > inner > deep equal fails:', sig)
        self.assertNotIn('16.00ms', sig)

        # Changing duration (including microseconds) keeps the same signature
        faster = BUN_MULTI_FAIL.replace('[16.00ms]', '[420.00\u00b5s]')
        self.assertEqual(sig, signature(faster, self.scope))

        # Keeping only the first failing test matches via kept_tests; keeping only the second does not
        only_first = (
            'bun test v1.3.11 (af24e281)\n\n'
            'probe.test.ts:\n'
            'error: expect(received).toBe(expected)\n\n'
            'Expected: 3\n'
            'Received: 2\n\n'
            '      at <anonymous> (C:\\proj\\probe.test.ts:1:10)\n'
            '(fail) top level fails\n\n'
            ' 0 pass\n 1 fail\nRan 1 test across 1 file. [12.00ms]\n'
        )
        only_second = (
            'bun test v1.3.11 (af24e281)\n\n'
            'probe.test.ts:\n'
            'TypeError: bad currency ZZZ\n'
            '      at <anonymous> (C:\\proj\\probe.test.ts:1:10)\n'
            '(fail) outer > inner > throws error\n\n'
            ' 0 pass\n 1 fail\nRan 1 test across 1 file. [12.00ms]\n'
        )
        t_all = type('O', (), {'tests': ('exit 1', failing_tests(parsed, Source('')))})()
        t_first = type('O', (), {'tests': ('exit 1', failing_tests(failure(only_first, self.scope), Source('')))})()
        t_second = type('O', (), {'tests': ('exit 1', failing_tests(failure(only_second, self.scope), Source('')))})()
        self.assertTrue(kept_tests(t_all, t_first, full=True))
        self.assertFalse(kept_tests(t_all, t_second, full=True))


if __name__ == '__main__':
    unittest.main()
