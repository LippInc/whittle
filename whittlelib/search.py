"""The search: delta debugging (ddmin) over the units of one round, and the rounds, coarse to fine, around it."""
import array
import collections
import hashlib
import itertools

from .runner import Stop


# What each mode keeps for the check of its answer under --max-runs: CHECKS times --runs, plus PROBES single runs; the
# search stops where these still fit. shrink checks the answer, and again under the original's name when the tool
# takes no other (javac), after one more run (the probe); diff checks the answer, BAD without it, and GOOD.
CHECKS = {'shrink': 2, 'diff': 3}
PROBES = {'shrink': 1}
# the fewest --max-runs accepts, times --runs: the first runs and the check. diff: BAD's and GOOD's first runs, then
# CHECKS; shrink: the original's first runs and one check of the answer
FEWEST = {'shrink': 2, 'diff': 5}
# after 1-minimal settles, try removing pairs when at most this many units remain (C(10, 2) = 45 pairs at most;
# measured on prices.json: 7 lines -> +18 runs (+8.5 %), while 16-17 tokens stay above the cap)
PAIR_LIMIT = 10


def pieces(count):
    """'1 piece', '2 pieces', '1,234 pieces': the progress line's count."""
    return f'{count:,} piece' + ('' if count == 1 else 's')


def max_runs_cap(runner):
    """The search cap from --max-runs alone, or None when --max-runs was not given."""
    args = getattr(runner, 'args', None)
    if not args or not getattr(args, 'max_runs', 0):
        return None
    mode = getattr(args, 'mode', None)
    reserved = CHECKS.get(mode, 0) * getattr(args, 'runs', 0) + PROBES.get(mode, 0)
    return args.max_runs - reserved


def hit_internal_cap(runner):
    """Did whittle's internal cap (`runner.limit`), rather than --max-runs, bind the search?
    True whenever `runner.limit` is set and no stricter --max-runs cap stopped it first (so raising
    --max-runs cannot allow more runs)."""
    internal = getattr(runner, 'limit', None)
    if internal is None:
        return False
    user = max_runs_cap(runner)
    return user is None or internal <= user


def stopped_early_line(runner, interrupted):
    """Why the search stopped early, truthful for this run."""
    if interrupted:
        return 'stopped early: reporting the smallest failing case found so far'
    if hit_internal_cap(runner):
        return ("stopped early (whittle's internal run cap on the stricter search): "
                'reporting the smallest failing case found so far')
    if max_runs_cap(runner) is not None:
        return (f'stopped early (--max-runs {runner.args.max_runs}): '
                'reporting the smallest failing case found so far')
    return 'stopped early: reporting the smallest failing case found so far'


def search_cap(runner):
    """How many runs in all the search may have reached when it stops (None: no --max-runs): --max-runs is a cap on
    every run, the first runs and the answer's check included, so the search stops where the check still fits.
    (With the check, and a second search's run of the original, on top, --max-runs 8 made 15 runs.)"""
    args = runner.args
    caps = [cap for cap in [getattr(runner, 'limit', None)] if cap is not None]  # its own: checking
    if args.max_runs:
        mode = getattr(args, 'mode', None)
        reserved = CHECKS.get(mode, 0) * getattr(args, 'runs', 0) + PROBES.get(mode, 0)
        caps.append(args.max_runs - reserved)
    return min(caps, default=None)


def has_room(runner, runs):
    """May `runs` more runs start under --max-runs?"""
    return not runner.args.max_runs or runner.run_count + runs <= runner.args.max_runs


def _key(candidate):
    """A candidate's 16-byte digest. Keeping and re-hashing the tuples themselves cost memory and time that grew
    with the square and the cube of the input (4,000 units no run could shrink: 261 MB, 235 s of search alone)."""
    return hashlib.blake2b(array.array('q', candidate).tobytes(), digest_size=16).digest()


def _first_failing(candidates, fails, runner, cache):
    """The first `(tag, candidate)` in order that fails, running only as many as it takes to
    know which: the next -j untested ones at a time."""
    candidates = iter(candidates)
    ahead = collections.deque()  # (key, tag, candidate) read but not yet known to pass
    while True:
        while len({k for k, _, _ in ahead if k not in cache}) < runner.args.jobs:
            item = next(candidates, None)
            if item is None:
                break
            tag, candidate = item
            ahead.append((_key(candidate), tag, candidate))
        while ahead and ahead[0][0] in cache:
            k, tag, candidate = ahead.popleft()
            if cache[k]:
                return tag, candidate
        if not ahead:
            return None, None
        cap = search_cap(runner)
        if cap is not None and runner.run_count >= cap:
            raise Stop
        room = runner.args.jobs if cap is None else cap - runner.run_count
        batch = {}
        for k, _, candidate in ahead:
            if k not in cache and len(batch) < min(room, runner.args.jobs):
                batch[k] = candidate
        cache.update(zip(batch, runner.map(fails, batch.values())))


def ddmin(units, fails, runner, on_better, try_chunks=True, rotate=False, step=2, cache=None):
    """Delta debugging: return a 1-minimal subset of `units` (which must fail as a whole) that still fails.

    ddmin splits the units into n chunks and tests each chunk, then each complement. The first candidate that still
    fails becomes the new set; when none fails it splits twice as fine, and it stops when no single unit can go, so
    the answer is 1-minimal: removing any one unit makes the failure disappear. Candidates are tuples of the units'
    original indices, so the cache knows a subset however ddmin reached it. A round's candidates run in parallel, but
    the winner is always the first failing one in list order: the answer never depends on -j or on timing.

    The defaults are the textbook ddmin (a test pins its exact runs); shrink changes three of them to save runs:
    - `try_chunks=False`: try only the complements (at n = 2 the two chunks are each other's complement). A chunk
      that fails removes all but 1/n of the units at once, which pays on a big input; in what is left of a
      multi-line input after the line rounds almost every chunk alone passes, and each one tried is a run spent.
    - `rotate=True`: after a complement fails, go on from the next chunk, not from the first, and skip the chunks
      until the next restart: a sweep over n chunks costs about n runs, not n for each unit it removes. Still
      1-minimal.
    - `step`: how many times finer each split is when nothing failed. 4 reaches single tokens in half the splits, on
      source code whose lines are already 1-minimal, so most of its tokens must stay.
    Together with shrink's comment and whitespace passes, they took a 33-line Java file (about 1 s a run) from no
    answer in 6 minutes to one in 1,056 runs (2026-12-19).
    """
    if cache is None:
        cache = {}  # _key(candidate) -> does it fail?
    units = tuple(units)
    n = 2  # how many chunks the units are split into
    start = 0  # rotating cursor in range(n) for complement sweeps when `rotate` is set
    check_chunks = try_chunks
    while units:  # the empty set goes first in every round: tested once, then answered by cache
        size = len(units)
        cuts = [i * size // n for i in range(n + 1)]
        chunks = [units[cuts[i]:cuts[i + 1]] for i in range(n)] if size > 1 else []
        use_chunks = chunks if (check_chunks or n == 2) else []
        order = [(start + k) % n for k in range(n)] if rotate else range(n)
        rests = ((i, units[:cuts[i]] + units[cuts[i + 1]:]) for i in order if n > 2)
        tag, hit = _first_failing(itertools.chain(
            [(-1, ())], ((-1, c) for c in use_chunks), rests
        ), fails, runner, cache)
        if hit is not None:
            on_better(hit)
            if tag < 0:  # empty set or chunk hit: restart coarse
                n, start, check_chunks = 2, 0, try_chunks
            else:  # complement hit: keep granularity (and continue sweep when rotating)
                n = max(n - 1, 2)
                start = tag % n if rotate else 0
                check_chunks = False if rotate else try_chunks
            units = hit
        elif n < size:
            n, start, check_chunks = min(step * n, size), 0, try_chunks
        else:
            break
    return units


def drop_pairs(units, fails, runner, on_better, cache, try_chunks=True, rotate=False, step=2,
               pair_limit=PAIR_LIMIT):
    """Pair pass: once 1-minimal settles, for at most `pair_limit` units try removing each pair (two coupled units
    neither of which can go alone). When a pair goes, re-run ddmin on what is left and repeat until no pair goes."""
    units = tuple(units)
    while 2 < len(units) <= pair_limit:
        pairs = ((0, units[:i] + units[i + 1:j] + units[j + 1:])
                 for i in range(len(units)) for j in range(i + 1, len(units)))
        _, hit = _first_failing(pairs, fails, runner, cache)
        if hit is None:
            break
        on_better(hit)
        units = ddmin(hit, fails, runner, on_better,
                      try_chunks=try_chunks, rotate=rotate, step=step, cache=cache)
    return units


def reduce(runner, rounds, kept, fails_on, save, try_chunks=True, rotate=False, step=2,
           pair_limit=PAIR_LIMIT, quiet=False):
    """Run ddmin once per round, then a pair pass on the settled answer, and return the units kept at the end.

    Each round regroups what the last one kept into (units, removable) groups, finer each time (shrink: blocks,
    lines, tokens; diff: files, hunks, blocks, lines); only removable groups can go. Every smaller failing case is
    saved at once, so Ctrl-C or --max-runs still leaves the best answer found so far. `quiet`: do not print
    `stopped early` (for best-effort auxiliary searches run after the main search has finished).
    """
    def pick(chosen, groups):
        """The units of every fixed group and of the chosen removable ones (a set of group numbers), in order."""
        picked = []
        for i, (units, removable) in enumerate(groups):
            if not removable or i in chosen:
                picked.extend(units)
        return picked

    try:
        active = None
        for number, regroup in enumerate(rounds, 1):
            runner.progress.show(f'round {number} of {len(rounds)}: {pieces(len(kept))} left')
            groups = regroup(kept)
            removable = [i for i, (_, can_go) in enumerate(groups) if can_go]

            def fails(chosen, groups=groups):
                return fails_on(pick(set(chosen), groups))

            def better(chosen, groups=groups, number=number):
                """A smaller failing case: it becomes `kept`, and is saved at once."""
                nonlocal kept
                kept = pick(set(chosen), groups)
                save(kept)
                runner.progress.show(f'round {number} of {len(rounds)}: {pieces(len(kept))} left')

            cache = {}
            chosen = ddmin(removable, fails, runner, better,
                           try_chunks=try_chunks, rotate=rotate, step=step, cache=cache)
            better(chosen)
            if removable:
                active = (chosen, fails, better, cache)
        if active is not None:
            chosen, fails, better, cache = active
            drop_pairs(chosen, fails, runner, better, cache,
                       try_chunks=try_chunks, rotate=rotate, step=step, pair_limit=pair_limit)
    except (Stop, KeyboardInterrupt) as stop:
        runner.stop_search(interrupted=isinstance(stop, KeyboardInterrupt))
        runner.progress.show('')
        if not quiet:
            print(stopped_early_line(runner, isinstance(stop, KeyboardInterrupt)))
    runner.progress.show('')
    return kept
