"""Test runners' reports: when a run's output is one, every failing test and the lines of its own failure
(pytest, unittest, node --test, cargo test, jest, vitest, mocha, go test, rspec, dotnet test, JUnit/Maven/Gradle,
PHPUnit). Each failing test then counts in the fingerprint, so a run where another test fails is another failure.

Each reader returns [(test name, its lines)], or [] when the output is not that runner's. Most reports are a list of
blocks, each headed by a line that names a test and running to the next such line or to a line that ends the list:
sections() reads those. The rest are laid out otherwise (a head of two lines, a body fenced by --- and ..., a body
known by its indentation, one line per test, a list inside a section) and read on their own."""
import bisect
import re

from .traces import FRAME_LINE, PYTEST_E
from .errors import SUMMARY


TEST_DURATION = re.compile(
    r'\s*(?:\(\d+(?:\.\d+)?\s*(?:ms|s|µs|us|ns)\)|\[<?\s*\d+(?:\.\d+)?\s*(?:ms|s|µs|us|ns)\])\s*$'
)

UNITTEST_HEAD = re.compile(r'^(?:FAIL|ERROR):\s+(\S+)(?:\s+\([^)]+\))?(.*)$')
UNITTEST_DASHES = re.compile(r'^-{10,}\s*$')
UNITTEST_RULE = re.compile(r'^(?:={10,}|-{10,})\s*$')

CARGO_HEAD = re.compile(r'^---- (.+?) (?:stdout|stderr) ----\s*$')
CARGO_END = re.compile(r'^(?:failures:\s*$|test result:)')
CARGO_RUNNING = re.compile(r'^running \d+ tests?\s*$')
CARGO_FAILED = re.compile(r'^test (\S+) \.\.\. FAILED\s*$')

NODE_FAILING = re.compile(r'^\s*[\u2716\u00d7]\s*failing tests:\s*$')
NODE_ITEM = re.compile(r'^(\s*)[\u2716\u00d7]\s+(.+?)\s*$')
NODE_TEST_AT = re.compile(r'^\s*test at \S+:\d+:\d+\s*$')
NODE_MARK = re.compile(r'^(\s*)[\u2716\u00d7\u25b6\u2139\u2714]\s')
TAP_START = re.compile(r'^(?:TAP version \d|1\.\.\d+\s*$)')
TAP_NOT_OK = re.compile(r'^\s*not ok \d+\s*(?:-\s*)?(.*?)\s*$')
TAP_YAML_START = re.compile(r'^\s+---\s*$')
TAP_YAML_END = re.compile(r'^\s+\.\.\.\s*$')
TAP_TIMING = re.compile(r'^\s*(?:duration_ms|time)\s*:')
TAP_DIRECTIVE = re.compile(r'\s*#.*$')  # `# SKIP`, `# TODO` after a test's name

PYTEST_BANNER = re.compile(r'^={3,}\s*(?:FAILURES|ERRORS)\s*={3,}\s*$')
PYTEST_SECTION = re.compile(r'^_{3,}\s+(.+?)\s+_{3,}\s*$')
PYTEST_SECTIONS_END = re.compile(r'^(?:={3,}|!{3,})')
PYTEST_SUMMARY = re.compile(r'^(?:FAILED|ERROR)\s+(?!\()(\S+?)(?:\s+-\s+(.*))?\s*$')

JEST_REPORT = re.compile(r'^\s*(?:Test Suites:|FAIL\s+\S|expect\()')
JEST_BULLET = re.compile(r'^\s*\u25cf\s+(.+?)\s*$')
JEST_END = re.compile(r'^\s*(?:Test Suites:|(?:PASS|FAIL)\s+\S|Ran all test suites)')
VITEST_REPORT = re.compile(r'^\s*(?:Test Files\s+|⎯{3,})')
VITEST_HEAD = re.compile(r'^\s*FAIL\s+(\S.*? > .+?)\s*$')
VITEST_END = re.compile(r'^\s*(?:⎯{3,}|Test Files\s+)')

BUN_REPORT = re.compile(
    r'^(?:bun test v\d|Ran \d+ tests? across \d+ files?\b|\s*\d+\s+expect\(\) calls\s*$|\s*\((?:pass|skip|todo)\)\s)'
)
BUN_FAIL = re.compile(r'^\s*\(fail\)(?:\s+(.*?))?\s*$')
BUN_BOUNDARY = re.compile(
    r'^(?:bun test v\d|(?!\s)[^\r\n|]+\.(?:[jt]sx?|mjs|cjs):\s*$|\s*\((?:pass|skip|todo)\)(?:\s|$)'
    r'|\s*\d+\s+(?:pass|fail|skip|todo|expect\(\) calls)\s*$|Ran \d+ tests? across \d+ files?\b)'
)

MOCHA_FAILING = re.compile(r'^\s*\d+ failing\s*$')
MOCHA_ITEM = re.compile(r'^(\s+)\d+\)\s+(.+?)\s*$')

GO_HEAD = re.compile(r'^(\s*)--- FAIL:\s+(\S+)\s*\([\d.]+s\)\s*$')
GO_END = re.compile(r'^(?:\s*--- (?:FAIL|PASS|SKIP):|\s*=== (?:RUN|PAUSE|CONT)\b|FAIL(?:\s|$)|PASS\s*$|ok\s)')

RSPEC_DONE = re.compile(r'^\s*(?:Failure/Error:|Finished in )')
RSPEC_ITEM = re.compile(r'^\s+\d+\)\s+(.+?)\s*$')
RSPEC_END = re.compile(r'^(?:Finished in |Pending:|Failed examples:)')
RSPEC_PLACE = re.compile(r'^\s*#\s+\S+:\d+')

DOTNET_HEAD = re.compile(r'^\s*Failed\s+(\S.*?)(?:\s+\[[^\]]+\])?\s*$')
DOTNET_LABEL = re.compile(r'^\s*(?:Error Message|Stack Trace):\s*$')
DOTNET_END = re.compile(r'^\s*(?:Passed\s+\S|Failed!\s+-|Total tests:)')
DOTNET_NAME_COLON = re.compile(r'([A-Za-z0-9_$.`]+)\s+:\s+')

GRADLE_HEAD = re.compile(r'^(\S.*? > \S.*?)\s+FAILED\s*$')
GRADLE_ERROR_AT = re.compile(r'^\s*((?:[\w.$]+\.)*[A-Z]\w*)\s+at\s+([^:\s]+):(\d+)\s*$')
MAVEN_HEAD = re.compile(r'^\[ERROR\]\s+(?:Failures|Errors):\s*$')
MAVEN_TESTS_RUN = re.compile(r'^\[ERROR\]\s+Tests run:')
MAVEN_ITEM = re.compile(r'^(\S+?)(?::\d+)?\s+(.*)$')
SUREFIRE_HEAD = re.compile(r'^(?:Failed tests|Tests in error):\s*(.*)$')
SUREFIRE_END = re.compile(r'^(?:Tests run:|Tests in error:|Failed tests:)')
SUREFIRE_ITEM = re.compile(r'^(\S+\([^)]+\)):\s*(.*)$')
JUNIT_FAILURES = re.compile(r'^Failures \(\d+\):\s*$')
JUNIT_HEAD = re.compile(r'^\s+JUnit [^:]+:(.+?)\s*$')
JUNIT_END = re.compile(r'^Test run finished')
JUNIT_ARROW = re.compile(r'^\s*=>\s*')

PHPUNIT_SECTION = re.compile(r'^There (?:was|were) \d+ (?:failure|error)s?:\s*$')
PHPUNIT_ITEM = re.compile(r'^\d+\)\s+(\S.*?)\s*$')
PHPUNIT_END = re.compile(r'^(?:FAILURES|ERRORS)!$|^--$')
PHPUNIT_PLACE = re.compile(r'^(?:[A-Za-z]:[\\/]|/)[^\s:]+:\d+\s*$')


def test_failures(lines):
    """Per-test failure blocks [(test name, body lines), ...] from the first test runner whose report this is, else
    []."""
    for reader in (unittest_failures, cargo_test_failures, node_test_failures, pytest_failures,
                   jest_vitest_failures, bun_test_failures, mocha_failures, go_test_failures,
                   rspec_failures, dotnet_test_failures, junit_maven_gradle_failures, phpunit_failures):
        failures = reader(lines)
        if failures:
            return failures
    return []


def sections(lines, head, ends, start=0):
    """Each block of `lines` (from `start` on) that begins at a line `head` matches: (that match, the head line's
    index, the index just past the block). A block runs up to the first line for which ends(match, line) is true,
    or to the end; the next head is looked for from there."""
    i = start
    while i < len(lines):
        match = head.match(lines[i])
        if not match:
            i += 1
            continue
        end = i + 1
        while end < len(lines) and not ends(match, lines[end]):
            end += 1
        yield match, i, end
        i = end


def stop_at(*patterns):
    """For sections(): a block ends at a line that any of these patterns matches."""
    return lambda match, line: any(pattern.match(line) for pattern in patterns)


def clean_test_name(name):
    """Strip run-to-run timing noise `(0.6405ms)`, `[12 ms]` from a test runner's test title."""
    return TEST_DURATION.sub('', name).strip()


def unittest_failures(lines):
    """Python unittest `FAIL:` / `ERROR:` sections (each headed by `===` and `---`). Its head is two lines: the name,
    and a rule of dashes within the next four."""
    out, i, n = [], 0, len(lines)
    while i < n:
        head = UNITTEST_HEAD.match(lines[i])
        if head and i + 1 < n:
            j = i + 1
            while j < n and not UNITTEST_DASHES.match(lines[j]) and j - i <= 4:
                j += 1
            if j < n and UNITTEST_DASHES.match(lines[j]):
                sub = head[2].strip()
                name = f'{head[1]} {sub}' if sub else head[1]
                k = j + 1
                while k < n and not UNITTEST_RULE.match(lines[k]):
                    k += 1
                out.append((name, lines[j + 1:k]))
                i = k
                continue
        i += 1
    return out


def cargo_test_failures(lines):
    """Rust `cargo test`: `---- name stdout ----` sections plus any `test name ... FAILED` without one, each test
    binary's (from its `running N tests` line) in name order. libtest runs a binary's tests sorted by name, but on
    several threads it prints the sections in the order they finish, so the first one printed (the target's test,
    kept_tests()) changed from run to run: 14 of 40 runs of one binary with two failing tests printed the second
    first. In name order the first is the one a run with `--test-threads=1` prints first, every time."""
    starts = [i for i, line in enumerate(lines) if CARGO_RUNNING.match(line)]
    out, seen = [], set()
    for head, i, end in sections(lines, CARGO_HEAD, stop_at(CARGO_HEAD, CARGO_END)):
        name = head[1].strip()
        body = [line for line in lines[i + 1:end] if not line.startswith('note: run with `RUST_BACKTRACE=')]
        out.append((bisect.bisect_right(starts, i), name, body))
        seen.add(name)
    if out or starts:
        for i, line in enumerate(lines):
            failed = CARGO_FAILED.match(line)
            if failed and failed[1] not in seen:
                seen.add(failed[1])
                out.append((bisect.bisect_right(starts, i), failed[1], []))
    out.sort(key=lambda test: test[:2])
    return [(name, body) for _, name, body in out]


def node_test_failures(lines):
    """Node `node --test` (`✖ failing tests:` spec reporter and TAP `not ok N - name` reporter)."""
    failing = next((i for i, line in enumerate(lines) if NODE_FAILING.match(line)), None)
    if failing is not None:
        def ends(item, line):  # a test's lines end at its place, or at a mark no deeper than its own
            mark = NODE_MARK.match(line)
            return NODE_TEST_AT.match(line) or (mark and len(mark[1]) <= len(item[1]))
        out = [(clean_test_name(item[2]), lines[i + 1:end])
               for item, i, end in sections(lines, NODE_ITEM, ends, failing + 1)]
        if out:
            return out
    if any(TAP_START.match(line) for line in lines):
        out, i, n = [], 0, len(lines)
        while i < n:
            not_ok = TAP_NOT_OK.match(lines[i])
            if not_ok:
                name = TAP_DIRECTIVE.sub('', not_ok[1]).strip() or f'test {len(out) + 1}'
                k = i + 1
                body = []
                if k < n and TAP_YAML_START.match(lines[k]):  # its details, between --- and ...
                    k += 1
                    while k < n and not TAP_YAML_END.match(lines[k]):
                        if not TAP_TIMING.match(lines[k]):
                            body.append(lines[k])
                        k += 1
                    if k < n:
                        k += 1
                out.append((name, body))
                i = k
                continue
            i += 1
        if out:
            return out
    return []


def node_id(name):
    """Is `name` a pytest node id or file (`tests/test_a.py::test_x`, `test_b.py`), not a logger's name? The log
    format `%(levelname)s %(name)s - %(message)s` prints `ERROR loader - no config` like a pytest summary line."""
    return '::' in name or '/' in name or '\\' in name or name.endswith('.py')


def pytest_failures(lines):
    """pytest `=== FAILURES ===` / `=== ERRORS ===` `___ name ___` sections, or 2+ summary `FAILED`/`ERROR` lines."""
    has_banner = any(PYTEST_BANNER.match(line) for line in lines)
    summaries = []
    for line in lines:
        summary = PYTEST_SUMMARY.match(line)
        if summary and not SUMMARY.search(line) and node_id(summary[1]):
            summaries.append((summary[1], (summary[2] or '').strip()))
    blocks = []
    for head, i, end in sections(lines, PYTEST_SECTION, stop_at(PYTEST_SECTION, PYTEST_SECTIONS_END)):
        body = lines[i + 1:end]
        if any(line.strip() for line in body):
            blocks.append((head[1].strip(), body))
    if blocks and (has_banner or len(blocks) >= 2):
        # Match short section headings (`test_fib[fib-20]`, `TestA.test_x`) to full nodeids from summary lines
        used, out = set(), []
        for heading, body in blocks:
            full_name = heading
            dotted = heading.replace('.', '::')
            for idx, (nodeid, _) in enumerate(summaries):
                if idx not in used and (nodeid == heading or nodeid.endswith('::' + heading)
                                        or nodeid.endswith('::' + dotted)):
                    full_name = nodeid
                    used.add(idx)
                    break
            out.append((full_name, body))
        for idx, (nodeid, reason) in enumerate(summaries):
            if idx not in used:
                out.append((nodeid, [reason] if reason else []))
        return out
    if len({nodeid for nodeid, _ in summaries}) >= 2 or (
            len(summaries) == 1 and summaries[0][1] and not any(PYTEST_E.match(l) for l in lines)):
        by_id = {}
        for nodeid, reason in summaries:
            if nodeid not in by_id or (reason and not by_id[nodeid]):
                by_id[nodeid] = reason
        return [(nodeid, [reason] if reason else []) for nodeid, reason in by_id.items()]
    return []


def jest_vitest_failures(lines):
    """Jest (`  ● suite › test`) and Vitest (` FAIL  file > suite > test`) failure blocks."""
    if any(JEST_REPORT.match(line) for line in lines):
        out = [(clean_test_name(bullet[1]), lines[i + 1:end])
               for bullet, i, end in sections(lines, JEST_BULLET, stop_at(JEST_BULLET, JEST_END))]
        if out:
            return out
    if any(VITEST_REPORT.match(line) for line in lines):
        out = [(clean_test_name(head[1]), lines[i + 1:end])
               for head, i, end in sections(lines, VITEST_HEAD, stop_at(VITEST_HEAD, VITEST_END))]
        if out:
            return out
    return []


def bun_test_failures(lines):
    """Bun `bun test`: each failing test prints its code frame, error and stack trace above its `(fail) suite > test`
    footer line."""
    if not any(BUN_REPORT.match(line) for line in lines):
        return []
    out, start = [], 0
    for i, line in enumerate(lines):
        failed = BUN_FAIL.match(line)
        if failed:
            name = clean_test_name(failed[1] or '') or f'test {len(out) + 1}'
            out.append((name, lines[start:i]))
            start = i + 1
        elif BUN_BOUNDARY.match(line):
            start = i + 1
    return out


def mocha_failures(lines):
    """Mocha: `N failing` followed by numbered `  1) Suite\\n       test:` blocks; a title may go on for up to three
    more lines, to the one that ends in a colon."""
    start = next((i for i, line in enumerate(lines) if MOCHA_FAILING.match(line)), None)
    if start is None:
        return []
    out = []
    for item, i, end in sections(lines, MOCHA_ITEM, stop_at(MOCHA_ITEM), start + 1):
        title = [item[2]]
        j = i + 1
        while j < end and not title[-1].endswith(':') and lines[j].strip() and j - i <= 3:
            title.append(lines[j].strip())
            j += 1
        out.append((clean_test_name(' '.join(title).rstrip(':')), lines[j:end]))
    return out


def go_test_failures(lines):
    """Go `go test`: `--- FAIL: TestName (0.00s)` blocks; empty parent tests above failing subtests are skipped."""
    blocks = [(len(head[1]), head[2], lines[i + 1:end]) for head, i, end in sections(lines, GO_HEAD, stop_at(GO_END))]
    out = []
    for idx, (depth, name, body) in enumerate(blocks):
        has_child = idx + 1 < len(blocks) and blocks[idx + 1][0] > depth and blocks[idx + 1][1].startswith(name + '/')
        if has_child and not any(line.strip() for line in body):
            continue
        out.append((name, body))
    return out


def rspec_failures(lines):
    """Ruby RSpec: `Failures:` followed by numbered `  1) Example` blocks, up to `Finished in`."""
    start = next((i for i, line in enumerate(lines) if line.strip() == 'Failures:'), None)
    if start is None or not any(RSPEC_DONE.match(line) for line in lines[start + 1:]):
        return []
    last = next((i for i in range(start + 1, len(lines)) if RSPEC_END.match(lines[i])), len(lines))
    out = []
    for item, i, end in sections(lines[:last], RSPEC_ITEM, stop_at(RSPEC_ITEM), start + 1):
        body = [line for line in lines[i + 1:end] if line.strip() and not RSPEC_PLACE.match(line)]
        out.append((item[1], [' '.join(line.strip() for line in body)] if body else []))
    return out


def dotnet_test_failures(lines):
    """C# / .NET `dotnet test`: `  Failed TestName [12 ms]` + `Error Message:` / `Stack Trace:`."""
    out = []
    for head, i, end in sections(lines, DOTNET_HEAD, stop_at(DOTNET_HEAD, DOTNET_END)):
        if not any(DOTNET_LABEL.match(lines[j]) for j in range(i + 1, min(len(lines), i + 4))):
            continue  # a `Failed` line that heads no report
        body = [DOTNET_NAME_COLON.sub(r'\1: ', line, count=1)
                for line in lines[i + 1:end] if not DOTNET_LABEL.match(line)]
        out.append((clean_test_name(head[1]), body))
    return out


def junit_maven_gradle_failures(lines):
    """JUnit Console, Maven Surefire, and Gradle test failure summaries."""
    return gradle_failures(lines) or maven_failures(lines) or junit_console_failures(lines)


def gradle_failures(lines):
    """Gradle: `Class > method() FAILED` and the indented exception and message under it (a blank line inside them
    only when indented lines follow it)."""
    out, i, n = [], 0, len(lines)
    while i < n:
        head = GRADLE_HEAD.match(lines[i])
        if head:
            k = i + 1
            while k < n and (lines[k][:1].isspace() or not lines[k].strip()):
                if not lines[k].strip() and (k + 1 >= n or not lines[k + 1][:1].isspace()):
                    break
                k += 1
            body = []
            for line in lines[i + 1:k]:
                error_at = GRADLE_ERROR_AT.match(line)
                if error_at:
                    body.append(f'{error_at[1]}: ')
                    body.append(f'\tat {error_at[1]}({error_at[2]}:{error_at[3]})')
                elif line.strip():
                    if body and body[-1].startswith('\tat ') and len(body) >= 2 and body[-2].endswith(': '):
                        body[-2] += line.strip()
                    else:
                        body.append(line)
            out.append((head[1].strip(), body))
            i = k
            continue
        i += 1
    return out


def maven_failures(lines):
    """Maven Surefire: `[ERROR] Failures:` / `[ERROR] Errors:` lists, or `Failed tests:` / `Tests in error:`, one
    test per line."""
    out, i, n = [], 0, len(lines)
    while i < n:
        if MAVEN_HEAD.match(lines[i]):
            k = i + 1
            while k < n and lines[k].startswith('[ERROR]   ') and not MAVEN_TESTS_RUN.match(lines[k]):
                item = MAVEN_ITEM.match(lines[k][len('[ERROR]'):].strip())
                if item:
                    out.append((item[1], [item[2]]))
                k += 1
            i = k
            continue
        surefire = SUREFIRE_HEAD.match(lines[i])
        if surefire:
            first = surefire[1].strip()
            k = i + 1
            items = ([first] if first else [])
            while k < n and lines[k].strip() and not SUREFIRE_END.match(lines[k]):
                items.append(lines[k].strip())
                k += 1
            for text in items:
                item = SUREFIRE_ITEM.match(text)
                if item:
                    out.append((item[1], [item[2]]))
            i = k
            continue
        i += 1
    return out


def junit_console_failures(lines):
    """JUnit Console Launcher: `Failures (N):` and `JUnit ...:Class:method()` blocks."""
    if not any(JUNIT_FAILURES.match(line) for line in lines):
        return []
    out = []
    for head, i, end in sections(lines, JUNIT_HEAD, stop_at(JUNIT_HEAD, JUNIT_END)):
        body = [JUNIT_ARROW.sub('', line) for line in lines[i + 1:end] if '=>' in line or FRAME_LINE.match(line)]
        out.append((head[1], body or lines[i + 1:end]))
    return out


def phpunit_failures(lines):
    """PHPUnit: `There was/were N failure(s)/error(s):` followed by `1) Class::method` blocks, which count only inside
    such a section (up to `FAILURES!`, `ERRORS!` or `--`)."""
    out, i, n = [], 0, len(lines)
    in_section = False
    while i < n:
        if PHPUNIT_SECTION.match(lines[i]):
            in_section = True
            i += 1
            continue
        if in_section and PHPUNIT_END.match(lines[i]):
            in_section = False
            i += 1
            continue
        if in_section:
            item = PHPUNIT_ITEM.match(lines[i])
            if item:
                k = i + 1
                while k < n and not (PHPUNIT_ITEM.match(lines[k]) or PHPUNIT_SECTION.match(lines[k])
                                     or PHPUNIT_END.match(lines[k])):
                    k += 1
                message = [line.strip() for line in lines[i + 1:k] if line.strip() and not PHPUNIT_PLACE.match(line)]
                out.append((item[1], [' '.join(message)] if message else lines[i + 1:k]))
                i = k
                continue
        i += 1
    return out
