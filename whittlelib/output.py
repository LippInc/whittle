"""What one run's output says went wrong, read as raw lines: the last exception chain (Python's tracebacks, or errors
printed above their frames in JavaScript, Java, C#, Ruby, Elixir), else a compiler's first error, else the line that
looks most like an error. fingerprint.py turns these lines into the fingerprints that are compared."""
import bisect
import collections
import os
import re
from typing import NamedTuple

from .text import indent
from .masking import mask


NAME = r'[A-Z]\w*(?:Error|Exception|Exit|Interrupt|Failure|Fault)'  # a usual exception name, looked for on any line
EXCEPTION = re.compile(rf'\b{NAME}\b')
SAID = re.compile(rf'(?:(?:^E\s+|^\*\*\s+\()(?:\w+\.)*(?P<any>[A-Z]\w*)|(?<![\w.])(?:\w+\.)*(?P<usual>{NAME}))'
                  r'(?:: |\) )(?P<said>.*\S)', re.M)  # `Name: message` in a line (PHP's `Uncaught X: ...`),
#   Elixir's `** (Name) message` (any name), and in pytest's `E   pkg.Name: message` lines a name of any form. The
#   message ends at the line's last non-blank (`.+?\s*$` rescanned the blanks at every step: 130,000 spaces took 80 s)
NAMED = re.compile(r'(?<![\w$.])(?:[\w$]+\.)*((?:(?<=\.)[a-z]|[A-Z_$])[\w$]*(?: \[[\w.-]+\])?):(?=\s|$)'
                   r'|^\*\*\s+\((?:[\w.]+\.)*([A-Z]\w*)\)(?=\s|$)')  # `pkg.Name [CODE]: ` or Elixir `** (Name)`
#   a name in lower case only after its module (`struct.error: ...`, not `Caused by: ...`)
PY_FRAME = re.compile(r'File "[^"]*", line \d+, in (\S+)')  # Python prints the innermost frame last
PY_FRAME_LOC = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
AT_FRAME = re.compile(r'^\s+at (?:async )?([\w.$<>]+)[ (]', re.M)  # JavaScript and Java print it first
AT_FRAME_LOC = re.compile(  # the same frames with their place, in one of four forms:
    r'^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?(?P<func>[\w.$<>]+)(?: \[as [^\]]+\])? ?'  # `at f (x.js:3:9)`
    r'\((?P<file>[^()\n]+?):(?P<line>\d+)(?::\d+)?\)'
    r'|^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?(?P<placeless>[\w.$<>]+)(?: \[as [^\]]+\])? ?\((?:[^():\n]+)\)'  # `(<anonymous>)`
    r'|^\s+at (?P<cs_func>[\w.$<>`+]+)(?:\([^)\n]*\))? in (?P<cs_file>[^\n]+):line (?P<cs_line>\d+)'  # C#
    r'|^\s+at (?P<only_file>[^\s():\n][^()\n]*?):(?P<only_line>\d+)(?::\d+)?\s*$',  # `at x.js:3:9`, no function
    re.M,
)
ELIXIR_FRAME = r'(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+\S'
EX_FRAME = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+([A-Z][\w.]*/\d+)', re.M)
EX_FRAME_LOC = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?([^\s:()]+\.[A-Za-z]\w*):(\d+):\s+([A-Z][\w.]*/\d+|\(file\))', re.M)
RUBY_FRAME_LOC = re.compile(r'^\s*(?:from )?([^\s:\n][^:\n]*):(\d+):in [`\']([^\'\n]+)\'', re.M)
GO_FRAME_LOC = re.compile(r'^\t([^\s:\n][^:\n]*\.go):(\d+)', re.M)
# a named thread or not, with its id or not, a drive or not
RUST_PANIC_LOC = re.compile(r"^thread '[^']+'(?:\s+\(\d+\))? panicked at "
                            r"((?:[A-Za-z]:)?[^\s:\n][^:\n]*):(\d+)(?::\d+)?:", re.M)
# RUST_BACKTRACE=1: numbered frames, not errors
RUST_BACKTRACE = re.compile(r'^stack backtrace:\s*$', re.M)
# `5: app::f` `at x.rs:30`
RUST_FRAME = re.compile(r'^\s*\d+: (\S.*)\n\s+at ((?:[A-Za-z]:)?[^\n:]+):(\d+)', re.M)
RUST_RUNTIME = re.compile(r'^(?:<|enum2\$<|)(?:std|core|alloc|panic_\w+)::|^__rust|^rust_'
                          r'|[/\\](?:rustc|\.cargo)[/\\]')  # Rust's library: a function or a path
PYTEST_LOC = re.compile(r'^([^\s:\n][^:\n]*\.py):(\d+): (?:in (\S+)|[A-Z]\w*)', re.M)
FRAME_LINE = re.compile(rf'\s+(?:at (?:(?:async|new) )?[^\s()]+(?: \[as \S+\])? ?\(|at \S+:\d|from \S+:\d+:in |{ELIXIR_FRAME})')  # a
#   frame printed under its error (JavaScript, Java, C#: `at f (x.js:3:9)`, `at A.f(A.java:3)`, `at x.js:3:9`; Ruby:
#   `from x.rb:3:in`; Elixir: `balances.exs:8: Mod.fun/1`; not a source line `at = f(x)`)
BETWEEN_FRAMES = re.compile(r'\s+(?:\.\.\. |--- )')  # Java's `... 3 more`, Node's `... 5 lines matching ...`, C#'s
#   `--- End of inner exception ...`: part of a stack only right under a frame (a log's `  --- checking ---` is not)
CAUSE_MARK = re.compile(r'\s*(?:Caused by:|\[cause\]:|Suppressed:)')  # Java's and Node's causes, printed after the error
TRACEBACK = 'Traceback (most recent call last):'
# a thread's or a task's traceback, printed before the program's own: its error is part of the
# failure (a worker's KeyError under `RuntimeError: N workers failed`)
THREAD_HOOK = re.compile(r'(?:Exception in thread .*|Exception ignored in thread .*'
                         r'|Task exception was never retrieved|future: <Task .*)$')
CHAINED = re.compile(r'^(?:The above exception was the direct cause of the following exception|During handling of the '
                     r'above exception, another exception occurred):$', re.M)  # Python's line between two tracebacks
# pytest's (`x.py::t`) and unittest's (`t (mod.T)`) summary lines; not `FAILED (failures=1)`, nor a
# script's `ERROR: Failed to ...`
FAILED_TEST = re.compile(r'^(?:FAILED|ERROR|FAIL:|ERROR:)\s+(?!\()(\S*(?:::|\.py)\S*|\S+(?= \())',
                         re.M)
ERRORISH = re.compile(r'error|exception|panic|fatal|assert|abort|fail', re.I)
SUMMARY = re.compile(
    r'(?<![\d:.])\d+\s+(?:\w+\s+)?(?:error|fail|problem)'
    r'|(?:errors|failures|failed)\s*[=:]\s*\d'
    r'|^\s*error:\s+test failed\b'
    r'|^\s*(?:build|tests?|check|run|command|suite)\s+failed\b(?:\s+in\b|\s+with\b|\s*$)',
    re.I,
)  # a count of errors (`1 error generated.`, `Found 2 errors`) or runner summary (`error: test failed`), not a place (`21:1  error  eval ...`)
DIAGNOSTIC = re.compile(
    r'^(?:(?:(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:\s+((?:fatal )?error(?:\[[\w-]+\])?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?\s+-\s+(error(?:\s+[\w-]+)?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*\(\d+(?:,\d+)?\):\s+((?:fatal )?error(?:\s+[\w-]+)?)'
    r'|((?:fatal )?error(?:\[[\w-]+\])?)):'
    r'|\s+\d+:\d+\s+(error))\s+(\S(?:.*\S)?)',
    re.M,
)  # gcc, clang, mypy, javac (`file:line[:col]: [fatal ]error: msg`), tsc (`file:line:col - error TS...: msg`, `file(l,c): error TS...: msg`),
#    csc/MSBuild (`file(l,c): error CS...: msg`), rustc/cargo (`error[E0308]: msg`, plain `error: msg`), ESLint (`  2:1  error  msg`).
#    The message ends at its last non-blank (`(\S.*?)\s*$` took 75 s on 130,000 spaces)
# ghc's `x.hs:18:27: error:` with its message on the indented lines under it
HEADER = re.compile(r'(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:'
                    r'\s+((?:fatal )?error):\s*$')
# a driver's or a script's own line over the error (make, ninja, npm, gradle, maven, perl -c,
# `failed to ...`)
WRAPPER = re.compile(
    r'^\s*(?:g?make(?:\[\d+\])?: \*\*\*|ninja: build stopped|npm (?:ERR!|error)'
    r'|(?:yarn|pnpm)\b.*\b(?:failed|ERR)|(?:error )?Command failed|FAILURE: Build failed'
    r'|BUILD FAILED|\[ERROR\] Failed to execute goal)'
    r'|had compilation errors|\bfailed to\b|exited with (?:code|status)|non-zero exit',
    re.I,
)
# perl's place after its message: an error, whatever its words
PERL_AT = re.compile(r' at \S+ line \d+[.,]')
LINT_LINE = re.compile(r'\s+\d+:\d+\s+(?:error|warning)\s')  # next ESLint entry ends notes() under an error
LOCATED = re.compile(r'(?:[A-Za-z]:[\\/])?[^\s:][^:]*:\d+(?::\d+)?:\s*\w+:\s+\S')  # `file:line[:col]: kind: message`
SOURCE_LINE = re.compile(r'\s*\d+\s*\|')  # a compiler's copy of the source line under its error: `12 |   let x = 3.14;`
GUTTER = re.compile(r'\s*\|[\s^~-]*')  # the marker line under that (`   |   ^^^^ expected i32`): the label after it stays
COLOUR = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')  # terminal colours, titles, links


MESSAGE_TAIL = 4000  # characters of a message taken past a blank line: more than strict() keeps (2,000)
RULE = re.compile(r'\s*[-=_*#~]{3,}')  # a test runner's rule or heading (`------`, `==== short test summary info ====`)
TEST_LINE = re.compile(r'(?:FAILED|ERROR)\s+\S*::|(?:FAIL|ERROR): \S+ \(')  # pytest's and unittest's lines per test


ERROR_NAME = re.compile(rf'(?:{NAME}|Error|Exception)(?: \[[\w.-]+\])?')  # `TypeError`, `Error`, `AssertionError [E]`
RUBY_HEAD = re.compile(r":in [`'][^'\n]*': .*\((?:[A-Z]\w*::)*[A-Z]\w*\)\s*$")  # x.rb:2:in 'f': message (RuntimeError)
MARKER = re.compile(r'\s*[\^~]+\s*')  # Node's ^ under the source line it copies, above the error
# Python's ExceptionGroup
GROUP = re.compile(r'\s*\+ Exception Group Traceback \(most recent call last\):\s*$')
# `| ValueError: x`, not `|   File ...` under it
GROUP_MEMBER = re.compile(r'\s*\| (?! )(?!Traceback \()\S')
# Node's AggregateError lists its errors under this
AGGREGATE_ERRORS = re.compile(r'\s*\[errors\]: \[\s*$')
# `[AggregateError: All promises were rejected] {` around it
AGGREGATE_HEAD = re.compile(r'^\[|\]?\s*\{\s*$')


GRIND_PREFIX = re.compile(r'(?:==|--|\*\*)\d+(?:==|--|\*\*) ?')  # valgrind's prefix: its process id
# memcheck's errors
MEMCHECK = re.compile(r'\s*(?:Invalid (?:read|write|free|size|alignment)|Conditional jump'
                      r'|Use of uninitiali[sz]ed|Syscall param|Mismatched free'
                      r'|Source and destination overlap|Process terminating'
                      r'|\S+ bytes in \S+ blocks are (?:definitely|possibly) lost)')
# `at 0x1: f (x.c:24)`
GRIND_FRAME = re.compile(r'\s+(?:at|by) 0x[0-9A-Fa-f]+: (\S+) \(([^()\s]+):(\d+)\)')
# times a frame recurs in one stack before the stack is read as a recursion (see recursing)
RECURSION = 5
ABSOLUTE = re.compile(r'^[A-Za-z]:[\\/]|^/')  # an absolute path on Windows or POSIX, read on either
LONG_WORD = re.compile(r'[^\W\d_]{3,}')  # a word of three letters or more
PYTEST_E = re.compile(r'E(?:\s|$)')  # pytest's lines of an exception, `E` alone on a blank one
RUNTIME_PATH = re.compile(  # a frame in a language's runtime, standard library or installed packages
    r'(?:^node:|^internal/|[/\\](?:node_modules|site-packages|dist-packages|lib[/\\]python[\d.]*|lib[/\\]ruby|gems)[/\\]'
    r'|[/\\]Lib[/\\]|<frozen )',
    re.I,
)
RUNTIME_FUNC = re.compile(r'^(?:java\.|javax\.|sun\.|jdk\.|System\.|Microsoft\.)')


class Failure(NamedTuple):
    """What a run's output says went wrong, as raw lines. `form` says how it was read: 'exception' (`said`, the
    statement lines of the error; `causes`, those of the errors it was raised from, outermost first; `frames`, its
    innermost function and where it was; `tests`, the FAILED/ERROR lines of a test summary), 'diagnostic' (a
    compiler's first error and its notes), 'tests' (`said` is [(test name, its Failure or None)];
    `tests`, the name of the test the runner reported first), or for output with neither: 'line'
    (the line that looks most like an error), 'summary' (only a count or a bare error line),
    'last' (no line looked like an error: the last one), 'code' (no output at all)."""
    said: list
    causes: list
    frames: list
    tests: list
    form: str


def forms(path):
    """A path as given and with its links resolved: a program names its own file by the resolved path (macOS: the temp
    folder /var/... is /private/var/...; a project reached through a link)."""
    return {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}


class InputScope:
    """Which file paths belong to the input being changed during a search (their line numbers move as the input
    shrinks or diffs and stay masked); stack frames in any other file belong to the fixed program under test and keep
    their line numbers."""

    def __init__(self, temp, paths=(), names=(), relative_is_input=False):
        self.temp = os.path.normcase(os.path.abspath(temp))
        self.roots = forms(temp)
        self.paths = {form for p in paths if p for form in forms(p)}
        self.names = {os.path.normcase(n) for n in names if n}
        self.relative_is_input = relative_is_input

    def add_path(self, path):
        if path:
            self.paths |= forms(path)
            self.names.add(os.path.normcase(os.path.basename(path)))

    def is_input(self, file_path):
        if not file_path:
            return True
        path = file_path.strip()
        if not path or path.startswith('<') or path in ('[eval]', '(file)', '(eval)', '-e', 'stdin'):
            return True
        is_abs = os.path.isabs(path) or bool(ABSOLUTE.match(path))
        if self.relative_is_input and not is_abs:
            return True
        norm = os.path.normcase(os.path.abspath(path)) if is_abs else None
        if norm:
            for root in self.roots:
                try:
                    if os.path.commonpath([root, norm]) == root:
                        return True
                except ValueError:
                    pass
            if norm in self.paths:
                return True
        base = os.path.normcase(os.path.basename(path.replace('\\', '/')))
        if base in self.names and (not is_abs or (norm and norm in self.paths)):
            return True
        return False


def base_of(file_path):
    """Display filename for a stack frame location (basename only, so directory changes never split a failure)."""
    return os.path.basename(file_path.strip().replace('\\', '/')) or file_path.strip()


def is_runtime_frame(func, file_path):
    """Is this frame inside a language standard library / runtime / third-party package, so its caller in user code
    should also be recorded?"""
    return bool((file_path and RUNTIME_PATH.search(file_path)) or (func and RUNTIME_FUNC.match(func)))


def at_frames_with_loc(text):
    """Extract JS/Java/C# `at ...` stack frames as [(func, file_path, line), ...] in innermost-first order."""
    out = []
    for frame in AT_FRAME_LOC.finditer(text):
        if frame['func']:
            out.append((frame['func'], frame['file'], frame['line']))
        elif frame['placeless']:
            out.append((frame['placeless'], None, None))
        elif frame['cs_func']:
            out.append((frame['cs_func'], frame['cs_file'], frame['cs_line']))
        elif frame['only_file']:
            out.append((None, frame['only_file'], frame['only_line']))
    return out


def extract_frames(text, inputs=None):
    """Innermost stack frame (function name, and when `inputs` is given, `file:line` for frames outside the input).
    When the innermost frame has no file (`JSON.parse (<anonymous>)`) or is inside stdlib/packages (`json/decoder.py`),
    also record the innermost user-program frame's `file:line` so two calls from different lines stay distinct."""
    if inputs is None:
        return PY_FRAME.findall(text)[-1:] or AT_FRAME.findall(text)[:1] or EX_FRAME.findall(text)[:1]
    python = [(func, path, line) for path, line, func in reversed(PY_FRAME_LOC.findall(text))]
    all_frames = (python or at_frames_with_loc(text)
                  or [(func, path, line) for path, line, func in EX_FRAME_LOC.findall(text)]
                  or [(func, path, line) for path, line, func in RUBY_FRAME_LOC.findall(text)]
                  or [(None, path, line) for path, line in GO_FRAME_LOC.findall(text)])
    if not all_frames:
        pytest_frames = PYTEST_LOC.findall(text)
        if pytest_frames:
            path, line, func = pytest_frames[-1]
            all_frames = [(func or None, path, line)]
    if not all_frames:
        return []
    all_frames = recursing(all_frames) or all_frames
    first_func, first_file, first_line = all_frames[0]
    locs = []
    if first_file and first_line and not inputs.is_input(first_file):
        locs.append(f'{base_of(first_file)}:{first_line}')
    if not first_file or is_runtime_frame(first_func, first_file):
        for func, path, line in all_frames[1:]:
            if path and line and not is_runtime_frame(func, path):
                if not inputs.is_input(path):
                    loc = f'{base_of(path)}:{line}'
                    if loc not in locs:
                        locs.append(loc)
                break
    if first_func:
        return [f'{first_func} ({", ".join(locs)})' if locs else first_func]
    return [locs[0]] if locs else []


def recursing(frames):
    """A stack cut deep inside a recursion (a frame RECURSION times or more, the frames recurring
    that often half the stack or more): the stack from its recursing frame on, the same however deep
    the cut fell (Java's StackOverflowError ends in HashMap.getNode one run, in the recursing method
    the next); of frames recurring together, the first by name. None when there is none."""
    counts = collections.Counter(frames)
    most = counts.most_common(1)[0][1]
    loop = [frame for frame, count in counts.items() if 2 * count >= most]
    if most < RECURSION or 2 * sum(counts[frame] for frame in loop) < len(frames):
        return None
    first = min(loop, key=lambda frame: tuple(part or '' for part in frame))
    return frames[frames.index(first):]


def pytest_e_block(lines):
    """Last contiguous block of pytest `E   ...` lines (e.g. `E   assert 6765 == 100`), stripped of the `E` prefix."""
    e_blocks, current = [], []
    for line in lines:
        if PYTEST_E.match(line):
            current.append(line[1:].strip())
        elif current:
            e_blocks.append([e_line for e_line in current if e_line])
            current = []
    if current:
        e_blocks.append([e_line for e_line in current if e_line])
    return e_blocks[-1] if e_blocks else []


def single_failure(text, inputs=None):
    """Parse one failure (a whole non-runner run, or one failing test's body)."""
    panic = RUST_PANIC_LOC.search(text)
    trace = panic and RUST_BACKTRACE.search(text, panic.end())
    # read the panic alone: its backtrace's `at x.rs:30` lines read as frames under errors `8: f`
    if trace:
        text, trace = text[:trace.start()], text[trace.end():]
    lines = text.split('\n')
    grind = memcheck(lines, inputs)
    if grind:
        return grind
    frames = extract_frames(text, inputs)
    tests = sorted(set(FAILED_TEST.findall(text)))
    chain = python_chain(lines) or stacked_chain(lines)
    if not chain:  # no traceback: the last `Name: message`, else pytest E assert lines, else the last name alone
        messages = list(SAID.finditer(text))
        # those at a line's start: pytest's E line, not its summary's `FAILED x.py::t - Name: message`
        first = [m for m in messages if m.start() == 0 or text[m.start() - 1] == '\n']
        if messages:
            chain = [said_lines(text, lines, first, (first or messages)[-1])]
        else:
            e_lines = pytest_e_block(lines)
            exc = EXCEPTION.findall(text)[-1:]
            if e_lines:
                chain = [[f'{exc[0]}: {e_lines[0]}'] + e_lines[1:]] if exc else [e_lines]
            else:
                chain = [exc]
    said, causes = (aggregate(lines) or chain[0]), chain[1:]
    # where a Rust panic happened
    place = panic_place(text, trace, inputs) if panic and inputs is not None else []
    if said or frames or tests:
        return Failure(said, causes, frames or place, tests, 'exception')
    for i, line in enumerate(lines):
        diag = DIAGNOSTIC.match(line)
        if diag and not SUMMARY.search(line):
            kind = diag[1] or diag[2] or diag[3] or diag[4] or diag[5]
            return Failure([f'{kind}: {diag[6]}'] + notes(lines[i + 1:]), [], [], [], 'diagnostic')
        header = HEADER.match(line)
        if header and notes(lines[i + 1:]):  # the first error, though its message is under it
            said = [f'{header[1]}: ' + ' '.join(notes(lines[i + 1:]))]
            return Failure(said, [], [], [], 'diagnostic')
    said, form = error_lines(lines)
    return Failure(said, [], place, [], form)


def memcheck(lines, inputs):
    """Valgrind's report, under its run-varying `==PID==` prefix: its first error (`Invalid read of
    size 4`, `Conditional jump or move depends on uninitialised value(s)`, `Invalid free()`) in its
    innermost frame that has a place (`get_cell (prog.c:24)`; the place kept outside the input), as
    a Failure; None for other output."""
    plain = [GRIND_PREFIX.sub('', line, 1) for line in lines if GRIND_PREFIX.match(line)]
    for i, line in enumerate(plain):
        if MEMCHECK.match(line):
            under = [GRIND_FRAME.match(frame) for frame in plain[i + 1:i + 30]]
            places = [frame.groups() for frame in under if frame]
            frames = [f'{func} ({base_of(path)}:{number})'
                      if inputs and not inputs.is_input(path) else func
                      for func, path, number in places[:1]]
            return Failure([line.strip()], [], frames, [], 'exception')
    return None


def panic_place(text, trace, inputs):
    """Where a Rust panic happened, when that is in the program (not the input): [`file:line`], else
    []. The panic's own place, unless it is in Rust's library (std, core, a crate under .cargo):
    then the program's innermost frame of its backtrace (`trace`), if it was printed."""
    panics = RUST_PANIC_LOC.findall(text)
    places = [(path, line) for path, line in panics[-1:] if not RUST_RUNTIME.search(path)]
    if not places and trace:
        places = [(path, line) for func, path, line in RUST_FRAME.findall(trace)
                  if not RUST_RUNTIME.search(func) and not RUST_RUNTIME.search(path)][:1]
    return [f'{base_of(path)}:{line}' for path, line in places if not inputs.is_input(path)]


def aggregate(lines):
    """An error made of others, as one statement: its own line, then the first line of each inner
    error, each once, in order of their masked text, so an answer that loses one or gains one fails
    another way (keeping 1 of 3 was "verified"): Python's ExceptionGroup (`+-+---- 1 ----`, nested
    groups too) and Node's AggregateError (`[errors]: [`). None when there is none."""
    inner = []
    for i, line in enumerate(lines):
        # each `| Name: message` at the margin of its block; frames are indented under it
        if GROUP.match(line):
            inner = [line.split('|', 1)[1].strip() for line in lines[i + 1:]
                     if GROUP_MEMBER.match(line)]
            inner = [line for line in inner if not CHAINED.match(line)]
            break
        if AGGREGATE_ERRORS.match(line):
            depth = indent(line) + 2
            for below in lines[i + 1:]:
                if below.strip() and indent(below) < depth:
                    break
                if indent(below) == depth and names_error(below.strip()):
                    inner.append(below.strip())
            inner.insert(0, AGGREGATE_HEAD.sub('', lines[i - 1].strip()) if i else 'AggregateError')
            break
    if len(inner) < 2:
        return None
    each = {}
    for line in inner[1:]:
        each.setdefault(mask(line), line)
    return inner[:1] + [each[key] for key in sorted(each)]


def said_lines(text, lines, first, said):
    """A `Name: message` found with no traceback (`said`, a SAID match in `text`; `first`: those at a line's start),
    with the lines of its message after it. In pytest's `E` lines, the block's first `Name: ` and every E line under
    it: a message over a blank line (`E` alone) or under a line of its own; before PHP's `Stack trace:`, the lines up
    to it (`Uncaught Exception: a`, a blank line, `b in /x.php:3`). With the first line alone, two errors that differ
    below it would be one."""
    starts = [0] + [m.end() for m in re.finditer('\n', text)]
    at = bisect.bisect_right(starts, said.start()) - 1
    if PYTEST_E.match(lines[at]):
        top = bottom = at
        while top and PYTEST_E.match(lines[top - 1]):
            top -= 1
        while bottom + 1 < len(lines) and PYTEST_E.match(lines[bottom + 1]):
            bottom += 1
        said = next((m for m in first if top <= bisect.bisect_right(starts, m.start()) - 1 <= at), said)
        at = bisect.bisect_right(starts, said.start()) - 1
        more = [line[1:] for line in lines[at + 1:bottom + 1]]
    else:
        end = next((n for n in range(at + 1, min(len(lines), at + 50)) if lines[n].strip() == 'Stack trace:'), at + 1)
        more = lines[at + 1:end]
    return [f"{said['any'] or said['usual']}: {said['said']}"] + more


def python_chain(lines):
    """Python's last chain of tracebacks, outermost exception first: [statement lines, ...]. An exception is the
    first line at the margin after its traceback's indented frames, and the lines of its message after it: indented
    ones, a line after one ending in a colon, or a line heading indented ones (pydantic's field name). A line at the
    margin right under it is what the program printed next (an atexit handler's `cleanup: released lock of job kbcebq`,
    make's `*** Error 1`): taken in, a random word there made a stable failure look flaky. A blank line inside the
    message is different: the program's own output does not begin so, a message may (`Invalid configuration`, a blank
    line, `port: must be positive`), so all that follows a blank line is the message's, in any wording, up to the next
    traceback, a test runner's rule or heading (`-----`, `==== short test summary info ====`) or FAILED line, or
    MESSAGE_TAIL characters. Taken only when indented or under a colon, two bugs that differ below the blank line read
    as one (a shrink answered 0 bytes failing with another reason, "verified"); taking in too much can only make
    whittle stricter. A traceback after Python's chain line (`The above exception was...`) goes on the chain
    before it."""
    chains, linked, i, hooked = [], False, 0, []
    while i < len(lines):
        if lines[i].rstrip() != TRACEBACK:
            linked = linked or bool(CHAINED.match(lines[i]))
            i += 1
            continue
        above = [line for line in lines[max(0, i - 3):i] if line.strip()][-2:]
        hook = any(THREAD_HOOK.match(line) for line in above)
        i += 1
        while i < len(lines) and lines[i][:1].isspace():  # frames, the source lines under them, ^^^ markers
            i += 1
        start = i
        while i < len(lines):
            if lines[i].strip():
                if lines[i].rstrip() == TRACEBACK:
                    break
                if i > start and not (lines[i][:1].isspace() or lines[i - 1].rstrip().endswith(':')
                                      or i + 1 < len(lines) and lines[i + 1][:1].isspace() and lines[i + 1].strip()):
                    break
                i += 1
            elif i > start:  # a blank line inside the message: the rest is the message's, up to what ends it
                size = 0
                while i < len(lines) and size <= MESSAGE_TAIL and not (lines[i].strip() and after_message(lines[i])):
                    size += len(lines[i])
                    i += 1
                break
            else:
                break
        if linked and chains:
            chains[-1].insert(0, lines[start:i])
        else:
            chains.append([lines[start:i]])
            hooked.append(hook)
        linked = False
    if not chains:
        return []
    # a thread's error is a cause
    return chains[-1] + [chain[0] for chain, hook in zip(chains[:-1], hooked) if hook]


def after_message(line):
    """Does this line begin what comes after an exception's message, not more of it: a new traceback, Python's chain
    line, a test runner's rule, heading or FAILED/ERROR line (not a message's own `ERROR in field port`)?"""
    return line.rstrip() == TRACEBACK or bool(CHAINED.match(line) or TEST_LINE.match(line) or RULE.match(line))


def stacked_chain(lines):
    """Errors printed above their frames (JavaScript, Java, C#, Ruby), outermost first: [statement lines, ...].
    A statement is the lines just above a block of frames, back to a blank line or another frame, from its first
    line that names something (`Name: `), so log lines printed just before it stay out. The last one not marked
    as a cause (`Caused by:`, Node's `[cause]:`) is the failure; the cause blocks after it are its causes. A block
    starts at a frame: an indented `... done` or `--- checking ---` in a log read as one, so the log line above it was
    taken for the error, and the real one below was never looked at."""
    stack = []  # is each line part of a stack: a frame, or a line between frames right under one
    for i, line in enumerate(lines):
        stack.append(bool(FRAME_LINE.match(line) or i and stack[i - 1] and BETWEEN_FRAMES.match(line)))
    statements = []
    for i in range(1, len(lines)):
        if stack[i] and not stack[i - 1]:
            start = i
            while start and lines[start - 1].strip() and not stack[start - 1]:
                start -= 1
            statement = lines[start:i]
            named_at = [n for n, line in enumerate(statement) if NAMED.search(line)]
            first = named_at[0] if named_at else 0
            if not (named_at and names_error(statement[first])):  # the message may begin above a blank line
                above = head_above(lines, stack, start)
                if above is not None:
                    head, names_an_error = above
                    if names_an_error or not named_at:
                        statement, first = lines[head:i], 0
            if statement:
                statements.append(statement[first:])
    errors = [n for n, statement in enumerate(statements) if not CAUSE_MARK.match(statement[0])]
    return statements[errors[-1]:] if errors else []


def names_error(line):
    """Does this line begin an error's message by its name: `Name: ` with an error's name (`TypeError: `, Java's
    `java.lang.IllegalStateException: `), Elixir's `** (Name)`, Ruby's `x.rb:2:in 'f': message (Name)`?"""
    named = NAMED.search(line)
    return bool(named and (named[2] or ERROR_NAME.fullmatch(named[1])) or RUBY_HEAD.search(line))


def head_above(lines, stack, start):
    """Where the message of an error printed above its frames begins, when the lines next to the frames (from `start`)
    name no error: in one of the 3 paragraphs above them, across blank lines (`Error: Invalid configuration`, a blank
    line, `port: must be positive`, then the frames), not past another stack or Node's copy of the source line.
    (its line, whether it names an error): the nearest that names an error, else the nearest `Name: `; None if none.
    Without it the paragraph next to the frames was the whole message, and two errors that differ above a blank line
    were one."""
    nearest = None
    for _ in range(3):
        end = start
        while start and not lines[start - 1].strip():
            start -= 1
        if start == end or not start or stack[start - 1] or MARKER.fullmatch(lines[start - 1]):
            break
        end = start
        while start and lines[start - 1].strip() and not stack[start - 1]:
            start -= 1
        if start and stack[start - 1]:  # the end of an earlier stack
            break
        for n in range(start, end):
            if names_error(lines[n]):
                return n, True
            if nearest is None and NAMED.search(lines[n]):
                nearest = n, False
    return nearest


def notes(lines):
    """What a compiler prints under its error to say more (rustc's `^^^^ expected i32, found ...`, `= note: ...`), up to
    the first line at the margin or the next diagnostic/linter entry. The source line it copies and its `-->` location
    change as the input shrinks, so they are left out."""
    said = []
    for line in lines:
        if not (line[:1].isspace() or SOURCE_LINE.match(line)) or DIAGNOSTIC.match(line) or LINT_LINE.match(line):
            break
        if SOURCE_LINE.match(line) or line.lstrip().startswith('-->'):
            continue
        gutter = GUTTER.match(line)
        note = line[gutter.end():] if gutter else line
        if note.strip():
            said.append(note.strip())
    return said


def error_lines(lines):
    """For output with no exception and no compiler diagnostic: (lines, kind) where `kind` is `'line'` for a telling
    error line or localized diagnostic, `'code'` for `(no output)`, `'summary'` for only a count/bare error line, or
    `'last'` when whittle read no error-looking line at all and fell back to the last line."""
    lines = [line.rstrip() for line in lines]
    written = [i for i, line in enumerate(lines) if line.strip()]
    if not written:
        return ['(no output)'], 'code'
    masked = {i: mask(lines[i]) for i in written if ERRORISH.search(lines[i])}  # once per line: mask is the slow part
    erring = [i for i in masked if ERRORISH.search(masked[i])]
    telling = [i for i in erring if not SUMMARY.search(lines[i]) and not says_only_error(masked[i])]
    # a driver's line over the errors is none: the first of them is the error (perl -c: `Global
    # symbol ... at x.pl line 21.`)
    real = [i for i in telling if not WRAPPER.search(lines[i])]
    if len(real) < len(telling):
        perl = [i for i in written if PERL_AT.search(lines[i]) and not WRAPPER.search(lines[i])]
        real = sorted(real + perl)[:1]
    located = [i for i in written if LOCATED.match(lines[i])][:1]
    at = (real or telling or erring or located or written)[-1]
    kind = 'line' if (telling or located) else 'summary' if erring else 'last'
    end = at + 1
    goes_on = lines[at].endswith(':')
    while end < len(lines) and lines[end].strip() and (goes_on or indent(lines[end]) > indent(lines[at])):
        end += 1
    return lines[at:end], kind


def says_only_error(line):
    """Does an error-looking line say only that (`==N==ABORTING`, `FAILED`), with no other word of three letters or
    more?"""
    return all(ERRORISH.search(word) for word in LONG_WORD.findall(line))
