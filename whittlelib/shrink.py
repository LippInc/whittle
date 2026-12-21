"""shrink FILE: the smallest part of one input file that still fails the same way."""
import contextlib
import hashlib
import os
import pathlib
import re
import sys

from .text import noun, plural
from .refusals import FILE_PROBLEM, FileProblem, Refused
from .masking import Source
from .scope import InputScope
from .fingerprint import same, same_in_full
from .files import regular, write_file
from .places import (Original, Siblings, Watch, first_run_said, in_the_way, names_work_folder, running_on,
                     same_length, shown, test_end, told, tool_caches)
from .runner import PATIENCE, decoded, printable
from .rounds import bracket_rounds, each, item_rounds, nested
from .search import has_room, reduce, search_cap
from .checking import (Outcomes, compared_by, hint, ran_out, refuse_in_place, search_and_check, trust,
                       uses_stdin, weak_refusal)


DANGLING = re.compile(rb'(?<=[(\[{])(\s*)(?:,\s*)+|,(?=\s*[,)\]}])')  # commas after an opener, or before a closer/comma
STRING_OR_DANGLING = re.compile(
    rb'"(?:\\.|[^"\\\r\n])*"|(?<=[(\[{])(\s*)(?:,\s*)+|,(?=\s*[,)\]}])'
)  # same, leaving double-quoted string literals untouched when strings hold commas
RUNS = re.compile(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]')  # runs of letters, of digits, of blanks; any other byte
TOKENS = re.compile(rb'[A-Za-z]{1,64}|[0-9]{1,64}|\s+|[^A-Za-z0-9\s]')  # the same, letters and digits 64 at most
SOURCE_EXTS = frozenset({
    '.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.java', '.rs', '.c', '.h', '.cc',
    '.cpp', '.hpp', '.go', '.cs', '.rb', '.php', '.hs', '.pl', '.scala', '.kt', '.swift',
    '.elm', '.sh', '.bash', '.zsh',
})
INDENT_SENSITIVE = frozenset({'.py', '.yaml', '.yml', '.mk'})
BRACE_EXTS = frozenset({'.java', '.rs', '.c', '.h', '.cc', '.cpp', '.hpp', '.cs'})
C_COMMENT_EXTS = frozenset({
    '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.java', '.rs', '.c', '.h', '.cc',
    '.cpp', '.hpp', '.go', '.cs', '.scala', '.kt', '.swift', '.php',
})
LINE_COMMENT = re.compile(
    rb'"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|[ \t]*//[^\r\n]*'
)
STRING_OR_WS = re.compile(
    rb'"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|(?:^[ \t]+)'
    rb'|(?<=[{}\[\]();,=+\-*/:<>|&!?])([ \t]+)|([ \t]+)(?=[{}\[\]();,=+\-*/:<>|&!?])',
    re.M,
)
STRING_OR_BRACE_NL = re.compile(
    rb'"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|(?<=[{};])\r?\n|\r?\n(?=[{}])'
)
STRING_OR_JSON_WS = re.compile(rb'"(?:\\.|[^"\\\r\n])*"|\s+')
CLAUSE_SPLIT = re.compile(
    rb'"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\'|'
    rb'[ \t]*(?:&&|\|\||[+*,-])[ \t]*[^;{}\r\n+*,&|]*'
)
# what pytest and unittest collect, `go test` runs, jest and vitest find
TEST_FILE = re.compile(r'test_.*\.py|.*_test\.(?:py|go)|.*\.(?:test|spec)\.[cm]?[jt]sx?', re.I)


def strip_dangling_outside_strings(data):
    """Drop dangling commas only outside double-quoted string literals."""
    return STRING_OR_DANGLING.sub(lambda m: m.group(0) if m.group(0).startswith(b'"')
                                  else (m.group(1) or b''), data)


def has_dangling_outside_strings(data):
    """Does `data` contain a dangling comma outside double-quoted strings?"""
    return any(not m.group(0).startswith(b'"') for m in STRING_OR_DANGLING.finditer(data))


def strip_line_comments(data):
    """Pure deletion of `//...` line comments outside quoted strings (for 1-shot probe)."""
    return LINE_COMMENT.sub(
        lambda m: m.group(0) if m.group(0)[:1] in (b'"', b"'") else b'', data
    )


def trim_whitespace(data, drop_newlines=False, brace_newlines=False):
    """Pure deletion of blank lines, leading indentation, and horizontal spaces next to punctuation
    and operators (outside quotes); with `drop_newlines`, strips all whitespace outside double
    quotes (for JSON); with `brace_newlines`, also drops newlines adjacent to `{`, `}`, `;`."""
    if drop_newlines:
        return STRING_OR_JSON_WS.sub(
            lambda m: m.group(0) if m.group(0).startswith(b'"') else b'', data
        )
    lines = [l for l in data.splitlines(True) if l.strip()]
    joined = b''.join(lines)
    out = STRING_OR_WS.sub(
        lambda m: m.group(0) if m.group(0)[:1] in (b'"', b"'") else b'', joined
    )
    if brace_newlines:
        out = STRING_OR_BRACE_NL.sub(
            lambda m: m.group(0) if m.group(0)[:1] in (b'"', b"'") else b'', out
        )
    return out


def clauses(data):
    """Coarse sub-line units for source code: operator-led expression clauses (`* price(line)`,
    `+ count(lines)`, `, arg`) and surrounding spans, so an unused call inside a line goes in one
    step and lets dead helper methods be removed by a block pass before fine tokens run."""
    parts, pos = [], 0
    for m in CLAUSE_SPLIT.finditer(data):
        if m.group(0)[:1] in (b'"', b"'"):
            continue
        if m.start() > pos:
            parts.append(data[pos:m.start()])
        parts.append(m.group(0))
        pos = m.end()
    if pos < len(data):
        parts.append(data[pos:])
    if len(parts) <= 1:
        return [([data], False)]
    return each(parts)


def shrink(args, runner):
    """Shrink one input file. Rounds go from coarse to fine (blocks by indentation level, shallow to deep, then lines,
    then tokens), each working on what the last one kept; the candidate keeps the file's name, extension included.

    Removing the last item of a list leaves a comma before the closing bracket, which JSON and most formats reject,
    so `glue` drops such dangling commas from every candidate, unless the original file has some of its own (Python
    tuples, CSV), which are left exactly as written.

    The last two rounds are the tokens (a run of letters, of digits or of blanks, or any other byte) and `letters`,
    which splits only a run of more than 16 letters, digits or blanks into its bytes: a round over every byte of the
    JSON fixture removed nothing and cost more runs. The pair goes round again while `letters` removes anything, for
    a token may only become removable once bytes inside a long run are gone. So no one token, and no one byte of a
    long run (where `letters` runs), can be taken out of the answer and keep the failure.
    """
    job = Shrink(args, runner)
    job.first_run()
    job.trust_original()
    job.place_candidates()
    checked = job.find_and_check()
    final, left = job.settle(checked)
    return job.report(checked, final, left)


class GuardedRuns:
    """The runs of a command that changes the file it reads (Original.first_ran), as the runner makes them: every
    run, not only the original's, goes between place.before_run() and place.after_run(), so each sees the original's
    bytes at FILE. A run that writes the input by its name (no `{}`, or beside the copy it is given) changes it as the
    original's runs do; only a run of the original at FILE tells whose the first change was. Siblings.run takes it
    for the runner."""

    def __init__(self, runner, place):
        self.runner, self.place = runner, place

    def run(self, *given, **named):
        """runner.run(*given, **named) between the guard's two steps; only a run at FILE tells after_run about FILE."""
        at_file = bool(given) and given[0] is not None \
            and os.path.abspath(given[0]) == self.place.path
        self.place.before_run()
        try:
            return self.runner.run(*given, **named)
        finally:
            self.place.after_run(at_file)


class Shrink:
    """One shrink of one input file, step by step (see shrink()). A candidate runs copied alone into a run folder,
    else beside the original under a name of its own (`beside`), else written in its place (`place.taken`, only with
    --in-place); every run of the command goes through `runs`, the runner or, once the command proved to change the
    file it reads, GuardedRuns."""

    def __init__(self, args, runner):
        """Load the input and plan: refuse a folder or what is no regular file, read the original, name the answer's
        files (AnswerFile), note what the end puts back at FILE (Original), and watch the folders runs write in."""
        path = args.inputs[0]
        if os.path.isdir(path):
            raise FileProblem(f'whittle: {path} is a folder; shrink takes one file (diff GOOD BAD compares two folders)')
        regular(path)
        original = pathlib.Path(path).read_bytes()
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        is_source = ext in SOURCE_EXTS
        keep_commas = has_dangling_outside_strings(original)
        string_commas = not keep_commas and bool(DANGLING.search(original))
        saved = AnswerFile(path)
        place = Original(path)
        place.whole = original  # at the end FILE holds these bytes again, or whittle says where they are
        info = os.stat(path)
        mode, place.times = info.st_mode, (info.st_atime_ns, info.st_mtime_ns)
        place.start_mode = mode
        siblings = Siblings(path)
        placeholder = any('{}' in word for word in runner.cmd)  # else candidates go on stdin
        if os.path.lexists(place.backup):
            raise FileProblem(in_the_way(path, place.backup))
        if running_on(path):
            raise FileProblem(first_run_said(path))
        watch = watched(runner, path, place, saved, siblings)
        self.args, self.runner = args, runner
        self.path, self.name, self.ext, self.is_source = path, name, ext, is_source
        self.original, self.mode = original, mode  # the input's bytes and its mode as whittle read them
        self.keep_commas, self.string_commas = keep_commas, string_commas  # how glue() tidies a candidate
        self.saved, self.place, self.siblings, self.watch = saved, place, siblings, watch
        self.placeholder = placeholder
        self.beside = False  # set once the candidates run as siblings of the original
        self.runs = runner  # what makes each run: the runner, or GuardedRuns (first_run)
        self.first = []  # the original's first run, where it is: the first of trust()'s runs
        self.target = None  # how the original fails (trust_original)
        self.in_place = False  # whether the answer was checked in the original's place (find_and_check)
        self.ran = Outcomes(self.attempt)  # each candidate's outcome, for every search: none runs twice

    def glue(self, units):
        """A candidate's bytes from its units, without the dangling commas a removal left behind."""
        data = b''.join(units)
        if self.keep_commas:
            return data
        return strip_dangling_outside_strings(data) if self.string_commas else DANGLING.sub(rb'\1', data)

    def here(self, arg, alias=None):
        """A run of the user's command from the start folder, `{}` being `arg` (its name read as
        `alias` says). What it leaves there, the next run sees (see Watch)."""
        return self.runs.run(arg, alias=alias)

    def in_copy(self, data):
        """A run of `data` copied alone into a run folder, under the original's name."""
        folder = self.runner.workspace.stage({self.name: data})
        return self.runs.run(os.path.join(folder, self.name))

    def beside_it(self, data):
        """A run of `data` written beside the original, under a name of its own (Siblings)."""
        return self.siblings.run(self.runs, data)

    def attempt(self, data):
        """A run of a candidate: copied alone into a run folder; when the original fails otherwise
        there, written beside it under a name of its own; when it fails otherwise there too, written
        in its place."""
        if self.place.taken:
            self.place.write(data)
            return self.here(self.path)
        return (self.beside_it if self.beside else self.in_copy)(data)

    def where(self):
        """How candidates run, part of each remembered outcome's key: an outcome from a copy never
        stands in for a run beside the original or in its place (nor the other way round)."""
        return 'place' if self.place.taken else 'beside' if self.beside else 'copy'

    def first_run(self):
        """The original's first run, where it is. What the command did there decides how every later run goes: one
        at a time when it wrote in its folder, and with the original's bytes at FILE when it changed the file it
        read (GuardedRuns)."""
        runner, path, name, place, original = self.runner, self.path, self.name, self.place, self.original
        # what a message may quote, and which runs letters() splits
        runner.source = Source(decoded(original), self.is_source)
        runner.inputs = InputScope(runner.workspace.root, paths=[path, self.saved.path],
                                   names=[name, self.saved.path.name])
        if uses_stdin(runner):
            print("no `{}` in the command, so whittle sends the input on stdin")
        place.keep_copy(original)  # a hard kill during the first run, at FILE, loses nothing
        self.first = [runner.run(path)]  # the original where it is: the target is what the command does
        try:
            guarded = place.first_ran(original, self.mode)
        except OSError as error:
            raise FileProblem(f'whittle: the command changed {path} when it ran, and whittle cannot '
                              f'put its original bytes back there for each run '
                              f'({error.strerror or error}: {error.filename})')
        wrote = self.watch.first_run(tool_caches(runner.cmd))
        if guarded:  # the input is whittle's to watch now, and said below
            wrote = [w for w in wrote if os.path.abspath(w) != place.path and w != shown(place.path)]
        if wrote:
            runner.fewer_jobs(1)
            print(f'the command writes into the folder it runs in ({", ".join(wrote[:3])}'
                  f'{", ..." * (len(wrote) > 3)}), so whittle runs it one at a time; each run sees '
                  'what the runs before it left, as yours do')
        if guarded:
            runner.fewer_jobs(1)
            # the run's doing, or an edit saved while it ran: the next run at FILE tells (after_run)
            print(f'{name} changed while the command first ran (by the command itself, or by you '
                  'or another program), so whittle gives each run of the original its original '
                  f'bytes (kept in {shown(place.backup)} until whittle puts them back at the end)')
            self.runs = GuardedRuns(runner, place)

    def trust_original(self):
        """The original's runs where it is, its first run among them, set the target (trust); an answer must say the
        original's numbers too. A failure that names a whittle work folder is whittle's doing: refused."""
        runner, args = self.runner, self.args

        def original_here(_):
            with contextlib.suppress(IndexError):
                return self.first.pop()
            return self.here(self.path)
        target = self.target = trust(runner, args, self.path, original_here, self.original)
        print(f'target: {target}  (the same in {args.runs}/{args.runs} {noun(args.runs, "run")}{compared_by(target)})')
        if target.lines is not None:  # an answer must say the original's numbers too (a diff's may not)
            target.lines.numbered = True
        work = names_work_folder(target.text, runner.workspace.root, [self.path, os.getcwd()])
        if work:
            raise Refused(f'whittle: the failure names a whittle work folder ({work}), so whittle '
                          'caused it, not the input (another whittle running at the same time, '
                          'whose folder the command walked into); run whittle again once it has '
                          'ended')

    def place_candidates(self):
        """Where candidates run (runs_as_here): copied alone when the original fails so as where it is, else beside
        it, else in its place."""
        # a command with no `{}` that reads FILE by its name never sees a candidate: the check of the
        # answer on disk at the end says so (reads_original)
        if not runs_as_here(self.runner, self.target, lambda: self.in_copy(self.original).outcome,
                            lambda: self.beside_it(self.original).outcome, self.name, self.place, self.siblings):
            self.beside = True

    def find_and_check(self):
        """The search and the check of its answer (search_and_check), then the check on disk (check_on_disk). A stop
        anywhere in them (Ctrl-C, a signal) leaves no file under a name that says verified."""
        runner, target, saved = self.runner, self.target, self.saved
        saved.look_before_writing()
        try:
            # strict from the start (`target.full is None`): --match, a timeout
            checked = search_and_check(runner, target, target.full is None, self.search, self.check, self.attempt,
                                       self.original, lambda data: plural(len(data), 'byte'))
            self.in_place = self.place.taken
            self.check_on_disk(checked)
        except BaseException:  # Ctrl-C, a signal, or any stop outside the search (in the check): nothing is verified
            saved.stopped()
            raise
        return checked

    def search(self, alike):
        """Shrink the original as far as runs that end `alike` the target allow (Search)."""
        return Search(self, alike).run()

    def check(self, data, strict):
        """Save the answer and run it as saved, --runs times: (the outcomes, whether to stop here).
        An answer that fails its check leaves the `.whittled.` name at once, before any later run
        or second search starts."""
        ended, done = self.check_saved(data, strict)
        if not fits(self.target, ended):
            self.saved.leave_whittled_name()
        return ended, done

    def check_saved(self, data, strict):
        """Run the saved answer under its name: an answer that fails as the target only under the
        original's name (javac, rustc) is saved under it instead; one that fails by its signature
        but not on every run of the saved file is run once more as a candidate (when not `strict`)."""
        runner, args, saved, target = self.runner, self.args, self.saved, self.target
        if not saved.save(data) or (self.place.taken and not self.placeholder):
            # with no `{}` the program reads FILE by its name: the answer is checked there
            return [outcome for outcome, _ in runner.repeat(self.attempt, data)], True
        ended = saved.run(runner, self.here, data)
        # each run past the check's own must fit under --max-runs too
        if fits(target, ended) or not has_room(runner, 1):
            return ended, True
        probe = self.attempt(data).outcome
        # only the `.whittled.` name broke it: its runs fail otherwise, or print a new line that a
        # candidate under a name as long as the original's did not
        if not saved.kept_name and all_in_full(target, [probe]) \
                and (not all_in_full(target, ended) or fits(target, [probe])):
            return self.check_renamed(data, ended, probe), True
        if all_in_full(target, ended):  # a new line under any name: the verdict says so, or searches again
            return ended, True
        if not strict and same(target, probe) \
                and not all(same(target, outcome) for outcome in ended) \
                and has_room(runner, args.runs - 1):
            more = runner.map(lambda _: self.attempt(data), range(args.runs - 1))
            ended = [probe] + [outcome for outcome, _ in more]
        return ended, False

    def check_renamed(self, data, ended, probe):
        """The answer as saved (`ended`) failed otherwise than as a candidate did (`probe`): its name broke it. Saved
        under a sibling's name, then one as long as the original's, else under the original's name in a folder of its
        own, and checked again there: the outcomes of the last check."""
        runner, args, saved, target = self.runner, self.args, self.saved, self.target
        if not has_room(runner, args.runs):
            return ended
        # a test runner: a module name with no dot, beside the original (and its conftest.py);
        # then one as long as the original's (a runner cuts long report lines to fit: a
        # longer name may cut a line elsewhere, a new line); also for any test file, whose
        # runner imports it by its name (`test_x.py`) or reads only names with its ending
        # (`go test`: *_test.go, jest: *.test.js), when its candidates ran as copies
        test_file = test_end(os.path.splitext(self.name)[0]) or TEST_FILE.fullmatch(self.name)
        for as_long in (False, True):
            if (self.beside or test_file) and saved.move_to_sibling_name(data, as_long):
                ended = saved.run(runner, self.here, data)
                # a new line the candidate printed too, under a name as long as the
                # original's, is not the name's doing: a longer name would not help
                if fits(target, ended) or not has_room(runner, args.runs) \
                        or all_in_full(target, ended) and not fits(target, [probe]):
                    break
        else:
            if not all_in_full(target, ended) and saved.move_to_original_name(data):
                runner.inputs.add_path(saved.path)
                ended = saved.run(runner, self.here, data)
        # run as the search ran it, it fails as the target: if saved it does not, its name may
        # be why (a tool that runs only files named as it expects)
        saved.misnamed = sum(same_in_full(target, outcome) for outcome in ended) < args.runs
        return ended

    def check_on_disk(self, checked):
        """A verified answer that ran without being written at FILE (every stdin answer, an empty `{}` one) runs once
        more with FILE holding it: a command that reads FILE by its name would not have seen it (reads_original). So
        does one the weak-basis guard refused, whose refusal is then said again knowing that."""
        runner, saved, place, data = self.runner, self.saved, self.place, checked.answer
        if not checked.verified:  # weak-basis refusal or other failure: never keep `.whittled.` during disk probe
            saved.leave_whittled_name()
        # an answer the weak-basis guard refused failed as the target all the same: it gets the disk check too, as
        # `the command reads FILE from disk` says more than `is empty` and drops a non-answer (`; not saved`)
        if (self.original and (checked.verified or checked.weak) and not self.in_place
                and (not data or uses_stdin(runner)) and has_room(runner, 1)):
            run_answer = (lambda: self.attempt(data)) if (saved.error or not saved.wrote) \
                else (lambda: self.here(str(saved.path), saved.alias))
            checked.disk_checked, checked.ignored_input, checked.disk_flaky, checked.disk_error = (
                reads_original(place.probing(run_answer), place, data, self.target, runner)
            )
        if checked.weak and (checked.disk_checked or self.in_place) and checked.ignored_input is None:
            # the answer ran on disk as FILE: the refusal leaves out its advice for a command that reads FILE by name
            checked.weak = weak_refusal(data, checked.ended, self.target, runner, disk_checked=True)

    def settle(self, checked):
        """The end: the original back at FILE, the siblings gone, and the answer in the file whose name says whether
        it is verified. Returns (whether it is, what earlier runs left beside an empty answer)."""
        place, saved, watch, data = self.place, self.saved, self.watch, checked.answer
        for line in [place.put_back()] + self.siblings.remove():
            if line:
                print(line, file=sys.stderr)
        # an empty answer of a command that writes its folder may fail only beside what its runs left
        left = watch.changes() if not data and checked.verified and watch.writes else []
        if left:
            left = sorted(shown(path) + os.sep * os.path.isdir(path) for path in left)
            checked.left = ', '.join(left[:3]) + ', ...' * (len(left) > 3)
        final = checked.verified and not place.changed and not left  # exit 0: the answer's name says verified
        if checked.ignored_input is not None and not data:
            # the command read the original from disk, so an EMPTY answer (a non-answer: nothing on
            # stdin changes anything) is bogus and goes, the earlier file restored. A non-empty one
            # may still be the smallest failing input (two flaky runs in a row look like a disk read),
            # so it stays saved and printed under the refusal: a false blame costs the wording, not
            # the answer.
            saved.discard()
        else:
            # stopped in the search again, the file may hold the answer set aside or a step of the search: it is made to
            # hold what the size line names. Its name says verified only when whittle exits 0 (`final`)
            saved.settle(final, data, moved=not (checked.interrupted or checked.budget_exhausted))
        return final, left

    def report(self, checked, final, left):
        """What whittle prints at the end, and the exit code."""
        runner, saved, original, data = self.runner, self.saved, self.original, checked.answer
        print(f'{plural(len(original), "byte")} -> {plural(len(data), "byte")} '
              f'({100 * len(data) / max(1, len(original)):.3g} %) in '
              f'{plural(checked.searched, "run")}{saved.where()}\n{verdict(checked, runner, saved)}')
        if runner.slipped:
            print(runner.slip_line())
        if not data and checked.verified and not left:  # an answer of nothing reads like a bug otherwise
            print('an empty input fails the same way, so this failure does not depend on the input'
                  + hint(runner, self.target, disk_checked=checked.disk_checked or self.in_place))
        if not checked.budget_exhausted and (len(data) <= 400 or saved.error):  # never lose if unsaved
            if checked.ignored_input is None or data:  # a kept non-empty answer prints under its refusal
                print('---\n' + printable(data.decode('utf-8', 'replace')))
        if saved.error:
            print(f'whittle: could not write {saved.error_at}: {saved.error.strerror or saved.error}', file=sys.stderr)
        if checked.interrupted:
            return 130
        if saved.error and not saved.discarded:  # a discarded non-answer needs no file: it is the check that failed
            return FILE_PROBLEM  # no file holds the answer
        return 0 if final else 1


class Search:
    """One search of shrink's (Shrink.search): the rounds, coarse to fine, each over what the last one kept, then the
    comma pass. A candidate is known by its bytes' digest within this search (`cache`: did it fail `alike`?), and its
    outcome across searches by where it ran too (Shrink.ran)."""

    def __init__(self, job, alike):
        self.job, self.runner, self.alike = job, job.runner, alike
        self.glue = job.glue
        self.cache = {}  # blake2b(data) -> bool, shared across rounds of this search only

    def fails(self, data):
        """Does a candidate of these bytes fail `alike` the target? Its outcome is remembered for every search."""
        digest = hashlib.blake2b(data, digest_size=16).digest()
        hit = self.cache.get(digest)
        if hit is None:
            outcome = self.job.ran((self.job.where(), digest), data)
            hit = self.runner.count_slip(outcome, self.alike(self.job.target, outcome))
            if len(self.cache) < 20000:
                self.cache[digest] = hit
        return hit

    def shrink_by(self, rounds, units, build, try_chunks=True, rotate=False, step=2):
        """reduce() over `rounds`, `build` making a candidate's bytes; each smaller failing case is kept at once."""
        return reduce(self.runner, rounds, units, lambda kept: self.fails(build(kept)),
                      lambda kept: self.job.saved.checkpoint(build(kept)),
                      try_chunks=try_chunks, rotate=rotate, step=step)

    def probe(self, candidate, cur):
        """One-shot pure-deletion probe (comments, whitespace) of `cur`: keep only if it still fails."""
        runner = self.runner
        if runner.stopped or candidate == cur:
            return False
        cap = search_cap(runner)
        if cap is not None and runner.run_count >= cap:
            return False
        if self.fails(candidate):
            self.job.saved.checkpoint(candidate)
            return True
        return False

    def run(self):
        """The answer's bytes: lines and blocks, then each pass on what the last kept, then tokens and letters, then
        the comma pass. Each pass returns (the units kept, their bytes)."""
        runner, glue = self.runner, self.glue
        runner.start_search()
        lines = self.job.original.splitlines(True)
        kept = self.shrink_by(nested(lines) + [each], lines, glue, rotate=True)
        cur = glue(kept)
        for one_pass in (self.without_comments, self.by_brackets, self.by_items, self.by_clauses, self.trimmed):
            kept, cur = one_pass(kept, cur)
        use_letters = not self.job.is_source or max((len(u) for u in RUNS.findall(cur)
                                                     if u.isalnum() or u.isspace()), default=0) > 64
        if not runner.stopped:
            multi_src = self.job.is_source and (cur.count(b'\n') >= 3 or len(cur) > 120)
            kept = self.tokens_and_letters(kept, glue, use_letters, try_chunks=(not multi_src and cur.count(b'\n') < 3),
                                           rotate=True, step=4 if multi_src else 2)
        return self.comma_pass(glue(kept), use_letters)

    def without_comments(self, kept, cur):
        """C-style `//` line comments, all in one run."""
        if self.job.ext in C_COMMENT_EXTS and b'//' in cur:
            no_comments = strip_line_comments(cur)
            if self.probe(no_comments, cur):
                return [no_comments], no_comments
        return kept, cur

    def by_brackets(self, kept, cur):
        """Bracketed groups, on what is one line or two, or holds long lines with brackets."""
        if not self.runner.stopped and (
            cur.count(b'\n') <= 2
            or any(len(l) >= 40 and any(c in l for c in b'{[(') for l in cur.splitlines())
        ):
            bracket_groups = bracket_rounds(cur)
            if bracket_groups:
                kept = self.shrink_by(bracket_groups, [cur], self.glue, rotate=True)
                cur = self.glue(kept)
        return kept, cur

    def by_items(self, kept, cur):
        """List items: on JSON, on what is one line or two, and on source code (there only items on one line)."""
        job = self.job
        if not self.runner.stopped and not job.keep_commas and (
            job.ext == '.json' or cur.count(b'\n') <= 2 or job.is_source
        ):
            items = item_rounds(cur, same_line_only=job.is_source and cur.count(b'\n') >= 3)
            if items:
                kept = self.shrink_by(items, [cur], self.glue, try_chunks=(cur.count(b'\n') < 3), rotate=True)
                cur = self.glue(kept)
        return kept, cur

    def by_clauses(self, kept, cur):
        """On multi-line source code, drop dead expression clauses and re-run block removal."""
        if self.runner.stopped or not self.job.is_source or cur.count(b'\n') < 3:
            return kept, cur
        c_kept = self.shrink_by([lambda k: clauses(self.glue(k))], [cur], self.glue,
                                try_chunks=False, rotate=True)
        c_cur = self.glue(c_kept)
        if len(c_cur) < len(cur) and not self.runner.stopped:
            c_lines = c_cur.splitlines(True)
            kept = self.shrink_by(nested(c_lines), c_lines, self.glue, rotate=True)
            return kept, self.glue(kept)
        return c_kept, c_cur

    def trimmed(self, kept, cur):
        """One-shot pure-deletion whitespace trim, which saves hundreds of token runs on code and JSON; never where
        indentation means something."""
        ext = self.job.ext
        if ext not in INDENT_SENSITIVE and len(cur) > 32:
            trimmed = trim_whitespace(cur, drop_newlines=(ext == '.json'),
                                      brace_newlines=(ext in BRACE_EXTS))
            if self.probe(trimmed, cur):
                return [trimmed], trimmed
        return kept, cur

    def tokens_and_letters(self, kept, build, use_letters, **how):
        """The token round, and where `use_letters` the letters round after it, again while the letters round removes
        anything: bytes it removed may free a token. `build` makes a candidate's bytes from its units."""
        given_to_letters = []  # the size of what the letters round was given, if it ran

        def letters_round(k):
            given_to_letters[:] = [len(build(k))]
            return letters(build(k))
        fine = [lambda k: tokens(build(k))]
        if use_letters:
            fine.append(letters_round)
        while True:
            kept = self.shrink_by(fine, kept, build, **how)
            if self.runner.stopped or not given_to_letters or len(build(kept)) >= given_to_letters[0]:
                return kept

    def comma_pass(self, data, use_letters):
        """After the rounds, the removals whose dangling comma the tidy took away, tried as they are: one may fail so
        (`KEEP,}`). The answer's bytes."""
        if not self.job.keep_commas and not self.runner.stopped:  # a removal the tidy changed
            units = RUNS.findall(data)
            kept = self.shrink_by([removals_the_tidy_changed], units, b''.join)
            # one went as it is: now 1-minimal without the tidy too
            if len(kept) < len(units) and not self.runner.stopped:
                kept = self.shrink_by([each], kept, b''.join)
                # A unit that went as it is may free a token, or the bytes of a long run: run tokens and, where the
                # main loop did, the byte round again on the answer as it is. `b''.join`, never `glue`, which would
                # strip the dangling comma the answer now needs.
                kept = self.tokens_and_letters(kept, b''.join, use_letters)
            data = b''.join(kept)
        return data


def all_in_full(target, outcomes):
    """Does every run fail as the target, its whole error too?"""
    return sum(same_in_full(target, outcome) for outcome in outcomes) == len(outcomes)


def fits(target, outcomes):
    """Does every run fail as the target in full, and print no line the original never did?"""
    return all_in_full(target, outcomes) and (
        target.lines is None
        or not target.lines.new([outcome.text or '' for outcome in outcomes]))


def reads_original(run_answer, place, data, target, runner):
    """A verified answer checked without running in place (every verified stdin answer, or an empty
    verified `{}` answer): run the answer once with `data` written in the original's place on disk
    (emptying the original for an empty answer; putting the answer in its place for a non-empty
    stdin answer). Cost: one extra run on the happy path; up to two more runs only on a mismatch to
    tell a flaky run from reading the original from disk. Returns `(probed, ignored, flaky, error)`:
    - `(True, None, None, None)`: disk check ran and matched the target (verified).
    - `(True, probe, None, None)`: `data` in place consistently changed the failure, and putting the
      original back reproduced the target (the command reads the original from disk).
    - `(True, None, probe, None)`: the probe changed on one run, but retrying with `data` in place
      reproduced the target or putting the original back also failed to reproduce it (flaky).
    - `(False, None, None, reason)`: the disk check could not run, or saw a change it could not
      confirm (--max-runs ran out, or the original could not be put back); `reason` says what it
      saw. Answer is NOT verified."""

    def run_once():
        """One probe run, as patient as a check run (Runner.repeat): a run past the timeout whittle
        set itself (no --timeout) may be a busy machine rather than the disk, so before 'timeout'
        counts it runs once more at PATIENCE times as long, under --max-runs as ever."""
        ran = run_answer()
        if ran.outcome == 'timeout' and runner.args.timeout is None and runner.timeout is not None \
                and has_room(runner, 1):
            own, runner.timeout = runner.timeout, runner.timeout * PATIENCE
            try:
                ran = run_answer()
            finally:
                runner.timeout = own
        return ran

    name = os.path.basename(place.path)
    verb = 'emptying' if not data else 'putting the answer in place of'

    def alike(outcome):
        return same_in_full(target, outcome) \
            and (target.lines is None or not target.lines.new([outcome.text or '']))

    try:
        place.take()
    except OSError as error:
        return False, None, None, f'could not move {name} aside: {error.strerror or error}'
    try:
        place.write(data)
    except OSError as error:
        return False, None, None, f'could not write {name}: {error.strerror or error}'
    probe = run_once().outcome
    if alike(probe):
        return True, None, None, None
    # One mismatch could be a flaky run rather than reading the original from disk: retry once with
    # `data` still in place, then put the original back and confirm the target still reproduces.
    if not has_room(runner, 1):
        return False, None, None, (f'{verb} {name} on disk changed the failure once ({probe}), and '
                                   f'--max-runs {runner.args.max_runs} ran out before whittle '
                                   'could confirm it')
    try:
        place.write(data)
    except OSError as error:
        return False, None, None, f'could not write {name}: {error.strerror or error}'
    again = run_once().outcome
    if alike(again):
        return True, None, probe, None
    # the answer in place changed the failure twice: say so while confirming it, never bare
    changed = f'{verb} {name} on disk changed the failure twice ({probe}; {again})'
    note = place.put_back()  # what files it kept, or why the original stays in its backup
    if note:
        print(note, file=sys.stderr)
    if place.guarded or place.changed:
        return False, None, None, f'{changed}, and whittle could not put {name} back to confirm it'
    if not has_room(runner, 1):
        return False, None, None, (f'{changed}, and '
                                   f'--max-runs {runner.args.max_runs} ran out before whittle '
                                   'could confirm it')
    if alike(run_once().outcome):
        return True, probe, None, None
    return True, None, probe, None


def runs_as_here(runner, target, copy, side, name, place, siblings):
    """Where the search runs, from the original's run copied alone (`copy()`) and, if that fails
    otherwise than where it is, beside itself under another name (`side()`): True when copies do
    (side by side, as fast as before); False when siblings do (side by side too); else, only with
    --in-place, candidates are written in the original's place, one at a time (without it whittle
    stops here, exit 2, the user's file untouched). With --in-place and no `{}` (the program finds
    the input by its name) straight there. A line says which, unless copies do."""
    def alike(outcome):  # the original, run another way, fails as it does where it is
        return same_in_full(target, outcome) \
            and (target.lines is None or not target.lines.new([outcome.text or '']))

    straight = runner.args.in_place and not any('{}' in word for word in runner.cmd)
    if straight:
        side, cannot = None, ''
        how = f'the command has no `{{}}` and the program finds {name} by its name'
    else:
        copied = copy()
        if alike(copied):
            siblings.remove()
            return True
        try:
            side = side()
        except OSError as error:  # a folder whittle cannot write in: no sibling, nor a backup
            side, cannot = None, f'cannot write there: {error.strerror or error}'
        if side is not None and alike(side):
            mine = os.path.basename(siblings.mine()[0])
            print(f'copied alone, {name} fails otherwise ({told(target, copied)}), so whittle '
                  f'writes each candidate beside it ({mine}, ...), which goes at the end')
            return False
        siblings.remove()
        how = (f'copied alone or beside itself under another name, {name} fails otherwise '
               f'({told(target, copied)}; {cannot if side is None else told(target, side)})')
        if not runner.args.in_place:
            refuse_in_place(how, place)
    try:
        place.take()
    except OSError as error:
        print(f'whittle: {how}, and whittle cannot write candidates in its place '
              f'({error.strerror or error}: {error.filename}): the search runs on copies, so its '
              'answer may fail otherwise beside the original')
        return True
    runner.fewer_jobs(1)
    print(f'{how}, so whittle writes each candidate in its place (--in-place), one at a time; the '
          f'original is in {shown(place.backup)} until whittle puts it back')
    return True


def watched(runner, path, place, saved, siblings):
    """The start folder and the input's folder, watched for what runs write there (see Watch),
    whittle's own files left out: the answer (and its folder, when it keeps the original's name),
    the backup, the siblings, and the input while whittle writes candidates in its place. The input
    is watched otherwise, as any file there before. The original's put-back, the siblings' removal
    and what the end says run when whittle ends, however it ends."""
    def own(candidate):
        answer = os.path.abspath(saved.stem)
        mine = {place.backup, os.path.abspath(saved.path), os.path.abspath(saved.unverified),
                os.path.abspath(saved.initial_path), os.path.abspath(saved.initial_unverified),
                answer + '.whittled', answer + '.whittled.d', answer + '.unverified', answer + '.unverified.d',
                *place.kept, *place.saved}
        if place.first is not None:
            mine.add(place.first[0])
        if place.taken or place.changed or place.handled:  # said by place
            mine.add(place.path)
        return os.path.normcase(candidate) in {os.path.normcase(p) for p in mine} \
            or siblings.own(candidate)

    watch = Watch([os.getcwd(), os.path.dirname(os.path.abspath(path))], own)
    runner.workspace.put_back += [lambda: [place.put_back()], siblings.remove, watch.finish]
    return watch


def verdict(checked, runner, saved):
    """The line that says whether the answer is verified, and if not, why not."""
    runs = runner.args.runs
    if checked.interrupted:
        return f'not verified: stopped by {runner.why}'
    if checked.budget_exhausted:
        return 'NOT verified: ' + ran_out(checked.budget_exhausted, checked.internal_limit, checked.max_runs,
                                          runner.args, 'shrink the input',
                                          'the input cannot shrink without changing those lines or numbers')
    if checked.disk_error is not None:
        name = os.path.basename(runner.args.inputs[0])
        return (f'NOT verified: whittle could not check whether the command also reads {name} '
                f'from disk ({checked.disk_error})')
    if checked.disk_flaky is not None:
        return (f'NOT verified: the answer failed as the target in {checked.confirmed}/{runs} '
                f'{noun(runs, "run")}, but then ended with {checked.disk_flaky} on an extra check '
                'run, so the failure is flaky (`whittle check` shows how often) or depends on '
                'something outside the input' + checked.late)
    if checked.ignored_input is not None:
        name = os.path.basename(runner.args.inputs[0])
        if uses_stdin(runner):
            if checked.answer:
                return (f"NOT verified: no `{{}}` in the command, so whittle sent candidates on stdin, "
                        f"but putting the answer in place of {name} on disk changed the failure "
                        f"({checked.ignored_input})\n"
                        f"the command reads {name} from disk too, so the answer does not reproduce "
                        f"when used as {name}: if it takes a file path, pass `{{}}`; if it reads "
                        f"{name} by name, use `whittle diff GOOD BAD -- ...` on two folders")
            return (f"NOT verified: no `{{}}` in the command, so whittle sent candidates on stdin, "
                    f"but emptying {name} on disk changed the failure ({checked.ignored_input})\n"
                    f"the command reads {name} from disk instead of stdin: if it takes a file path, "
                    f"pass `{{}}`; if it reads {name} by name, use `whittle diff GOOD BAD -- ...` "
                    'on two folders')
        return (f"NOT verified: the command ignored the candidate passed for `{{}}` and read "
                f"{name} from disk instead (emptying {name} changed the failure to: "
                f"{checked.ignored_input})\nmake the command read `{{}}` instead of {name} by "
                'name, or use `whittle diff GOOD BAD -- ...` on two folders')
    if checked.left:
        return (f'NOT verified: an empty input fails the same way, but only beside what earlier '
                f'runs left in the folder ({checked.left}); remove that and run whittle again to '
                'tell whether the failure depends on the input')
    if checked.verified:
        return f'{checked.label}: fails as the target in {checked.confirmed}/{runs} {noun(runs, "run")}'
    if checked.weak:
        return (f'NOT verified: the answer fails as the target in {runs}/{runs} {noun(runs, "run")}, but it '
                f'{checked.weak}')
    if checked.new:
        return (f'NOT verified: the answer fails as the target in {runs}/{runs} {noun(runs, "run")}, but it '
                f'{checked.new}')
    if checked.other is not None:
        return (f'NOT verified: the answer fails as the target by its fingerprint in {runs}/{runs} '
                f'{noun(runs, "run")}, but {checked.how_it_differs()}')
    if saved.misnamed:
        return (f'NOT verified: the answer fails as the target in {checked.confirmed}/{runs} '
                f'{noun(runs, "run")} as saved, though it does run as the search ran its '
                'candidates: the tool may not run a file of the name it is saved under (not a '
                'flaky failure)')
    return (f'NOT verified: the answer fails as the target in {checked.confirmed}/{runs} {noun(runs, "run")}, '
            'so the failure is flaky (`whittle check` shows how often) or depends on something outside the input'
            + checked.late)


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
    return [([piece], split) for unit, split in zip(units, long)
            for piece in ([unit[i:i + 1] for i in range(len(unit))] if split else [unit])]


def removals_the_tidy_changed(kept):
    """After the search: only the tokens whose removal leaves a dangling comma (which the tidy took away, so the
    removal was tried as `KEEP}`), each to be tried as it is. Other removals were tried already."""
    return [([unit], bool(DANGLING.search(b''.join(kept[max(0, i - 2):i] + kept[i + 1:i + 3]))))
            for i, unit in enumerate(kept)]


def put_back(before):
    """Write a file as it was before whittle: its bytes and its time."""
    path, data, mtime = before
    with contextlib.suppress(OSError):
        write_file(path, data)
        os.utime(path, ns=(mtime, mtime))


def there_before(path):
    """(what to say when the answer replaces it, the file as it is now: see put_back) for a file at `path`: ('', None)
    when there is none, and (said, None) for one that cannot be read."""
    if not path.exists():
        return '', None
    before = None
    with contextlib.suppress(OSError):
        before = (path, path.read_bytes(), os.stat(path).st_mtime_ns)
    return ' (replacing the file that was there)', before


class AnswerFile:
    """Where shrink saves its answer, and what its name says.

    FILE.whittled.EXT (FILE.min.EXT is often a real minified file that must not be overwritten), STEM_whittled.EXT
    beside the original when a tool cannot import the first, or STEM.whittled/FILE when only the original's name lets
    the tool take it (javac, rustc). Each is checked where it is saved, as the user will run it; what a run makes
    beside it stays (see Watch).

    The name says whether the answer is verified, and nothing else does (not `stopped early`: a --max-runs stop can
    still be verified). Every place has its other name for an answer that is not verified, the same with `whittled`
    made `unverified`: FILE.unverified.EXT, STEM_unverified.EXT, STEM.unverified/FILE.

    - While the search runs, each smaller failing case is kept in FILE.unverified.EXT: unchecked, and so named if
      whittle is stopped there (Ctrl-C, a kill).
    - The answer is checked under its `whittled` name, where the user will run it, though it is not verified yet: a
      tool that prints the file name must read it as the original's, and InputScope knows that name only.
    - If a check fails, it leaves the `whittled` name at once before any later run or second search starts; settle()
      keeps it there when verified and moves or writes it to the other name otherwise.

    A file that was in either place before whittle is put back when whittle's own file goes."""

    def __init__(self, path):
        self.stem, ext = os.path.splitext(path)
        self.name = os.path.basename(path)
        self.path = pathlib.Path(f'{self.stem}.whittled{ext}')  # crash.json -> crash.whittled.json
        self.unverified = pathlib.Path(f'{self.stem}.unverified{ext}')  # the same answer, not verified
        self.initial_path, self.initial_unverified = self.path, self.unverified
        self.replaced = ''  # said when a file was where the answer goes
        self.unverified_replaced = ''  # the same for where an answer that is not verified goes
        self.previous = None  # the file that was where the answer goes before whittle (see put_back)
        self.earlier = None  # the same for where an answer that is not verified goes
        self.wrote = False  # whether the answer is saved at `path` for its check
        self.checkpointed = False  # whether a checkpoint was written to the first `unverified`
        self.kept_name = False  # saved under the original's name, in its own folder
        self.alias = None  # as STEM_whittled.EXT: (that stem, the original's), as its output reads
        self.misnamed = False  # it fails as the target run as a candidate, not under its name
        self.error = None  # why no file holds the answer, when none does
        self.error_at = None  # the file that could not be written
        self.discarded = False  # bogus non-answer removed or rolled back because the command read the original from disk
        in_the_way = [file for file in (self.path, self.unverified)
                      if file.exists() and not (file.is_file() and os.access(file, os.W_OK))]
        if in_the_way:  # before the search, not after it: a pipe no one reads (mkfifo) hung whittle at its first save
            raise FileProblem(f'whittle: the answer goes to {self.path}, or to {self.unverified} until it is checked, '
                              f'and {in_the_way[0]} is in the way, which is a folder or read-only, or a pipe or a '
                              'device; move it out of the way')

    def look_before_writing(self):
        """Note the files that are in the two places already: to say that the answer replaces one, and to keep its
        bytes so that the earlier file stays intact when whittle's own goes."""
        self.replaced, self.previous = there_before(self.path)
        self.unverified_replaced, self.earlier = there_before(self.unverified)

    def discard(self):
        """Remove a bogus non-answer file, or restore the earlier file that was there before whittle, and mark the
        answer as not saved."""
        self.discarded = True
        if self.path != self.initial_path:
            with contextlib.suppress(OSError):
                self.path.unlink()
            if self.kept_name:
                with contextlib.suppress(OSError):
                    self.path.parent.rmdir()
        if self.previous is not None:
            put_back(self.previous)
        elif not self.replaced:
            with contextlib.suppress(OSError):
                self.initial_path.unlink()
        self.remove_checkpoint()

    def save(self, data):
        """Write the answer where its check runs it; False, with the reason kept in `error`, when it cannot be
        written."""
        try:
            if self.kept_name:  # leave_whittled_name() may have removed STEM.whittled/ after an earlier failed check
                self.path.parent.mkdir(parents=True, exist_ok=True)
            write_file(self.path, data)
        except OSError as error:
            self.error, self.error_at = error, self.path
            return False
        self.error = self.error_at = None
        self.wrote = True
        return True

    def checkpoint(self, data):
        """Keep a smaller failing case found during the search, in the file for an answer that is not verified: as
        found, unchecked, and where it stays if whittle is stopped."""
        with contextlib.suppress(OSError):  # a locked or unwritable answer file never aborts the search
            write_file(self.initial_unverified, data)
            self.checkpointed = True

    def settle(self, verified, data=None, moved=False):
        """At the end, one file holds the answer where its name says whether it is verified, unless none could be
        written (`error` then says why): `path` is that file. A verified answer stays where it was checked, and the
        checkpoint goes. Any other leaves the `whittled` name for the other one: the file the check ran moves there
        (`moved`), else `data` is written there (the answer could not be saved for its check, or the search was
        stopped before one)."""
        if verified:
            if (not moved or not self.wrote) and data is not None:  # stopped, or left `.whittled.` during check
                self.save(data)
            if self.path != self.initial_path and self.previous is not None:  # moved to another name: the file
                put_back(self.previous)  # that was at FILE.whittled.EXT before whittle comes back
            self.remove_checkpoint()
            return
        final = self.unverified
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
            if moved and self.wrote and self.path.is_file():  # else the check ran none (its move failed): write it
                os.replace(self.path, final)
            else:
                write_file(final, data)
            self.error = self.error_at = None  # a file holds the answer after all, though its other name could not
        except OSError as error:
            if self.error is None:
                self.error, self.error_at = error, final
        self.leave_whittled_name()
        if final != self.initial_unverified:
            self.remove_checkpoint()
        if self.error is None:
            self.path, self.replaced = final, self.unverified_replaced

    def stopped(self):
        """Ctrl-C or a signal past the search, in the check: the file the check ran is not verified, so it takes the
        other name (no file of this run keeps a name that says verified), and a file that was there before comes back.
        Nothing is removed unless the move succeeded."""
        if not self.wrote:
            return
        try:
            self.unverified.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self.path, self.unverified)
        except OSError:
            return
        if self.kept_name:
            with contextlib.suppress(OSError):
                self.path.parent.rmdir()
        if self.previous is not None:
            put_back(self.previous)
        self.wrote = False
        print(f'whittle: the check did not finish; the answer, not verified, is in {self.unverified}', file=sys.stderr)

    def leave_whittled_name(self):
        """No file of this run stays under a name that says verified: the one the check ran (when it did not move),
        and the first one, where the answer later moved to another name and a file had been there."""
        if self.wrote:
            with contextlib.suppress(OSError):
                self.path.unlink()
            if self.kept_name:
                with contextlib.suppress(OSError):
                    self.path.parent.rmdir()
        if self.previous is not None:
            put_back(self.previous)
        self.wrote = False

    def remove_checkpoint(self):
        """The file kept while the search ran goes (the answer has its own name now); a file that was there before
        whittle comes back."""
        if self.checkpointed:
            with contextlib.suppress(OSError):
                self.initial_unverified.unlink()
            self.checkpointed = False
        if self.earlier is not None:
            put_back(self.earlier)
            self.earlier = None

    def run(self, runner, here, data):
        """The saved answer's outcomes in --runs runs, run as the user will run it: where it is
        saved, beside the original (in its own folder once it keeps the original's name), from the
        start folder (`here`). Each run sees what the runs before it left in the folder, as the
        user's repeated runs do, but the answer itself as saved: a command that deletes or rewrites
        what it reads (a formatter) gets it again, as each run of the original does; after the last
        the file holds `data`."""
        def as_saved():
            with contextlib.suppress(OSError):
                if not self.path.is_file() or self.path.read_bytes() != data:
                    write_file(self.path, data)

        def one(_):  # (a command that changes what it reads runs one at a time: see first_ran)
            as_saved()
            return here(str(self.path), self.alias)
        ended = [outcome for outcome, _ in runner.repeat(one, self.path)]
        as_saved()
        return ended

    def move_to_sibling_name(self, data, as_long=False):
        """Save the answer as STEM_whittled.EXT beside the original instead, before a test-name
        ending (`x_whittled_test.py` for `x_test.py`, `calc_whittled.test.js` for
        `calc.test.js`), when candidates ran beside the original under such names or the name is
        a test file's: a test runner imports `test_x.whittled.py` as a package `test_x`, finds
        only names with its ending (jest's *.test.js), and in a folder of its own the answer
        loses the conftest.py beside the original. One name per input: a file of that name (an
        earlier whittle's answer) is replaced, as FILE.whittled.EXT is. The answer file whittle
        moves from goes unless it was there before whittle. False when it cannot be written."""
        stem, ext = os.path.splitext(self.name)
        end = test_end(stem)

        def named(word):  # a sibling's stem: whittle's word in the original's, before a test-name ending
            return f'{stem[:len(stem) - len(end)]}_{word}{end}'
        new, twin = named('whittled'), named('unverified')
        if as_long:  # as long as the original's name: a runner cuts long report lines to fit. No room for the word in the
            new, twin = same_length(stem, 'wd'), f'{stem}_unverified'  # other name, which nothing runs: it is added
        path = pathlib.Path(os.path.dirname(self.stem) or '.', f'{new}{ext}')
        if not new or (path.exists() and not path.is_file()):
            return False
        again = path == self.path  # a later check of an answer saved under this name already
        replaced = self.replaced if again else \
            ' (replacing the file that was there)' if path.exists() else ''
        try:
            write_file(path, data)
        except OSError:
            return False
        if not self.replaced and not again:
            with contextlib.suppress(OSError):
                self.path.unlink()
        self.path, self.replaced, self.alias, self.wrote = path, replaced, (new, stem), True
        self.unverified = path.with_name(f'{twin}{ext}')
        self.unverified_replaced = ' (replacing the file that was there)' if self.unverified.exists() else ''
        return True

    def move_to_original_name(self, data):
        """Save the answer as STEM.whittled/FILE instead (STEM.whittled.d/FILE when a file has that folder's name),
        and remove FILE.whittled.EXT unless a file was there before whittle. False, with the reason kept in `error`,
        when it cannot be written there."""
        if not self.replaced:
            with contextlib.suppress(OSError):
                self.path.unlink()
        self.alias = None

        def folder_of(word):  # STEM.word, or STEM.word.d when a file has the folder's name
            folder = pathlib.Path(f'{self.stem}.{word}')
            return pathlib.Path(f'{self.stem}.{word}.d') if folder.exists() and not folder.is_dir() else folder
        path = folder_of('whittled') / self.name
        replaced = ' (replacing the file that was there)' if path.exists() else ''
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_file(path, data)
        except OSError as error:
            self.error, self.error_at = error, path
            return False
        self.path, self.replaced, self.kept_name, self.wrote = path, replaced, True, True
        self.unverified = folder_of('unverified') / self.name
        self.unverified_replaced = ' (replacing the file that was there)' if self.unverified.exists() else ''
        return True

    def where(self):
        """Where the answer went, for the report."""
        if self.error or self.discarded:
            return '; not saved'
        test = ' (named like a test file: a test runner run on this folder collects it too)' \
            if TEST_FILE.fullmatch(self.path.name) else ''
        kept = ' (kept original name)' if self.kept_name else ''
        return f'; saved to {self.path}{kept}{self.replaced}{test}'
