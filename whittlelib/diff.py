"""diff GOOD BAD: the fewest changes between two files, trees, git revisions or environment dumps that cause BAD's
failure, checked both ways (GOOD plus these fails; BAD without these does not, unless other changes cause it too)."""
import os

from .masking import Source
from .output import InputScope
from .fingerprint import Outcome, same, same_in_full
from .files import ignores_case
from .runner import Ran, decoded
from .rounds import each, nested
from .search import has_room, reduce, search_cap
from .checking import Checked, Outcomes, compared_by, hint, search_and_check, trust, with_lines
from .inputs import load, read_env, same_kind
from .edits import clashes, coarse, describe, materialize, plan, refine, unbuildable


COPIED_FILES = 100_000  # at most about this many files copied into work folders: a big tree gets fewer parallel runs
UNBUILDABLE = Outcome('cannot be built: a file and a folder of one name')


class Changes:
    """What diff searches through: `edits`, the changes from GOOD to BAD; `rounds`, how they are grouped, coarse to
    fine; `attempt(chosen)`, a run of GOOD with the chosen edits; `show(edit, before)`, an edit as the answer shows it;
    `source`, the texts a message may quote from the input; `scope`, which files are the input (InputScope);
    `in_trees`, whether the command runs inside a copy of each tree."""

    def __init__(self, edits, rounds, attempt, show, source, scope, in_trees):
        self.edits, self.rounds, self.attempt, self.show = edits, rounds, attempt, show
        self.source, self.scope, self.in_trees = source, scope, in_trees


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

    def outcome_of(chosen):
        """A candidate's outcome, remembered; GOOD itself (no change chosen) runs again each time: that is how a
        GOOD that starts to fail during the search is caught."""
        key = tuple(number.get(id(edit), -1) for edit in chosen)
        return attempt(chosen).outcome if not key or -1 in key else ran(key, chosen)

    def search(alike):
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        answer = reduce(runner, changes.rounds, edits, lambda chosen: alike(target, outcome_of(chosen)),
                        lambda chosen: None)
        if not answer:  # only GOOD itself can make the answer empty, and it passed in every run before the search
            good_failed()
        if not runner.stopped and (search_cap(runner) is None or len(runner.runs) < search_cap(runner)):
            if alike(target, attempt([]).outcome):
                good_failed()
        return answer

    def check(answer, strict):
        return [outcome for outcome, _ in runner.repeat(attempt, answer)], False

    def show(answer):
        return ''.join(changes.show(edit, before) for before, edit in zip([None] + answer, answer))

    runner.source = Source('\n'.join(changes.source))  # what a message may quote from the input
    runner.inputs = changes.scope
    target = trust(runner, args, 'BAD', attempt, edits)
    clean = [outcome for outcome, _ in runner.repeat(attempt, [])]
    print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))}'
          f'{compared_by(target)})')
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
                               lambda answer: f'{len(answer)} of {len(edits)} changes')
    answer = checked.answer
    if checked.interrupted:
        print(f'{len(answer)} of {len(edits)} changes so far ({checked.searched} runs):')
        print(show(answer), end='')
        print(f'not verified: stopped by {runner.why}')
        return 130
    if checked.budget_exhausted:
        print(f'{len(answer)} of {len(edits)} changes ({checked.searched} runs):')
        print(f'NOT verified: {verdict(checked, 0)}')
        return 1
    rest = [edit for edit in edits if edit not in answer]
    reverted_runs = [outcome for outcome, _ in runner.repeat(attempt, rest)]
    reverted = sum(same_in_full(target, outcome) for outcome in reverted_runs)
    # when BAD - these fails another way (e.g. broken syntax from a split edit), prefer an answer
    # whose revert passes if one exists within the run budget — without pulling in an independent
    # second bug (extra edits that alone reproduce the other failure)
    if (checked.verified and not reverted and any(o != 'pass' for o in reverted_runs)
            and all(o == 'pass' for o in clean) and not runner.stopped
            and 0 < len(answer) < len(edits) and len(edits) <= 64):
        cap = search_cap(runner)
        room = (cap - len(runner.runs)) if cap is not None else 200
        if room >= 2 * args.runs + 10:
            bad_rev = next(o for o in reverted_runs if o != 'pass')
            alike_fin = with_lines(same_in_full, target.lines)
            runner.limit = len(runner.runs) + min(max(2 * checked.searched, 60), room)
            was_stopped = runner.stopped
            alt = reduce(
                runner, changes.rounds, edits,
                lambda chosen: alike_fin(target, attempt(chosen).outcome)
                and attempt([e for e in edits if e not in chosen]).outcome == 'pass',
                lambda chosen: None,
            )
            hit_max = cap is not None and len(runner.runs) >= cap
            runner.limit = None
            if not hit_max and not runner.interrupted:
                runner.stopped = was_stopped
            if not runner.interrupted and alt and len(alt) < len(edits) and alt != answer:
                accept = True
                if set(answer) < set(alt) and has_room(runner, 1):
                    extra = [e for e in alt if e not in answer]
                    if same(bad_rev, attempt(extra).outcome):
                        accept = False  # extra is an independent second bug, not a revert fix
                if accept and has_room(runner, 2 * args.runs):
                    alt_ended = [o for o, _ in runner.repeat(attempt, alt)]
                    alt_chk = Checked(alt, len(runner.runs), alt_ended, target, runner)
                    if alt_chk.verified:
                        alt_rest = [e for e in edits if e not in alt]
                        alt_rev_runs = [o for o, _ in runner.repeat(attempt, alt_rest)]
                        if all(o == 'pass' for o in alt_rev_runs):
                            answer, checked = alt, alt_chk
                            rest, reverted_runs, reverted = alt_rest, alt_rev_runs, 0
    # GOOD once more when BAD - these still failed, or a stopped search did not try them all: it must still pass
    if checked.verified and (reverted or (runner.stopped and len(answer) < len(edits))):
        good_again = runner.repeat(attempt, []) if reverted else [attempt([])]
        if any(same_in_full(target, outcome) for outcome, _ in good_again):
            good_failed()
    print(f'{len(answer)} of {len(edits)} changes cause it ({checked.searched} runs):')
    print(show(answer), end='')
    print(f'{checked.label if checked.verified else "NOT verified"}: GOOD + these fails as the target '
          f'{checked.confirmed}/{args.runs}; BAD - these fails that way {reverted}/{args.runs}\n'
          f'{verdict(checked, reverted, reverted_runs)}')
    return 0 if checked.verified else 1


def verdict(checked, reverted, reverted_runs=()):
    """What the check of a diff's answer means, under its numbers."""
    if checked.budget_exhausted:
        prev_what, prev_reason = checked.budget_exhausted
        return (f'runs ran out during the stricter search before it could reduce the changes\n'
                f'the earlier search found {prev_what}, which was set aside because it '
                f'{prev_reason}\nraise --max-runs to finish the stricter search')
    if checked.verified:
        if reverted:
            return 'other changes cause it too'
        other = sorted({str(o) for o in reverted_runs if o != 'pass'})
        if other:
            return ('so reverting just these ends this failure, though BAD - these fails '
                    f'another way: {" | ".join(other)}')
        return 'so reverting just these ends this failure'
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

    def attempt(chosen):  # trees run inside the candidate folder; `{}` is the candidate (file or folder)
        files = materialize(slots, chosen, good, bad)
        if clash and unbuildable(files, good, clash):
            return Ran(UNBUILDABLE, 0.0)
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
    return Changes(edits, rounds, attempt, show, source, scope, in_trees=not single)
