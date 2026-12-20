"""check: run the command --runs times and show every way it ended."""
import collections
import itertools
import re

from .fingerprint import ERROR_START, Lines, canon_sets, compact
from .masking import Source
from .scope import InputScope
from .text import cut

# `ERR 0x1A`, `E101:` (masked: `EN:`): an error's code with no word ERROR_START knows
ERR_WORD = re.compile(r'(?i:\berr\b)|\b[A-Z]N\b')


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
              'line that some print and others do not, each in two runs or more (not by one word that changes, '
              'such as a name)')
    return 0 if len(counts) == 1 else 1


def told_apart(outcomes, inputs):
    """Each run's way of ending, as check lists it: its outcome, unless that outcome was read on a weak basis (no error
    message: `exit code and last line only`, ...). Such runs can end alike and still have failed in different ways
    (three error codes over one generic `FAILED` line), so each group of them is split by the lines its runs print, as
    shrink's weak-basis check compares them (masked: numbers, paths, ids). A line counts only when two runs or more of
    the group print it and others do not, so a line no two runs share (a random id the masking missed) splits nothing;
    each part is named by all such lines it printed, in order."""
    ways = list(outcomes)
    groups = collections.defaultdict(list)
    for at, outcome in enumerate(outcomes):
        if outcome.basis and outcome.text is not None:
            groups[outcome].append(at)
    reader = Lines([], Source(''), inputs)
    for outcome, runs in groups.items():
        printed, spaced, keys = {}, {}, []
        for at in runs:
            seen = {}  # a dict keeps the order the run printed them in
            for plain, key in reader.lines(outcomes[at].text)[0]:
                key = canon_sets(key)  # a set printed in another order is the same line (Lines.learn reads it so)
                if key and compact(key) not in seen:
                    seen[compact(key)] = True
                    printed.setdefault(compact(key), plain)
                    spaced.setdefault(compact(key), key)
            keys.append(list(seen))
        counted = collections.Counter(key for seen in keys for key in seen)
        telling = {key for key, count in counted.items() if 2 <= count < len(runs)}
        telling -= one_slot(telling, spaced)
        if not telling:
            continue
        for at, seen in zip(runs, keys):
            own = [printed[key] for key in seen if key in telling]
            ways[at] = (f'{outcome}  (also printed: {cut(" / ".join(own), 200)})' if own
                        else f'{outcome}  (none of the lines the others print)')
    return ways


def one_slot(telling, spaced):
    """The telling lines that differ from another one in a single word, none of them saying anything went wrong
    (`worker alpha started`, `worker bravo started`): one line whose word changes from run to run, such as a name,
    which with enough runs recurs in two of them; it tells no failure apart. Lines that differ in more words, or say
    something went wrong (`ERR bad header`, `ERR bad checksum`), still do."""
    words = {key: spaced[key].split(' ') for key in telling if not ERROR_START.search(spaced[key])
             and not ERR_WORD.search(spaced[key])}
    alike = set()
    for a, b in itertools.combinations(sorted(words), 2):
        if len(words[a]) == len(words[b]) and sum(x != y for x, y in zip(words[a], words[b])) == 1:
            alike.update((a, b))
    return alike
