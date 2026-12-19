"""check: run the command --runs times and show every way it ended."""
import collections

from .output import InputScope


def check(args, runner):
    """Run the command --runs times and show every distinct way it ended: how often, and how long the runs took.
    Exits 1 when there is more than one, so a flaky test fails the check."""
    runner.inputs = InputScope(runner.workspace.root)
    results = runner.repeat(lambda _: runner.run(), None)
    counts = collections.Counter(fp for fp, _ in results)
    for fp in sorted(counts, key=lambda f: (-counts[f], f)):  # the most common first, ties by name
        secs = sorted(s for f, s in results if f == fp)
        print(f'  {len(secs):3}x  {fp}  ({secs[0]:.2f}-{secs[-1]:.2f} s)')
    return 0 if len(counts) == 1 else 1
