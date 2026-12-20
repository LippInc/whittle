"""Stack frames, exception chains, and crash reports: decides how to read stack frames (Python, JS/Java/C#, Ruby,
Elixir, Go, Rust), exception chains and aggregates, Valgrind/sanitizer reports, and non-error logger noise into a
Failure. errors.py chooses among these, launcher-peeled child errors, diagnostics, and fallback error lines."""
import bisect
import collections
import re
from typing import NamedTuple

from .text import indent
from .masking import mask
from .scope import base_of


NAME = r'[A-Z]\w*(?:Error|Exception|Exit|Interrupt|Failure|Fault)'  # a usual exception name, looked for on any line
EXCEPTION = re.compile(rf'\b{NAME}\b')
# `Name: message` in a line (PHP's `Uncaught X: ...`), Elixir's `** (Name) message` (any name), and in pytest's
# `E   pkg.Name: message` lines a name of any form. The message ends at the line's last non-blank (`.+?\s*$` rescanned
# the blanks at every step: 130,000 spaces took 80 s)
SAID = re.compile(rf'(?:(?:^E\s+|^\*\*\s+\()(?:\w+\.)*(?P<any>[A-Z]\w*)|(?<![\w.])(?:\w+\.)*(?P<usual>{NAME}))'
                  r'(?:: |\) )(?P<said>.*\S)', re.M)
# `pkg.Name [CODE]: ` or Elixir's `** (Name)`; a name in lower case only after its module (`struct.error: ...`, not
# `Caused by: ...`)
NAMED = re.compile(r'(?<![\w$.])(?:[\w$]+\.)*((?:(?<=\.)[a-z]|[A-Z_$])[\w$]*(?: \[[\w.-]+\])?):(?=\s|$)'
                   r'|^\*\*\s+\((?:[\w.]+\.)*([A-Z]\w*)\)(?=\s|$)')
PY_FRAME = re.compile(r'File "[^"]*", line \d+, in (\S+)')  # Python prints the innermost frame last
PY_FRAME_LOC = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
AT_FRAME = re.compile(r'^\s+at (?:async )?([\w.$<>]+)[ (]', re.M)  # JavaScript and Java print it first
AT_FRAME_LOC = re.compile(  # the same frames with their place, in one of four forms:
    r'^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?(?P<func>[\w.$<>]+)(?: \[as [^\]]+\])? ?'  # `at f (x.js:3:9)`
    r'\((?P<file>[^()\n]+?):(?P<line>\d+)(?::\d+)?\)'
    r'|^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?(?P<placeless>[\w.$<>]+)(?: \[as [^\]]+\])? ?\((?:[^():\n]+)\)'  # `(<anonymous>)`
    r'|^\s+at (?P<cs_func>[\w.$<>`+]+)(?:\([^)\n]*\))? in (?P<cs_file>[^\n]+):line (?P<cs_line>\d+)'  # C#
    r'|^\s+at (?:async )?(?P<only_file>[^\s():\n][^()\n]*?):(?P<only_line>\d+)(?::\d+)?\s*$',  # `at x.js:3:9`, no function
    re.M,
)
ELIXIR_FRAME = r'(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+\S'
EX_FRAME = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+([A-Z][\w.]*/\d+)', re.M)
EX_FRAME_LOC = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?([^\s:()]+\.[A-Za-z]\w*):(\d+):\s+([A-Z][\w.]*/\d+|\(file\))', re.M)
RUBY_FRAME_LOC = re.compile(r'^\s*(?:from )?([^\s:\n][^:\n]*):(\d+):in [`\']([^\'\n]+)\'', re.M)
GO_FRAME_LOC = re.compile(r'^\t([^\s:\n][^:\n]*\.go):(\d+)', re.M)
# Go's crash: `panic: <message>` (` [recovered]`, and the panics raised while it ran on `\tpanic: ` lines under it) or
# the runtime's `fatal error: <message>`, then a blank line and its goroutines, `goroutine 1 [running]:` first
GO_PANIC = re.compile(r'^(?:panic|fatal error): \S', re.M)
GOROUTINE = re.compile(r'^goroutine \d+ \[[^\]\n]*\]:[ \t]*$', re.M)
# a frame under it: `main.parseRow({0x1524fed4770?, ...})` over `\t/src/main.go:23 +0xa5`
GO_FRAME = re.compile(r'^(\S[^\n]*)\n\t([^\n]+?\.go):(\d+)(?: \+0x[0-9a-f]+)?[ \t]*$', re.M)
# Go's own frames, above the program's: the runtime's (`panic({...})`, `runtime.gopanic`), the test runner's
GO_RUNTIME = re.compile(r'^(?:panic\(|runtime\.|testing\.)|[/\\]src[/\\](?:runtime|testing)[/\\]')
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
# a frame printed under its error (JavaScript, Java, C#: `at f (x.js:3:9)`, `at A.f(A.java:3)`, `at x.js:3:9`,
# Node's `at async node:internal/x:5:3`; Ruby:
# `from x.rb:3:in`; Elixir: `balances.exs:8: Mod.fun/1`; not a source line `at = f(x)`)
FRAME_LINE = re.compile(rf'\s+(?:at (?:(?:async|new) )?[^\s()]+(?: \[as \S+\])? ?\(|at (?:async )?\S+:\d|from \S+:\d+:in |{ELIXIR_FRAME})')
# Java's `... 3 more`, Node's `... 5 lines matching ...`, C#'s `--- End of inner exception ...`: part of a stack only
# right under a frame (a log's `  --- checking ---` is not)
BETWEEN_FRAMES = re.compile(r'\s+(?:\.\.\. |--- )')
# .NET's separator between the frames of one stack: `--- End of stack trace from previous location ---` at the margin
# (the exception crossed an await or a thread), `   --- End of inner exception stack trace ---` indented. Never a
# statement of its own nor part of one: read as the statement of the frames under it, it was the target message of
# every such crash
STACK_END = re.compile(r'\s*--- End of [^\n]*?---\s*$')
# Java's uncaught exception of the main thread (`Exception in thread "main" java.lang.IllegalStateException: ...`).
# It ended the run wherever it was printed: a worker's own trace printed after it (its thread died while the JVM was
# closing) is not the failure, nor one of its causes
MAIN_THREAD = re.compile(r'^Exception in thread "main" ')
PY_FRAME_LINE = re.compile(r'^\s*File "[^"\n]*", line \d+(?:, in \S+)?\s*$')  # a Python frame alone on its line
# a line of a Python traceback's frames that no message has: a frame, or the count of a recursion's repeats
PY_FRAMES_LINE = re.compile(r'^\s+(?:File "[^"\n]*", line \d+(?:, in \S+)?|\[Previous line repeated \d+ more times?\])\s*$')
# a frame alone on its line, stricter than FRAME_LINE (which also takes a Go test's own `cart_test.go:12: Total = N`):
# `at f (x.js:3)`, `at A.b(A.java:4)`, `at x.rs:30`, C#'s `at P.M(String s) in C:\p\P.cs:line 12`, Ruby's `from x.rb:3:in
# 'f'`, Elixir's `(elixir 1.15) lib/x.ex:8: Mod.f/1`. Never a message (frame_only())
FRAME_ONLY = re.compile(r'\s+(?:at (?:(?:async|new) )?[^\s()]+(?: \[as \S+\])? ?\(|at (?:async )?\S+:\d+(?::\d+)?\s*$'
                        r'|from \S+:\d+:in |(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+(?:[A-Z][\w.]*/\d+|\(file\)))')
CAUSE_MARK = re.compile(r'\s*(?:Caused by:|\[cause\]:|Suppressed:)')  # Java's and Node's causes, printed after the error
TRACEBACK = 'Traceback (most recent call last):'
# a thread's or a task's traceback, printed before the program's own: its error is part of the failure (a worker's
# KeyError under `RuntimeError: N workers failed`)
# Python's own line over a thread's traceback; threads that die together print theirs first, then the tracebacks
THREAD_DIED = re.compile(r'Exception (?:ignored )?in thread .*:\s*$')
THREAD_HOOK = re.compile(r'(?:Exception in thread .*|Exception ignored in thread .*'
                         r'|Task exception was never retrieved|future: <Task .*)$')
CHAINED = re.compile(r'^(?:The above exception was the direct cause of the following exception|During handling of the '
                     r'above exception, another exception occurred):$', re.M)  # Python's line between two tracebacks
# pytest's (`x.py::t`) and unittest's (`t (mod.T)`) summary lines; not `FAILED (failures=1)`, nor a script's `ERROR:
# Failed to ...`
FAILED_TEST = re.compile(r'^(?:FAILED|ERROR|FAIL:|ERROR:)\s+(?!\()(\S*(?:::|\.py)\S*|\S+(?= \())',
                         re.M)
ERRORISH = re.compile(r'error|exception|panic|fatal|assert|abort|fail', re.I)
DIAG_ERR = re.compile(r'^\s*(?:fatal\s+)?error(?:\[[\w-]+\])?:\s+\S')
# a test runner's assertion line (bun, jest: `Expected: 0`, `Received: 1900`); fingerprint.py reads it too
# an assertion's values (`Expected: 150`), or Jest's diff head over them (`- Expected  - 1`, `+ Received  + 1`)
ASSERT_LINE = re.compile(r'^\s*(?:(?:Expected|Received|Actual)(?: value)?:\s|[-+] (?:Expected|Received)\s+[-+] \d)')
# compiler detail note/help line (`prog.cpp:3:6: note: ...`, `app.py:10: note: ...`, `= note: ...`)
NOTE_LINE = re.compile(
    r'^\s*(?:(?:[A-Za-z]:[\\/])?(?P<file>[^\s:\r\n][^:\r\n]*):(?P<line>\d+)(?::\d+)?:\s+)?'
    r'(?P<kind>=\s*(?:note|help)|note|help):\s+(?P<msg>\S(?:.*\S)?)$',
    re.I,
)
BAR = r'[|\u2502\u2503\u2551]'  # ASCII `|` or Unicode box-drawing vertical bar (`│`, `┃`, `║`)
SOURCE_LINE = re.compile(rf'\s*\d+\s*{BAR}')  # a compiler's copy of the source line under its error: `12 |   let x = 3.14;`, `2 │ import ...`
GUTTER = re.compile(r'\s*[|\u2502\u2503\u2551\u2575\u2577\u00b7][\s^~\u2500\u2501\u252c\u2534\u2570\u2514-]*')  # marker line under that (`   |   ^^^^ expected i32`, `   ╵   ~~~~`): label after it stays


MESSAGE_TAIL = 4000  # characters of a message taken past a blank line: more than strict() keeps (2,000)
RULE = re.compile(r'\s*[-=_*#~]{3,}')  # a test runner's rule or heading (`------`, `==== short test summary info ====`)
TEST_LINE = re.compile(r'(?:FAILED|ERROR)\s+\S*::|(?:FAIL|ERROR): \S+ \(')  # pytest's and unittest's lines per test


ERROR_NAME = re.compile(rf'(?:{NAME}|Error|Exception)(?: \[[\w.-]+\])?')  # `TypeError`, `Error`, `AssertionError [E]`
RUBY_HEAD = re.compile(r":in [`'][^'\n]*': .*\((?:[A-Z]\w*::)*[A-Z]\w*\)\s*$")  # x.rb:2:in 'f': message (RuntimeError)
MARKER = re.compile(r'\s*[\^~]+\s*')  # Node's ^ under the source line it copied, above the error (fingerprint.MARKS)
# a line of a code frame (Jest, Babel, Vitest: `   15 | test(...)`, ` > 16 |   expect(...)`, `      |   ^`), the input's own
# text with its line numbers, printed between an error's message and its frames
CODE_FRAME = re.compile(rf'\s*>?\s*\d+\s*{BAR}')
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
# the sanitizers' reports (gcc/clang -fsanitize=address|leak|memory): a header (`==PID==ERROR: AddressSanitizer: heap-buffer-
# overflow on address 0x... at pc 0x...`), under it the access (`WRITE of size 4 at 0x...`, for a SEGV
# `==PID==The signal is caused by a WRITE memory access.`) and the stack of the access (`#0 0x... in main x.c:6`)
SANITIZER = re.compile(r'^(?:==\d+==)?(?:ERROR|WARNING): (Address|Leak|Memory)Sanitizer: (\S(?:.*\S)?)\s*$')
# what of a header names the bug: not the address, the pc, the thread
SANITIZER_KIND_END = re.compile(r' on (?:unknown )?address\b(?! which)| on 0x| at pc | in thread | \(pc |:$')
SANITIZER_ACCESS = re.compile(r'^\s*(?:==\d+==)?\s*(READ|WRITE) of size (\d+) at 0x')
SANITIZER_SIGNAL = re.compile(r'^\s*(?:==\d+==)?\s*The signal is caused by a (READ|WRITE) memory access')
SANITIZER_LEAK = re.compile(r'^\s*(Direct|Indirect) leak of ')
# a stack line's start; the rest (`in FUNC PLACE`, then `(module+0x..)`, `(BuildId: ..)`) is taken apart from its end in
# sanitizer_frame: one regex for all of it went back and forth over a long run of blanks (64 KB: 79 s)
SANITIZER_FRAME = re.compile(r'\s*#\d+\s+0x[0-9A-Fa-f]+')
SANITIZER_BUILD = re.compile(r'\(BuildId: [0-9A-Fa-f]+\)')
SANITIZER_MODULE = re.compile(r'\(([^()]*\+0x[0-9A-Fa-f]+)\)')
SANITIZER_PLACE = re.compile(r'(.+?):(\d+)(?::\d+)?$')
# a frame of the sanitizer's own runtime, of the C library or of a library header is not the program's
SANITIZER_RUNTIME = re.compile(
    r'^(?:__interceptor_|__asan_|__lsan_|__msan_|__sanitizer_)|libsanitizer|compiler-rt|sanitizer_common|/(?:asan|lsan|msan)/'
    r'|(?:^|/)\.\./(?:sysdeps|csu|nptl|libio)/|^/usr/(?:include|lib)/|Microsoft Visual Studio|Windows Kits'
    r'|(?:libc|libm|libgcc_s|libstdc\+\+|libasan|ld-linux[\w.-]*)\.so',
    re.I,
)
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


# non-error log lines (Python logging, java.util.logging, log4j/logback, Go log, Rust env_logger/tracing, Node JSON
# loggers): never ERROR/FATAL/SEVERE/CRITICAL
LOG_NOISE_LEVEL = re.compile(
    r'^\s*(?:\[(?:INFO|DEBUG|TRACE|WARN|WARNING|FINE|FINER|FINEST|CONFIG)\]'
    r'|(?:INFO|DEBUG|TRACE|WARN|WARNING)(?::|\s+\S)'
    r'|(?:FINE|FINER|FINEST|CONFIG)(?::|\s+-\s|\s+\[|\s+\S+:))'
)
LOG_TS_LEVEL = re.compile(
    r'^\s*\[?(?:\d{4}[-/]\d{2}[-/]\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?'
    r'|\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)\s+(?:\[[^\]]+\]\s+|-\s+(?:\S+\s+-\s+)?)?'
    r'(?:INFO|DEBUG|TRACE|WARN|WARNING|FINE|FINER|FINEST|CONFIG)\b'
)
LOG_THREAD_LEVEL = re.compile(r'^\s*\[[^\]]+\]\s+(?:INFO|DEBUG|TRACE|WARN|WARNING)\s')
LOG_KV_LEVEL = re.compile(r'\blevel=(?:INFO|DEBUG|TRACE|WARN|WARNING)\b', re.I)
JUL_HEAD = re.compile(
    r'^\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+\d{4}\s+'
    r'\d{1,2}:\d{2}:\d{2}\s+(?:AM|PM)\s+\S+'
)
GO_LOG = re.compile(r'^\s*\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+')
BLOCKING_LOCK = re.compile(r'^\s*Blocking waiting for file lock\b')
JSON_LOG_NOISE = re.compile(
    r'"level"\s*:\s*(?:"(?:trace|debug|info|warn|warning)"|(?:10|20|30|40)\b)', re.I
)


def is_log_noise(line):
    """Is `line` a logger's non-error status line (INFO/DEBUG/TRACE/WARN/FINE/CONFIG, JUL date
    header, Go timestamp log without an error word, Cargo file-lock chatter, or JSON logger entry
    with level <= warn), whose order or count can change run to run? Never ERROR/FATAL/SEVERE."""
    s = line.strip()
    if not s:
        return False
    if s.startswith('{') and s.endswith('}'):
        return bool(JSON_LOG_NOISE.search(s))
    if (LOG_NOISE_LEVEL.match(s) or LOG_TS_LEVEL.match(s) or LOG_THREAD_LEVEL.match(s)
            or LOG_KV_LEVEL.search(s) and 'msg=' in s or JUL_HEAD.match(s) or BLOCKING_LOCK.match(s)):
        return True
    if GO_LOG.match(s) and not ERRORISH.search(s):
        return True
    return False


def frame_only(lines):
    """Which of `lines` say only where a stack was: a frame (`at x.y(File:1)`, `  File "x.py", line 3`, Ruby's
    `from x.rb:3:in`), a separator between frames (.NET's `--- End of stack trace from previous location ---`), or
    the source line Python copies under one of its frames with its `^^^` marks. Never a message (errors.error_lines
    reads none of them as the error, nor as the last line): two crashes that differ only in what they printed of a
    stack they handled read alike by it, and a wrong input was taken for the failure."""
    out, under = [], 0
    for line in lines:
        if PY_FRAME_LINE.match(line):
            under = indent(line)
            out.append(True)
        elif under and line.strip() and indent(line) > under:
            out.append(True)
        else:
            under = 0
            out.append(bool(FRAME_ONLY.match(line) or STACK_END.match(line)))
    return out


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


def go_panic(text, inputs=None):
    """Go's crash as a Failure: its `panic: ` (or `fatal error: `) message and the lines of it up to the blank one over
    its goroutines (` [recovered]` and each `\\tpanic: ` raised while it ran), and the innermost frame of the first
    goroutine that is the program's (not Go's runtime nor its test runner), with its place when that is not the input.
    None when the output holds no such crash. Read by its frame line alone, `index out of range [12] with length 10`
    and a nil dereference on one line were one failure."""
    for head in GO_PANIC.finditer(text):
        stack = GOROUTINE.search(text, head.start())
        if not stack:
            return None
        said = []
        for line in text[head.start():stack.start()].split('\n')[:8]:
            if not line.strip():
                break
            said.append(line.strip())
        frames = []
        end = text.find('\n\n', stack.end())  # where the next goroutine begins
        for frame in GO_FRAME.finditer(text, stack.end() + 1, len(text) if end < 0 else end):
            func, path, number = frame.groups()
            if GO_RUNTIME.search(func) or GO_RUNTIME.search(path) or func.startswith('created by '):
                continue
            func = re.sub(r'\(.*\)$', '', func.strip())
            frames = [f'{func} ({base_of(path)}:{number})' if inputs is not None and not inputs.is_input(path)
                      else func]
            break
        return Failure(said, [], frames, sorted(set(FAILED_TEST.findall(text))), 'exception')
    return None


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


def sanitizer_frame(line):
    """A sanitizer's stack line as (function, path, line number, module), the parts it has (None for those it has
    not), or None for any other line."""
    frame = SANITIZER_FRAME.match(line)
    if not frame:
        return None
    tail, module = line[frame.end():].rstrip(), None
    if tail and not tail[0].isspace():  # `0x4011abz`: not an address
        return None
    tail = tail.strip()
    for part in (SANITIZER_BUILD, SANITIZER_MODULE):  # from the end: the build id, then the module
        start = tail.rfind('(')
        found = tail.endswith(')') and (start == 0 or start > 0 and tail[start - 1].isspace()) \
            and tail[:start].rstrip() != 'in' and part.fullmatch(tail, start)  # `in (x+0x1)`: (x+0x1) is the function
        if found:
            module = found[1] if part is SANITIZER_MODULE else module
            tail = tail[:start].rstrip()
    if tail and not (tail[:2] == 'in' and len(tail) > 2 and tail[2].isspace()):
        return None
    rest, func, place = tail[2:].strip() or None, None, None
    if rest:
        # a path of a Windows drive starts where a function's name cannot (its name may hold spaces: `operator new(..)`)
        split = re.search(r'\s(?=[A-Za-z]:[\\/])', rest) or re.search(r'\s(?=\S+$)', rest)
        located = split and SANITIZER_PLACE.match(rest[split.end():])
        func, place = (rest[:split.start()].strip(), located) if located else (rest, None)
    return func, place and place[1], place and place[2], module


def sanitizer_report(lines, inputs):
    """The first report of a sanitizer (AddressSanitizer, LeakSanitizer, MemorySanitizer) as a Failure: the bug's name
    (`heap-buffer-overflow`), the access that made it (`WRITE of size 4`: a heap write overflow and a heap read overflow
    are two bugs, and the addresses, the pc and the run's pid are none of it) and the program's innermost frame (a
    function, not an address; with its place when that is outside the input); None for other output."""
    for i, line in enumerate(lines):
        header = SANITIZER.match(line)
        if not header:
            continue
        kind = header[2][:(SANITIZER_KIND_END.search(header[2]) or re.search('$', header[2])).start()].strip()
        said, access, frames = f'{header[1]}Sanitizer: {kind}', None, []
        for follow in lines[i + 1:i + 60]:
            frame = sanitizer_frame(follow)
            if frame:
                frames.append(frame)
            elif frames:  # the stack of the access ends at its first line that is none
                break
            else:
                found = SANITIZER_ACCESS.match(follow) or SANITIZER_SIGNAL.match(follow)
                leak = SANITIZER_LEAK.match(follow)
                if found and not access:
                    access = f'{found[1]} of size {found[2]}' if found.re is SANITIZER_ACCESS \
                        else f'{found[1]} memory access'
                if leak and not access:
                    access = f'{leak[1]} leak'
        if access:
            said += ' ' + access
        ours = [frame for frame in frames if frame[0] and not SANITIZER_RUNTIME.search(frame[0])
                and not SANITIZER_RUNTIME.search(frame[1] or '') and not SANITIZER_RUNTIME.search(frame[3] or '')]
        func, path, number, _ = (ours or [frame for frame in frames if frame[0]] or [(None,) * 4])[0]
        where = [] if not func else [f'{func} ({base_of(path)}:{number})' if path and inputs and not inputs.is_input(path)
                                      else func]
        return Failure([said], [], where, [], 'exception')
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


def said_lines(text, lines, first, found):
    """A `Name: message` found with no traceback (`found`, a SAID match in `text`; `first`: those at a line's start),
    with the lines of its message after it. In pytest's `E` lines, the block's first `Name: ` and every E line under
    it: a message over a blank line (`E` alone) or under a line of its own; before PHP's `Stack trace:`, the lines up
    to it (`Uncaught Exception: a`, a blank line, `b in /x.php:3`). With the first line alone, two errors that differ
    below it would be one."""
    starts = [0] + [m.end() for m in re.finditer('\n', text)]
    at = bisect.bisect_right(starts, found.start()) - 1
    if PYTEST_E.match(lines[at]):
        top = bottom = at
        while top and PYTEST_E.match(lines[top - 1]):
            top -= 1
        while bottom + 1 < len(lines) and PYTEST_E.match(lines[bottom + 1]):
            bottom += 1
        found = next((m for m in first if top <= bisect.bisect_right(starts, m.start()) - 1 <= at), found)
        at = bisect.bisect_right(starts, found.start()) - 1
        more = [line[1:] for line in lines[at + 1:bottom + 1]]
    else:
        end = next((n for n in range(at + 1, min(len(lines), at + 50)) if lines[n].strip() == 'Stack trace:'), at + 1)
        more = lines[at + 1:end]
    return [f"{found['any'] or found['usual']}: {found['said']}"] + more


def python_chain(lines):
    """Python's last chain of tracebacks, outermost exception first: [statement lines, ...]. A traceback after Python's
    chain line (`The above exception was...`) goes on the chain before it; a thread's or a task's, printed before the
    program's own, is one of its causes.

    An exception is the first line at the margin after its traceback's indented frames, and the lines of its message
    after it: indented ones, a line after one ending in a colon, or a line heading indented ones (pydantic's field
    name). A line at the margin right under it is what the program printed next (an atexit handler's `cleanup:
    released lock of job kbcebq`, make's `*** Error 1`): taken in, a random word there made a stable failure look
    flaky. A blank line inside the message is different: the program's own output does not begin so, a message may
    (`Invalid configuration`, a blank line, `port: must be positive`), so all that follows a blank line is the
    message's, in any wording, up to the next traceback, a test runner's rule or heading (`-----`, `==== short test
    summary info ====`) or FAILED line, or MESSAGE_TAIL characters. Taken only when indented or under a colon, two bugs
    that differ below the blank line read as one (a shrink answered 0 bytes failing with another reason, "verified");
    taking in too much can only make whittle stricter.

    Threads that die at the same moment print at the same moment: all their `Exception in thread` lines first (each
    traceback after them is a thread's), then their tracebacks one after another or mixed (two headers, then one
    thread's frames and exception, then the other's frames under no header). A traceback whose frames are cut short
    by another thread's line or header waits, and takes the next frames printed under no header, or the next exception
    right under another's (their frames were printed mixed); while one waits, a frame line or an exception at the
    margin ends a message. They die in an order a race decides, so their errors are put in a fixed order. A traceback
    with no exception under it (cut out of a long output) is no cause: an empty one ended whittle in an IndexError
    (exit 70)."""
    chains, linked, i, hooked, waiting, ended, announced = [], False, 0, [], [], -1, 0

    def next_frames(at):  # frames printed under no header: the traceback that waits for them goes on there
        return bool(waiting) and bool(PY_FRAMES_LINE.match(lines[at]))

    def next_said(at):  # an exception at the margin, while a traceback waits for its own
        return bool(waiting) and not lines[at][:1].isspace() and bool(
            NAMED.match(lines[at]) or re.fullmatch(NAME, lines[at].strip()))

    while i < len(lines):
        if lines[i].rstrip() == TRACEBACK:
            above = [line for line in lines[max(0, i - 3):i] if line.strip()][-2:]
            hook = any(THREAD_HOOK.match(line) for line in above) or bool(waiting or announced)  # one of those threads
            announced = max(0, announced - 1)
            i += 1
        elif next_frames(i) or i == ended and next_said(i):
            hook = waiting.pop(0)
        else:
            linked = linked or bool(CHAINED.match(lines[i]))
            announced += bool(THREAD_DIED.match(lines[i]))
            i += 1
            continue
        while i < len(lines) and lines[i][:1].isspace():  # frames, the source lines under them, ^^^ markers
            i += 1
        if i < len(lines) and (lines[i].rstrip() == TRACEBACK or THREAD_HOOK.match(lines[i])):
            waiting.append(hook)  # another thread's header came before this one's exception
            continue
        start = i
        i = message_end(lines, start, lambda at: next_frames(at) or next_said(at))
        # a blank line inside the message: the rest is the message's, up to what ends it
        if i > start and i < len(lines) and not lines[i].strip():
            size = 0
            while i < len(lines) and size <= MESSAGE_TAIL and not (
                    lines[i].strip() and (after_message(lines[i]) or next_frames(i))):
                size += len(lines[i])
                i += 1
        ended = i
        block = lines[start:i][:1] + [l for l in lines[start + 1:i] if l[:1].isspace() or not is_log_noise(l)]
        if linked and chains:
            chains[-1].insert(0, block)
        else:
            chains.append([block])
            hooked.append(hook)
        linked = False
    if not chains:
        return []
    chains = [[block for block in chain if block] for chain in chains]
    threads = [chain for chain, hook in zip(chains[:-1], hooked) if hook and chain]
    if hooked[-1] and chains[-1] and threads:  # only threads died: the first of them in that order is the failure
        threads = sorted(threads + [chains[-1]], key=thread_order)
        return threads[0] + [chain[0] for chain in threads[1:]]
    # a thread's error is a cause (the program's own statement, cut out of a long output, is empty)
    return (chains[-1] or [[]]) + [chain[0] for chain in sorted(threads, key=thread_order)]


def thread_order(chain):
    """Where a thread's error goes among those of threads that died with it: by what it says, masked (a worker's
    number or a time in it does not move it), then as printed."""
    return mask('\n'.join(chain[0])), chain[0]


def message_end(lines, start, ends=None):
    """Where the first paragraph of a Python exception that begins at `start`, under its frames, ends: at a blank
    line, at another traceback, or at a line at the margin that neither follows a line ending in a colon nor heads
    indented lines (see python_chain). `ends(i)`: whether a line past the first ends it for a reason of the caller's
    (python_chain's: another thread's frames or exception)."""
    i = start
    while i < len(lines) and lines[i].strip():
        if lines[i].rstrip() == TRACEBACK or i > start and ends is not None and ends(i):
            break
        if i > start and not (lines[i][:1].isspace() or lines[i - 1].rstrip().endswith(':')
                              or i + 1 < len(lines) and lines[i + 1][:1].isspace() and lines[i + 1].strip()):
            break
        i += 1
    return i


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
    taken for the error, and the real one below was never looked at. .NET's `--- End of stack trace ... ---` (at the
    margin, it reads as the statement of the frames under it) is never a statement. Java's `Exception in thread
    "main"` is the failure wherever another thread's trace was printed around it: a thread's death does not end the
    run."""
    stack = stack_lines(lines)
    statements = []
    for i in range(1, len(lines)):
        if stack[i] and not stack[i - 1]:
            _, statement, first, _ = statement_over(lines, stack, i)
            # a separator between frames (.NET's) sits above the frames of the block it closes: never the statement
            statement = [l for l in statement[first:] if not STACK_END.match(l)]
            if statement:
                statements.append(statement)
    errors = [n for n, statement in enumerate(statements) if not CAUSE_MARK.match(statement[0])]
    if errors and all((DIAG_ERR.match(statements[n][0]) or NOTE_LINE.match(statements[n][0]))
                      and not any(ASSERT_LINE.match(l) for l in statements[n])
                      for n in errors):
        return []  # compiler `error:`/`note:` blocks (bun build): let DIAGNOSTIC pick first error
    main = [n for n in errors if MAIN_THREAD.match(statements[n][0])]
    if main and main[-1] != errors[-1]:  # printed after main's own: another thread's trace, or one a shutdown hook logged
        return statements[main[-1]:next((n for n in errors if n > main[-1]), len(statements))]
    return statements[errors[-1]:] if errors else []


def stack_lines(lines, frames=(FRAME_LINE,)):
    """Is each line part of a stack: a frame (one of `frames` matches it), or a line between frames right under one?"""
    stack = []
    for i, line in enumerate(lines):
        framed = any(frame.match(line) for frame in frames)
        stack.append(bool(framed or i and stack[i - 1] and BETWEEN_FRAMES.match(line)))
    return stack


def statement_over(lines, stack, at):
    """The statement over the block of frames that starts at line `at` (`stack`: stack_lines): the lines just above
    the frames, back to a blank line, another frame or a copy of the source line, log lines left out; it begins at the
    first that names an error, else at the first `Name: `. When none names an error, the message may begin above a
    blank line (head_above), code frames left out. Returns (the line it was read from, its lines, which of them it
    begins at, whether one names an error)."""
    start = at
    while start and lines[start - 1].strip() and not stack[start - 1]:
        start -= 1
    for k in range(at - 1, start - 1, -1):
        if SOURCE_LINE.match(lines[k]) or MARKER.fullmatch(lines[k]):
            start = k + 1
            break
    statement = [l for l in lines[start:at] if not is_log_noise(l)]
    err_at = [n for n, line in enumerate(statement)
              if names_error(line) or DIAG_ERR.match(line)]
    named_at = [n for n, line in enumerate(statement) if NAMED.search(line)]
    first = err_at[0] if err_at else (named_at[0] if named_at else 0)
    if not err_at:  # the message may begin above a blank line
        above = head_above(lines, stack, start)
        if above is not None:
            head, names_an_error = above
            if names_an_error or not named_at:
                statement = [l for l in lines[head:at] if not is_log_noise(l) and not code_frame(l)]
                return head, statement, 0, False
    return start, statement, first, bool(err_at)


def code_frame(line):
    """Is this a line of a code frame: the input's text as a test runner copies it under the message, its line marked
    `>` and its column `^` (it changes as the input does, so it is never part of the message)?"""
    return bool(CODE_FRAME.match(line) or GUTTER.fullmatch(line) or MARKER.fullmatch(line))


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
    were one. A paragraph that is all code frame (Jest's copy of the input) is looked past, and above one the top
    paragraph is the message, named or not: Jest prints `throw new Error('port missing')` as `port missing`."""
    nearest, framed, top = None, False, None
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
        if all(code_frame(lines[k]) for k in range(start, end)):  # Jest's copy of the input under the message
            framed = True
            continue
        top = start
        lo = start
        for k in range(end - 1, start - 1, -1):
            if SOURCE_LINE.match(lines[k]) or MARKER.fullmatch(lines[k]):
                lo = k + 1
                break
        for n in range(lo, end):
            if is_log_noise(lines[n]):
                continue
            if names_error(lines[n]) or DIAG_ERR.match(lines[n]):
                return n, True
            if nearest is None and NAMED.search(lines[n]):
                nearest = n, False
        if lo > start:  # hit echoed source / caret marker inside this paragraph: never scan past it
            break
    if nearest is None and framed and top is not None:
        return top, False  # above a code frame, a test runner's message needs no name (Jest: `port missing in config`)
    return nearest
