"""Property tests: whittle's guarantees checked on thousands of generated cases against brute force or a reference.

The hand-picked tests in test_core.py show the behaviour on cases a person chose; these check the promises on cases
nobody chose. Every generator is seeded, so a failure names its seed and repeats exactly. Standard library only:

    python -m unittest discover -s tests            (with everything else)
    python -m unittest test_properties -v           (from inside tests/, these alone)

What is checked, and against what:
- The search's answer still fails and is 1-minimal (no single unit can go), on small sets where every subset can be
  tried by brute force; for a monotone failure (needs all of some set of units) it is exactly one of the minimal sets.
- The search runs exactly what a plain sequential ddmin runs, gives the same answer with any number of parallel
  runs, never runs one subset twice, and every smaller case it reports really fails.
- The whole search (the one-by-one search, then the pair pass) ends where no unit can go and, at 10 units or fewer,
  no pair can go either: brute force over every pair agrees, and no subset runs twice.
- Splitting a file into indentation blocks loses no byte and keeps the order, whatever the indentation or line ends.
- Applying any subset of a diff's edits gives the same files as a simple reference patcher; all edits give BAD, none
  give GOOD, also for trees with added, deleted, binary and renamed files.
- A failure's signature does not change when paths, numbers, addresses or ids in its output change.
"""
import contextlib
import io
import itertools
import os
import random
import sys
import threading
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import whittlelib.search as search_mod  # noqa: E402
from whittlelib.edits import materialize, plan, refine  # noqa: E402
from whittlelib.fingerprint import signature  # noqa: E402
from whittlelib.rounds import each, nested  # noqa: E402
from test_core import fake_runner, search, textbook_ddmin  # noqa: E402  (same folder: unittest puts tests/ on the path)

CASES = 300  # generated cases per property; the whole file runs in a few seconds


def whole_search(units, interesting, jobs):
    """The search as whittle runs it (one-by-one search, then the pair pass) with a pure predicate;
    return (answer, every candidate tested)."""
    runner, calls, lock = fake_runner(jobs), [], threading.Lock()
    runner.stop_search = lambda interrupted=False: None
    runner.progress = SimpleNamespace(show=lambda status=None: None)

    def fails_on(chosen):
        with lock:
            calls.append(tuple(chosen))
            runner.processes.append(tuple(chosen))
        return interesting(set(chosen))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            answer = search_mod.reduce(runner, [each], list(units), fails_on, lambda kept: None)
    finally:
        runner.pool.shutdown()
    return answer, calls


def monotone(rng, n):
    """A failure that needs every unit of at least one of a few random sets (like a bug that needs two lines together)."""
    terms = [frozenset(rng.sample(range(n), rng.randint(1, min(4, n)))) for _ in range(rng.randint(1, 3))]
    return lambda s: any(t <= s for t in terms)


def arbitrary(rng, n):
    """Any failure at all: each subset fails or passes at random (but always the same way), the whole set fails.
    Real commands are not monotone: removing a line can also end the failure by breaking the input."""
    table, everything, salt = {}, frozenset(range(n)), rng.random()

    def fails(s):  # decided by the subset itself, not by the order of the questions (parallel runs ask in any order)
        key = frozenset(s)
        if key not in table:
            table[key] = key == everything or random.Random(f'{salt} {sorted(key)}').random() < 0.3
        return table[key]
    return fails


def one_minimal_sets(n, interesting):
    """Brute force: every subset of range(n) that fails while each one-smaller subset passes."""
    found = []
    for size in range(n + 1):
        for combo in itertools.combinations(range(n), size):
            s = set(combo)
            if interesting(s) and not any(interesting(s - {u}) for u in s):
                found.append(tuple(combo))
    return found


class SearchProperties(unittest.TestCase):
    def test_answer_is_one_minimal_by_brute_force(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            n = rng.randint(1, 10)
            interesting = (monotone if seed % 2 else arbitrary)(rng, n)
            answer = tuple(search(list(range(n)), interesting, jobs=rng.choice((1, 4)))[0])
            self.assertIn(answer, one_minimal_sets(n, interesting), f'seed {seed}')

    def test_monotone_failure_ends_at_a_minimal_set(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            n = rng.randint(1, 12)
            interesting = monotone(rng, n)
            answer = set(search(list(range(n)), interesting)[0])
            smaller = [set(c) for k in range(len(answer)) for c in itertools.combinations(sorted(answer), k)]
            self.assertTrue(interesting(answer), f'seed {seed}')
            self.assertFalse(any(interesting(s) for s in smaller), f'seed {seed}: a strict subset also fails')

    def test_runs_exactly_what_a_sequential_ddmin_runs(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            n = rng.randint(1, 24)
            interesting = (monotone if seed % 2 else arbitrary)(rng, n)
            answer, calls, _ = search(list(range(n)), interesting, jobs=1)
            reference, runs = textbook_ddmin(list(range(n)), interesting, keep_granularity=True)
            self.assertEqual(answer, reference, f'seed {seed}')
            self.assertEqual(len(calls), runs, f'seed {seed}')

    def test_whole_search_ends_where_no_unit_or_pair_can_go(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            n = rng.randint(1, 12)
            interesting = (monotone if seed % 2 else arbitrary)(rng, n)
            answer, calls = whole_search(range(n), interesting, jobs=rng.choice((1, 4)))
            kept = set(answer)
            self.assertTrue(interesting(kept), f'seed {seed}: the answer must still fail')
            self.assertFalse(any(interesting(kept - {u}) for u in kept), f'seed {seed}: a single unit can go')
            if len(kept) <= search_mod.PAIR_LIMIT:
                pair = next((p for p in itertools.combinations(sorted(kept), 2) if interesting(kept - set(p))), None)
                self.assertIsNone(pair, f'seed {seed}: the pair {pair} can go')
            self.assertEqual(len(calls), len(set(calls)), f'seed {seed}: a subset ran twice')

    def test_parallel_runs_never_change_the_answer(self):
        for seed in range(CASES // 3):
            rng = random.Random(seed)
            n = rng.randint(2, 40)
            interesting = (monotone if seed % 2 else arbitrary)(rng, n)
            answers = {tuple(search(list(range(n)), interesting, jobs=jobs)[0]) for jobs in (1, 2, 3, 8)}
            self.assertEqual(len(answers), 1, f'seed {seed}: {answers}')

    def test_no_subset_runs_twice_and_every_reported_case_fails(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            n = rng.randint(1, 30)
            interesting = (monotone if seed % 2 else arbitrary)(rng, n)
            answer, calls, better = search(list(range(n)), interesting, jobs=rng.choice((1, 4)))
            self.assertEqual(len(calls), len(set(calls)), f'seed {seed}')
            sizes = [len(b) for b in better]
            self.assertEqual(sizes, sorted(set(sizes), reverse=True), f'seed {seed}: reports must shrink')
            self.assertTrue(all(interesting(set(b)) for b in better), f'seed {seed}')
            if better:
                self.assertEqual(list(better[-1]), answer, f'seed {seed}: the last report is the answer')


def indented_text(rng):
    """Lines a parser would accept or reject alike: nested blocks, closers, blank lines, tabs, CRLF, no final newline."""
    lines = []
    for _ in range(rng.randint(0, 30)):
        depth = rng.choice((0, 0, 2, 4, 8))
        body = rng.choice((b'key: 1', b'}', b'] ,', b')', b'if x:', b'else:', b'', b'\tx = 2', b'"s": [', b'# c'))
        lines.append(b' ' * depth + body + rng.choice((b'\n', b'\n', b'\r\n')))
    if lines and rng.random() < 0.3:
        lines[-1] = lines[-1].rstrip(b'\r\n')
    return lines


class StructureProperties(unittest.TestCase):
    def test_blocks_lose_no_byte_at_any_level(self):
        for seed in range(CASES):
            lines = indented_text(random.Random(seed))
            for regroup in nested(lines):
                groups = regroup(lines)
                self.assertEqual([u for units, _ in groups for u in units], lines, f'seed {seed}')
                self.assertTrue(all(units for units, _ in groups), f'seed {seed}: an empty group')


def text_pair(rng):
    """GOOD and BAD as lists of lines from a small alphabet, so the diff has replaces, inserts and deletes."""
    good = [rng.choice(b'abcdef') for _ in range(rng.randint(0, 15))]
    bad = list(good)
    for _ in range(rng.randint(1, 6)):
        at = rng.randint(0, len(bad))
        action = rng.choice(('insert', 'delete', 'replace'))
        if action == 'insert' or not bad:
            bad.insert(at, rng.choice(b'abcdefXYZ'))
        elif action == 'delete':
            del bad[min(at, len(bad) - 1)]
        else:
            bad[min(at, len(bad) - 1)] = rng.choice(b'XYZ')
    return b''.join(bytes([c]) + b'\n' for c in good), b''.join(bytes([c]) + b'\n' for c in bad)


def reference_patch(good, edits):
    """Apply line edits the slow obvious way: from the last position to the first, so earlier positions stay valid."""
    lines = good.splitlines(True)
    for _, _, i1, i2, added, _ in sorted(edits, key=lambda e: (e[2], e[3], e[5]), reverse=True):
        lines[i1:i2] = list(added)
    return b''.join(lines)


class DiffProperties(unittest.TestCase):
    def test_any_subset_of_edits_matches_a_reference_patch(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            good, bad = text_pair(rng)
            slots, groups = plan({'f': good}, {'f': bad})
            edits = [line for group in groups for edit in group for line in refine(edit)]
            for _ in range(5):
                chosen = [e for e in edits if rng.random() < 0.5]
                rng.shuffle(chosen)  # the order a caller lists them in must not matter
                got = materialize(slots, chosen, {'f': good}, {'f': bad}).get('f', good)
                self.assertEqual(got, reference_patch(good, chosen), f'seed {seed}')

    def test_all_edits_give_bad_and_none_give_good_for_trees(self):
        for seed in range(CASES):
            rng = random.Random(seed)
            good, bad = {}, {}
            for i in range(rng.randint(1, 5)):
                g, b = text_pair(rng)
                kind = rng.choice(('changed', 'added', 'deleted', 'renamed', 'binary', 'same'))
                if kind in ('changed', 'same', 'binary'):
                    good[f'f{i}'] = g + b'\0' * (kind == 'binary')
                    bad[f'f{i}'] = (g if kind == 'same' else b) + b'\0' * (kind == 'binary')
                elif kind == 'added':
                    bad[f'f{i}'] = b
                elif kind == 'deleted':
                    good[f'f{i}'] = g
                else:
                    good[f'old{i}'], bad[f'new{i}'] = g * 3, g * 3 + b  # mostly the same: a rename
            slots, groups = plan(good, bad)
            edits = [line for group in groups for edit in group for line in refine(edit)]
            present = lambda files: {k: v for k, v in files.items() if v is not None}
            unchanged = {k: v for k, v in good.items() if bad.get(k) == v}  # diff() leaves these out of the slots
            self.assertEqual({**unchanged, **present(materialize(slots, edits, good, bad))}, bad, f'seed {seed}')
            self.assertEqual({**unchanged, **present(materialize(slots, [], good, bad))}, good, f'seed {seed}')


class SignatureProperties(unittest.TestCase):
    def test_paths_numbers_addresses_and_ids_do_not_split_a_failure(self):
        template = ('Traceback (most recent call last):\n  File "{path}/run.py", line {n1}, in <module>\n'
                    '  File "{path}/lib.py", line {n2}, in {func}\n'
                    '{exc}: cannot read {quoted} at {hex} (id {uuid}, after {n3} ms)\n')
        for seed in range(CASES):
            rng = random.Random(seed)
            func, exc = rng.choice(('parse', 'load_row', 'main')), rng.choice(('ValueError', 'KeyError', 'OSError'))
            shape = rng.choice(('number', 'temp name', 'phrase', 'empty'))  # a changing value keeps its shape
            letters = 'abcdefghijklmnopqrstuvwxyz0123456789_'

            def output():
                path = rng.choice(('/tmp/whittle-' + str(rng.randint(0, 99999)), 'C:\\Users\\x\\AppData\\Local\\Temp\\w'
                                   + str(rng.randint(0, 999)), '/home/u/' + rng.choice(('a', 'bb', 'proj'))))
                return template.format(path=path, n1=rng.randint(1, 999), n2=rng.randint(1, 999), func=func, exc=exc,
                                       # a quoted word ('price', 'tax-rate') names a key: another failure, so not
                                       # drawn here; a temp name is Python's own: tmp + 8 random letters or digits
                                       quoted=repr({'number': f'{rng.randint(0, 99)},{rng.randint(0, 9)}',
                                                    'temp name': 'tmp' + ''.join(rng.choice(letters) for _ in range(8)),
                                                    'phrase': f'a, b {rng.randint(0, 9)}', 'empty': ''}[shape]),
                                       hex=hex(rng.getrandbits(48)),
                                       uuid='%08x-%04x-%04x-%04x-%012x' % tuple(rng.getrandbits(b) for b in (32, 16, 16, 16, 48)),
                                       n3=rng.randint(0, 10 ** 6))
            first = signature(output())
            self.assertEqual({signature(output()) for _ in range(5)}, {first}, f'seed {seed}')
            other = 'TypeError' if exc != 'TypeError' else 'IndexError'
            self.assertNotEqual(signature(output().replace(exc, other)), first, f'seed {seed}')


if __name__ == '__main__':
    unittest.main()
