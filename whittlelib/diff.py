"""diff GOOD BAD: the fewest changes between two files, trees, git revisions or environment dumps that cause BAD's
failure, checked both ways (GOOD plus these fails; BAD without these does not, unless other changes cause it too)."""
import os

from .masking import Source
from .output import InputScope
from .fingerprint import differs, fails_otherwise, same, same_in_full, two_errors
from .runner import decoded
from .files import ignores_case
from .workspace import stage
from .search import reduce, search_cap
from .rounds import each, nested
from .checking import hint, search_again, trust
from .inputs import load, read_env, same_kind
from .edits import clashes, coarse, describe, materialize, plan, refine, unbuildable


COPIED_FILES = 100_000  # at most about this many files copied into work folders: a big tree gets fewer parallel runs


def shown(value):
    """An environment value as the answer shows it: (unset), as it is, or quoted when it holds a newline or a tab."""
    if value is None:
        return '(unset)'
    return value if value.isprintable() else repr(value)


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways."""
    single = None
    if args.env:
        good = read_env(args.inputs[0])
        bad = read_env(args.inputs[1])
        edits = [key for key in sorted(set(good) | set(bad)) if good.get(key) != bad.get(key)]
        rounds = [each]
        base = {**os.environ, **good}

        def show(key, before):
            return f'  {key}: {shown(good.get(key))} -> {shown(bad.get(key))}\n'

        def attempt(keys):  # GOOD's environment with BAD's value of each chosen variable
            env = dict(base)
            for key in edits:
                env[key] = bad.get(key) if key in keys else good.get(key)
            return runner.run(env={key: value for key, value in env.items() if value is not None})  # None: unset

        source = [value for key in edits for value in (good.get(key), bad.get(key)) if value is not None]
    else:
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
        by_file = [[line for e in group for line in refine(e)] for group in groups]
        by_hunk = [refine(e) for group in groups for e in group]
        edits = [e for part in by_file for e in part]
        rounds = [coarse(by_file), coarse(by_hunk)]
        rounds += nested(edits, lambda e: (e[4] or [b''])[0])  # then blocks of the lines put in
        rounds.append(each)  # then single lines

        def show(edit, before):
            return describe(edit, slots, good, before)

        clash = clashes(good, bad, str.lower if ignores_case(runner.temp) else (lambda path: path))
        for side, tree in (('GOOD', good), ('BAD', bad)):
            both = [(one, other) for one, other in clash if one in tree and other in tree]
            if both:
                raise SystemExit(f'whittle: {side} holds {both[0][0]} and {both[0][1]}, which this file system cannot '
                                 'keep apart (it ignores case in names); run whittle where names keep their case '
                                 '(Linux, WSL)')

        def attempt(chosen):  # trees run inside the candidate folder; `{}` is the candidate (file or folder)
            files = materialize(slots, chosen, good, bad)
            if clash and unbuildable(files, good, clash):
                return 'cannot be built: a file and a folder of one name', 0.0
            folder = stage(runner, files, good)
            return runner.run(os.path.join(folder, single or ''), cwd=None if single else folder)

        changed = {path for old, new, _ in slots for path in (old, new) if path}
        source = [decoded(tree[path]) for tree in (good, bad) for path in sorted(changed) if tree.get(path) is not None]

    def good_failed():
        raise SystemExit(f'whittle: GOOD failed as the target during the search, after passing {args.runs}/'
                         f'{args.runs} before it: the failure is flaky (`whittle check` shows how often) or depends '
                         'on something outside GOOD and BAD')

    def search():
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        found = reduce(runner, rounds, edits, lambda chosen: alike(target, attempt(chosen)[0]), lambda chosen: None)
        if not found:  # only GOOD itself can make the answer empty, and it passed in every run before the search
            good_failed()
        if not runner.stopped and (search_cap(runner) is None or len(runner.runs) < search_cap(runner)):
            if alike(target, attempt([])[0]):
                good_failed()
        return found

    runner.source = Source('\n'.join(source))  # what a message may quote from the input: the changed files, or values
    if args.env:
        runner.inputs = InputScope(runner.temp)
    elif single:
        runner.inputs = InputScope(runner.temp, paths=args.inputs[:2],
                                   names=[os.path.basename(args.inputs[0]), single])
    else:
        runner.inputs = InputScope(runner.temp, paths=[p for p in args.inputs[:2] if os.path.isdir(p)],
                                   relative_is_input=True)
    target = trust(runner, args, 'BAD', attempt, edits)
    clean = [fp for fp, _ in runner.repeat(attempt, [])]
    basis = getattr(target, 'basis', None)
    target_note = f'; compared by {basis}' if basis else ''
    print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))}{target_note})')
    if any(same_in_full(target, fp) for fp in clean):
        in_trees = not args.env and not single
        raise SystemExit('whittle: GOOD fails the same way too, so the difference is not what causes it'
                         + ('\nthe command runs inside a copy of each folder: name a file outside it by its full path'
                            if in_trees and target != 'timeout' else '') + hint(runner, target))
    alike = same if getattr(target, 'full', None) is not None else same_in_full  # as in shrink
    if alike is same and any(same(target, fp) for fp in clean):  # only the whole error tells GOOD's failure from BAD's
        print('GOOD fails as the target by its fingerprint, but with another whole error: whittle compares whole '
              'errors')
        alike = same_in_full
    while True:
        found = search()
        searched = len(runner.runs)  # the runs that found it; the check's runs are the N/N below
        if runner.interrupted:
            print(f'{len(found)} of {len(edits)} changes so far ({searched} runs):')
            print(''.join(show(e, before) for before, e in zip([None] + found, found)), end='')
            print(f'not verified: stopped by {runner.why}')
            return 130
        ended = [fp for fp, _ in runner.repeat(attempt, found)]
        if alike is same_in_full or search_again(runner, attempt, edits, target, ended,
                                                 f'{len(found)} of {len(edits)} changes') is None:
            break
        alike = same_in_full  # once: a second answer that fails otherwise is NOT verified
    other = fails_otherwise(target, ended)
    yes = sum(same_in_full(target, fp) for fp in ended)
    back = sum(same_in_full(target, fp) for fp, _ in runner.repeat(attempt, [e for e in edits if e not in found]))
    if yes == args.runs and (back or runner.stopped and len(found) < len(edits)):
        if any(same_in_full(target, fp) for fp, _ in (runner.repeat(attempt, []) if back else [attempt([])])):
            good_failed()
    print(f'{len(found)} of {len(edits)} changes cause it ({searched} runs):')
    print(''.join(show(e, before) for before, e in zip([None] + found, found)), end='')
    ok = yes == args.runs
    vtag = f'verified (by {basis})' if basis else 'verified'
    print(f'{vtag if ok else "NOT verified"}: GOOD + these fails as the target {yes}/{args.runs}; '
          f'BAD - these fails that way {back}/{args.runs}'
          + (('\nso reverting just these ends this failure' if not back else '\nother changes cause it too') if ok else
             f'\nit fails as the target by its fingerprint, but {differs(target)}:\n{two_errors(target, other)}'
             if other is not None else
             '\nthe failure did not come back every time: it is flaky (`whittle check` shows how often) or depends on '
             'something outside GOOD and BAD'))
    return 0 if ok else 1
