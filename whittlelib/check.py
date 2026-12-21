"""check: run the command --runs times and show every way it ended."""
import collections

from .fingerprint import Lines, canon_sets, compact, extra_error_lines
from .masking import Source
from .scope import InputScope
from .text import cut


def check(args, runner):
    """Run the command --runs times and show every distinct way it ended: how often, and how long the runs took.
    Exits 1 when there is more than one, so a flaky test fails the check."""
    runner.set_input(InputScope(runner.workspace.root))
    runner.keep_text = True
    results = runner.repeat(lambda _: runner.run(), None)
    ways = told_apart([outcome for outcome, _ in results], runner.inputs)
    counts = collections.Counter(ways)
    for way in sorted(counts, key=lambda way: (-counts[way], way)):  # most common first, then by name
        seconds = sorted(s for (_, s), ended in zip(results, ways) if ended == way)
        print(f'  {len(seconds):3}x  {way}  ({seconds[0]:.2f}-{seconds[-1]:.2f} s)')
    bases = sorted({outcome.basis for outcome, _ in results if outcome.basis and outcome.text is not None})
    if bases:
        print(f'  no error message was read ({", ".join(bases)}): runs that end alike are also told apart by a '
              'line that some print and others do not, each in two runs or more')
    return 0 if len(counts) == 1 else 1


def told_apart(outcomes, inputs):
    """Each run's way of ending, as check lists it: its outcome, split by lines that some runs print and others do
    not (each in two runs or more, masked for numbers, paths and ids, and insensitive to line order). For a weak
    basis (no error message: `exit code and last line only`, ...) every line counts; for a read error message only
    other error-looking lines count, so two different errors ending on one generic line (`FATAL: worker aborted`)
    still split while ordinary chatter above a stable error does not."""
    ways = list(outcomes)
    groups = collections.defaultdict(list)
    for at, outcome in enumerate(outcomes):
        groups[outcome].append(at)
    reader = Lines([], Source(''), inputs)
    for outcome, runs in groups.items():
        if len(runs) < 2 or not any(outcomes[at].text is not None for at in runs):
            continue
        printed, keys = {}, []
        for at in runs:
            text = outcomes[at].text
            if text is None:
                keys.append(set())
                continue
            if not outcomes[at].basis:
                text = extra_error_lines(text)
            seen = set()
            for plain, key in reader.lines(text)[0]:
                key = canon_sets(key)  # a set printed in another order is the same line (Lines.learn reads it so)
                if key:
                    ck = compact(key)
                    seen.add(ck)
                    printed.setdefault(ck, plain)
            keys.append(seen)
        counted = collections.Counter(key for seen in keys for key in seen)
        telling = {key for key, count in counted.items() if 2 <= count < len(runs)}
        if not telling:
            continue
        for at, seen in zip(runs, keys):
            # printed's order is fixed across runs, so the same set of lines in another order stays one way
            own = [printed[key] for key in printed if key in telling and key in seen]
            ways[at] = (f'{outcome}  (also printed: {cut(" / ".join(own), 200)})' if own
                        else f'{outcome}  (none of the lines the others print)')
    return ways
