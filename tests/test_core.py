"""Unit tests for whittle's core: the search, the failure fingerprint, the structure pass and the diff machinery.

Run from the repository root with only the standard library:   python -m unittest discover -s tests
"""
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import whittle  # noqa: E402


def fake_runner(jobs=4, max_runs=None):
    """What ddmin needs from a Runner: options, a pool, and the list of runs (here: the predicate's calls)."""
    return SimpleNamespace(args=SimpleNamespace(jobs=jobs, max_runs=max_runs), pool=ThreadPoolExecutor(jobs), runs=[])


def search(units, interesting, jobs=4, max_runs=None):
    """Run ddmin with a pure predicate; return (answer, every candidate tested, candidates reported as better)."""
    runner, calls, better, lock = fake_runner(jobs, max_runs), [], [], threading.Lock()

    def fails(candidate):
        with lock:
            calls.append(candidate)
            runner.runs.append(candidate)
        return interesting({units[i] for i in candidate})
    try:
        answer = whittle.ddmin(range(len(units)), fails, runner, better.append)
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
        with self.assertRaises(whittle.Stop):
            search(list(range(64)), lambda s: {3, 60} <= s, jobs=1, max_runs=5)


class SignatureTest(unittest.TestCase):
    TRACE = ('Traceback (most recent call last):\n  File "{path}/run.py", line {line}, in <module>\n    main()\n'
             '  File "{path}/parse.py", line 9, in {func}\n    raise ValueError(f"bad value at {hex}")\n'
             'ValueError: bad value at {hex} ({when})\n')

    def trace(self, path='/tmp/a1', line=3, func='parse_price', hex='0x7ffe12', when='2026-12-18T18:00:01.5'):
        return self.TRACE.format(path=path, line=line, func=func, hex=hex, when=when)

    def test_same_failure_with_different_paths_numbers_and_times(self):
        one = whittle.signature(self.trace())
        two = whittle.signature(self.trace(path='C:\\Users\\x\\AppData\\Local\\Temp\\whittle-9\\123', line=77,
                                           hex='0xdeadbeef', when='2027-01-02 03:04:05,999'))
        self.assertEqual(one, two)
        self.assertEqual(one, 'ValueError in parse_price')

    def test_different_innermost_function_is_a_different_failure(self):
        self.assertNotEqual(whittle.signature(self.trace()), whittle.signature(self.trace(func='load')))

    def test_javascript_stack_names_the_first_frame(self):
        js = 'TypeError: x is undefined\n    at parsePrice (/app/p.js:3:9)\n    at main (/app/m.js:1:1)\n'
        self.assertEqual(whittle.signature(js), 'TypeError in parsePrice')

    def test_failed_tests_are_part_of_it(self):
        out = 'FAILED tests/test_a.py::test_one - AssertionError\nFAILED tests/test_b.py::test_two\n'
        self.assertIn('tests/test_a.py::test_one', whittle.signature(out))
        self.assertIn('tests/test_b.py::test_two', whittle.signature(out))

    def test_plain_output_uses_the_last_error_line_masked(self):
        one = whittle.signature('starting\nerror: cannot open /tmp/abc/1.cfg (code 13)\nbye\n')
        two = whittle.signature('starting\nerror: cannot open /tmp/xyz/2.cfg (code 13)\nbye\n')
        self.assertEqual(one, two)
        self.assertEqual(whittle.signature(''), '(no output)')

    def test_mask(self):
        self.assertEqual(whittle.mask('id 123e4567-e89b-12d3-a456-426614174000 at 0xFF in /a/b.c line 7'),
                         'id <uuid> at <hex> in <path> line N')


class FingerprintTest(unittest.TestCase):
    def fingerprint(self, code, text='', **options):
        args = SimpleNamespace(**dict(dict(jobs=1, timeout=None, match=None, any_failure=False), **options))
        runner = whittle.Runner([sys.executable], args)
        try:
            return runner.fingerprint(code, text)
        finally:
            runner.close()

    def test_kinds(self):
        self.assertEqual(self.fingerprint(0), 'pass')
        self.assertEqual(self.fingerprint(None), 'timeout')
        self.assertEqual(self.fingerprint(1, 'ValueError: x\n'), 'exit 1: ValueError')
        self.assertEqual(self.fingerprint(-11, ''), 'signal 11: (no output)')

    def test_any_failure_and_match(self):
        self.assertEqual(self.fingerprint(3, 'KeyError', any_failure=True), 'failure')
        self.assertEqual(self.fingerprint(None, any_failure=True), 'timeout')
        self.assertEqual(self.fingerprint(1, 'segfault in parse', match='segfault'), 'output matches')
        self.assertEqual(self.fingerprint(0, 'segfault in parse', match='segfault'), 'output matches')
        self.assertEqual(self.fingerprint(1, 'other', match='segfault'), 'no match')


class BlocksTest(unittest.TestCase):
    def test_json_blocks_keep_their_closers(self):
        data = b'{\n  "a": {\n    "x": 1\n  },\n  "b": [\n    2\n  ]\n}\n'
        self.assertEqual(whittle.blocks(data, 2), [([b'{\n'], False), ([b'  "a": {\n    "x": 1\n  },\n'], True),
                                                   ([b'  "b": [\n    2\n  ]\n'], True), ([b'}\n'], False)])
        self.assertEqual(whittle.blocks(data, 0), [([data], True)])

    def test_python_definitions(self):
        data = b'import os\n\ndef f():\n    return 1\n\ndef g():\n    pass\n'
        groups = whittle.blocks(data, 0)
        self.assertEqual([g[0][0] for g in groups], [b'import os\n\n', b'def f():\n    return 1\n\n',
                                                      b'def g():\n    pass\n'])
        self.assertEqual(b''.join(g[0][0] for g in groups), data)

    def test_else_stays_with_its_if(self):
        data = b'if (a) {\n  x();\n} else {\n  y();\n}\nz();\n'
        self.assertEqual(whittle.blocks(data, 0), [([b'if (a) {\n  x();\n} else {\n  y();\n}\n'], True), ([b'z();\n'], False)])

    def test_yaml_list_items(self):
        data = b'items:\n  - name: a\n    price: 1\n  - name: b\n'
        self.assertEqual(whittle.blocks(data, 2), [([b'items:\n'], False), ([b'  - name: a\n    price: 1\n'], True),
                                                   ([b'  - name: b\n'], False)])

    def test_crlf_and_no_final_newline_are_kept_byte_exact(self):
        data = b'a:\r\n  b\r\nc'
        self.assertEqual(b''.join(g[0][0] for g in whittle.blocks(data, 0)), data)


class DiffPlanTest(unittest.TestCase):
    GOOD = {'a.py': b'1\n2\n3\n', 'old.py': b'x\ny\nz\nw\n', 'img.bin': b'\0\1', 'gone.txt': b'bye\n'}
    BAD = {'a.py': b'1\nTWO\n3\n', 'new.py': b'x\ny\nZ\nw\n', 'img.bin': b'\0\2', 'added.txt': b'hi\n'}

    def edits(self):
        slots, groups = whittle.plan(self.GOOD, self.BAD)
        return slots, [line for group in groups for edit in group for line in whittle.refine(edit)]

    def test_slots_pair_a_rename(self):
        slots, _ = self.edits()
        self.assertEqual(slots, [('a.py', 'a.py', False), ('img.bin', 'img.bin', True), (None, 'added.txt', True),
                                 ('old.py', 'new.py', False), ('gone.txt', None, True)])

    def test_all_edits_give_bad_and_none_give_good(self):
        slots, edits = self.edits()
        bad = whittle.materialize(slots, edits, self.GOOD, self.BAD)
        self.assertEqual({k: v for k, v in bad.items() if v is not None}, self.BAD)
        good = whittle.materialize(slots, [], self.GOOD, self.BAD)
        self.assertEqual({k: v for k, v in good.items() if v is not None}, self.GOOD)

    def test_a_line_edit_without_the_rename(self):
        slots, edits = self.edits()
        line = [e for e in edits if e[1] == 'lines' and slots[e[0]][1] == 'new.py']
        self.assertEqual(whittle.materialize(slots, line, self.GOOD, self.BAD)['old.py'], b'x\ny\nZ\nw\n')

    def test_refine_splits_blocks_into_lines(self):
        self.assertEqual(whittle.refine((0, 'lines', 2, 4, (b'A\n', b'B\n'))),
                         [(0, 'lines', 2, 3, (b'A\n',)), (0, 'lines', 3, 4, (b'B\n',))])
        self.assertEqual(whittle.refine((0, 'lines', 2, 3, (b'A\n', b'B\n'))),
                         [(0, 'lines', 2, 3, ()), (0, 'lines', 3, 3, (b'A\n',)), (0, 'lines', 3, 3, (b'B\n',))])
        single = (0, 'lines', 5, 6, (b'C\n',))
        self.assertEqual(whittle.refine(single), [single])

    def test_describe(self):
        slots, edits = self.edits()
        text = '\n'.join(whittle.describe(e, slots, self.GOOD) for e in edits)
        for expected in ['a.py:2\n    - 2\n    + TWO', 'old.py -> new.py (renamed)', 'img.bin: binary content changed',
                         'added.txt: added', 'gone.txt: deleted']:
            self.assertIn(expected, text)


class InputTest(unittest.TestCase):
    def test_read_env(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'x.env')
            with open(path, 'wb') as f:
                f.write(b'# comment\r\n\r\nexport A=1\r\nB=x=y\r\n  C = spaced \r\nEMPTY=\r\n')
            env = whittle.read_env(path)
        key = (lambda k: k.upper()) if os.name == 'nt' else (lambda k: k)
        self.assertEqual(env, {key('A'): '1', key('B'): 'x=y', key('C '): ' spaced ', key('EMPTY'): ''})

    def test_revision_starting_with_a_dash_is_refused(self):
        with self.assertRaises(SystemExit):
            whittle.load('--output=/tmp/evil')

    def test_load_a_folder_skips_git(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in ['src/a.py', '.git/config', 'b.txt']:
                os.makedirs(os.path.dirname(os.path.join(folder, path)), exist_ok=True)
                with open(os.path.join(folder, path), 'wb') as f:
                    f.write(path.encode())
            self.assertEqual(whittle.load(folder), {'b.txt': b'b.txt', 'src/a.py': b'src/a.py'})


if __name__ == '__main__':
    unittest.main()
