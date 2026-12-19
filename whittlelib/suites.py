"""Test runners' reports: when a run's output is one, every failing test and the lines of its own failure
(pytest, unittest, node --test, cargo test, jest, vitest, mocha, go test, rspec, dotnet test, JUnit/Maven/Gradle,
PHPUnit). Each failing test then counts in the fingerprint, so a run where another test fails is another failure."""
import re

from .output import FRAME_LINE, SUMMARY


TEST_DURATION = re.compile(r'\s*(?:\(\d+(?:\.\d+)?\s*(?:ms|s|µs|us|ns)\)|\[<?\s*\d+(?:\.\d+)?\s*(?:ms|s)\])\s*$')


def clean_test_name(name):
    """Strip run-to-run timing noise `(0.6405ms)`, `[12 ms]` from a test runner's test title."""
    return TEST_DURATION.sub('', name).strip()


def unittest_failures(lines):
    """Python unittest `FAIL:` / `ERROR:` sections (each headed by `===` and `---`)."""
    out, i, n = [], 0, len(lines)
    head_re = re.compile(r'^(?:FAIL|ERROR):\s+(\S+)(?:\s+\([^)]+\))?(.*)$')
    while i < n:
        m = head_re.match(lines[i])
        if m and i + 1 < n:
            j = i + 1
            while j < n and not re.match(r'^-{10,}\s*$', lines[j]) and j - i <= 4:
                j += 1
            if j < n and re.match(r'^-{10,}\s*$', lines[j]):
                sub = m[2].strip()
                name = f'{m[1]} {sub}' if sub else m[1]
                k = j + 1
                while k < n and not re.match(r'^(?:={10,}|-{10,})\s*$', lines[k]):
                    k += 1
                out.append((name, lines[j + 1:k]))
                i = k
                continue
        i += 1
    return out


def cargo_test_failures(lines):
    """Rust `cargo test`: `---- name stdout ----` sections plus any `test name ... FAILED` without one."""
    hdr = re.compile(r'^---- (.+?) (?:stdout|stderr) ----\s*$')
    out, seen, i, n = [], set(), 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m:
            name = m[1].strip()
            k = i + 1
            while k < n and not hdr.match(lines[k]) and not re.match(r'^(?:failures:\s*$|test result:)', lines[k]):
                k += 1
            body = [l for l in lines[i + 1:k] if not l.startswith('note: run with `RUST_BACKTRACE=')]
            out.append((name, body))
            seen.add(name)
            i = k
            continue
        i += 1
    if out or any(re.match(r'^running \d+ tests?\s*$', l) for l in lines):
        for l in lines:
            m = re.match(r'^test (\S+) \.\.\. FAILED\s*$', l)
            if m and m[1] not in seen:
                seen.add(m[1])
                out.append((m[1], []))
    return out


def node_test_failures(lines):
    """Node `node --test` (`✖ failing tests:` spec reporter and TAP `not ok N - name` reporter)."""
    fail_sec = next((i for i, l in enumerate(lines) if re.match(r'^\s*[\u2716\u00d7]\s*failing tests:\s*$', l)), None)
    if fail_sec is not None:
        out, i, n = [], fail_sec + 1, len(lines)
        item_re = re.compile(r'^(\s*)[\u2716\u00d7]\s+(.+?)\s*$')
        while i < n:
            m = item_re.match(lines[i])
            if m:
                lvl = len(m[1])
                name = clean_test_name(m[2])
                k = i + 1
                while k < n:
                    if re.match(r'^\s*test at \S+:\d+:\d+\s*$', lines[k]):
                        break
                    nm = re.match(r'^(\s*)[\u2716\u00d7\u25b6\u2139\u2714]\s', lines[k])
                    if nm and len(nm[1]) <= lvl:
                        break
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    if any(re.match(r'^(?:TAP version \d|1\.\.\d+\s*$)', l) for l in lines):
        out, i, n = [], 0, len(lines)
        while i < n:
            m = re.match(r'^\s*not ok \d+\s*(?:-\s*)?(.*?)\s*$', lines[i])
            if m:
                name = re.sub(r'\s*#.*$', '', m[1]).strip() or f'test {len(out) + 1}'
                k = i + 1
                body = []
                if k < n and re.match(r'^\s+---\s*$', lines[k]):
                    k += 1
                    while k < n and not re.match(r'^\s+\.\.\.\s*$', lines[k]):
                        if not re.match(r'^\s*(?:duration_ms|time)\s*:', lines[k]):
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


def pytest_failures(lines):
    """pytest `=== FAILURES ===` / `=== ERRORS ===` `___ name ___` sections, or 2+ summary `FAILED`/`ERROR` lines."""
    has_banner = any(re.match(r'^={3,}\s*(?:FAILURES|ERRORS)\s*={3,}\s*$', l) for l in lines)
    sec_re = re.compile(r'^_{3,}\s+(.+?)\s+_{3,}\s*$')
    sum_re = re.compile(r'^(?:FAILED|ERROR)\s+(?!\()(\S+?)(?:\s+-\s+(.*))?\s*$')
    summaries = []
    for l in lines:
        m = sum_re.match(l)
        if m and not SUMMARY.search(l):
            summaries.append((m[1], (m[2] or '').strip()))
    sections, i, n = [], 0, len(lines)
    while i < n:
        m = sec_re.match(lines[i])
        if m:
            k = i + 1
            while k < n and not sec_re.match(lines[k]) and not re.match(r'^(?:={3,}|!{3,})', lines[k]):
                k += 1
            body = lines[i + 1:k]
            if any(l.strip() for l in body):
                sections.append((m[1].strip(), body))
            i = k
            continue
        i += 1
    if sections and (has_banner or len(sections) >= 2):
        # Match short section headings (`test_fib[fib-20]`, `TestA.test_x`) to full nodeids from summary lines
        used, out = set(), []
        for heading, body in sections:
            full_name = heading
            norm_h = heading.replace('.', '::')
            for idx, (nodeid, _) in enumerate(summaries):
                if idx not in used and (nodeid == heading or nodeid.endswith('::' + heading) or nodeid.endswith('::' + norm_h)):
                    full_name = nodeid
                    used.add(idx)
                    break
            out.append((full_name, body))
        for idx, (nodeid, reason) in enumerate(summaries):
            if idx not in used:
                out.append((nodeid, [reason] if reason else []))
        return out
    if len({nodeid for nodeid, _ in summaries}) >= 2:
        by_id = {}
        for nodeid, reason in summaries:
            if nodeid not in by_id or reason and not by_id[nodeid]:
                by_id[nodeid] = reason
        return [(nodeid, [reason] if reason else []) for nodeid, reason in by_id.items()]
    return []


def jest_vitest_failures(lines):
    """Jest (`  ● suite › test`) and Vitest (` FAIL  file > suite > test`) failure blocks."""
    has_jest = any(re.match(r'^\s*(?:Test Suites:|FAIL\s+\S|expect\()', l) for l in lines)
    if has_jest:
        bul = re.compile(r'^\s*\u25cf\s+(.+?)\s*$')
        out, i, n = [], 0, len(lines)
        while i < n:
            m = bul.match(lines[i])
            if m:
                name = clean_test_name(m[1])
                k = i + 1
                while k < n and not bul.match(lines[k]) and not re.match(
                        r'^\s*(?:Test Suites:|(?:PASS|FAIL)\s+\S|Ran all test suites)', lines[k]):
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    if any(re.match(r'^\s*(?:Test Files\s+|⎯{3,})', l) for l in lines):
        vt = re.compile(r'^\s*FAIL\s+(\S.*? > .+?)\s*$')
        out, i, n = [], 0, len(lines)
        while i < n:
            m = vt.match(lines[i])
            if m:
                name = clean_test_name(m[1])
                k = i + 1
                while k < n and not vt.match(lines[k]) and not re.match(r'^\s*(?:⎯{3,}|Test Files\s+)', lines[k]):
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    return []


def mocha_failures(lines):
    """Mocha: `N failing` followed by numbered `  1) Suite\n       test:` blocks."""
    start = next((i for i, l in enumerate(lines) if re.match(r'^\s*\d+ failing\s*$', l)), None)
    if start is None:
        return []
    num_re = re.compile(r'^(\s+)\d+\)\s+(.+?)\s*$')
    out, i, n = [], start + 1, len(lines)
    while i < n:
        m = num_re.match(lines[i])
        if m:
            title = [m[2]]
            j = i + 1
            while j < n and not title[-1].endswith(':') and lines[j].strip() and not num_re.match(lines[j]) and j - i <= 3:
                title.append(lines[j].strip())
                j += 1
            name = clean_test_name(' '.join(title).rstrip(':'))
            k = j
            while k < n and not num_re.match(lines[k]):
                k += 1
            out.append((name, lines[j:k]))
            i = k
            continue
        i += 1
    return out


def go_test_failures(lines):
    """Go `go test`: `--- FAIL: TestName (0.00s)` blocks; empty parent tests above failing subtests are skipped."""
    hdr = re.compile(r'^(\s*)--- FAIL:\s+(\S+)\s*\([\d.]+s\)\s*$')
    stop = re.compile(r'^(?:\s*--- (?:FAIL|PASS|SKIP):|\s*=== (?:RUN|PAUSE|CONT)\b|FAIL(?:\s|$)|PASS\s*$|ok\s)')
    raw, i, n = [], 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m:
            k = i + 1
            while k < n and not stop.match(lines[k]):
                k += 1
            raw.append((len(m[1]), m[2], lines[i + 1:k]))
            i = k
            continue
        i += 1
    if not raw:
        return []
    out = []
    for idx, (lvl, name, body) in enumerate(raw):
        has_child = idx + 1 < len(raw) and raw[idx + 1][0] > lvl and raw[idx + 1][1].startswith(name + '/')
        if has_child and not any(l.strip() for l in body):
            continue
        out.append((name, body))
    return out


def rspec_failures(lines):
    """Ruby RSpec: `Failures:` followed by numbered `  1) Example` blocks."""
    start = next((i for i, l in enumerate(lines) if l.strip() == 'Failures:'), None)
    if start is None or not any(re.match(r'^\s*(?:Failure/Error:|Finished in )', l) for l in lines[start + 1:]):
        return []
    num_re = re.compile(r'^\s+\d+\)\s+(.+?)\s*$')
    out, i, n = [], start + 1, len(lines)
    while i < n:
        if re.match(r'^(?:Finished in |Pending:|Failed examples:)', lines[i]):
            break
        m = num_re.match(lines[i])
        if m:
            k = i + 1
            while k < n and not num_re.match(lines[k]) and not re.match(r'^(?:Finished in |Pending:|Failed examples:)', lines[k]):
                k += 1
            body = [l for l in lines[i + 1:k] if l.strip() and not re.match(r'^\s*#\s+\S+:\d+', l)]
            out.append((m[1], [' '.join(l.strip() for l in body)] if body else []))
            i = k
            continue
        i += 1
    return out


def dotnet_test_failures(lines):
    """C# / .NET `dotnet test`: `  Failed TestName [12 ms]` + `Error Message:` / `Stack Trace:`."""
    hdr = re.compile(r'^\s*Failed\s+(\S.*?)(?:\s+\[[^\]]+\])?\s*$')
    out, i, n = [], 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m and any(re.match(r'^\s*(?:Error Message|Stack Trace):\s*$', lines[j]) for j in range(i + 1, min(n, i + 4))):
            name = clean_test_name(m[1])
            k = i + 1
            while k < n and not hdr.match(lines[k]) and not re.match(r'^\s*(?:Passed\s+\S|Failed!\s+-|Total tests:)', lines[k]):
                k += 1
            body = []
            for l in lines[i + 1:k]:
                if re.match(r'^\s*(?:Error Message|Stack Trace):\s*$', l):
                    continue
                body.append(re.sub(r'([A-Za-z0-9_$.`]+)\s+:\s+', r'\1: ', l, count=1))
            out.append((name, body))
            i = k
            continue
        i += 1
    return out


def junit_maven_gradle_failures(lines):
    """JUnit Console, Maven Surefire, and Gradle test failure summaries."""
    # Gradle: `Class > method() FAILED` + indented exception/message
    gr = re.compile(r'^(\S.*? > \S.*?)\s+FAILED\s*$')
    out, i, n = [], 0, len(lines)
    while i < n:
        m = gr.match(lines[i])
        if m:
            k = i + 1
            while k < n and (lines[k][:1].isspace() or not lines[k].strip()):
                if not lines[k].strip() and (k + 1 >= n or not lines[k + 1][:1].isspace()):
                    break
                k += 1
            body = []
            for l in lines[i + 1:k]:
                gm = re.match(r'^\s*((?:[\w.$]+\.)*[A-Z]\w*)\s+at\s+([^:\s]+):(\d+)\s*$', l)
                if gm:
                    body.append(f'{gm[1]}: ')
                    body.append(f'\tat {gm[1]}({gm[2]}:{gm[3]})')
                elif l.strip():
                    if body and body[-1].startswith('\tat ') and len(body) >= 2 and body[-2].endswith(': '):
                        body[-2] += l.strip()
                    else:
                        body.append(l)
            out.append((m[1].strip(), body))
            i = k
            continue
        i += 1
    if out:
        return out
    # Maven Surefire `[ERROR] Failures:` / `[ERROR] Errors:` or `Failed tests:` / `Tests in error:`
    mv_out, i = [], 0
    while i < n:
        if re.match(r'^\[ERROR\]\s+(?:Failures|Errors):\s*$', lines[i]):
            k = i + 1
            while k < n and lines[k].startswith('[ERROR]   ') and not re.match(r'^\[ERROR\]\s+Tests run:', lines[k]):
                rest = lines[k][len('[ERROR]'):].strip()
                mm = re.match(r'^(\S+?)(?::\d+)?\s+(.*)$', rest)
                if mm:
                    mv_out.append((mm[1], [mm[2]]))
                k += 1
            i = k
            continue
        fm = re.match(r'^(?:Failed tests|Tests in error):\s*(.*)$', lines[i])
        if fm:
            first = fm[1].strip()
            k = i + 1
            items = ([first] if first else [])
            while k < n and lines[k].strip() and not re.match(r'^(?:Tests run:|Tests in error:|Failed tests:)', lines[k]):
                items.append(lines[k].strip())
                k += 1
            for it in items:
                mm = re.match(r'^(\S+\([^)]+\)):\s*(.*)$', it)
                if mm:
                    mv_out.append((mm[1], [mm[2]]))
            i = k
            continue
        i += 1
    if mv_out:
        return mv_out
    # JUnit Console Launcher `Failures (N):` + `JUnit ...:Class:method()`
    if any(re.match(r'^Failures \(\d+\):\s*$', l) for l in lines):
        jc = re.compile(r'^\s+JUnit [^:]+:(.+?)\s*$')
        ju_out, i = [], 0
        while i < n:
            m = jc.match(lines[i])
            if m:
                k = i + 1
                while k < n and not jc.match(lines[k]) and not re.match(r'^Test run finished', lines[k]):
                    k += 1
                body = [re.sub(r'^\s*=>\s*', '', l) for l in lines[i + 1:k] if '=>' in l or FRAME_LINE.match(l)]
                ju_out.append((m[1], body or lines[i + 1:k]))
                i = k
                continue
            i += 1
        if ju_out:
            return ju_out
    return []


def phpunit_failures(lines):
    """PHPUnit: `There was/were N failure(s)/error(s):` followed by `1) Class::method` blocks."""
    out, i, n = [], 0, len(lines)
    sec = re.compile(r'^There (?:was|were) \d+ (?:failure|error)s?:\s*$')
    num = re.compile(r'^\d+\)\s+(\S.*?)\s*$')
    in_sec = False
    while i < n:
        if sec.match(lines[i]):
            in_sec = True
            i += 1
            continue
        if in_sec and re.match(r'^(?:FAILURES|ERRORS)!$|^--$', lines[i]):
            in_sec = False
            i += 1
            continue
        if in_sec:
            m = num.match(lines[i])
            if m:
                k = i + 1
                while k < n and not num.match(lines[k]) and not sec.match(lines[k]) and not re.match(r'^(?:FAILURES|ERRORS)!$|^--$', lines[k]):
                    k += 1
                msg = [l.strip() for l in lines[i + 1:k] if l.strip() and not re.match(r'^(?:[A-Za-z]:[\\/]|/)[^\s:]+:\d+\s*$', l)]
                out.append((m[1], [' '.join(msg)] if msg else lines[i + 1:k]))
                i = k
                continue
        i += 1
    return out


def test_failures(lines):
    """Extract per-test failure blocks [(test_name, body_lines), ...] for known test runners, else []."""
    for extractor in (unittest_failures, cargo_test_failures, node_test_failures, pytest_failures,
                      jest_vitest_failures, mocha_failures, go_test_failures, rspec_failures,
                      dotnet_test_failures, junit_maven_gradle_failures, phpunit_failures):
        found = extractor(lines)
        if found:
            return found
    return []
