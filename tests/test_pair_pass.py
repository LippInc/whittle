"""Tests for the pair pass after the 1-minimal search (whittlelib/search.py).

Run from the repository root:   python -m unittest tests.test_pair_pass -v
"""
import contextlib
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import whittlelib.search as search_mod  # noqa: E402
from whittlelib.rounds import each  # noqa: E402
from whittlelib.search import reduce  # noqa: E402
from test_core import fake_runner  # noqa: E402

WHITTLE = os.path.join(ROOT, 'whittle.py')
PY = sys.executable


def whittle(*args):
    """Run whittle; return (exit code, combined stdout+stderr with LF line ends)."""
    done = subprocess.run([PY, WHITTLE, *args], capture_output=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def run_reduce(units, interesting, jobs=1, max_runs=None, interrupt_at=None, **kwargs):
    """Run search.reduce with a pure predicate; return (kept, calls, saved, stopped)."""
    runner = fake_runner(jobs=jobs, max_runs=max_runs)
    stopped = []
    runner.stop_search = lambda interrupted=False: stopped.append(interrupted)
    runner.progress = SimpleNamespace(show=lambda status=None: None)
    calls, saved = [], []

    def fails_on(chosen):
        key = tuple(chosen)
        calls.append(key)
        runner.processes.append(key)
        if interrupt_at is not None and runner.run_count == interrupt_at:
            raise KeyboardInterrupt
        return interesting(set(chosen))

    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            kept = reduce(runner, [each], list(units), fails_on, saved.append, **kwargs)
    finally:
        runner.pool.shutdown()
    return kept, calls, saved, stopped


class PairPassTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='whittle-pair-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_coupled_rename_and_import_are_removed_and_verified(self):
        # Coupled pair: pkg/util.py -> pkg/helpers.py rename and `from pkg.helpers import f3`.
        # Neither can go alone (ImportError / ModuleNotFoundError), so 1-minimal keeps 4 of 6;
        # the pair pass drops both together, leaving only the print line and the None line (2 of 6).
        root = pathlib.Path(self.dir)
        for sub in ('good/pkg', 'bad/pkg'):
            (root / sub).mkdir(parents=True)
        util = ''.join(f'def f{i}(x): return x + {i}\n' for i in range(6))
        (root / 'good/pkg/util.py').write_text(util, encoding='utf-8')
        (root / 'good/pkg/__init__.py').write_text('', encoding='utf-8')
        (root / 'good/main.py').write_text('from pkg.util import f3\nprint(f3(1))\n', encoding='utf-8')
        (root / 'good/README.txt').write_text('version 1\n', encoding='utf-8')
        helpers = (util.replace('def f3(x): return x + 3', 'def f3(x): return x + 3 if x else None')
                       .replace('def f1(x): return x + 1', 'def f1(x): return x + 1  # one'))
        (root / 'bad/pkg/helpers.py').write_text(helpers, encoding='utf-8')
        (root / 'bad/pkg/__init__.py').write_text('', encoding='utf-8')
        (root / 'bad/main.py').write_text('from pkg.helpers import f3\nprint(f3(0) + 1)\n', encoding='utf-8')
        (root / 'bad/README.txt').write_text('version 2\n', encoding='utf-8')

        code, out = whittle('diff', str(root / 'good'), str(root / 'bad'), '--', PY, 'main.py')
        self.assertEqual(code, 0, out)
        self.assertIn('2 of 6 changes cause it', out)
        self.assertIn('print(f3(0) + 1)', out)
        self.assertIn('return x + 3 if x else None', out)
        self.assertNotIn('from pkg.helpers import f3', out)
        self.assertNotIn('renamed', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3; BAD - these fails that way 0/3', out)

    def test_a_pair_that_cannot_go_stays(self):
        # Four units where every unit is required: no single unit and no pair can go.
        # The pair pass must still probe non-adjacent pairs (e.g. removing (0, 2) -> (1, 3)) and keep all four.
        kept, calls, _, _ = run_reduce([0, 1, 2, 3], lambda s: s == {0, 1, 2, 3}, jobs=1)
        self.assertEqual(kept, [0, 1, 2, 3])
        self.assertIn((1, 3), calls, 'the pair pass did not try removing a non-adjacent pair')
        self.assertEqual(len(calls), len(set(calls)), 'a candidate ran twice')

    def test_an_answer_larger_than_pair_limit_is_left_one_minimal(self):
        # At K units (PAIR_LIMIT), a non-adjacent coupled pair (0, k - 1) that ddmin cannot drop by chunks
        # goes in the pair pass; at K + 1 units, the pair pass does not run, leaving the 1-minimal answer intact.
        k = getattr(search_mod, 'PAIR_LIMIT', 10)
        # Size K: units 1..k-2 are required, and opposite-end pair (0, k - 1) are coupled
        req_k = set(range(1, k - 1))
        interesting_k = lambda s: req_k <= s and ((0 in s) == ((k - 1) in s))
        kept_k, _, _, _ = run_reduce(range(k), interesting_k, jobs=1)
        self.assertEqual(kept_k, list(range(1, k - 1)), f'pair should go at size {k}')

        # Size K + 1: same shape, one more required unit -> exceeds PAIR_LIMIT, so 1-minimal answer stays
        req_big = set(range(1, k))
        interesting_big = lambda s: req_big <= s and ((0 in s) == (k in s))
        kept_big, _, _, _ = run_reduce(range(k + 1), interesting_big, jobs=1)
        self.assertEqual(kept_big, list(range(k + 1)), f'answer of size {k + 1} > {k} must stay 1-minimal')

    def test_pair_removal_reruns_single_unit_search_and_repeats(self):
        # Required units {1, 5} (so no single chunk holds both); interleaved coupled pairs (0, 4) and (2, 6),
        # with unit 3 required only while (0, 4) are present. ddmin settles at all 7 units; the pair pass
        # drops (0, 4), re-runs single-unit ddmin which drops 3, then repeats and drops (2, 6), leaving [1, 5].
        def interesting(s):
            if not ({1, 5} <= s):
                return False
            if (0 in s) != (4 in s):
                return False
            if (0 in s or 4 in s) and 3 not in s:
                return False
            if (2 in s) != (6 in s):
                return False
            return True

        kept, calls, _, _ = run_reduce(range(7), interesting, jobs=4)
        self.assertEqual(kept, [1, 5])
        self.assertEqual(len(calls), len(set(calls)))

    def test_pair_pass_respects_max_runs_and_interrupt(self):
        # Four units, all required: ddmin runs 11 distinct subsets (its halves already cover removing (0, 1) and
        # (2, 3)), then the pair pass would test the 4 other pairs: (0, 2), (0, 3), (1, 2), (1, 3). A max_runs of 13
        # must let the pair pass run at most 2 more and stop cleanly.
        kept, calls, _, stopped = run_reduce([0, 1, 2, 3], lambda s: s == {0, 1, 2, 3}, jobs=4, max_runs=13)
        self.assertEqual(kept, [0, 1, 2, 3])
        self.assertEqual(len(calls), 13)
        self.assertEqual(stopped, [False])

        # Ctrl-C during the pair pass (on run 13) reports interrupted and keeps the best saved answer.
        kept_i, _, saved_i, stopped_i = run_reduce([0, 1, 2, 3], lambda s: s == {0, 1, 2, 3}, jobs=1, interrupt_at=13)
        self.assertEqual(kept_i, [0, 1, 2, 3])
        self.assertEqual(kept_i, saved_i[-1])
        self.assertEqual(stopped_i, [True])


if __name__ == '__main__':
    unittest.main()
