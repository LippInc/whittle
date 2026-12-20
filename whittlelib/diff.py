"""diff GOOD BAD: the fewest changes between two files, trees, git revisions or environment dumps that cause BAD's
failure, checked both ways (GOOD plus these fails; BAD without these does not, unless other changes cause it too)."""
import contextlib
import os
import sys

from .text import plural
from .refusals import FileProblem, Refused
from .masking import Source
from .scope import InputScope
from .fingerprint import Outcome, same, same_in_full
from .files import ignores_case
from .places import Original, Watch, in_the_way, names_work_folder, shown, told, tool_caches
from .runner import Ran, decoded, printable
from .rounds import each, nested
from .search import has_room, hit_internal_cap, reduce, search_cap
from .checking import (Checked, Outcomes, compared_by, hint, refuse_in_place, search_and_check, trust,
                       uses_stdin, with_lines)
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
        self.first = self.put_back = lambda *_: None
        self.settle = lambda *_: ''
        self.where = lambda: 'copy'  # where candidates run (InPlace.where for two single files)


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways: GOOD with them
    fails as BAD does, and BAD without them does not (or another way only, which a second search tries to avoid)."""
    job = Diff(args, runner)
    job.trust_bad()
    clean, strict = job.run_good()
    checked = search_and_check(runner, job.target, strict, job.search, job.check, job.attempt, job.edits, job.size)
    if checked.interrupted:
        return job.report_stopped(checked)
    if checked.budget_exhausted:
        return job.report_out_of_runs(checked)
    checked, revert = job.prefer_clean_revert(checked, job.revert(checked.answer), clean)
    job.good_still_passes(checked, revert)
    return job.report(checked, revert)


class Revert:
    """BAD without the answer's changes, run --runs times: `runs`, their outcomes; `failed`, how many failed as the
    target in full; `note`, what the search for an answer whose revert passes said when it found none ('')."""

    def __init__(self, runs, failed):
        self.runs, self.failed, self.note = runs, failed, ''


class Diff:
    """One diff, step by step (see diff()): the changes from GOOD to BAD, how a candidate runs and is remembered, and
    the target, once BAD's first runs have set it (trust_bad)."""

    def __init__(self, args, runner):
        self.args, self.runner = args, runner
        self.changes = environment_changes(args, runner) if args.env else file_changes(args, runner)
        self.edits, self.attempt = self.changes.edits, self.changes.attempt
        self.ran = Outcomes(self.attempt)  # each candidate's outcome, for every search: none runs twice
        self.number = {id(edit): n for n, edit in enumerate(self.edits)}  # an edit's place in `edits`: its key
        self.target = None  # how BAD fails (trust_bad)

    def good_failed(self):
        raise Refused(f'whittle: GOOD failed as the target during the search, after passing {self.args.runs}/'
                      f'{self.args.runs} before it: the failure is flaky (`whittle check` shows how often) or depends '
                      'on something outside GOOD and BAD')

    def remembered(self, chosen):
        """The key a candidate's outcome is remembered by, or None: GOOD itself (no change chosen) runs again each
        time, which is how a GOOD that starts to fail during the search is caught."""
        key = tuple(self.number.get(id(edit), -1) for edit in chosen)
        return None if not key or -1 in key else key

    def outcome_of(self, chosen):
        """A candidate's outcome, remembered (see remembered)."""
        key = self.remembered(chosen)
        # keyed by where candidates run too: one from a copy never stands in for one in BAD's place
        if key is None:
            return self.attempt(chosen).outcome
        return self.ran((self.changes.where(), key), chosen)

    def size(self, answer):
        """An answer's size, as the lines between the searches say it."""
        return f'{len(answer)} of {plural(len(self.edits), "change")}'

    def show(self, answer):
        """The answer as a diff, each change shown after the one before it."""
        return ''.join(self.changes.show(edit, before) for before, edit in zip([None] + answer, answer))

    def trust_bad(self):
        """BAD's first runs, where the search runs them, set the target; a copy of the input in its error is read to
        the letter, as diff never shrinks the input."""
        runner, args, changes = self.runner, self.args, self.changes
        runner.source = Source('\n'.join(changes.source))  # what a message may quote from the input
        runner.inputs = changes.scope
        if uses_stdin(runner):
            print("no `{}` in the command, so whittle sends the input on stdin")
        changes.first()
        target = self.target = trust(runner, args, 'BAD', self.attempt, self.edits)
        # a candidate's line is GOOD's or BAD's whole: a copy of it is the target's or another
        target.exact_echoes = True
        if target.lines is not None:
            target.lines.exact = True
        work = names_work_folder(target.text, runner.workspace.root, [*args.inputs[:2], os.getcwd()])
        if work:
            raise Refused(f'whittle: the failure names a whittle work folder ({work}), so '
                          'whittle caused it, not BAD (another whittle running at the same time, '
                          'whose folder the command walked into); run whittle again once it has '
                          'ended')

    def run_good(self):
        """GOOD, run --runs times where the search will run candidates, must not fail as the target. Returns its
        outcomes, and whether the search compares whole errors from the start (`strict`)."""
        runner, args, changes, target = self.runner, self.args, self.changes, self.target
        where = changes.settle(target)  # first: GOOD's runs below are where the search runs them
        clean = [outcome for outcome, _ in runner.repeat(self.attempt, [])]
        print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))}'
              f'{compared_by(target)})')
        if where:
            print(where)
        if target.lines is not None:  # what GOOD prints is no new failure either
            target.lines.add([outcome.text for outcome in clean if outcome.text is not None],
                             original=False)
        if any(same_in_full(target, outcome) for outcome in clean):
            raise Refused('whittle: GOOD fails the same way too, so the difference is not what causes it'
                          + ('\nthe command runs inside a copy of each folder: name a file outside it by its full path'
                             if changes.in_trees and target != 'timeout' else '') + hint(runner, target))
        strict = target.full is None  # as in shrink
        if not strict and any(same(target, outcome) for outcome in clean):  # only whole errors tell GOOD's from BAD's
            print('GOOD fails as the target by its fingerprint, but with another whole error: whittle compares whole '
                  'errors')
            strict = True
        return clean, strict

    def search(self, alike):
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        runner, target = self.runner, self.target

        def fails(chosen):
            outcome = self.outcome_of(chosen)
            return runner.count_slip(outcome, alike(target, outcome), self.remembered(chosen))

        runner.start_search()
        answer = reduce(runner, self.changes.rounds, self.edits, fails, lambda chosen: None)
        if not answer:  # only GOOD itself can make the answer empty, and it passed in every run before the search
            self.good_failed()
        cap = search_cap(runner)
        if not runner.stopped and (cap is None or runner.run_count < cap) and alike(target, self.attempt([]).outcome):
            self.good_failed()
        return answer

    def check(self, answer, strict):
        """The answer's check runs, and done: diff searches again only when they fail otherwise (search_and_check)."""
        return [outcome for outcome, _ in self.runner.repeat(self.attempt, answer)], False

    def revert(self, answer):
        """BAD without the answer's changes, --runs times."""
        rest = [edit for edit in self.edits if edit not in answer]
        runs = [outcome for outcome, _ in self.runner.repeat(self.attempt, rest)]
        return Revert(runs, sum(same_in_full(self.target, outcome) for outcome in runs))

    def prefer_clean_revert(self, checked, revert, clean):
        """When BAD without the answer fails another way (broken syntax from a split edit), an answer whose revert
        passes, if one is found within the run budget, and without pulling in an independent second bug (extra
        changes that alone reproduce the other failure). Returns the Checked and the Revert to report."""
        runner, args, edits, answer = self.runner, self.args, self.edits, checked.answer
        if not (checked.verified and not revert.failed and any(o != 'pass' for o in revert.runs)
                and all(o == 'pass' for o in clean) and not runner.stopped
                and 0 < len(answer) < len(edits) and len(edits) <= 64):
            return checked, revert
        cap = search_cap(runner)
        room = (cap - runner.run_count) if cap is not None else 200
        if room < 2 * args.runs + 10:
            return checked, revert
        other_failure = next(o for o in revert.runs if o != 'pass')
        before = runner.run_count
        alt, stopped, internal = self.search_clean_revert(checked.searched, cap)
        no_room = False
        if not runner.interrupted and alt and len(alt) < len(edits) and alt != answer \
                and not self.second_bug(answer, alt, other_failure):
            if not has_room(runner, 2 * args.runs):
                no_room = True
            else:
                cleaner = self.check_clean_revert(alt)
                if cleaner is not None:
                    return cleaner
        if not runner.interrupted and (stopped or no_room):
            revert.note = self.revert_not_found(runner.run_count - before, internal, no_room)
        return checked, revert

    def search_clean_revert(self, searched, cap):
        """A search under a cap of its own (twice the first search's runs, 60 to 200) for changes that fail as the
        target in full, printing no new line, while BAD without them passes. Returns (what it found, whether a cap
        stopped it, whether whittle's own cap rather than --max-runs did). The first search's stop is as it was."""
        runner, target, edits = self.runner, self.target, self.edits
        alike_fin = with_lines(same_in_full, target.lines)
        runner.limit_search(min(max(2 * searched, 60), 200))
        was_stopped = runner.stopped
        alt = reduce(
            runner, self.changes.rounds, edits,
            lambda chosen: alike_fin(target, self.outcome_of(chosen))
            and self.outcome_of([e for e in edits if e not in chosen]) == 'pass',
            lambda chosen: None,
            quiet=True,
        )
        hit_max = cap is not None and runner.run_count >= cap
        revert_stopped = runner.stopped and not runner.interrupted
        revert_internal = hit_internal_cap(runner)
        runner.limit_search(None)
        if not hit_max and not runner.interrupted:
            runner.stopped = was_stopped
        return alt, revert_stopped, revert_internal

    def second_bug(self, answer, alt, other_failure):
        """Are the changes `alt` adds to `answer` an independent second bug, not a revert fix: do they alone fail as
        BAD without the answer did? Not asked when --max-runs leaves no run for it."""
        if not set(answer) < set(alt) or not has_room(self.runner, 1):
            return False
        extra = [e for e in alt if e not in answer]
        return same(other_failure, self.attempt(extra).outcome)

    def check_clean_revert(self, alt):
        """The cleaner answer's check, and its revert's: (its Checked, its Revert) when it is verified and BAD without
        it passes in every run, else None."""
        runner = self.runner
        alt_ended = [o for o, _ in runner.repeat(self.attempt, alt)]
        alt_chk = Checked(alt, runner.run_count, alt_ended, self.target, runner)
        if not alt_chk.verified:
            return None
        alt_rest = [e for e in self.edits if e not in alt]
        alt_rev_runs = [o for o, _ in runner.repeat(self.attempt, alt_rest)]
        if not all(o == 'pass' for o in alt_rev_runs):
            return None
        return alt_chk, Revert(alt_rev_runs, 0)

    def revert_not_found(self, spent, internal, no_room):
        """The line under the verdict when the search for a cleaner revert stopped without one."""
        if (not internal or no_room) and self.args.max_runs:
            return (f'\nwhittle looked for changes whose revert passes and stopped '
                    f'at --max-runs {self.args.max_runs} after {plural(spent, "run")} '
                    'without finding them')
        return (f'\nwhittle looked for changes whose revert passes and stopped '
                f'after {plural(spent, "run")} without finding them')

    def good_still_passes(self, checked, revert):
        """GOOD once more when BAD without the answer still failed, or a stopped search did not try every change: it
        must still pass, else the failure is flaky (good_failed)."""
        runner, target, answer = self.runner, self.target, checked.answer
        if checked.verified and (revert.failed or (runner.stopped and len(answer) < len(self.edits))):
            good_again = runner.repeat(self.attempt, []) if revert.failed else [self.attempt([])]
            if any(same_in_full(target, outcome) for outcome, _ in good_again):
                self.good_failed()

    def report_stopped(self, checked):
        """Ctrl-C: the answer so far, not verified, exit 130."""
        self.changes.put_back()
        print(f'{self.size(checked.answer)} so far ({plural(checked.searched, "run")}):')
        print(printable(self.show(checked.answer)), end='')
        print(f'not verified: stopped by {self.runner.why}')
        return 130

    def report_out_of_runs(self, checked):
        """The second search ran out of runs before it found anything: what the first found and why it was set
        aside, exit 1."""
        print(f'{self.size(checked.answer)} ({plural(checked.searched, "run")}):')
        print(f'NOT verified: {verdict(checked, 0, runner=self.runner)}')
        return 1

    def report(self, checked, revert):
        """The answer, its check both ways and what that means; exit 0 when verified and GOOD and BAD hold their
        own bytes again."""
        runner, args, answer = self.runner, self.args, checked.answer
        left = self.changes.put_back()  # True: BAD changed while whittle ran, and is left as it is
        print(f'{len(answer)} of {len(self.edits)} changes cause it ({plural(checked.searched, "run")}):')
        print(printable(self.show(answer)), end='')
        print(f'{checked.label if checked.verified else "NOT verified"}: GOOD + these fails as the target '
              f'{checked.confirmed}/{args.runs}; BAD - these fails that way {revert.failed}/{args.runs}\n'
              f'{verdict(checked, revert.failed, revert.runs, runner=runner, revert_note=revert.note)}')
        if runner.slipped:
            print(runner.slip_line())
        return 0 if checked.verified and not left else 1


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
            raise FileProblem(f'whittle: {side} holds {both[0][0]} and {both[0][1]}, which this file system cannot '
                             'keep apart (it ignores case in names); run whittle where names keep their case '
                             '(Linux, WSL)')

    here = single and InPlace(args, runner)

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
    it left (Watch). A command that changes the file it reads (deletes or rewrites it) gets GOOD's
    and BAD's original bytes on every run, and both hold them again at the end (Original)."""

    def __init__(self, args, runner):
        self.runner, self.good_path, self.bad_path = runner, args.inputs[0], args.inputs[1]
        self.where = 'here'
        self.place = Original(self.bad_path)
        self.good = Original(self.good_path)
        for original in (self.place, self.good):
            if os.path.lexists(original.backup):
                raise FileProblem(in_the_way(original.path, original.backup))
            with open(original.path, 'rb') as f:
                original.whole = f.read()
            info = os.stat(original.path)
            original.start_mode, original.times = info.st_mode, (info.st_atime_ns, info.st_mtime_ns)

        def own(path):
            path = os.path.normcase(path)
            for original in (self.place, self.good):
                mine = [original.backup, *original.kept, *original.saved]
                if original.first is not None:
                    mine.append(original.first[0])
                if original.taken or original.changed or original.handled:
                    mine.append(original.path)
                if path in {os.path.normcase(p) for p in mine}:
                    return True
            return False
        self.watch = Watch([os.getcwd(), os.path.dirname(os.path.abspath(self.good_path)),
                            os.path.dirname(self.place.path)], own)
        self.firsts = []
        self.good_ran = False
        runner.workspace.put_back += [lambda: [self.place.put_back(), self.good.put_back()],
                                      self.watch.finish]

    def here(self, arg):
        """A run from the start folder; what it leaves there, the next run sees (see Watch)."""
        return self.runner.run(arg)

    def first(self):
        self.firsts.append(self.runner.run(self.bad_path))
        wrote = self.watch.first_run(tool_caches(self.runner.cmd))
        if wrote:
            self.runner.fewer_jobs(1)
            print(f'the command writes into the folder it runs in ({", ".join(wrote[:3])}'
                  f'{", ..." * (len(wrote) > 3)}), so whittle runs it one at a time; each run '
                  'sees what the runs before it left, as yours do')
        self.guard(self.place)

    def guard(self, original):
        """After the first run of GOOD or BAD where it is: a command that changed that file gets
        its original bytes on each later run (Original.first_ran)."""
        try:
            if original.first_ran(original.whole, original.start_mode):
                self.runner.fewer_jobs(1)
                print(f'{os.path.basename(original.path)} changed while the command first ran (by '
                      'the command itself, or by you or another program), so whittle gives each '
                      f'run of it its original bytes (kept in {shown(original.backup)} until '
                      'whittle puts them back at the end)')
        except OSError as error:
            raise FileProblem(f'whittle: the command changed {original.path} when it ran, and '
                              'whittle cannot keep its original bytes beside it to give each run '
                              f'the same input ({error.strerror or error}: {error.filename})')

    def run(self, data, is_bad):
        if self.where == 'place':  # GOOD too, where the search runs it
            self.place.write(data)
            return self.here(self.bad_path)
        with contextlib.suppress(IndexError):
            if is_bad:
                return self.firsts.pop()
        if not is_bad and not self.good_ran:
            self.good_ran = True
            try:
                return self.here(self.good_path)
            finally:
                self.guard(self.good)
        original = self.place if is_bad else self.good
        original.before_run()
        try:
            return self.here(self.bad_path if is_bad else self.good_path)
        finally:
            original.after_run()

    def settle(self, target, attempt, edits):
        """Where the search runs ('copy' or 'place'): what to say of it, or ''."""
        self.where = 'copy'
        copied = attempt(edits).outcome
        if same_in_full(target, copied) \
                and (target.lines is None or not target.lines.new([copied.text or ''])):
            return ''
        name = os.path.basename(self.bad_path)
        copied = told(target, copied)
        if not self.runner.args.in_place:
            refuse_in_place(f'copied alone, {name} fails otherwise ({copied})', self.place)
        try:
            self.place.take()
        except OSError as error:
            return (f'whittle: copied alone, {name} fails otherwise ({copied}), and whittle '
                    f'cannot write candidates in its place ({error.strerror or error}: '
                    f'{error.filename}): the search runs on copies, so its answer may fail '
                    'otherwise beside BAD')
        self.where = 'place'
        self.runner.fewer_jobs(1)
        return (f'copied alone, {name} fails otherwise ({copied}), so whittle writes each '
                f'candidate in its place, one at a time; it is in {shown(self.place.backup)} '
                'until whittle puts it back')

    def put_back(self):
        """GOOD's and BAD's originals back: True when one changed while whittle ran and is left as
        it is."""
        for line in (self.place.put_back(), self.good.put_back()):
            if line:
                print(line, file=sys.stderr)
        return self.place.changed or self.good.changed
