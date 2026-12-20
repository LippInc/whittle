"""A busy machine (a build in the background) must not turn ordinary search runs into the failure 'timeout': with no
--timeout, a search run past the timeout whittle set (3x the original's slowest run, plus 1 s) times the original
again, and when that is slower too the timeout grows and the candidate runs once more (Runner.again).

The load is made, not waited for: the fixture counts its runs in files, and every run after the first FAST ones (the
runs that time the original) sleeps LOAD seconds first, the original's too, as on a machine that got slower.

Run from the repository root:   python -m unittest discover -s tests -k test_busy_machine
"""
import json
import os
import re
import subprocess
import sys
import time
import unittest

from test_cli import PY, CliTest, read, whittle

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from whittlelib.search import CHECKS, PROBES  # noqa: E402

LOAD = 2.5  # seconds each run sleeps once the machine is 'busy': past the ~1.2-1.5 s whittle sets for a quick script
RAISED = 'the machine is slower than when whittle timed your command: timeout raised to'

# argv: the input, the folder its runs are counted in, how many runs are quick, then how long every run sleeps, and how
# long a run sleeps once the machine is 'busy' (LOAD, or more where this machine is slow already: see calibrated_load)
LOADED = '''import json, os, sys, time, uuid
path, runs, fast, base, load = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5])
data = open(path, 'rb').read()
before = len(os.listdir(runs))
with open(os.path.join(runs, uuid.uuid4().hex), 'w') as f:
    json.dump({'path': os.path.abspath(path), 'data': data.decode()}, f)
if before >= fast:
    time.sleep(load)
if b'X' in data and b'Y' not in data:
    time.sleep(600)
time.sleep(base)
if b'BUG' in data:
    raise ValueError('bad input: BUG')
'''

SHRINK_FAST = 4  # shrink: the original where it is, twice more (trust), then copied alone once (runs_as_here)
DIFF_FAST = 7  # diff of two files: BAD where it is 3x (trust), GOOD 3x, then BAD copied alone once (settle)


def calibrated_load(script, folder):
    """How long a 'busy' run must sleep here: LOAD where a quick run takes what it takes on a quiet machine, more where
    this machine is slow already. whittle's timeout is 3x its slowest quick run + 1 s; a run that sleeps less than that
    never goes past it, and the search never raises it (a full suite on a loaded machine: 'timeout raised' missing).
    The slowest of three quick runs (a whole process each, as whittle times them) stands for the machine now."""
    runs = os.path.join(folder, 'calibration')
    os.makedirs(runs)
    data = os.path.join(folder, 'calibration.txt')
    with open(data, 'w') as f:
        f.write('alpha\n')
    slowest = 0.0
    for _ in range(3):
        start = time.monotonic()
        subprocess.run([PY, script, data, runs, '3', '0', '0'], check=True)
        slowest = max(slowest, time.monotonic() - start)
    return max(LOAD, 6 * slowest + 1.8)


class BusyMachineTest(CliTest):
    def fixture(self, fast, base=0.0):
        """The command: the loaded fixture, quick for its first `fast` runs; and the folder that counts them."""
        script = self.write('loaded.py', LOADED)
        runs = self.state('runs')
        os.makedirs(runs)
        load = calibrated_load(script, os.path.join(self.dir, 'calibrate'))
        return [PY, script, '{}', runs, str(fast), str(base), str(load)], runs

    def runs(self, folder):
        """Every run the fixture made: (the path it was given, its input's text)."""
        found = []
        for name in os.listdir(folder):
            with open(os.path.join(folder, name)) as f:
                run = json.load(f)
            found.append((run['path'], run['data']))
        return found

    def test_shrink_on_a_slower_machine_finds_the_small_answer(self):
        cmd, runs = self.fixture(SHRINK_FAST)
        path = self.write('job.cfg', 'alpha\nbeta\nBUG\ngamma\n')
        code, out = whittle('shrink', path, '-j', '4', '--', *cmd)
        self.assertCleanExit(out)
        self.assertEqual(out.count(RAISED), 1, out)  # said once, however many runs went past it at once
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'job.whittled.cfg')), b'BUG', out)

    def test_diff_on_a_slower_machine_finds_the_one_change(self):
        cmd, runs = self.fixture(DIFF_FAST)
        good = self.write('good/job.cfg', 'alpha\nbeta\ngamma\ndelta\n')
        bad = self.write('bad/job.cfg', 'alpha\nBUG\ngamma\nepsilon\n')
        code, out = whittle('diff', good, bad, '-j', '4', '--', *cmd)
        self.assertCleanExit(out)
        self.assertEqual(out.count(RAISED), 1, out)
        self.assertIn('1 of 2 changes cause it', out)
        self.assertIn('verified: GOOD + these fails as the target 3/3', out)
        self.assertEqual(code, 0, out)

    def test_a_candidate_that_hangs_stays_cheap(self):
        # the original stays quick (it holds Y); a candidate with X but no Y hangs: each costs one timeout, and at most
        # one run of the original beside it, never a second run of itself with a longer timeout
        cmd, runs = self.fixture(10 ** 6, base=0.5)  # 0.5 s a run: the machine's own jitter is far under SLOWER
        path = self.write('job.cfg', 'alpha\nY\nbeta\nX\nBUG\ngamma\n')
        code, out = whittle('shrink', path, '-j', '4', '--', *cmd)
        self.assertCleanExit(out)
        self.assertNotIn(RAISED, out)
        self.assertEqual(code, 0, out)
        self.assertEqual(read(os.path.join(self.dir, 'job.whittled.cfg')), b'BUG', out)
        made = self.runs(runs)
        hangs = [data for _, data in made if 'X' in data and 'Y' not in data]
        self.assertTrue(hangs, out)
        self.assertEqual(len(hangs), len(set(hangs)), out)  # no hanging candidate ran twice
        original = read(path).decode()
        copies = [p for p, data in made if data == original and os.path.dirname(p) != self.dir]
        self.assertLessEqual(len(copies) - 1, len(hangs), out)  # copied alone once (runs_as_here), then yardsticks

    def test_a_timeout_given_changes_nothing(self):
        # --timeout is the user's: a run past it is the failure 'timeout', and the original is never timed again
        cmd, runs = self.fixture(SHRINK_FAST)
        text = 'alpha\nbeta\nBUG\ngamma\n'
        path = self.write('job.cfg', text)
        code, out = whittle('shrink', path, '-j', '4', '--timeout', '1.5', '--', *cmd)
        self.assertCleanExit(out)
        self.assertNotIn(RAISED, out)
        self.assertIn(f'{len(text)} bytes -> {len(text)} bytes', out)  # every search run went past it: nothing went
        self.assertEqual(code, 1, out)

    def test_max_runs_counts_the_runs_that_time_the_original(self):
        cmd, runs = self.fixture(SHRINK_FAST)
        path = self.write('job.cfg', 'alpha\nbeta\nBUG\ngamma\n')
        # the first runs (SHRINK_FAST), one batch of 4 search runs, then room for one yardstick and one run again
        most = SHRINK_FAST + 4 + 2 + CHECKS['shrink'] * 3 + PROBES['shrink']
        code, out = whittle('shrink', path, '-j', '4', '--max-runs', str(most), '--', *cmd)
        self.assertCleanExit(out)
        self.assertIn(RAISED, out)
        searched = int(re.search(r' in (\d+) runs', out)[1])
        made = len(self.runs(runs))
        self.assertLessEqual(made, most, out)
        self.assertLessEqual(searched, most - CHECKS['shrink'] * 3 - PROBES['shrink'], out)  # the check still fits
        self.assertIn('verified: fails as the target in 3/3 runs', out)
        self.assertEqual(made, searched + 3, out)  # the yardstick is among the runs the search says it made



class SameBytesTest(unittest.TestCase):
    def test_two_candidates_of_the_same_bytes_at_once_run_once(self):
        # shrink keys each outcome by the candidate's bytes; two lines that are both blank give two candidates of the
        # same bytes, and in one parallel batch both missed the memory and both ran
        import threading
        import time
        from whittlelib.checking import Outcomes
        from whittlelib.fingerprint import Outcome
        from whittlelib.runner import Ran
        calls = []

        def attempt(candidate):
            calls.append(candidate)
            time.sleep(0.3)
            return Ran(Outcome('exit 1'), 0.3)
        outcomes = Outcomes(attempt)
        said = []
        threads = [threading.Thread(target=lambda: said.append(outcomes(b'k', b'\n'))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(said, ['exit 1'] * 4)
        self.assertEqual(len(calls), 1, 'a candidate of the same bytes ran while the first one ran')


if __name__ == '__main__':
    unittest.main()
