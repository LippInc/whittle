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
from .places import Original, Siblings, Watch, names_work_folder, same_length, shown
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
    place = Original(path)
    siblings = Siblings(path)
    beside = []  # set once the candidates run as siblings of the original
    if os.path.lexists(place.backup):
        raise SystemExit(f'whittle: {place.backup} is there: another whittle is running candidates '
                         f'in place of {path}, or a file of that name is in the way; wait for it '
                         'to end, or move it')
    watch = watched(runner, path, original, place, saved, siblings)

    def glue(units):
        """A candidate's bytes from its units, without the dangling commas a removal left behind."""
        data = b''.join(units)
        return data if keep_commas else DANGLING.sub(rb'\1', data)

    def here(arg, alias=None):
        """A run of the user's command from the start folder, `{}` being `arg` (its name read as
        `alias` says); then, if the runs write there, what this one wrote is undone."""
        ran = runner.run(arg, alias=alias)
        if watch.writes:
            watch.undo()
        return ran

    def in_copy(data):
        folder = runner.workspace.stage({name: data})
        ran = runner.run(os.path.join(folder, name))
        if watch.writes:
            watch.undo()
        return ran

    def beside_it(data):
        ran = siblings.run(runner, data)
        if watch.writes:
            watch.undo()
        return ran

    def attempt(data):
        """A run of a candidate: copied alone into a run folder; when the original fails otherwise
        there, written beside it under a name of its own; when it fails otherwise there too, written
        in its place."""
        if place.taken:
            place.write(data)
            return here(path)
        return (beside_it if beside else in_copy)(data)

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
        ended = saved.run(runner, here, data)
        # each run past the check's own must fit under --max-runs too
        if sum(same_in_full(target, outcome) for outcome in ended) == args.runs \
                or not has_room(runner, 1):
            return ended, True
        probe = attempt(data).outcome
        if not saved.kept_name and same_in_full(target, probe):  # only the `.whittled.` file name broke the tool
            if not has_room(runner, args.runs):
                return ended, True
            # a test runner: a module name with no dot, beside the original (and its conftest.py);
            # then one as long as the original's (a runner cuts long report lines to fit)
            for as_long in (False, True):
                if beside and saved.move_to_sibling_name(data, as_long):
                    ended = saved.run(runner, here, data)
                    if sum(same_in_full(target, outcome) for outcome in ended) == args.runs \
                            or not has_room(runner, args.runs):
                        return ended, True
            if not saved.move_to_original_name(data):
                return ended, True
            runner.inputs.add_path(saved.path)
            return saved.run(runner, here, data), True
        if not strict and same(target, probe) \
                and not all(same(target, outcome) for outcome in ended) \
                and has_room(runner, args.runs - 1):
            more = runner.map(lambda _: attempt(data), range(args.runs - 1))
            ended = [probe] + [outcome for outcome, _ in more]
        return ended, False

    runner.source = Source(decoded(original))
    runner.inputs = InputScope(runner.workspace.root, paths=[path, saved.path], names=[name, saved.path.name])
    first = [runner.run(path)]  # the original where it is: the target is what the command does
    wrote = watch.first_run()
    if wrote:
        runner.fewer_jobs(1)
        print(f'the command writes into the folder it runs in ({", ".join(wrote[:3])}'
              f'{", ..." * (len(wrote) > 3)}), so whittle runs it one at a time and removes what '
              'each run wrote before the next')

    def original_here(_):
        with contextlib.suppress(IndexError):
            return first.pop()
        return here(path)
    target = trust(runner, args, path, original_here, original)
    print(f'target: {target}  (the same in {args.runs}/{args.runs} runs{compared_by(target)})')
    work = names_work_folder(target.text, runner.workspace.root, [path, os.getcwd()])
    if work:
        raise SystemExit(f'whittle: the failure names a whittle work folder ({work}), so whittle '
                         'caused it, not the input (another whittle running at the same time, '
                         'whose folder the command walked into); run whittle again once it has '
                         'ended')
    if not runs_as_here(runner, target, in_copy(original).outcome,
                        lambda: beside_it(original).outcome, name, place, siblings):
        beside.append(True)
    saved.look_before_writing()
    checked = search_and_check(runner, target, target.full is None, search, check, attempt, original,
                               lambda data: f'{len(data):,} bytes')  # strict from the start: --match, a timeout
    data = checked.answer
    for line in [place.put_back()] + siblings.remove():
        if line:
            print(line, file=sys.stderr)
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


def runs_as_here(runner, target, copied, side, name, place, siblings):
    """Where the search runs, from the original's run copied alone (`copied`) and, if that fails
    otherwise than where it is, beside itself under another name (`side()`): True when copies do
    (side by side, as fast as before); False when siblings do (side by side too); else candidates
    are written in the original's place, one at a time. A line says which, unless copies do."""
    def alike(outcome):  # the original, run another way, fails as it does where it is
        return same_in_full(target, outcome) \
            and (target.lines is None or not target.lines.new([outcome.text or '']))
    if alike(copied):
        siblings.remove()
        return True
    try:
        side = side()
    except OSError as error:  # a folder whittle cannot write in: no sibling, nor a backup
        side, cannot = None, f'cannot write there: {error.strerror or error}'
    if side is not None and alike(side):
        print(f'copied alone, {name} fails otherwise ({copied}), so whittle writes each candidate '
              f'beside it ({os.path.basename(siblings.mine()[0])}, ...), which goes at the end')
        return False
    siblings.remove()
    try:
        place.take()
    except OSError as error:
        print(f'whittle: copied alone or beside itself, {name} fails otherwise ({copied}), and '
              f'whittle cannot write candidates in its place ({error.strerror or error}: '
              f'{error.filename}): the search runs on copies, so its answer may fail otherwise '
              'beside the original')
        return True
    runner.fewer_jobs(1)
    print(f'copied alone or beside itself under another name, {name} fails otherwise ({copied}; '
          f'{cannot if side is None else side}), so whittle writes each candidate in its place, '
          f'one at a time; the original is in {shown(place.backup)} until whittle puts it back')
    return True


def watched(runner, path, original, place, saved, siblings):
    """The start folder and the input's folder, watched for what runs write there (see Watch),
    whittle's own files left out: the answer (and its folder, when it keeps the original's name),
    the backup, the siblings, and the input while whittle writes candidates in its place. The input
    is watched otherwise: a command that rewrites its input (a formatter) gets the original back.
    Its put-backs run when whittle ends, however it ends."""
    def own(candidate):
        answer = os.path.abspath(saved.stem)
        mine = {place.backup, os.path.abspath(saved.path), answer + '.whittled',
                answer + '.whittled.d'}
        if place.taken:
            mine.add(place.path)
        return os.path.normcase(candidate) in {os.path.normcase(p) for p in mine} \
            or siblings.own(candidate)

    def derived(candidate):  # named after the answer or a sibling: made by a run from it
        name = os.path.normcase(os.path.basename(candidate))
        return any(name.startswith(os.path.normcase(os.path.basename(p)))
                   for p in [str(saved.path)] + list(siblings.made.values()))
    watch = Watch([os.getcwd(), os.path.dirname(os.path.abspath(path))], own, [path], derived)
    with contextlib.suppress(OSError):
        watch.kept[place.path] = (original, os.stat(path).st_mtime_ns)
    runner.workspace.put_back += [lambda: [place.put_back()], siblings.remove, watch.finish]
    return watch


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
    is checked where it is saved, as the user will run it; what a run makes beside it is undone (see
    Watch)."""

    def __init__(self, path):
        self.stem, ext = os.path.splitext(path)
        self.name = os.path.basename(path)
        self.path = pathlib.Path(f'{self.stem}.whittled{ext}')  # crash.json -> crash.whittled.json
        self.replaced = ''  # said when a file was there before
        self.kept_name = False  # saved under the original's name, in its own folder
        self.alias = None  # as STEM_whittled.EXT: (that stem, the original's), as its output reads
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

    def run(self, runner, here, data):
        """The saved answer's outcomes in --runs runs, run as the user will run it: where it is
        saved, beside the original (in its own folder once it keeps the original's name), from the
        start folder (`here`). A run that rewrote it (a formatter) leaves the next one `data`."""
        def once(_):
            ran = here(str(self.path), self.alias)
            with contextlib.suppress(OSError):
                if self.path.read_bytes() != data:
                    write_file(self.path, data)
            return ran
        return [outcome for outcome, _ in runner.repeat(once, self.path)]

    def move_to_sibling_name(self, data, as_long=False):
        """Save the answer as STEM_whittled.EXT beside the original instead (`x_whittled_test.py`
        for `x_test.py`), when candidates ran beside the original under such names: a test runner
        imports `test_x.whittled.py` as a package `test_x`, and in a folder of its own the answer
        loses the conftest.py beside the original. FILE.whittled.EXT goes unless a file was there
        before whittle. False when it cannot be written there (or a file of that name is there)."""
        stem, ext = os.path.splitext(self.name)
        new = f'{stem[:-5]}_whittled_test' if stem.endswith('_test') and stem != '_test' \
            else f'{stem}_whittled'
        new = same_length(stem, 'wd') if as_long else new
        path = pathlib.Path(os.path.dirname(self.stem) or '.', f'{new}{ext}')
        if not new or path.exists():
            return False
        try:
            write_file(path, data)
        except OSError:
            return False
        if not self.replaced or self.alias:
            with contextlib.suppress(OSError):
                self.path.unlink()
        self.path, self.replaced, self.alias = path, '', (new, stem)
        return True

    def move_to_original_name(self, data):
        """Save the answer as STEM.whittled/FILE instead (STEM.whittled.d/FILE when a file has that folder's name),
        and remove FILE.whittled.EXT unless a file was there before whittle. False, with the reason kept in `error`,
        when it cannot be written there."""
        if not self.replaced or self.alias:
            with contextlib.suppress(OSError):
                self.path.unlink()
        self.alias = None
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
