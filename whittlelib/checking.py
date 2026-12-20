"""Before the search, the failure is trusted only if it fails the same way every time; after it, the answer is
checked, and searched for again comparing whole errors when it failed only by its signature. Shrink and diff share
these steps and report the result each in its own words."""
import os
import re
import shlex
import subprocess
import sys
import threading

from .text import cut, plural
from .fingerprint import (Lines, canon_sets, differs, fails_otherwise, in_full, same, same_in_full,
                          two_errors, volatile_pattern)
from .refusals import Refused
from .places import shown
from .runner import PATIENCE, Late
from .search import hit_internal_cap, search_cap


# the fewest runs a search with every line in its check may take (see search_and_check)
LINED_RUNS = 300
# characters of output the searches keep (Ran outcomes), so that no search runs a candidate twice; each outcome counts
# OUTCOME_SIZE more for itself
SEEN_TEXT, OUTCOME_SIZE = 32_000_000, 200


def trust(runner, args, what, attempt, candidate):
    """Run the failing case --runs times and return its fingerprint; refuse to start on a flaky or passing case.
    Unless --timeout was given, the slowest of these runs sets the timeout for every later run. A strict fingerprint
    that changes from run to run (a random value in a message) cannot judge an answer: it is dropped, and said so."""
    results = runner.repeat(attempt, candidate)
    own = next((o for o, _ in results if o.own_folder), None)
    if own is not None:
        raise Refused(
            f'whittle: {what} failed on a whittle work folder ({own.own_folder}), not your program '
            f'({cut(own.printed or own, 160)})\n'
            'that failure is whittle\'s doing (for example a tool walking the temp folder while '
            'another whittle runs), so whittle will not search for it'
        )
    outcomes = {outcome for outcome, _ in results}
    runs_said = '1 run' if args.runs == 1 else f'all {args.runs} runs'
    if outcomes == {'no match'}:  # --match missed: do not say "passes" when the command exited non-zero
        raise Refused(f'whittle: --match {args.match.pattern!r} was not found in the output of {what} in '
                         f'{runs_said}, so there is nothing to find' + flaky_hint(runner, args))
    if outcomes == {'pass'}:
        raise Refused(f'whittle: {what} passes in {runs_said}, so there is nothing to find'
                         + flaky_hint(runner, args))
    target = None
    if len(outcomes) > 1:
        always_failed = not ({'pass', 'timeout', 'no match'} & outcomes)
        pat = volatile_pattern(sorted(outcomes)) if always_failed else None
        if pat is None:
            advice = 'see `whittle check` for how often each happens'
            if always_failed and not args.match and not args.any_failure:
                advice += ', or use --match or --any-failure'
            raise Refused(
                f'whittle: {what} ends in more than one way: {" | ".join(sorted(outcomes))}\n'
                f'{advice}'
            )
        target = results[0][0]
        if pat[0] == 'unordered':
            target.unordered = True
        else:
            target.sig_re, target.sig_exact_re = pat[1], pat[2]
    else:
        target = outcomes.pop()
    if len({outcome.pointed for outcome, _ in results}) > 1:
        target.pointed = None  # its runs point at other lines (one of two places, in hash order): no line pins it
    slowest = max(seconds for _, seconds in results)
    if runner.timeout is None:
        runner.timeout = 3 * slowest + 1  # later runs: 3x the slowest, plus 1 s
        runner.timed = (slowest, runner.timeout)  # a search run past it times the original again (Runner.again)
    if target.text is not None:  # a failure whittle read, or --match's output (not --any-failure, a timeout)
        target.lines = Lines([outcome.text for outcome, _ in results], runner.source, runner.inputs)
    if len({in_full(outcome) for outcome, _ in results}) > 1:
        allow_varying_whole(target, [outcome for outcome, _ in results])
    return target


def flaky_hint(runner, args):
    """The second line of the nothing-to-find messages: how to see whether the failure comes up only sometimes.
    check gives the command no input, so `{}` becomes the input's path (BAD for diff); a command that read its input
    on stdin gets no hint, since check would run it on an empty one."""
    path = args.inputs[-1] if args.inputs else None
    if path is None or not any('{}' in word or word == path for word in runner.typed):
        return ''
    typed = [word.replace('{}', path) for word in runner.typed]
    command = subprocess.list2cmdline(typed) if os.name == 'nt' else shlex.join(typed)
    return f'\nif it fails for you only sometimes, `whittle check --runs 20 -- {command}` shows how often'


def allow_varying_whole(target, outcomes):
    """The original's whole error differed between its runs (`outcomes`): let an answer's differ the same way (a
    printed set's order, a random token in a fixed message), else compare the fingerprint alone, and say so."""
    fulls = [o.full for o in outcomes if o.full is not None]
    same_echoes = len({o.echoes for o in fulls}) == 1 if fulls else False
    if target.unordered and same_echoes and len({canon_sets(f) for f in fulls}) == 1:
        return  # only a set's order differs, which target.unordered already lets through
    fpat = (volatile_pattern(fulls, allow_str=False)
            if len(fulls) == len(outcomes) and same_echoes else None)
    if fpat is not None and fpat[0] == 'unordered':
        target.unordered = True
    elif fpat is not None and fpat[0] == 'pattern' \
            and (target.full.echoes or target.sig_re is not None):
        target.full_re = fpat[1]
    else:
        print('the whole error changes from run to run, so only its fingerprint is compared')
        target.full = None


def search_and_check(runner, target, strict, find_answer, check_answer, attempt, original, what):
    """Search, check the answer, and search once more from the start when the check finds it fails otherwise; returns
    a Checked. These are the steps after trust() that shrink and diff share.

    Two things start a second search, each at most once, and each adds to the other: each check run failed as the
    target by its signature but one not in full (from then on `strict`: whole errors are compared); or every run
    failed as the target in full but one printed what the original never did (from then on `lined`: that check, Lines,
    is inside the search too). The first answer is then set aside (`set_aside`: its size and how it differed).

    `strict`: whether the first search compares whole errors already (when the target has no whole error to compare,
    same() alone would let its <str> wildcard through unchecked); `find_answer(alike)`: an answer from a search whose
    runs count when alike(target, outcome); `check_answer(answer, strict)`: the outcomes of the answer's check runs,
    and whether the mode is done with it (no second search on whole errors); `attempt`, `original`: to run the
    original again (see steady); `what(answer)`: the answer's size, as search_again says it."""
    lined, runs_before, first_runs, set_aside = False, runner.run_count, None, None
    internal_budget = None
    runner.yardstick = (attempt, original)  # how a search run past the timeout times the original again
    while True:
        alike = with_lines(same_in_full if strict else same, target.lines if lined else None)
        answer = find_answer(alike)
        searched = runner.run_count
        hit_internal = hit_internal_cap(runner)
        runner.limit_search(None)
        first_runs = searched - runs_before if first_runs is None else first_runs  # the first search's runs
        if runner.interrupted:  # Ctrl-C: exit 130 at once, no check runs
            return Checked(answer, searched, [], target, runner)
        # --max-runs or the stricter search's internal cap ran out before it found anything smaller
        if set_aside is not None and runner.stopped and answer == original:
            return Checked(answer, searched, [], target, runner, budget_exhausted=set_aside,
                           internal_limit=internal_budget if hit_internal else None)
        ended, done = check_answer(answer, strict)
        checked = Checked(answer, searched, ended, target, runner)
        if checked.confirmed == runner.args.runs:  # every check run failed as the target in full
            if lined or not checked.new \
                    or not search_lined(runner, attempt, original, target, checked, what(answer)):
                return checked  # verified (perhaps once the original printed that line too), or no lined search
            set_aside = (what(answer), checked.how_it_differs())
            # a search with every line in its check takes at most twice the first's runs (LINED_RUNS at least): where
            # each run prints a line the original never did, it tries every candidate
            lined = True
            internal_budget = max(2 * first_runs, LINED_RUNS)
            runner.limit_search(internal_budget)
            continue
        if done or strict:  # the mode is done with it, or whole errors were compared already: NOT verified
            return checked
        if search_again(runner, attempt, original, target, ended, what(answer)) is None:
            return checked  # no second search would help, or there is no room for one (see search_again)
        set_aside = (what(answer), checked.how_it_differs())
        strict = True  # once: a second answer that fails otherwise is NOT verified
        internal_budget = max(2 * first_runs, LINED_RUNS) if lined else None
        runner.limit_search(internal_budget)


class Outcomes:
    """Each candidate's outcome in the searches, by a key of its bytes (or of the changes chosen): run
    once, then remembered, so the search again runs nothing the first search ran (its check is the
    first's and more, read from the same outcome), nor a round what an earlier one did. Up to
    SEEN_TEXT characters of output are kept; past that a candidate runs again. The original's own
    runs (trust, steady) and an answer's check never come from here: they run again on purpose."""

    def __init__(self, attempt):
        self.attempt, self.seen, self.kept = attempt, {}, 0
        # key -> an Event set when its run ends: two candidates of the same bytes in one parallel batch (two different
        # lines that are both blank) ran both; the second now waits for the first's outcome
        self.running, self.lock = {}, threading.Lock()

    def __call__(self, key, candidate):
        while True:
            with self.lock:
                outcome = self.seen.get(key)
                if outcome is not None:
                    return outcome
                ended = self.running.get(key)
                if ended is None:
                    ended = self.running[key] = threading.Event()
                    break
            ended.wait()  # then its outcome is remembered, or (past SEEN_TEXT, a stopped search) this one runs
        try:
            ran = self.attempt(candidate)
            if isinstance(ran, Late):  # past the timeout whittle set: a slower machine, or a hang (Runner.again)
                ran = ran.again(self.attempt, candidate)
            outcome = ran.outcome
            size = len(outcome.text or '') + OUTCOME_SIZE
            with self.lock:
                if self.kept + size <= SEEN_TEXT:
                    self.kept += size
                    self.seen[key] = outcome
        finally:
            with self.lock:
                del self.running[key]
            ended.set()
        return outcome


def with_lines(alike, lines):
    """alike(), and with `lines` (Lines) no line the original never printed either."""
    if lines is None:
        return alike
    return lambda target, outcome: alike(target, outcome) and not lines.new([outcome.text])


def search_lined(runner, attempt, original, target, checked, what):
    """When every check run failed as the target in full but one printed what the original never
    did: run the original again (it may print that too, now and then) and, if the answer still does,
    say so and whether there is room under --max-runs for a search with that check inside it."""
    cap = search_cap(runner)
    if runner.stopped or (cap is not None and runner.run_count + runner.args.runs + 1 > cap):
        return False
    again = [outcome for outcome, _ in runner.repeat(attempt, original)]
    target.lines.add([outcome.text for outcome in again if outcome.text is not None])
    checked.new = target.lines.new([outcome.text for outcome in checked.ended])
    if checked.new:
        verb = 'fails' if what == '1 byte' else 'fail'
        print(f'{what} {verb} as the target, but the answer {checked.new}\n'
              'so whittle searches again from the start, comparing every line too'
              + ', and the numbers of the error' * target.lines.numbered)
    return bool(checked.new)


def late_runs(ended, runner):
    """A line for check runs that went past the timeout whittle set itself, and past PATIENCE times it when run again
    (see Runner.repeat): a slow program, not a flaky failure, which --timeout cures. '' when none did, or with
    --timeout."""
    late = sum(outcome == 'timeout' for outcome in ended)
    if not late or runner.args.timeout is not None or runner.timeout is None:
        return ''
    return (f"\n{late} of the {plural(len(ended), 'run')} went past the {runner.timeout:.3g} s timeout whittle set (3x the "
            f"original's slowest run, plus 1 s), and past {runner.timeout * PATIENCE:.3g} s when run again: if the "
            'program can be that slow, give --timeout SECONDS')


class Checked:
    """An answer and its check, for the mode to report: `answer`; `searched`, the runs that found it
    (the check's own are counted apart); `ended`, the outcomes of the check's runs, none when Ctrl-C
    stopped the search; `confirmed`, how many of them failed as the target in full; `other`, the
    first that failed as the target by its signature only, when every run did (else None); `new`,
    when every run failed as the target in full, what one printed that the original never did
    (Lines.new), else ''.

    shrink alone sets the rest, after its search: `disk_checked`, `ignored_input`, `disk_flaky` and `disk_error`,
    what its check of the answer on disk found (reads_original); `left`, what earlier runs left in the folder beside
    an empty answer, '' when nothing."""

    def __init__(self, answer, searched, ended, target, runner, budget_exhausted=None,
                 internal_limit=None):
        self.answer, self.searched, self.ended, self.target = answer, searched, ended, target
        self.interrupted = runner.interrupted
        self.budget_exhausted = budget_exhausted
        self.internal_limit = internal_limit
        self.max_runs = runner.args.max_runs
        self.ignored_input = None
        self.disk_checked = False
        self.disk_error = None
        self.disk_flaky = None
        self.left = ''
        self.verified_runs = runner.args.runs
        self.other = (None if (self.interrupted or budget_exhausted)
                      else fails_otherwise(target, ended))
        self.confirmed = sum(same_in_full(target, outcome) for outcome in ended)
        self.late = '' if self.interrupted else late_runs(ended, runner)
        self.new = ''
        if not budget_exhausted and self.confirmed == self.verified_runs \
                and target.lines is not None:
            self.new = target.lines.new([outcome.text for outcome in ended])
        self.weak = ''
        if not budget_exhausted and not self.interrupted and self.confirmed == self.verified_runs \
                and not self.new:
            self.weak = weak_refusal(answer, ended, target, runner)

    @property
    def verified(self):
        """Did every run of the check fail as the target, in full, printing nothing the original
        never did, and passing the weak-basis guard?"""
        return (not self.budget_exhausted and self.ignored_input is None
                and self.disk_error is None and self.disk_flaky is None
                and self.confirmed == self.verified_runs and not self.new and not self.weak)

    @property
    def label(self):
        """How a verified answer is called: by what it was compared, when that was not a specific error message."""
        return f'verified (by {self.target.basis})' if self.target.basis else 'verified'

    def how_it_differs(self):
        """For NOT verified: how the answer that failed by its signature differs, and both errors;
        or what it printed that the original never did."""
        if self.new:
            return self.new
        return f'{differs(self.target)}:\n{two_errors(self.target, self.other)}'


def ran_out(set_aside, internal_limit, max_runs, args, goal, cannot):
    """Why an answer is not verified when the search again ran out of runs before it found anything smaller
    (Checked.budget_exhausted): what stopped it, under whittle's own cap (`internal_limit`) or --max-runs (`max_runs`);
    what the first search found and why it was set aside (`set_aside`); what to do. `goal`: what the search could not
    do; `cannot`: the case the advice under the internal cap is for. shrink's verdict and diff's say it so."""
    found, reason = set_aside
    earlier = f'the earlier search found {found}, which was set aside because it {reason}'
    if internal_limit is not None:
        advice = f'if {cannot}, wrap the command to check only the error you want'
        if not args.any_failure:
            if args.match:
                advice += ' (or use --any-failure instead if any non-zero exit counts)'
            else:
                advice += ' (or use --any-failure if any non-zero exit counts)'
        return (f"the stricter search hit whittle's internal {internal_limit}-run cap before it could {goal}\n"
                f'{earlier}\n{advice}')
    if max_runs:
        return (f'--max-runs {max_runs} ran out during the stricter search before it could {goal}\n'
                f'{earlier}\nraise --max-runs to finish the stricter search')
    return f'the stricter search stopped before it could {goal}\n{earlier}'


def search_again(runner, attempt, original, target, ended, what):
    """After the check of the first answer (`ended`: its runs), whether to search again comparing whole errors: the
    first run that fails as the target by its fingerprint but not in full, said with both errors, else None. When the
    original's whole error proves to change from run to run (steady), whole errors are not compared, fingerprints are,
    exactly: an answer that matched only through same()'s <str> is searched again too."""
    other = fails_otherwise(target, ended)
    cap = search_cap(runner)  # the original's runs again and one search run must fit under it
    if other is None or runner.stopped or (cap is not None and runner.run_count + runner.args.runs + 1 > cap):
        return None
    verb = 'fails' if what == '1 byte' else 'fail'
    if steady(runner, attempt, original, target):
        print(f'{what} {verb} as the target by its fingerprint, but with another whole error:\n'
              f'{two_errors(target, other)}\nso whittle searches again from the start, comparing whole errors')
        return other
    other = fails_otherwise(target, ended)  # steady() may have dropped target.full or set unordered: ask again
    if other is not None:
        print(f'{what} {verb} as the target by its fingerprint, but not exactly:\n{two_errors(target, other)}\n'
              'so whittle searches again from the start, comparing fingerprints exactly')
    return other


def steady(runner, attempt, candidate, target):
    """Before a second search: run the original again, --runs times. Its whole error must still be the one trust()
    saw, else it changes from run to run after all (a set in a message is printed in an order that changes with each
    process's string hashes: three runs agree one time in four) and is dropped, as there. False when it is."""
    again = [outcome for outcome, _ in runner.repeat(attempt, candidate)]
    if target.lines is not None:
        target.lines.add([outcome.text for outcome in again if outcome.text is not None])
    matching = [o for o in again if same(target, o)]
    if any(o.pointed != target.pointed for o in matching):
        target.pointed = None  # as in trust(): runs of the original that point at other lines pin none
    if all(in_full(outcome) == in_full(target) for outcome in matching):
        return True
    if target.full_re is not None and target.full is not None and all(
            o.full is not None and o.full.echoes == target.full.echoes
            and target.full_re.fullmatch(o.full) is not None for o in matching):
        return True
    fulls = [target.full] + [o.full for o in matching if o.full is not None]
    if target.full is not None and len(fulls) == len(matching) + 1 \
            and len({f.echoes for f in fulls}) == 1 and len({canon_sets(f) for f in fulls}) == 1:
        target.unordered = True
        return True
    print('the whole error changes from run to run, so only its fingerprint is compared')
    target.full = None
    return False


def compared_by(target):
    """For the `target:` line: what was compared, when whittle read no specific error message, else ''."""
    return f'; compared by {target.basis}' if target.basis else ''


def uses_stdin(runner):
    """Whether this run feeds a single input file to the command's stdin (no `{}` in the command)."""
    args = runner.args
    if any('{}' in word for word in runner.typed):
        return False
    if getattr(args, 'mode', None) == 'shrink':
        return True
    return (getattr(args, 'mode', None) == 'diff' and not getattr(args, 'env', False)
            and len(getattr(args, 'inputs', ())) >= 2 and os.path.isfile(args.inputs[1]))


def refuse_in_place(how, place):
    """Stop (exit 2) before a candidate is written at FILE, which only --in-place allows: `how` the input fails
    otherwise where else it could run, and how to let whittle write there. shrink and diff say it in these words."""
    print(f'whittle: {how}, so its candidates would have to be written at '
          f'{shown(place.path)} itself, which whittle has not touched; run again with '
          f'--in-place to let it (the original kept as {shown(place.backup)} and put '
          'back at the end)', file=sys.stderr)
    raise SystemExit(2)


def quote_arg(word):
    """`word` in quotes, so a shell takes it as one argument."""
    if os.name == 'nt':
        quoted = subprocess.list2cmdline([word])  # a quote in it is escaped, as a Windows program reads one
        if quoted.startswith('"') and quoted.endswith('"'):
            return quoted
        return '"' + re.sub(r'(\\+)$', r'\1\1', quoted) + '"'
    return "'" + word.replace("'", "'\\''") + "'"


def rerun_with_match(runner, pattern):
    """The command to run whittle again, as it was given, with `--match PATTERN`."""
    args = runner.args
    head = ['whittle', args.mode, *args.inputs]
    if getattr(args, 'env', False):
        head.append('--env')
    if args.runs != 3:
        head.extend(['--runs', str(args.runs)])
    if args.timeout is not None:
        head.extend(['--timeout', f'{args.timeout:g}'])
    if args.max_runs:
        head.extend(['--max-runs', str(args.max_runs)])
    join = subprocess.list2cmdline if os.name == 'nt' else shlex.join
    return f'{join(head)} --match {quote_arg(pattern)} -- {join(runner.typed)}'


def weak_refusal(answer, ended, target, runner, disk_checked=False):
    """On a weak basis only (`target.basis`: no error message was read): why an answer that failed as the target
    in every check run is not verified all the same. The runs were compared by their exit code and one line at
    most, so an answer may fail for another reason: one that is empty, or that lost a line the original printed.
    Says what was compared, the lost lines, and the command to run again with `--match` holding on to one.
    '' when verification may stand. `disk_checked`: as for hint()."""
    if not target.basis:
        return ''
    lost = target.lines.lost([outcome.text for outcome in ended], answer) if target.lines is not None else []
    if not lost:
        if answer != b'':
            return ''
        if target == 'timeout':
            return ('is empty: every run hung, and whittle compared the runs by that alone, so an empty input that '
                    'hangs for another reason (a read that waits for more) looks the same\n'
                    'run again with `--match` naming what the command prints just before the real hang (unbuffered, '
                    'as `python -u` prints):\n'
                    f'  {rerun_with_match(runner, "what it prints before it hangs")}' + hint(runner, target, disk_checked))
        return (f'is empty: whittle compared the runs by {target.basis}, and the command printed nothing else, so '
                f'an empty input that fails for another reason looks the same\n'
                'run again with `--match` naming what the real failure prints, or with `--any-failure` to count every '
                'non-zero exit as the failure:\n'
                f'  {rerun_with_match(runner, "what the real failure prints")}' + hint(runner, target, disk_checked))
    shown = ''.join(f'\n  original: {cut(line, 200)}' for line in lost[:3])
    more = f'\n  ... and {len(lost) - 3} more' if len(lost) > 3 else ''
    # a loop's progress about a good input item is no line to hold on to: the answer would keep that item, not the cause
    pinned = target.lines.pin_line(lost)
    held = ('the last' if len(lost) > 1 else 'it') if pinned == lost[-1] else \
        f'"{cut(pinned, 80)}"' if pinned is not None else 'what the real failure prints'
    return (f'{"is empty and loses" if answer == b"" else "loses"} {len(lost)} line{"s" * (len(lost) > 1)} the '
            f'original printed, which whittle did not compare (it compared the runs by {target.basis}):{shown}{more}\n'
            f'run again with `--match` to hold on to {held}:\n'
            f'  {rerun_with_match(runner, target.lines.pin(pinned[:200]) if pinned is not None else "what the real failure prints")}')


def hint(runner, target, disk_checked=False):
    """For a failure that does not depend on the input, what may cause it in how whittle was called, else '': a
    --timeout too short for the program, a `{}` inside a word (code such as `d={}`) taken for the input's place,
    or no `{}` at all (so the input went to stdin rather than by path). When `disk_checked` is True, the disk
    probe already proved emptying the original on disk changes nothing, so the disk-read advice is omitted."""
    text = ''
    if target == 'timeout' and runner.args.timeout is not None:
        text += f'\nevery run went past --timeout {runner.timeout:g} s: if the program does not hang, raise --timeout'
    inside = [word for word in runner.cmd if '{}' in word and word != '{}']
    if inside:
        text += (f"\n`{{}}` inside {cut(inside[0], 40)!r} was replaced by the input's path too: if that is code, "
                 'not a path, put the code in a file')
    if uses_stdin(runner):
        name = os.path.basename(runner.args.inputs[-1]) if runner.args.inputs else 'the file'
        if runner.args.mode == 'diff':
            text += (f"\nno `{{}}` in the command, so whittle sent {name} on stdin: if the command "
                     'reads a file by path, pass `{}`; if it reads a file by name from disk, diff '
                     'two folders instead')
        elif disk_checked:
            text += (f"\nno `{{}}` in the command, so whittle sent candidates on stdin rather than "
                     f"by path: if the command reads {name} by path, pass `{{}}`")
        else:
            text += (f"\nno `{{}}` in the command, so whittle sent candidates on stdin rather than "
                     f"by path: if the command reads {name} by path, pass `{{}}`; if it reads {name} "
                     'by name from disk, use `whittle diff GOOD BAD -- ...` on two folders')
    return text
