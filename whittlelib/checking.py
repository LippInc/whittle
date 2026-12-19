"""Before the search, the failure is trusted only if it fails the same way every time; after it, the answer is
checked, and searched for again comparing whole errors when it failed only by its signature. Shrink and diff share
these steps and report the result each in its own words."""

from .text import cut
from .fingerprint import fails_otherwise, in_full, two_errors
from .search import search_cap


def hint(runner, target):
    """For a failure that does not depend on the input, what may cause it in how whittle was called, else '': a
    --timeout too short for the program, or a `{}` inside a word (code such as `d={}`) taken for the input's place."""
    text = ''
    if target == 'timeout':
        text += f'\nevery run went past --timeout {runner.timeout:g} s: if the program does not hang, raise --timeout'
    inside = [word for word in runner.cmd if '{}' in word and word != '{}']
    if inside:
        text += (f"\n`{{}}` inside {cut(inside[0], 40)!r} was replaced by the input's path too: if that is code, "
                 'not a path, put the code in a file')
    return text


def trust(runner, args, what, attempt, candidate):
    """Run the failing case --runs times and return its fingerprint; refuse to start on a flaky or passing case.
    Unless --timeout was given, the slowest of these runs sets the timeout for every later run. A strict fingerprint
    that changes from run to run (a random value in a message) cannot judge an answer: it is dropped, and said so."""
    results = runner.repeat(attempt, candidate)
    outcomes = {fp for fp, _ in results}
    if outcomes == {'no match'}:  # --match missed: do not say "passes" when the command exited non-zero
        raise SystemExit(f'whittle: --match {args.match.pattern!r} was not found in the output of {what} in all '
                         f'{args.runs} runs, so there is nothing to find')
    if outcomes == {'pass'}:
        raise SystemExit(f'whittle: {what} passes in all {args.runs} runs, so there is nothing to find')
    if len(outcomes) > 1:
        raise SystemExit(f'whittle: {what} ends in more than one way: {" | ".join(sorted(outcomes))}\n'
                         'see `whittle check` for how often each happens, or use --match or --any-failure')
    if runner.timeout is None:
        runner.timeout = 3 * max(seconds for _, seconds in results) + 1  # later runs: 3x the slowest, plus 1 s
    target = outcomes.pop()
    if len({in_full(fp) for fp, _ in results}) > 1:
        print('the whole error changes from run to run, so only its fingerprint is compared')
        target.full = None
    return target


def steady(runner, attempt, candidate, target):
    """Before a second search: run the original again, --runs times. Its whole error must still be the one trust()
    saw, else it changes from run to run after all (a set in a message is printed in an order that changes with each
    process's string hashes: three runs agree one time in four) and is dropped, as there. False when it is."""
    again = [fp for fp, _ in runner.repeat(attempt, candidate)]
    if all(in_full(fp) == in_full(target) for fp in again if fp == target):
        return True
    print('the whole error changes from run to run, so only its fingerprint is compared')
    target.full = None
    return False


def search_again(runner, attempt, original, target, ended, what):
    """After the check of the first answer (`ended`: its runs), whether to search again comparing whole errors: the
    first run that fails as the target by its fingerprint but not in full, said with both errors, else None. When the
    original's whole error proves to change from run to run (steady), whole errors are not compared, fingerprints are,
    exactly: an answer that matched only through same()'s <str> is searched again too."""
    other = fails_otherwise(target, ended)
    cap = search_cap(runner)  # the original's runs again and one search run must fit under it
    if other is None or runner.stopped or cap is not None and len(runner.runs) + runner.args.runs + 1 > cap:
        return None
    if steady(runner, attempt, original, target):
        print(f'{what} fail as the target by its fingerprint, but with another whole error:\n'
              f'{two_errors(target, other)}\nso whittle searches again from the start, comparing whole errors')
        return other
    other = fails_otherwise(target, ended)
    if other is not None:
        print(f'{what} fail as the target by its fingerprint, but not exactly:\n{two_errors(target, other)}\n'
              'so whittle searches again from the start, comparing fingerprints exactly')
    return other
