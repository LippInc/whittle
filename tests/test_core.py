"""Unit tests for whittle's core: the search, the failure fingerprint, the structure pass and the diff machinery.

Run from the repository root with only the standard library:   python -m unittest discover -s tests
"""
import _thread
import contextlib
import hashlib
import io
import json
import locale
import os
import pathlib
import re
import subprocess
import tarfile
import sys
import tempfile
import threading
import time  # speed asserts on in-process work use process_time: load elsewhere cannot fail them
import tracemalloc
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.checking import late_runs, steady, trust  # noqa: E402
from whittlelib.cli import main, parse  # noqa: E402
from whittlelib.edits import _pair_lines, describe, materialize, plan, refine  # noqa: E402
from whittlelib.files import rmtree, write_file  # noqa: E402
from whittlelib.fingerprint import fails_otherwise, failure, Lines, Outcome, PAST_END, pointed_alike, pointed_at, same, same_in_full, signature, strict, two_errors, whole_alike  # noqa: E402
from whittlelib.inputs import escapes, load, read_env  # noqa: E402
from whittlelib.masking import mask, Source, Whole  # noqa: E402
from whittlelib.scope import InputScope  # noqa: E402
from whittlelib.traces import MESSAGE_TAIL  # noqa: E402
from whittlelib.processes import kill_tree, NEW_GROUP  # noqa: E402
from whittlelib.rounds import blocks, bracket_rounds, each  # noqa: E402
from whittlelib.runner import decoded, head_and_tail, HINT, HINT_AFTER, Runner, Stop  # noqa: E402
from whittlelib.search import ddmin, reduce  # noqa: E402
from whittlelib.text import plural  # noqa: E402
from whittlelib.shrink import letters  # noqa: E402
from whittlelib.workspace import survey  # noqa: E402


class FakeRunner(SimpleNamespace):
    """What ddmin needs from a Runner: options, a pool and a map over it, and the runs made (here: the predicate's
    calls, which each test appends to `processes`)."""

    @property
    def run_count(self):
        return len(self.processes)


def fake_runner(jobs=4, max_runs=None):
    pool = ThreadPoolExecutor(jobs)
    return FakeRunner(args=SimpleNamespace(jobs=jobs, max_runs=max_runs), pool=pool, processes=[],
                      map=lambda fn, items: list(pool.map(fn, items)))


def search(units, interesting, jobs=4, max_runs=None):
    """Run ddmin with a pure predicate; return (answer, every candidate tested, candidates reported as better)."""
    runner, calls, better, lock = fake_runner(jobs, max_runs), [], [], threading.Lock()

    def fails(candidate):
        with lock:
            calls.append(candidate)
            runner.processes.append(candidate)
        return interesting({units[i] for i in candidate})
    try:
        answer = ddmin(range(len(units)), fails, runner, better.append)
    finally:
        runner.pool.shutdown()
    return [units[i] for i in answer], calls, better


def textbook_ddmin(units, interesting, keep_granularity):
    """A sequential reference ddmin with the same candidate order; returns (answer, distinct candidates tested)."""
    cache = {}
    test = lambda c: cache[c] if c in cache else cache.setdefault(c, interesting({units[i] for i in c}))
    chosen, n = tuple(range(len(units))), 2
    while chosen:
        size = len(chosen)
        chunks = [chosen[i * size // n:(i + 1) * size // n] for i in range(n)] if size > 1 else []
        rests = [tuple(u for c in chunks[:i] + chunks[i + 1:] for u in c) for i in range(n)] if n > 2 else []
        hit = next((c for c in [()] + chunks + rests if test(c)), None)
        if hit is not None:
            chosen, n = hit, 2 if hit in chunks or not keep_granularity else max(n - 1, 2)
        elif n < size:
            n = min(2 * n, size)
        else:
            break
    return [units[i] for i in chosen], len(cache)


class DdminTest(unittest.TestCase):
    def assertOneMinimal(self, answer, interesting):
        self.assertTrue(interesting(set(answer)), 'the answer must still fail')
        for unit in answer:
            self.assertFalse(interesting(set(answer) - {unit}), f'{unit} could still go: not 1-minimal')

    def test_one_culprit_among_64(self):
        interesting = lambda s: 37 in s
        answer, calls, _ = search(list(range(64)), interesting)
        self.assertEqual(answer, [37])
        self.assertLess(len(calls), 30)  # about 2 log2(64) for one culprit, not 64

    def test_two_coupled_culprits_far_apart(self):
        interesting = lambda s: {3, 60} <= s
        answer, _, _ = search(list(range(64)), interesting)
        self.assertEqual(answer, [3, 60])
        self.assertOneMinimal(answer, interesting)

    def test_everything_is_needed(self):
        interesting = lambda s: len(s) == 8
        answer, _, _ = search(list(range(8)), interesting)
        self.assertEqual(answer, list(range(8)))

    def test_empty_set_is_interesting(self):
        answer, calls, better = search(list(range(10)), lambda s: True, jobs=1)
        self.assertEqual(answer, [])
        self.assertEqual(calls, [()])  # the empty candidate goes first, so one run settles it (with -j 1)
        self.assertEqual(better, [()])

    def test_single_unit(self):
        self.assertEqual(search(['x'], lambda s: 'x' in s)[0], ['x'])
        self.assertEqual(search(['x'], lambda s: True)[0], [])

    def test_never_tests_the_same_subset_twice(self):
        interesting = lambda s: {5, 6, 17, 40} <= s
        answer, calls, _ = search(list(range(48)), interesting)
        self.assertEqual(answer, [5, 6, 17, 40])
        self.assertEqual(len(calls), len(set(calls)))

    def test_answer_does_not_depend_on_parallelism(self):
        # several minimal answers exist; the first failing candidate in list order must win every time
        interesting = lambda s: {10, 11} <= s or 40 in s or {2, 50} <= s
        answers = {tuple(search(list(range(64)), interesting, jobs=jobs)[0]) for jobs in (1, 2, 4, 8) for _ in range(3)}
        self.assertEqual(len(answers), 1, answers)
        self.assertOneMinimal(list(answers.pop()), interesting)

    def test_granularity_kept_after_a_complement(self):
        # Zeller's ddmin keeps n - 1 chunks after a complement fails, instead of starting over at 2
        for size, interesting in [(8, lambda s: {0, 1, 2, 3, 4, 5} <= s), (40, lambda s: {1, 9, 22, 23, 30, 38} <= s)]:
            answer, calls, _ = search(list(range(size)), interesting, jobs=1)
            same, runs_kept = textbook_ddmin(list(range(size)), interesting, keep_granularity=True)
            _, runs_restart = textbook_ddmin(list(range(size)), interesting, keep_granularity=False)
            self.assertEqual(answer, same)
            self.assertEqual(len(calls), runs_kept)  # with -j 1 whittle runs exactly what a sequential ddmin runs
            self.assertLess(runs_kept, runs_restart)

    def test_every_better_candidate_is_reported_and_shrinks(self):
        _, _, better = search(list(range(64)), lambda s: 37 in s)
        sizes = [len(b) for b in better]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(sizes[-1], 1)

    def test_max_runs_stops_the_search(self):
        with self.assertRaises(Stop):
            search(list(range(64)), lambda s: {3, 60} <= s, jobs=1, max_runs=5)

    def test_max_runs_is_never_passed_with_parallel_jobs(self):
        # a round's batch is cut to the runs left, so -j 8 cannot start 8 when 5 are allowed (it did: 6 for a cap of 4)
        for jobs in (1, 4, 8):
            for cap in (1, 5, 13):
                runner = fake_runner(jobs, cap)

                def fails(candidate, runner=runner):
                    runner.processes.append(candidate)
                    return {3, 60} <= set(candidate)
                with self.subTest(jobs=jobs, cap=cap):
                    with self.assertRaises(Stop):
                        try:
                            ddmin(range(64), fails, runner, lambda _: None)
                        finally:
                            runner.pool.shutdown()
                    self.assertLessEqual(runner.run_count, cap)

    def test_an_interrupt_keeps_the_best_answer_so_far(self):
        # Ctrl-C arrives as KeyboardInterrupt in the middle of a round (here: raised by the sixth run). The runs still
        # alive are killed, and the answer is the smallest failing case found so far, already saved when found.
        runner, saved, stopped = fake_runner(jobs=1), [], []
        runner.stop_search = lambda interrupted: stopped.append(interrupted)
        runner.progress = SimpleNamespace(show=lambda status=None: None)

        def fails_on(units):
            runner.processes.append(units)
            if runner.run_count == 6:
                raise KeyboardInterrupt
            return 37 in units
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kept = reduce(runner, [each], list(range(64)), fails_on, saved.append)
        runner.pool.shutdown()
        self.assertEqual(kept, saved[-1])
        self.assertIn(37, kept)
        self.assertLess(len(kept), 64)
        self.assertEqual(stopped, [True])
        self.assertIn('stopped early', out.getvalue())

    def test_search_stays_small_when_nothing_can_go(self):
        # the worst case for the search itself: every candidate down to single units runs and passes. Before the
        # fix its own bookkeeping took 235 s and 261 MB for 4,000 units (memory grew with the square of the units,
        # time with the cube); a judge's large file that will not shrink looked hung.
        size, runner = 4000, fake_runner(jobs=4)
        fails = lambda candidate: runner.processes.append(1) or len(candidate) == size
        tracemalloc.start()
        start = time.monotonic()
        try:
            answer = ddmin(range(size), fails, runner, lambda better: None)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
            runner.pool.shutdown()
        self.assertEqual(len(answer), size)
        self.assertEqual(runner.run_count, 4 * size - 5)  # every chunk and every complement at every split, once
        self.assertLess(peak, 30_000_000)  # 2 MB measured
        self.assertLess(time.monotonic() - start, 60)  # 3 s measured (tracemalloc off)


class SignatureTest(unittest.TestCase):
    TRACE = ('Traceback (most recent call last):\n  File "{path}/run.py", line {line}, in <module>\n    main()\n'
             '  File "{path}/parse.py", line 9, in {func}\n    raise ValueError(f"bad value at {hex}")\n'
             'ValueError: bad value at {hex} ({when})\n')

    def trace(self, path='/tmp/a1', line=3, func='parse_price', hex='0x7ffe12', when='2026-12-18T18:00:01.5'):
        return self.TRACE.format(path=path, line=line, func=func, hex=hex, when=when)

    def test_same_failure_with_different_paths_numbers_and_times(self):
        one = signature(self.trace())
        two = signature(self.trace(path='C:\\Users\\x\\AppData\\Local\\Temp\\whittle-9\\123', line=77,
                                           hex='0xdeadbeef', when='2027-01-02T03:04:05.999'))
        self.assertEqual(one, two)
        self.assertEqual(one, 'ValueError: bad value at <hex> (N-N-NTN:N:N.N) in parse_price')

    def test_different_message_is_a_different_failure(self):
        self.assertNotEqual(signature(self.trace()),
                            signature(self.trace().replace('ValueError: bad value', 'ValueError: no value')))

    def test_pytest_traceback_without_function_names(self):
        # pytest prints no 'File ..., in f' lines, so the message is what tells two TypeErrors apart (pytest #15412)
        out = ('    def test_rel():\n>       approx([1.0, None], rel=1e-6)\n\nsrc/_pytest/approx.py:452: in __init__\n'
               'E   TypeError: expected value must support abs(...) when relative tolerance is used, got NoneType\n'
               'src/_pytest/approx.py:452: TypeError\nFAILED testing/test_x.py::test_rel\n')
        drift = out.replace('expected value must support abs(...) when relative tolerance is used, got NoneType',
                            'ApproxScalar.__init__() takes 1 positional argument but 5 were given')
        self.assertEqual(signature(out), 'TypeError: expected value must support abs(...) when relative '
                         'tolerance is used, got NoneType testing/test_x.py::test_rel')
        self.assertNotEqual(signature(out), signature(drift))
        source = out.replace('>       approx', '        at = approx(x)\n>       approx')  # a source line, no JS frame
        self.assertEqual(signature(source), signature(out))
        summary = out + 'FAILED testing/test_x.py::test_rel - TypeError: expected value must support abs(...) when re...\n'
        self.assertEqual(signature(summary), signature(out))  # the E line, not the summary's cut copy

    def test_quoted_values_and_module_prefix(self):
        one = signature("json.decoder.JSONDecodeError: Expecting ',' delimiter: line 1 column 9 (char 8)\n")
        two = signature('json.decoder.JSONDecodeError: Expecting "," delimiter: line 4 column 2 (char 70)\n')
        self.assertEqual(one, two)
        self.assertEqual(one, 'JSONDecodeError: Expecting <str> delimiter: line N column N (char N)')

    def test_different_innermost_function_is_a_different_failure(self):
        self.assertNotEqual(signature(self.trace()), signature(self.trace(func='load')))

    def test_javascript_stack_names_the_first_frame(self):
        js = 'TypeError: x is undefined\n    at parsePrice (/app/p.js:3:9)\n    at main (/app/m.js:1:1)\n'
        self.assertEqual(signature(js), 'TypeError: x is undefined in parsePrice')

    def test_failed_tests_are_part_of_it(self):
        out = 'FAILED tests/test_a.py::test_one - AssertionError\nFAILED tests/test_b.py::test_two\n'
        self.assertIn('tests/test_a.py::test_one', signature(out))
        self.assertIn('tests/test_b.py::test_two', signature(out))

    def test_plain_output_uses_the_last_error_line_masked(self):
        one = signature('starting\nerror: cannot open /tmp/abc/1.cfg (code 13)\nbye\n')
        two = signature('starting\nerror: cannot open /tmp/xyz/2.cfg (code 13)\nbye\n')
        self.assertEqual(one, two)
        f1 = signature('starting\nfatal failure opening /tmp/abc/1.cfg (code 13)\nbye\n')
        f2 = signature('starting\nfatal failure opening /tmp/xyz/2.cfg (code 13)\nbye\n')
        self.assertEqual(f1, f2)
        self.assertEqual(signature(''), '(no output)')

    def test_a_cut_message_says_so(self):
        long = 'ValueError: ' + 'word ' * 40 + 'end\n'
        self.assertEqual(signature(long), 'ValueError: ' + ('word ' * 40)[:120] + '...')
        self.assertEqual(signature('ValueError: short\n'), 'ValueError: short')
        self.assertTrue(signature('error: ' + 'x' * 300).endswith('x' * 193 + '...'))

    def test_a_chained_exception_names_its_cause(self):
        # held-out attack: RuntimeError('wrapper') raised from a ValueError and from a KeyError read as one failure,
        # so shrinking drifted from one cause to the other
        def chain(cause, how='The above exception was the direct cause of the following exception:'):
            return ('Traceback (most recent call last):\n  File "p.py", line 3, in <module>\n    parse()\n'
                    f'{cause}\n\n{how}\n\nTraceback (most recent call last):\n  File "p.py", line 5, in <module>\n'
                    "    raise RuntimeError('wrapper') from e\nRuntimeError: wrapper\n")
        one = signature(chain('ValueError: inner A'))
        self.assertEqual(one, 'RuntimeError: wrapper in <module> (from ValueError: inner A)')
        self.assertNotEqual(one, signature(chain("KeyError: 'inner'")))
        self.assertEqual(signature(chain('ValueError', 'During handling of the above exception, another '
                                                 'exception occurred:')), 'RuntimeError: wrapper in <module> (from ValueError)')
        self.assertEqual(signature(chain('ValueError: inner A').replace('The above', 'Above')),
                         'RuntimeError: wrapper in <module>')  # no chain line, no cause

    def test_colour_codes_are_not_part_of_it(self):
        # held-out attack: a program that colours its error printed the target as `mValueError: bug alpham`
        self.assertEqual(signature('\x1b[31mValueError: bug alpha\x1b[0m\n'), 'ValueError: bug alpha')
        self.assertEqual(signature('\x1b[1;31merror:\x1b[0m cannot open \x1b]8;;file:///a\x07a\x1b]8;;\x07\n'),
                         'error: cannot open a')

    def test_mask(self):
        self.assertEqual(mask('id 123e4567-e89b-12d3-a456-426614174000 at 0xFF in /a/b.c line 7'),
                         'id <uuid> at <hex> in <path> line N')
        self.assertEqual(mask("can't read '1, 2' or \"3, 4\""), "can't read <str> or <str>")  # an apostrophe opens nothing
        self.assertEqual(mask("it's 1 thing' now"), "it's N thing' now")  # nor with a stray quote after it
        self.assertEqual(mask("KeyError: 'tax-rate' 'unit.price' 'price2'"), "KeyError: 'tax-rate' 'unit.price' 'price2'")  # digits stay: 'col1' drifted to 'col2'
        self.assertEqual(mask("['git', '-C']"), "['git', <str>]")
        self.assertEqual(mask("KeyError: 'price' in 'tmpxu30sxln'"), "KeyError: 'price' in <str>")  # a word stays

    def test_mask_keeps_digits_in_quoted_words(self):
        self.assertEqual(mask("KeyError: 'col1'"), "KeyError: 'col1'")
        self.assertNotEqual(mask("KeyError: 'col1'"), mask("KeyError: 'col2'"))
        self.assertNotEqual(mask('KeyError: "col1"'), mask('KeyError: "col2"'))
        self.assertEqual(mask("KeyError: 'col1' at line 42"), "KeyError: 'col1' at line N")
        self.assertEqual(mask("tmpxu30sxln"), '<tmp>')
        self.assertEqual(mask("KeyError: 'tmpxu30sxln'"), 'KeyError: <str>')

    def test_mask_keeps_keys_in_any_script(self):
        # a held-out try: KeyError 'žanr' and 'šokk' both read <str>, and the shrink drifted to the other key
        for a, b in (('žanr', 'šokk'), ('цена', 'имя'), ('価格', '名前')):
            self.assertEqual(mask(f"KeyError: '{a}'"), f"KeyError: '{a}'")
            self.assertNotEqual(mask(f"KeyError: '{a}'"), mask(f"KeyError: '{b}'"))
        self.assertEqual(mask("KeyError: '9lives'"), 'KeyError: <str>')  # a digit first is a value, not a key

    def test_mask_keeps_short_spaced_quoted_keys(self):
        self.assertEqual(mask("KeyError: 'first name'"), "KeyError: 'first name'")
        self.assertNotEqual(mask("KeyError: 'first name'"), mask("KeyError: 'last name'"))
        self.assertNotEqual(mask('KeyError: "first name"'), mask('KeyError: "last name"'))
        self.assertEqual(mask("KeyError: 'user-name' 'db.host'"), "KeyError: 'user-name' 'db.host'")
        self.assertEqual(mask("ValueError: 'this quoted sentence is definitely longer than forty characters'"),
                         'ValueError: <str>')
        self.assertEqual(mask(f"KeyError: '{'a' * 20} {'b' * 19}'"), f"KeyError: '{'a' * 20} {'b' * 19}'")
        self.assertEqual(mask(f"KeyError: '{'a' * 20} {'b' * 20}'"), 'KeyError: <str>')
        self.assertEqual(mask("KeyError: 'first  name' '1 x' 'my tmpxu30sxln'"), 'KeyError: <str> <str> <str>')

    def test_mask_keeps_stray_nul_tags_in_the_input(self):
        # mask() hides kept quoted words behind '<\x00>' while masking paths and numbers; when the input already holds
        # that tag (or a longer one), it picks a longer tag so nothing in the input is lost or doubled
        plain = "before  KeyError: 'price' and 'bad, value 123' after  'col1' in /tmp/a line 42"
        tagged = "before <\x00> KeyError: 'price' and 'bad, value 123' after <\x00\x00> 'col1' in /tmp/a line 42"
        self.assertEqual(mask(plain), "before  KeyError: 'price' and <str> after  'col1' in <path> line N")
        self.assertEqual(mask(tagged),
                         "before <\x00> KeyError: 'price' and <str> after <\x00\x00> 'col1' in <path> line N")
        self.assertEqual(mask(tagged).replace('<\x00\x00>', '').replace('<\x00>', ''), mask(plain))

    def test_mask_keeps_a_stray_slot_tag_in_the_input(self):
        # the strict mask's second tag, '<\x01>' (where a copy of the input goes), had no test; an output
        # holding it keeps it as it is, and a copy of the input still reads <in>
        source = 'price col1 value'
        for tagged in ("KeyError: <\x01> 'col1' and <\x01\x01> 'zebra'", "<\x01>'col1'<\x01>"):
            whole = mask(tagged, Source(source), 2000)
            self.assertEqual(whole.count('<in>'), tagged.count("'col1'"), whole)
            self.assertEqual(whole.replace('<in>', "'col1'"), tagged, whole)
            self.assertEqual(whole.echoes, ('col1',) * tagged.count("'col1'"))
        self.assertEqual(mask("KeyError: <\x01> 'col1'"), "KeyError: <\x01> 'col1'")

    def test_the_cache_of_searched_pieces_stays_bounded_and_right(self):
        # the cache of pieces searched for in the input is emptied at 4,096 entries; no test reached it
        source = Source('alpha beta ' + ''.join(f'x{i}y' for i in range(5000)))
        for i in range(5000):
            self.assertTrue(source.holds(f'{i}y', [1]))
            self.assertLessEqual(len(source.searched), 4096)
        self.assertFalse(source.holds('nowhere', [1]))
        self.assertTrue(source.holds('alpha', [0]))  # a word of the input needs no search
        self.assertFalse(source.holds('pha b', [0]))  # a piece does, and none is left

    def test_compiler_diagnostic_takes_the_first_error_without_location(self):
        # held-out attack: clang printed the real error first and `1 error generated.` last; picking the last error
        # line made two different errors read alike and shrank repro.c to 0 bytes
        clang = ('C:\\Users\\x\\repro.c:2:9: warning: unused variable\n'
                 'C:\\Users\\x\\repro.c:3:5: error: internal compiler codegen failure\n'
                 'C:\\Users\\x\\repro.c:9:1: error: cascading noise\n'
                 '2 errors generated.\n')
        moved = 'repro.c:1:2: error: internal compiler codegen failure\n1 error generated.\n'
        self.assertEqual(signature(clang), 'error: internal compiler codegen failure')
        self.assertEqual(signature(clang), signature(moved))
        self.assertEqual(signature('a.c:4:1: fatal error: missing.h: No such file\n1 error generated.\n'),
                         'fatal error: missing.h: No such file')
        self.assertEqual(signature('src/a.py:12: error: Incompatible types\nFound 1 error in 1 file\n'),
                         'error: Incompatible types')
        rustc = ('error[E0308]: mismatched types\n  --> src/main.rs:3:14\n'
                 'error: aborting due to 1 previous error\n')
        self.assertEqual(signature(rustc), 'error[E0308]: mismatched types')
        # a plain `error:` line with no location and no code uses the last-error-line fallback, which passes over a
        # count of errors (it read the same for every error, so a shrink drifted to the easiest one)
        self.assertEqual(signature('error: first plain\nerror: aborting due to 1 previous error\n'),
                         'error: first plain')
        self.assertEqual(signature('error: aborting due to 1 previous error\n'),
                         'error: aborting due to N previous error')  # a count alone is still something
        # a Python exception still takes precedence over a compiler-style diagnostic
        mixed = 'repro.c:1:1: error: bad\nRuntimeError: wrapper failed\n'
        self.assertEqual(signature(mixed), 'RuntimeError: wrapper failed')

    def test_mask_keeps_backslash_escapes_and_masks_real_paths(self):
        # held-out attack: `\z` and `\q` both matched the path rule and became `<path>`, shrinking patterns.txt to 0 bytes
        self.assertEqual(mask(r'PatternError: bad escape \z at position 0'),
                         r'PatternError: bad escape \z at position N')
        self.assertNotEqual(mask(r'bad escape \z at position 0'), mask(r'bad escape \q at position 0'))
        for esc in (r'\x81', r'\u00e9', r'\U0001f600', r'\N{LATIN SMALL LETTER A}', r'\N{FOO}'):
            self.assertEqual(mask(f'bad escape {esc} at position 3'), f'bad escape {esc} at position N')
        self.assertNotEqual(mask(r'bad escape \x81'), mask(r'bad escape \x82'))
        for path in (r'C:\Users\x\a.py', r'C:\z', r'\\server\share\f', r'\Temp\tmp1\f.txt', r'\x\y', r'\z/a', '/tmp/x'):
            self.assertEqual(mask(f'in {path} line 7'), 'in <path> line N', path)


PY_TRACE = ('Traceback (most recent call last):\n  File "C:\\app\\balances.py", line 23, in <module>\n'
            '    validate(sys.argv[1])\n  File "C:\\app\\balances.py", line 20, in validate\n'
            '    raise NegativeBalance(f"negative balance not allowed: {{line}}")\n{said}\n')
NODE = ('C:\\app\\ledger.js:8\n    throw new Error("...");\n    ^\n\n{said}\n    at validateCsv (C:\\app\\ledger.js:8:47)\n'
        '    at Object.<anonymous> (C:\\app\\ledger.js:11:1)\n    at node:internal/main/run_main_module:33:47\n\n'
        'Node.js v24.14.0\n')
NODE_ASSERT = ('node:internal/assert/utils:77\n    throw err;\n    ^\n\nAssertionError [ERR_ASSERTION]: {said}\n'
               '    at Object.<anonymous> (C:\\app\\assert.js:4:8)\n    at node:internal/main/run_main_module:33:47 {{\n'
               "  generatedMessage: false,\n  code: 'ERR_ASSERTION',\n  actual: false,\n  expected: true,\n"
               "  operator: '=='\n}}\n\nNode.js v24.14.0\n")
NODE_CAUSE = ('Error: outer\n    at [eval]:1:11\n    ... 5 lines matching cause stack trace ...\n'
              '    at node:internal/main/eval_string:71:3 {{\n  [cause]: {cause}: inner\n      at [eval]:1:38\n}}\n')
JAVA = ('Exception in thread "main" java.lang.IllegalArgumentException: {said}\n'
        '\tat Inventory.process(Inventory.java:10)\n\tat Inventory.main(Inventory.java:15)\n')
JAVA_CAUSE = ('Exception in thread "main" java.lang.RuntimeException: load failed\n\tat App.main(App.java:9)\n'
              'Caused by: java.lang.{cause}: x\n\tat App.read(App.java:4)\n\t... 1 more\n')


class FormatsTest(unittest.TestCase):
    """Held-out tester 7 (2026-12-19): output formats whose message the signature lost, so a shrink drifted to another
    bug (most often an empty file) and said "verified". Each output here is as the real program printed it."""

    def test_an_exception_of_any_name_keeps_its_message(self):
        # NegativeBalance(Exception) and JavaScript's plain Error: the name matched no *Error/*Exception pattern
        negative = signature(PY_TRACE.format(said='NegativeBalance: negative balance not allowed: -50'))
        self.assertEqual(negative, 'NegativeBalance: negative balance not allowed: -N in validate')
        self.assertNotEqual(negative, signature(PY_TRACE.format(said='EmptyPayload: file has zero rows')))
        self.assertEqual(signature(PY_TRACE.format(said='EmptyPayload')), 'EmptyPayload in validate')
        node = signature(NODE.format(said='Error: Negative amount forbidden by ledger rule'))
        self.assertEqual(node, 'Error: Negative amount forbidden by ledger rule in validateCsv')
        self.assertNotEqual(node, signature(NODE.format(said='Error: CSV file is empty: missing header row')))
        # an ES module's stack can end in a frame with no function name (`at async node:internal/...:547:26`, Node 22.0
        # on Linux CI): a frame, not the message
        esm = ('file:///w/lib.mjs:1\nexport function parse(s) { throw new TypeError("bad number: " + s); }\n'
               '                           ^\n\nTypeError: bad number: x\n    at parse (file:///w/lib.mjs:1:34)\n'
               '    at file:///w/main.mjs:3:23\n    at ModuleJob.run (node:internal/modules/esm/module_job:271:25)\n'
               '    at async node:internal/modules/esm/loader:547:26\n'
               '    at async asyncRunEntryPointWithESMLoader (node:internal/modules/run_main:116:5)\n\nNode.js v22.0.0\n')
        self.assertEqual(signature(esm), 'TypeError: bad number: x in parse')
        csharp = 'Unhandled exception. System.InvalidOperationException: {}\n   at Program.Main(String[] args) in C:\\a\\P.cs:line 5\n'
        self.assertEqual(signature(csharp.format('Sequence contains no elements')),
                         'InvalidOperationException: Sequence contains no elements in Program.Main')
        ruby = "x.rb:3:in 'validate': {} (NegativeBalance)\n\tfrom x.rb:7:in '<main>'\n"
        self.assertNotEqual(signature(ruby.format('negative balance')), signature(ruby.format('empty file')))

    def test_java_and_node_exceptions_keep_their_messages(self):
        java = signature(JAVA.format(said='Negative inventory quantity prohibited'))
        self.assertEqual(java, 'IllegalArgumentException: Negative inventory quantity prohibited in Inventory.process')
        self.assertNotEqual(java, signature(JAVA.format(said='Empty CSV input')))
        self.assertEqual(java, signature('loading rows 1..5\n' + JAVA.format(said='Negative inventory quantity '
                                                                                    'prohibited')))  # a log line above
        # the same without `Exception in thread "main"` (whose line names the statement again): the error's own
        # name is where the message begins, and a plain line above it is not part of it
        worker = 'java.lang.IllegalStateException: load failed\n\tat App.main(App.java:9)\n'
        self.assertEqual(signature('loading rows 1..5\n' + worker), 'IllegalStateException: load failed in App.main')
        node = signature(NODE_ASSERT.format(said='Amount must be non-negative'))
        self.assertEqual(node, 'AssertionError [ERR_ASSERTION]: Amount must be non-negative in Object.<anonymous>')
        self.assertNotEqual(node, signature(NODE_ASSERT.format(said='File must not be empty')))
        self.assertEqual(signature(JAVA_CAUSE.format(cause='ArithmeticException')),
                         'RuntimeException: load failed in App.main (from ArithmeticException: x)')
        self.assertEqual(signature(NODE_CAUSE.format(cause='TypeError')), 'Error: outer (from TypeError: inner)')
        self.assertNotEqual(signature(NODE_CAUSE.format(cause='TypeError')),
                            signature(NODE_CAUSE.format(cause='RangeError')))

    def test_a_chained_cause_survives_windows_line_ends(self):
        # Python on Windows ends every line in \r\n, and the chain line (`... the following exception:`) then never
        # matched, so `RuntimeError: failed to load file` from a ZeroDivisionError and from a KeyError read the same
        chain = ('Traceback (most recent call last):\n  File "c.py", line 9, in load\n    1 / 0\n{cause}\n\n'
                 'The above exception was the direct cause of the following exception:\n\n'
                 'Traceback (most recent call last):\n  File "c.py", line 13, in load\n'
                 "    raise RuntimeError('failed to load file') from e\nRuntimeError: failed to load file\n")
        zero = signature(chain.format(cause='ZeroDivisionError: division by zero').replace('\n', '\r\n'))
        self.assertEqual(zero, 'RuntimeError: failed to load file in load (from ZeroDivisionError: division by zero)')
        self.assertNotEqual(zero, signature(chain.format(cause="KeyError: 'missing_header_key'").replace('\n', '\r\n')))

    def test_every_line_of_a_message_counts(self):
        reason = signature(PY_TRACE.format(said='ValueError: Schema validation failed:\n  - rows[15].tax must be >= 0'))
        self.assertEqual(reason, 'ValueError: Schema validation failed: - rows[N].tax must be >= N in validate')
        self.assertNotEqual(reason, signature(PY_TRACE.format(said='ValueError: Schema validation failed:\n'
                                                                           '  - document is empty')))
        self.assertEqual(signature(NODE.format(said='Error: first line\nsecond line')),
                         'Error: first line second line in validateCsv')

    def test_a_count_of_errors_is_not_the_error(self):
        # ESLint prints the error, then `✖ 1 problem (1 error, 0 warnings)`: the first error without its place wins;
        # for plain error lines, the count is passed over, and a place like `21:1` before `error` is not a count
        lint = 'C:\\app\\src.js\n  {}:1  error  {}\n\n\u2716 1 problem (1 error, 0 warnings)\n'
        found = signature(lint.format(21, 'eval can be harmful  no-eval'))
        self.assertEqual(found, 'error: eval can be harmful  no-eval')
        self.assertNotEqual(found, signature(lint.format(1, 'Empty source file  no-empty-file')))
        self.assertEqual(signature('Fatal: config broken\nFound 2 errors in 1 file\n'), 'Fatal: config broken')
        self.assertEqual(signature('src.js 21:1 error happened\n1 error found\n'), 'src.js N:N error happened')

    def test_what_a_compiler_prints_under_its_error_counts(self):
        rustc = 'error[E0308]: mismatched types\n --> {path}:12:18\n   |\n12 |     let x: i32 = 3.14;\n   |      {mark}\n\n' \
                'error: aborting due to 1 previous error\n'
        floating = signature(rustc.format(path='/t/a.rs', mark='^^^^ expected `i32`, found floating-point number'))
        self.assertEqual(floating, 'error[E0308]: mismatched types expected `i32`, found floating-point number')
        empty = ('error[E0308]: mismatched types\n --> /t/a.rs:1:1\n  |\n  = note: expected `main`, found empty crate\n\n'
                 'error: aborting due to 1 previous error\n')
        self.assertNotEqual(floating, signature(empty))
        gcc = 'repro.c:3:5: error: x undeclared\n    3 |     {line}\n      |     ^\n1 error generated.\n'
        self.assertEqual(signature(gcc.format(line='x = 1;')), 'error: x undeclared')  # the copied source line
        self.assertEqual(signature(gcc.format(line='x=1;')), 'error: x undeclared')    # shrinks with the input

    def test_a_message_under_a_line_that_ends_in_a_colon_counts(self):
        panic = ("thread 'main' panicked at src/main.rs:2:5:\n{}\n"
                 'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n')
        bounds = signature(panic.format('index out of bounds: the len is 3 but the index is 5'))
        self.assertIn('index out of bounds', bounds)
        self.assertNotEqual(bounds, signature(panic.format('attempt to divide by zero')))
        # a plain error line (Rust's panic reads the message itself): the message under the colon is at the
        # margin, so only the colon keeps it — without it the signature would say only `ERROR: deploy aborted`
        deploy = 'ERROR: deploy aborted:\nfailed to apply migration 0042: relation "orders" does not exist\n'
        self.assertIn('failed to apply migration', signature(deploy))

    def test_an_exit_status_in_a_message_is_kept(self):
        called = ("subprocess.CalledProcessError: Command '['C:\\\\py\\\\python.exe', 'tool.py', 'C:\\\\t\\\\1\\\\ice.txt']' "
                  'returned non-zero exit status {}.\n')
        crash = signature(called.format(99))
        self.assertEqual(crash, "CalledProcessError: Command '[<str>, 'tool.py', <str>]' returned non-zero exit status 99.")
        self.assertNotEqual(crash, signature(called.format(2)))
        self.assertEqual(mask('exit code 3 after 12 s, errno 13, signal 11'), 'exit code 3 after N s, errno 13, signal 11')

    def test_ids_without_0x_do_not_split_a_failure(self):
        ids = {signature(f'RuntimeError: trace {i} failed\n') for i in ('d4c3cd8c91a0', '9f1e22ab03c4', '123456789012')}
        self.assertEqual(ids, {'RuntimeError: trace N failed'})
        self.assertEqual(mask('commit e3c1732, see deadbeef'), 'commit N, see deadbeef')  # no digit: a word

    def test_curly_quotes_and_backticks_are_quoted_values(self):
        payload = 'hello ' * 10 + 'BAD'
        for start, end in ('\u2018\u2019', '\u201c\u201d', '``', '\u00ab\u00bb'):
            self.assertEqual(mask(f'unexpected token {start}{payload}{end} in input'), 'unexpected token <str> in input')
            self.assertEqual(mask(f'expected {start}i32{end}'), f'expected {start}i32{end}')  # a short one stays

    def test_other_languages_and_tools_keep_their_message(self):
        # beyond the tester's cases: each pair is two bugs, and the second line of a pair names the first bug again
        # with its paths, places and ids changed
        pairs = [
            ('E       mypkg.NegativeBalance: negative balance\n\ntests/t.py:5: NegativeBalance\nFAILED tests/t.py::test_x\n',
             'E       mypkg.EmptyPayload: zero rows\n\ntests/t.py:5: EmptyPayload\nFAILED tests/t.py::test_x\n',
             'E       mypkg.NegativeBalance: negative balance\n\ntests/t.py:9: NegativeBalance\nFAILED tests/t.py::test_x\n'),
            ('PHP Fatal error:  Uncaught InvalidArgumentException: Negative qty in /app/x.php:5\nStack trace:\n#0 {main}\n',
             'PHP Fatal error:  Uncaught InvalidArgumentException: Empty input in /app/x.php:3\nStack trace:\n#0 {main}\n',
             'PHP Fatal error:  Uncaught InvalidArgumentException: Negative qty in /tmp/q/x.php:7\nStack trace:\n#0 {main}\n'),
            ('Unhandled exception. System.InvalidOperationException: load failed\n ---> System.FormatException: bad\n'
             '   at P.Parse() in C:\\a\\P.cs:line 3\n   --- End of inner exception stack trace ---\n   at P.Main()\n',
             'Unhandled exception. System.InvalidOperationException: load failed\n ---> System.IO.IOException: gone\n'
             '   at P.Parse() in C:\\a\\P.cs:line 5\n   --- End of inner exception stack trace ---\n   at P.Main()\n',
             'Unhandled exception. System.InvalidOperationException: load failed\n ---> System.FormatException: bad\n'
             '   at P.Parse() in D:\\b\\P.cs:line 4\n   --- End of inner exception stack trace ---\n   at P.Main()\n'),
            ('** (ArithmeticError) bad argument in arithmetic expression\n    x.exs:3: (file)\n',
             '** (ArithmeticError) division by zero\n    x.exs:3: (file)\n',
             '** (ArithmeticError) bad argument in arithmetic expression\n    x.exs:8: (file)\n'),
            ('==1234==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x602000000014\n==1234==ABORTING\n',
             '==1234==ERROR: AddressSanitizer: SEGV on unknown address 0x000000000000\n==1234==ABORTING\n',
             '==99==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x60200000ff14\n==99==ABORTING\n'),
            ('fatal: helper failed rc=99\n', 'fatal: helper failed rc=2\n', 'fatal: helper failed rc=99\n'),
            ('Error: upstream failed req_8f3a2b1c9d\n', 'Error: upstream refused\n', 'Error: upstream failed req_1a2b3c4d5e\n'),
            ('repro.c:3:5: Fehler: interner Compilerfehler\n1 Fehler generiert.\n',
             'repro.c:1:1: Fehler: erwartete Deklaration\n1 Fehler generiert.\n',
             'repro.c:9:2: Fehler: interner Compilerfehler\n1 Fehler generiert.\n'),
            ('panic: runtime error: index out of range [5] with length 3\n\ngoroutine 1 [running]:\nmain.main()\n',
             'panic: open data.txt: no such file or directory\n\ngoroutine 1 [running]:\nmain.main()\n',
             'panic: runtime error: index out of range [7] with length 2\n\ngoroutine 1 [running]:\nmain.main()\n'),
            # a `--- ... ---` line between a program's frames (a log banner between two `at` frames) is a line
            # between frames, not the statement of the frames under it
            ('System.InvalidOperationException: load failed\n   at P.Parse() in C:\\a\\P.cs:line 3\n'
             '   --- checking 3 sections ---\n   at P.Main() in C:\\a\\P.cs:line 7\n',
             'System.InvalidOperationException: save failed\n   at P.Parse() in C:\\a\\P.cs:line 3\n'
             '   --- checking 3 sections ---\n   at P.Main() in C:\\a\\P.cs:line 7\n',
             'System.InvalidOperationException: load failed\n   at P.Parse() in D:\\b\\P.cs:line 4\n'
             '   --- checking 3 sections ---\n   at P.Main() in D:\\b\\P.cs:line 8\n'),
            # an exception named mid-line (caught and printed with a word before it), no frames
            ('Could not finish: KeyError: missing price at row 3\n',
             'Could not finish: KeyError: missing count at row 3\n',
             'Could not finish: KeyError: missing price at row 9\n'),
        ]
        for one, other, again in pairs:
            self.assertNotEqual(signature(one), signature(other), one)
            self.assertEqual(signature(one), signature(again), one)

    def test_output_in_the_windows_code_page_is_read(self):
        # Python on Windows writes to a pipe in cp1252: ‘ arrived as byte 0x91, U+FFFD in UTF-8, and no longer paired
        self.assertEqual(decoded('\u2018caf\u00e9\u2019'.encode()), '\u2018caf\u00e9\u2019')
        with mock.patch.object(locale, 'getpreferredencoding', return_value='cp1252'):  # as on Windows
            self.assertEqual(decoded(b'\x91x\x92'), '\u2018x\u2019')

    def test_a_utf8_output_cut_inside_a_character_is_still_utf8(self):
        # past 128 KB the first and last 64 KB are read; a cut inside a Cyrillic letter made that part fail as UTF-8,
        # and on Windows the whole part was read as cp1252: one failure, two fingerprints as the output's size moved
        trace = 'Traceback (most recent call last):\n  File "x.py", line 3, in load\nValueError: неверная цена в строке\n'
        found = set()
        for pad in range(4):  # the last 64 KB start inside a letter or not; then the first 64 KB end inside one or not
            for output in ('ж' * 70000 + 'a' * pad + '\n' + trace, 'a' * pad + '\nValueError: неверная цена в строке\n'
                           + 'ж' * 70000):
                with tempfile.TemporaryFile() as out:
                    out.write(output.encode())
                    with mock.patch.object(locale, 'getpreferredencoding', return_value='cp1252'):
                        found.add(signature(head_and_tail(out)).replace(' in load', ''))
        self.assertEqual(found, {'ValueError: неверная цена в строке'})

    def test_an_indented_log_line_is_not_a_stack_frame(self):
        # `  --- checking 3 sections ---` and `    ... done` read as lines between frames, so the line above them was
        # taken for the error and the real one under them never looked at: a shrink kept another bug, "verified"
        report = 'Import report\n  --- checking 3 sections ---\n{}\n'
        self.assertEqual(signature(report.format('fatal: negative timeout not allowed')),
                         'fatal: negative timeout not allowed')
        self.assertNotEqual(signature(report.format('fatal: negative timeout not allowed')),
                            signature(report.format('fatal: config value missing for key timeout')))
        self.assertEqual(signature('job\n    ... done\nfatal: disk full\n'), 'fatal: disk full')
        self.assertEqual(signature(JAVA_CAUSE.format(cause='ArithmeticException')),  # under a frame: still one
                         'RuntimeException: load failed in App.main (from ArithmeticException: x)')

    def test_what_python_prints_after_its_message_is_not_part_of_it(self):
        # an atexit handler printed `cleanup: released lock of job <6 random letters>` under the traceback, which ran
        # on to the next blank line: a stable failure read as flaky, and whittle refused it
        after = [signature(PY_TRACE.format(said='ValueError: negative amount\ncleanup: released lock of job ' + job))
                 for job in ('kbcebq', 'qwerty')] + [signature(PY_TRACE.format(said='ValueError: negative amount\n'
                                                                                      'make: *** [Makefile:3: all] Error 1'))]
        self.assertEqual(set(after), {'ValueError: negative amount in validate'})
        pydantic = 'ValidationError: 1 validation error for Model\n{}\n  Input should be a valid integer\n'
        self.assertNotEqual(signature(PY_TRACE.format(said=pydantic.format('price'))),  # a line heading
                            signature(PY_TRACE.format(said=pydantic.format('count'))))  # indented ones goes on
        self.assertEqual(signature(PY_TRACE.format(said='ValueError: bad rows:\nrow 3')),
                         'ValueError: bad rows: row N in validate')  # after a colon too

    def test_a_long_run_of_blanks_takes_no_time(self):
        # `Name: x` then 130,000 spaces took 80 s per fingerprint, in whittle's own process, which no --timeout stops
        # (a compiler's `file:line: error: x` line too: 75 s at 130,000 spaces)
        for text, name in (('log x ValueError: a' + ' ' * 40000 + 'b\n', 'ValueError:'),
                           ('ValueError: a' + ' ' * 40000 + 'b\n', 'ValueError:'),
                           ('a.c:1:1: error: a' + ' ' * 40000 + 'b\n', 'error:')):
            start = time.process_time()
            self.assertEqual(signature(text).split()[:2], [name, 'a'])
            strict(text, 'b')
            self.assertLess(time.process_time() - start, 1)

    def test_many_quoted_values_take_no_time(self):
        # `{"a": ` 8,000 times (a deep JSON object in a message) took 75 s per mask, in whittle's own process: the
        # words that name a missing key were looked for in all the text before each quoted value (4,000: 19 s)
        for text in ('KeyError: ' + '{"a": ' * 3000, 'Error: ' + "'a' " * 6000, "KeyError: 'k' " * 3000):
            start = time.process_time()
            mask(text), mask(text, key_error=True), mask(text, Source('a k'), 2000), signature(text)
            self.assertLess(time.process_time() - start, 2, text[:20])
        # still read as before: a missing key past 40 characters stays after the words that name it, with quoted values
        # before them; a quoted value right after another one is no missing key
        long_key = "'long key name with spaces in it, past forty characters'"
        self.assertEqual(mask(f'"x" "y" KeyError: \'k\' key not found: {long_key}'),
                         f'"x" "y" KeyError: \'k\' key not found: {long_key}')
        self.assertEqual(mask(f"key not found: 'a' {long_key}"), "key not found: 'a' <str>")

    def test_mask_keeps_spaced_keys_with_digits(self):
        # quoted keys with both a space and a digit token ('item 1' vs 'item 2') became <str> in signature() and
        # collapsed to 'item N' in strict() when uncopied
        for a, b in (('item 1', 'item 2'), ('row 10', 'row 20'), ('café 1', 'café 2')):
            self.assertEqual(mask(f"KeyError: '{a}'"), f"KeyError: '{a}'")
            self.assertNotEqual(mask(f"KeyError: '{a}'"), mask(f"KeyError: '{b}'"))
            self.assertEqual(strict(f"KeyError: '{a}'\n", ''), f"KeyError: '{a}'")
            self.assertNotEqual(strict(f"KeyError: '{a}'\n", ''), strict(f"KeyError: '{b}'\n", ''))
        self.assertEqual(mask("KeyError: '1 item' 'first  name'"), 'KeyError: <str> <str>')

    def test_output_that_is_not_utf8_keeps_its_bytes_apart(self):
        # on Linux the fallback code page is UTF-8 too, and every byte it cannot read became U+FFFD:
        # `caf\xe9` and `caf\xe8` (Latin-1) were one failure
        with mock.patch.object(locale, 'getpreferredencoding', lambda *_: 'UTF-8'):
            one, other = decoded(b'Error: bad value caf\xe9\n'), decoded(b'Error: bad value caf\xe8\n')
        self.assertNotEqual(signature(one), signature(other))
        self.assertEqual(signature(one), 'Error: bad value caf\\xe9')

    def test_an_escape_before_a_path_keeps_two_failures_apart(self):
        # another build masked `\x81\foo` whole as a path: `\x81` and `\x82` then read alike, and
        # two bugs became one, the worst outcome. Here the escape stays and only the path after it is masked.
        self.assertEqual(mask(r'in \x81\foo now'), r'in \x81<path> now')
        self.assertNotEqual(signature(r'ValueError: bad byte \x81\foo'), signature(r'ValueError: bad byte \x82\foo'))
        self.assertEqual(signature(r'ValueError: bad byte \x81\foo'), signature(r'ValueError: bad byte \x81\bar'))

    def test_an_input_quoted_through_json_escapes_is_one_quoted_value(self):
        # JSON.stringify(raw) and json.dumps(raw) escape every " of a JSON input as \"; the quote ended at
        # the first one and the keys stayed in the fingerprint (5f78182 stalled at 72 of 93 bytes)
        raw = '{"alpha": "hello world", "culprit": "BAD"}'
        for said in ('Error: Rejected payload: ' + json.dumps(raw), "ValueError: Rejected payload: " + json.dumps(raw)):
            self.assertEqual(mask(said).split(': ', 1)[1], 'Rejected payload: <str>')
            self.assertTrue(whole_alike(strict(said + '\n', raw), strict(said.split('"')[0] + '"BAD"\n', raw)))

    def test_mask_keeps_octal_consecutive_and_punctuation_escapes(self):
        # octal escapes (\777, \033, \0), consecutive escapes (\x81\x82), punctuation escapes (\\, \*), and escapes
        # before word characters (\u00e9clair) became <path> (or had octal digits masked to N)
        for esc in (r'\777', r'\444', r'\033', r'\0', r'\x81\x82', r'\033\034', r'\\', r'\*', r'\+', r'\u00e9clair'):
            self.assertEqual(mask(f'bad escape {esc} at position 0'), f'bad escape {esc} at position N', esc)
            self.assertEqual(strict(f'bad escape {esc} at position 0\n', ''), f'bad escape {esc} at position N', esc)
        self.assertNotEqual(signature(r're.PatternError: octal escape value \777 outside of range 0-0o377 at position 0'),
                            signature(r're.PatternError: octal escape value \444 outside of range 0-0o377 at position 0'))
        self.assertNotEqual(mask(r'bad sequence \x81\x82 in stream'), mask(r'bad sequence \x91\x92 in stream'))
        for path in (r'C:\Users\x\a.py', r'C:\z', r'\\server\share\f', r'\Temp\tmp1\f.txt', r'\x\y', r'\z/a', r'\.env', r'\.git\config', '/tmp/x'):
            self.assertEqual(mask(f'in {path} line 7'), 'in <path> line N', path)

    def test_mask_handles_escaped_quotes_in_quoted_values(self):
        # Python's repr(t) escapes inner single quotes as \' when t holds both ' and "; QUOTED stopped early and left
        # the prefix unmasked
        payload = 'x' * 50 + "'" + 'BAD' + '"' + 'y' * 50
        msg = f'ValueError: bad payload: {payload!r}\n'
        self.assertEqual(signature(msg), 'ValueError: bad payload: <str>')
        self.assertEqual(strict(msg, payload), 'ValueError: bad payload: <in>')
        self.assertTrue(whole_alike(strict(msg, payload), strict("ValueError: bad payload: 'BAD'\n", payload)))
        start = time.process_time()
        mask("'" + r"\'a" * 10000)
        self.assertLess(time.process_time() - start, 0.5)

    def test_relative_paths_that_change_first_folder_stay_one_failure(self):
        # relative paths whose leading folder changes per run (work_a/sub/f vs work_b/sub/f; build_a\out vs build_b\out)
        # left the first segment unmasked and split a stable failure
        self.assertEqual(mask('cannot read work_a/sub/file.dat'), 'cannot read <path>')
        self.assertEqual(mask('cannot read work_b/sub/file.dat'), 'cannot read <path>')
        self.assertEqual(mask('cannot read work_a/file.dat'), 'cannot read <path>')
        self.assertEqual(mask('cannot read ./work_a/out'), 'cannot read <path>')
        self.assertEqual(mask('cannot read ../work_b/out'), 'cannot read <path>')
        self.assertEqual(mask(r'cannot read build_a\out'), 'cannot read <path>')
        self.assertEqual(mask(r'cannot read build_b\out\file.obj'), 'cannot read <path>')
        self.assertNotEqual(mask('expected int/float'), mask('expected str/bytes'))
        self.assertNotEqual(mask('mode read/write'), mask('mode open/close'))
        self.assertEqual(mask('1 / 0'), 'N / N')
        self.assertEqual(mask(r'foo\u00e9clair'), r'foo\u00e9clair')
        start = time.process_time()
        mask('.' * 20000 + ' ' + '-' * 20000)
        self.assertLess(time.process_time() - start, 0.5)

    def test_a_linter_takes_the_first_error_without_its_place(self):
        # ESLint stylish output with two errors fell back to error_lines(), taking the LAST error with N:N
        eslint = ('C:\\app\\app.js\n'
                  '  1:1  warning  unused var  no-unused-vars\n'
                  '  2:1  error  eval can be harmful  no-eval\n'
                  "  4:1  error  Unexpected 'debugger' statement  no-debugger\n\n"
                  '\u2716 3 problems (2 errors, 1 warning)\n')
        moved = ('app.js\n'
                 '  9:5  error  eval can be harmful  no-eval\n'
                 '  12:1  warning  unused var  no-unused-vars\n\n'
                 '\u2716 2 problems (1 error, 1 warning)\n')
        self.assertEqual(signature(eslint), 'error: eval can be harmful  no-eval')
        self.assertEqual(signature(eslint), signature(moved))
        start = time.process_time()
        self.assertEqual(signature('  1:1  error  a' + ' ' * 40000 + 'b\n').split()[:2], ['error:', 'a'])
        self.assertLess(time.process_time() - start, 1)

    def test_an_elixir_custom_exception_keeps_its_message(self):
        # Elixir custom exceptions (** (NegativeBalance) ... with indented file.exs:line: frames) lost both name and
        # message and collapsed to the last frame line
        neg = ('** (NegativeBalance) negative balance not allowed: -50\n'
               '    balances.exs:8: Balances.validate/1\n'
               '    balances.exs:12: (file)\n')
        empty = ('** (EmptyPayload) file has zero rows\n'
                 '    balances.exs:5: Balances.validate/1\n'
                 '    balances.exs:12: (file)\n')
        self.assertEqual(signature(neg), 'NegativeBalance: negative balance not allowed: -N in Balances.validate/1')
        self.assertNotEqual(signature(neg), signature(empty))
        self.assertEqual(signature('** (MyApp.NegativeBalance) bad -1\n    (my_app 0.1.0) lib/b.ex:8: Balances.validate/1\n'),
                         'NegativeBalance: bad -N in Balances.validate/1')
        self.assertEqual(signature('** (NegativeBalance) no frames here\n'), 'NegativeBalance: no frames here')
        self.assertEqual(signature('** (EmptyPayload)\n    balances.exs:5: Balances.validate/1\n'),
                         'EmptyPayload in Balances.validate/1')

    def test_a_python_message_with_a_blank_line_keeps_its_detail(self):
        # a blank line inside a Python exception message cut off the reason below it in both signature() and strict()
        fee = PY_TRACE.format(said='ValueError: Schema validation failed:\n\n  - items[1].fee must be >= 0')
        empty = PY_TRACE.format(said='ValueError: Schema validation failed:\n\n  - document is empty')
        self.assertEqual(signature(fee), 'ValueError: Schema validation failed: - items[N].fee must be >= N in validate')
        self.assertNotEqual(signature(fee), signature(empty))
        self.assertNotEqual(strict(fee, ''), strict(empty, ''))
        self.assertIn('detail', signature(PY_TRACE.format(said='ValueError: Schema failed\n\n  - detail')))
        self.assertIn('row N', signature(PY_TRACE.format(said='ValueError: bad rows:\n\nrow 3')))
        # what a test runner prints after the traceback, under a rule or a heading, stays out
        self.assertEqual(signature(PY_TRACE.format(said='ValueError: bad:\n\n------\nRan 1 test')),
                         'ValueError: bad: in validate')

    def test_a_python_message_runs_on_past_a_blank_line_in_any_wording(self):
        # `Invalid configuration`, a blank line, `port: must be positive` at the margin; the message
        # stopped at the blank line, and a shrink ended at 0 bytes failing with `host: missing`, "verified". Text after
        # a blank line is the message's in any wording (no colon, no key, more paragraphs, more lines); taking in too
        # much can only make whittle stricter, too little made two bugs one. Another build kept 'later output' out.
        for said, other in (('ConfigError: Invalid configuration\n\nport: must be positive',
                             'ConfigError: Invalid configuration\n\nhost: missing'),
                            ('ValueError: rejected\n\nthe port is below one', 'ValueError: rejected\n\nthe host is missing'),
                            ('ValueError: rejected\n\nsee below\n\nport', 'ValueError: rejected\n\nsee below\n\nhost'),
                            ('ValueError: rejected\n\nline one\nport too low', 'ValueError: rejected\n\nline one\nhost unset'),
                            ('ValueError: x\n\nlater output\n  under a heading', 'ValueError: x\n\nlater output\n  under b'),
                            ('ValueError: x\n\nlater output at the margin', 'ValueError: x')):
            for text in (said, said + '\n\n----------\nRan 1 test in 0.001s\n\nFAILED (errors=1)'):
                self.assertNotEqual(signature(PY_TRACE.format(said=text)),
                                    signature(PY_TRACE.format(said=other)), text)
                self.assertNotEqual(strict(PY_TRACE.format(said=text), ''),
                                    strict(PY_TRACE.format(said=other), ''), text)
        self.assertEqual(signature(PY_TRACE.format(said='ConfigError: Invalid configuration\n\nport: must be positive')),
                         'ConfigError: Invalid configuration port: must be positive in validate')
        for after in ('\n\n=========== short test summary info ===========\nFAILED t.py::a - ConfigError: x',
                      '\n\n___________ test_b ___________\n', '\n\nTraceback (most recent call last):\n  File "x"\nKeyError: 1'):
            self.assertNotIn('summary', signature(PY_TRACE.format(said='ConfigError: x\n\nport') + after))
            self.assertNotIn('test_b', signature(PY_TRACE.format(said='ConfigError: x\n\nport') + after))
        start = time.process_time()  # a long output after the blank line costs no time: MESSAGE_TAIL of it is read
        long = PY_TRACE.format(said='ValueError: x\n\n' + 'y 1234 /tmp/a.txt\n' * 20000)
        self.assertTrue(signature(long).startswith('ValueError: x y N <path> y N <path>'))
        strict(long, '')
        self.assertLess(time.process_time() - start, 4)  # 0.4 s on a laptop, 1.06 s on an Intel Mac runner
        self.assertLess(sum(len(line) for line in failure(long)[0]), MESSAGE_TAIL + 100)
        for runner in ('\n\nFAILED t.py::test_a - ConfigError: x', '\n\nFAIL: test_a (t.Case)\n'):  # no rule above
            self.assertNotIn('FAIL', signature(PY_TRACE.format(said='ConfigError: x\n\nport') + runner))
        # what the program prints right under the message, with no blank line, is still not part of it
        self.assertEqual(signature(PY_TRACE.format(said='ValueError: negative amount\ncleanup: released lock of job abcdef')),
                         'ValueError: negative amount in validate')

    def test_a_message_over_a_blank_line_counts_in_other_languages(self):
        # the k7 class in the languages whose stack comes under the message: the paragraph next to the frames was the
        # whole message, so two errors that differ only above the blank line were one; pytest's E lines and PHP's
        # Uncaught too
        def pair(form, one, other):
            self.assertNotEqual(signature(form(one)), signature(form(other)), form(one))
            self.assertNotEqual(strict(form(one), ''), strict(form(other), ''), form(one))
        node = lambda said: NODE.format(said=said)
        java = lambda said: JAVA.format(said=said)
        csharp = lambda said: f'Unhandled exception. System.InvalidOperationException: {said}\n   at Program.Check(String t) in /x/Program.cs:line 5\n'
        elixir = lambda said: f'** (RuntimeError) {said}\n    balances.exs:8: Balances.validate/1\n'
        ruby = lambda said: f"x.rb:2:in 'check': {said.replace(chr(10), ' (RuntimeError)' + chr(10), 1)}\n\tfrom x.rb:5:in '<main>'\n"
        pytest = lambda said: ('    def test_a():\n>       check()\n\n' + '\n'.join('E       ' + line for line in said.split('\n'))
                               + '\n\ntest_a.py:3: ValueError\n==== short test summary info ====\nFAILED test_a.py::test_a - x\n')
        php = lambda said: f'PHP Fatal error:  Uncaught InvalidArgumentException: {said} in /x.php:3\nStack trace:\n#0 /x.php(5): check()\n#1 {{main}}\n  thrown in /x.php on line 3\n'
        for form in (node, java, csharp, elixir, ruby):
            pair(form, 'Error: port invalid\n\nsee the docs' if form is node else 'port invalid\n\nsee the docs',
                 'Error: host invalid\n\nsee the docs' if form is node else 'host invalid\n\nsee the docs')
            pair(form, 'Error: Invalid configuration\n\nPort: must be positive' if form is node else 'Invalid configuration\n\nPort: must be positive',
                 'Error: Invalid configuration\n\nHost: missing' if form is node else 'Invalid configuration\n\nHost: missing')
        self.assertEqual(signature(node('Error: Invalid configuration\n\nport: must be positive')),
                         'Error: Invalid configuration port: must be positive in validateCsv')
        self.assertEqual(signature(java('Invalid configuration\n\nport: must be positive')),
                         'IllegalArgumentException: Invalid configuration port: must be positive in Inventory.process')
        pair(pytest, 'ValueError: Invalid configuration\n\nport: must be positive', 'ValueError: Invalid configuration\n\nhost: missing')
        pair(pytest, 'ValueError: Invalid configuration\n\nPort: must be positive', 'ValueError: Invalid configuration\n\nHost: missing')
        self.assertEqual(signature(pytest('ValueError: Invalid configuration\n\nPort: must be positive')),
                         'ValueError: Invalid configuration Port: must be positive test_a.py::test_a')
        pair(php, 'Invalid configuration\n\nport: must be positive', 'Invalid configuration\n\nhost: missing')
        # a log line above, past a blank line, is not taken for the message of an error named as one, even when it
        # names an error itself; nor is Node's copy of the source line above the ^ (the program's text)
        for log in ('Note: loading config', 'Error: retrying'):
            self.assertEqual(signature(NODE.format(said='TypeError: x is not a function').replace(
                'C:\\app\\ledger.js:8\n    throw new Error("...");\n    ^\n\n', log + '\n\n')),
                'TypeError: x is not a function in validateCsv')
        thrown = NODE.format(said='port invalid\n\nsee the docs').replace('throw new Error("...");',
                                                                             'console.log("TypeError: " + x); throw x;')
        self.assertEqual(signature(thrown), 'see the docs in validateCsv')


class StrictTest(unittest.TestCase):
    """The strict fingerprint, which an answer must match too before it is called verified, and the rules around it."""

    def outcome(self, text, source, code=1):
        found = Outcome(f'exit {code}: {signature(text)}')
        full = strict(text, source)
        found.full = Whole(f'exit {code}: {full}', full.echoes)
        return found

    def test_with_no_whole_error_only_the_very_same_fingerprint_will_do(self):
        # same()'s <str> takes any quoted text; with no whole error to check behind it, it may not
        # (the line check now catches the CLI case, so this asks for it directly)
        target, other = Outcome("exit 1: KeyError: <str>"), Outcome("exit 1: KeyError: 'x'")
        self.assertTrue(same(target, other))
        self.assertIsNone(target.full)
        self.assertFalse(same_in_full(target, other))
        self.assertTrue(same_in_full(target, Outcome("exit 1: KeyError: <str>")))

    def test_strict_keeps_what_the_signature_cuts(self):
        # non-key quoted values of 46 characters read `<str>` both; a 0-byte answer failed on the other, "verified"
        source = 'n1=1\nalpha_' + 'k' * 40 + '=1\n'
        beta, alpha = "ValueError: bad entry 'beta_{}'\n".format('k' * 40), "ValueError: bad entry 'alpha_{}'\n".format('k' * 40)
        self.assertEqual(signature(beta), signature(alpha))
        self.assertEqual(strict(beta, source), "ValueError: bad entry 'beta_{}'".format('k' * 40))
        self.assertEqual(strict(alpha, source), 'ValueError: bad entry <in>')  # copied from the input
        long = 'ValueError: ' + 'word ' * 30
        self.assertEqual(signature(long + 'one\n'), signature(long + 'two\n'))  # past 120 characters
        self.assertNotEqual(strict(long + 'one\n', ''), strict(long + 'two\n', ''))
        chain = ('Traceback (most recent call last):\n  File "p.py", line 1, in f\n{}\n\n'
                 'During handling of the above exception, another exception occurred:\n\n')
        three = chain.format('KeyError: 1') + chain.format('{}') + 'Traceback (most recent call last):\n' \
            '  File "p.py", line 5, in g\nRuntimeError: outer\n'
        self.assertEqual(signature(three.format('OSError: a')), signature(three.format('OSError: b')))
        self.assertEqual(strict(three.format('OSError: a'), ''),
                         'RuntimeError: outer in g (from OSError: a) (from KeyError: N)')  # every link, nearest first

    def test_strict_masks_text_copied_from_the_input(self):
        source = 'a' * 50 + 'BAD' + 'b' * 50
        self.assertEqual(strict(f"ValueError: invalid payload '{source}'\n", source),
                         strict("ValueError: invalid payload 'BAD'\n", source))
        self.assertEqual(strict("ValueError: bad payload: 'tok tok\\nTRIGGER\\n'\n", 'tok tok\nTRIGGER\n'),
                         'ValueError: bad payload: <in>')  # repr's escapes are undone first
        self.assertEqual(strict("ValueError: no 'GOOD' in C:\\t\\x.txt at 12:30\n", 'BAD'),
                         "ValueError: no 'GOOD' in <path> at N:N")  # not copied: stays; paths and numbers do not
        self.assertEqual(strict('error: exit status 99\n', ''), 'error: exit status 99')
        words = 'hello ' * 20 + 'BAD world'
        self.assertEqual(strict(f'ValueError: bad input: {words} (line 3)\n', words),
                         'ValueError: bad input: <in> (line N)')  # unquoted, word by word: one copy
        self.assertEqual(strict('ValueError: bad input: BAD (line 1)\n', words), 'ValueError: bad input: <in> (line N)')

    def test_same_lets_a_long_quoted_value_shrink(self):
        # an echo of 41 characters or more read <str>, of 40 or fewer a key: the shrink stopped at 41 bytes
        target = 'exit 1: ValueError: invalid payload <str> in <module>'
        self.assertTrue(same(target, "exit 1: ValueError: invalid payload 'BAD' in <module>"))
        self.assertTrue(same(target, target))
        self.assertFalse(same(target, 'exit 1: ValueError: invalid payload in <module>'))
        self.assertFalse(same("exit 1: KeyError: 'price' in total", "exit 1: KeyError: 'name' in total"))

    def test_the_check_searches_again_only_when_each_run_differs_in_full_alone(self):
        source = 'alpha_' + 'k' * 40 + '=1'
        target = self.outcome("ValueError: bad entry 'beta_{}'\n".format('k' * 40), source)
        drifted = self.outcome("ValueError: bad entry 'alpha_{}'\n".format('k' * 40), source)
        self.assertIs(fails_otherwise(target, [target, drifted, target]), drifted)
        self.assertIsNone(fails_otherwise(target, [target, target]))  # verified
        self.assertIsNone(fails_otherwise(target, [drifted, 'pass']))  # flaky: no second search
        self.assertTrue(same_in_full(target, target))
        self.assertFalse(same_in_full(target, drifted))
        self.assertIn('original: exit 1: ValueError', two_errors(target, drifted))


    def test_a_copy_of_the_input_must_be_what_is_left_of_the_targets(self):
        # both values in the input (case 8 with the other named once; any diff of code names them): both read <in>,
        # and an answer failing on the other was verified, in shrink and in diff
        key = 'k' * 40
        source = f'n1=1\nalpha_{key}=1\nsee=beta_{key}\n'
        target = self.outcome(f"ValueError: bad entry 'beta_{key}'\n", source)
        self.assertEqual(target.full, 'exit 1: ValueError: bad entry <in>')
        self.assertFalse(same_in_full(target, self.outcome(f"ValueError: bad entry 'alpha_{key}'\n", source)))
        self.assertTrue(same_in_full(target, self.outcome(f"ValueError: bad entry 'beta_{key}'\n", source)))
        echo = 'a' * 50 + 'BAD' + 'b' * 50  # an echo that shrank with the input still matches, quoted or not
        quoted = self.outcome(f"ValueError: invalid payload '{echo}'\n", echo)
        self.assertTrue(same_in_full(quoted, self.outcome("ValueError: invalid payload 'aBADb'\n", echo)))
        self.assertFalse(same_in_full(quoted, self.outcome("ValueError: invalid payload 'DAB'\n", echo)))
        words = 'one two BAD three'  # unquoted (the signature keeps 120 characters of it; this check, all)
        self.assertTrue(whole_alike(strict(f'ValueError: at {words}; here\n', words),
                                            strict('ValueError: at one BAD; here\n', words)))
        self.assertFalse(whole_alike(strict(f'ValueError: at {words}; here\n', words),
                                             strict('ValueError: at three one; here\n', words)))
        code = "try:\n    f()\nexcept (TypeError, ValueError):\n    pass\n"  # an exception's name in the code
        self.assertFalse(whole_alike(strict('TypeError: bad\n', code), strict('ValueError: bad\n', code)))

    def test_a_big_input_and_a_long_message_stay_quick(self):
        # each word of a message was searched for in the whole input: 3,000 new words on 20 MB took 60 s per run;
        # and a cache of every quoted value (up to 64 KB each) held 240 MB after 4,096 runs
        letters = 'abcdefghijklm'
        source = Source(''.join(letters[i * 7 % 13] for i in range(4_000_000)))  # 4 MB, one word
        new = ' '.join('zq' + ''.join(letters[int(d)] for d in str(i)) for i in range(3000))
        start = time.process_time()
        for _ in range(2):
            strict(f'ValueError: {new}\n', source)
        self.assertLess(time.process_time() - start, 2)
        echo = source.text[:60000]
        tracemalloc.start()
        try:
            for i in range(200):
                strict(f"ValueError: invalid payload '{echo[i:]}'\n", source)
            held = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        self.assertLess(held, 2_000_000)


class ToolOutputTest(unittest.TestCase):
    """Failures as real tools print them: test runners, compiler errors without a code, long missing keys, stack
    frames of the program and of the input, panics, drivers and valgrind; and the note on weak evidence."""

    def test_test_runners_name_every_failing_test_and_its_failure(self):
        # 1. node --test: failing test names, assertions, and noise-free durations
        nt_orig = (
            '✔ case 0 (1.5778ms)\n✖ case 4 (0.6405ms)\n✖ case 13 (0.1668ms)\n'
            'ℹ tests 30\nℹ fail 2\nℹ duration_ms 92.0557\n\n'
            '✖ failing tests:\n\n'
            'test at sum.test.js:11:3\n✖ case 4 (0.6405ms)\n'
            '  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:\n  \n  111 !== 12\n  \n'
            '      at TestContext.<anonymous> (C:\\proj\\sum.test.js:12:12)\n'
            '      at Test.run (node:internal/test_runner/test:1118:25) {\n    code: \'ERR_ASSERTION\'\n  }\n\n'
            'test at sum.test.js:11:3\n✖ case 13 (0.1668ms)\n'
            '  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:\n  \n  \'abc\' !== 104\n  \n'
            '      at TestContext.<anonymous> (C:\\proj\\sum.test.js:12:12)\n'
            '      at Test.run (node:internal/test_runner/test:1118:25) {\n    code: \'ERR_ASSERTION\'\n  }\n'
        )
        nt_same = nt_orig.replace('0.6405ms', '4.12ms').replace('0.1668ms', '2.50ms').replace('92.0557', '14.3')
        nt_other = (
            '✖ case 0 (1.1846ms)\nℹ tests 1\nℹ fail 1\nℹ duration_ms 75.3792\n\n'
            '✖ failing tests:\n\n'
            'test at sum.test.js:11:3\n✖ case 0 (1.1846ms)\n'
            '  AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:\n  \n  0 !== undefined\n  \n'
            '      at TestContext.<anonymous> (C:\\proj\\sum.test.js:12:12)\n'
        )
        self.assertEqual(signature(nt_orig), signature(nt_same))
        self.assertNotEqual(signature(nt_orig), signature(nt_other))
        self.assertIn('case 4', signature(nt_orig))
        self.assertIn('case 13', signature(nt_orig))
        # node --test TAP reporter
        tap_a = ('TAP version 13\nok 1 - case 0\nnot ok 2 - case 4\n  ---\n  duration_ms: 0.6405\n'
                 '  error: |-\n    111 !== 12\n  code: \'ERR_ASSERTION\'\n  ...\n1..2\n')
        tap_b = tap_a.replace('0.6405', '9.1234')
        tap_c = tap_a.replace('case 4', 'case 0').replace('111 !== 12', '0 !== undefined')
        self.assertEqual(signature(tap_a), signature(tap_b))
        self.assertNotEqual(signature(tap_a), signature(tap_c))

        # 2. unittest with several failing tests: changing test_row_13 ValueError -> KeyError is another failure
        ut_base = (
            '======================================================================\n'
            'ERROR: test_row_13 (test_rows.TotalTests.test_row_13)\n'
            '----------------------------------------------------------------------\n'
            'Traceback (most recent call last):\n  File "test_rows.py", line 9, in total\n    int(x)\n'
            "{err13}\n\n"
            '======================================================================\n'
            'FAIL: {name4} (test_rows.TotalTests.{name4})\n'
            '----------------------------------------------------------------------\n'
            'Traceback (most recent call last):\n  File "test_rows.py", line 18, in test\n    self.assertEqual(a, b)\n'
            'AssertionError: 122 != 12\n\n'
            '----------------------------------------------------------------------\n'
            'Ran {count} tests in {dur}s\n\nFAILED (failures=1, errors=1)\n'
        )
        ut_orig = ut_base.format(err13="ValueError: invalid literal for int() with base 10: 'abc'", name4='test_row_4', count=40, dur='0.002')
        ut_noise = ut_base.format(err13="ValueError: invalid literal for int() with base 10: 'abc'", name4='test_row_4', count=14, dur='0.015')
        ut_key = ut_base.format(err13="KeyError: 'items'", name4='test_row_4', count=14, dur='0.001')
        ut_other = ut_base.format(err13="ValueError: invalid literal for int() with base 10: 'abc'", name4='test_row_5', count=40, dur='0.002')
        self.assertEqual(signature(ut_orig), signature(ut_noise))
        self.assertNotIn('(failures=', signature(ut_orig))
        self.assertNotEqual(signature(ut_orig), signature(ut_key))
        self.assertNotEqual(signature(ut_orig), signature(ut_other))

        # 3. cargo test: real panic, thread id & duration noise ignored, summary line ignored, order-independent
        cargo = (
            '    Finished `test` profile [unoptimized + debuginfo] target(s) in {t1}s\n'
            '     Running unittests src\\lib.rs (target\\debug\\deps\\sums-2c09c104d3e0bcf1.exe)\n\n'
            'running 1 test\ntest tests::all_cases ... FAILED\n\nfailures:\n\n'
            '---- tests::all_cases stdout ----\n\n'
            "thread 'tests::all_cases' ({tid}) panicked at src\\lib.rs:{line}:\n{msg}\n"
            'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n\n\n'
            'failures:\n    tests::all_cases\n\n'
            'test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in {t2}s\n\n'
            'error: test failed, to rerun pass `--lib`\n'
        )
        c_orig = cargo.format(t1='0.04', tid='80640', line='18:13', msg='assertion `left == right` failed: case 20\n  left: 137\n right: 100', t2='0.00')
        c_noise = cargo.format(t1='0.19', tid='96016', line='18:13', msg='assertion `left == right` failed: case 0\n  left: 137\n right: 100', t2='0.05')
        c_unwrap = cargo.format(t1='0.03', tid='208004', line='17:44', msg='called `Option::unwrap()` on a `None` value', t2='0.00')
        self.assertEqual(signature(c_orig), signature(c_noise))
        self.assertNotEqual(signature(c_orig), signature(c_unwrap))
        self.assertNotIn('to rerun pass', signature(c_orig))
        c_two_ab = ('---- tests::a stdout ----\nthread \'tests::a\' (11) panicked at src/lib.rs:5:1:\nerr a\n\n'
                    '---- tests::b stdout ----\nthread \'tests::b\' (12) panicked at src/lib.rs:9:1:\nerr b\n\n'
                    'failures:\n    tests::a\n    tests::b\nerror: test failed, to rerun pass `--lib`\n')
        c_two_ba = ('---- tests::b stdout ----\nthread \'tests::b\' (99) panicked at src/lib.rs:9:1:\nerr b\n\n'
                    '---- tests::a stdout ----\nthread \'tests::a\' (88) panicked at src/lib.rs:5:1:\nerr a\n\n'
                    'failures:\n    tests::a\n    tests::b\nerror: test failed, to rerun pass `--lib`\n')
        self.assertEqual(signature(c_two_ab), signature(c_two_ba))
        self.assertNotEqual(signature(c_two_ab), signature(c_two_ab.replace('err a', 'err c')))
        # the test an answer must keep is the same whichever thread finished first (held-out G11: in 14 of 40 runs
        # the second test's section came first); a binary's tests are read in name order, binaries in their own
        self.assertEqual(failure(c_two_ab).tests, ['tests::a'])
        self.assertEqual(failure(c_two_ba).tests, ['tests::a'])
        two_binaries = ('running 1 test\ntest z_last ... FAILED\n\nfailures:\n\n---- z_last stdout ----\n'
                        "thread 'z_last' (5) panicked at src/lib.rs:3:5:\nerr z\n\nfailures:\n    z_last\n\n"
                        'test result: FAILED. 0 passed; 1 failed\n\n'
                        'running 2 tests\ntest b_two ... FAILED\ntest a_one ... FAILED\n\nfailures:\n\n'
                        "---- b_two stdout ----\nthread 'b_two' (6) panicked at tests/t.rs:9:5:\nerr b\n\n"
                        "---- a_one stdout ----\nthread 'a_one' (7) panicked at tests/t.rs:4:5:\nerr a\n\n"
                        'failures:\n    a_one\n    b_two\n\ntest result: FAILED. 0 passed; 2 failed\n')
        self.assertEqual(failure(two_binaries).tests, ['z_last'])
        no_starts = two_binaries.replace('running 1 test\n', '').replace('running 2 tests\n', '')
        self.assertEqual(failure(no_starts).tests, ['a_one'])  # no `running N tests` line: one binary, name order

        # 4. pytest with multiple failing tests and plain E assert lines
        pt_a = ('================================== FAILURES ===================================\n'
                '__________________________________ test_one ___________________________________\n\n'
                '    def test_one():\n>       assert fib(20) == 100\nE       assert 6765 == 100\n\n'
                'test_fib.py:10: AssertionError\n'
                '__________________________________ test_two ___________________________________\n\n'
                '    def test_two():\n>       parse()\nE       ValueError: bad token\n\n'
                'test_fib.py:20: ValueError\n'
                '=========================== short test summary info ===========================\n'
                'FAILED test_fib.py::test_one - assert 6765 == 100\n'
                'FAILED test_fib.py::test_two - ValueError: bad token\n2 failed in 0.14s\n')
        self.assertEqual(signature(pt_a), signature(pt_a.replace('0.14s', '1.92s')))
        self.assertNotEqual(signature(pt_a), signature(pt_a.replace('ValueError: bad token', "KeyError: 'x'")))
        self.assertNotEqual(signature(pt_a), signature(pt_a.replace('assert 6765 == 100', 'assert len(rows) > 0')))

        # 5. Jest and Vitest
        jest_a = (' FAIL  src/calc.test.js\n  ● Calc › adds\n\n    expect(received).toBe(expected)\n\n'
                  '    Expected: 4\n    Received: 5\n\n      at Object.toBe (src/calc.test.js:13:23)\n\n'
                  '  ● Calc › divides\n\n    RangeError: division by zero\n\n'
                  '      at divide (src/calc.js:8:11)\n\nTest Suites: 1 failed, 1 total\nTime:        0.842 s\n')
        self.assertEqual(signature(jest_a), signature(jest_a.replace('0.842 s', '3.110 s')))
        self.assertNotEqual(signature(jest_a), signature(jest_a.replace('RangeError: division by zero', 'TypeError: bad')))
        self.assertNotEqual(signature(jest_a), signature(jest_a.replace('Calc › adds', 'Calc › subs')))
        vitest_a = (' FAIL  tests/calc.test.ts > Calc > adds\nAssertionError: expected 5 to be 4\n'
                    ' ❯ tests/calc.test.ts:13:23\n⎯⎯⎯⎯⎯⎯⎯⎯\n FAIL  tests/calc.test.ts > Calc > divides\n'
                    'RangeError: zero\n ❯ src/calc.ts:8:11\n⎯⎯⎯⎯⎯⎯⎯⎯\nTest Files  1 failed (1)\n')
        self.assertNotEqual(signature(vitest_a), signature(vitest_a.replace('RangeError: zero', 'TypeError: nil')))

        # 6. Mocha
        mocha_a = ('  1 passing (12ms)\n  2 failing\n\n  1) Calc\n       adds:\n\n'
                   '      AssertionError: expected 5 to equal 3\n      at Context.<anonymous> (test/calc.spec.js:14:14)\n\n'
                   '  2) Calc\n       divides:\n     TypeError: bad divisor\n'
                   '      at divide (src/calc.js:5:12)\n')
        self.assertEqual(signature(mocha_a), signature(mocha_a.replace('12ms', '99ms')))
        self.assertNotEqual(signature(mocha_a), signature(mocha_a.replace('TypeError: bad divisor', 'RangeError: zero')))

        # 7. go test (with nested subtest and durations)
        go_a = ('--- FAIL: TestSum (0.00s)\n    sum_test.go:18: got 111, want 12\n'
                '--- FAIL: TestParse (0.01s)\n    --- FAIL: TestParse/case_13 (0.00s)\n'
                '        parse_test.go:42: unexpected token \'abc\'\n'
                'FAIL\nFAIL\texample.com/sums\t0.214s\n')
        self.assertEqual(signature(go_a), signature(go_a.replace('0.00s', '0.07s').replace('0.214s', '1.999s')))
        self.assertNotEqual(signature(go_a), signature(go_a.replace("unexpected token 'abc'", 'missing key')))
        self.assertNotEqual(signature(go_a), signature(go_a.replace('TestParse/case_13', 'TestParse/case_0')))

        # 8. RSpec
        rspec_a = ('Failures:\n\n  1) Calc#sum rejects negative\n     Failure/Error: expect(sum([-1])).to eq(0)\n\n'
                   '       expected: 0\n            got: -1\n     # ./spec/calc_spec.rb:12:in `block\'\n\n'
                   '  2) Calc#lookup finds key\n     Failure/Error: fetch(key)\n\n'
                   '     KeyError:\n       key not found: "alpha.key"\n     # ./spec/calc_spec.rb:19:in `fetch\'\n\n'
                   'Finished in 0.01234 seconds\n2 examples, 2 failures\n')
        self.assertEqual(signature(rspec_a), signature(rspec_a.replace('0.01234', '0.98765')))
        self.assertNotEqual(signature(rspec_a), signature(rspec_a.replace('"alpha.key"', '"beta.key"')))

        # 9. JUnit / Maven / Gradle
        maven_a = ('[ERROR] Failures:\n[ERROR]   OrderTest.testDiscount:42 expected: <12> but was: <111>\n'
                   '[ERROR] Errors:\n[ERROR]   OrderTest.testParse:55 » NumberFormat For input string: "abc"\n'
                   '[INFO]\n[ERROR] Tests run: 10, Failures: 1, Errors: 1\n')
        self.assertNotEqual(signature(maven_a), signature(maven_a.replace('NumberFormat', 'NullPointer')))
        gradle_a = ('OrderTest > testDiscount() FAILED\n    org.opentest4j.AssertionFailedError at OrderTest.java:42\n'
                    '        expected: <12> but was: <111>\n\n'
                    'OrderTest > testParse() FAILED\n    java.lang.NumberFormatException at OrderTest.java:55\n'
                    '        For input string: "abc"\n\n10 tests completed, 2 failed\nBUILD FAILED in 2s\n')
        self.assertEqual(signature(gradle_a), signature(gradle_a.replace('in 2s', 'in 9s')))
        self.assertNotEqual(signature(gradle_a), signature(gradle_a.replace('For input string: "abc"', 'empty string')))
        junit_a = ('Failures (2):\n  JUnit Jupiter:OrderTest:testDiscount()\n'
                   '    => org.opentest4j.AssertionFailedError: expected: <12> but was: <111>\n'
                   '  JUnit Jupiter:OrderTest:testParse()\n'
                   '    => java.lang.NumberFormatException: For input string: "abc"\n')
        self.assertNotEqual(signature(junit_a), signature(junit_a.replace('NumberFormatException', 'NullPointerException')))

        # 10. dotnet test
        dotnet_a = ('  Failed OrderTests.TestDiscount [12 ms]\n  Error Message:\n'
                    '   Assert.Equal() Failure: Values differ\nExpected: 12\nActual:   111\n'
                    '  Stack Trace:\n     at OrderTests.TestDiscount() in C:\\p\\OrderTests.cs:line 42\n\n'
                    '  Failed OrderTests.TestLookup [3 ms]\n  Error Message:\n'
                    "   System.Collections.Generic.KeyNotFoundException : The given key 'a.b.c' was not present.\n"
                    '  Stack Trace:\n     at OrderTests.TestLookup() in C:\\p\\OrderTests.cs:line 55\n\n'
                    'Failed!  - Failed:     2, Passed:     8, Duration: 45 ms\n')
        self.assertEqual(signature(dotnet_a), signature(dotnet_a.replace('[12 ms]', '[99 ms]').replace('45 ms', '200 ms')))
        self.assertNotEqual(signature(dotnet_a), signature(dotnet_a.replace("'a.b.c'", "'x.y.z'")))

        # 11. PHPUnit
        php_a = ('There were 2 failures:\n\n1) OrderTest::testDiscount\n'
                 'Failed asserting that 111 matches expected 12.\n\n/app/tests/OrderTest.php:42\n\n'
                 '2) OrderTest::testLookup\nFailed asserting that false is true.\n\n/app/tests/OrderTest.php:55\n\n'
                 'FAILURES!\nTests: 10, Assertions: 12, Failures: 2.\n')
        self.assertNotEqual(signature(php_a), signature(php_a.replace('false is true', 'null is not null')))
        self.assertNotEqual(signature(php_a), signature(php_a.replace('testLookup', 'testOther')))
        # A bare unittest summary line `FAILED (failures=1)` must never be parsed as a test name
        self.assertNotIn('(failures=', signature(
            'Traceback (most recent call last):\n  File "t.py", line 1, in f\nValueError: bad\nFAILED (failures=1)\n'))

    def test_compiler_first_error_counts_without_a_code(self):
        # cargo build / rustc: an uncoded syntax `error:` before `error[E0425]:` must win
        orig = ('error[E0425]: cannot find value `customer_shipping_address_line_one` in this scope\n'
                '  --> src\\lib.rs:93:16\n   |\n93 |     let line = customer_shipping_address_line_one;\n'
                '   |                ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ not found in this scope\n\n'
                'error: could not compile `orders` (lib) due to 4 previous errors\n')
        syntax_first = ('error: expected one of `:`, `@`, or `|`, found `)`\n --> src\\lib.rs:1:11\n  |\n'
                        '1 | fn one(str) -> String {\n  |           ^ expected one of `:`, `@`, or `|`\n\n'
                        'error[E0425]: cannot find value `customer_shipping_address_line_one` in this scope\n'
                        ' --> src\\lib.rs:2:16\n  |\n2 |     let line = customer_shipping_address_line_one;\n'
                        '  |                ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ not found in this scope\n\n'
                        'error: could not compile `orders` (lib) due to 2 previous errors\n')
        self.assertNotEqual(signature(orig), signature(syntax_first))
        self.assertTrue(signature(syntax_first).startswith('error: expected one of'))
        # rustc crate name error (uncoded, no -->) beats the aborting summary
        crate_err = "error: invalid character '.' in crate name: `orders.whittled`\n\nerror: aborting due to 1 previous error\n"
        self.assertIn('invalid character', signature(crate_err))
        # summary-only error: could not compile ... due to 2 previous errors is never a diagnostic
        self.assertTrue(signature(orig).startswith('error[E0425]:'))
        self.assertEqual(failure('error: could not compile `orders` (lib) due to 2 previous errors\n')[4], 'summary')
        # tsc and csc / MSBuild formats
        self.assertEqual(signature("src/app.ts(12,5): error TS2322: Type 'string' is not assignable\n"
                                           "src/app.ts(20,1): error TS2304: Cannot find name 'x'\n"),
                         "error TS2322: Type 'string' is not assignable")
        self.assertEqual(signature("src/app.ts:12:5 - error TS2322: Type 'string' is not assignable\n"),
                         "error TS2322: Type 'string' is not assignable")
        self.assertEqual(signature("Program.cs(12,5): error CS0103: The name 'x' does not exist\n"),
                         "error CS0103: The name 'x' does not exist")

    def test_missing_keys_keep_their_full_key_in_every_language(self):
        k1 = 'settings.notifications.email.digest.frequency.daily'  # 51 chars
        k2 = 'settings.notifications.email.digest.frequency.weekly'
        long_a = 'a.' * 65 + 'tail_one'  # 138 chars (> 120!)
        long_b = 'a.' * 65 + 'tail_two'
        src = f'{{"keys": ["{k1}", "{k2}", "{long_a}", "{long_b}", ""]}}'
        cases = [
            # Python KeyError (51 chars, empty key, 138 chars)
            (f"Traceback (most recent call last):\n  File \"app.py\", line 8, in <module>\nKeyError: '{k1}'\n",
             f"Traceback (most recent call last):\n  File \"app.py\", line 8, in <module>\nKeyError: ''\n"),
            (f"KeyError: '{k1}'\n", f"KeyError: '{k2}'\n"),
            (f"KeyError: '{long_a}'\n", f"KeyError: '{long_b}'\n"),
            # Ruby Hash#fetch KeyError
            (f'app.rb:5:in \'fetch\': key not found: "{k1}" (KeyError)\n\tfrom app.rb:9:in \'<main>\'\n',
             f'app.rb:5:in \'fetch\': key not found: "{k2}" (KeyError)\n\tfrom app.rb:9:in \'<main>\'\n'),
            # C# KeyNotFoundException
            (f"Unhandled exception. System.Collections.Generic.KeyNotFoundException: The given key '{k1}' was not present in the dictionary.\n   at P.Main()\n",
             f"Unhandled exception. System.Collections.Generic.KeyNotFoundException: The given key '{k2}' was not present in the dictionary.\n   at P.Main()\n"),
            # Java JSONObject / NoSuchElementException / KeyNotFoundException
            (f'Exception in thread "main" org.json.JSONException: JSONObject["{k1}"] not found.\n\tat App.main(App.java:9)\n',
             f'Exception in thread "main" org.json.JSONException: JSONObject["{k2}"] not found.\n\tat App.main(App.java:9)\n'),
            (f"Exception in thread \"main\" java.util.NoSuchElementException: Key '{k1}' is missing in the map.\n\tat App.main(App.java:9)\n",
             f"Exception in thread \"main\" java.util.NoSuchElementException: Key '{k2}' is missing in the map.\n\tat App.main(App.java:9)\n"),
            # JS TypeError property names (reading / setting / read property / destructure)
            (f"TypeError: Cannot read properties of undefined (reading '{k1}')\n    at main (app.js:7:5)\n",
             f"TypeError: Cannot read properties of undefined (reading '{k2}')\n    at main (app.js:7:5)\n"),
            (f"TypeError: Cannot destructure property '{k1}' of 'cfg' as it is undefined.\n    at main (app.js:7:5)\n",
             f"TypeError: Cannot destructure property '{k2}' of 'cfg' as it is undefined.\n    at main (app.js:7:5)\n"),
            # Python AttributeError, PHP Undefined array key, Elixir KeyError
            (f"AttributeError: 'Config' object has no attribute '{k1}'\n",
             f"AttributeError: 'Config' object has no attribute '{k2}'\n"),
            (f'PHP Warning: Undefined array key "{k1}" in /app/x.php on line 5\n',
             f'PHP Warning: Undefined array key "{k2}" in /app/x.php on line 5\n'),
            (f'** (KeyError) key "{k1}" not found in: %{{}}\n    app.exs:5: App.run/1\n',
             f'** (KeyError) key "{k2}" not found in: %{{}}\n    app.exs:5: App.run/1\n'),
        ]
        for one, other in cases:
            self.assertNotEqual(signature(one), signature(other), one)
            self.assertNotEqual(strict(one, src), strict(other, src), one)
            # Crucially, a missing key must NOT be turned into <in> so shrinking the key in the input never matches!
            self.assertFalse(whole_alike(strict(one, src), strict(other, src)), one)

    def test_program_frame_keeps_its_line_number_while_input_frame_is_masked(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope_data = InputScope(tmp, paths=[os.path.join(tmp, 'feed.json')], names=['feed.json'])
            # Node JSON.parse (<anonymous>) called from read_feed.js line 6 vs line 3
            node_t = ('SyntaxError: Unexpected token \']\', "[1,2,]" is not valid JSON\n'
                      '    at JSON.parse (<anonymous>)\n'
                      '    at Object.<anonymous> (C:\\progs\\node12\\read_feed.js:{line}:24)\n'
                      '    at Module._compile (node:internal/modules/cjs/loader:1812:14)\n')
            self.assertNotEqual(signature(node_t.format(line=6), scope_data),
                                signature(node_t.format(line=3), scope_data))
            # Python json.loads called from read_feed.py line 6 vs line 3 (stdlib innermost, user caller!)
            py_t = ('Traceback (most recent call last):\n'
                    '  File "C:\\progs\\read_feed.py", line {line}, in <module>\n    json.loads(x)\n'
                    '  File "C:\\Python312\\Lib\\json\\decoder.py", line 355, in raw_decode\n    raise JSONDecodeError\n'
                    'json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n')
            self.assertNotEqual(signature(py_t.format(line=6), scope_data),
                                signature(py_t.format(line=3), scope_data))
            # Direct program frame in Python / Java / C# / Ruby / Elixir / Rust
            direct_py = 'Traceback (most recent call last):\n  File "C:\\progs\\app.py", line {line}, in run\nValueError: bad\n'
            self.assertNotEqual(signature(direct_py.format(line=10), scope_data),
                                signature(direct_py.format(line=25), scope_data))
            java_t = ('Exception in thread "main" java.lang.NumberFormatException: bad\n'
                      '\tat java.base/java.lang.Integer.parseInt(Integer.java:668)\n'
                      '\tat ReadFeed.main(ReadFeed.java:{line})\n')
            self.assertNotEqual(signature(java_t.format(line=24), scope_data),
                                signature(java_t.format(line=10), scope_data))
            # Frame in the INPUT itself (when shrinking a program) MUST stay masked!
            staged_py = os.path.join(tmp, '123', 'bad.py')
            scope_prog = InputScope(tmp, paths=['C:\\user\\bad.py', 'C:\\user\\bad.whittled.py'],
                                            names=['bad.py', 'bad.whittled.py'])
            in_py = f'Traceback (most recent call last):\n  File "{staged_py}", line {{line}}, in run\nValueError: bad\n'
            self.assertEqual(signature(in_py.format(line=10), scope_prog),
                             signature(in_py.format(line=25), scope_prog))
            # Java bare filename matching the shrunk input Orders.java stays masked too
            scope_java = InputScope(tmp, paths=['C:\\user\\Orders.java'], names=['Orders.java'])
            in_java = 'Exception in thread "main" java.lang.RuntimeException: bad\n\tat Orders.main(Orders.java:{line})\n'
            self.assertEqual(signature(in_java.format(line=10), scope_java),
                             signature(in_java.format(line=25), scope_java))
            # Tree diff (relative_is_input=True): relative paths in the tree under diff stay masked
            scope_tree = InputScope(tmp, relative_is_input=True)
            rel_py = 'Traceback (most recent call last):\n  File "pkg/app.py", line {line}, in run\nValueError: bad\n'
            self.assertEqual(signature(rel_py.format(line=10), scope_tree),
                             signature(rel_py.format(line=25), scope_tree))

    def test_a_run_folder_reached_through_a_link_is_still_the_input(self):
        # macOS CI: the temp folder /var/... is /private/var/..., and Python names its script by the resolved path,
        # so a file in whittle's run folder was read as the fixed program and kept its moving line number
        with tempfile.TemporaryDirectory() as real:
            link = real + '-link'
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', link, real], capture_output=True, check=True)
            else:
                os.symlink(real, link)
            self.addCleanup(os.rmdir if os.name == 'nt' else os.remove, link)
            resolved = os.path.join(os.path.realpath(link), '7', 'run.py')
            given = os.path.join(link, '7', 'run.py')
            self.assertNotEqual(os.path.normcase(resolved), os.path.normcase(given))
            outside = os.path.join(os.path.dirname(real), 'prog', 'run.py')
            for said in (resolved, given):  # the run folder is what mkdtemp gave: the link
                scope = InputScope(link, names=['run.py'])  # as whittle makes it: the input's name is known
                self.assertTrue(scope.is_input(said), said)
                self.assertFalse(scope.is_input(outside))
                frame = f'Traceback (most recent call last):\n  File "{said}", line {{}}, in run\nValueError: bad\n'
                self.assertEqual(signature(frame.format(10), scope), signature(frame.format(25), scope))
            scope = InputScope(link, paths=[os.path.join(link, 'data.json')], names=['data.json'])
            self.assertTrue(scope.is_input(os.path.join(os.path.realpath(link), 'data.json')))

    def test_an_input_file_reached_through_a_link_is_still_the_input_by_its_resolved_path(self):
        # the same, for a file given by the link (a project reached through one): the program names it resolved, and no
        # run folder or input name is there to tell it
        with tempfile.TemporaryDirectory() as real, tempfile.TemporaryDirectory() as root:
            link = real + '-link'
            if os.name == 'nt':
                subprocess.run(['cmd', '/c', 'mklink', '/J', link, real], capture_output=True, check=True)
            else:
                os.symlink(real, link)
            self.addCleanup(os.rmdir if os.name == 'nt' else os.remove, link)
            scope = InputScope(root, paths=[os.path.join(link, 'data.json')])
            self.assertTrue(scope.is_input(os.path.join(os.path.realpath(link), 'data.json')))
            self.assertTrue(scope.is_input(os.path.join(link, 'data.json')))
            self.assertFalse(scope.is_input(os.path.join(os.path.realpath(link), 'other.json')))

    def test_a_rust_panic_keeps_its_program_place_in_every_form(self):
        # a Rust panic in a named thread, with its id and a Windows drive (the place was masked); and with
        # RUST_BACKTRACE=1, frame `8: core::hint::black_box` was read as the error, at panicking.rs
        with tempfile.TemporaryDirectory() as tmp:
            scope = InputScope(tmp, paths=[os.path.join(tmp, 'ledger.dat')], names=['ledger.dat'])
            note = 'note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n'
            for head in ("thread 'csv-worker-2' (95936)", "thread 'main' (209780)", "thread 'main'", "thread '<unnamed>'"):
                panic = head + ' panicked at C:\\prog\\t19\\app.rs:{}:28:\nindex out of bounds: the len is 2 but the index is 3\n'
                self.assertIn('at app.rs:19', signature(panic.format(19) + note, scope))
                self.assertNotEqual(signature(panic.format(19) + note, scope), signature(panic.format(7) + note, scope))
            trace = ("thread 'main' (209780) panicked at C:\\prog\\t04\\app.rs:{}:41:\ncalled `Option::unwrap()` on a "
                     "`None` value\nstack backtrace:\n   0: std::panicking::begin_panic_handler\n             at "
                     "/rustc/4a4e/library\\std\\src\\panicking.rs:689\n   5: app::{}\n             at "
                     "C:\\prog\\t04\\app.rs:{}\n   8: core::hint::black_box\n             at "
                     "/rustc/4a4e/library\\core\\src\\hint.rs:482\nnote: Some details are omitted\n")
            settle, header = trace.format(30, 'settle_transaction', 30), trace.format(7, 'parse_header', 7)
            self.assertNotIn('black_box', signature(settle, scope))
            self.assertIn('called <str> on a `None` value at app.rs:30', signature(settle, scope))
            self.assertNotEqual(signature(settle, scope), signature(header, scope))
            in_std = settle.replace('C:\\prog\\t04\\app.rs:30:41', '/rustc/4a4e/library\\core\\src\\option.rs:2015:5')
            self.assertIn('app.rs:30', signature(in_std, scope))  # in Rust's library: the program's own frame

    def test_a_compiler_error_with_its_message_under_its_header_is_the_first(self):
        # ghc: `x.hs:18:27: error:` with the message under it was passed over for
        # the second error, whose message is on its header line
        ghc = ('input.hs:18:27: error:\n    Variable not in scope: nam :: [Char]\n    Suggested fix: Perhaps use '
               '\u2018name\u2019 (line 18)\n   |\n18 | greet name = "Hello, " ++ nam\n   |                           ^^^\n\n'
               'input.hs:28:9: error: Data constructor not in scope: Circle :: t0 -> Maybe Int\n   |\n'
               '28 | shape = Circle 5\n   |         ^^^^^^\n')
        self.assertEqual(signature(ghc), 'error: Variable not in scope: nam :: [Char] Suggested fix: Perhaps use '
                                         '\u2018name\u2019 (line N)')
        self.assertNotEqual(signature(ghc), signature(ghc.split('\n\n', 1)[1]))

    def test_a_threads_error_printed_before_the_programs_own_counts(self):
        # `RuntimeError: worker pool finished with 1 failed` over a thread's
        # KeyError; a 0-byte answer whose thread raised EOFError was verified
        thread = ('Exception in thread Thread-2 (ingest_worker):\nTraceback (most recent call last):\n'
                  '  File "C:\\py\\Lib\\threading.py", line 1041, in _bootstrap_inner\n    self.run()\n'
                  '  File "C:\\x\\pool.py", line 15, in ingest_worker\n    row["account_id"]\n{}\n'
                  'Traceback (most recent call last):\n  File "C:\\x\\pool.py", line 28, in main\n'
                  '    raise RuntimeError("worker pool finished with 1 failed worker thread")\n'
                  'RuntimeError: worker pool finished with 1 failed worker thread\n')
        key, empty = thread.format("KeyError: 'account_id'"), thread.format('EOFError: event stream is empty')
        self.assertIn("(from KeyError: 'account_id')", signature(key))
        self.assertNotEqual(signature(key), signature(empty))
        alone = 'Traceback (most recent call last):\n  File "x.py", line 1, in f\nKeyError: 1\n' * 2  # no hook
        self.assertEqual(signature(alone), 'KeyError: N in f')

    def test_threads_that_die_together_read_as_one_failure_in_any_print_order(self):
        # two worker threads raising at once (a Barrier) print their tracebacks mixed: whittle stopped in an
        # IndexError, exit 70, on every run (2, 4 and 16 threads); a cut-off or empty traceback did too
        hook, head = 'Exception in thread Thread-{} (w):', 'Traceback (most recent call last):'
        frames = ['  File "C:\\py\\Lib\\threading.py", line 1043, in _bootstrap_inner', '    self.run()',
                  '  File "C:\\x\\race.py", line 6, in inner', '    if k: return inner(k - 1)',
                  '  [Previous line repeated 17 more times]', '  File "C:\\x\\race.py", line 7, in inner',
                  '    raise E(n)']
        a, b = "KeyError: 'worker 1 failed'", 'ValueError: worker 0 failed'
        main = ['main: workers failed', '']
        shapes = {
            'one after another': [hook.format(2), hook.format(1), head] + frames + [a, head] + frames + [b],
            'frames mixed, exceptions together': [hook.format(2), hook.format(1), head, head]
                + [line for pair in zip(frames, frames) for line in pair] + [a, b],
            'frames under no header': [hook.format(2), hook.format(1), head, head] + frames[:5] + frames + [a]
                + frames[5:] + [b],
            'headers between frames': [hook.format(2), head, frames[0], hook.format(1), head] + frames[1:] + [a]
                + frames + [b],
        }
        signatures = set()
        for shape, lines in shapes.items():
            for first, second in ((a, b), (b, a)):  # either thread may die first
                text = '\n'.join(lines + main).replace(a, '\0').replace(b, second).replace('\0', first)
                with self.subTest(shape=shape, first=first):
                    said = signature(text)
                    self.assertIn('KeyError', said)
                    self.assertIn('ValueError', said)
                    self.assertNotIn('File', said)
                    self.assertNotIn('Previous line', said)
                    signatures.add(said)
        self.assertEqual(len(signatures), 1, signatures)  # one failure, however the race printed it
        # cut out of a long output (the middle kept as `...`), or no exception under the header at all
        cut = '\n'.join([hook.format(1), head, frames[0], '', '...', 'ValueError: x', '...', head, frames[2],
                         'RuntimeError: main failed', ''])
        self.assertEqual(signature(cut), 'RuntimeError: main failed in inner')
        empty = (head + '\n\nDuring handling of the above exception, another exception occurred:\n' + head + '\n7')
        signature(empty)
        strict(empty, '7')

    def test_a_drivers_line_over_the_error_is_not_the_error(self):
        # perl -c's `had compilation errors`, make's `*** [..] Error 1` and a cmd.exe script's own
        # `ERROR: Failed to ...` were taken for the error
        perl = ('Global symbol "$total" requires explicit package name (did you forget to declare "my $total"?) at '
                '/x/in.pl line 21.\nsyntax error at /x/in.pl line 26, near "@samples"\n/x/in.pl had compilation errors.\n')
        self.assertTrue(signature(perl).startswith('Global symbol <str> requires'), signature(perl))  # the first
        code = 'my $total; @samples'  # the input names both: only the copy it held tells them apart
        self.assertFalse(whole_alike(strict(perl, code), strict(perl.replace('$total', '@samples'), code)))
        make = ('cc1: fatal error: missing.c: No such file or directory\ncompilation terminated.\n'
                'make: *** [in.mk:11: build] Error 1\n')
        self.assertIn('missing.c', signature(make))
        batch = 'Loading batch configuration\nDivide by zero error.\nERROR: Failed to calculate shard allocation\n'
        self.assertEqual(signature(batch), 'Divide by zero error.')
        self.assertIn('Failed to calculate', signature(batch.replace('Divide by zero error.', 'Missing operand.')))
        self.assertIn('make: ***', signature('make: *** [in.mk:3: build] Error 127\n'))  # alone, it is all there is

    def test_an_error_line_in_the_middle_of_a_long_output_is_read(self):
        # an audit tool: the error lines sat between a 155 KB banner and a 155 KB dump,
        # outside the first and last 64 KB, and whittle compared the closing count line alone
        with tempfile.TemporaryFile() as out:
            out.write(b'banner line\n' * 15000 + b"error: record 17: negative amount: -5\n" + b'dump line\n' * 15000)
            text = head_and_tail(out)
        self.assertIn('error: record 17: negative amount: -5', text)
        self.assertEqual(signature(text + 'audit finished with 1 error(s)\n'), 'error: record N: negative amount: -N')
        with tempfile.TemporaryFile() as out:  # a long line with no error word is searched once, quickly
            out.write(b'x' * 10_000_000 + b'\n' + b'error ' * 1000 + b'\n' + b'y' * 200_000)
            start = time.process_time()
            self.assertEqual(head_and_tail(out).count('\n...\n'), 2)
            self.assertLess(time.process_time() - start, 2)

    def test_deep_recursion_is_one_failure_however_deep_the_stack_was_cut(self):
        # Java's StackOverflowError ended in HashMap.getNode one run and in the
        # recursing method the next, so whittle refused: "ends in more than one way"
        with tempfile.TemporaryDirectory() as tmp:
            scope = InputScope(tmp, paths=[os.path.join(tmp, 'deps.graph')], names=['deps.graph'])
            walk = '\tat GraphValidator.walkGraph(GraphValidator.java:21)\n'
            tops = ['\tat java.base/java.util.HashMap.getNode(HashMap.java:570)\n'
                    '\tat GraphValidator.lookupNeighbors(GraphValidator.java:8)\n',
                    '\tat GraphValidator.lookupNeighbors(GraphValidator.java:8)\n', '']
            runs = {signature('Exception in thread "main" java.lang.StackOverflowError\n' + top + walk * 300, scope)
                    for top in tops}
            self.assertEqual(len(runs), 1, runs)
            self.assertIn('walkGraph (GraphValidator.java:21)', runs.pop())
            other = walk.replace('walkGraph', 'resolveFallbackRoot').replace(':21', ':15')
            self.assertNotEqual(signature('Exception in thread "main" java.lang.StackOverflowError\n' + walk * 300, scope),
                                signature('Exception in thread "main" java.lang.StackOverflowError\n' + other * 300, scope))
            node = 'RangeError: Maximum call stack size exceeded\n' + '    at walk (C:\\x\\a.js:3:5)\n' * 10
            self.assertEqual(signature(node, scope), signature(node.replace('at walk', 'at Array.map', 1), scope))
            once = 'Error: x\n    at f (C:\\x\\a.js:3:5)\n    at g (C:\\x\\a.js:9:1)\n'  # no recursion: innermost
            self.assertIn('in f', signature(once, scope))

    def test_valgrinds_error_is_read_under_its_prefix(self):
        # valgrind: `==PID==` on every line, and whittle compared the exit code and `==N==`
        with tempfile.TemporaryDirectory() as tmp:
            scope = InputScope(tmp, paths=[os.path.join(tmp, 'input.cfg')], names=['input.cfg'])
            grind = ('==581675== Invalid read of size 4\n==581675==    at 0x10951E: {} (prog.c:{})\n'
                     '==581675==    by 0x109850: main (prog.c:52)\n==581675==  Address 0x4a76260 is 0 bytes inside\n'
                     '==581675==    at 0x484988F: free (in /usr/libexec/valgrind/vgpreload_memcheck-amd64-linux.so)\n')
            self.assertEqual(signature(grind.format('get_cell', 24), scope),
                             'Invalid read of size N in get_cell (prog.c:24)')
            self.assertEqual(signature(grind.format('get_cell', 24), scope),
                             signature(grind.format('get_cell', 24).replace('581675', '9'), scope))
            self.assertNotEqual(signature(grind.format('get_cell', 24), scope),
                                signature(grind.format('sum_row', 28), scope))
            jump = '==7== Conditional jump or move depends on uninitialised value(s)\n==7==    at 0x1: check_flag (prog.c:35)\n'
            self.assertIn('Conditional jump', signature(jump, scope))

    def test_what_an_assertion_received_is_part_of_the_whole_error(self):
        # bun test: `Received: 1900` (the bug in calculateVatCents) and `Received: 10000`
        # (a literal left in the test) read alike, and the answer dropped the function
        bun = ('error: expect(received).toBe(expected)\n\nExpected: 0\nReceived: {}\n\n'
               '      at <anonymous> (C:\\x\\billing.test.js:59:50)\n')
        source = 'expect(calculateVatCents("DE", 10000, true)).toBe(0)'
        self.assertEqual(signature(bun.format(1900)), signature(bun.format(10000)))  # the search's fingerprint
        self.assertFalse(whole_alike(strict(bun.format(1900), source), strict(bun.format(10000), source)))
        self.assertTrue(whole_alike(strict(bun.format(1900), source), strict(bun.format(1900), source)))

    def test_one_failing_test_is_the_target_and_the_others_may_go(self):
        # unittest's answer kept every failing test (1,297 B): the test the runner reported first
        # fails as it did; another may go, but not change or come
        runner = Runner([sys.executable], SimpleNamespace(jobs=1, timeout=None, match=None,
                                                          any_failure=False))
        runner.source = Source('rows')
        head = '=' * 70 + '\n{}: test_row_{} (t.T)\n' + '-' * 70 + '\nTraceback (most recent call' \
            ' last):\n  File "t.py", line 9, in t\n{}\n\n'

        def run(*tests):
            text = ''.join(head.format(*test) for test in tests)
            ran = f'{"-" * 70}\nRan 3 tests in 0.001s\n\nFAILED (errors=2)\n'
            return runner.fingerprint(1, text + ran)
        one = ('ERROR', 1, "ValueError: invalid literal for int() with base 10: 'abc'")
        two = ('FAIL', 2, 'AssertionError: 5 != 1')
        try:
            target = run(one, two)
            for alike in (same, same_in_full):
                self.assertTrue(alike(target, run(one)))
                self.assertTrue(alike(target, run(two, one)))  # printed in another order
                self.assertFalse(alike(target, run(two)))  # the first one is the failure
                self.assertFalse(alike(target, run(one, ('ERROR', 2, "KeyError: 'items'"))))
                self.assertFalse(alike(target, run(one, two, ('ERROR', 3, "KeyError: 'x'"))))
                self.assertFalse(alike(target, run(('ERROR', 1, "KeyError: 'items'"), two)))
                self.assertTrue(alike(run(two, one), run(two)))  # first as reported, not by name
                self.assertFalse(alike(run(two, one), run(one)))
            long = ('ERROR', 1, f'ValueError: {"x" * 120} one')  # the signature cuts at 120
            self.assertTrue(same(run(long, two), run(long[:2] + (long[2][:-3] + 'two',))))
            self.assertFalse(same_in_full(run(long, two), run(long[:2] + (long[2][:-3] + 'two',))))
        finally:
            runner.close()

    def test_every_inner_error_of_an_aggregate_counts(self):
        # an answer keeping 1 of 3 inner errors was verified; each counts, once
        group = ('  + Exception Group Traceback (most recent call last):\n  |   File "x.py", line 3, in <module>\n'
                 '  | ExceptionGroup: batch failed ({} sub-exceptions)\n  +-+---------------- 1 ----------------\n'
                 '    | Traceback (most recent call last):\n    |   File "x.py", line 9, in work\n'
                 '    | ValueError: bad amount -5\n    +---------------- 2 ----------------\n'
                 '    | ExceptionGroup: inner (1 sub-exception)\n    +-+---------------- 1 ----------------\n'
                 '      | KeyError: \'currency\'\n      +------------------------------------\n{}')
        three = group.format(3, "    +---------------- 3 ----------------\n    | ValueError: bad amount -7\n")
        self.assertIn("KeyError: 'currency'", signature(three))
        self.assertEqual(signature(three), signature(group.format(2, '')))  # a member twice is one member
        self.assertNotEqual(signature(three), signature(three.replace("KeyError: 'currency'", 'TypeError: x')))
        self.assertNotEqual(strict(three, ''), strict(three.replace("      | KeyError: 'currency'\n", ''), ''))
        node = ('[AggregateError: All promises were rejected] {{\n  [errors]: [\n{}  ]\n}}\n')
        error = '    {}\n        at probe (C:\\x\\app.js:8:11)\n        at async Promise.any (index 0),\n'
        each = [error.format(name) for name in ('Error: mirror disabled', 'TypeError: Invalid URL', 'Error: mirror disabled')]
        self.assertEqual(signature(node.format(''.join(each))), signature(node.format(''.join(each[:2]))))
        self.assertNotEqual(signature(node.format(''.join(each))), signature(node.format(each[0] + each[2])))
        self.assertIn('AggregateError: All promises were rejected Error: mirror disabled TypeError: Invalid URL',
                      signature(node.format(''.join(each))))

    def test_honesty_net_tags_weak_evidence(self):
        args = SimpleNamespace(jobs=1, timeout=None, match=None, any_failure=False)
        runner = Runner([sys.executable], args)
        try:
            self.assertEqual(runner.fingerprint(1, '').basis, 'exit code only')
            self.assertEqual(runner.fingerprint(-11, '').basis, 'signal only')
            self.assertEqual(runner.fingerprint(1, 'starting\nstep 2\ndone\n').basis, 'exit code and last line only')
            self.assertEqual(runner.fingerprint(1, 'FAILED\n').basis, 'exit code and summary line only')
            self.assertEqual(runner.fingerprint(1, '3 tests failed\n').basis, 'exit code and summary line only')
            self.assertEqual(runner.fingerprint(1, 'BUILD FAILED in 2s\n').basis, 'exit code and summary line only')
            self.assertEqual(runner.fingerprint(101, "error: test failed, to rerun pass `--lib`\n").basis,
                             'exit code and summary line only')
            # Strong evidence has basis=None
            self.assertIsNone(runner.fingerprint(1, 'ValueError: bad\n').basis)
            self.assertIsNone(runner.fingerprint(1, 'a.c:1:1: error: undeclared\n').basis)
            self.assertIsNone(runner.fingerprint(1, 'Fatal: disk full\n').basis)
            self.assertIsNone(runner.fingerprint(1, 'curl: (22) The requested URL returned error: 404\n').basis)
            self.assertIsNone(runner.fingerprint(1, 'FAILED t.py::a - AssertionError\nFAILED t.py::b - KeyError\n').basis)
        finally:
            runner.close()

    def test_paths_holding_volatile_ids_collapse_to_one_path(self):
        # Paths inside UUID / temp / hex folders must collapse to one <path> (in both signature and strict), matching staged temp paths
        src = Source('[server]\nx=1\n')
        self.assertEqual(
            mask(r"While reading from 'C:\Users\u\ac867705-7b12-4bd0-bf5e-6a9d4cce6bd6\app.whittled.ini' [line 10]", src, 200),
            "While reading from '<path>' [line N]",
        )
        self.assertEqual(mask("in '/tmp/tmp12345678/pipeline.yaml', line 1", src, 200), "in '<path>', line N")
        self.assertEqual(mask("in /app/0xdeadbeef/file.py"), "in <path>")
        # A standalone volatile token after a path must remain separate
        self.assertEqual(mask("in /app/file.py ac867705-7b12-4bd0-bf5e-6a9d4cce6bd6"), "in <path> <uuid>")


class BaseBugsTest(unittest.TestCase):
    """Three bugs a code review found, and a mutant no test caught."""

    def test_a_volatile_quoted_value_does_not_lift_the_message_limit(self):
        # (b) the missing-key test read the raw message: a quoted uuid read as a key, and lifted the 120-character
        # limit, which mask() then blanked as volatile anyway; the rest of the message, past 120, was compared
        tail = ' while loading ' + 'the tenant configuration ' * 6
        one = f"ValueError: missing key '1b4e28ba-2fa1-11d2-883f-0016d3cca427'{tail}at 10:31:02 run 7\n"
        two = one.replace('10:31:02 run 7', 'later, run number 8')
        self.assertEqual(signature(one), signature(two))
        self.assertTrue(signature(one).endswith('...'))
        self.assertNotEqual(signature(f"ValueError: missing key 'tenant_{'x' * 40}'{tail}one\n"),
                            signature(f"ValueError: missing key 'tenant_{'x' * 40}'{tail}two\n"))  # a key still does

    def test_an_explicit_empty_environment_stays_empty(self):
        # (c) `env or os.environ`: diff --env's empty environment became the whole of whittle's own
        runner = Runner([sys.executable], SimpleNamespace(jobs=1, timeout=None, match=None, any_failure=False))
        seen = {}

        def popen(*args, **kwargs):
            seen.update(kwargs['env'])
            raise OSError('stop here')
        try:
            with mock.patch('whittlelib.runner.subprocess.Popen', popen), self.assertRaises(OSError):
                runner.run(env={})
        finally:
            runner.close()
        self.assertNotIn('PATH', {name.upper() for name in seen})
        self.assertIn('PYTHONDONTWRITEBYTECODE', seen)

    def test_strict_keeps_the_digits_of_a_quoted_key_not_copied_from_the_input(self):
        # (d) no test caught the mutant that let such a key be masked like the rest: 'col1' and 'col2' read alike
        self.assertEqual(strict("ValueError: bad column 'col1'\n", 'x=1'), "ValueError: bad column 'col1'")
        self.assertFalse(whole_alike(strict("ValueError: bad column 'col1'\n", 'x=1'),
                                     strict("ValueError: bad column 'col2'\n", 'x=1')))


class LinesTest(unittest.TestCase):
    """The check that reads no error message: every line an answer prints must be one the original printed. Each
    rule that leaves a line out is tested both ways: a line planted beside it still fails."""
    SCOPE = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['prog.rs', 'prog.whittled.rs'])

    def new(self, originals, answer, source=''):
        return Lines(originals, Source(source), self.SCOPE).new([answer])

    def test_a_line_the_original_never_printed_fails_and_a_planted_one_still_does(self):
        # a cmd.exe script: `Divide by zero error.` became `Missing operand.` under the same last line
        original = '[19/12 14:21:06] Loading C:\\x\\job.cfg\nDivide by zero error.\nERROR: Failed to calculate\n'
        self.assertEqual(self.new([original], original.replace('14:21:06', '09:00:01')), '')
        said = self.new([original], original.replace('Divide by zero error.', 'Missing operand.'))
        self.assertIn('prints a line the original never did:\n  answer:   Missing operand.', said)
        self.assertIn('original: Divide by zero error. (its nearest line)', said)

    def test_counts_plurals_and_blanks_are_not_new_lines(self):
        original = 'error[E0308]: mismatched types\n|Not found\nerror: aborting due to 3 previous errors\n' \
                   'Ran 14 tests in 0.004s\nFAILED (failures=2, errors=1)\n'
        answer = 'error[E0308]: mismatched types\n | Not found\nerror: aborting due to 1 previous error\n' \
                 'Ran 1 test in 0.001s\nFAILED (errors=1)\n'
        self.assertEqual(self.new([original], answer), '')
        self.assertNotEqual(self.new([original], answer + 'Ran 1 test in 0.001s, 1 skipped\n'), '')
        # the input's name without its extension (pylint prints it), but not another name
        self.assertEqual(self.new(['*** Module prog\n'], '*** Module prog.whittled\n'), '')
        self.assertNotEqual(self.new(['*** Module prog\n'], '*** Module progress\n'), '')

    def test_the_inputs_name_with_or_without_its_extension_or_in_another_case_is_one_name(self):
        # a tool that names the input module by its stem (pylint's `Module prog`) in one run and by its file in another,
        # or in the other case on a system that ignores it, did not print another line
        self.assertEqual(self.new(['*** Module prog\n'], '*** Module prog.rs\n'), '')
        self.assertEqual(self.new(['*** Module Prog\n'], '*** Module prog\n'), '')
        self.assertEqual(self.new(['*** Module prog.rs\n'], '*** Module PROG\n'), '')
        self.assertNotEqual(self.new(['*** Module prog\n'], '*** Module progs.rs\n'), '')

    def test_a_folder_named_like_the_inputs_name_is_a_folder_not_the_input(self):
        # `Orders.whittled\Orders.java`: the input's name without its extension, followed by a slash, is a folder of the
        # program's own, and reads as a path like any other (the line's `<path>:N`), not as `<input>`
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['prog.rs', 'prog.whittled.rs'])
        lines, _ = Lines(['error in prog/mod.rs:3\n'], Source(''), scope).lines('error in prog/mod.rs:3\n')
        self.assertEqual(lines[0][1], 'error in <path>:N')
        self.assertEqual(self.new(['error in prog/mod.rs:3\n'], 'error in other/mod.rs:3\n'), '')
        self.assertNotEqual(self.new(['error in prog/mod.rs:3\n'], 'error in other/mod.rs:3\nerror in prog.rs:3\n'), '')

    def test_a_compilers_copy_of_the_source_and_its_marks_are_left_out_but_not_more(self):
        original = 'error[E0308]: mismatched types\n --> prog.rs:3:9\n  |\n3 |     let x: i32 = "a";\n' \
                   '  |                  ^^^ expected `i32`\n'
        answer = 'error[E0308]: mismatched types\n --> prog.rs:1:9\n  |\n1 | let x: i32 = "a";\n' \
                 '  |              ^^^ expected `i32`\n'
        self.assertEqual(self.new([original], answer, source='let x: i32 = "a";'), '')
        self.assertNotEqual(self.new([original], answer + 'error[E0599]: no method named x\n', source='let'), '')
        node = 'x.js:3\n    throw new Error(`bad`)\n    ^\n\nError: bad\n'  # the program's own code: its marks count
        self.assertEqual(self.new([node], node), '')
        self.assertIn('^^^', self.new([node], node.replace('    ^\n', '    ^^^\n')))
        python = '  File "/in/p.py", line 3, in f\n    total = price * count\n            ~~~~~~^~~~~~~\n'
        self.assertEqual(self.new([python], python.replace('price * count', 'price').replace('~~~~~~^~~~~~~', '~^'),
                                  source='total = price * count'), '')  # marks under a copy of the input go

    def test_a_runners_progress_and_closing_brackets_are_left_out_but_not_more(self):
        original = '.....E..F....F\ntest_x.py ..F.   [100%]\n  ]\n}\nError: boom\n'
        answer = '.E\ntest_x.py F   [100%]\n]\nError: boom\n'
        self.assertEqual(self.new([original], answer), '')
        self.assertIn('Error: bang', self.new([original], answer + 'Error: bang\n'))
        self.assertIn('test_y.py', self.new([original], answer + 'test_y.py F [100%]\n'))
        # node's `,` after an item that is no longer the last
        items = '  [errors]: [\n    Error: mirror 1 disabled,\n    TypeError: Invalid URL\n  ]\n'
        answer = '  [errors]: [\n    Error: mirror 1 disabled\n  ]\n'
        self.assertEqual(self.new([items], answer), '')

    def test_a_warning_the_answer_gives_is_no_new_line_but_an_error_is(self):
        # rustc: a shrunk function warned `unused variable`, and every answer that did was searched again
        original = 'error[E0425]: cannot find value `x` in this scope\n --> src/lib.rs:2:16\n'
        warned = original + ('\nwarning: unused variable: `customer`\n --> src/lib.rs:1:8\n  |\n1 | fn one(customer: '
                             '&str) {\n  |        ^^^^^^^^ help: prefix it with an underscore\n  |\n  = note: '
                             '`#[warn(unused_variables)]` on by default\n\nwarning: `orders` (lib) generated 1 warning\n'
                             'x.c:3:5: warning: unused variable [-Wunused-variable]\n    3 |     int y;\n')
        self.assertEqual(self.new([original], warned), '')
        self.assertIn('E0277', self.new([original], warned + 'error[E0277]: the size for values of type `str`\n'))
        self.assertIn('E0277', self.new([original], original + 'warning: x\nerror[E0277]: the size\n'))

    def test_tokens_that_differ_between_the_originals_runs_are_wildcards(self):
        runs = ['session k3j9q2xa started\nError: boom\n', 'session p0z8m1rt started\nError: boom\n']
        self.assertEqual(self.new(runs, 'session w7y6c5vb started\nError: boom\n'), '')
        self.assertNotEqual(self.new(runs, 'session w7y6c5vb stopped\nError: boom\n'), '')

    def test_a_place_outside_the_input_must_be_one_the_original_named(self):
        # Rust: the panic moved from app.rs:30 to app.rs:7, every line alike once masked
        original = "thread 'main' (209) panicked at C:\\prog\\app.rs:30:41:\ncalled `unwrap()` on a `None` value\n"
        answer = original.replace('209', '242').replace('app.rs:30:41', 'app.rs:7:27')
        self.assertIn('names a place the original never did, app.rs:7', self.new([original], answer))
        self.assertEqual(self.new([original], original.replace('209', '242')), '')
        saved = 'error: x\n --> prog.whittled.rs:1:5\n'  # the input's saved name, read whole, is the input
        self.assertEqual(self.new(['error: x\n --> prog.rs:7:5\n'], saved), '')
        python = 'File "C:\\prog\\worker.py", line 28, in main\n'
        self.assertIn('worker.py:12', self.new([python], python.replace('28', '12')))

    def test_an_answer_that_loses_the_first_error_fails(self):
        # an audit tool and valgrind: the answer keeps a later error the original printed too
        audit = "banner\nerror: record 17: negative amount: -5\nerror: record 33: unknown unit 'xx'\nend\n"
        self.assertIn("first error:\n  original: error: record 17: negative amount: -5",
                      self.new([audit], "banner\nerror: record 1: unknown unit 'xx'\nend\n"))
        self.assertEqual(self.new([audit], 'banner\nerror: record 1: negative amount: -5\nend\n'), '')
        grind = '==58== Invalid read of size 4\n==58==    at 0x1: get_cell (prog.c:24)\n==58==    by 0x2: main ' \
                '(prog.c:52)\n==58==\n==58== Invalid read of size 4\n==58==    at 0x3: sum_row (prog.c:28)\n'
        self.assertIn('get_cell', self.new([grind], '==61== Invalid read of size 4\n==61==    at 0x5: sum_row '
                                                    '(prog.c:28)\n==61==    by 0x2: main (prog.c:52)\n'))
        self.assertEqual(self.new([grind], grind.replace('==58==', '==61==')), '')
        perl = ('Global symbol "$total" requires explicit package name at /in/prog.rs line 21.\n'  # perl -c
                'syntax error at /in/prog.rs line 26, near "@x"\n/in/prog.rs had compilation errors.\n')
        self.assertIn('Global symbol', self.new([perl], perl.split('\n', 1)[1]))

    def test_a_long_output_is_read_quickly(self):
        # node's AggregateError of 116 errors, each with its frames; the prototype took 30 minutes
        lines = ''.join(f'    Error: mirror {i} disabled in pool\n        at probe (C:\\x\\app.js:8:11)\n'
                        f'        at async Promise.any (index {i})\n' for i in range(3000))
        original = Lines([lines] * 3, Source('{"mirrors": []}'), self.SCOPE)
        start = time.process_time()  # 10 answers: 2 s here (the prototype: 30 min)
        for _ in range(10):
            self.assertEqual(original.new([lines[:len(lines) // 2]]), '')
        # 3.6 s on a 2025 laptop, 16.3 s on GitHub's Intel Mac with Apple's Python 3.9; a quadratic read takes minutes
        self.assertLess(time.process_time() - start, 40)


class FingerprintTest(unittest.TestCase):
    def fingerprint(self, code, text='', **options):
        if options.get('match'):  # parse() hands the runner a compiled pattern
            options['match'] = re.compile(options['match'])
        args = SimpleNamespace(**dict(dict(jobs=1, timeout=None, match=None, any_failure=False), **options))
        runner = Runner([sys.executable], args)
        try:
            return runner.fingerprint(code, text)
        finally:
            runner.close()

    def test_kinds(self):
        self.assertEqual(self.fingerprint(0), 'pass')
        self.assertEqual(self.fingerprint(None), 'timeout')
        self.assertEqual(self.fingerprint(1, 'ValueError: x\r\n'), 'exit 1: ValueError: x')  # \r: Windows output
        self.assertEqual(self.fingerprint(-11, ''), 'signal 11: (no output)')

    def test_any_failure_and_match(self):
        self.assertEqual(self.fingerprint(3, 'KeyError', any_failure=True), 'failure')
        self.assertEqual(self.fingerprint(None, any_failure=True), 'timeout')
        self.assertEqual(self.fingerprint(1, 'segfault in parse', match='segfault'), 'output matches')
        self.assertEqual(self.fingerprint(0, 'segfault in parse', match='segfault'), 'output matches')
        self.assertEqual(self.fingerprint(1, 'other', match='segfault'), 'no match')

    def test_match_handles_crlf_and_multiline_anchors(self):
        # held-out attack: `--match '^ERROR_42$'` missed `ERROR_42\r\n` on Windows because `$` never matched before `\r`
        self.assertEqual(self.fingerprint(1, 'ERROR_42\r\n', match='^ERROR_42$'), 'output matches')
        args, _ = parse(['shrink', '--match', '^ERROR_42$', 'm.txt', '--', sys.executable])
        runner = Runner([sys.executable], args)
        try:
            self.assertEqual(runner.fingerprint(1, 'ERROR_42\r\n\n'), 'output matches')
            self.assertEqual(runner.fingerprint(1, 'info\r\nERROR_42\r\nother\r\n'), 'output matches')
            self.assertEqual(runner.fingerprint(1, '\nERROR_42\r\n'), 'output matches')
            self.assertEqual(runner.fingerprint(1, 'ERROR_420\r\n'), 'no match')
        finally:
            runner.close()

    def test_check_keeps_only_the_output_of_runs_read_on_a_weak_basis(self):
        # review of 3af477f: check kept every run's output (keep_text), up to --runs 100,000 of them, though only runs
        # compared on a weak basis are read again (told_apart)
        runner = Runner([sys.executable], SimpleNamespace(jobs=1, timeout=None, match=None, any_failure=False))
        runner.keep_text = True
        try:
            self.assertIsNone(runner.fingerprint(0, 'progress\n' * 1000).text)
            self.assertIsNone(runner.fingerprint(1, 'ValueError: bad price\n').text)
            self.assertEqual(runner.fingerprint(1, 'step 3\nFAILED\n').text, 'step 3\nFAILED\n')
        finally:
            runner.close()

    def test_a_line_a_message_names_is_read_from_the_file_run(self):
        # review of 92f256a (pointed_at): past the file's end a `line N` counts some other text's lines and pins
        # nothing; a file named on any line of the message may be what N counts; words of any script count
        said = ['bad setting (at line 2, column 1)']
        with tempfile.TemporaryDirectory() as temp:
            path = os.path.join(temp, 'in.txt')
            write_file(path, 'alpha one\r\nbravo two\r\nключ = 3\n'.encode())
            self.assertEqual(pointed_at(said, path), frozenset({'bravo', 'two'}))
            self.assertEqual(pointed_at(['bad key (at line 3)'], path), frozenset({'ключ'}))
            self.assertIsNone(pointed_at(['bad key (at line 4)'], path))  # the empty line after the last line end
            self.assertEqual(pointed_at(['bad key (at line 5)'], path), PAST_END)
            self.assertIsNone(pointed_at(['bad key (at line 0)'], path))  # no line of any file
            self.assertIsNone(pointed_at(['could not load rules.py:', 'bad value (at line 2)'], path))
            empty = os.path.join(temp, 'empty.txt')
            write_file(empty, b'')
            self.assertIsNone(pointed_at(['bad key (at line 1)'], empty))
            self.assertEqual(pointed_at(said, empty), PAST_END)
        target, past, nowhere, other = Outcome('x'), Outcome('x'), Outcome('x'), Outcome('x')
        target.pointed, past.pointed, other.pointed = frozenset({'bravo', 'two'}), PAST_END, frozenset({'alpha'})
        target.said_line = past.said_line = 2
        self.assertTrue(pointed_alike(target, past))  # the same N past the answer's end counts none of its lines
        past.said_line = 40  # review of 10517e4: another N past its end (a default's line) is another place
        self.assertFalse(pointed_alike(target, past))
        self.assertFalse(pointed_alike(target, nowhere))
        self.assertFalse(pointed_alike(target, other))
        self.assertTrue(pointed_alike(past, other))

    def test_the_slowest_run_of_the_original_sets_the_timeout(self):
        # with no --timeout, later runs get 3x the SLOWEST of the original's runs + 1 s: set from the fastest (blind
        # planted bug: max -> min), a run as slow as the original's own slow one would be killed as 'timeout'
        def runs(*seconds):
            return lambda attempt, candidate: [(Outcome("exit 1: KeyError: 'price' in total"), s) for s in seconds]
        runner = SimpleNamespace(repeat=runs(0.2, 3.0, 0.4), timeout=None, source=None, inputs=None)
        args = SimpleNamespace(runs=3, match=None, any_failure=False, inputs=['prices.json'])
        trust(runner, args, 'prices.json', None, None)
        self.assertEqual((runner.timeout, runner.timed), (10.0, (3.0, 10.0)))
        runner.timeout = 60  # control: a --timeout given stays
        trust(runner, args, 'prices.json', None, None)
        self.assertEqual(runner.timeout, 60)

    def test_an_original_whose_runs_point_at_other_lines_pins_no_line(self):
        # review of 92f256a: runs of the original that report one of two places (hash order; the masked message reads
        # alike) left the target the line of one run, so an answer holding both places could check as flaky
        def outcomes(*places):
            made = []
            for words in places:
                made.append(Outcome('exit 1: ValueError: Cannot overwrite a value (at line N, column N)'))
                made[-1].pointed = frozenset(words)
            return made
        first = outcomes({'x', 'bravo'}, {'x', 'charlie'}, {'x', 'bravo'})
        runner = SimpleNamespace(repeat=lambda attempt, candidate: [(o, 0.1) for o in first], timeout=1,
                                 source=None, inputs=None)
        args = SimpleNamespace(runs=3, match=None, any_failure=False, inputs=['app.toml'])
        self.assertIsNone(trust(runner, args, 'app.toml', None, None).pointed)
        alike = outcomes({'x', 'bravo'}, {'x', 'bravo'}, {'x', 'bravo'})
        runner.repeat = lambda attempt, candidate: [(o, 0.1) for o in alike]
        self.assertEqual(trust(runner, args, 'app.toml', None, None).pointed, frozenset({'x', 'bravo'}))
        target = alike[0]
        runner.repeat = lambda attempt, candidate: [(o, 0.1) for o in outcomes({'x', 'charlie'}, {'x', 'bravo'})]
        steady(runner, None, None, target)  # the runs before a second search
        self.assertIsNone(target.pointed)


def joined(groups):
    """blocks() groups lines; joined back into text they are easy to read in a test."""
    return [([b''.join(units)], removable) for units, removable in groups]


class BlocksTest(unittest.TestCase):
    def test_json_blocks_keep_their_closers(self):
        data = b'{\n  "a": {\n    "x": 1\n  },\n  "b": [\n    2\n  ]\n}\n'
        self.assertEqual(joined(blocks(data.splitlines(True), 2)), [([b'{\n'], False), ([b'  "a": {\n    "x": 1\n  },\n'], True),
                                                   ([b'  "b": [\n    2\n  ]\n'], True), ([b'}\n'], False)])
        self.assertEqual(joined(blocks(data.splitlines(True), 0)), [([data], True)])

    def test_python_definitions(self):
        data = b'import os\n\ndef f():\n    return 1\n\ndef g():\n    pass\n'
        groups = joined(blocks(data.splitlines(True), 0))
        self.assertEqual([g[0][0] for g in groups], [b'import os\n\n', b'def f():\n    return 1\n\n',
                                                      b'def g():\n    pass\n'])
        self.assertEqual(b''.join(g[0][0] for g in groups), data)

    def test_else_stays_with_its_if(self):
        data = b'if (a) {\n  x();\n} else {\n  y();\n}\nz();\n'
        self.assertEqual(joined(blocks(data.splitlines(True), 0)), [([b'if (a) {\n  x();\n} else {\n  y();\n}\n'], True), ([b'z();\n'], False)])

    def test_a_brace_on_its_own_line_goes_with_its_header(self):
        data = (b'int main(void)\n{\n    if (a)\n    {\n        x();\n    }\n    else\n    {\n        y();\n    }\n}\n'
                b'int g(void)\n{\n}\n')
        lines = data.splitlines(True)
        self.assertEqual(joined(blocks(lines, 0)), [([b''.join(lines[:11])], True), ([b''.join(lines[11:])], True)])
        self.assertEqual(joined(blocks(lines, 4))[2:4], [([b''.join(lines[2:6])], True), ([b''.join(lines[6:10])], True)])

    def test_an_item_ends_at_its_own_closer(self):
        # a JSON array whose items are not indented: the last item does not take the array's `]`; a line that ends
        # open or complete (`[`, `;`) takes no brace after it
        data = b'[\n{\n  "a": 1\n},\n{\n  "b": 2\n}\n]\nfoo();\n{\n  int x;\n}\n'
        self.assertEqual(joined(blocks(data.splitlines(True), 0)), [
            ([b'[\n'], False), ([b'{\n  "a": 1\n},\n'], True), ([b'{\n  "b": 2\n}\n'], True), ([b']\n'], False),
            ([b'foo();\n'], False), ([b'{\n  int x;\n}\n'], True)])

    def test_yaml_list_items(self):
        data = b'items:\n  - name: a\n    price: 1\n  - name: b\n'
        self.assertEqual(joined(blocks(data.splitlines(True), 2)), [([b'items:\n'], False), ([b'  - name: a\n    price: 1\n'], True),
                                                   ([b'  - name: b\n'], False)])

    def test_crlf_and_no_final_newline_are_kept_byte_exact(self):
        data = b'a:\r\n  b\r\nc'
        self.assertEqual(b''.join(g[0][0] for g in joined(blocks(data.splitlines(True), 0))), data)

    def test_brackets_split_single_line_groups(self):
        # single-line JSON/code has no indentation blocks; bracket rounds group balanced {...}/[...]/(...) spans
        data = b'{"rows": [{"item 1": "a{b}"}, {"item 1": "row 1"}, {"item 1": "row 2"}]}'
        rounds = bracket_rounds(data)
        self.assertTrue(rounds)
        for regroup in rounds:
            groups = regroup([data])
            self.assertEqual(b''.join(u for units, _ in groups for u in units), data)
        item_round = [regroup([data]) for regroup in rounds]
        removable_sets = [[b''.join(u) for u, can in groups if can] for groups in item_round]
        self.assertIn([b'{"item 1": "a{b}"}', b'{"item 1": "row 1"}', b'{"item 1": "row 2"}'], removable_sets)


class DiffPlanTest(unittest.TestCase):
    GOOD = {'a.py': b'1\n2\n3\n', 'old.py': b'x\ny\nz\nw\n', 'img.bin': b'\0\1', 'gone.txt': b'bye\n'}
    BAD = {'a.py': b'1\nTWO\n3\n', 'new.py': b'x\ny\nZ\nw\n', 'img.bin': b'\0\2', 'added.txt': b'hi\n'}

    def edits(self):
        slots, groups = plan(self.GOOD, self.BAD)
        return slots, [line for group in groups for edit in group for line in refine(edit)]

    def test_slots_pair_a_rename(self):
        slots, _ = self.edits()
        self.assertEqual(slots, [('a.py', 'a.py', False), ('img.bin', 'img.bin', True), (None, 'added.txt', True),
                                 ('old.py', 'new.py', False), ('gone.txt', None, True)])

    def test_all_edits_give_bad_and_none_give_good(self):
        slots, edits = self.edits()
        bad = materialize(slots, edits, self.GOOD, self.BAD)
        self.assertEqual({k: v for k, v in bad.items() if v is not None}, self.BAD)
        good = materialize(slots, [], self.GOOD, self.BAD)
        self.assertEqual({k: v for k, v in good.items() if v is not None}, self.GOOD)

    def test_a_line_edit_without_the_rename(self):
        slots, edits = self.edits()
        line = [e for e in edits if e[1] == 'lines' and slots[e[0]][1] == 'new.py']
        self.assertEqual(materialize(slots, line, self.GOOD, self.BAD)['old.py'], b'x\ny\nZ\nw\n')

    def test_refine_splits_blocks_into_lines(self):
        self.assertEqual(refine((0, 'lines', 2, 4, (b'A\n', b'B\n'), 9)),
                         [(0, 'lines', 2, 3, (b'A\n',), 9), (0, 'lines', 3, 4, (b'B\n',), 10)])
        self.assertEqual(refine((0, 'lines', 2, 3, (b'A\n', b'B\n'), 9)),
                         [(0, 'lines', 2, 3, (), 9), (0, 'lines', 3, 3, (b'A\n',), 9), (0, 'lines', 3, 3, (b'B\n',), 10)])
        single = (0, 'lines', 5, 6, (b'C\n',), 7)
        self.assertEqual(refine(single), [single])

    def test_describe(self):
        slots, edits = self.edits()
        text = ''.join(describe(e, slots, self.GOOD) for e in edits)
        for expected in ['  a.py:2\n    - 2\n    + TWO\n', '  old.py -> new.py (renamed)\n', '  img.bin: binary content changed\n',
                         '  added.txt: added\n', '  gone.txt: deleted\n']:
            self.assertIn(expected, text)

    def test_a_folder_rename_pairs_quickly(self):
        # BAD moves src/ to lib/ and edits every file a little, so no file can be paired by its bytes alone and each
        # is scored against the rest. One diff per pair took 67 s for 50 such files before anything ran.
        good = {f'src/m{i}.py': ''.join(f'def f{i}_{k}(x):\n    return x + {k}\n\n' for k in range(100)).encode()
                for i in range(60)}
        bad = {path.replace('src/', 'lib/'): data.replace(b'return x + 7\n', b'return x - 7\n')
               for path, data in good.items()}
        start = time.monotonic()
        slots, groups = plan(good, bad)
        self.assertLess(time.monotonic() - start, 5)  # 0.1 s measured
        self.assertEqual(slots, [(path, path.replace('src/', 'lib/'), False) for path in sorted(good)])
        self.assertTrue(all([e[1] for e in group] == ['move', 'lines'] for group in groups))

    def test_a_long_file_diffs_quickly(self):
        # 40,000 lines of JSON in which `},` and `"x",` recur thousands of times; line for line, difflib tried every
        # pair of them as an anchor (27 s here, minutes at 160,000 lines). The two edits must still be found exactly.
        rows = [{'sku': f'A{i:05}', 'price': i + 0.5, 'tags': ['x', 'y']} for i in range(5000)]
        good = json.dumps({'items': rows}, indent=2).encode()
        rows[1000]['price'], rows[4000]['tags'] = '1,50', ['z']
        bad = json.dumps({'items': rows}, indent=2).encode()
        start = time.monotonic()
        slots, groups = plan({'p.json': good}, {'p.json': bad})
        self.assertLess(time.monotonic() - start, 5)  # 0.03 s measured
        # item k starts on line 2 + 8k (0-based): its price is 2 lines in, its first tag 4
        self.assertEqual([(e[2], e[4]) for e in groups[0]], [(8004, (b'      "price": "1,50",\n',)),
                                                              (32006, (b'        "z"\n',))])
        self.assertEqual(materialize(slots, groups[0], {'p.json': good}, {'p.json': bad}), {'p.json': bad})

    def test_a_moved_binary_file_is_a_rename(self):
        slots, groups = plan({'logo.png': b'\x89PNG\0\1'}, {'img/logo.png': b'\x89PNG\0\1'})
        self.assertEqual(slots, [('logo.png', 'img/logo.png', True)])
        self.assertEqual(describe(groups[0][0], slots, {}), '  logo.png -> img/logo.png (renamed)\n')

    def test_neighbouring_lines_read_as_one_hunk(self):
        good, bad = {'f.py': b'a\nb\nc\nd\n'}, {'f.py': b'a\nnew\nB\nC\nd\n'}  # in BAD: line 2 put in, 3-4 changed
        slots, groups = plan(good, bad)
        edits = [line for edit in groups[0] for line in refine(edit)]
        shown = ''.join(describe(e, slots, good, before) for before, e in zip([None] + edits, edits))
        self.assertEqual(shown.count('f.py:'), 1, shown)
        self.assertTrue(shown.startswith('  f.py:2\n'), shown)  # where it is in BAD
        lone = describe(edits[-1], slots, good)
        self.assertTrue(lone.startswith('  f.py:4\n'), lone)

    def test_mode_only_and_mixed_mode_edits_plan_materialize_and_describe(self):
        from whittlelib.edits import materialize_modes
        good = {
            'app.sh': b'#!/bin/sh\necho ok\n',
            'bin': b'\x7fELF\x00\x01',
            'bin2': b'\x7fELF\x00\x01',
            'keep.sh': b'#!/bin/sh\n',
            'gone.sh': b'old\n',
            'old.sh': b'a\nb\nc\nd\n',
        }
        bad = {
            'app.sh': b'#!/bin/sh\necho ok\n',
            'bin': b'\x7fELF\x00\x01',
            'bin2': b'\x7fELF\x00\x02',
            'keep.sh': b'#!/bin/sh\n',
            'added.sh': b'new\n',
            'new.sh': b'a\nB\nc\nd\n',
        }
        g_modes = {'app.sh': 0o755, 'bin': 0o755, 'bin2': 0o755, 'keep.sh': 0o755, 'gone.sh': 0o755, 'old.sh': 0o755}
        b_modes = {'app.sh': 0o644, 'bin': 0o644, 'bin2': 0o644, 'keep.sh': 0o755, 'added.sh': 0o755, 'new.sh': 0o644}
        slots, groups = plan(good, bad, g_modes, b_modes)
        edits = [line for group in groups for edit in group for line in refine(edit)]
        by_path = {slots[e.slot].new or slots[e.slot].old: [] for e in edits}
        for e in edits:
            by_path[slots[e.slot].new or slots[e.slot].old].append(e)
        # mode-only text and binary files get a single 'mode' edit, never 'whole'
        self.assertEqual([e.kind for e in by_path['app.sh']], ['mode'])
        self.assertEqual([e.kind for e in by_path['bin']], ['mode'])
        self.assertEqual(describe(by_path['app.sh'][0], slots, good, None, g_modes, b_modes),
                         '  app.sh: 755 in GOOD, 644 in BAD\n')
        self.assertEqual(describe(by_path['bin'][0], slots, good, None, g_modes, b_modes),
                         '  bin: 755 in GOOD, 644 in BAD\n')
        # binary file with both bytes and mode changed keeps them independent
        self.assertEqual([e.kind for e in by_path['bin2']], ['whole', 'mode'])
        only_mode = [e for e in by_path['bin2'] if e.kind == 'mode']
        only_whole = [e for e in by_path['bin2'] if e.kind == 'whole']
        self.assertEqual(materialize(slots, only_mode, good, bad)['bin2'], good['bin2'])
        self.assertEqual(materialize_modes(slots, only_mode, g_modes, b_modes)['bin2'], 0o644)
        self.assertEqual(materialize(slots, only_whole, good, bad)['bin2'], bad['bin2'])
        self.assertEqual(materialize_modes(slots, only_whole, g_modes, b_modes)['bin2'], 0o755)
        # all edits give BAD's modes; none give GOOD's modes
        self.assertEqual(materialize_modes(slots, edits, g_modes, b_modes), b_modes)
        self.assertEqual(materialize_modes(slots, [], g_modes, b_modes), g_modes)
        # renamed file with mode edit only keeps old name with new mode
        rename_mode = [e for e in by_path['new.sh'] if e.kind == 'mode']
        self.assertEqual(materialize_modes(slots, rename_mode, g_modes, b_modes)['old.sh'], 0o644)
        self.assertNotIn('new.sh', materialize_modes(slots, rename_mode, g_modes, b_modes))


def fake_git(files):
    """subprocess.run as git answers `ls-tree -r -z` and `cat-file --batch` for a tree holding `files` (name: bytes);
    git itself refuses to store some of these names, a crafted repository can still hold them."""
    ids = {name: hashlib.sha1(name.encode()).hexdigest().encode() for name in files}
    content = {ids[name]: data for name, data in files.items()}

    def run(args, input=None, **_):
        if 'ls-tree' in args:
            out = b''.join(b'100644 blob ' + ids[name] + b'\t' + name.encode() + b'\0' for name in files)
        else:
            out = b''.join(i + b' blob %d\n' % len(content[i]) + content[i] + b'\n' for i in (input or b'').split())
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr=b'')
    return run


class InputTest(unittest.TestCase):
    def test_read_env(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'x.env')
            with open(path, 'wb') as f:
                f.write(b'# comment\r\n\r\nexport A=1\r\nB=x=y\r\n  C = spaced \r\nEMPTY=\r\n')
            env = read_env(path)
        key = (lambda k: k.upper()) if os.name == 'nt' else (lambda k: k)
        self.assertEqual(env, {key('A'): '1', key('B'): 'x=y', key('C '): ' spaced ', key('EMPTY'): ''})

    def test_revision_starting_with_a_dash_is_refused(self):
        with self.assertRaises(SystemExit):
            load('--output=/tmp/evil')

    def test_revision_with_paths_outside_its_tree_is_refused(self):
        # git itself never stores such names, but a crafted archive could; nothing may be written outside the work folder
        evil_names = ['../outside.txt', '/etc/whittle-test', 'a/../../outside.txt']
        if os.name == 'nt':  # names git allows on Linux, which Windows reads as a way out or a drive
            evil_names += ['a\\..\\..\\outside.txt', 'C:/outside.txt', 'C:outside.txt']
        for evil in evil_names:
            with mock.patch.object(subprocess, 'run', side_effect=fake_git({evil: b'bad'})):
                with self.assertRaises(SystemExit) as refused:
                    load('v1.0')
            self.assertIn('paths outside its own tree', str(refused.exception))

    @unittest.skipUnless(os.name == 'nt', 'Windows resolves NUL to \\\\.\\NUL, on another drive')
    def test_a_device_path_on_another_drive_is_refused_on_windows(self):
        # NUL has no drive part of its own, so it passes splitdrive(); Windows's abspath() resolves it to \\.\NUL,
        # which makes commonpath() raise ValueError across drives; escapes() must still refuse it
        for name in ('NUL', 'sub/NUL'):
            self.assertFalse(any(os.path.splitdrive(p)[0] for p in name.split('/')), name)
            self.assertTrue(escapes(name), name)
            with mock.patch.object(subprocess, 'run', side_effect=fake_git({name: b'bad'})):
                with self.assertRaises(SystemExit, msg=name) as refused:
                    load('v1.0')
            self.assertIn('paths outside its own tree', str(refused.exception))

    def test_env_dumps_in_utf16_or_with_a_bom(self):
        # held-out attack: `set > good.env` in PowerShell 5 writes UTF-16 with a BOM, Notepad UTF-8 with one; read as
        # plain UTF-8 the first name was lost, and the diff found nothing
        key = (lambda k: k.upper()) if os.name == 'nt' else (lambda k: k)
        for encoding, bom in (('utf-16-le', '\ufeff'), ('utf-16-be', '\ufeff'), ('utf-8', '\ufeff'), ('utf-8', '')):
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, 'x.env')
                with open(path, 'wb') as f:
                    f.write((bom + 'TRIGGER=1\r\nOTHER=a b\r\n').encode(encoding))
                self.assertEqual(read_env(path), {key('TRIGGER'): '1', key('OTHER'): 'a b'}, encoding + bom)

    @unittest.skipUnless(os.name == 'nt', 'a \\ in a git name is part of the name on Linux and macOS')
    def test_a_name_with_a_backslash_is_refused_on_windows(self):
        # held-out attack: git (core.protectNTFS off) archived sub\\evil.txt, and Windows wrote it as sub/evil.txt
        with mock.patch.object(subprocess, 'run', side_effect=fake_git({'sub\\evil.txt': b'bad'})):
            with self.assertRaises(SystemExit) as refused:
                load('v1.0')
        self.assertIn('a name with \\ in it, which Windows reads as a folder', str(refused.exception))

    @unittest.skipUnless(os.name == 'nt', 'these are ordinary names on Linux and macOS')
    def test_names_windows_cannot_write_are_refused(self):
        # held-out attack: written as they were, a.txt:evil went into a hidden stream of a.txt ("BAD passes"), and
        # a.txt::$DATA overwrote a.txt, then removed GOOD's; git's core.protectNTFS refuses all of these in a checkout
        for name, why in (('a.txt:evil', 'not allow'), ('a.txt::$DATA', 'not allow'), ('q?.txt', 'not allow'),
                          ('sub/COM1', 'device'), ('conout$', 'device'), ('aux.txt', 'device'), ('Nul .json', 'device'),
                          ('trail.', 'at its end'), ('dir /x.txt', 'at its end')):
            with mock.patch.object(subprocess, 'run', side_effect=fake_git({'ok.txt': b'', name: b'bad'})):
                with self.assertRaises(SystemExit, msg=name) as refused:
                    load('v1.0')
            self.assertIn(f'holds {name}, a name with ', str(refused.exception))
            self.assertIn(why, str(refused.exception), name)
        fine = ('com10.txt', 'auxiliary.txt', 'con-fig', 'a.b.c', 'lpt0', '.hidden')  # close to a device, but not one
        with mock.patch.object(subprocess, 'run', side_effect=fake_git({n: b'x' for n in fine})):
            self.assertEqual(sorted(load('v1.0')), sorted(fine))

    @unittest.skipUnless(os.name == 'nt', 'git refuses .GIT and GIT~1 on Windows only')
    def test_git_dir_names_are_refused_on_windows(self):
        # held-out attack: .GIT/file.txt or its 8.3 short name GIT~1/file.txt written into a run's folder makes git
        # commands there treat it as a repository; git for Windows refuses those path components in any case
        for name in ('.git/file.txt', '.GIT/file.txt', 'sub/.Git/config', '.GIT',
                     'GIT~1/file.txt', 'sub/git~1/x', 'GIT~1'):
            with mock.patch.object(subprocess, 'run', side_effect=fake_git({'ok.txt': b'', name: b'bad'})):
                with self.assertRaises(SystemExit, msg=name) as refused:
                    load('v1.0')
            self.assertIn(f'holds {name}, a name with ', str(refused.exception))
            self.assertIn('.git', str(refused.exception), name)
        fine = ('.gitignore', '.gitmodules', '.gitattributes', 'my.git/x', 'git/x', 'GIT~2/x', 'GIT~1.txt')
        with mock.patch.object(subprocess, 'run', side_effect=fake_git({n: b'x' for n in fine})):
            self.assertEqual(sorted(load('v1.0')), sorted(fine))

    def test_write_file_overwrites_hidden_and_truncates(self):
        # held-out attack: opening an existing Hidden or System file with 'wb' (CREATE_ALWAYS) fails on Windows;
        # write_file falls back to 'r+b' and truncates, without masking a PermissionError on a missing file
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'ans.txt')
            write_file(path, b'old contents longer than answer')
            real_open = open

            def deny_wb(file, mode='r', *args, **kwargs):
                if mode == 'wb':
                    raise PermissionError(13, 'Permission denied', file)
                return real_open(file, mode, *args, **kwargs)
            with mock.patch('builtins.open', side_effect=deny_wb):
                write_file(path, b'BOOM')
            with open(path, 'rb') as f:
                self.assertEqual(f.read(), b'BOOM')  # truncated, not 'BOOMcontents...'
            missing = os.path.join(folder, 'missing.txt')
            with mock.patch('builtins.open', side_effect=deny_wb):
                with self.assertRaises(PermissionError):  # never turned into FileNotFoundError
                    write_file(missing, b'x')
            if os.name == 'nt':
                write_file(path, b'old hidden contents')
                subprocess.run(['attrib', '+H', '+S', path], check=True)
                try:
                    write_file(path, b'OK')
                    with open(path, 'rb') as f:
                        self.assertEqual(f.read(), b'OK')
                finally:
                    subprocess.run(['attrib', '-H', '-S', path], check=True)

    def test_shrink_prints_answer_when_saving_fails(self):
        # held-out attack: if saving the answer fails (locked file, mid-search error), whittle must never lose the
        # answer: print it (even past the 400-byte preview cap), name the file and why on stderr, and exit 1
        real_open = open
        with tempfile.TemporaryDirectory() as folder:
            for name, text, extra, want in (
                ('short.txt', 'a\nb\nBOOM\nc\n', [], 'BOOM'),
                ('long.txt', 'x' * 500 + '\nBOOM\n', ['--max-runs', '6'], 'x' * 500 + '\nBOOM\n'),
            ):
                path = os.path.join(folder, name)
                answer = os.path.join(folder, name.replace('.txt', '.whittled.txt'))
                with open(path, 'w') as f:
                    f.write(text)

                def deny_answer(file, mode='r', *args, **kwargs):
                    # tempfile opens by descriptor (an int) through the same open on Python 3.9
                    if not isinstance(file, int) and os.fspath(file) == answer and ('w' in mode or '+' in mode):
                        raise PermissionError(13, 'Permission denied', os.fspath(file))
                    return real_open(file, mode, *args, **kwargs)
                out, err = io.StringIO(), io.StringIO()
                with mock.patch('builtins.open', side_effect=deny_answer), \
                        mock.patch('io.open', side_effect=deny_answer), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = main(['shrink', path, *extra, '--', sys.executable, '-c',
                                         'import sys; sys.exit("BOOM" in open(sys.argv[1]).read())', '{}'])
                self.assertEqual(code, 4, out.getvalue() + err.getvalue())
                self.assertIn('; not saved\n', out.getvalue())
                self.assertIn('---\n' + want, out.getvalue())
                self.assertIn(f'whittle: could not write {answer}: Permission denied', err.getvalue())

    @unittest.skipUnless(os.name == 'nt', 'the 260-character path limit is Windows only')
    def test_a_path_past_windows_limit_says_so(self):
        # held-out attack: a revision whose deepest path is 228 characters ended in "The system cannot find the path
        # specified" for a folder that exists; the cause was the 260-character limit (LongPathsEnabled off)
        deep = 'C:\\' + '\\'.join(['d' * 50] * 6)
        for path, hint in ((deep, True), ('C:\\short', False)):
            with mock.patch('whittlelib.cli.diff', side_effect=FileNotFoundError(3, 'The system cannot find the '
                                                                                  'path specified', path)):
                with self.assertRaises(SystemExit) as stopped:
                    main(['diff', 'a', 'b', '--', 'x'])
            said = str(stopped.exception)
            self.assertIn('cannot find the path specified', said)
            self.assertEqual('past the 260 Windows allows' in said, hint, said)

    def test_revision_with_ordinary_paths_loads(self):
        names = ('src/a.py', 'a..b/c.txt', 'top.txt')  # `..` inside a name is not a way out
        with mock.patch.object(subprocess, 'run', side_effect=fake_git({n: n.encode() for n in names})):
            files = load('v1.0')
        self.assertEqual(files, {'src/a.py': b'src/a.py', 'a..b/c.txt': b'a..b/c.txt', 'top.txt': b'top.txt'})

    def test_an_object_git_cannot_read_is_one_sentence(self):
        # a partial clone that is offline answers "<id> missing" for a file it does not hold; that was an IndexError
        def run(args, input=None, **_):
            out = b'100644 blob ' + b'a' * 40 + b'\tx.txt\0' if 'ls-tree' in args else b'a' * 40 + b' missing\n'
            return subprocess.CompletedProcess(args, 0, stdout=out, stderr=b'')
        with mock.patch.object(subprocess, 'run', side_effect=run):
            with self.assertRaises(SystemExit) as refused:
                load('v1.0')
        self.assertIn('git could not read x.txt in v1.0', str(refused.exception))

    def test_load_a_folder_skips_git(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in ['src/a.py', '.git/config', 'b.txt']:
                os.makedirs(os.path.dirname(os.path.join(folder, path)), exist_ok=True)
                with open(os.path.join(folder, path), 'wb') as f:
                    f.write(path.encode())
            self.assertEqual(load(folder), {'b.txt': b'b.txt', 'src/a.py': b'src/a.py'})

    def test_a_folder_walk_needs_no_windows_only_names(self):
        # the stat module has IO_REPARSE_TAG_* (junctions) on Windows only: reading them for every folder crashed each
        # folder walk on Linux and macOS, unseen by the Windows runs; here they are hidden on any system
        import stat
        no_tags = SimpleNamespace(**{name: getattr(stat, name) for name in dir(stat)
                                     if not name.startswith(('__', 'IO_REPARSE_TAG_'))})
        with tempfile.TemporaryDirectory() as folder, mock.patch('whittlelib.files.stat', no_tags):
            os.makedirs(os.path.join(folder, 'src'))
            with open(os.path.join(folder, 'src', 'a.py'), 'wb') as f:
                f.write(b'x')
            self.assertEqual(load(folder), {'src/a.py': b'x'})


class LargeTreeTest(unittest.TestCase):
    def test_a_large_tree_gets_fewer_parallel_runs(self):
        # every parallel run needs its own copy of the tree; past the budget whittle runs fewer at a time
        with tempfile.TemporaryDirectory() as folder:
            for side in ('good', 'bad'):
                for i in range(6):
                    path = os.path.join(folder, side, f'f{i}.txt')
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, 'w') as f:
                        f.write('BOOM' if side == 'bad' and i == 3 else 'ok')
            check = 'import sys; sys.exit("BOOM" in open("f3.txt").read())'
            argv = ['diff', os.path.join(folder, 'good'), os.path.join(folder, 'bad'), '-j', '8', '--', sys.executable,
                    '-c', check]
            out = io.StringIO()
            with mock.patch('whittlelib.diff.COPIED_FILES', 12), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = main(argv)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('6 files in GOOD and BAD: 2 runs at a time', out.getvalue())
        self.assertIn('f3.txt:1', out.getvalue())

    def test_a_small_good_against_a_large_bad_gets_fewer_parallel_runs(self):
        # the budget counted GOOD's files only; a 1-file GOOD against a 7,000-file BAD at -j 16 could
        # copy 112,000 files at once. A candidate holds at most every file of GOOD and of BAD.
        with tempfile.TemporaryDirectory() as folder:
            for side, count in (('good', 1), ('bad', 12)):
                for i in range(count):
                    path = os.path.join(folder, side, f'f{i}.txt')
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, 'w') as f:
                        f.write('BOOM' if i == 3 else 'ok')
            argv = ['diff', os.path.join(folder, 'good'), os.path.join(folder, 'bad'), '-j', '8', '--', sys.executable,
                    '-c', 'import os, sys; sys.exit(os.path.exists("f3.txt") and "BOOM" in open("f3.txt").read())']
            out = io.StringIO()
            with mock.patch('whittlelib.diff.COPIED_FILES', 24), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = main(argv)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('12 files in GOOD and BAD: 2 runs at a time', out.getvalue())
        self.assertIn('f3.txt: added', out.getvalue())


class StageTest(unittest.TestCase):
    """A run's work folder holds its candidate's files and nothing a run before it left there."""

    def setUp(self):
        self.runner = Runner([sys.executable], SimpleNamespace(timeout=None, jobs=1, match=None))
        self.addCleanup(self.runner.close)

    def test_a_rewrite_in_the_same_clock_tick_is_seen_by_its_content(self):
        # Linux moves a file's times in steps of about 4 ms; a fast run (a C program) that rewrote a file
        # in place within the step in which whittle wrote it left time, size and change time as they were, and 6 runs
        # in 15 saw the rewritten file. A clock that does not move is played here by handing back the old stamps.
        folder = self.runner.workspace.stage({'cfg.txt': b'one\n'})  # one file: one tick of a clock that stands still
        path = os.path.join(folder, 'cfg.txt')
        walk = survey
        frozen = walk(folder)
        with open(path, 'r+b') as f:
            f.write(b'ONE\n')

        def same_clock(at):
            return frozen
        with mock.patch('whittlelib.workspace.survey', same_clock):
            self.runner.workspace.stage({'cfg.txt': b'one\n'})
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'one\n')

    def test_a_rewrite_out_of_the_latest_tick_is_seen_by_its_size(self):
        # a file whittle did not write in its latest clock tick is trusted by its stamp; a run that rewrote it at
        # another size and put the old modification time back is seen by the size (on Windows, where no change time
        # moves, by the size alone)
        folder = self.runner.workspace.stage({'cfg.txt': b'one\n'})
        path = os.path.join(folder, 'cfg.txt')
        before = os.stat(path)
        self.runner.workspace.latest[folder] = before.st_mtime_ns + before.st_ctime_ns + 10 ** 12  # far later writes since
        with open(path, 'wb') as f:
            f.write(b'one and more\n')
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.runner.workspace.stage({'cfg.txt': b'one\n'})
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'one\n')

    @unittest.skipIf(os.name == 'nt', 'Windows has no folder a program cannot open or write in by its mode')
    def test_folders_a_run_made_read_only_or_unreadable_still_go(self):
        # rmtree's retry made a file write-only (chmod 0200) and took r-x from a folder; a folder a run
        # left at 555 or 000 kept the work folder in /tmp
        folder = self.runner.workspace.stage({'sub/f.txt': b'one'})
        for name in ('made', 'made2/deep'):
            os.makedirs(os.path.join(folder, name))
            with open(os.path.join(folder, name, 'x'), 'w'):
                pass
        for name, mode in (('made2/deep', 0o500), ('made2', 0o500), ('sub', 0o555), ('made', 0)):
            os.chmod(os.path.join(folder, name), mode)
        rmtree(folder)
        self.assertFalse(os.path.lexists(folder))

    @unittest.skipUnless(os.name == 'posix', 'POSIX permission bits only')
    def test_stage_keeps_permission_bits_drops_setuid_setgid_and_updates_mode_changes(self):
        import stat
        folder = self.runner.workspace.stage({'app.sh': b'#!/bin/sh\necho ok\n'}, modes={'app.sh': 0o6755})
        target = os.path.join(folder, 'app.sh')
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o755)
        # same bytes, different wanted mode in the same work folder must update permissions
        self.runner.workspace.stage({'app.sh': b'#!/bin/sh\necho ok\n'}, modes={'app.sh': 0o644})
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o644)
        # a run that chmods the staged copy must get its wanted mode back on the next restage
        os.chmod(target, 0o600)
        self.runner.workspace.stage({'app.sh': b'#!/bin/sh\necho ok\n'}, modes={'app.sh': 0o755})
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o755)


class ProgressTest(unittest.TestCase):
    def runner(self, live):
        options = SimpleNamespace(jobs=1, timeout=None, match=None, any_failure=False, runs=1, max_runs=0)
        runner = Runner([sys.executable], options)
        self.addCleanup(runner.close)
        runner.progress.live = live
        return runner

    def test_a_terminal_gets_one_line_that_is_cleared_at_the_end(self):
        runner, err = self.runner(live=True), io.StringIO()
        with contextlib.redirect_stderr(err):
            runner.progress.show('round 1 of 2: 5 pieces left')
            runner.processes.extend([None] * 1234)
            runner.progress.show()  # within a second of the last line: not drawn again
            runner.progress.drawn_at -= 2
            runner.progress.show()
            runner.progress.show('')
        runner.processes.clear()  # they stood in for runs; close() must not try to stop them
        self.assertEqual(err.getvalue().split('\r'), ['', '  round 1 of 2: 5 pieces left, 0 runs so far',
                                                       '  round 1 of 2: 5 pieces left, 1,234 runs so far',
                                                       ' ' * 48, ''])

    def test_one_piece_and_one_run_are_singular(self):
        runner, err = self.runner(live=True), io.StringIO()
        with contextlib.redirect_stderr(err):
            runner.progress.show(f"round 1 of 1: {plural(1, 'piece')} left")
            runner.processes.append(None)
            runner.progress.drawn_at -= 2
            runner.progress.show()
            runner.progress.show('')
        runner.processes.clear()
        self.assertEqual(err.getvalue().split('\r')[1:3], ['  round 1 of 1: 1 piece left, 0 runs so far',
                                                          '  round 1 of 1: 1 piece left, 1 run so far '])  # padded over the longer line
        self.assertEqual([plural(0, 'piece'), plural(2, 'piece'), plural(1234, 'piece')],
                         ['0 pieces', '2 pieces', '1,234 pieces'])

    def test_a_long_search_says_once_that_ctrl_c_keeps_the_smallest_case(self):
        # a slow test runner (Jest, about a second a run) can keep a search going for minutes; after a minute the
        # terminal is told, on a line of its own and only once, that Ctrl-C keeps the smallest failing case so far
        runner, err = self.runner(live=True), io.StringIO()
        progress = runner.progress
        with contextlib.redirect_stderr(err):
            progress.show('round 1 of 2: 5 pieces left')
            progress.began -= HINT_AFTER - 1  # a second short of the minute: not yet
            progress.drawn_at -= 2
            progress.show()
            self.assertNotIn('Ctrl-C', err.getvalue())
            progress.began -= 2  # past the minute
            progress.drawn_at -= 2
            progress.show()
            progress.show('round 2 of 2: 3 pieces left')
            progress.drawn_at -= 2
            progress.show()
            progress.show('')
        text = err.getvalue()
        self.assertEqual(text.count('Ctrl-C'), 1)
        line = '  round 1 of 2: 5 pieces left, 0 runs so far'
        self.assertIn('\r' + ' ' * len(line) + '\r' + HINT + '\n\r' + line, text)  # the line cleared, the hint, the line
        self.assertIn('smallest failing case found so far', HINT)

    def test_a_log_or_a_pipe_gets_nothing(self):
        runner, err = self.runner(live=False), io.StringIO()
        with contextlib.redirect_stderr(err):
            runner.progress.show('round 1 of 2: 5 pieces left')
            runner.progress.show('')
        self.assertEqual(err.getvalue(), '')


class WaitTest(unittest.TestCase):
    """How whittle waits on runs and stops them: a hang with no timeout set is never silent, Ctrl-C is never held
    up by it, and no run outlives whittle."""

    def runner(self):
        options = SimpleNamespace(jobs=2, timeout=None, match=None, any_failure=False, runs=1, max_runs=0)
        runner = Runner([sys.executable], options)
        self.addCleanup(runner.close)
        return runner

    def sleeper(self, seconds, jobs=2):
        """A Runner whose command sleeps `seconds`, with no timeout set."""
        options = SimpleNamespace(jobs=jobs, timeout=None, match=None, any_failure=False, runs=1, max_runs=0)
        runner = Runner([sys.executable, '-c', f'import time; time.sleep({seconds})'], options)
        self.addCleanup(runner.close)
        return runner

    def test_a_run_with_no_timeout_says_it_is_waiting(self):
        runner, err = self.sleeper(2.2), io.StringIO()
        with mock.patch('whittlelib.runner.NOTICE', 0.5), contextlib.redirect_stderr(err):
            self.assertEqual(len(runner.map(lambda x: runner.run(), [1, 2])), 2)
            runner.map(lambda x: runner.run(), [1])  # said once per whittle run, not once per wait
        self.assertEqual(err.getvalue().count('there is no --timeout, so whittle waits'), 1, err.getvalue())

    def test_short_runs_one_after_another_are_no_hang(self):
        # four runs of 0.4 s on one worker take 2 s together, but no run goes on for the 0.9 s of the notice
        runner, err = self.sleeper(0.4, jobs=1), io.StringIO()
        with mock.patch('whittlelib.runner.NOTICE', 0.9), contextlib.redirect_stderr(err):
            runner.map(lambda x: runner.run(), [1, 2, 3, 4])
        self.assertEqual(err.getvalue(), '')

    def test_a_run_under_a_timeout_says_nothing(self):
        runner, err = self.sleeper(1.5), io.StringIO()
        runner.timeout = 5
        with mock.patch('whittlelib.runner.NOTICE', 0.2), contextlib.redirect_stderr(err):
            runner.map(lambda x: runner.run(), [1])
        self.assertEqual(err.getvalue(), '')

    def test_ctrl_c_is_not_held_up_by_a_run_that_hangs(self):
        # Ctrl-C arrives while a run hangs; on Windows, before Python 3.14, one long wait for it could not be broken.
        # interrupt_main() sets the same flag a real Ctrl-C sets, and wakes no wait on any system.
        runner, release = self.runner(), threading.Event()
        self.addCleanup(release.set)
        threading.Timer(0.5, _thread.interrupt_main).start()
        start = time.monotonic()
        with self.assertRaises(KeyboardInterrupt):
            runner.map(lambda x: release.wait(20), [1, 2])
        self.assertLess(time.monotonic() - start, 5)

    def test_ctrl_c_in_the_first_runs_exits_130_and_kills_them(self):
        # Ctrl-C while the command hangs before any search (no timeout is set yet): exit 130, every run and the
        # process each one started is gone, and so are the work folders.
        hang = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures', 'hang.py')
        with tempfile.TemporaryDirectory() as folder:
            data, pids, work = (os.path.join(folder, name) for name in ('in.txt', 'pid', 'work'))
            with open(data, 'w') as f:
                f.write('loop\n')
            os.makedirs(work)
            threading.Timer(2, _thread.interrupt_main).start()
            start = time.monotonic()
            with mock.patch.object(tempfile, 'tempdir', work), contextlib.redirect_stdout(io.StringIO()):
                code = main(['check', '--runs', '2', '-j', '2', '--', sys.executable, hang, data, pids])
            self.assertEqual(code, 130)
            self.assertLess(time.monotonic() - start, 15)  # the runs would hang for 60 s
            children = []
            for name in [n for n in os.listdir(folder) if n.startswith('pid.')]:
                with open(os.path.join(folder, name)) as f:
                    children.append(int(f.read()))
            self.assertEqual(len(children), 2)  # both runs had started their child before the Ctrl-C
            time.sleep(0.5)
            self.assertEqual([pid for pid in children if alive(pid)], [])
            self.assertEqual(os.listdir(work), [])

    def test_ctrl_c_stops_a_runaway_match_pattern(self):
        # the search runs in a helper process, so Ctrl-C still reaches whittle while (a+)+b backtracks; in-process
        # the regex engine held Python's lock and nothing ran until it ended. A child process runs it, so a whittle
        # that hangs fails this test after 60 s instead of hanging the suite.
        script = ('import sys, threading, time, _thread\n'
                  f'sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r})\n'
                  'import whittle\n'
                  'threading.Timer(3, _thread.interrupt_main).start()\n'
                  'start = time.monotonic()\n'
                  "code = whittle.main(['check', '--runs', '1', '--match', '(a+)+b', '--', sys.executable, '-c',"
                  " \"print('a' * 40000)\"])\n"
                  "print('exit', code, 'after', time.monotonic() - start, flush=True)\n")
        done = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
        said = re.search(r'exit (\d+) after ([\d.]+)', done.stdout)
        self.assertTrue(said, done.stdout + done.stderr)
        self.assertEqual(said[1], '130')
        self.assertLess(float(said[2]), 8)  # MATCH_LIMIT is 10 s: this is Ctrl-C, not the limit

    def test_no_run_starts_once_whittle_is_closing(self):
        runner = self.runner()
        runner.closing = True
        with self.assertRaises(Stop):
            runner.run()
        self.assertEqual(runner.processes, [])

    def test_a_run_that_starts_while_whittle_closes_is_killed(self):
        # close() lists the runs to kill while a worker thread may be starting one; that run must end itself
        options = SimpleNamespace(jobs=1, timeout=60, match=None, any_failure=False, runs=1, max_runs=0)
        runner = Runner([sys.executable, '-c', 'import time; time.sleep(60)'], options)
        self.addCleanup(runner.close)
        real_popen = subprocess.Popen

        def popen_as_close_begins(*args, **kwargs):
            proc = real_popen(*args, **kwargs)
            runner.closing = True
            return proc
        start = time.monotonic()
        with mock.patch.object(subprocess, 'Popen', popen_as_close_begins):
            runner.run()
        self.assertLess(time.monotonic() - start, 30)
        self.assertIsNotNone(runner.processes[0].poll())

    @staticmethod
    def ctrl_c_as_a_candidate_hangs(runs, hangs, noted):
        """Press Ctrl-C (interrupt_main) as soon as a search candidate starts to hang, and note when and how many runs
        had started. Each hanging candidate leaves a file in `hangs`; only one at most 0.5 s old counts: the run hangs
        for the 2 s of --timeout, and whittle takes a Ctrl-C within a second (it waits on its runs a second at a time),
        so no run can end and let the next one start in between. Counting runs a fixed time after the n-th run began
        raced under load: that run had already timed out and the next had started (8 != 7)."""
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            now = time.time()
            if any(now - os.path.getmtime(os.path.join(hangs, name)) < 0.5 for name in os.listdir(hangs)):
                break
            time.sleep(0.02)
        noted.append((time.monotonic(), len(os.listdir(runs))))
        _thread.interrupt_main()

    def test_ctrl_c_during_search_exits_130_stops_at_once_and_keeps_best(self):
        # Ctrl-C during a hanging search run must stop at once, exit 130, launch no check runs, delete work folders,
        # and keep the smallest failing case found so far (without calling it verified)
        with tempfile.TemporaryDirectory() as folder:
            runs, hangs, work = (os.path.join(folder, name) for name in ('runs', 'hangs', 'work'))
            for made in (runs, hangs, work):
                os.makedirs(made)
            data = os.path.join(folder, 'in.txt')
            with open(data, 'w') as f:
                f.write('a\nb\nHANG\nc\n')
            hanger = os.path.join(folder, 'hanger.py')
            with open(hanger, 'w') as f:  # shrink's input and diff's BAD hang too: only a candidate is marked
                f.write('import os, sys, time, uuid\n'
                        'data = open(sys.argv[1]).read()\n'
                        'open(os.path.join(sys.argv[2], uuid.uuid4().hex), "w").close()\n'
                        'if "HANG" in data:\n'
                        '    if data not in ("a\\nb\\nHANG\\nc\\n", "a\\nHANG\\nc\\n"):\n'
                        '        open(os.path.join(sys.argv[3], uuid.uuid4().hex), "w").close()\n'
                        '    time.sleep(5)\n')
            ctrl_c_at = []
            threading.Thread(target=self.ctrl_c_as_a_candidate_hangs, args=(runs, hangs, ctrl_c_at),
                             daemon=True).start()
            out = io.StringIO()
            with mock.patch.object(tempfile, 'tempdir', work), contextlib.redirect_stdout(out):
                code = main(['shrink', data, '--runs', '2', '--timeout', '2', '-j', '1', '--',
                                     sys.executable, hanger, '{}', runs, hangs])
            after = time.monotonic() - ctrl_c_at[0][0]
            self.assertEqual(code, 130, out.getvalue())
            # up to 1 s for whittle to take the Ctrl-C, then the run's processes are killed and the work folders
            # deleted: 3.37 s once in WSL with two suites running. That no run started after it is the count below.
            self.assertLess(after, 5.0, f'ran {after:.2f}s after Ctrl-C')
            self.assertEqual(len(os.listdir(runs)), ctrl_c_at[0][1], 'launched runs after Ctrl-C')
            self.assertEqual(os.listdir(work), [])
            self.assertIn('not verified: stopped by Ctrl-C', out.getvalue())
            self.assertNotIn('\nverified:', out.getvalue())
            self.assertTrue(os.path.isfile(os.path.join(folder, 'in.unverified.txt')))  # its name says it is not verified
            self.assertFalse(os.path.exists(os.path.join(folder, 'in.whittled.txt')))
            # diff too: Ctrl-C during search exits 130 with no verification runs
            runs_d, hangs_d = os.path.join(folder, 'runs_d'), os.path.join(folder, 'hangs_d')
            os.makedirs(runs_d)
            os.makedirs(hangs_d)
            good, bad = os.path.join(folder, 'g.txt'), os.path.join(folder, 'b.txt')
            with open(good, 'w') as f:
                f.write('a\nb\n')
            with open(bad, 'w') as f:
                f.write('a\nHANG\nc\n')
            ctrl_c_d = []
            threading.Thread(target=self.ctrl_c_as_a_candidate_hangs, args=(runs_d, hangs_d, ctrl_c_d),
                             daemon=True).start()
            out_d = io.StringIO()
            with mock.patch.object(tempfile, 'tempdir', work), contextlib.redirect_stdout(out_d):
                code_d = main(['diff', good, bad, '--runs', '2', '--timeout', '2', '-j', '1', '--',
                                       sys.executable, hanger, '{}', runs_d, hangs_d])
            self.assertEqual(code_d, 130, out_d.getvalue())
            self.assertLess(time.monotonic() - ctrl_c_d[0][0], 5.0)  # as for shrink above
            self.assertEqual(len(os.listdir(runs_d)), ctrl_c_d[0][1])
            self.assertIn('not verified: stopped by Ctrl-C', out_d.getvalue())
            self.assertEqual(os.listdir(work), [])

    def test_kill_tree_ends_a_tree_without_a_job(self):
        # a run with no Job Object (Windows refused one) is ended by taskkill /T, its whole tree; POSIX: its group
        with tempfile.TemporaryDirectory() as folder:
            pid = os.path.join(folder, 'pid')
            tree = ('import subprocess, sys, time\nchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])\n'
                    f'open({pid!r}, "w").write(str(child.pid))\ntime.sleep(30)\n')
            proc = subprocess.Popen([sys.executable, '-c', tree], **NEW_GROUP)
            try:
                deadline = time.monotonic() + 20
                while not (os.path.exists(pid) and pathlib.Path(pid).read_text()) and time.monotonic() < deadline:
                    time.sleep(0.05)
                child = int(pathlib.Path(pid).read_text())
                kill_tree(proc)
                time.sleep(0.5)
                if os.name == 'nt':
                    alive = str(child) in subprocess.run(['tasklist', '/FI', f'PID eq {child}', '/NH'],
                                                         capture_output=True, text=True).stdout
                else:
                    alive = subprocess.run(['kill', '-0', str(child)], capture_output=True).returncode == 0
                self.assertFalse(alive, 'the run was killed, its child was not')
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

    def test_kill_tree_falls_back_when_tree_kill_fails(self):
        # if taskkill (Windows) or killpg (POSIX) fails, kill_tree must still kill proc and bound proc.wait()
        proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(5)'], **NEW_GROUP)
        try:
            start = time.monotonic()
            if os.name == 'nt':
                fail = subprocess.CompletedProcess(['taskkill'], 1, stdout=b'', stderr=b'denied')
                with mock.patch.object(subprocess, 'run', return_value=fail):
                    kill_tree(proc)
            else:
                with mock.patch.object(os, 'killpg', side_effect=OSError('denied')):
                    kill_tree(proc)
            self.assertLess(time.monotonic() - start, 2.5)
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        # and if proc.wait still times out, kill_tree must not hang or raise
        stub = mock.Mock(pid=12345)
        stub.wait.side_effect = subprocess.TimeoutExpired(['x'], 5)
        patcher = (mock.patch.object(subprocess, 'run', side_effect=OSError('no taskkill'))
                   if os.name == 'nt' else mock.patch.object(os, 'killpg', side_effect=OSError('denied')))
        with patcher:
            kill_tree(stub)
        stub.kill.assert_called_once()
        self.assertTrue(stub.wait.call_args.args or 'timeout' in stub.wait.call_args.kwargs)


class MixedOutputTest(unittest.TestCase):
    """Outputs that mix other lines into the failure: the input's saved name in any spelling, interleaved logs,
    every error-report shape, compiler detail lines, whittle's run folders and work-folder errors, random and
    reordered messages; and the rounds such inputs need (diff's line pairing, letters, comma items)."""

    def test_the_inputs_saved_name_in_any_spelling_is_no_new_line_and_a_new_one_still_is(self):
        # pylint's module name, Java/C# stems, dotted paths, quoted, lower-cased
        with tempfile.TemporaryDirectory(prefix='whittle-') as tmp:
            scope = InputScope(tmp, paths=[os.path.join(tmp, 'Prog.java'),
                                           os.path.join(tmp, 'Prog.whittled.java')],
                               names=['Prog.java', 'Prog.whittled.java'])
            py_scope = InputScope(tmp, paths=[os.path.join(tmp, 'prog.py'),
                                              os.path.join(tmp, 'prog.whittled.py')],
                                  names=['prog.py', 'prog.whittled.py'])
            orig = '************* Module prog\nprog.py:21:18: E0602: Undefined variable \'unit\'\n'
            ans = '************* Module prog.whittled\nprog.whittled.py:1:0: E0602: ' \
                  'Undefined variable \'unit\'\n'
            self.assertEqual(Lines([orig], Source('unit'), py_scope).new([ans]), '')
            # dotted module path, quoted stem, and lower-cased / class-style stem
            for before, after, sc in (
                ('Module pkg.prog\nerror: bad\n', 'Module pkg.prog.whittled\nerror: bad\n',
                 py_scope),
                ('Module prog\nerror: bad\n', 'Module prog.whittled.prog\nerror: bad\n',
                 py_scope),
                ("in module 'prog'\nerror: bad\n", "in module 'prog.whittled'\nerror: bad\n",
                 py_scope),
                ('class Prog failed\n', 'class Prog.whittled failed\n', scope),
                ('class Prog failed\n', 'class Prog_whittled failed\n', scope),
                ('module prog failed\n', 'module prog.whittled failed\n', scope),
            ):
                self.assertEqual(Lines([before], Source(''), sc).new([after]), '', (before, after))
            # negative: a genuinely new module, file, or folder named like the stem still fails
            self.assertNotEqual(Lines([orig], Source('unit'), py_scope).new(
                [orig.replace('Module prog', 'Module other')]), '')
            self.assertNotEqual(Lines([orig], Source('unit'), py_scope).new(
                [orig + 'prog/helper.py:12: error: oops\n']), '')
            self.assertIn('prog.whittled/helper.py',
                          py_scope.normalize('prog.whittled/helper.py:12: error: oops'))

    def test_interleaved_log_lines_do_not_split_a_failure_and_error_logs_stay(self):
        # java.util.logging, and Python, log4j, Go, Rust and Node JSON loggers
        trace = (
            'Exception in thread "main" java.util.concurrent.ExecutionException: '
            'java.lang.IllegalStateException: row 6: invalid value for port\n'
            '\tat java.base/java.util.concurrent.FutureTask.report(FutureTask.java:122)\n'
            '\tat ConfigLoader.main(ConfigLoader.java:62)\n'
            'Caused by: java.lang.NumberFormatException: For input string: "eighty"\n'
            '\tat ConfigLoader.validate(ConfigLoader.java:34)\n'
        )
        jul1 = ('Dec 19, 2026 8:00:01 PM ConfigLoader handle\n'
                'INFO: row 1 tid=14 host=10.0.0.1\n'
                'Dec 19, 2026 8:00:01 PM ConfigLoader handle\n'
                'INFO: row 2 tid=15 mode=prod\n' + trace)
        jul2 = ('Dec 19, 2026 8:00:02 PM ConfigLoader handle\n'
                'INFO: row 2 tid=19 mode=prod\n'
                'Dec 19, 2026 8:00:02 PM ConfigLoader handle\n'
                'INFO: row 1 tid=18 host=10.0.0.1\n' + trace)
        self.assertEqual(signature(jul1), signature(jul2))
        self.assertNotIn('INFO:', signature(jul1))
        self.assertIn('ExecutionException', signature(jul1))
        # INFO line interleaved right between the error header and its stack frames
        mid = trace.replace('\tat java.base', 'INFO: worker-3 still running\n\tat java.base', 1)
        self.assertEqual(signature(mid), signature(trace))
        # Python, log4j, Go, Rust tracing/env_logger, Node JSON loggers
        other_logs = [
            'INFO:root:starting worker-1\nDEBUG:app:loaded 3 rows\n' + trace,
            '2026-12-19 20:00:01.123 [pool-1-thread-2] INFO  com.app.Loader - row 2\n' + trace,
            '2026/12/19 20:00:01 worker 2 started\n' + trace,
            '[2026-12-19T20:00:01Z INFO  mycrate] loading settings\n' + trace,
            '{"level":30,"time":1734638401,"pid":12,"msg":"loading row 2"}\n' + trace,
            '{"level":"info","msg":"starting"}\n' + trace,
        ]
        for logged in other_logs:
            self.assertEqual(signature(logged), signature(trace), logged[:60])
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['cfg.ini'])
        # varying INFO/DEBUG/JSON logs between runs are no new lines
        self.assertEqual(Lines([jul1], Source('port=eighty'), scope).new([jul2]), '')
        self.assertEqual(Lines([other_logs[4]], Source(''), scope).new(
            ['{"level":30,"time":9,"pid":99,"msg":"different row"}\n' + trace]), '')
        # negative: ERROR/FATAL/SEVERE log lines are NEVER dropped
        err1 = '2026-12-19 20:00:01 ERROR worker: disk full\n'
        err2 = '2026-12-19 20:00:01 ERROR worker: bad checksum\n'
        self.assertNotEqual(signature(err1), signature(err2))
        self.assertNotEqual(Lines([err1], Source(''), scope).new([err2]), '')
        jerr1 = '{"level":50,"msg":"disk full"}\n'
        jerr2 = '{"level":50,"msg":"bad checksum"}\n'
        self.assertNotEqual(signature(jerr1), signature(jerr2))
        self.assertNotEqual(Lines([jerr1], Source(''), scope).new([jerr2]), '')

    def test_first_error_holds_for_every_error_report_shape(self):
        # Elm banner, rustc with --> span, webpack/esbuild, tsc, indented MSBuild,
        # linter per-file blocks, jq JSONL
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'),
                           names=['Main.elm', 'app.ts', 'Program.cs', 'app.py', 'events.jsonl'])
        elm = (
            '-- TYPE MISMATCH -------------------------------------------- src/Main.elm\n\n'
            'The 1st argument to `add` is not what I expect:\n'
            '    4| add "one" 2\n'
            'This argument is a String, but `add` needs an Int.\n\n'
            '-- NAMING ERROR --------------------------------------------- src/Main.elm\n\n'
            'I cannot find a `missing` variable.\n'
        )
        self.assertIn('TYPE MISMATCH', signature(elm))
        self.assertNotIn('NAMING ERROR', signature(elm))
        self.assertNotEqual(Lines([elm], Source('add "one" 2'), scope).new(
            [elm.split('-- NAMING ERROR', 1)[1]]), '')
        webpack = (
            'ERROR in ./src/a.js 4:2\n'
            "Module not found: Error: Can't resolve './missing-first'\n\n"
            'ERROR in ./src/b.js 9:2\n'
            "Module not found: Error: Can't resolve './missing-second'\n"
        )
        self.assertIn('missing-first', signature(webpack))
        self.assertNotIn('missing-second', signature(webpack))
        msbuild = (
            '  Program.cs(12,5): error CS0103: The name \'firstSym\' does not exist\n'
            '  Program.cs(24,5): error CS0103: The name \'secondSym\' does not exist\n'
        )
        self.assertIn('firstSym', signature(msbuild))
        self.assertNotIn('secondSym', signature(msbuild))
        jq_out = (
            'jq: error (at <stdin>:4): disk full\n'
            'jq: error (at <stdin>:9): checksum mismatch\n'
            'jq: error (at <stdin>:22): upstream timeout\n'
        )
        self.assertIn('disk full', signature(jq_out))
        self.assertNotIn('upstream timeout', signature(jq_out))
        # rustc: first_error must keep the label under --> span, not break at -->
        rustc = (
            'error[E0308]: mismatched types\n'
            '  --> app.ts:5:18\n'
            '   |\n'
            '5  |     let n: u32 = "x";\n'
            '   |            ---   ^^^ expected `u32`, found `&str`\n'
        )
        rustc_other = rustc.replace('expected `u32`, found `&str`', 'expected `bool`, found `i32`')
        self.assertNotEqual(Lines([rustc], Source('let n: u32 = "x";'), scope).new(
            [rustc_other]), '')
        # flake8 / pylint coded linter errors without the word 'error'
        flake = ("app.py:4:10: F821 undefined name 'alpha'\n"
                 "app.py:9:10: F821 undefined name 'beta'\n")
        self.assertIn('alpha', signature(flake))
        self.assertNotIn('beta', signature(flake))

    def test_compiler_detail_lines_and_missing_symbol_decide(self):
        # javac's symbol:/location: lines, gcc/clang/mypy note: lines
        javac_orig = (
            'Prog.java:2: error: cannot find symbol\n'
            'import java.util.Lsit;          // bug A: no such package\n'
            '                ^\n'
            '  symbol:   class Lsit\n'
            '  location: package java.util\n'
        )
        javac_wrong = (
            'Prog.whittled.java:1: error: cannot find symbol\n'
            'import java.util;// package\n'
            '           ^\n'
            '  symbol:   class util\n'
            '  location: package java\n'
        )
        javac_subseq = javac_orig.replace('Lsit', 'it')
        javac_right = (
            'Prog.whittled.java:1: error: cannot find symbol\n'
            'import java.util.Lsit;\n'
            '                ^\n'
            '  symbol:   class Lsit\n'
            '  location: package java.util\n'
        )
        src = 'import java.util.Lsit; // bug A: no such package\npublic class Prog {}\n'
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'),
                           names=['Prog.java', 'Prog.whittled.java'])
        self.assertIn('Lsit', signature(javac_orig, scope))
        self.assertNotEqual(signature(javac_orig, scope), signature(javac_wrong, scope))
        self.assertNotEqual(signature(javac_orig, scope), signature(javac_subseq, scope))
        self.assertFalse(whole_alike(strict(javac_orig, src, scope),
                                     strict(javac_wrong, src, scope)))
        self.assertFalse(whole_alike(strict(javac_orig, src, scope),
                                     strict(javac_subseq, src, scope)))
        self.assertTrue(whole_alike(strict(javac_orig, src, scope),
                                    strict(javac_right, src, scope)))
        # bare source line above ^ must not false-flag the minimal answer in Lines
        self.assertEqual(Lines([javac_orig], Source(src), scope).new([javac_right]), '')
        self.assertNotEqual(Lines([javac_orig], Source(src), scope).new([javac_wrong]), '')
        # gcc / clang / mypy note: lines under error header decide
        gcc1 = ("prog.cpp:10:5: error: no matching function for call to 'render'\n"
                "   10 |   render(42);\n      |   ^~~~~~\n"
                "prog.cpp:3:6: note: candidate: 'void render(const char*)'\n")
        gcc2 = gcc1.replace('void render(const char*)', 'void render(double, double)')
        self.assertNotEqual(signature(gcc1), signature(gcc2))
        mypy1 = ('app.py:10: error: Argument 1 has incompatible type "int"  [arg-type]\n'
                 'app.py:10: note: Following member(s) of "int" have conflicts: __len__\n')
        mypy2 = mypy1.replace('__len__', '__iter__')
        self.assertNotEqual(signature(mypy1), signature(mypy2))

    def test_whittle_run_folders_read_as_the_inputs_place_and_real_folders_stay_apart(self):
        # pytest and unittest test ids holding whittle's run folder
        with tempfile.TemporaryDirectory(prefix='whittle-') as tmp:
            root = os.path.basename(tmp)
            scope = InputScope(tmp, paths=[os.path.join(tmp, 'tests', 'test_invoice.py'),
                                           os.path.join(tmp, 'tests', 'test_invoice.whittled.py')],
                               names=['test_invoice.py', 'test_invoice.whittled.py'])
            spellings = [
                f'FAILED ..\\..\\..\\..\\{root}\\16988\\test_invoice.py::test_a - KeyError: \'IT\'\n'
                f'FAILED ..\\..\\..\\..\\{root}\\16988\\test_invoice.py::test_b - ValueError: x\n',
                f'FAILED ../../{root}/245964/test_invoice.py::test_a - KeyError: \'IT\'\n'
                f'FAILED ../../{root}/245964/test_invoice.py::test_b - ValueError: x\n',
                f'FAILED {tmp}\\84344\\test_invoice.py::test_a - KeyError: \'IT\'\n'
                f'FAILED {tmp}\\84344\\test_invoice.py::test_b - ValueError: x\n',
                f'FAILED {tmp}\\99999\\test_invoice.whittled.py::test_a - KeyError: \'IT\'\n'
                f'FAILED {tmp}\\99999\\test_invoice.whittled.py::test_b - ValueError: x\n',
            ]
            sigs = {signature(text, scope) for text in spellings}
            self.assertEqual(len(sigs), 1, sigs)
            self.assertNotIn(root, next(iter(sigs)))
            # a stack frame in another file of a run folder (pytest's conftest.py), spelled relatively: the run
            # folder is the input's place there too, so the frame keeps its file and line as if run beside it
            in_run = f'File "..\\..\\..\\..\\{root}\\777\\conftest.py", line 3, in pytest_pytest\n'
            self.assertEqual(signature(in_run, scope),
                             signature('File "conftest.py", line 3, in pytest_pytest\n', scope))
            # dotted module path form
            dot1 = f'ERROR: {root}.16988.test_invoice (unittest.loader._FailedTest)\n' \
                   + '-' * 70 + '\nModuleNotFoundError: No module named \'pytest\'\n'
            dot2 = dot1.replace('16988', '99999')
            self.assertEqual(signature(dot1, scope), signature(dot2, scope))
            # negative: two real folder names MUST stay different
            real_a = "FAILED pkg_a/test_invoice.py::test_a - KeyError: 'IT'\n" \
                     "FAILED pkg_a/test_invoice.py::test_b - ValueError: x\n"
            real_b = real_a.replace('pkg_a', 'pkg_b')
            self.assertNotEqual(signature(real_a, scope), signature(real_b, scope))

    def test_a_run_folder_reached_by_climbing_from_the_working_folder_leaves_no_dots(self):
        # CI 12-20 (Linux): pytest names a candidate outside its rootdir as ../../../tmp/whittle-x/r3/test_invoice.py,
        # and the target read '../../../..test_invoice.py::test_a'
        with tempfile.TemporaryDirectory(prefix='whittle-') as tmp:
            cand = os.path.join(tmp, 'r3', 'test_invoice.py')
            try:
                climb = os.path.relpath(cand, os.getcwd()).replace('\\', '/')
            except ValueError:  # Windows: the temp folder on another drive has no relative path
                self.skipTest('no relative path to the temp folder')
            scope = InputScope(tmp, names=['test_invoice.py'])
            self.assertEqual(scope.normalize(f'{climb}::test_a: KeyError'), 'test_invoice.py::test_a: KeyError')
            self.assertEqual(scope.normalize(f'FAILED {climb}::test_a'), 'FAILED test_invoice.py::test_a')
            # a real relative path that climbs to another folder stays as it is
            self.assertEqual(scope.normalize('../../srv/app/test_invoice.py::test_a'),
                             '../../srv/app/test_invoice.py::test_a')

    def test_check_runs_past_the_timeout_whittle_set_say_so_and_point_at_timeout(self):
        ended = [Outcome("exit 1: ValueError: bad"), Outcome('timeout'), Outcome("exit 1: ValueError: bad")]
        set_itself = SimpleNamespace(args=SimpleNamespace(timeout=None), timeout=1.15)
        note = late_runs(ended, set_itself)
        self.assertIn('1 of the 3 runs went past the 1.15 s timeout whittle set', note)
        self.assertIn('past 11.5 s when run again', note)
        self.assertIn('give --timeout', note)
        self.assertEqual(late_runs(ended, SimpleNamespace(args=SimpleNamespace(timeout=5), timeout=5)), '')  # given
        self.assertEqual(late_runs(ended[:1], set_itself), '')  # none went past it

    def test_a_failure_about_a_whittle_work_folder_is_refused_and_never_searched(self):
        # pytest walks the shared temp folder and hits another whittle's folder, gone mid-walk
        runner = Runner([sys.executable], SimpleNamespace(jobs=1, timeout=None, match=None,
                                                          any_failure=False))
        try:
            runner.inputs = InputScope(runner.workspace.root, names=['test_invoice.py'])
            other_dir = 'C:\\Users\\marti\\AppData\\Local\\Temp\\whittle-7epfwsnw'
            pytest_err = (
                '=================================== ERRORS ====================================\n'
                '________________________ ERROR collecting test session ________________________\n'
                f"E   FileNotFoundError: [WinError 2] The system cannot find the file specified: "
                f"'{other_dir}'\n"
                'ERROR ..\\..\\..\\..\\..\\..\\.. - FileNotFoundError: ...\n'
            )
            outcome = runner.fingerprint(2, pytest_err)
            self.assertTrue(getattr(outcome, 'own_folder', None), outcome)
            # own work folder itself missing is flagged too
            own_err = f"FileNotFoundError: No such file or directory: '{runner.workspace.root}'\n"
            self.assertTrue(getattr(runner.fingerprint(1, own_err), 'own_folder', None))
            # negative: a normal missing file inside our run folder is NOT a work-folder error
            normal = f"FileNotFoundError: '{runner.workspace.root}/12345/missing.txt'\n"
            self.assertFalse(getattr(runner.fingerprint(1, normal), 'own_folder', None))
        finally:
            runner.close()

    def test_progress_without_dots_and_node_test_bootstrap_frames_are_no_new_lines(self):
        # unittest/pytest progress of `F`/`E` without dots, and node:internal/test_runner frames
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['cart.json'])
        ut_orig = '....E..F\nERROR: test_a (t.T)\nValueError: bad\n'
        ut_ans = 'E\nERROR: test_a (t.T)\nValueError: bad\n'
        self.assertEqual(Lines([ut_orig], Source(''), scope).new([ut_ans]), '')
        node_orig = (
            'AssertionError [ERR_ASSERTION]: price is not a number\n'
            '    at TestContext.<anonymous> (test_cart.test.js:10:5)\n'
            '    at Test.run (node:internal/test_runner/test:1175:12)\n'
            '    at async Test.processPendingSubtests (node:internal/test_runner/test:787:7)\n'
        )
        node_ans = (
            'AssertionError [ERR_ASSERTION]: price is not a number\n'
            '    at TestContext.<anonymous> (test_cart.test.js:10:5)\n'
            '    at Test.start (node:internal/test_runner/test:1015:17)\n'
            '    at startSubtestAfterBootstrap (node:internal/test_runner/harness:358:17)\n'
        )
        self.assertEqual(Lines([node_orig], Source(''), scope).new([node_ans]), '')
        # negative: a new user frame still fails Lines
        bad_user = node_orig.replace('test_cart.test.js:10:5', 'other.test.js:99:1')
        self.assertNotEqual(Lines([node_orig], Source(''), scope).new([bad_user]), '')

    def test_a_tie_in_pairing_replaced_lines_pairs_the_later_line(self):
        # two old lines pair with one new line equally well (same key): the later one is paired, both ways round,
        # so a diff names the same change on every run
        self.assertEqual(_pair_lines([b'x = 1', b'x = 2'], [b'x = 3']), [(1, 0)])
        self.assertEqual(_pair_lines([b'x = 3'], [b'x = 1', b'x = 2']), [(0, 1)])

    def test_unequal_diff_replace_hunk_pairs_matching_lines(self):
        # 3 old lines replaced by 4 new lines in a JSON object
        good = (b'{\n  "server": {\n    "port": 8080,\n    "hosts": ["10.0.0.1"],\n'
                b'    "debug": false\n  }\n}\n')
        bad = (b'{\n  "server": {\n    "port": 80,\n    "hosts": ["10.0.0.1", "10.0.0.9"],\n'
               b'    "debug": true,\n    "timeout": 30\n  }\n}\n')
        slots, groups = plan({'cfg.json': good}, {'cfg.json': bad})
        before = good.splitlines(True)
        edits = [line for group in groups for edit in group for line in refine(edit, before)]
        # port change must be one paired edit replacing line 2, not a separate delete + bottom insert
        port_edits = [e for e in edits if any(b'"port": 80,' in l for l in e.added)]
        self.assertEqual(len(port_edits), 1, edits)
        self.assertEqual((port_edits[0].start, port_edits[0].end), (2, 3), port_edits)
        built = materialize(slots, port_edits, {'cfg.json': good}, {'cfg.json': bad})['cfg.json']
        self.assertEqual(json.loads(built)['server']['port'], 80)
        reverted = materialize(slots, [e for e in edits if e not in port_edits],
                               {'cfg.json': good}, {'cfg.json': bad})['cfg.json']
        self.assertEqual(json.loads(reverted)['server']['port'], 8080)

    def test_letters_only_splits_long_runs_without_retrying_every_token(self):
        # letters() must only mark split >16-byte runs removable, not every other token
        groups = letters(b'fn main() { let x = aaaaaaaaaaaaaaaaaaaaa; }')
        non_long_removable = [u for u, rem in groups if rem and u != [b'a']]
        self.assertEqual(non_long_removable, [])

    def test_the_letters_round_keeps_a_run_of_16_whole_and_splits_a_run_of_17(self):
        # the cap the README names: only a run of MORE than 16 letters or digits goes to bytes. Blind sample #19
        # planted `>= 16`; no behaviour test failed, only the README-number check, which reads the code's text
        self.assertEqual(letters(b'x = aaaaaaaaaaaaBOOM;'),
                         [([b'x', b' ', b'=', b' ', b'aaaaaaaaaaaaBOOM', b';'], False)])
        split = [piece for units, removable in letters(b'x = aaaaaaaaaaaaaBOOM;') if removable for piece in units]
        self.assertEqual(split, [bytes([c]) for c in b'aaaaaaaaaaaaaBOOM'])

    def test_asyncio_task_number_and_reordered_set_match_in_lines_and_mask(self):
        # asyncio's Task-N numbers, and a set or dict printed in another order
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['jobs.json'])
        t17 = "future: <Task finished name='Task-17' coro=<work() done> exception=ValueError('x')>\n"
        t2 = t17.replace('Task-17', 'Task-2')
        self.assertEqual(Lines([t17], Source(''), scope).new([t2]), '')
        # negative: normal user keys with digits must still stay distinct
        self.assertNotEqual(mask("KeyError: 'col1'"), mask("KeyError: 'col2'"))
        # 5e: a 4-element set printed in different orders across runs
        s1 = "ValueError: missing keys {'alpha', 'beta', 'gamma', 'delta'} in config\n"
        s2 = "ValueError: missing keys {'delta', 'alpha', 'gamma', 'beta'} in config\n"
        s3 = "ValueError: missing keys {'gamma', 'delta', 'beta', 'alpha'} in config\n"
        s4 = "ValueError: missing keys {'alpha', 'beta', 'gamma', 'OTHER'} in config\n"
        self.assertEqual(Lines([s1, s2], Source(''), scope).new([s3]), '')
        self.assertNotEqual(Lines([s1, s2], Source(''), scope).new([s4]), '')

    def test_bun_build_first_error_bun_test_no_echoed_source_and_jq_line_number(self):
        # bun build keeps the FIRST error (not last under `at`); bun test never pulls
        # echoed `54 | test(...)` context lines into target; jq `(at <stdin>:4)` line number masked
        bun_build = (
            '46 | const LIMITS = { max: 10 };\n'
            '           ^\n'
            'error: "LIMITS" has already been declared\n'
            '    at C:\\work\\index.ts:46:7\n\n'
            '7 | const LIMITS = { max: 5 };\n'
            '          ^\n'
            'note: "LIMITS" was originally declared here\n'
            '   at C:\\work\\index.ts:7:7\n\n'
            '127 | }\n'
            '      ^\n'
            'error: Unexpected }\n'
            '    at C:\\work\\index.ts:127:1\n'
        )
        self.assertIn('LIMITS', signature(bun_build))
        self.assertNotIn('Unexpected', signature(bun_build))
        bun_test = (
            'billing.test.js:\n'
            '54 |   test("computes standard DE invoice batch #9", () => {\n'
            '55 |     expect(calc("DE", 4500, false)).toBe(855);\n'
            '56 |   });\n'
            '59 |     expect(calc("DE", 10000, true)).toBe(0);\n'
            '                                        ^\n'
            'error: expect(received).toBe(expected)\n\n'
            'Expected: 0\n'
            'Received: 1900\n\n'
            '      at <anonymous> (C:\\work\\billing.test.js:59:40)\n'
        )
        sig = signature(bun_test)
        self.assertIn('expect(received).toBe(expected)', sig)
        self.assertNotIn('computes standard', sig)
        src = 'expect(calc("DE", 10000, true)).toBe(0);\n'
        self.assertFalse(whole_alike(strict(bun_test, src),
                                     strict(bun_test.replace('1900', '10000'), src)))
        jq4 = 'jq: error (at <stdin>:4): disk full\n'
        jq1 = 'jq: error (at <stdin>:1): disk full\n'
        self.assertEqual(signature(jq4), signature(jq1))

    def test_passing_test_lines_and_tool_lock_chatter_are_no_new_lines(self):
        # passing-test lines and cargo's file-lock chatter are never new lines (Lines)
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['cart.json'])
        orig = '✖ price parses [gadget] (0.5ms)\n  AssertionError: bad price\n'
        with_pass = (
            '✔ count is a whole number [gadget] (0.16ms)\n'
            'ok 1 - case 0\n'
            '--- PASS: TestOk (0.00s)\n'
            'PASSED tests/test_a.py::test_ok\n'
            'test ok_case ... ok\n'
            '(pass) VAT engine > ok\n'
            '    Blocking waiting for file lock on artifact directory\n'
            'Some errors have detailed explanations: E0308, E0425.\n'
            'For more information about this error, try `rustc --explain E0425`.\n'
            + orig
        )
        self.assertEqual(Lines([orig], Source(''), scope).new([with_pass]), '')
        # negative: a real new failure line still triggers Lines
        self.assertNotEqual(Lines([orig], Source(''), scope).new(
            [orig + 'FAILED tests/test_a.py::test_other - ValueError: boom\n']), '')

    def test_item_rounds_split_comma_items_and_empty_brackets(self):
        # comma-separated items inside containers, and emptying single-item brackets
        from whittlelib.rounds import item_rounds
        data = b'{"a":1,"b":2,"c":3}'
        rounds = item_rounds(data)
        self.assertTrue(rounds)
        groups = rounds[0]([data])
        self.assertEqual(b''.join(u for units, _ in groups for u in units), data)
        rems = [b''.join(u) for u, can in groups if can]
        self.assertEqual(rems, [b'"a":1', b',"b":2', b',"c":3'])
        # removing last item leaves valid JSON with no trailing comma even without DANGLING
        kept = b''.join(b''.join(u) for u, can in groups if not can or b''.join(u) != b',"c":3')
        self.assertEqual(kept, b'{"a":1,"b":2}')
        # single-item parentheses (`fn one(customer: &str) {}`) can be emptied in one step
        rs = b'fn one(customer: &str) -> String { x }'
        rs_rems = [[b''.join(u) for u, can in r([rs]) if can] for r in item_rounds(rs)]
        self.assertTrue(any(b'customer: &str' in items for items in rs_rems), rs_rems)

    def test_a_failure_about_the_inputs_own_folder_named_like_a_work_folder_is_not_whittles(self):
        # only a failure about a whittle work folder is whittle's doing. A folder the input lies in is the
        # user's own, though it be named like one (a project folder `whittle-...` under the temp folder here)
        runner = Runner([sys.executable], SimpleNamespace(jobs=1, timeout=None, match=None, any_failure=False))
        try:
            home = os.path.join(tempfile.gettempdir(), 'whittle-abcdefgh', 'cfg.ini')
            about = f"FileNotFoundError: No such file or directory: '{os.path.dirname(home)}'\n"
            runner.inputs = InputScope(runner.workspace.root, paths=[home])
            self.assertFalse(getattr(runner.fingerprint(1, about), 'own_folder', None))
            # the same line about a folder so named that is not the input's is whittle's doing (another whittle's)
            runner.inputs = InputScope(runner.workspace.root, paths=[os.path.join(tempfile.gettempdir(), 'cfg.ini')])
            self.assertTrue(getattr(runner.fingerprint(1, about), 'own_folder', None))
        finally:
            runner.close()

    def test_a_loggers_line_under_a_python_message_is_not_part_of_it(self):
        # Python logging: what follows an exception's message past a blank line is the message's, but a
        # logger's status line printed there is the program's own output: it changes from run to run, and split one
        # failure in two
        said = ('Traceback (most recent call last):\n  File "x.py", line 1, in <module>\n'
                'ValueError: Invalid configuration\n\n{after}')
        for after in ('INFO: flushed 3 rows\n', '2026-12-19 20:00:01 INFO worker: flushed 3 rows\n',
                      '{"level":30,"msg":"flushed 3 rows"}\n'):
            self.assertEqual(signature(said.format(after=after)), 'ValueError: Invalid configuration in <module>', after)
        # a logger's error line is no status line: it stays in what is compared
        self.assertIn('disk full', signature(said.format(after='ERROR: disk full\n')))

    def test_a_json_loggers_word_level_and_pythons_dashed_format_are_status_lines(self):
        # `{"level":"info",...}` (pino/winston/bunyan with a word level) and Python's
        # `%(asctime)s - %(levelname)s - %(message)s` were read as program output, so a row count in them that changes
        # from run to run was a new line, and under a message a part of the error
        said = ('Traceback (most recent call last):\n  File "x.py", line 1, in <module>\n'
                'ValueError: Invalid configuration\n\n{after}')
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['cfg.ini'])
        for status in ('{{"level":"info","msg":"flushed {} rows"}}', '{{"level": "WARN", "msg": "flushed {} rows"}}',
                       '2026-12-19 20:00:01,123 - INFO - flushed {} rows', '2026-12-19 20:00:01,123 - WARNING - {} rows'):
            first, second = status.format(3) + '\n', status.format(9) + '\n'
            self.assertEqual(signature(said.format(after=first)), 'ValueError: Invalid configuration in <module>', first)
            self.assertEqual(Lines([first + said], Source(''), scope).new([second + said]), '', first)
        # a logger's error line is never a status line
        for error in ('{{"level":"error","msg":"{}"}}', '2026-12-19 20:00:01,123 - ERROR - {}'):
            first, second = error.format('disk full') + '\n', error.format('bad checksum') + '\n'
            self.assertIn('disk full', signature(said.format(after=first)), first)
            self.assertNotEqual(Lines([first], Source(''), scope).new([second]), '', first)

    def test_a_loggers_line_between_an_errors_message_and_its_frames_is_not_part_of_it(self):
        # Node: a message above a blank line, and under the blank line the program's own logger line before the
        # frames. The logger's status line changes from run to run and is no part of the message; its error line is
        stack = ('    at validate (C:\\app\\ledger.js:8:11)\n'
                 '    at Module._compile (node:internal/modules/cjs/loader:1:1)\n')
        said = 'Error: Invalid configuration\n\n{log}\n' + stack
        for log in ('INFO: flushed 3 rows', 'INFO: flushed 9 rows now', '{"level":30,"msg":"flushed 3 rows"}'):
            self.assertEqual(signature(said.format(log=log)), 'Error: Invalid configuration in validate', log)
        self.assertIn('disk full', signature(said.format(log='ERROR: disk full')))

    def test_a_loggers_line_that_looks_like_an_error_is_not_the_error_line(self):
        # error_lines: with neither traceback nor diagnostic, the error line is the last one that looks like
        # an error. A logger's status line printed after it holds words like `failure` or `error`, and was taken for it
        for noise in ('INFO: retrying after failure\n', '2026-12-19 20:00:01 INFO worker: still failing\n',
                      '{"level":30,"msg":"giving up after error"}\n'):
            self.assertEqual(signature('Divide by zero error.\n' + noise), 'Divide by zero error.', noise)
        # a logger's error line is never left out: last, it is the error
        self.assertIn('bad checksum',
                      signature('Divide by zero error.\n2026-12-19 20:00:01 ERROR worker: bad checksum\n'))

    def test_an_answer_that_keeps_a_banners_heading_alone_loses_the_first_error(self):
        # Elm, CMake: the blank line under a banner heading is crossed, so the paragraph under the heading is
        # part of its first error: the heading alone is not that error
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['Main.elm'])
        elm = ('-- TYPE MISMATCH -------------------------------------------- src/Main.elm\n\n'
               'The 1st argument to `add` is not what I expect:\n'
               '    4| add "one" 2\n'
               'This argument is a String, but `add` needs an Int.\n\n'
               '-- NAMING ERROR --------------------------------------------- src/Main.elm\n\n'
               'I cannot find a `missing` variable.\n')
        first = elm.split('-- NAMING ERROR', 1)[0]
        self.assertEqual(Lines([elm], Source('add "one" 2'), scope).new([first]), '')  # the whole first error
        heading = first.split('\n\n', 1)[0] + '\n\n'
        self.assertNotEqual(Lines([elm], Source('add "one" 2'), scope).new([heading]), '')


class OutputEdgeCasesTest(unittest.TestCase):
    """Six cases a code review found in reading output: logger lines, a long token, rustc's first error, an empty
    quoted value, a random word (each fails on 9872a39, before the fixes)."""

    def test_a_loggers_error_line_is_no_test_summary(self):
        # `%(levelname)s %(name)s - %(message)s` prints `ERROR loader - ...` like a pytest summary line: read as the
        # one failing test, it hid the traceback and a KeyError on another key counted as the same failure
        tb = ('ERROR loader - no config file, using defaults\nTraceback (most recent call last):\n'
              '  File "job.py", line 5, in <module>\n    total += r[{k}]\nKeyError: {k}\n')
        qty, price = tb.format(k="'qty'"), tb.format(k="'price'")
        self.assertEqual(failure(qty)[4], 'exception')
        self.assertNotEqual(signature(qty), signature(price))
        self.assertNotEqual(strict(qty, ''), strict(price, ''))
        # a real one-line pytest summary still names its test
        one = 'FAILED tests/test_a.py::test_x - AssertionError: boom\n1 failed in 0.01s\n'
        self.assertEqual(failure(one)[4], 'tests')
        self.assertIn('tests/test_a.py::test_x', signature(one))

    def test_a_long_token_in_the_output_is_read_in_linear_time(self):
        # the relative/dotted work-folder patterns could start inside a token and scan to its end from every place:
        # 8,000 characters took 2 s, 64 KB about 2 minutes, per run
        tmp = tempfile.mkdtemp(prefix='whittle-')
        self.addCleanup(rmtree, tmp)
        scope = InputScope(tmp)
        for text in ('x' * 20000, 'QUJD' * 5000, 'a.' * 10000):  # 9872a39: ~12 s each, now ~0.01 s
            start = time.process_time()
            scope.normalize(text)
            self.assertLess(time.process_time() - start, 2)
        # and a work-folder path in a long line still goes
        name = os.path.basename(tmp)
        line = 'y' * 5000 + ' ../' + name + '/run3/prog.py:4: boom'
        self.assertEqual(scope.normalize(line), 'y' * 5000 + ' prog.py:4: boom')

    def test_rustc_failed_to_resolve_is_the_first_error(self):
        # `failed to` marks a runner's wrapper line (`error: script exited ...`), never a coded compiler error
        rust = ('error[E0433]: failed to resolve: use of undeclared type `Foo`\n --> src/main.rs:3:13\n'
                'error[E0308]: mismatched types\n --> src/main.rs:4:5\n')
        self.assertTrue(signature(rust).startswith('error[E0433]: failed to resolve'), signature(rust))

    def test_message_lines_that_look_like_log_settings_still_count(self):
        # an indented message line with `level=debug` is the message's, not a logger's status line
        tb = ('Traceback (most recent call last):\n  File "x.py", line 1, in <module>\n'
              'ValueError: bad config\n  level=debug handler={h}\n')
        self.assertNotEqual(strict(tb.format(h='file'), ''), strict(tb.format(h='syslog'), ''))
        self.assertNotEqual(signature(tb.format(h='file')), signature(tb.format(h='syslog')))

    def test_an_empty_quoted_value_is_no_echo_of_the_input(self):
        # held-out loc case py-subfolder-import: the original fails on 'n/a', an answer with the field emptied on '':
        # '' is in every text, so both read as <in> and the answer was verified for another value
        source = 'ROWS = [("a", "5%"), ("c", "n/a%")]\n'
        said = ('Traceback (most recent call last):\n  File "h.py", line 2, in parse_rate\n'
                'ValueError: could not convert string to float: {}\n')
        self.assertFalse(whole_alike(strict(said.format("'n/a'"), source), strict(said.format("''"), source)))
        self.assertFalse(whole_alike(strict(said.format("'n/a'"), source), strict(said.format("' '"), source)))
        # both ways: an input that holds the empty value itself still matches itself, and a shrunk echo still reads
        self.assertTrue(whole_alike(strict(said.format("''"), source), strict(said.format("''"), source)))
        self.assertTrue(whole_alike(strict(said.format("'n/a'"), source), strict(said.format("'n/'"), source)))

    def test_only_a_random_word_may_vary_between_the_originals_runs(self):
        from whittlelib.fingerprint import volatile_pattern
        field = "exit 1: ValueError: invalid value for field '{}' in validate in <module> (prog.py:4)"
        self.assertIsNone(volatile_pattern([field.format('price'), field.format('qty')]))
        frame = 'exit 1: ValueError: bad value given here in {} (prog.py:4)'
        self.assertIsNone(volatile_pattern([frame.format('parse_a'), frame.format('parse_b')]))
        token = 'exit 1: ValueError: bad payload at {} now in <module> (prog.py:4)'
        for one, other in (('tok_NaNbNcz', 'tok_NdNeNfz'), ('req_N', 'tok_abcdef01'), ('tok_abcdefaaz', 'tok_NbNz')):
            self.assertIsNotNone(volatile_pattern([token.format(one), token.format(other)]), (one, other))


class LinkerTest(unittest.TestCase):
    """A linker's errors say no `error:` of their own (every link failure was read as gcc's last line
    `collect2: error: ld returned 1 exit status`, so an answer missing another symbol was verified)."""

    GNU = ("/usr/bin/ld: /tmp/ccgTJkp7.o: in function `summarize_region':\n"
           "link.c:(.text+0xe5): undefined reference to `load_monthly_sales_totals'\n"
           "/usr/bin/ld: /tmp/ccgTJkp7.o: in function `converted_region':\n"
           "link.c:(.text+0x147): undefined reference to `apply_exchange_rates'\n"
           "collect2: error: ld returned 1 exit status\n")
    SECOND = ("/usr/bin/ld: /tmp/cc8kAX5q.o: in function `converted_region':\n"
              "link.c:(.text+0x47): undefined reference to `apply_exchange_rates'\n"
              "collect2: error: ld returned 1 exit status\n")
    NO_MAIN = ("/usr/bin/ld: /usr/lib/gcc/x86_64-linux-gnu/13/../../../x86_64-linux-gnu/Scrt1.o: in function `_start':\n"
               "(.text+0x1b): undefined reference to `main'\ncollect2: error: ld returned 1 exit status\n")

    def test_a_linkers_first_error_is_the_target_not_the_drivers_last_line(self):
        first, second, no_main = signature(self.GNU), signature(self.SECOND), signature(self.NO_MAIN)
        self.assertIn('load_monthly_sales_totals', first)
        self.assertNotIn('ld returned', first)
        self.assertEqual(len({first, second, no_main}), 3, (first, second, no_main))
        source = Source('double load_monthly_sales_totals(int); double apply_exchange_rates(double);\n')
        self.assertFalse(whole_alike(strict(self.GNU, source), strict(self.SECOND, source)))
        # another run: another temporary object file, other addresses; the same failure
        again = self.GNU.replace('ccgTJkp7', 'ccQ81xZa').replace('0xe5', '0x1e5')
        self.assertEqual(signature(again), first)
        self.assertTrue(whole_alike(strict(again, source), strict(self.GNU, source)))
        both = ("/usr/bin/ld: /tmp/b.o:(.bss+0x0): multiple definition of `counter'; /tmp/a.o:(.bss+0x0): first "
                "defined here\ncollect2: error: ld returned 1 exit status\n")
        self.assertIn('multiple definition of', signature(both))
        self.assertIn('cannot find -lsqlite', signature('/usr/bin/ld: cannot find -lsqlite3: No such file or directory\n'
                                             'collect2: error: ld returned 1 exit status\n'))
        apple = ('Undefined symbols for architecture arm64:\n  "_load_monthly_sales_totals", referenced from:\n'
                 '      _summarize_region in link-1b2c.o\nld: symbol(s) not found for architecture arm64\n'
                 'clang: error: linker command failed with exit code 1 (use -v to see invocation)\n')
        self.assertIn('_load_monthly_sales_totals', signature(apple))
        self.assertNotEqual(signature(apple), signature(apple.replace('_load_monthly', '_apply_monthly')))
        msvc = ('link.obj : error LNK2019: unresolved external symbol load_monthly_sales_totals referenced in function '
                'summarize_region\nlink.exe : fatal error LNK1120: 1 unresolved externals\n')
        self.assertIn('unresolved external symbol load_monthly_sales_totals', signature(msvc))
        lld = ('ld.lld: error: undefined symbol: load_monthly_sales_totals\n>>> referenced by link.c\n'
               'clang: error: linker command failed with exit code 1 (use -v to see invocation)\n')
        self.assertIn('undefined symbol: load_monthly_sales_totals', signature(lld))

    def test_gccs_where_line_over_a_warning_is_no_new_line_but_over_an_error_it_is(self):
        # with the linker read: a shrunk link.c warned under `link.c: In function 'f':`, that header was
        # a line the original never printed, and every such answer was searched again until the time ran out
        scope = InputScope(os.path.join(tempfile.gettempdir(), 'whittle-ws'), names=['link.c', 'link.whittled.c'])
        lines = Lines([self.GNU], Source('int f(void) { return g(); }\n'), scope)
        warned = ("link.c: In function ‘regional_subtotal’:\n"
                  "link.c:3:5: warning: implicit declaration of function ‘g’ [-Wimplicit-function-declaration]\n"
                  "    3 |     g();\n      |     ^\n"
                  "In file included from helpers.h:2,\n                 from link.c:1:\n"
                  "helpers.h:4:12: warning: ‘spare’ defined but not used [-Wunused-function]\n"
                  "link.c: At top level:\nlink.c:9:13: warning: ‘h’ declared ‘static’ but never defined\n")
        self.assertEqual(lines.new([warned + self.GNU]), '')
        errored = "link.c: In function ‘regional_subtotal’:\nlink.c:3:5: error: ‘y’ undeclared\n"
        self.assertIn('In function', lines.new([errored + self.GNU]))
        self.assertIn('In function', lines.new([errored.replace('error', 'note') + self.GNU]))

    def test_a_drivers_line_alone_is_a_weak_target(self):
        # nothing but `collect2: ... ld returned 1` or `make: *** ... Error 1`: whittle says the target is weak
        for text in ('collect2: error: ld returned 1 exit status\n', 'make: *** [in.mk:3: build] Error 127\n',
                     'clang: error: linker command failed with exit code 1 (use -v to see invocation)\n'):
            self.assertEqual(failure(text)[4], 'summary', text)
        self.assertEqual(failure('cc1: fatal error: missing.c: No such file or directory\n'
                                 'make: *** [in.mk:11: build] Error 1\n')[4], 'diagnostic')


class VaryingOutputTest(unittest.TestCase):
    """What changes from run to run or from runner to runner is no new failure: a set's order, a test runner's own
    frames, whittle's run folders in every spelling (each fails on eb3941d, before they were ported from another
    build)."""
    ROOT = os.path.join(tempfile.gettempdir(), 'whittle-t2rpmwcj')

    def scope(self, name='test_invoice.py'):
        stem, ext = os.path.splitext(name)
        return InputScope(self.ROOT, names=[name, f'{stem}.whittled{ext}'])

    def test_a_set_printed_in_another_order_is_the_same_failure(self):
        # Python prints a set in an order that changes with each process's
        # string hashes, so the original's runs can agree and the answer's print another order
        said = ('Traceback (most recent call last):\n  File "x.py", line 3, in <module>\n'
                'ValueError: unknown keys {}\n')
        one, two = said.format("{'tax', 'qty'}"), said.format("{'qty', 'tax'}")
        self.assertEqual(signature(one), signature(two))
        self.assertTrue(whole_alike(strict(one, 'tax qty'), strict(two, 'tax qty')))
        self.assertEqual(Lines([one], Source('tax qty'), self.scope()).new([two]), '')
        # both ways: another member, or a dict's order (insertion order: the program's), still
        # differs
        self.assertNotEqual(signature(one), signature(said.format("{'qty', 'cost'}")))
        self.assertFalse(whole_alike(strict(one, ''), strict(said.format("{'qty', 'cost'}"), '')))
        self.assertNotEqual(Lines([one], Source(''), self.scope()).new(
            [said.format("{'qty', 'cost'}")]), '')
        self.assertNotEqual(signature(said.format("{'a': 1, 'b': 2}")),
                            signature(said.format("{'b': 2, 'a': 1}")))

    def test_a_test_runners_own_frames_are_no_new_line(self):
        # node --test under --max-runs: with one test left node's stack shows its runner's
        # `Test.start` where the original's showed `Test.run`: NOT verified for the right answer
        frames = ("AssertionError [ERR_ASSERTION]: price is not a number: 1,50\n"
                  "    at TestContext.<anonymous> (C:\\x\\test_cart.test.js:9:12)\n"
                  "    at Test.{} (node:internal/test_runner/test:{}:12)\n")
        lines = Lines([frames.format('run', 1175)], Source(''), self.scope())
        self.assertEqual(lines.new([frames.format('start', 1015)]), '')
        python = '  File "/usr/lib/python3.12/unittest/case.py", line {}, in {}\n'
        self.assertEqual(Lines([python.format(58, 'testPartExecutor')], Source(''), self.scope())
                         .new([python.format(634, 'run')]), '')
        # both ways: a frame of the program's own code is still compared
        moved = frames.format('run', 1175).replace('TestContext.<anonymous>', 'total')
        self.assertNotEqual(lines.new([moved]), '')
        # and the source line Python prints under a runner's frame goes with it
        self.assertEqual(Lines([python.format(58, 'testPartExecutor') + '    yield\n'], Source(''),
                               self.scope()).new([python.format(634, 'run')
                                                  + '    self._callTestMethod(testMethod)\n']), '')
        own = '  File "/home/u/shop/cart.py", line {}, in {}\n    {}\n'
        self.assertNotEqual(Lines([own.format(58, 'total', 'yield')], Source(''), self.scope())
                            .new([own.format(634, 'run', 'yield')]), '')
        self.assertNotEqual(Lines([own.format(58, 'total', 'yield')], Source(''), self.scope())
                            .new([own.format(58, 'total', 'return 0')]), '')
        mine = '  File "/home/u/shop/unittest/{}.py", line 3, in check\n'  # a folder of the program's
        self.assertNotEqual(Lines([mine.format('cart')], Source(''), self.scope())
                            .new([mine.format('stock')]), '')

    def test_whittles_run_folders_read_as_the_inputs_place_in_every_spelling(self):
        # pytest's test ids carried the run folder, which differs per worker
        pytest = ('FAILED {}::test_rate_bad_divisor - ZeroDivisionError: division by zero\n'
                  "FAILED {}::test_rate_missing_country - KeyError: 'IT'\n"
                  '3 failed, 9 passed in 0.1s\n')
        root, slash = self.ROOT, self.ROOT.replace('\\', '/')
        places = [r'..\..\..\..\whittle-t2rpmwcj\16988\test_invoice.py',
                  '../../whittle-t2rpmwcj/245964/test_invoice.py',
                  root + os.sep + '84344' + os.sep + 'test_invoice.py',
                  slash + '/7/test_invoice.whittled.py',
                  'file:///' + slash.lstrip('/') + '/9/test_invoice.py',
                  'whittle-t2rpmwcj.16988.test_invoice.py',
                  root.replace('\\', '\\\\') + '\\\\31\\\\test_invoice.py', 'test_invoice.py']
        signatures = {signature(pytest.format(place, place), self.scope()) for place in places}
        self.assertEqual(len(signatures), 1, signatures)
        unittest_ = ('ERROR: {} (unittest.loader._FailedTest.{})\n' + '-' * 70
                     + '\nImportError: Failed to import test module\n')
        linux = [signature(unittest_.format(f'/tmp/whittle-t2rpmwcj/{n}/test_invoice', 'x'),
                           InputScope('/tmp/whittle-t2rpmwcj', names=['test_invoice.py']))
                 for n in (1353, 1354)]
        self.assertEqual(linux[0], linux[1])
        # both ways: a folder that is not whittle's still tells two tests apart
        real = '../../real-{}/16988/test_invoice.py'
        other = {signature(pytest.format(real.format(n), 'test_invoice.py'), self.scope())
                 for n in (1, 2)}
        self.assertEqual(len(other), 2, other)
        lines = Lines([pytest.format(places[0], places[0])], Source(''), self.scope())
        self.assertEqual(lines.new([pytest.format(places[1], places[4])]), '')
        self.assertNotEqual(lines.new([pytest.format(real.format(1), places[1])]), '')


def alive(pid):
    """Is a process with this id still running?"""
    if os.name == 'nt':
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


if __name__ == '__main__':
    unittest.main()
