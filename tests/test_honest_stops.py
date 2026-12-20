"""Lane C: every sentence whittle prints about why it stopped, or what to do next, is true for this
run -- it names the limit that really stopped it, explains when input went to stdin, and refuses
to verify a 0-byte answer when the command actually read the original file from disk.

Run from the repository root:   python -m unittest tests.test_honest_stops -v
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_cli import PY, CliTest, read, whittle  # noqa: E402
from whittlelib import checking, places, text  # noqa: E402


COUNT_VALIDATOR = (
    'import sys\n'
    'rows = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
    'bad = sum(1 for r in rows if r == "BAD")\n'
    'if bad > 0:\n'
    '    raise ValueError(f"{bad} of {len(rows)} rows bad")\n'
)

TWO_PHASE = (
    'import sys\n'
    't = open(sys.argv[1], encoding="utf-8").read()\n'
    'if len(t) < 400:\n'
    '    print("extra unexpected diagnostic line")\n'
    '    print("ERROR: failed")\n'
    '    sys.exit(1)\n'
    'if "KEEP" in t:\n'
    '    print("normal header line")\n'
    '    print("ERROR: failed")\n'
    '    sys.exit(1)\n'
)


class HonestStopsTest(CliTest):
    def test_stricter_search_internal_cap_does_not_blame_max_runs(self):
        # Break 5 (T20): the error counts rows (`2 of 400 rows bad`), so the stricter search hits
        # whittle's internal run cap without --max-runs ever being set. The verdict must name the
        # internal cap and must not tell the user to raise --max-runs.
        prog = self.write('validate.py', COUNT_VALIDATOR)
        data = ''.join(f'ok_{i}\n' for i in range(398)) + 'BAD\nBAD\n'
        path = self.write('rows.txt', data)
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn("NOT verified: the stricter search hit whittle's internal", out)
        self.assertIn('-run cap before it could shrink the input', out)
        self.assertIn('the earlier search found', out)
        self.assertNotIn('raise --max-runs', out)
        self.assertNotIn('--max-runs', out)

    def test_stricter_search_internal_cap_wins_over_large_max_runs(self):
        # Even when --max-runs IS set (larger than the internal cap), raising --max-runs cannot
        # lift whittle's internal cap on the stricter search.
        prog = self.write('validate.py', COUNT_VALIDATOR)
        data = ''.join(f'ok_{i}\n' for i in range(398)) + 'BAD\nBAD\n'
        path = self.write('rows.txt', data)
        code, out = whittle('shrink', path, '-j', '4', '--runs', '2', '--max-runs', '10000',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('internal', out)
        self.assertNotIn('raise --max-runs', out)

    def test_stricter_search_stopped_by_max_runs_still_suggests_raising_it(self):
        # When --max-runs really IS the limit that stopped the stricter search (below the internal
        # cap), naming --max-runs and suggesting raising it is true and useful.
        prog = self.write('two_phase.py', TWO_PHASE)
        data = ''.join(f'row_{i:02d}=ok\n' for i in range(40)) + 'KEEP\n'
        path = self.write('big.txt', data)
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2', '--max-runs', '16',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('--max-runs 16', out)
        self.assertIn('raise --max-runs to finish the stricter search', out)
        self.assertNotIn('internal', out)

    def test_diff_stricter_search_internal_cap_does_not_blame_max_runs(self):
        # Same class in diff: when the stricter lined search hits whittle's internal cap without
        # reducing changes, diff must name the internal cap and must not say raise --max-runs.
        # Need enough edits (>150) that ddmin cannot finish within the 300-run internal cap, while
        # every proper subset containing k0 prints a new diagnostic line the original BAD did not.
        n = 180
        good = self.write('good.txt', ''.join(f'k{i}=0\n' for i in range(n)))
        bad = self.write('bad.txt', ''.join(f'k{i}=1\n' for i in range(n)))
        prog = self.write(
            'check_diff.py',
            'import sys\n'
            'lines = open(sys.argv[1], encoding="utf-8").read().splitlines()\n'
            'ones = sum(1 for l in lines if l.endswith("=1"))\n'
            'if "k0=1" in lines:\n'
            f'    if ones < {n}:\n'
            '        print("partial subset marker line")\n'
            '    print("ERROR: k0 is set")\n'
            '    sys.exit(1)\n',
        )
        code, out = whittle('diff', good, bad, '-j', '4', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn("NOT verified: the stricter search hit whittle's internal", out)
        self.assertIn('-run cap before it could reduce the changes', out)
        self.assertNotIn('raise --max-runs', out)
        self.assertNotIn('--max-runs', out)

    def test_diff_clean_revert_cap_does_not_print_stopped_early(self):
        # Break 5 (T04b): after the main diff search finishes and verifies, the optional
        # clean-revert search may hit its internal run cap; it must not print `stopped early`.
        # 40 separate hunks (<= 64, so clean-revert runs) exceed its 60-run internal cap when no
        # proper subset reverts cleanly.
        n = 40
        good = self.write('g.cfg', ''.join(f'sep_{i}\nf{i}=0\n' for i in range(n)))
        bad = self.write('b.cfg', ''.join(f'sep_{i}\nf{i}=1\n' for i in range(n)))
        prog = self.write(
            'coupled.py',
            'import sys\n'
            'lines = set(open(sys.argv[1], encoding="utf-8").read().splitlines())\n'
            'if "f0=1" in lines:\n'
            '    raise ValueError("target failure on f0")\n'
            'if any(f"f{i}=1" in lines for i in range(1, %d)):\n'
            '    raise RuntimeError("other failure on revert")\n' % n,
        )
        code, out = whittle('diff', good, bad, '-j', '4', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 40 changes cause it', out)
        self.assertIn('verified: GOOD + these fails as the target 2/2', out)
        self.assertIn('BAD - these fails another way', out)
        self.assertNotIn('stopped early', out)

    def test_shrink_without_placeholder_reading_file_from_disk_is_not_verified(self):
        # Break 6 (T24 + class): omitting `{}` puts whittle in stdin mode. If the command ignores
        # stdin and reads the target file from disk (whether via import or open(), with or without
        # naming the file in stderr), whittle must NOT verify a 0-byte answer as independent of
        # the input.
        # (a) Imported module (T24 shape)
        helper_src = (
            'def compute_ratio(a, b):\n'
            '    return a / b\n'
            'def run_calc():\n'
            '    return compute_ratio(10, 0)\n'
        )
        self.write('t24/helper.py', helper_src)
        self.write('t24/main.py', 'import helper\nprint(helper.run_calc())\n')
        t24_dir = os.path.join(self.dir, 't24')
        code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py', cwd=t24_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('stdin', out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertEqual(read(os.path.join(t24_dir, 'helper.py')), helper_src.encode())
        self.assertFalse(os.path.exists(os.path.join(t24_dir, 'helper.whittled.py')), out)
        self.assertFalse(os.path.exists(os.path.join(t24_dir, 'helper.unverified.py')), out)  # nor a checkpoint

        # (b) Hardcoded open() that never prints the filename in stderr
        data_src = 'line1\nBAD_RECORD\nline3\n'
        self.write('disk/data.txt', data_src)
        self.write(
            'disk/check.py',
            'if "BAD_RECORD" in open("data.txt", encoding="utf-8").read():\n'
            '    raise ValueError("corrupt record")\n',
        )
        disk_dir = os.path.join(self.dir, 'disk')
        code, out = whittle('shrink', 'data.txt', '--runs', '2', '--', PY, 'check.py', cwd=disk_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('stdin', out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertEqual(read(os.path.join(disk_dir, 'data.txt')), data_src.encode())
        self.assertFalse(os.path.exists(os.path.join(disk_dir, 'data.whittled.txt')), out)
        self.assertFalse(os.path.exists(os.path.join(disk_dir, 'data.unverified.txt')), out)

    def test_shrink_ignoring_placeholder_and_reading_disk_is_not_verified(self):
        # Even when `{}` IS given, if the command ignores `{}` and reads the original file from
        # disk instead, whittle must still catch it and refuse to verify a 0-byte answer.
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        self.write('ign/helper.py', helper_src)
        self.write('ign/main.py', 'import helper\nprint(helper.run_calc())\n')
        ign_dir = os.path.join(self.dir, 'ign')
        code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py', '{}',
                            cwd=ign_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertIn('ignored', out)
        self.assertEqual(read(os.path.join(ign_dir, 'helper.py')), helper_src.encode())
        self.assertFalse(os.path.exists(os.path.join(ign_dir, 'helper.whittled.py')), out)

    def test_shrink_without_placeholder_says_input_goes_to_stdin(self):
        # When `{}` is omitted and the command genuinely reads stdin (or genuinely fails regardless
        # of both stdin and disk), whittle still verifies and explicitly tells the user the input
        # went to stdin.
        path = self.write('in.txt', 'a\nb\nneedle\nc\n')
        code, out = whittle('shrink', path, '--runs', '2', '--', PY, '-c',
                            'import sys\nif "needle" in sys.stdin.read(): raise SystemExit("found")')
        self.assertEqual(code, 0, out)
        self.assertIn('stdin', out)
        self.assertIn('verified', out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(read(os.path.join(self.dir, 'in.whittled.txt')), b'needle')

        path2 = self.write('indep.txt', 'hello\nworld\n')
        code, out = whittle('shrink', path2, '--runs', '2', '--', PY, '-c',
                            'import sys; raise RuntimeError("independent failure")')
        self.assertEqual(code, 0, out)
        self.assertIn('stdin', out)
        self.assertIn('verified', out)
        self.assertNotIn('NOT verified', out)
        self.assertIn('an empty input fails the same way', out)
        self.assertEqual(read(path2), b'hello\nworld\n')

    def test_diff_single_files_without_placeholder_says_input_went_to_stdin(self):
        # Same class in diff of two single files: omitting `{}` sends files on stdin; when GOOD
        # fails the same way as BAD because the command ignored stdin, the refusal says stdin was
        # used.
        self.write('df/good.txt', 'ok\n')
        self.write('df/bad.txt', 'BAD\n')
        self.write('df/check.py', 'if "BAD" in open("bad.txt").read(): raise ValueError("bad")\n')
        df_dir = os.path.join(self.dir, 'df')
        code, out = whittle('diff', 'good.txt', 'bad.txt', '--runs', '2', '--', PY, 'check.py',
                            cwd=df_dir)
        self.assertEqual(code, 3, out)
        self.assertIn('GOOD fails the same way too', out)
        after = out.split('GOOD fails the same way too', 1)[1]
        self.assertIn('stdin', after)
        self.assertIn('{}', after)
        self.assertIn('diff two folders', after)

    def test_timeout_target_reading_disk_is_not_verified(self):
        # a timeout target must not skip the disk-read check; a hang that depends on the
        # original file on disk must NOT verify a 0-byte answer.
        helper_src = 'import time\nwhile True:\n    time.sleep(0.1)\n'
        self.write('hang/helper.py', helper_src)
        self.write('hang/main.py', 'import helper\n')
        hang_dir = os.path.join(self.dir, 'hang')
        code, out = whittle('shrink', 'helper.py', '--timeout', '0.5', '--runs', '2',
                            '--', PY, 'main.py', cwd=hang_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertIn('emptying helper.py on disk changed the failure (pass)', out)
        self.assertIn('; not saved', out)
        self.assertEqual(read(os.path.join(hang_dir, 'helper.py')), helper_src.encode())
        self.assertFalse(os.path.exists(os.path.join(hang_dir, 'helper.whittled.py')), out)

    def test_timeout_target_in_stdin_mode_includes_stdin_hint(self):
        # a timeout target in stdin mode must still mention stdin in hint(). A hang is a weak target (279b3cf): its
        # empty answer is NOT verified, and the hints come under that refusal
        path = self.write('hang.txt', 'hello\nworld\n')
        code, out = whittle('shrink', path, '--timeout', '0.3', '--runs', '2',
                            '--', PY, '-c', 'import time; time.sleep(5)')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: the answer fails as the target in 2/2 runs, but it is empty: every run hung', out)
        after = out.split('every run hung', 1)[1]
        self.assertIn('raise --timeout', after)
        self.assertIn('sent candidates on stdin', after)
        self.assertNotIn('by name from disk', after)  # LOW-2: disk probe passed

        good = self.write('g_hang.txt', 'a\n')
        bad = self.write('b_hang.txt', 'b\n')
        code, out = whittle('diff', good, bad, '--timeout', '0.3', '--runs', '2',
                            '--', PY, '-c', 'import time; time.sleep(5)')
        self.assertEqual(code, 3, out)
        self.assertIn('GOOD fails the same way too', out)
        after = out.split('GOOD fails the same way too', 1)[1]
        self.assertIn('raise --timeout', after)
        self.assertIn('on stdin', after)

    def test_stdin_non_empty_answer_depending_on_disk_is_not_verified(self):
        # in stdin mode, run the disk-emptying probe for every verified answer, not only
        # 0-byte ones. A command reading stdin AND helper.py from disk must NOT verify. The
        # answer stays saved and printed under the refusal (LOW-1, round 3): the refusal costs
        # the wording, not the answer.
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        self.write('c1/helper.py', helper_src)
        self.write(
            'c1/main.py',
            'import sys\n'
            's = sys.stdin.read()\n'
            'if "run" in s:\n'
            '    import helper\n'
            '    helper.run_calc()\n',
        )
        c1_dir = os.path.join(self.dir, 'c1')
        code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py', cwd=c1_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertNotIn('\nverified:', out)
        self.assertIn('putting the answer in place of helper.py on disk changed the failure', out)
        self.assertNotIn('emptying', out)
        self.assertIn('reads helper.py from disk', out)
        self.assertIn('; saved to helper.unverified.py', out)
        self.assertNotIn('not saved', out)
        self.assertEqual(read(os.path.join(c1_dir, 'helper.py')), helper_src.encode())
        self.assertEqual(read(os.path.join(c1_dir, 'helper.unverified.py')), b'run', out)

    def test_diff_clean_revert_cap_says_search_stopped(self):
        # LOW-1: when diff's clean-revert search hits its internal cap or --max-runs without
        # accepting a cleaner answer, report that in one true sentence (and still never print
        # `stopped early`).
        n = 60
        good = self.write('g_cr.cfg', ''.join(f'sep_{i}\nf{i}=0\n' for i in range(n)))
        bad = self.write('b_cr.cfg', ''.join(f'sep_{i}\nf{i}=1\n' for i in range(n)))
        prog = self.write(
            'coupled_cr.py',
            'import sys\n'
            'lines = set(open(sys.argv[1], encoding="utf-8").read().splitlines())\n'
            'if "f0=1" in lines:\n'
            '    raise ValueError("target failure on f0")\n'
            'if any(f"f{i}=1" in lines for i in range(1, 10)):\n'
            '    raise RuntimeError("other failure on revert")\n',
        )
        code, out = whittle('diff', good, bad, '-j', '4', '--runs', '2', '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 60 changes cause it', out)
        self.assertIn('BAD - these fails another way', out)
        self.assertNotIn('stopped early', out)
        self.assertIn('whittle looked for changes whose revert passes and stopped after', out)
        self.assertIn('without finding them', out)
        self.assertNotIn('--max-runs', out)

        # Now hit --max-runs during the clean-revert search (below its 60-run internal cap).
        # With --runs 2, reserved is 6; main search + checks take ~23 runs; --max-runs 50 leaves
        # ~21 runs of headroom (>= 2*2+10 = 14) so clean-revert starts and stops at --max-runs 50.
        code, out = whittle('diff', good, bad, '-j', '1', '--runs', '2', '--max-runs', '50',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 of 60 changes cause it', out)
        self.assertNotIn('stopped early', out)
        self.assertIn('whittle looked for changes whose revert passes and stopped at --max-runs 50',
                      out)
        self.assertIn('without finding them', out)

    def test_shrink_stdin_hint_drops_disk_advice_after_probe_passes(self):
        # LOW-2: once the disk probe ran and proved emptying FILE on disk changes nothing, drop the
        # "if it reads FILE by name from disk" advice and keep only the `pass {}` part.
        path = self.write('data.txt', 'hello\nworld\n')
        code, out = whittle('shrink', path, '--runs', '2', '--', PY, '-c',
                            "import sys; sys.stdin.read(); raise RuntimeError('boom')")
        self.assertEqual(code, 0, out)
        self.assertIn('an empty input fails the same way', out)
        after = out.split('an empty input fails the same way', 1)[1]
        self.assertIn('sent candidates on stdin', after)
        self.assertIn('pass `{}`', after)
        self.assertNotIn('by name from disk', after)
        self.assertNotIn('whittle diff', after)

    def test_discarded_non_answer_keeps_existing_answer_file_and_says_not_saved(self):
        # LOW-3: an existing answer file must not be overwritten with a discarded bogus answer nor
        # reported as saved next to a NOT verified verdict.
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        prior = b'# prior answer\n'
        self.write('t24r/helper.py', helper_src)
        self.write('t24r/main.py', 'import helper\nprint(helper.run_calc())\n')
        self.write('t24r/helper.whittled.py', prior.decode())
        t24r_dir = os.path.join(self.dir, 't24r')
        code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py', cwd=t24r_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('; not saved', out)
        self.assertNotIn('saved to', out)
        self.assertNotIn('replacing the file', out)
        self.assertEqual(read(os.path.join(t24r_dir, 'helper.whittled.py')), prior)

    def test_internal_cap_with_match_does_not_suggest_match(self):
        # LOW-4 + advice hygiene: when the internal cap stops a count-bearing failure, never
        # suggest --match (which keeps the numbers that vary), and when --match is already given,
        # suggest --any-failure instead without naming --match in the advice.
        prog = self.write('validate_m.py', COUNT_VALIDATOR)
        data = ''.join(f'ok_{i}\n' for i in range(398)) + 'BAD\nBAD\n'
        path = self.write('rows_m.txt', data)
        code, out = whittle('shrink', path, '--match', 'rows bad', '-j', '4', '--runs', '2',
                            '--', PY, prog, '{}')
        self.assertEqual(code, 1, out)
        self.assertIn("NOT verified: the stricter search hit whittle's internal", out)
        verdict_part = out.split('NOT verified:', 1)[1]
        self.assertNotIn('--match', verdict_part)
        self.assertIn('--any-failure instead', verdict_part)

    def test_shrink_empty_answer_hint_explains_stdin_mode(self):
        # LOW-5: dedicated test for shrink's stdin hint line (checked AFTER the empty-input line so
        # the start line cannot satisfy it).
        path = self.write('indep2.txt', 'hello\nworld\n')
        code, out = whittle('shrink', path, '--runs', '2', '--', PY, '-c',
                            'import sys; raise RuntimeError("independent failure")')
        self.assertEqual(code, 0, out)
        self.assertIn('an empty input fails the same way', out)
        after = out.split('an empty input fails the same way', 1)[1]
        self.assertIn('sent candidates on stdin', after)
        self.assertIn('pass `{}`', after)

    def test_diff_stdin_start_line_and_folder_diff_silent(self):
        # LOW-5: dedicated test for diff's stdin start line on two single files (and silence on
        # folder diffs without `{}`).
        good = self.write('sg.txt', 'ok\n')
        bad = self.write('sb.txt', 'BAD\n')
        code, out = whittle('diff', good, bad, '--runs', '2', '--', PY, '-c',
                            'import sys\nif "BAD" in sys.stdin.read(): raise ValueError("bad")')
        self.assertEqual(code, 0, out)
        before_target = out.split('target:', 1)[0]
        self.assertIn('no `{}` in the command, so whittle sends the input on stdin', before_target)

        # Two folders without `{}` run inside copies of the folders, NOT stdin.
        gdir = os.path.join(self.dir, 'fg')
        bdir = os.path.join(self.dir, 'fb')
        self.write('fg/a.txt', 'ok\n')
        self.write('fb/a.txt', 'BAD\n')
        code, out = whittle('diff', gdir, bdir, '--runs', '2', '--', PY, '-c',
                            'if "BAD" in open("a.txt").read(): raise ValueError("bad")')
        self.assertEqual(code, 0, out)
        self.assertNotIn('sends the input on stdin', out)

    def test_flaky_advice_never_suggests_useless_or_given_flags(self):
        # Advice hygiene: never name a flag the user already gave, nor a flag that cannot change
        # the outcome (when the command sometimes passes or times out, neither --match nor
        # --any-failure makes it fail steadily).
        path = self.write('flk.txt', 'x\n')
        flaky_pass = self.write(
            'flaky_pass.py',
            'import sys\n'
            'n = int(open(sys.argv[2]).read()) + 1\n'
            'open(sys.argv[2], "w").write(str(n))\n'
            'if n % 2 == 1:\n'
            '    raise ValueError("boom")\n',
        )
        # (a) pass | exit 1: neither --match nor --any-failure helps
        c1 = self.write('c1.cnt', '0')
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2',
                            '--', PY, flaky_pass, '{}', c1)
        self.assertEqual(code, 3, out)
        self.assertIn('ends in more than one way:', out)
        self.assertIn('whittle check', out)
        self.assertNotIn('--match', out)
        self.assertNotIn('--any-failure', out)

        # (b) --any-failure already given (pass | failure)
        c2 = self.write('c2.cnt', '0')
        code, out = whittle('shrink', path, '--any-failure', '-j', '1', '--runs', '2',
                            '--', PY, flaky_pass, '{}', c2)
        self.assertEqual(code, 3, out)
        self.assertIn('ends in more than one way:', out)
        self.assertNotIn('--match', out)
        self.assertNotIn('--any-failure', out)

        # (c) --match already given (no match | output matches)
        c3 = self.write('c3.cnt', '0')
        code, out = whittle('shrink', path, '--match', 'boom', '-j', '1', '--runs', '2',
                            '--', PY, flaky_pass, '{}', c3)
        self.assertEqual(code, 3, out)
        self.assertIn('ends in more than one way:', out)
        self.assertNotIn('--match', out)
        self.assertNotIn('--any-failure', out)

        # (d) Always fails in two distinct ways (neither flag given): both flags CAN help
        two_errs = self.write(
            'two_errs.py',
            'import sys\n'
            'n = int(open(sys.argv[2]).read()) + 1\n'
            'open(sys.argv[2], "w").write(str(n))\n'
            'if n % 2 == 1:\n'
            '    raise ValueError("alpha")\n'
            'raise KeyError("beta")\n',
        )
        c4 = self.write('c4.cnt', '0')
        code, out = whittle('shrink', path, '-j', '1', '--runs', '2',
                            '--', PY, two_errs, '{}', c4)
        self.assertEqual(code, 3, out)
        self.assertIn('ends in more than one way:', out)
        self.assertIn('--match', out)
        self.assertIn('--any-failure', out)

    def test_singular_counts_use_singular_nouns(self):
        # Plural hygiene: 1 byte, 1 run, 1 change, 1 file — never "1 bytes", "1 runs",
        # "all 1 runs", or "1 file(s)".
        path = self.write('one.txt', 'X')
        chk = self.write('one_chk.py',
                         'import sys\nif open(sys.argv[1]).read() == "X": raise ValueError("only X")\n')
        code, out = whittle('shrink', path, '--runs', '1', '--', PY, chk, '{}')
        self.assertEqual(code, 0, out)
        self.assertIn('1 byte -> 1 byte', out)
        self.assertIn('1/1 run)', out)
        self.assertIn('in 1/1 run\n', out)
        self.assertNotIn('1 bytes', out)
        self.assertNotIn('1 runs', out)

        # Passing in 1 run
        code, out = whittle('shrink', path, '--runs', '1', '--', PY, '-c', 'pass', '{}')
        self.assertEqual(code, 3, out)
        self.assertIn('passes in 1 run,', out)
        self.assertNotIn('1 runs', out)

        # --match missing in 1 run
        code, out = whittle('shrink', path, '--runs', '1', '--match', 'NOPE', '--', PY, chk, '{}')
        self.assertEqual(code, 3, out)
        self.assertIn('in 1 run,', out)
        self.assertNotIn('1 runs', out)

        # Helpers directly
        self.assertEqual(text.plural(1, 'byte'), '1 byte')
        self.assertEqual(text.plural(0, 'byte'), '0 bytes')
        self.assertEqual(text.plural(2, 'run'), '2 runs')
        self.assertEqual(text.plural(1, 'change'), '1 change')
        fake = types.SimpleNamespace(args=types.SimpleNamespace(timeout=None), timeout=1.5)
        self.assertIn('1 of the 1 run went past', checking.late_runs(['timeout'], fake))
        self.assertEqual(places.said([os.path.join(self.dir, 'one.txt')]),
                         f'1 file: {places.shown(os.path.join(self.dir, "one.txt"))}')

    @staticmethod
    def _win_lock(path, share):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        handle = k.CreateFileW(path, 0x80000000, share, None, 3, 0x80, None)
        if handle == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), 'CreateFileW failed', path)
        return lambda: k.CloseHandle(handle)

    def test_disk_probe_cannot_move_original_aside_is_not_verified(self):
        # when the disk check is needed but place.take() raises OSError (e.g. original
        # held open without share-delete on Windows, or unwritable folder on POSIX), whittle must
        # NOT print `verified`, must explain why in plain words, and must exit 1 (4 where the answer cannot be written).
        helper_src = (
            'def compute_ratio(a, b):\n'
            '    return a / b\n'
            'def run_calc():\n'
            '    return compute_ratio(10, 0)\n'
        )
        helper_path = self.write('lo/helper.py', helper_src)
        self.write('lo/main.py', 'import helper\nprint(helper.run_calc())\n')
        lo_dir = os.path.join(self.dir, 'lo')
        release = None
        if os.name == 'nt':
            release = self._win_lock(helper_path, 1)  # FILE_SHARE_READ only (no share-delete)
        else:
            os.chmod(lo_dir, 0o555)
        try:
            code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py',
                                cwd=lo_dir)
        finally:
            if release is not None:
                release()
            elif os.name != 'nt':
                os.chmod(lo_dir, 0o755)
        if os.name == 'nt':
            self.assertEqual(code, 1, out)  # an answer that is NOT verified
        else:  # the read-only folder also stops the answer file: no file holds the answer, a file problem
            self.assertEqual(code, 4, out)
            self.assertIn('could not write helper.whittled.py', out)
        self.assertIn('NOT verified:', out)
        self.assertIn('could not check whether the command also reads helper.py from disk', out)
        self.assertIn('could not move helper.py aside', out)
        self.assertNotIn('\nverified:', out)
        self.assertNotIn('does not depend on the input', out)
        self.assertEqual(read(helper_path), helper_src.encode())

    def test_stdin_answer_working_on_disk_too_is_verified(self):
        # for a non-empty stdin answer, the disk probe writes the ANSWER (not b'') in
        # the original's place on disk, so both (a) a command reading stdin + file where the answer
        # itself reproduces on disk, and (b) an unshrunk original under tight --max-runs, verify.
        # (a) Reads stdin AND helper.py; answer `BAD` reproduces when put in helper.py's place.
        self.write('fb/helper.py', 'one\nBAD\nthree\n')
        self.write(
            'fb/main.py',
            'import sys\n'
            's = sys.stdin.read()\n'
            'cfg = open("helper.py", encoding="utf-8").read()\n'
            'if "BAD" in s and "BAD" in cfg:\n'
            '    raise ValueError("bad record")\n',
        )
        fb_dir = os.path.join(self.dir, 'fb')
        code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py', cwd=fb_dir)
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 2/2 runs', out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(read(os.path.join(fb_dir, 'helper.whittled.py')), b'BAD')
        self.assertEqual(read(os.path.join(fb_dir, 'helper.py')), b'one\nBAD\nthree\n')

        # (b) Unshrunk original under --max-runs 8 (c1 shape): 33 bytes -> 33 bytes must verify.
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        self.write('c1m8/helper.py', helper_src)
        self.write(
            'c1m8/main.py',
            'import sys\n'
            's = sys.stdin.read()\n'
            'if "run" in s:\n'
            '    import helper\n'
            '    helper.run_calc()\n',
        )
        c1m8_dir = os.path.join(self.dir, 'c1m8')
        code, out = whittle('shrink', 'helper.py', '--max-runs', '8', '--', PY, 'main.py',
                            cwd=c1m8_dir)
        self.assertEqual(code, 0, out)
        self.assertIn('33 bytes -> 33 bytes (100 %)', out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertNotIn('NOT verified', out)
        self.assertEqual(read(os.path.join(c1m8_dir, 'helper.whittled.py')), helper_src.encode())

    def test_flaky_disk_probe_does_not_blame_disk(self):
        # a flaky pass on the disk-probe run must NOT blame the disk.
        # (a) Passes on exactly its 13th call (the probe run), then fails on call 14.
        counter_a = os.path.join(self.dir, 'fl_a_count.txt')
        self.write('fl_a/data.txt', 'one\nBAD\nthree\n')
        self.write(
            'fl_a/main.py',
            'import os, sys\n'
            f'c = {counter_a!r}\n'
            'n = int(open(c).read()) + 1 if os.path.exists(c) else 1\n'
            'open(c, "w").write(str(n))\n'
            's = sys.stdin.read()\n'
            'if "BAD" in s and n != 13:\n'
            '    raise ValueError("bad record")\n',
        )
        fl_a_dir = os.path.join(self.dir, 'fl_a')
        code, out = whittle('shrink', 'data.txt', '-j', '1', '--', PY, 'main.py', cwd=fl_a_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('flaky', out)
        self.assertNotIn('reads data.txt from disk', out)
        self.assertNotIn('putting the answer in place', out)
        self.assertNotIn('emptying', out)
        self.assertEqual(read(os.path.join(fl_a_dir, 'data.unverified.txt')), b'BAD')  # not verified: its name says so
        self.assertFalse(os.path.exists(os.path.join(fl_a_dir, 'data.whittled.txt')))
        self.assertEqual(read(os.path.join(fl_a_dir, 'data.txt')), b'one\nBAD\nthree\n')

        # (b) Passes from call 13 onward (both probe retries AND putting original back pass):
        # confirms putting the original back does not reproduce the target, so still flaky, not disk.
        counter_b = os.path.join(self.dir, 'fl_b_count.txt')
        self.write('fl_b/data.txt', 'one\nBAD\nthree\n')
        self.write(
            'fl_b/main.py',
            'import os, sys\n'
            f'c = {counter_b!r}\n'
            'n = int(open(c).read()) + 1 if os.path.exists(c) else 1\n'
            'open(c, "w").write(str(n))\n'
            's = sys.stdin.read()\n'
            'if "BAD" in s and n < 13:\n'
            '    raise ValueError("bad record")\n',
        )
        fl_b_dir = os.path.join(self.dir, 'fl_b')
        code, out = whittle('shrink', 'data.txt', '-j', '1', '--', PY, 'main.py', cwd=fl_b_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('flaky', out)
        self.assertNotIn('reads data.txt from disk', out)
        self.assertNotIn('putting the answer in place', out)
        self.assertNotIn('emptying', out)

    def test_unwritable_answer_disk_probe_message_matches_action(self):
        # LOW-1: the message must say "emptying" only when it emptied (0-byte answer), and
        # "putting the answer in place" when it wrote a non-empty answer — including on the
        # fallback path where the answer file cannot be written.
        # (a) Non-empty stdin answer with unwritable answer file (Windows lock) / normal (POSIX).
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        self.write('lc1/helper.py', helper_src)
        self.write(
            'lc1/main.py',
            'import sys\n'
            's = sys.stdin.read()\n'
            'if "run" in s:\n'
            '    import helper\n'
            '    helper.run_calc()\n',
        )
        lc1_dir = os.path.join(self.dir, 'lc1')
        release = None
        if os.name == 'nt':
            locked = self.write('lc1/helper.whittled.py', 'old answer\n')
            release = self._win_lock(locked, 0)  # exclusive lock -> saved.error set
        try:
            code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py',
                                cwd=lc1_dir)
        finally:
            if release is not None:
                release()
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('putting the answer in place of helper.py on disk changed the failure', out)
        self.assertNotIn('emptying', out)

        # (b) Empty stdin answer with unwritable answer file (Windows lock) / normal (POSIX).
        self.write('lt24/helper.py', helper_src)
        self.write('lt24/main.py', 'import helper\nprint(helper.run_calc())\n')
        lt24_dir = os.path.join(self.dir, 'lt24')
        release = None
        if os.name == 'nt':
            locked = self.write('lt24/helper.whittled.py', 'old answer\n')
            release = self._win_lock(locked, 0)
        try:
            code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py',
                                cwd=lt24_dir)
        finally:
            if release is not None:
                release()
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('emptying helper.py on disk changed the failure', out)
        self.assertNotIn('putting the answer in place', out)

        # (c) On Windows, locked answer file on fb.sh must still verify (matching unlocked fb.sh).
        if os.name == 'nt':
            self.write('lfb/helper.py', 'one\nBAD\nthree\n')
            self.write(
                'lfb/main.py',
                'import sys\n'
                's = sys.stdin.read()\n'
                'cfg = open("helper.py", encoding="utf-8").read()\n'
                'if "BAD" in s and "BAD" in cfg:\n'
                '    raise ValueError("bad record")\n',
            )
            lfb_dir = os.path.join(self.dir, 'lfb')
            locked = self.write('lfb/helper.whittled.py', 'old answer\n')
            release = self._win_lock(locked, 0)
            try:
                code, out = whittle('shrink', 'helper.py', '--runs', '2', '--', PY, 'main.py',
                                    cwd=lfb_dir)
            finally:
                release()
            self.assertEqual(code, 4, out)  # a verified answer that no file holds: helper.whittled.py cannot be written
            self.assertIn('; not saved', out)
            self.assertIn('verified: fails as the target in 2/2 runs', out)
            self.assertNotIn('NOT verified', out)

    def test_slow_probe_run_on_a_busy_machine_still_verifies(self):
        # the probe runs get the same patience a check run gets past whittle's
        # own timeout (Runner.repeat): with no --timeout, a run past the 3x-slowest+1 s timeout
        # whittle set itself runs once more at PATIENCE times as long before 'timeout' counts.
        # One slow run on a busy machine must not refuse a right answer, nor blame the disk.
        # The fixture sleeps only while the answer sits in data.txt's place (the probe: the
        # search, the check and the confirm all see the original there), so both probe runs hang
        # past whittle's own ~1.5 s, and the retry that confirms them needs the patience.
        self.write('fxs/data.txt', 'one\nBAD\nthree\n')
        self.write(
            'fxs/main.py',
            'import sys, time\n'
            's = sys.stdin.read()\n'
            'if "BAD" in s:\n'
            '    if open("data.txt", "rb").read() == b"BAD":\n'
            "        time.sleep(3)  # the probe: the answer sits in data.txt's place\n"
            '    raise ValueError("bad record")\n',
        )
        fxs_dir = os.path.join(self.dir, 'fxs')
        code, out = whittle('shrink', 'data.txt', '-j', '1', '--', PY, 'main.py', cwd=fxs_dir)
        self.assertEqual(code, 0, out)
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertNotIn('NOT verified', out)
        self.assertNotIn('reads data.txt from disk', out)
        self.assertEqual(read(os.path.join(fxs_dir, 'data.whittled.txt')), b'BAD', out)
        self.assertEqual(read(os.path.join(fxs_dir, 'data.txt')), b'one\nBAD\nthree\n', out)

    def test_disk_blamed_on_flaky_probe_runs_keeps_a_non_empty_answer(self):
        # LOW-1 (round 3): two flaky passes in a row on the probe runs are blamed on the disk,
        # and the answer does not reproduce as the file -- honest, but the answer is still the
        # smallest failing input (the target is merely flaky), so a non-empty one stays saved
        # and printed under the refusal: a false blame costs the wording, not the answer.
        # An empty answer is still discarded (t24, hang): as a non-answer it is bogus exactly then.
        # Passes on the 13th and 14th calls only (measured on this branch: the probe pair; the
        # search, the check and the confirm see the original on disk and fail as the target).
        self.write('fxp/data.txt', 'one\nBAD\nthree\n')
        self.write(
            'fxp/main.py',
            'import os, sys\n'
            f'c = {os.path.join(self.dir, "fxp_count.txt")!r}\n'
            'n = int(open(c).read()) + 1 if os.path.exists(c) else 1\n'
            'open(c, "w").write(str(n))\n'
            's = sys.stdin.read()\n'
            'if "BAD" in s and str(n) not in ("13", "14"):\n'
            '    raise ValueError("bad record")\n',
        )
        fxp_dir = os.path.join(self.dir, 'fxp')
        code, out = whittle('shrink', 'data.txt', '-j', '1', '--', PY, 'main.py', cwd=fxp_dir)
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified:', out)
        self.assertIn('putting the answer in place of data.txt on disk changed the failure (pass)', out)
        self.assertIn('the command reads data.txt from disk too', out)
        self.assertIn('; saved to data.unverified.txt', out)
        self.assertNotIn('not saved', out)
        self.assertEqual(read(os.path.join(fxp_dir, 'data.unverified.txt')), b'BAD', out)
        self.assertIn('---\nBAD', out)  # the kept answer prints under the refusal
        self.assertEqual(read(os.path.join(fxp_dir, 'data.txt')), b'one\nBAD\nthree\n', out)

    def test_max_runs_ran_out_during_the_disk_probe_says_what_it_saw(self):
        # LOW-2 + LOW-3 (round 3): --max-runs can bite mid-disk-probe (c1's answer in
        # helper.py's place does fail otherwise: a NameError), and the verdict must say so --
        # naming what the probe saw, never a bare `ran out` that hides it. The retry before the
        # ran-out arm is what the probe pair costs on this branch (calls 6 and 7 at --max-runs 7):
        # 'twice', with both outcomes; the arm before the retry ('once') is not reachable from the
        # CLI (a plain check leaves the probe at cap+runs, under the cap), so it has no test.
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        for cap in ('7', '8'):
            case = 'c1m' + cap
            self.write(case + '/helper.py', helper_src)
            self.write(
                case + '/main.py',
                'import sys\n'
                's = sys.stdin.read()\n'
                'if "run" in s:\n'
                '    import helper\n'
                '    helper.run_calc()\n',
            )
            case_dir = os.path.join(self.dir, case)
            code, out = whittle('shrink', 'helper.py', '--runs', '1', '--max-runs', cap,
                                '--', PY, 'main.py', cwd=case_dir)
            self.assertEqual(code, 1, out)
            self.assertIn('NOT verified: whittle could not check whether the command also reads '
                          'helper.py from disk (', out)
            self.assertIn('putting the answer in place of helper.py on disk changed the failure '
                          'twice (', out)
            self.assertIn(f'), and --max-runs {cap} ran out before whittle could confirm it', out)
            self.assertIn('stopped early', out)
            self.assertIn('; saved to helper.unverified.py', out)  # the answer is saved, just unproven
            self.assertEqual(read(os.path.join(case_dir, 'helper.py')), helper_src.encode(), out)

    def test_disk_probe_cannot_write_in_place_is_not_verified(self):
        # LOW-2 (round 3, write arm): when the write of `data` into the original's place fails
        # with the original already moved aside, whittle must not print `verified`: it must say
        # why it could not check the disk, and put the original back as it was. No way to fail
        # that one write alone exists from the command line (the name is free once the original
        # is renamed away, so no lock reaches it), so the fault is injected here, in process.
        import contextlib
        import io
        import unittest.mock
        from whittlelib import cli
        helper_src = 'def run_calc():\n    return 1 / 0\n'
        self.write('cw/helper.py', helper_src)
        self.write(
            'cw/main.py',
            'import sys\n'
            's = sys.stdin.read()\n'
            'if "run" in s:\n'
            '    import helper\n'
            '    helper.run_calc()\n',
        )
        cw_dir = os.path.join(self.dir, 'cw')
        own, said, errors = os.getcwd(), io.StringIO(), io.StringIO()
        os.chdir(cw_dir)
        try:
            with unittest.mock.patch.object(
                    places.Original, 'write', side_effect=OSError(13, 'injected write failure')), \
                    contextlib.redirect_stdout(said), contextlib.redirect_stderr(errors):
                code = cli.main(['shrink', 'helper.py', '--runs', '1', '--', PY, 'main.py'])
        finally:
            os.chdir(own)
        out = (said.getvalue() + errors.getvalue()).replace('\r\n', '\n')
        self.assertEqual(code, 1, out)
        self.assertIn('NOT verified: whittle could not check whether the command also reads '
                      'helper.py from disk (could not write helper.py: injected write failure)', out)
        self.assertNotIn('\nverified:', out)
        self.assertEqual(read(os.path.join(cw_dir, 'helper.py')), helper_src.encode(), out)
        self.assertFalse(os.path.exists(os.path.join(cw_dir, 'helper.py.whittle-backup')), out)


if __name__ == '__main__':
    unittest.main()
