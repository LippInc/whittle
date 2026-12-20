"""Choosing what one run's output says went wrong: decides among traces, launcher-peeled child failures, runtime stack
headers (GHC, Lua, Julia), Rust panics, compiler/linker/linter diagnostics and their notes, and fallback error lines.
fingerprint.py turns the resulting Failure into the fingerprints that are compared."""
import os
import re

from .text import indent
from .masking import mask
from .scope import base_of
from .traces import (
    BETWEEN_FRAMES,
    CHAINED,
    DIAG_ERR,
    ERRORISH,
    EXCEPTION,
    FAILED_TEST,
    FRAME_LINE,
    GUTTER,
    MAIN_THREAD,
    MARKER,
    NAMED,
    NOTE_LINE,
    RUBY_FRAME_LOC,
    RUST_BACKTRACE,
    RUST_PANIC_LOC,
    SAID,
    SOURCE_LINE,
    TRACEBACK,
    Failure,
    aggregate,
    at_frames_with_loc,
    code_frame,
    extract_frames,
    frame_only,
    go_panic,
    head_above,
    is_log_noise,
    memcheck,
    names_error,
    panic_place,
    pytest_e_block,
    python_chain,
    said_lines,
    sanitizer_report,
    stacked_chain,
)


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
# linter coded errors without the word `error` (flake8 `F821`, pylint `E0602:`, ruff `E402`)
LINT_DIAG = re.compile(
    r'^\s*(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:\s+([EF]\d{3,4}):?\s+(\S(?:.*\S)?)$'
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
# `Command failed with exit code 1` (execa, yarn, pnpm) and `Command failed with status (2)` (Rake), those two forms
# only: an application's own `WorkflowError: Command failed with status FAILED: payment declined` and
# `CommandRejectedException: Command failed with status REJECTED: ...` say a business status in those words
LAUNCHER_HEAD = re.compile(r'(?:^|(?<![\w.$])Error:\s+)Command failed:|\bCommand failed with (?:exit code \d+|status \(\d+\))')
# Node's `Error: Command failed:` alone: also an application's own error can say it (`Command failed: PlaceOrder
# rejected`), so it is a launcher only where the output shows node's child_process
NODE_BARE_HEAD = re.compile(r'^(?:Error:\s+)?Command failed:')
NODE_CHILD_PROCESS = re.compile(r'\bnode:child_process\b|\bChildProcess\.exithandler\b|^\s+(?:status: \d+,|cmd: [\'"])', re.M)
# a logger's record header right above a traceback or an exception line: an exception the program caught and logged
# (Python's `ERROR:name: message`, JUL's `WARNING: message`, log4j's `10:00:01 [main] ERROR com.app.Run - ...`,
# structlog's `2026-12-20T10:00:01Z [error    ] upload failed` in lower case between brackets), then went on from,
# so it is not what failed the run. Not INFO/DEBUG/TRACE/FINE/CONFIG: a record of such a level over a traceback is
# nearly always a program's last progress line before it crashed (a child whose command names no file then read as
# one failure with every other crash of its: review 4's D-40 without raised_in_child() to vouch for the file)
LOGGED_EXCEPTION = re.compile(
    r'^(?:(?:ERROR|CRITICAL|WARNING|EXCEPTION):[\w.]+:.*'
    r'|(?=\S).*\b(?:ERROR|CRITICAL|FATAL|SEVERE|WARN(?:ING)?)\b.*'
    r'|(?=\S).*\[(?:error|exception|critical|fatal|warning)\s*\].*)\n'
    r'(?:Traceback \(most recent call last\):|(?:[\w$]+\.)*[A-Z][\w$]*(?:Error|Exception)\b)', re.M)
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
PAYLOAD_TRAILER = re.compile(r'^\s*(?:npm (?:ERR!|error)|(?:error:?\s+)?Command failed)', re.I)
NODE_VERSION = re.compile(r'^\s*Node\.js v\d')
NODE_THROW_LOC = re.compile(r'^\s*(?:node:[^\s:]+|[^\s:]+\.[cm]?js):\d+\s*$')
# a runtime's stack header printed directly under its error message (GHC CallStack, Lua, Julia, generic Backtrace)
STACK_HEADER = re.compile(
    r'^\s*(?:CallStack \(from [^)\n]+\)|stack traceback|Stacktrace|Stack trace|Backtrace):\s*$',
    re.I,
)
RLANG_HEAD = re.compile(r'^(?:Error in |Caused by error|! )')
GENERIC_STACK_HEADER = re.compile(r'^\s*(?:Stack trace|Backtrace):\s*$', re.I)
HAS_WORD = re.compile(r'\w')
# `ledger.c:40` in a frame line of no known form
FRAME_PLACE = re.compile(r'((?:[A-Za-z]:)?[^\s:"\'(),\[\]<>|]*\.[A-Za-z]\w{0,5}):\d+')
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
# MSBuild's project, after each diagnostic: `x.cs(25,3): error CS0103: msg [C:\src\app\app.csproj]`, or
# `[...app.csproj::TargetFramework=net8.0]` of a multi-targeting project; its folder is where the build ran
MSBUILD_PROJECT = re.compile(r' \[([^\[\]]*\.(?:\w*proj|slnx?|targets|props))(?:::[^\[\]]*)?\]$', re.I)
LONG_WORD = re.compile(r'[^\W\d_]{3,}')  # a word of three letters or more


def is_launcher_error(statement):
    """Does an exception's statement only report that a child command or process exited non-zero, rather than a failure
    in the program itself?"""
    head = ' '.join(line.strip() for line in statement[:3] if line.strip())[:2000]
    return bool(LAUNCHER_TYPE.search(head) or LAUNCHER_HEAD.search(head))


def launcher_only(said, causes, text):
    """Is the failure only a launcher's, a statement that says a child command exited non-zero and nothing of its own,
    so the child's own failure in the output (`text`) should be read instead? Node's bare `Error: Command failed:` is
    one only where the output shows node's child_process (its frames, the error's `status:` or `cmd:` line): an
    application's own error can say the same words."""
    if not all(is_launcher_error(s) for s in [said] + causes):
        return False
    return bool(NODE_CHILD_PROCESS.search(text)) or not all(
        NODE_BARE_HEAD.match(s[0].strip()) and not LAUNCHER_TYPE.search(s[0]) for s in [said] + causes)


def logged_exception(lines, statement):
    """Is the exception read from `lines`, whose statement lines are `statement`, one a logger printed for the program
    (`LOGGED_EXCEPTION`: its record header right above the traceback, or above the exception line)? The program caught
    that one and went on, so it is not the failure. One logged earlier elsewhere in `lines` does not count: the child's
    own failure after it still leads. A statement that is not found in `lines` as it stands (a sanitizer's report, an
    aggregate's) is one if `lines` holds any such block."""
    whole = '\n'.join(lines)
    if not statement or not isinstance(statement[0], str):
        return bool(LOGGED_EXCEPTION.search(whole))
    mine = [i for i, line in enumerate(lines) if line.strip() == statement[0].strip()]
    if not mine:
        return bool(LOGGED_EXCEPTION.search(whole))
    top = mine[-1]
    k = top
    while k and lines[k - 1][:1].isspace():  # the frames of its traceback
        k -= 1
    if k and lines[k - 1].rstrip() == TRACEBACK:
        top = k - 1
    # a chain: each traceback above the last one follows Python's `The above exception was the direct cause of ...`
    while top and lines[top].rstrip() == TRACEBACK:
        k = top - 1
        while k >= 0 and not lines[k].strip():
            k -= 1
        if k < 0 or not CHAINED.match(lines[k]):
            break
        while k >= 0 and lines[k].rstrip() != TRACEBACK:
            k -= 1
        if k < 0:
            break
        top = k
    return bool(top and LOGGED_EXCEPTION.search('\n'.join(lines[top - 1:top + 1])))


CHILD_FILE = re.compile(r'^\s+File "([^"]+)"|^\s+at (?:.*\()?([^\s()]+?\.[cm]?[jt]sx?):\d+')


def raised_in_child(lines, statement, launcher):
    """Was the exception whose statement is `statement` raised in a file the launcher's command names
    (`['python', 'child.py']`, `node child.js`)? Then it is the child's own failure, logged before it exited or not."""
    if not statement or not isinstance(statement[0], str) or not launcher:
        return False
    mine = [i for i, line in enumerate(lines) if line.strip() == statement[0].strip()]
    if not mine:
        return False
    k, files = mine[-1], []
    while k and lines[k - 1][:1].isspace():  # Python: the frames above the statement
        k -= 1
        found = CHILD_FILE.match(lines[k])
        if found:
            files.append(found[1] or found[2])
    k = mine[-1] + 1
    while k < len(lines) and lines[k][:1].isspace():  # JavaScript: the frames under it
        found = CHILD_FILE.match(lines[k])
        if found:
            files.append(found[1] or found[2])
        k += 1
    command = ' '.join(launcher)
    return any(re.search(r'(?<![\w.-])' + re.escape(base_of(f)) + r'(?![\w.-])', command) for f in files)


# tools that run no program of their own: a Python traceback or a Java stack printed before the launcher's traceback
# was not theirs (see launcher_own())
LEAF_TOOL = re.compile(r'^(?:rsync|git|curl|wget|ssh|scp|sftp|tar|zip|unzip|7z|gzip|ffmpeg|convert|magick|gcc|cc|clang'
                       r'|g\+\+|javac|jar|cmake)(?:\.exe)?$', re.I)
COMMAND_PROGRAM = re.compile(
    r"Command '\['?\"?([^\s'\",]+)"  # Python's `Command '['rsync', '-a', ...]'`
    r"|Command failed(?::| with exit code \d+): ([^\s'\"]+)"  # node's child_process, execa
    r"|Process 'command ([^\s']+)")  # Gradle's ExecException


def traced_as(lines, statement):
    """How the exception whose statement is `statement` prints its frames in `lines`: 'python' (a traceback, the frames
    above the error), 'stacked' (`at ...` frames under the error, as Java, JavaScript and C# print), or None when it
    is not found or has neither right around it."""
    if not statement or not isinstance(statement[0], str):
        return None
    mine = [i for i, line in enumerate(lines) if line.strip() == statement[0].strip()]
    if not mine:
        return None
    k = mine[-1]
    while k and lines[k - 1][:1].isspace():  # the frames above the statement: a Python traceback's
        k -= 1
    if k and lines[k - 1].rstrip() == TRACEBACK:
        return 'python'
    if any(FRAME_LINE.match(line) for line in lines[mine[-1] + 1:mine[-1] + 4]):
        return 'stacked'
    return None


def other_runtime(lines, statement, launcher_python):
    """Is the exception whose statement is `statement` printed as another runtime prints its traces than the
    launcher's own (`launcher_python`: the launcher's was a Python traceback)? A Python program does not print
    `at com.app.Import.row(Import.java:40)`, so a Java stack over a Python launcher's traceback is the child's
    (`java -jar imp.jar`: no source file is named for raised_in_child() to find), logged by the child before it
    exited or not: its last word before a non-zero exit is its failure (review 4, D-43, D-57)."""
    kind = traced_as(lines, statement)
    return bool(kind and (kind == 'python') != bool(launcher_python))


def launcher_own(lines, statement, launcher):
    """Was the exception whose statement is `statement` printed by the launcher program itself, before it ran its
    command? So it is when that command is a tool that runs no program of its own (LEAF_TOOL: rsync, git, a
    compiler): a traceback over `subprocess.CalledProcessError: Command '['rsync', ...]'` is not rsync's. The program
    caught it and went on (its launcher traceback follows), so it is not the failure, whether a logger printed it
    or `traceback.print_exc()` did with no header to tell it by (review 4, S-52)."""
    if not launcher or not isinstance(launcher[0], str):
        return False
    found = COMMAND_PROGRAM.search(launcher[0])
    program = found and next((part for part in found.groups() if part), None)
    return bool(program and LEAF_TOOL.match(os.path.basename(program.replace('\\', '/'))) and traced_as(lines, statement))


def chain_of(lines):
    """Do `lines` hold what single_failure() reads an exception from: a traceback, or an error printed above its
    frames (Java, JavaScript, C#, Ruby)? fingerprint.Lines reads an output's first error from that failure on when
    so (ends_run()): what the program printed before it is no error of the run. False for a report read another way
    (valgrind's first error, a sanitizer's, a Rust panic's), a bare error line, a test runner's: the first error
    there is still the output's first line that looks like one."""
    return bool(python_chain(lines) or stacked_chain(lines))


def frames_under(lines, statement, inputs):
    """The frames printed under a statement (errors printed above their frames, as Java, JavaScript and C# do), when the
    statement is found in `lines`: those of its own stack, not of one printed earlier, an exception the program caught
    and logged with its frames. [] for any other layout (Python prints the frames above the error) or when the
    statement is not found."""
    if not statement or not isinstance(statement[0], str):
        return []
    at = [i for i, line in enumerate(lines) if line.strip() == statement[0].strip()]
    if not at:
        return []
    rest = '\n'.join(lines[at[-1]:])
    return extract_frames(rest, inputs) if at_frames_with_loc(rest) else []


# node's trailer under an uncaught value that is no Error (`throw 'no rate'`, `throw {code: 1}`): no stack was printed
NODE_THROWN = re.compile(r'^\(Use `node --trace-uncaught\b[^\n]*\)\s*$')
NODE_HEADER = re.compile(r'^((?:[A-Za-z]:)?[^\s:][^:\n]*?\.[cm]?[jt]sx?):(\d+)\s*$')  # `C:\app\prog.js:4` above the line
NODE_VERSION = re.compile(r'^Node\.js v\d')


def node_thrown(lines, inputs):
    """Node's uncaught value that is no Error, which ended the run: the place line (`prog.js:4`), the source line and
    its caret, the value as printed right under the caret (`no rate for XXX`, `{ code: 'E_RATE' }`), then node's
    `(Use `node --trace-uncaught ...` ...)` for a primitive and `Node.js v24`, last in the output. Its message is the
    value and its place the place line: never a stack printed before it, an error the program caught and printed with
    `console.error(err)` (class FM: read as the failure, the row that triggered it had to stay). None when the output
    does not end so (an Error thrown prints a blank line and its stack under the caret: stacked_chain() reads it)."""
    end = len(lines)
    while end and (not lines[end - 1].strip() or NODE_VERSION.match(lines[end - 1]) or NODE_THROWN.match(lines[end - 1])):
        end -= 1
    if not any(NODE_VERSION.match(line) or NODE_THROWN.match(line) for line in lines[end:]):
        return None
    start = end
    while start and lines[start - 1].strip() and not CARET_LINE.match(lines[start - 1]):
        start -= 1
    said = [line.rstrip() for line in lines[start:end]][:6]
    head = start >= 3 and CARET_LINE.match(lines[start - 1]) and NODE_HEADER.match(lines[start - 3])
    if not said or not head or any(FRAME_LINE.match(line) for line in lines[start:end]):
        return None
    place = [f'{base_of(head[1])}:{head[2]}'] if inputs is not None and not inputs.is_input(head[1]) else []
    return Failure(said, [], place, [], 'exception')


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


def ending_panic(text):
    """(start, end) in `text` of the Rust panic that ended the run when more than one thread panicked: the main
    thread's first (a later one of main's is a panic while it unwound), else the last; up to the next panic. Another
    thread's panic, printed before or after it, is none of the failure (class FM: read with it, the message was the
    worker's and the place main's, and the row that made the worker panic had to stay). None for one panic or none."""
    panics = list(RUST_PANIC_LOC.finditer(text))
    if len(panics) < 2:
        return None
    n = next((n for n, found in enumerate(panics) if found[0].startswith("thread 'main'")), len(panics) - 1)
    return panics[n].start(), (panics[n + 1].start() if n + 1 < len(panics) else len(text))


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
        if not frames and GENERIC_STACK_HEADER.match(lines[i]):
            block = lines[max(0, i - 40):i]
            # under a generic Backtrace:/Stack trace: header with no frame of a known form, an R/rlang heading above
            # (`Error in f():`, `Caused by error`, `! msg`) or a compiler diagnostic: defer, the other readers read
            # those whole (their headings and frames told `mutate` from `filter`)
            if any(RLANG_HEAD.match(line) or DIAGNOSTIC.search(line) for line in block):
                return None
            # otherwise the message is the failure, with the first frame line that has a word as its place: read by its
            # last line, two different messages over the same frames were one failure
            frames = [generic_frame(line.strip(), inputs) for line in below if HAS_WORD.search(line)][:1]
        return Failure(said, [], frames, [], 'exception')
    return None


def generic_frame(line, inputs):
    """A frame line of no known form (`#0 ledger_check at ledger.c:40`, `0: abort_on_error`) as a place: masked as a
    message is, so an address or a frame number does not split one failure; the line number stays only of a file that
    is not the input, since the input's lines move as it shrinks."""
    out, at = [], 0
    for found in FRAME_PLACE.finditer(line):
        out.append(mask(line[at:found.start()]))
        out.append(found[0] if inputs is not None and not inputs.is_input(found[1]) else found[1])
        at = found.end()
    out.append(mask(line[at:]))
    return ''.join(out)


def single_failure(text, inputs=None, _peeled=False):
    """Parse one failure (a whole non-runner run, or one failing test's body)."""
    go = go_panic(text, inputs)
    if go:
        return go
    ending = ending_panic(text)
    if ending:
        text = text[ending[0]:ending[1]]
    panic = RUST_PANIC_LOC.search(text)
    trace = panic and RUST_BACKTRACE.search(text, panic.end())
    # read the panic alone: its backtrace's `at x.rs:30` lines read as frames under errors `8: f`
    if trace:
        text, trace = text[:trace.start()], text[trace.end():]
    lines = text.split('\n')
    grind = memcheck(lines, inputs) or sanitizer_report(lines, inputs)
    if grind:
        return grind
    headed = stack_header_failure(lines, inputs) or node_thrown(lines, inputs)
    if headed:
        return headed
    frames = extract_frames(text, inputs)
    tests = sorted(set(FAILED_TEST.findall(text)))
    chained = python_chain(lines)  # Python prints the frames above the error
    chain = chained or stacked_chain(lines)
    if not chained and chain and isinstance(chain[0][0], str):
        # Java's main thread died with no stack of its own (an exception that fills in none, a JIT's preallocated
        # one) after a stack the program printed: that line ended the run, read from it on (class FM)
        main = [i for i, line in enumerate(lines) if MAIN_THREAD.match(line)]
        own = [i for i, line in enumerate(lines) if line.strip() == chain[0][0].strip()]
        if main and own and main[-1] > own[-1]:
            return single_failure('\n'.join(lines[main[-1]:]), inputs, _peeled)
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
    # an error printed above its frames (Java, JavaScript, C#): its frames are the ones under its own statement, not
    # of a stack printed earlier, an exception the program caught and a logger printed with its frames (logged in some
    # runs only, the others read as another failure)
    if said and not chained:
        frames = frames_under(lines, said, inputs) or frames
    # where a Rust panic happened
    place = panic_place(text, trace, inputs) if panic and inputs is not None else []
    if said or frames or tests:
        if not _peeled and said and not tests and launcher_only(said, causes, text):
            peeled = strip_launcher_blocks(lines)
            if peeled != lines:
                inner = single_failure('\n'.join(peeled), inputs, _peeled=True)
                # an exception the program caught and logged before it ran the child is not taken: a retry logged in
                # some runs only made one failure read as two, and shrink refused to start
                if inner.form == 'exception' and (not logged_exception(peeled, inner.said)
                                                  or raised_in_child(peeled, inner.said, said)
                                                  or other_runtime(peeled, inner.said, bool(chained))) \
                        and not launcher_own(peeled, inner.said, said):
                    # keep the launcher statement (and its exit status) as a cause: another child exit is another failure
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


def project_tail(line):
    """A line of MSBuild's without the project it ends with: `... context [C:\a\b\app.csproj]` reads `... context
    [app.csproj]`, the project's name only (the same error of a project in another folder is the same error; another
    project is another). A line with no project is as it was."""
    line = line.rstrip()
    found = MSBUILD_PROJECT.search(line)
    return line if not found else f'{line[:found.start()].rstrip()} [{base_of(found[1])}]'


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
    error line or localized diagnostic, `'code'` for `(no output)` or for a stack alone (`(only a stack trace)`:
    a frame or a separator between frames is never the error line, nor the last line), `'summary'` for only a
    count/bare error line, or `'last'` when whittle read no error-looking line at all and fell back to the last line."""
    lines = [line.rstrip() for line in lines]
    where = frame_only(lines)
    written = [i for i, line in enumerate(lines) if line.strip() and not where[i]]
    if not written:
        return ['(no output)' if not any(line.strip() for line in lines) else '(only a stack trace)'], 'code'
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
    # the lines under it (indented, or after one ending in a colon), never a frame or a separator right under it
    while end < len(lines) and lines[end].strip() and not where[end] \
            and not (indent(lines[end]) <= base and DRIVER_TRAILER.match(lines[end])
                     and not (end == at + 1 and PAYLOAD_TRAILER.match(lines[end]))) \
            and (goes_on or indent(lines[end]) > base):
        end += 1
    return [project_tail(line) for line in lines[at:end]], kind


def says_only_error(line):
    """Does an error-looking line say only that (`==N==ABORTING`, `FAILED`), with no other word of three letters or
    more?"""
    return all(ERRORISH.search(word) for word in LONG_WORD.findall(line))
