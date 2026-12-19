"""shrink FILE: the smallest part of one input file that still fails the same way."""
import contextlib
import os
import pathlib
import re
import sys

from .masking import Source
from .output import InputScope
from .fingerprint import same, same_in_full
from .files import regular, write_file
from .runner import decoded
from .rounds import bracket_rounds, each, nested
from .search import has_room, reduce
from .checking import compared_by, hint, search_and_check, trust


DANGLING = re.compile(rb'(?<=[(\[{])(\s*)(?:,\s*)+|,(?=\s*[,)\]}])')  # commas after an opener, or before a closer/comma
RUNS = re.compile(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]')  # runs of letters, of digits, of blanks; any other byte
TOKENS = re.compile(rb'[A-Za-z]{1,64}|[0-9]{1,64}|\s+|[^A-Za-z0-9\s]')  # the same, letters and digits 64 at most


def shrink(args, runner):
    """Shrink one input file. Rounds go from coarse to fine (blocks by indentation level, shallow to deep, then lines,
    then tokens), each working on what the last one kept; the candidate keeps the file's name, extension included.

    Removing the last item of a list leaves a comma before the closing bracket, which JSON and most formats reject,
    so `glue` drops such dangling commas from every candidate, unless the original file has some of its own (Python
    tuples, CSV), which are left exactly as written. On the JSON fixture: 24 bytes in 356 runs instead of 38 in 941.
    There is no byte round: on the JSON fixture it removed nothing and cost 13 % of the runs (measured 2026-12-18).
    """
    path = args.inputs[0]
    if os.path.isdir(path):
        raise SystemExit(f'whittle: {path} is a folder; shrink takes one file (diff GOOD BAD compares two folders)')
    regular(path)
    original = pathlib.Path(path).read_bytes()
    name = os.path.basename(path)
    keep_commas = bool(DANGLING.search(original))
    saved = AnswerFile(path)

    def glue(units):
        """A candidate's bytes from its units, without the dangling commas a removal left behind."""
        data = b''.join(units)
        return data if keep_commas else DANGLING.sub(rb'\1', data)

    def attempt(data):
        folder = runner.workspace.stage({name: data})
        return runner.run(os.path.join(folder, name))

    def search(alike):
        """Shrink the original as far as runs that end `alike` the target allow: the rounds, then the comma pass."""
        def shrink_by(rounds, units, build):  # `build`: a candidate's bytes from the units kept
            return reduce(runner, rounds, units, lambda kept: alike(target, attempt(build(kept)).outcome),
                          lambda kept: saved.checkpoint(build(kept)))

        lines = original.splitlines(True)
        kept = shrink_by(nested(lines) + [each], lines, glue)
        if not runner.stopped:
            bracket_groups = bracket_rounds(glue(kept))
            if bracket_groups:
                kept = shrink_by(bracket_groups, [glue(kept)], glue)
        if not runner.stopped:
            kept = shrink_by([lambda kept: tokens(glue(kept)), lambda kept: letters(glue(kept))], kept, glue)
        data = glue(kept)
        if not keep_commas and not runner.stopped:  # a removal the tidy changed may fail as it is: `KEEP,}`
            units = RUNS.findall(data)
            kept = shrink_by([removals_the_tidy_changed], units, b''.join)
            if len(kept) < len(units) and not runner.stopped:  # one went as it is: now 1-minimal without the tidy too
                kept = shrink_by([each], kept, b''.join)
            data = b''.join(kept)
        return data

    def check(data, strict):
        """Save the answer and run it as saved, --runs times: (the outcomes, whether to stop here).
        An answer that fails as the target only under the original's name (javac, rustc) is saved
        under it instead; one that fails by its signature but not on every run of the saved file is
        run once more as a candidate (when the search did not compare whole errors: not
        `strict`)."""
        if not saved.save(data):
            return [outcome for outcome, _ in runner.repeat(attempt, data)], True
        ended = saved.run(runner, data)
        # each run past the check's own must fit under --max-runs too
        if sum(same_in_full(target, outcome) for outcome in ended) == args.runs \
                or not has_room(runner, 1):
            return ended, True
        probe = attempt(data).outcome
        if not saved.kept_name and same_in_full(target, probe):  # only the `.whittled.` file name broke the tool
            if not has_room(runner, args.runs) or not saved.move_to_original_name(data):
                return ended, True
            runner.inputs.add_path(saved.path)
            return saved.run(runner, data), True
        if not strict and same(target, probe) \
                and not all(same(target, outcome) for outcome in ended) \
                and has_room(runner, args.runs - 1):
            more = runner.map(lambda _: attempt(data), range(args.runs - 1))
            ended = [probe] + [outcome for outcome, _ in more]
        return ended, False

    runner.source = Source(decoded(original))
    runner.inputs = InputScope(runner.workspace.root, paths=[path, saved.path], names=[name, saved.path.name])
    target = trust(runner, args, path, attempt, original)
    print(f'target: {target}  (the same in {args.runs}/{args.runs} runs{compared_by(target)})')
    saved.look_before_writing()
    checked = search_and_check(runner, target, target.full is None, search, check, attempt, original,
                               lambda data: f'{len(data):,} bytes')  # strict from the start: --match, a timeout
    data = checked.answer
    if checked.interrupted:
        saved.save(data)
    print(f'{len(original):,} bytes -> {len(data):,} bytes ({100 * len(data) / max(1, len(original)):.3g} %) in '
          f'{checked.searched} runs{saved.where()}\n{verdict(checked, runner)}')
    if not data and checked.verified:  # say so: an answer of nothing reads like a bug in whittle otherwise
        print('an empty input fails the same way, so this failure does not depend on the input' + hint(runner, target))
    if len(data) <= 400 or saved.error:  # never lose the answer when saving failed
        print('---\n' + data.decode('utf-8', 'replace').replace('\r\n', '\n'))  # print writes \n as \r\n on Windows
    if saved.error:
        print(f'whittle: could not write {saved.path}: {saved.error.strerror or saved.error}', file=sys.stderr)
    if checked.interrupted:
        return 130
    return 0 if checked.verified and not saved.error else 1


def verdict(checked, runner):
    """The line that says whether the answer is verified, and if not, why not."""
    runs = runner.args.runs
    if checked.interrupted:
        return f'not verified: stopped by {runner.why}'
    if checked.verified:
        return f'{checked.label}: fails as the target in {checked.confirmed}/{runs} runs'
    if checked.new:
        return (f'NOT verified: the answer fails as the target in {runs}/{runs} runs, but it '
                f'{checked.new}')
    if checked.other is not None:
        return (f'NOT verified: the answer fails as the target by its fingerprint in {runs}/{runs} runs, but '
                f'{checked.how_it_differs()}')
    return (f'NOT verified: the answer fails as the target in {checked.confirmed}/{runs} runs, so the failure is flaky '
            '(`whittle check` shows how often) or depends on something outside the input')


def tokens(data):
    """A round in which every run of letters, of digits or of spaces, and every other byte, is a unit (so
    `line_137421_BOOM_xx` can shrink to `BOOM`; as one word it could only go whole). A run of letters or digits longer
    than 64 is cut into pieces of 64 (a run of blanks is not: on 100 KB of them that made no difference)."""
    return each(TOKENS.findall(data))


def letters(data):
    """The last round: a run of more than 16 letters, digits or blanks left (`aaa...BOOM...bbb`, a word the token
    round could only keep whole; a tab inside 100 KB of spaces) is split into its bytes, so a culprit inside it
    shrinks to itself. Other tokens stay units. With no such run left the round has nothing to remove and runs
    nothing."""
    units = RUNS.findall(data)
    long = [len(unit) > 16 and (unit.isalnum() or unit.isspace()) for unit in units]
    if not any(long):
        return [(units, False)]
    return [([piece], True) for unit, split in zip(units, long)
            for piece in ([unit[i:i + 1] for i in range(len(unit))] if split else [unit])]


def removals_the_tidy_changed(kept):
    """After the search: only the tokens whose removal leaves a dangling comma (which the tidy took away, so the
    removal was tried as `KEEP}`), each to be tried as it is. Other removals were tried already."""
    return [([unit], bool(DANGLING.search(b''.join(kept[max(0, i - 2):i] + kept[i + 1:i + 3]))))
            for i, unit in enumerate(kept)]


class AnswerFile:
    """Where shrink saves its answer: FILE.whittled.EXT (FILE.min.EXT is often a real minified file that must not be
    overwritten), or STEM.whittled/FILE when only the original's name lets the tool take it (javac, rustc). Either
    is checked in a run folder like every other run's, never in the user's folder, where what a run makes beside it
    would stay and reach the next run."""

    def __init__(self, path):
        self.stem, ext = os.path.splitext(path)
        self.name = os.path.basename(path)
        self.path = pathlib.Path(f'{self.stem}.whittled{ext}')  # crash.json -> crash.whittled.json
        self.replaced = ''  # said when a file was there before
        self.kept_name = False  # saved under the original's name, in its own folder
        self.error = None  # why the answer could not be saved, if it could not
        if self.path.exists() and not (self.path.is_file() and os.access(self.path, os.W_OK)):  # before the search,
            raise SystemExit(f'whittle: the answer goes to {self.path}, which is a folder or read-only, or a pipe or a '
                             'device; move it out of the way')  # not after it: a pipe no one reads (mkfifo) hung
            #                                                     whittle at its first save

    def look_before_writing(self):
        """Note whether a file is there already, to say that the answer replaces it."""
        self.replaced = ' (replacing the file that was there)' if self.path.exists() else ''

    def save(self, data):
        """Write the answer; False, with the reason kept in `error`, when it cannot be written."""
        try:
            write_file(self.path, data)
        except OSError as error:
            self.error = error
            return False
        return True

    def checkpoint(self, data):
        """Save a smaller failing case found during the search."""
        with contextlib.suppress(OSError):  # a locked or unwritable answer file never aborts the search
            write_file(self.path, data)

    def run(self, runner, data):
        """The saved answer's outcomes in --runs runs, under its own name (and in its own folder once it keeps the
        original's name), staged like every other candidate."""
        relative = f'{self.path.parent.name}/{self.path.name}' if self.kept_name else self.path.name

        def run_saved(_):
            folder = runner.workspace.stage({relative: data})
            return runner.run(os.path.join(folder, *relative.split('/')))
        return [outcome for outcome, _ in runner.repeat(run_saved, self.path)]

    def move_to_original_name(self, data):
        """Save the answer as STEM.whittled/FILE instead (STEM.whittled.d/FILE when a file has that folder's name),
        and remove FILE.whittled.EXT unless a file was there before whittle. False, with the reason kept in `error`,
        when it cannot be written there."""
        if not self.replaced:
            with contextlib.suppress(OSError):
                self.path.unlink()
        folder = pathlib.Path(f'{self.stem}.whittled')
        if folder.exists() and not folder.is_dir():
            folder = pathlib.Path(f'{self.stem}.whittled.d')
        path = folder / self.name
        replaced = ' (replacing the file that was there)' if path.exists() else ''
        try:
            folder.mkdir(parents=True, exist_ok=True)
            write_file(path, data)
        except OSError as error:
            self.error = error
            return False
        self.path, self.replaced, self.kept_name = path, replaced, True
        return True

    def where(self):
        """Where the answer went, for the report."""
        if self.error:
            return '; not saved'
        return f"; saved to {self.path}{' (kept original name)' if self.kept_name else ''}{self.replaced}"
