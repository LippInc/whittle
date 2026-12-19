"""check: run the command --runs times and show every way it ended."""
import collections

from .output import InputScope


def check(args, runner):
    """Run the command --runs times and show every distinct way it ended: how often, and how long the runs took.
    Exits 1 when there is more than one, so a flaky test fails the check."""
    runner.inputs = InputScope(runner.workspace.root)
    results = runner.repeat(lambda _: runner.run(), None)
    counts = collections.Counter(outcome for outcome, _ in results)
    for outcome in sorted(counts, key=lambda outcome: (-counts[outcome], outcome)):  # the most common first, ties by name
        seconds = sorted(s for ended, s in results if ended == outcome)
        print(f'  {len(seconds):3}x  {outcome}  ({seconds[0]:.2f}-{seconds[-1]:.2f} s)')
    return 0 if len(counts) == 1 else 1
