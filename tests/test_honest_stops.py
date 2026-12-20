"""Lane C: every sentence whittle prints about why it stopped, or what to do next, is true for this
run -- it names the limit that really stopped it, explains when input went to stdin, and refuses
to verify a 0-byte answer when the command actually read the original file from disk.

Run from the repository root:   python -m unittest tests.test_honest_stops -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_cli import PY, CliTest, read, whittle  # noqa: E402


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
                            'import sys; sys.exit(3)')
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
        self.assertEqual(code, 1, out)
        self.assertIn('GOOD fails the same way too', out)
        after = out.split('GOOD fails the same way too', 1)[1]
        self.assertIn('stdin', after)
        self.assertIn('{}', after)
        self.assertIn('diff two folders', after)


if __name__ == '__main__':
    unittest.main()
