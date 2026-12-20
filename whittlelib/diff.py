"""diff GOOD BAD: the fewest changes between two files, trees, git revisions or environment dumps that cause BAD's
failure, checked both ways (GOOD plus these fails; BAD without these does not, unless other changes cause it too)."""
import contextlib
import os
import sys

from .text import plural
from .masking import Source
from .scope import InputScope
from .fingerprint import Outcome, same, same_in_full
from .files import ignores_case
from .places import Original, Watch, names_work_folder, shown
from .runner import Ran, decoded, printable
from .rounds import each, nested
from .search import has_room, hit_internal_cap, reduce, search_cap
from .checking import (Checked, Outcomes, compared_by, hint, search_and_check, trust, uses_stdin,
                       with_lines)
from .inputs import load, read_env, same_kind
from .edits import clashes, coarse, describe, materialize, plan, refine, unbuildable


COPIED_FILES = 100_000  # at most about this many files copied into work folders: a big tree gets fewer parallel runs
UNBUILDABLE = Outcome('cannot be built: a file and a folder of one name')


class Changes:
    """What diff searches through: `edits`, the changes from GOOD to BAD; `rounds`, how they are grouped, coarse to
    fine; `attempt(chosen)`, a run of GOOD with the chosen edits; `show(edit, before)`, an edit as the answer shows it;
    `source`, the texts a message may quote from the input; `scope`, which files are the input (InputScope);
    `in_trees`, whether the command runs inside a copy of each tree. Two single files run where
    they are first (see InPlace): `first()` runs BAD there before trust(), `settle(target)` decides
    where the search runs, `put_back()` gives BAD back its own bytes."""

    def __init__(self, edits, rounds, attempt, show, source, scope, in_trees):
        self.edits, self.rounds, self.attempt, self.show = edits, rounds, attempt, show
        self.source, self.scope, self.in_trees = source, scope, in_trees
        self.first = self.settle = self.put_back = lambda *_: None
        self.where = lambda: 'copy'  # where candidates run (InPlace.where for two single files)


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways."""
    changes = environment_changes(args, runner) if args.env else file_changes(args, runner)
    edits, attempt = changes.edits, changes.attempt

    def good_failed():
        raise SystemExit(f'whittle: GOOD failed as the target during the search, after passing {args.runs}/'
                         f'{args.runs} before it: the failure is flaky (`whittle check` shows how often) or depends '
                         'on something outside GOOD and BAD')

    ran = Outcomes(attempt)  # each candidate's outcome, for every search: none runs twice
    number = {id(edit): n for n, edit in enumerate(edits)}

    def remembered(chosen):
        """The key a candidate's outcome is remembered by, or None: GOOD itself (no change chosen) runs again each
        time, which is how a GOOD that starts to fail during the search is caught."""
        key = tuple(number.get(id(edit), -1) for edit in chosen)
        return None if not key or -1 in key else key

    def outcome_of(chosen):
        """A candidate's outcome, remembered (see remembered)."""
        key = remembered(chosen)
        # keyed by where candidates run too: one from a copy never stands in for one in BAD's place
        if key is None:
            return attempt(chosen).outcome
        return ran((changes.where(), key), chosen)

    def search(alike):
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        def fails(chosen):
            outcome = outcome_of(chosen)
            return runner.count_slip(outcome, alike(target, outcome), remembered(chosen))

        runner.start_search()
        answer = reduce(runner, changes.rounds, edits, fails, lambda chosen: None)
        if not answer:  # only GOOD itself can make the answer empty, and it passed in every run before the search
            good_failed()
        if not runner.stopped and (search_cap(runner) is None or runner.run_count < search_cap(runner)):
            if alike(target, attempt([]).outcome):
                good_failed()
        return answer

    def check(answer, strict):
        return [outcome for outcome, _ in runner.repeat(attempt, answer)], False

    def show(answer):
        return ''.join(changes.show(edit, before) for before, edit in zip([None] + answer, answer))

    runner.source = Source('\n'.join(changes.source))  # what a message may quote from the input
    runner.inputs = changes.scope
    if uses_stdin(runner):
        print("no `{}` in the command, so whittle sends the input on stdin")
    changes.first()
    target = trust(runner, args, 'BAD', attempt, edits)
    target.exact_echoes = True  # a candidate's line is GOOD's or BAD's whole: a copy of it is the target's or another
    if target.lines is not None:
        target.lines.exact = True
    work = names_work_folder(target.text, runner.workspace.root, [*args.inputs[:2], os.getcwd()])
    if work:
        raise SystemExit(f'whittle: the failure names a whittle work folder ({work}), so '
                         'whittle caused it, not BAD (another whittle running at the same time, '
                         'whose folder the command walked into); run whittle again once it has '
                         'ended')
    clean = [outcome for outcome, _ in runner.repeat(attempt, [])]
    print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))}'
          f'{compared_by(target)})')
    changes.settle(target)
    if target.lines is not None:  # what GOOD prints is no new failure either
        target.lines.add([outcome.text for outcome in clean if outcome.text is not None],
                         original=False)
    if any(same_in_full(target, outcome) for outcome in clean):
        raise SystemExit('whittle: GOOD fails the same way too, so the difference is not what causes it'
                         + ('\nthe command runs inside a copy of each folder: name a file outside it by its full path'
                            if changes.in_trees and target != 'timeout' else '') + hint(runner, target))
    strict = target.full is None  # as in shrink
    if not strict and any(same(target, outcome) for outcome in clean):  # only whole errors tell GOOD's from BAD's
        print('GOOD fails as the target by its fingerprint, but with another whole error: whittle compares whole '
              'errors')
        strict = True
    checked = search_and_check(runner, target, strict, search, check, attempt, edits,
                               lambda answer: f'{len(answer)} of {plural(len(edits), "change")}')
    answer = checked.answer
    if checked.interrupted:
        changes.put_back()
        print(f'{len(answer)} of {plural(len(edits), "change")} so far ({plural(checked.searched, "run")}):')
        print(printable(show(answer)), end='')
        print(f'not verified: stopped by {runner.why}')
        return 130
    if checked.budget_exhausted:
        print(f'{len(answer)} of {plural(len(edits), "change")} ({plural(checked.searched, "run")}):')
        print(f'NOT verified: {verdict(checked, 0, runner=runner)}')
        return 1
    rest = [edit for edit in edits if edit not in answer]
    reverted_runs = [outcome for outcome, _ in runner.repeat(attempt, rest)]
    reverted = sum(same_in_full(target, outcome) for outcome in reverted_runs)
    revert_note = ''
    # when BAD - these fails another way (e.g. broken syntax from a split edit), prefer an answer
    # whose revert passes if one exists within the run budget — without pulling in an independent
    # second bug (extra edits that alone reproduce the other failure)
    if (checked.verified and not reverted and any(o != 'pass' for o in reverted_runs)
            and all(o == 'pass' for o in clean) and not runner.stopped
            and 0 < len(answer) < len(edits) and len(edits) <= 64):
        cap = search_cap(runner)
        room = (cap - runner.run_count) if cap is not None else 200
        if room >= 2 * args.runs + 10:
            bad_rev = next(o for o in reverted_runs if o != 'pass')
            alike_fin = with_lines(same_in_full, target.lines)
            before_revert = runner.run_count
            runner.limit_search(min(max(2 * checked.searched, 60), 200))
            was_stopped = runner.stopped
            alt = reduce(
                runner, changes.rounds, edits,
                lambda chosen: alike_fin(target, outcome_of(chosen))
                and outcome_of([e for e in edits if e not in chosen]) == 'pass',
                lambda chosen: None,
                quiet=True,
            )
            hit_max = cap is not None and runner.run_count >= cap
            revert_stopped = runner.stopped and not runner.interrupted
            revert_internal = hit_internal_cap(runner)
            runner.limit_search(None)
            if not hit_max and not runner.interrupted:
                runner.stopped = was_stopped
            accepted, no_room = False, False
            if not runner.interrupted and alt and len(alt) < len(edits) and alt != answer:
                accept = True
                if set(answer) < set(alt) and has_room(runner, 1):
                    extra = [e for e in alt if e not in answer]
                    if same(bad_rev, attempt(extra).outcome):
                        accept = False  # extra is an independent second bug, not a revert fix
                if accept:
                    if has_room(runner, 2 * args.runs):
                        alt_ended = [o for o, _ in runner.repeat(attempt, alt)]
                        alt_chk = Checked(alt, runner.run_count, alt_ended, target, runner)
                        if alt_chk.verified:
                            alt_rest = [e for e in edits if e not in alt]
                            alt_rev_runs = [o for o, _ in runner.repeat(attempt, alt_rest)]
                            if all(o == 'pass' for o in alt_rev_runs):
                                answer, checked = alt, alt_chk
                                rest, reverted_runs, reverted = alt_rest, alt_rev_runs, 0
                                accepted = True
                    else:
                        no_room = True
            if not accepted and not runner.interrupted and (revert_stopped or no_room):
                spent = runner.run_count - before_revert
                if (not revert_internal or no_room) and args.max_runs:
                    revert_note = (f'\nwhittle looked for changes whose revert passes and stopped '
                                   f'at --max-runs {args.max_runs} after {plural(spent, "run")} '
                                   'without finding them')
                else:
                    revert_note = (f'\nwhittle looked for changes whose revert passes and stopped '
                                   f'after {plural(spent, "run")} without finding them')
    # GOOD once more when BAD - these still failed, or a stopped search did not try them all: it must still pass
    if checked.verified and (reverted or (runner.stopped and len(answer) < len(edits))):
        good_again = runner.repeat(attempt, []) if reverted else [attempt([])]
        if any(same_in_full(target, outcome) for outcome, _ in good_again):
            good_failed()
    changes.put_back()
    print(f'{len(answer)} of {len(edits)} changes cause it ({plural(checked.searched, "run")}):')
    print(printable(show(answer)), end='')
    print(f'{checked.label if checked.verified else "NOT verified"}: GOOD + these fails as the target '
          f'{checked.confirmed}/{args.runs}; BAD - these fails that way {reverted}/{args.runs}\n'
          f'{verdict(checked, reverted, reverted_runs, runner=runner, revert_note=revert_note)}')
    if runner.slipped:
        print(runner.slip_line())
    return 0 if checked.verified else 1


def verdict(checked, reverted, reverted_runs=(), runner=None, revert_note=''):
    """What the check of a diff's answer means, under its numbers."""
    if checked.budget_exhausted:
        prev_what, prev_reason = checked.budget_exhausted
        if checked.internal_limit is not None:
            args = getattr(runner, 'args', None)
            advice = ('if the changes cannot be reduced without changing those lines, wrap the '
                      'command to check only the error you want')
            if not getattr(args, 'any_failure', False):
                if getattr(args, 'match', None):
                    advice += ' (or use --any-failure instead if any non-zero exit counts)'
                else:
                    advice += ' (or use --any-failure if any non-zero exit counts)'
            return (f"the stricter search hit whittle's internal {checked.internal_limit}-run cap "
                    'before it could reduce the changes\n'
                    f'the earlier search found {prev_what}, which was set aside because it '
                    f'{prev_reason}\n'
                    f'{advice}')
        if checked.max_runs:
            return (f'--max-runs {checked.max_runs} ran out during the stricter search before '
                    'it could reduce the changes\n'
                    f'the earlier search found {prev_what}, which was set aside because it '
                    f'{prev_reason}\nraise --max-runs to finish the stricter search')
        return ('the stricter search stopped before it could reduce the changes\n'
                f'the earlier search found {prev_what}, which was set aside because it '
                f'{prev_reason}')
    if checked.verified:
        if reverted:
            return 'other changes cause it too'
        other = sorted({str(o) for o in reverted_runs if o != 'pass'})
        if other:
            return ('so reverting just these ends this failure, though BAD - these fails '
                    f'another way: {" | ".join(other)}' + revert_note)
        return 'so reverting just these ends this failure'
    if checked.weak:
        return f'it fails as the target, but it {checked.weak}'
    if checked.new:
        return f'it fails as the target, but it {checked.new}'
    if checked.other is not None:
        return f'it fails as the target by its fingerprint, but {checked.how_it_differs()}'
    return ('the failure did not come back every time: it is flaky (`whittle check` shows how often) or depends on '
            'something outside GOOD and BAD'
            + checked.late)


def environment_changes(args, runner):
    """diff --env: the variables that differ, each one edit; a candidate is GOOD's environment with BAD's value of
    each chosen variable."""
    good = read_env(args.inputs[0])
    bad = read_env(args.inputs[1])
    edits = [key for key in sorted(set(good) | set(bad)) if good.get(key) != bad.get(key)]
    base = {**os.environ, **good}

    def show(key, before):
        return f'  {key}: {env_value(good.get(key))} -> {env_value(bad.get(key))}\n'

    def attempt(keys):
        env = dict(base)
        for key in edits:
            env[key] = bad.get(key) if key in keys else good.get(key)
        return runner.run(env={key: value for key, value in env.items() if value is not None})  # None: unset

    source = [value for key in edits for value in (good.get(key), bad.get(key)) if value is not None]
    return Changes(edits, [each], attempt, show, source, InputScope(runner.workspace.root), in_trees=False)


def env_value(value):
    """An environment value as the answer shows it: (unset), as it is, or quoted when it holds a newline or a tab."""
    if value is None:
        return '(unset)'
    return value if value.isprintable() else repr(value)


def file_changes(args, runner):
    """diff of two files or two trees (folders, git revisions): the changed lines of each file, and whole files
    added, deleted or renamed; a candidate is GOOD with the chosen edits, written in a run folder."""
    single = os.path.isfile(args.inputs[1]) and os.path.basename(args.inputs[1])  # the candidate keeps BAD's name
    skipped = {'GOOD': [], 'BAD': []}
    good = load(args.inputs[0], single, skipped['GOOD'])
    bad = load(args.inputs[1], None, skipped['BAD'])
    same_kind(*args.inputs[:2])
    for side, paths in skipped.items():
        if paths:
            print(f'{side}: {len(paths):,} not copied, as whittle copies files only (a link to a folder or to nowhere, '
                  f'a pipe, a device; in a git revision a link or submodule): {", ".join(sorted(paths)[:3])}'
                  + (', ...' if len(paths) > 3 else ''))
    most = len(good.keys() | bad.keys())  # the most files one candidate can hold: GOOD's alone undercounted a
    if not single and runner.fewer_jobs(max(1, COPIED_FILES // max(1, most))):  # small GOOD against a large BAD
        print(f'{most:,} files in GOOD and BAD: {args.jobs} run{"s" * (args.jobs > 1)} at a time, as each needs its '
              'own copy of the tree')
    slots, groups = plan(good, bad)
    good_lines = {i: good[s.old].splitlines(True) for i, s in enumerate(slots)
                  if not s.whole_file and s.old in good}
    # each edit refined once: the rounds share its pieces, so diff's memory of outcomes (keyed by which pieces a
    # candidate holds) knows a candidate again in a later round or the search again
    refined = [[refine(edit, good_lines.get(edit.slot)) for edit in group] for group in groups]
    by_file = [[line for pieces in group for line in pieces] for group in refined]
    by_hunk = [pieces for group in refined for pieces in group]
    edits = [edit for part in by_file for edit in part]
    rounds = [coarse(by_file), coarse(by_hunk)]
    rounds += nested(edits, lambda edit: (edit.added or [b''])[0])  # then blocks of the lines put in
    rounds.append(each)  # then single lines

    def show(edit, before):
        return describe(edit, slots, good, before)

    clash = clashes(good, bad, str.lower if ignores_case(runner.workspace.root) else (lambda path: path))
    for side, tree in (('GOOD', good), ('BAD', bad)):
        both = [(one, other) for one, other in clash if one in tree and other in tree]
        if both:
            raise SystemExit(f'whittle: {side} holds {both[0][0]} and {both[0][1]}, which this file system cannot '
                             'keep apart (it ignores case in names); run whittle where names keep their case '
                             '(Linux, WSL)')

    here = single and InPlace(args, runner, good[single], bad[single])

    def attempt(chosen):  # trees run inside the candidate folder; `{}` is the candidate (file or folder)
        files = materialize(slots, chosen, good, bad)
        if clash and unbuildable(files, good, clash):
            return Ran(UNBUILDABLE, 0.0)
        if here and here.where != 'copy':  # two single files, where they are (GOOD = BAD: no slot)
            return here.run(files.get(single, good[single]), len(chosen) == len(edits))
        folder = runner.workspace.stage(files, good)
        return runner.run(os.path.join(folder, single or ''), cwd=None if single else folder)

    changed = {path for old, new, _ in slots for path in (old, new) if path}
    source = [decoded(tree[path]) for tree in (good, bad) for path in sorted(changed) if tree.get(path) is not None]
    if single:
        scope = InputScope(runner.workspace.root, paths=args.inputs[:2],
                           names=[os.path.basename(args.inputs[0]), single])
    else:
        scope = InputScope(runner.workspace.root, paths=[p for p in args.inputs[:2] if os.path.isdir(p)],
                           relative_is_input=True)
    changes = Changes(edits, rounds, attempt, show, source, scope, in_trees=not single)
    if here:
        changes.first, changes.put_back = here.first, here.put_back
        changes.where = lambda: here.where
        changes.settle = lambda target: here.settle(target, attempt, edits)
    return changes


class InPlace:
    """Two single files, run where they are: BAD's runs before the search decide the target, GOOD's
    are GOOD's own, from the start folder. Then BAD copied alone runs once: when it fails as there,
    the search runs on copies side by side (`where` is 'copy'), else each candidate is written in
    BAD's place, one at a time ('place'), BAD kept in BAD.whittle-backup and put back at the end.
    Runs that write into the folders they run in go one at a time; each sees what the runs before
    it left (Watch)."""

    def __init__(self, args, runner, good, bad):
        self.runner, self.good_path, self.bad_path = runner, args.inputs[0], args.inputs[1]
        self.where = 'here'
        self.place = Original(self.bad_path)
        if os.path.lexists(self.place.backup):
            raise SystemExit(f'whittle: {self.place.backup} is there: another whittle is '
                             f'running candidates in place of {self.bad_path}, or a file of that '
                             'name is in the way; wait for it to end, or move it')

        def own(path):
            path = os.path.normcase(path)
            return path == os.path.normcase(self.place.backup) \
                or (self.place.taken and path == os.path.normcase(self.place.path))
        self.watch = Watch([os.getcwd(), os.path.dirname(os.path.abspath(self.good_path)),
                            os.path.dirname(self.place.path)], own)
        for path, data in ((self.bad_path, bad), (self.good_path, good)):  # one rewrites its input
            with contextlib.suppress(OSError):
                self.watch.kept[os.path.abspath(path)] = (data, os.stat(path).st_mtime_ns)
        self.firsts = []
        runner.watches.append(self.watch)
        runner.workspace.put_back += [lambda: [self.place.put_back()], self.watch.finish]

    def here(self, arg):
        """A run from the start folder; what it leaves there, the next run sees (see Watch)."""
        return self.runner.run(arg)

    def first(self):
        self.firsts.append(self.runner.run(self.bad_path))
        wrote = self.watch.first_run()
        if wrote:
            self.runner.fewer_jobs(1)
            print(f'the command writes into the folder it runs in ({", ".join(wrote[:3])}'
                  f'{", ..." * (len(wrote) > 3)}), so whittle runs it one at a time; each run '
                  'sees what the runs before it left, as yours do')

    def run(self, data, is_bad):
        if self.where == 'place':
            self.place.write(data)
            return self.here(self.bad_path)
        with contextlib.suppress(IndexError):
            if is_bad:
                return self.firsts.pop()
        return self.here(self.bad_path if is_bad else self.good_path)

    def settle(self, target, attempt, edits):
        self.where = 'copy'
        copied = attempt(edits).outcome
        if same_in_full(target, copied) \
                and (target.lines is None or not target.lines.new([copied.text or ''])):
            return
        name = os.path.basename(self.bad_path)
        try:
            self.place.take()
        except OSError as error:
            print(f'whittle: copied alone, {name} fails otherwise ({copied}), and whittle '
                  f'cannot write candidates in its place ({error.strerror or error}: '
                  f'{error.filename}): the search runs on copies, so its answer may fail '
                  'otherwise beside BAD')
            return
        self.where = 'place'
        self.runner.fewer_jobs(1)
        print(f'copied alone, {name} fails otherwise ({copied}), so whittle writes each candidate '
              f'in its place, one at a time; it is in {shown(self.place.backup)} until whittle '
              'puts it back')

    def put_back(self):
        line = self.place.put_back()
        if line:
            print(line, file=sys.stderr)
