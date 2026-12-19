"""diff GOOD BAD: the fewest changes between two files, trees, git revisions or environment dumps that cause BAD's
failure, checked both ways (GOOD plus these fails; BAD without these does not, unless other changes cause it too)."""
import contextlib
import os
import sys

from .masking import Source
from .output import InputScope
from .fingerprint import Outcome, same, same_in_full
from .files import ignores_case
from .places import Original, Watch, names_work_folder, shown
from .runner import Ran, decoded
from .rounds import each, nested
from .search import reduce, search_cap
from .checking import compared_by, hint, search_and_check, trust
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
        self.first = self.settle = self.put_back = self.trusted = lambda *_: None


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways."""
    changes = environment_changes(args, runner) if args.env else file_changes(args, runner)
    edits, attempt = changes.edits, changes.attempt

    def good_failed():
        raise SystemExit(f'whittle: GOOD failed as the target during the search, after passing {args.runs}/'
                         f'{args.runs} before it: the failure is flaky (`whittle check` shows how often) or depends '
                         'on something outside GOOD and BAD')

    def search(alike):
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        answer = reduce(runner, changes.rounds, edits, lambda chosen: alike(target, attempt(chosen).outcome),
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
    changes.first()
    target = trust(runner, args, 'BAD', attempt, edits)
    changes.trusted()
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
                               lambda answer: f'{len(answer)} of {len(edits)} changes')
    answer = checked.answer
    if checked.interrupted:
        changes.put_back()
        print(f'{len(answer)} of {len(edits)} changes so far ({checked.searched} runs):')
        print(show(answer), end='')
        print(f'not verified: stopped by {runner.why}')
        return 130
    rest = [edit for edit in edits if edit not in answer]
    reverted = sum(same_in_full(target, outcome) for outcome, _ in runner.repeat(attempt, rest))
    # GOOD once more when BAD - these still failed, or a stopped search did not try them all: it must still pass
    if checked.verified and (reverted or (runner.stopped and len(answer) < len(edits))):
        good_again = runner.repeat(attempt, []) if reverted else [attempt([])]
        if any(same_in_full(target, outcome) for outcome, _ in good_again):
            good_failed()
    changes.put_back()
    print(f'{len(answer)} of {len(edits)} changes cause it ({checked.searched} runs):')
    print(show(answer), end='')
    print(f'{checked.label if checked.verified else "NOT verified"}: GOOD + these fails as the target '
          f'{checked.confirmed}/{args.runs}; BAD - these fails that way {reverted}/{args.runs}\n'
          f'{verdict(checked, reverted)}')
    return 0 if checked.verified else 1


def verdict(checked, reverted):
    """What the check of a diff's answer means, under its numbers."""
    if checked.verified:
        return 'so reverting just these ends this failure' if not reverted else 'other changes cause it too'
    if checked.new:
        return f'it fails as the target, but it {checked.new}'
    if checked.other is not None:
        return f'it fails as the target by its fingerprint, but {checked.how_it_differs()}'
    return ('the failure did not come back every time: it is flaky (`whittle check` shows how often) or depends on '
            'something outside GOOD and BAD')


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
    by_file = [[line for edit in group for line in refine(edit)] for group in groups]
    by_hunk = [refine(edit) for group in groups for edit in group]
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
        if here and here.where != 'copy':  # two single files, where they are
            return here.run(files[single], len(chosen) == len(edits))
        folder = runner.workspace.stage(files, good)
        ran = runner.run(os.path.join(folder, single or ''), cwd=None if single else folder)
        if here and here.watch.writes:
            here.watch.undo()
        return ran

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
        changes.first, changes.put_back, changes.trusted = here.first, here.put_back, here.trusted
        changes.settle = lambda target: here.settle(target, attempt, edits)
    return changes


class InPlace:
    """Two single files, run where they are: BAD's runs before the search decide the target, GOOD's
    are GOOD's own, from the start folder. Then BAD copied alone runs once: when it fails as there,
    the search runs on copies side by side (`where` is 'copy'), else each candidate is written in
    BAD's place, one at a time ('place'), BAD kept in BAD.whittle-backup and put back at the end.
    Runs that write into the folders they run in go one at a time, each undone (Watch)."""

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
                            os.path.dirname(self.place.path)], own, [self.bad_path, self.good_path])
        for path, data in ((self.bad_path, bad), (self.good_path, good)):  # one rewrites its input
            with contextlib.suppress(OSError):
                self.watch.kept[os.path.abspath(path)] = (data, os.stat(path).st_mtime_ns)
        self.firsts = []
        self.wrote = []
        runner.workspace.put_back += [lambda: [self.place.put_back()], self.watch.finish]

    def here(self, arg):
        ran = self.runner.run(arg)
        if self.watch.writes:
            self.watch.undo()
        return ran

    def first(self):
        self.firsts.append(self.runner.run(self.bad_path))
        self.wrote = self.watch.first_run()
        if self.wrote:
            self.runner.fewer_jobs(1)
            self.watch.hold = True  # until the target is known (see Watch)

    def trusted(self):
        self.watch.hold = False
        if self.watch.writes:
            self.watch.undo()

    def run(self, data, is_bad):
        if self.where == 'place':
            self.place.write(data)
            return self.here(self.bad_path)
        with contextlib.suppress(IndexError):
            if is_bad:
                return self.firsts.pop()
        return self.here(self.bad_path if is_bad else self.good_path)

    def settle(self, target, attempt, edits):
        if self.wrote:
            print(f'the command writes into the folder it runs in ({", ".join(self.wrote[:3])}'
                  f'{", ..." * (len(self.wrote) > 3)}), so whittle runs it one at a time and '
                  'removes what each run wrote before the next')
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
