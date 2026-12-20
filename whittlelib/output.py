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
CAUSE_MARK = re.compile(r'\s*(?:Caused by:|\[cause\]:|Suppressed:)')  # Java's and Node's causes, printed after the error
TRACEBACK = 'Traceback (most recent call last):'
# a thread's or a task's traceback, printed before the program's own: its error is part of the failure (a worker's
# KeyError under `RuntimeError: N workers failed`)
THREAD_HOOK = re.compile(r'(?:Exception in thread .*|Exception ignored in thread .*'
                         r'|Task exception was never retrieved|future: <Task .*)$')
CHAINED = re.compile(r'^(?:The above exception was the direct cause of the following exception|During handling of the '
                     r'above exception, another exception occurred):$', re.M)  # Python's line between two tracebacks
# pytest's (`x.py::t`) and unittest's (`t (mod.T)`) summary lines; not `FAILED (failures=1)`, nor a script's `ERROR:
# Failed to ...`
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
# a compiler's or linter's error line (gcc, clang, mypy, javac, tsc, csc/MSBuild, rustc/cargo, ESLint) in one of five
# forms, each with its kind in a group of its own: `x.c:3:5: error` (colon), `x.ts:3:5 - error TS2322` (dash),
# `x.cs(25,3): error CS0103` (paren), `error[E0308]` with no place (bare), ESLint's `  21:1  error` (eslint). The
# `message` after it ends at its last non-blank (`(\S.*?)\s*$` took 75 s on 130,000 spaces)
DIAGNOSTIC = re.compile(
    r'^(?:\s*(?:(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:\s+'
    r'(?P<colon>(?:fatal )?error(?:\[[\w-]+\])?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?\s+-\s+(?P<dash>error(?:\s+[\w-]+)?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*\(\d+(?:,\d+)?\):\s+(?P<paren>(?:fatal )?error(?:\s+[\w-]+)?)'
    r'|(?P<bare>(?:fatal )?error(?:\[[\w-]+\])?)):'
    r'|\s+\d+:\d+\s+(?P<eslint>error))\s+(?P<message>\S(?:.*\S)?)',
    re.M,
)
DIAGNOSTIC_KINDS = ('colon', 'dash', 'paren', 'bare', 'eslint')  # the groups that hold the kind: one has it
# ghc's `x.hs:18:27: error:` with its message on the indented lines under it
HEADER = re.compile(r'(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:'
                    r'\s+((?:fatal )?error):\s*$')
# Elm/Roc-style banner error (`-- TYPE MISMATCH ------ src/Main.elm`)
BANNER_DIAG = re.compile(r'^\s*--\s+([A-Z][A-Z0-9 _/-]{2,40}?)\s+-{3,}(?:\s+\S.*)?$')
# webpack `ERROR in ./src/x.js`, esbuild `✘ [ERROR] msg`, CMake `CMake Error at ...:`
WEBPACK_ERR = re.compile(r'^\s*ERROR in (\S.*)\s*$')
ESBUILD_ERR = re.compile(r'^\s*(?:[\u2718X]\s+)?\[ERROR\]\s+(\S(?:.*\S)?)$')
CMAKE_ERR = re.compile(r'^\s*CMake Error\b[^:\r\n]*:\s*(.*)$')
# tool-prefixed errors (`jq: error (at <stdin>:4): disk full`, `cc1: fatal error: ...`)
TOOL_ERROR = re.compile(
    r'^\s*(?!error\b)[\w.-]+:\s+((?:fatal\s+)?error)(?:\s*\([^)]*\))?:\s+(\S(?:.*\S)?)$', re.I
)
DIAG_ERR = re.compile(r'^\s*(?:fatal\s+)?error(?:\[[\w-]+\])?:\s+\S')
# a test runner's assertion line (bun, jest: `Expected: 0`, `Received: 1900`); fingerprint.py reads it too
# an assertion's values (`Expected: 150`), or Jest's diff head over them (`- Expected  - 1`, `+ Received  + 1`)
ASSERT_LINE = re.compile(r'^\s*(?:(?:Expected|Received|Actual)(?: value)?:\s|[-+] (?:Expected|Received)\s+[-+] \d)')
# linter coded errors without the word `error` (flake8 `F821`, pylint `E0602:`, ruff `E402`)
LINT_DIAG = re.compile(
    r'^\s*(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:\s+([EF]\d{3,4}):?\s+(\S(?:.*\S)?)$'
)
# compiler detail note/help line (`prog.cpp:3:6: note: ...`, `app.py:10: note: ...`, `= note: ...`)
NOTE_LINE = re.compile(
    r'^\s*(?:(?:[A-Za-z]:[\\/])?(?P<file>[^\s:\r\n][^:\r\n]*):(?P<line>\d+)(?::\d+)?:\s+)?'
    r'(?P<kind>=\s*(?:note|help)|note|help):\s+(?P<msg>\S(?:.*\S)?)$',
    re.I,
)
CARET_LINE = re.compile(r'^\s*[\^~][\s^~-]*$')  # bare caret/tilde marker under source echo (see fingerprint.MARKS)
SPAN_ARROW = re.compile(r'^\s*-->\s+((?:[A-Za-z]:)?[^\s:\r\n][^:\r\n]*):(\d+)(?::\d+)?\s*$')
# a driver's or a script's own line over the error (make, ninja, npm, gradle, maven, cargo, perl -c, `failed to ...`)
WRAPPER = re.compile(
    r'^\s*(?:g?make(?:\[\d+\])?: \*\*\*|ninja: build stopped|npm (?:ERR!|error)'
    r'|(?:yarn|pnpm)\b.*\b(?:failed|ERR)|(?:error:?\s+)?Command failed|FAILURE: Build failed'
    r'|BUILD FAILED|\[ERROR\] Failed to execute goal)'
    r"|had compilation errors|\bfailed to\b|exited with (?:code|status)|non-zero exit|process didn't exit successfully"
    r'|\bld returned \d+ exit status|linker command failed with exit code|symbol\(s\) not found for architecture',
    re.I,
)
# an exception whose type or message explicitly reports that a child command/process failed (Python's
# `subprocess.CalledProcessError`, Node's `Error: Command failed` and execa's `ExecaError`, Ruby Rake's
# `Command failed with status`, Gradle/Apache `ExecException`/`ExecuteException`, etc.) — never an application's
# own generic exception whose message merely mentions a business "process" and HTTP/domain "status"
LAUNCHER_TYPE = re.compile(
    r'\b(?:CalledProcessError|SubprocessError|ExecaError|Exec(?:ute)?Exception'
    r'|Process(?:Execution|Failed)(?:Error|Exception)'
    r'|ShellCommandFailed|CommandFailed(?:Error|Exception)'
    r'|ExitError|UnexpectedExit|ErrorReturnCode(?:_\d+)?)\b'
)
LAUNCHER_HEAD = re.compile(r'(?:^|(?<![\w.$])Error:\s+)Command failed:|\bCommand failed with (?:exit code|status)\b')
WARNING_LINE = re.compile(r'\w*Warning:|\b(?:warning|WARNING):')
RUST_PANIC_END = re.compile(
    r"^\s*(?:note: run with `RUST_BACKTRACE=|error:\s+process didn't exit successfully\b"
    r'|g?make(?:\[\d+\])?: \*\*\*|ninja: build stopped|npm (?:ERR!|error))',
    re.I,
)
DRIVER_TRAILER = re.compile(
    r"^\s*(?:error:\s+process didn't exit successfully\b|g?make(?:\[\d+\])?: \*\*\*|ninja: build stopped|npm (?:ERR!|error)"
    r'|(?:error:?\s+)?Command failed|FAILURE: Build failed|BUILD FAILED|\[ERROR\] Failed to execute goal)',
    re.I,
)
NODE_VERSION = re.compile(r'^\s*Node\.js v\d')
NODE_THROW_LOC = re.compile(r'^\s*(?:node:[^\s:]+|[^\s:]+\.[cm]?js):\d+\s*$')
# a runtime's stack header printed directly under its error message (GHC CallStack, Lua, Julia, generic Backtrace)
STACK_HEADER = re.compile(
    r'^\s*(?:CallStack \(from [^)\n]+\)|stack traceback|Stacktrace|Stack trace|Backtrace):\s*$',
    re.I,
)
GENERIC_STACK_HEADER = re.compile(r'^\s*(?:Stack trace|Backtrace):\s*$', re.I)
# a program/file prefix before the message on a runtime error line (`Main.hs: msg`, `<interactive>: msg`,
# `lua: app.lua:12: msg`), never a module.function name like `Prelude.head:` or `ERROR:`
STACK_MSG_PREFIX = re.compile(
    r'^(?:(?:lua(?:jit)?|runghc|ghc)(?:\.exe)?:\s+)?'
    r'(?:<interactive>|(?:[A-Za-z]:[\\/])?[^\s:][^:\n]*[\\/][^\s:]+'
    r'|[^\s:][^:\n]*:\d+(?::\d+)?'
    r'|[^\s:][^:\n]*\.(?:hs|lhs|lua|jl|ml|py|rb|pl|js|ts|mjs|cjs|rs|go|sh|exe)):\s+',
    re.I,
)
STACK_MSG_HEAD = re.compile(r'^(?:ERROR|Error|Fatal(?: error)?):\s')
GHC_FRAME = re.compile(r'^\s+(\S+),\s+called at\s+([^\s:][^:\n]*):(\d+)(?::\d+)?\s+in\s+(\S+)')
GHC_RUNTIME = re.compile(r'^(?:base|ghc-prim|ghc-internal):|^libraries[/\\]')
LUA_FRAME = re.compile(r"^\s+([^\s:\n][^:\n]*):(\d+):\s+in\s+(?:function\s+['\"]([^'\"\n]+)['\"]|(main chunk|\S+))")
# a linker's own errors, which say no `error:` (with two symbols missing, every link failure read as gcc's last line,
# `collect2: error: ld returned 1 exit status`, and an answer missing only the second symbol was verified): GNU
# ld/gold/mold `x.c:(.text+0x1b): undefined reference to `f'`, `multiple definition of`, `cannot find -lm`; Apple's ld
# `Undefined symbols for architecture arm64:` over `  "_f", referenced from:`; MSVC's `x.obj : error LNK2019:
# unresolved external symbol f ...`
LINK_ERROR = re.compile(r'(?:^|:\s)\s*((?:undefined reference to|multiple definition of)\s+\S.*?|cannot find -l\S.*?)'
                        r'\s*$')
APPLE_UNDEFINED = re.compile(r'^\s*Undefined symbols for architecture [\w-]+:\s*$')
APPLE_SYMBOL = re.compile(r'^\s+("[^"\n]+"), referenced from:\s*$')
MSVC_LINK = re.compile(r'^\s*(?:[A-Za-z]:)?[^:\n]*?\s:\s+((?:fatal )?error LNK\d+):\s+(\S(?:.*\S)?)\s*$')
# perl's place after its message: an error, whatever its words
PERL_AT = re.compile(r' at \S+ line \d+[.,]')
LINT_LINE = re.compile(r'\s+\d+:\d+\s+(?:error|warning)\s')  # next ESLint entry ends notes() under an error
LOCATED = re.compile(r'(?:[A-Za-z]:[\\/])?[^\s:][^:]*:\d+(?::\d+)?:\s*\w+:\s+\S')  # `file:line[:col]: kind: message`
BAR = r'[|\u2502\u2503\u2551]'  # ASCII `|` or Unicode box-drawing vertical bar (`│`, `┃`, `║`)
SOURCE_LINE = re.compile(rf'\s*\d+\s*{BAR}')  # a compiler's copy of the source line under its error: `12 |   let x = 3.14;`, `2 │ import ...`
GUTTER = re.compile(r'\s*[|\u2502\u2503\u2551\u2575\u2577\u00b7][\s^~\u2500\u2501\u252c\u2534\u2570\u2514-]*')  # marker line under that (`   |   ^^^^ expected i32`, `   ╵   ~~~~`): label after it stays
COLOUR = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')  # terminal colours, titles, links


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
# MSBuild's project, after each diagnostic: `x.cs(25,3): error CS0103: msg [C:\src\app\app.csproj]`, or
# `[...app.csproj::TargetFramework=net8.0]` of a multi-targeting project; its folder is where the build ran
MSBUILD_PROJECT = re.compile(r' \[([^\[\]]*\.(?:\w*proj|slnx?|targets|props))(?:::[^\[\]]*)?\]$', re.I)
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


# whittle temp work folder (`whittle-` + 8 chars, or test harness's `whittle-test-`)
WHITTLE_DIR = re.compile(r'(?<![\w.-])whittle-(?:test-)?[a-z0-9_]{8}(?![\w.-])', re.I)
# path tail that ends right at a work folder or its run subfolder (not a candidate file inside it)
WORK_DIR_END = re.compile(r'(?:[/\\]+[^/\\:\s"\'<>|()\[\]{}]+)?[/\\]*(?:$|\s|["\'\)\],;:])')
# lines in raw output that report an error or exception (not benign logs or normal stack frames)
WORK_ERR_LINE = re.compile(
    r'(?:^E\s+|^ERROR\s+|FileNotFoundError|PermissionError|NotADirectoryError|IsADirectoryError'
    r'|OSError|No such file|cannot find the (?:file|path)|Access is denied)',
    re.I,
)


# one folder of a path in front of a name, as an output prints it unquoted: no blank, quote, bracket or colon in it.
# It ends in ONE separator, so a run of them (`tests//x.py`, a `////` banner) is read one way only: with `[\\/]+` here,
# repeated, 40 slashes took 2^40 steps (driver's review of fix/alike)
FOLDER_PART = r'[^\s"\'`<>|()\[\]{}:,;=*?\\/]*[\\/]'
# a pytest report line whose test id has an empty file part (`FAILED ::test_a - KeyError`, `::test_a FAILED`): pytest
# writes it so for a test file on another drive than the folder it runs in (a project on D:, the copy in C:\...\Temp)
EMPTY_FILE_PART = re.compile(r'^(\s*(?:FAILED|ERROR|PASSED|SKIPPED|XFAIL|XPASS)\s+)(?=::[^\s:])'
                             r'|^()(?=::[^\s:]\S*\s+(?:PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b)', re.M)
WHITTLED = re.compile(r'[._]whittled', re.I)  # the saved answer's name (`x.whittled.py`, `x_whittled.py`)


def folders_up(folder):
    """A folder and each folder above it, nearest first: a test runner names a file from its root, which may be above
    the folder it runs in (pytest's rootdir, where its pyproject.toml is)."""
    out = []
    while True:
        out.append(folder)
        up = os.path.dirname(folder)
        if up == folder:
            return out
        folder = up


def _match_case(sample, replacement):
    """Apply `sample`'s letter case (lower / upper / as-is) to `replacement`."""
    if sample.islower():
        return replacement.lower()
    if sample.isupper():
        return replacement.upper()
    return replacement


def forms(path):
    """A path as given and with its links resolved: a program names its own file by the resolved path (macOS: the temp
    folder /var/... is /private/var/...; a project reached through a link)."""
    return {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}


class InputScope:
    """Which file paths belong to the input being changed during a search (their line numbers move as the input
    shrinks or diffs and stay masked); stack frames in any other file belong to the fixed program under test and keep
    their line numbers. Also normalizes whittle's work/run folder paths and saved answer names in
    every output whittle compares."""

    def __init__(self, temp, paths=(), names=(), relative_is_input=False):
        self.temp = os.path.normcase(os.path.abspath(temp))
        self.real_temp = os.path.normcase(os.path.realpath(temp))
        self.root_name = os.path.basename(self.temp.rstrip('\\/'))
        self.paths = {form for p in paths if p for form in forms(p)}
        self.names = {os.path.normcase(n) for n in names if n}
        self.raw_names = [n for n in names if n]
        self.relative_is_input = relative_is_input
        self.kept_dirs = set()
        self.ancestors = set()
        self.bases = folders_up(os.path.abspath(os.getcwd()))  # where a relative path in an output may start
        self.leads = {}  # (a folder as printed, a name) -> does it lead to the input? (see leads_to_input)
        self._add_ancestors(os.getcwd())
        for p in paths:
            if p:
                self._add_ancestors(p)
        self._build_normalizers()

    def _add_ancestors(self, path):
        parts = os.path.abspath(path).replace('\\', '/').split('/')
        for part in parts:
            if part:
                self.ancestors.add(part.lower())

    def add_path(self, path):
        if path:
            self.paths |= forms(path)
            base = os.path.basename(path)
            self.names.add(os.path.normcase(base))
            if base not in self.raw_names:
                self.raw_names.append(base)
            parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
            if '.whittled' in parent.lower():
                self.kept_dirs.add(parent)
            self._add_ancestors(path)
            self.leads = {}
            self._build_normalizers()

    def _build_normalizers(self):
        """Compile regexes that strip this whittle's work/run folder prefixes (in absolute,
        relative, slash, backslash, and dotted module spellings) and map saved answer name
        spellings back to the original input's name."""
        roots = []
        for root in [self.temp, self.real_temp]:
            if root and root not in roots:
                roots.append(root)
        # 1. Exact absolute temp root (may hold spaces in user profile path), + optional run subdir
        abs_pats = []
        seg = r'[^/\\:\s"\'<>|()\[\]{}]+'
        kept = (r'(?:(?:' + '|'.join(re.escape(d) for d in sorted(self.kept_dirs, key=len,
                reverse=True)) + r')[/\\]+)?') if self.kept_dirs else ''
        for root in roots:
            parts = [re.escape(p) for p in re.split(r'[\\/]+', root.rstrip('\\/')) if p]
            if not parts:
                continue
            # a POSIX root may also be reached by climbing from the working folder (`../../../tmp/whittle-x/...`,
            # how pytest names a test file outside its rootdir): the climb goes with the folder. Its slashes start only
            # where a run of them begins: tried inside the run as well, 64 KB of slashes took 12 s on Linux, whose work
            # folder starts with / (a later start can only fail where the run's start failed). A climb counts at most
            # 33 levels, so one tried at every `..` of a long run of `../` stays linear too
            lead = r'(?:(?:\.\.[/\\]+){0,32}\.\.)?(?<![/\\])[/\\]+' if root.startswith(('/', '\\')) else ''
            esc = lead + r'[/\\]+'.join(parts)
            # a URL's spelling too (`file:///C:/...`, `file:///tmp/...`): its scheme goes with the folder
            abs_pats.append(rf'(?:\bfile:/*(?=[/\\]|[A-Za-z]:))?{esc}[/\\]+(?:{seg}[/\\]+)?{kept}')
        self._abs_re = re.compile('|'.join(abs_pats), re.I) if abs_pats else None
        # 2. Relative or short/aliased path containing our work root basename + run subdir
        rnames = sorted({os.path.basename(r.rstrip('\\/')) for r in roots if r}, key=len,
                        reverse=True)
        rnames = [r for r in rnames if r]
        rel_pats, dot_pats = [], []
        for rn in rnames:
            ern = re.escape(rn)
            rel_pats.append(
                # a run of slashes or `./` starts a prefix only where it begins: tried inside the run as well, 16,000
                # slashes took 6 s (a later start can only fail where the run's start failed)
                rf'(?:[A-Za-z]:[/\\]+|file://+|(?<![./\\])[/\\]+|(?<![./\\])(?:\.\.?[/\\]+)+|'
                # a word's folders: runs of other characters, each closed by its slashes (one way to split them; `[^..]+[/]+`
                # with the slash in both split a run of slashes in n^2 ways)
                rf'(?<![^\s:"\'<>|()\[\]{{}}])(?:[/\\]*(?:[^\s:"\'<>|()\[\]{{}}/\\]+[/\\]+)+))?{ern}[/\\]+{seg}[/\\]+{kept}'
            )
            r_alts = {ern, re.escape(rn.replace('-', '_'))}
            kept_dot = (r'(?:(?:' + '|'.join(re.escape(d) for d in sorted(self.kept_dirs, key=len,
                        reverse=True)) + r')\.)?') if self.kept_dirs else ''
            for alt in sorted(r_alts, key=len, reverse=True):
                dot_pats.append(
                    rf'(?:(?<![^\s:"\'<>|()\[\]{{}}/\\])[^\s:"\'<>|()\[\]{{}}/\\]*\.)?{alt}\.[^.\s:"\'<>|()\[\]{{}}/\\]+\.'
                    rf'{kept_dot}'
                )
        self._rel_re = re.compile('|'.join(rel_pats), re.I) if rel_pats else None
        self._dot_re = re.compile('|'.join(dot_pats), re.I) if dot_pats else None
        # 3. Saved answer name spellings -> original input name (pylint's `Module prog.whittled` is `Module prog`)
        origs = [n for n in self.raw_names if '.whittled' not in n.lower()]
        saveds = [n for n in self.raw_names if '.whittled' in n.lower()]
        pairs = []  # (pattern_str, replacement, is_stem)
        for saved in saveds:
            guess = re.sub(r'\.whittled(?=\.[^.]+$|$)', '', saved, flags=re.I)
            orig = next((o for o in origs if o.lower() == guess.lower()),
                        origs[0] if origs else guess)
            if saved.lower() == orig.lower():
                continue
            pairs.append((saved, orig, False))
            s_stem, s_ext = os.path.splitext(saved)
            o_stem, _ = os.path.splitext(orig)
            if o_stem and s_stem and s_stem.lower() != o_stem.lower():
                # kept-name dotted module `prog.whittled.prog` -> `prog`
                pairs.append((f'{s_stem}.{o_stem}', o_stem, True))
                pairs.append((s_stem, o_stem, True))
                if '.whittled' in s_stem.lower():
                    under = re.sub(r'\.whittled', '_whittled', s_stem, flags=re.I)
                    pairs.append((under, o_stem, True))
        # Longest patterns first so `prog.whittled.py` matches before `prog.whittled`
        seen_pat = set()
        self._saved_subs = []
        for d in sorted(self.kept_dirs, key=len, reverse=True):
            for o in origs:
                pat = re.compile(rf'(?<![\w-]){re.escape(d)}[/\\]+(?={re.escape(o)}(?![\w.-]))',
                                 re.I)
                self._saved_subs.append((pat, ''))
        for pat, repl, is_stem in sorted(pairs, key=lambda x: len(x[0]), reverse=True):
            key = pat.lower()
            if key in seen_pat:
                continue
            seen_pat.add(key)
            right = r'(?![\w.-]|[\\/])' if is_stem else r'(?![\w.-])'
            self._saved_subs.append((re.compile(rf'(?<![\w-]){re.escape(pat)}{right}', re.I),
                                     repl))
        # 4. The folder in front of the input's own name, where that folder leads to the input: the original runs
        # where it is (`File "C:\proj\stats.py"`, `tests\test_x.py:13:`, `tests/test_x.py::test_a`), a copy runs in
        # the work folder, whose path the steps above took out (`File "stats.py"`); one failure, read one way. A
        # folder that leads elsewhere stays (`pkg_b/test_x.py` is another file of the same name). First the input's
        # own folders as they are (a blank in them too: `C:\Users\Jo Smith\...`), then any other spelling, relative
        # to where whittle runs or a folder above it, checked against the input's paths (leads_to_input).
        flags = re.I if os.name == 'nt' else 0
        names = '|'.join(re.escape(n) for n in sorted(set(self.raw_names), key=len, reverse=True))
        start = r'(?<![^\s"\'`(\[<>=,;])'
        own = []
        for path in sorted(self.paths, key=len, reverse=True):
            parts = [re.escape(p) for p in re.split(r'[\\/]+', os.path.dirname(path)) if p]
            if parts:
                lead = r'[/\\]+' if path.startswith(('/', '\\')) else ''
                own.append(lead + r'[/\\]+'.join(parts))
        # a URL's scheme takes its slashes only before a drive (`file:///C:/...`); before a POSIX folder they are the
        # folder's (`file:///srv/...`): split between the two, `file:` and 64 KB of slashes took 2.6 s
        self._own_folder_re = re.compile(
            rf'{start}(?:file:(?:/*(?=[A-Za-z]:)|(?=[/\\])))?(?:{"|".join(own)})[/\\]+(?=(?:{names})(?![\w.-]))',
            flags) if own and names else None
        self._folder_re = re.compile(
            rf'{start}((?:file:)?(?:[A-Za-z]:)?(?:{FOLDER_PART})+)({names})(?![\w.-])', flags) if names else None
        # a pytest test id whose file part pytest wrote with `::` for each folder (GitHub's Windows runner:
        # `::::Users::runneradmin::...::whittle-x::3380::test_x.py::test_a`): its last segment that is the input's
        # name ends the file part
        self._id_re = re.compile(rf'{start}((?:[^\s"\'():]*::)+)({names})(?=::[^\s:])', flags) if names else None
        # the one name a single input has (not a tree, nor two files of other names), for pytest's empty file part
        bare = {os.path.normcase(n) for n in self.raw_names if not WHITTLED.search(n)}
        self.only_name = None if self.relative_is_input or len(bare) != 1 else next(
            n for n in self.raw_names if not WHITTLED.search(n))

    def leads_to_input(self, folder, name):
        """Does `folder` as an output printed it (`tests/`, `..\\proj\\`, `C:/proj/`, `file:///srv/app/`), with
        `name` after it, name the input, or whittle's work folder (which holds only copies of it)?"""
        key = (folder, name)
        found = self.leads.get(key)
        if found is None:
            parts = [p for p in re.split(r'[\\/]+', folder) if p]
            scheme = re.match(r'file:/*', folder)
            if scheme:
                rest = folder[scheme.end():]
                folder = rest if re.match(r'[A-Za-z]:', rest) else '/' + rest
            whole = folder + name
            tries = [whole] if os.path.isabs(whole) or ABSOLUTE.match(whole) else \
                [os.path.join(base, whole) for base in self.bases]
            found = bool(self.root_name) and any(p.lower() == self.root_name.lower() for p in parts) \
                or any(os.path.normcase(os.path.abspath(t)) in self.paths for t in tries)
            if len(self.leads) >= 4096:
                self.leads.clear()
            self.leads[key] = found
        return found

    def _input_folder(self, match):
        return match[2] if self.leads_to_input(match[1], match[2]) else match[0]

    def _input_test_id(self, match):
        return match[2] if self.leads_to_input(match[1].replace('::', '/'), match[2]) else match[0]

    def normalize(self, text):
        """Rewrite whittle's own work/run folder paths to the input's place and saved answer
        spellings (with/without extension, dotted, quoted, class stem, lower-cased) to the
        original name, without touching real folders or genuinely different module/file names."""
        if not text:
            return text
        if self._abs_re is not None:
            text = self._abs_re.sub('', text)
        if self._rel_re is not None:
            text = self._rel_re.sub('', text)
        if self._dot_re is not None:
            text = self._dot_re.sub('', text)
        for pattern, repl in self._saved_subs:
            text = pattern.sub(lambda m, r=repl: _match_case(m.group(0), r), text)
        if self._own_folder_re is not None:
            text = self._own_folder_re.sub('', text)
        if self._folder_re is not None:
            text = self._folder_re.sub(self._input_folder, text)
        if '::' in text:
            if self._id_re is not None:
                text = self._id_re.sub(self._input_test_id, text)
            if self.only_name:
                text = EMPTY_FILE_PART.sub(lambda m: (m[1] or '') + self.only_name, text)
        return text

    def is_input(self, file_path):
        if not file_path:
            return True
        path = file_path.strip()
        if not path or path.startswith('<') or path in ('[eval]', '(file)', '(eval)', '-e', 'stdin'):
            return True
        if self.root_name:
            parts = path.replace('\\', '/').split('/')
            if any(p.lower() == self.root_name.lower() for p in parts):
                return True
        is_abs = os.path.isabs(path) or bool(ABSOLUTE.match(path))
        if self.relative_is_input and not is_abs:
            return True
        norm = os.path.normcase(os.path.abspath(path)) if is_abs else None
        if norm:
            for root in (self.temp, self.real_temp):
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


def work_folder_error(text, inputs=None):
    """If `text` reports a failure about a whittle work folder (another whittle's vanished folder,
    or this whittle's own work/run folder itself — never a normal candidate file inside it or an
    ancestor folder of the user's input), return that folder's name; else None."""
    if not text:
        return None
    clean = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    own = (inputs.root_name or '').lower() if inputs is not None else ''
    ancestors = inputs.ancestors if inputs is not None else set()
    extra = re.compile(rf'(?<![\w.-]){re.escape(own)}(?![\w.-])', re.I) \
        if own and not WHITTLE_DIR.fullmatch(own) else None
    for line in clean.split('\n'):
        if not WORK_ERR_LINE.search(line):
            continue
        for pat in (WHITTLE_DIR, extra):
            if pat is None:
                continue
            for m in pat.finditer(line):
                name = m.group(0)
                low = name.lower()
                if low != own:
                    if low not in ancestors:
                        return name
                elif WORK_DIR_END.match(line[m.end():]):
                    return name
    return None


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


def go_panic(text, inputs=None):
    """Go's crash as a Failure: its `panic: ` (or `fatal error: `) message and the lines of it up to the blank one over
    its goroutines (` [recovered]` and each `\\tpanic: ` raised while it ran), and the innermost frame of the first
    goroutine that is the program's (not Go's runtime nor its test runner), with its place when that is not the input.
    None when the output holds no such crash. Read by its frame line alone, `index out of range [12] with length 10`
    and a nil dereference on one line were one failure (c36)."""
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


def is_launcher_error(statement):
    """Does an exception's statement only report that a child command or process exited non-zero, rather than a failure
    in the program itself?"""
    head = ' '.join(line.strip() for line in statement[:3] if line.strip())[:2000]
    return bool(LAUNCHER_TYPE.search(head) or LAUNCHER_HEAD.search(head))


def strip_launcher_blocks(lines):
    """Return `lines` with any launcher-only exception blocks (Python tracebacks, stacked JS/Java/Ruby/C# stacks, or
    unframed lines whose exception matches `is_launcher_error`) removed, so the child's own failure can be read."""
    drop = [False] * len(lines)
    cur = 0
    while cur < len(lines):
        if lines[cur].rstrip() != TRACEBACK:
            cur += 1
            continue
        tb = cur
        cur += 1
        while cur < len(lines) and lines[cur][:1].isspace():
            cur += 1
        msg_start = cur
        while cur < len(lines):
            if lines[cur].strip():
                if lines[cur].rstrip() == TRACEBACK:
                    break
                if cur > msg_start and not (
                        lines[cur][:1].isspace() or lines[cur - 1].rstrip().endswith(':')
                        or cur + 1 < len(lines) and lines[cur + 1][:1].isspace() and lines[cur + 1].strip()):
                    break
                cur += 1
            else:
                break
        if is_launcher_error(lines[msg_start:cur]):
            for k in range(tb, cur):
                drop[k] = True
    stack = []
    for idx, line in enumerate(lines):
        stack.append(bool(FRAME_LINE.match(line) or RUBY_FRAME_LOC.match(line)
                          or idx and stack[idx - 1] and BETWEEN_FRAMES.match(line)))
    idx = 1
    while idx < len(lines):
        if stack[idx] and not stack[idx - 1]:
            end = idx
            while end < len(lines) and stack[end]:
                end += 1
            start = idx
            while start and lines[start - 1].strip() and not stack[start - 1]:
                start -= 1
            for k in range(idx - 1, start - 1, -1):
                if SOURCE_LINE.match(lines[k]) or MARKER.fullmatch(lines[k]):
                    start = k + 1
                    break
            statement = [ln for ln in lines[start:idx] if not is_log_noise(ln)]
            err_at = [n for n, line in enumerate(statement) if names_error(line) or DIAG_ERR.match(line)]
            named_at = [n for n, line in enumerate(statement) if NAMED.search(line)]
            lead = err_at[0] if err_at else (named_at[0] if named_at else 0)
            stmt_start = start
            if not err_at:
                over = head_above(lines, stack, start)
                if over is not None and (over[1] or not named_at):
                    stmt_start = over[0]
                    statement = [ln for ln in lines[stmt_start:idx] if not (is_log_noise(ln) or code_frame(ln))]
                    lead = 0
            else:
                target_line = statement[lead]
                for k in range(start, idx):
                    if lines[k] == target_line:
                        stmt_start = k
                        break
            if statement and is_launcher_error(statement[lead:]):
                lo, hi = stmt_start, end
                top = lo - 1
                while top >= 0 and not lines[top].strip():
                    top -= 1
                if top >= 2 and MARKER.fullmatch(lines[top]) and NODE_THROW_LOC.match(lines[top - 2]):
                    lo = top - 2
                if hi > idx and lines[hi - 1].rstrip().endswith('{'):
                    close = hi
                    while close < min(len(lines), hi + 40) and lines[close].strip() != '}':
                        close += 1
                    if close < len(lines) and lines[close].strip() == '}':
                        hi = close + 1
                tail = hi
                while tail < len(lines) and not lines[tail].strip():
                    tail += 1
                if tail < len(lines) and NODE_VERSION.match(lines[tail]):
                    hi = tail + 1
                for k in range(lo, hi):
                    drop[k] = True
            idx = end
            continue
        idx += 1
    for k, line in enumerate(lines):
        if not drop[k] and is_launcher_error([line]):
            drop[k] = True
    return [line for k, line in enumerate(lines) if not drop[k]]


def rust_panic(lines, place):
    """A Rust panic (`thread '...' panicked at file:line:col:` and its message lines underneath, up to a blank line,
    Rust's `note: run with `RUST_BACKTRACE=` hint, or an anchored driver trailer like cargo's
    `error: process didn't exit successfully:`)."""
    at = next((i for i in range(len(lines) - 1, -1, -1) if RUST_PANIC_LOC.match(lines[i])), None)
    if at is None:
        return None
    end = at + 1
    while end < len(lines) and lines[end].strip() and not RUST_PANIC_END.match(lines[end]):
        end += 1
    said = [line.rstrip() for line in lines[at:end]]
    return Failure(said, [], place, [], 'line')


def _stack_header_frames(below, inputs):
    """Extract the innermost user frame from GHC `called at` or Lua `file:line: in ...` stack lines."""
    ghc = [m.groups() for line in below for m in (GHC_FRAME.match(line),) if m]
    if ghc:
        user = [f for f in ghc if not GHC_RUNTIME.search(f[3]) and not GHC_RUNTIME.search(f[1])]
        func, path, number, _ = (user or ghc)[0]
        if inputs is not None and not inputs.is_input(path):
            return [f'{func} ({base_of(path)}:{number})']
        return [func]
    lua = [m.groups() for line in below for m in (LUA_FRAME.match(line),) if m]
    if lua:
        path, number, fn, fallback = lua[0]
        func = fn or fallback
        if inputs is not None and not inputs.is_input(path):
            return [f'{func} ({base_of(path)}:{number})']
        return [func]
    return []


def stack_header_failure(lines, inputs=None):
    """A runtime error whose message sits directly above a stack header (`CallStack (from HasCallStack):`, Lua's
    `stack traceback:`, Julia's `Stacktrace:`, generic `Stack trace:` / `Backtrace:`) and whose frames follow it.
    None when there is no such header with both a message above and at least one frame line below."""
    for i in range(len(lines) - 1, 0, -1):
        if not STACK_HEADER.match(lines[i]):
            continue
        below = []
        for line in lines[i + 1:i + 40]:
            if not line.strip():
                break
            below.append(line)
        if not below:
            continue
        if GHC_FRAME.match(lines[i - 1]) or LUA_FRAME.match(lines[i - 1]):
            continue
        top = i - 1
        while top >= 0 and not lines[top].strip():
            top -= 1
        if top < 0:
            continue
        start = top
        if lines[top][:1].isspace():
            while start > 0 and lines[start - 1].strip() and lines[start - 1][:1].isspace():
                start -= 1
            if start > 0 and lines[start - 1].strip():
                start -= 1
        elif not (STACK_MSG_PREFIX.match(lines[top]) or STACK_MSG_HEAD.match(lines[top])):
            for k in range(top - 1, max(-1, top - 4), -1):
                if not lines[k].strip():
                    break
                if STACK_MSG_PREFIX.match(lines[k]) or STACK_MSG_HEAD.match(lines[k]):
                    start = k
                    break
        raw_said = [line.strip() for line in lines[start:top + 1] if line.strip() and not is_log_noise(line)]
        if not raw_said:
            continue
        above = '\n'.join(line for line in lines[max(0, i - 40):i] if not is_log_noise(line))
        if SAID.search(above) or any(
                not LUA_FRAME.match(line) and (FRAME_LINE.match(line) or RUBY_FRAME_LOC.match(line))
                for line in below):
            return None
        first = STACK_MSG_PREFIX.sub('', raw_said[0], count=1).strip()
        said = [first or raw_said[0]] + raw_said[1:]
        frames = _stack_header_frames(below, inputs)
        # under a generic Backtrace:/Stack trace: header with no parsed frames, defer so multi-line headings and frames stay intact
        if not frames and GENERIC_STACK_HEADER.match(lines[i]):
            return None
        return Failure(said, [], frames, [], 'exception')
    return None


def single_failure(text, inputs=None, _peeled=False):
    """Parse one failure (a whole non-runner run, or one failing test's body)."""
    go = go_panic(text, inputs)
    if go:
        return go
    panic = RUST_PANIC_LOC.search(text)
    trace = panic and RUST_BACKTRACE.search(text, panic.end())
    # read the panic alone: its backtrace's `at x.rs:30` lines read as frames under errors `8: f`
    if trace:
        text, trace = text[:trace.start()], text[trace.end():]
    lines = text.split('\n')
    grind = memcheck(lines, inputs) or sanitizer_report(lines, inputs)
    if grind:
        return grind
    headed = stack_header_failure(lines, inputs)
    if headed:
        return headed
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
        if not _peeled and said and not tests and all(is_launcher_error(s) for s in [said] + causes):
            peeled = strip_launcher_blocks(lines)
            if peeled != lines:
                inner = single_failure('\n'.join(peeled), inputs, _peeled=True)
                if inner.form == 'exception':
                    # keep the launcher statement (and its exit status) as a cause so an earlier handled exception never hides a different child exit
                    return Failure(inner.said, list(inner.causes) + [said], inner.frames, inner.tests, inner.form)
                if inner.form == 'diagnostic' or (
                        inner.form == 'line' and inner.said and not is_log_noise(inner.said[0])
                        and not WARNING_LINE.search(inner.said[0])):
                    return inner
        return Failure(said, causes, frames or place, tests, 'exception')
    if panic:
        found = rust_panic(lines, place)
        if found:
            return found
    for i, line in enumerate(lines):
        diag = DIAGNOSTIC.match(line)
        # a bare `error:` on a driver's own line (`error: Command failed`, `error: failed to ...`) is not the error;
        # one with a code (rustc's `error[E0599]: ...`) always is
        if diag and not SUMMARY.search(line) \
                and not (diag['bare'] and '[' not in diag['bare'] and WRAPPER.search(line)):
            kind = next(diag[form] for form in DIAGNOSTIC_KINDS if diag[form])
            message = project_tail(diag['message']) if diag['paren'] else diag['message']
            return Failure([f'{kind}: {message}'] + notes(lines[i + 1:], inputs),
                           [], [], [], 'diagnostic')
        header = HEADER.match(line)
        if header and notes(lines[i + 1:], inputs):  # first error, message under header
            said = [f'{header[1]}: ' + ' '.join(notes(lines[i + 1:], inputs))]
            return Failure(said, [], [], [], 'diagnostic')
        banner = BANNER_DIAG.match(line)
        if banner:
            body = block_body(lines[i + 1:], allow_blank=True, limit=4)
            head = f'{banner[1].strip()}: ' + ' '.join(body) if body else banner[1].strip()
            return Failure([head], [], [], [], 'diagnostic')
        webpack = WEBPACK_ERR.match(line)
        if webpack:
            body = block_body(lines[i + 1:], allow_blank=False, limit=3)
            head = 'ERROR: ' + ' '.join(body) if body else f'ERROR in {webpack[1].strip()}'
            return Failure([head], [], [], [], 'diagnostic')
        esbuild = ESBUILD_ERR.match(line)
        if esbuild:
            return Failure([f'ERROR: {esbuild[1]}'] + notes(lines[i + 1:], inputs),
                           [], [], [], 'diagnostic')
        cmake = CMAKE_ERR.match(line)
        if cmake:
            body = block_body(lines[i + 1:], allow_blank=True, limit=4)
            message = ([cmake[1].strip()] if cmake[1].strip() else []) + body
            return Failure(['CMake Error: ' + ' '.join(message) if message else 'CMake Error'],
                           [], [], [], 'diagnostic')
        link = LINK_ERROR.search(line) or MSVC_LINK.match(line)
        if link:
            return Failure([f'{link[1]}: {link[2]}' if link.re is MSVC_LINK else f'error: {link[1]}'],
                           [], [], [], 'diagnostic')
        if APPLE_UNDEFINED.match(line) and i + 1 < len(lines) and APPLE_SYMBOL.match(lines[i + 1]):
            return Failure([f'error: undefined symbol {APPLE_SYMBOL.match(lines[i + 1])[1]}'], [], [], [], 'diagnostic')
        tool = TOOL_ERROR.match(line)
        if tool and not SUMMARY.search(line) and not WRAPPER.search(line) and not is_log_noise(line):
            return Failure([f'{tool[1]}: {tool[2]}'] + notes(lines[i + 1:], inputs),
                           [], [], [], 'diagnostic')
        lint = LINT_DIAG.match(line)
        if lint and not SUMMARY.search(line):
            return Failure([f'{lint[1]}: {lint[2]}'], [], [], [], 'diagnostic')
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


def project_tail(line):
    """A line of MSBuild's without the project it ends with: `... context [C:\a\b\app.csproj]` reads `... context
    [app.csproj]`, the project's name only (the same error of a project in another folder is the same error; another
    project is another). A line with no project is as it was."""
    line = line.rstrip()
    found = MSBUILD_PROJECT.search(line)
    return line if not found else f'{line[:found.start()].rstrip()} [{base_of(found[1])}]'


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
    taking in too much can only make whittle stricter."""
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
        block = lines[start:i][:1] + [l for l in lines[start + 1:i] if l[:1].isspace() or not is_log_noise(l)]
        if linked and chains:
            chains[-1].insert(0, block)
        else:
            chains.append([block])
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
            for k in range(i - 1, start - 1, -1):
                if SOURCE_LINE.match(lines[k]) or MARKER.fullmatch(lines[k]):
                    start = k + 1
                    break
            statement = [l for l in lines[start:i] if not is_log_noise(l)]
            err_at = [n for n, line in enumerate(statement)
                      if names_error(line) or DIAG_ERR.match(line)]
            named_at = [n for n, line in enumerate(statement) if NAMED.search(line)]
            first = err_at[0] if err_at else (named_at[0] if named_at else 0)
            if not err_at:  # the message may begin above a blank line
                above = head_above(lines, stack, start)
                if above is not None:
                    head, names_an_error = above
                    if names_an_error or not named_at:
                        statement = [l for l in lines[head:i] if not is_log_noise(l) and not code_frame(l)]
                        first = 0
            if statement:
                statements.append(statement[first:])
    errors = [n for n, statement in enumerate(statements) if not CAUSE_MARK.match(statement[0])]
    if errors and all((DIAG_ERR.match(statements[n][0]) or NOTE_LINE.match(statements[n][0]))
                      and not any(ASSERT_LINE.match(l) for l in statements[n])
                      for n in errors):
        return []  # compiler `error:`/`note:` blocks (bun build): let DIAGNOSTIC pick first error
    return statements[errors[-1]:] if errors else []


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


def block_body(lines, allow_blank=False, limit=4):
    """Collect the non-source, non-marker detail lines under a banner/webpack/CMake error header."""
    body, seen_blank = [], False
    for line in lines:
        s = line.strip()
        if not s:
            if not allow_blank or (body and seen_blank):
                break
            seen_blank = True
            continue
        if BANNER_DIAG.match(line) or WEBPACK_ERR.match(line) or CMAKE_ERR.match(line) \
                or SUMMARY.search(line):
            break
        if SOURCE_LINE.match(line) or GUTTER.fullmatch(line) or CARET_LINE.match(line):
            continue
        body.append(s)
        if len(body) >= limit:
            break
    return body


def notes(lines, inputs=None):
    """What a compiler prints under its error to say more (javac `symbol:`/`location:`, rustc's
    `^^^^ expected i32, found ...`, gcc/clang/mypy/rustc `note:` / `help:`, external `-->` spans),
    up to the first unrelated line at the margin or the next diagnostic/linter entry. Copied source
    lines (numbered `12 | ...` or bare lines right above a `^`/`~` caret line) and input `-->`
    locations change as the input shrinks, so they are skipped."""
    said, idx, n = [], 0, len(lines)
    while idx < n:
        line = lines[idx]
        if DIAGNOSTIC.match(line) or LINT_LINE.match(line) or BANNER_DIAG.match(line) \
                or LINT_DIAG.match(line):
            break
        # javac / older gcc/clang bare copied source line followed by a caret/tilde marker line
        if idx + 1 < n and line.strip() and not NOTE_LINE.match(line) \
                and not SOURCE_LINE.match(line) and CARET_LINE.match(lines[idx + 1]):
            idx += 2
            continue
        note = NOTE_LINE.match(line)
        if note:
            if note['file'] and inputs is not None and not inputs.is_input(note['file']):
                place = f"{base_of(note['file'])}:{note['line']}"
                said.append(f"{place}: {note['kind']}: {note['msg']}")
            else:
                said.append(f"{note['kind']}: {note['msg']}")
            idx += 1
            continue
        if not (line[:1].isspace() or SOURCE_LINE.match(line)):
            break
        if SOURCE_LINE.match(line):
            idx += 1
            continue
        arrow = SPAN_ARROW.match(line)
        if arrow:
            if inputs is not None and not inputs.is_input(arrow[1]):
                said.append(f'at {base_of(arrow[1])}:{arrow[2]}')
            idx += 1
            continue
        if line.lstrip().startswith('-->'):
            idx += 1
            continue
        gutter = GUTTER.match(line)
        text = line[gutter.end():] if gutter else line
        if text.strip():
            said.append(text.strip())
        idx += 1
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
    quiet_telling = [i for i in telling if not is_log_noise(lines[i])] or telling
    # a driver's line over the errors is none: the first of them is the error
    # (perl -c: `Global symbol ... at x.pl line 21.`)
    real = [i for i in quiet_telling if not WRAPPER.search(lines[i])]
    if len(real) < len(quiet_telling):
        perl = [i for i in written if PERL_AT.search(lines[i]) and not WRAPPER.search(lines[i])]
        real = sorted(real + perl)[:1]
    drivers_only = bool(quiet_telling) and not real  # `make: *** ... Error 1` and no error under it: a weak target
    located = [i for i in written if LOCATED.match(lines[i])][:1]
    at = (real or quiet_telling or erring or located or written)[-1]
    kind = 'summary' if drivers_only else 'line' if (telling or located) else 'summary' if erring else 'last'
    end = at + 1
    goes_on = lines[at].endswith(':')
    base = indent(lines[at])
    while end < len(lines) and lines[end].strip() \
            and not (indent(lines[end]) <= base and DRIVER_TRAILER.match(lines[end])) \
            and (goes_on or indent(lines[end]) > base):
        end += 1
    return [project_tail(line) for line in lines[at:end]], kind


def says_only_error(line):
    """Does an error-looking line say only that (`==N==ABORTING`, `FAILED`), with no other word of three letters or
    more?"""
    return all(ERRORISH.search(word) for word in LONG_WORD.findall(line))
