#!/usr/bin/env python3
"""Hostile-input survey for whittle.py: the inputs a judge would try, each run and judged.

Runs a broad catalog of hostile inputs (empty, malformed, huge, ambiguous, options, command, paths, interrupt)
against whittle.py in isolated temporary folders, captures exit codes, timing, peak RSS memory (when readable),
and classifies each case as SURVIVED, CRASHED, HUNG, WRONG, or SKIPPED.

Standard library only, Python 3.9+.

Usage:
    python3 tests/real/hostile_survey.py
    python3 tests/real/hostile_survey.py --timeout 60 empty_shrink_fails opt_match_bad_regex
    python3 tests/real/hostile_survey.py --details report.json
"""
import argparse
import contextlib
import ctypes
import json
import os
import random
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
WHITTLE = os.path.join(ROOT, 'whittle.py')
FIXTURES = os.path.join(ROOT, 'tests', 'fixtures')
PY = sys.executable
IS_WIN = os.name == 'nt'


def fixture(name):
    return os.path.join(FIXTURES, name)


def write_file(folder, rel, data):
    path = os.path.join(folder, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data if isinstance(data, bytes) else data.encode('utf-8'))
    return path


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def remove_tree(path):
    def writable_then_retry(func, name, _):
        with contextlib.suppress(OSError):
            os.chmod(name, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            parent = os.path.dirname(name)
            if parent:
                os.chmod(parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            func(name)
    if not os.path.exists(path):
        return
    kw = {'onexc': writable_then_retry} if sys.version_info >= (3, 12) else {'onerror': writable_then_retry}
    shutil.rmtree(path, **kw)


def pid_alive(pid):
    if IS_WIN:
        out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH'], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def kill_pid_silent(pid):
    if IS_WIN:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(pid)], capture_output=True)
    else:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)


def kill_group(proc):
    if IS_WIN:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True)
    else:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.wait(timeout=10)


def win_peak_rss_mb(proc):
    """Best-effort peak working set (MB) of a finished Windows subprocess while its handle is open."""
    if not IS_WIN:
        return None
    try:
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ('cb', ctypes.c_uint32),
                ('PageFaultCount', ctypes.c_uint32),
                ('PeakWorkingSetSize', ctypes.c_size_t),
                ('WorkingSetSize', ctypes.c_size_t),
                ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPagedPoolUsage', ctypes.c_size_t),
                ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                ('PagefileUsage', ctypes.c_size_t),
                ('PeakPagefileUsage', ctypes.c_size_t),
            ]
        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        ok = ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.c_void_p(int(proc._handle)), ctypes.byref(counters), counters.cb
        )
        if ok:
            return round(counters.PeakWorkingSetSize / (1024 * 1024), 2)
    except Exception:
        return None
    return None


def wait_proc_with_rusage(proc, timeout, send_sigint_after=None, ready=None):
    """Wait for proc up to timeout seconds; optionally send SIGINT N seconds after `ready()` first returns true (from
    the start when there is no `ready`) (POSIX). A clock from the start alone failed on a slower macOS runner: at 1 s
    whittle was still timing the original, so Ctrl-C found nothing shrunk yet.
    Returns (returncode_or_None_on_timeout, elapsed_s, peak_rss_mb_or_None).
    """
    start = time.monotonic()
    deadline = start + timeout
    sigint_sent = False
    peak_mb = None
    ready_at = None if ready is not None else start

    if IS_WIN:
        try:
            proc.wait(timeout=timeout)
            peak_mb = win_peak_rss_mb(proc)
            return proc.returncode, time.monotonic() - start, peak_mb
        except subprocess.TimeoutExpired:
            peak_mb = win_peak_rss_mb(proc)
            kill_group(proc)
            return None, time.monotonic() - start, peak_mb

    # POSIX: poll with os.wait4 so we can send SIGINT accurately and read ru_maxrss
    while True:
        now = time.monotonic()
        if ready_at is None and send_sigint_after is not None and ready():
            ready_at = now
        if send_sigint_after is not None and not sigint_sent and ready_at is not None and \
                (now - ready_at) >= send_sigint_after:
            sigint_sent = True
            with contextlib.suppress(OSError):
                os.kill(proc.pid, signal.SIGINT)
        try:
            wpid, status, rusage = os.wait4(proc.pid, os.WNOHANG)
        except ChildProcessError:
            return proc.returncode, time.monotonic() - start, peak_mb
        if wpid == proc.pid:
            if os.WIFEXITED(status):
                code = os.WEXITSTATUS(status)
            elif os.WIFSIGNALED(status):
                code = -os.WTERMSIG(status)
            else:
                code = -1
            proc.returncode = code
            # On Linux ru_maxrss is in KiB; on macOS it is in bytes.
            div = (1024 * 1024) if sys.platform == 'darwin' else 1024
            peak_mb = round(rusage.ru_maxrss / div, 2)
            return code, time.monotonic() - start, peak_mb
        if now >= deadline:
            kill_group(proc)
            return None, time.monotonic() - start, peak_mb
        time.sleep(0.02)


def make_case(name, category, setup, check=None, posix_only=False, needs_git=False, sigint_after=None, extra_env=None):
    """Create a hostile survey case descriptor.

    `setup(folder)` creates files inside `folder` and returns the argv list to pass after `whittle.py`.
    `check(code, out, folder)` returns None on pass, or a short reason string on WRONG.
    """
    return {
        'name': name,
        'category': category,
        'setup': setup,
        'check': check,
        'posix_only': posix_only,
        'needs_git': needs_git,
        'sigint_after': sigint_after,
        'extra_env': extra_env,
    }


def expect(code=None, contains=None, file_eq=None, file_contains=None, file_max_len=None, custom=None):
    """Build a standard expectation checker returning None (ok) or a failure reason string."""
    def _check(rc, out, folder):
        if code is not None:
            allowed = code if isinstance(code, (tuple, list, set)) else (code,)
            if rc not in allowed:
                return f'expected exit {allowed}, got {rc}'
        if contains:
            needles = [contains] if isinstance(contains, str) else list(contains)
            for needle in needles:
                if needle not in out:
                    return f'output missing {needle!r}'
        if file_eq is not None:
            rel, expected = file_eq
            p = os.path.join(folder, rel)
            if not os.path.exists(p):
                return f'missing output file {rel}'
            actual = read_bytes(p)
            if actual != expected:
                return f'{rel} was {actual[:60]!r} ({len(actual)}B), expected {expected[:60]!r}'
        if file_contains is not None:
            rel, needles = file_contains
            p = os.path.join(folder, rel)
            if not os.path.exists(p):
                return f'missing output file {rel}'
            actual = read_bytes(p)
            for n in (needles if isinstance(needles, (list, tuple)) else [needles]):
                if n not in actual:
                    return f'{rel} missing bytes {n!r}'
        if file_max_len is not None:
            rel, max_len = file_max_len
            p = os.path.join(folder, rel)
            if not os.path.exists(p):
                return f'missing output file {rel}'
            actual_len = os.path.getsize(p)
            if actual_len > max_len:
                return f'{rel} is {actual_len}B, expected <= {max_len}B'
        if custom is not None:
            return custom(rc, out, folder)
        return None
    return _check


# ---------------------------------------------------------------------------
# Case setup helpers
# ---------------------------------------------------------------------------

def _lines_with_boom(n=30, at=17, boom=b'BOOM\n'):
    return b''.join(boom if i == at else f'line {i} padding value\n'.encode() for i in range(n))


def build_cases():
    cases = []

    # =========================================================================
    # 1. EMPTY
    # =========================================================================
    def s_empty_shrink_fails(d):
        write_file(d, 'empty.txt', b'')
        s = write_file(d, 'fail_empty.py',
                       'import sys\nif len(open(sys.argv[1], "rb").read()) == 0:\n    raise ValueError("empty input")\n')
        return ['shrink', 'empty.txt', '--', PY, s, '{}']
    cases.append(make_case('empty_shrink_fails', 'empty', s_empty_shrink_fails,
                           expect(code=0, contains='0 bytes -> 0 bytes', file_eq=('empty.whittled.txt', b''))))

    def s_empty_shrink_passes(d):
        write_file(d, 'empty.txt', b'')
        return ['shrink', 'empty.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('empty_shrink_passes', 'empty', s_empty_shrink_passes,
                           expect(code=3, contains='passes in all')))

    def s_empty_good_nonempty_bad(d):
        write_file(d, 'good.txt', b'')
        write_file(d, 'bad.txt', b'alpha\nBOOM\ngamma\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('empty_good_nonempty_bad', 'empty', s_empty_good_nonempty_bad,
                           expect(code=0, contains=['1 of 3 changes cause it', '+ BOOM'])))

    def s_empty_two_folders(d):
        os.makedirs(os.path.join(d, 'good'))
        os.makedirs(os.path.join(d, 'bad'))
        s = write_file(d, 'always_fail.py', 'raise RuntimeError("fails on empty dir")\n')
        return ['diff', 'good', 'bad', '--', PY, s]
    cases.append(make_case('empty_two_folders', 'empty', s_empty_two_folders,
                           expect(code=3, contains='GOOD fails the same way too')))

    def s_empty_good_folder_nonempty_bad(d):
        os.makedirs(os.path.join(d, 'good'))
        write_file(d, 'bad/a.txt', b'ok\n')
        write_file(d, 'bad/b.txt', b'BOOM\n')
        write_file(d, 'bad/c.txt', b'ok\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.path.exists("b.txt") and b"BOOM" in open("b.txt","rb").read():\n'
                       '    raise ValueError("found boom file")\n')
        return ['diff', 'good', 'bad', '--', PY, s]
    cases.append(make_case('empty_good_folder_nonempty_bad', 'empty', s_empty_good_folder_nonempty_bad,
                           expect(code=0, contains=['1 of 3 changes cause it', 'b.txt: added'])))

    def s_empty_env_dump(d):
        write_file(d, 'good.env', b'')
        write_file(d, 'bad.env', b'A=1\nBAD_FLAG=yes\nB=2\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.environ.get("BAD_FLAG") == "yes":\n    raise ValueError("bad flag")\n')
        return ['diff', 'good.env', 'bad.env', '--env', '--', PY, s]
    cases.append(make_case('empty_env_dump', 'empty', s_empty_env_dump,
                           expect(code=4, contains='good.env holds no KEY=VALUE lines, so it is no environment dump')))  # refused: no KEY=VALUE

    def s_empty_both_env_dumps(d):
        write_file(d, 'good.env', b'')
        write_file(d, 'bad.env', b'')
        s = write_file(d, 'chk.py', 'raise ValueError("always fails")\n')
        return ['diff', 'good.env', 'bad.env', '--env', '--', PY, s]
    cases.append(make_case('empty_both_env_dumps', 'empty', s_empty_both_env_dumps,
                           expect(code=4, contains='good.env holds no KEY=VALUE lines, so it is no environment dump')))

    def s_empty_only_newlines(d):
        write_file(d, 'nl.txt', b'\n' * 40)
        s = write_file(d, 'chk.py',
                       'import sys\nif open(sys.argv[1],"rb").read().count(b"\\n") >= 3:\n'
                       '    raise ValueError("three newlines")\n')
        return ['shrink', 'nl.txt', '--', PY, s, '{}']
    cases.append(make_case('empty_only_newlines', 'empty', s_empty_only_newlines,
                           expect(code=0, file_eq=('nl.whittled.txt', b'\n\n\n'))))

    def s_empty_cmd_output(d):
        write_file(d, 'in.txt', _lines_with_boom(20, 11))
        s = write_file(d, 'silent.py',
                       'import sys\nif b"BOOM" in open(sys.argv[1],"rb").read():\n    sys.exit(1)\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('empty_cmd_output', 'empty', s_empty_cmd_output,
                           expect(code=0, contains='(no output)', file_eq=('in.whittled.txt', b'BOOM'))))

    # =========================================================================
    # 2. MALFORMED
    # =========================================================================
    def s_malformed_random_binary(d):
        rng = random.Random(1337)
        needle = b'\xde\xad\xbe\xef'
        a = rng.randbytes(2048).replace(needle, b'\x00\x00\x00\x00')
        b = rng.randbytes(2048).replace(needle, b'\x00\x00\x00\x00')
        write_file(d, 'rand.bin', a + needle + b)
        return ['shrink', 'rand.bin', '--', PY, fixture('contains.py'), '{}', r'\xde\xad\xbe\xef']
    cases.append(make_case('malformed_random_binary', 'malformed', s_malformed_random_binary,
                           expect(code=0, file_contains=('rand.whittled.bin', b'\xde\xad\xbe\xef'),
                                  file_max_len=('rand.whittled.bin', 64))))

    def s_malformed_invalid_utf8(d):
        lines = [f'normal utf8 line {i}\n'.encode() for i in range(40)]
        lines[19] = b'broken \x80\xff\xfe\xc3(BOOM end\n'
        write_file(d, 'badutf8.txt', b''.join(lines))
        return ['shrink', 'badutf8.txt', '--', PY, fixture('contains.py'), '{}', r'\x80\xff\xfe', 'BOOM']
    cases.append(make_case('malformed_invalid_utf8', 'malformed', s_malformed_invalid_utf8,
                           expect(code=0, file_contains=('badutf8.whittled.txt', [b'\x80\xff\xfe', b'BOOM']),
                                  file_max_len=('badutf8.whittled.txt', 32))))

    def s_malformed_nul_byte(d):
        lines = [f'text line {i}\n'.encode() for i in range(30)]
        lines[14] = b'pre\x00BOOM\x00post\n'
        write_file(d, 'nul.txt', b''.join(lines))
        return ['shrink', 'nul.txt', '--', PY, fixture('contains.py'), '{}', r'\x00BOOM\x00']
    cases.append(make_case('malformed_nul_byte', 'malformed', s_malformed_nul_byte,
                           expect(code=0, file_contains=('nul.whittled.txt', b'\x00BOOM\x00'),
                                  file_max_len=('nul.whittled.txt', 16))))

    def s_malformed_nul_after_8k_diff(d):
        head = b''.join(f'filler line {i:04d} padding text here\n'.encode() for i in range(300))  # > 8192 bytes
        write_file(d, 'good.dat', head + b'x=1\ntail\x00ok\n')
        write_file(d, 'bad.dat', head + b'x=2\ntail\x00BOOM\n')
        return ['diff', 'good.dat', 'bad.dat', '--', PY, fixture('contains.py'), '{}', r'\x00BOOM']
    cases.append(make_case('malformed_nul_after_8k_diff', 'malformed', s_malformed_nul_after_8k_diff,
                           expect(code=0, contains='1 of 2 changes cause it')))

    def s_malformed_mixed_line_endings(d):
        data = (b'crlf1\r\nlf1\ncr1\rcrlf2\r\n' * 6
                + b'keep\r\nBOOM\r\nend\r'
                + b'lf2\ncrlf3\r\ncr2\r' * 6)
        write_file(d, 'mixed.txt', data)
        return ['shrink', 'mixed.txt', '--', PY, fixture('contains.py'), '{}', r'\r\nBOOM\r\n']
    cases.append(make_case('malformed_mixed_line_endings', 'malformed', s_malformed_mixed_line_endings,
                           expect(code=0, file_contains=('mixed.whittled.txt', b'\r\nBOOM\r\n'),
                                  file_max_len=('mixed.whittled.txt', 20))))

    def s_malformed_truncated_json(d):
        full = json.dumps({'items': [{'id': i, 'name': f'item_{i}', 'val': i * 3} for i in range(40)]}, indent=2)
        write_file(d, 'trunc.json', full[:len(full) // 2])
        s = write_file(d, 'parse_json.py',
                       'import json, sys\nwith open(sys.argv[1], encoding="utf-8") as f:\n    json.load(f)\n')
        return ['shrink', 'trunc.json', '--', PY, s, '{}']
    cases.append(make_case('malformed_truncated_json', 'malformed', s_malformed_truncated_json,
                           expect(code=0, contains='JSONDecodeError')))

    def s_malformed_no_final_newline(d):
        write_file(d, 'nonl.txt', b'line1\nline2\nline3\nline4\nBOOM')
        s = write_file(d, 'chk.py',
                       'import sys\nd = open(sys.argv[1],"rb").read()\n'
                       'if b"BOOM" in d and not d.endswith(b"\\n"):\n    raise ValueError("no final newline")\n')
        return ['shrink', 'nonl.txt', '--', PY, s, '{}']
    cases.append(make_case('malformed_no_final_newline', 'malformed', s_malformed_no_final_newline,
                           expect(code=0, file_eq=('nonl.whittled.txt', b'BOOM'))))

    def s_malformed_no_final_newline_diff(d):
        write_file(d, 'good.txt', b'line1\nline2')
        write_file(d, 'bad.txt', b'line1\nline2\nextra\nBOOM')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('malformed_no_final_newline_diff', 'malformed', s_malformed_no_final_newline_diff,
                           expect(code=0, contains=['verified: GOOD + these fails as the target 3/3', '+ BOOM'])))

    def s_malformed_5mb_single_line(d):
        # Single 5 MB line of space-separated tokens, zero newlines.
        half = b'tok ' * 650000  # 2.6 MB each half => 5.2 MB total
        write_file(d, 'bigline.txt', half + b'BOOM ' + half)
        return ['shrink', 'bigline.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('malformed_5mb_single_line', 'malformed', s_malformed_5mb_single_line,
                           expect(code=0, file_eq=('bigline.whittled.txt', b'BOOM'))))

    def s_malformed_mixed_tabs_spaces(d):
        text = (
            'root:\n'
            '\tbranch1:\n'
            '    \tleaf1: ok\n'
            '\t    leaf2: ok\n'
            '  branch2:\n'
            '\t\tdeep:\n'
            '      \t  BOOM\n'
            '  \t  other: 1\n'
            '\tbranch3:\n'
            '        done: true\n'
        )
        write_file(d, 'indent.txt', text)
        return ['shrink', 'indent.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('malformed_mixed_tabs_spaces', 'malformed', s_malformed_mixed_tabs_spaces,
                           expect(code=0, file_eq=('indent.whittled.txt', b'BOOM'))))

    def s_malformed_env_dump(d):
        write_file(d, 'good.env', 'A=1\nDUP=first\n')
        write_file(d, 'bad.env',
                   'A=1\n'
                   'NO_EQUALS_LINE\n'
                   'another bad line\n'
                   'DUP=first\n'
                   'DUP=second\n'
                   '=empty_key_val\n'
                   'URL=https://example.test/?a=1&b=2\n'
                   'TRIGGER=x=y=z\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.environ.get("TRIGGER") == "x=y=z":\n    raise ValueError("triggered")\n')
        return ['diff', 'good.env', 'bad.env', '--env', '--', PY, s]
    cases.append(make_case('malformed_env_dump', 'malformed', s_malformed_env_dump,
                           expect(code=0, contains=['TRIGGER: (unset) -> x=y=z'])))

    def s_malformed_env_nul_byte(d):
        write_file(d, 'good.env', b'A=1\n')
        write_file(d, 'bad.env', b'A=1\nBAD=hi\x00there\nTRIGGER=1\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.environ.get("TRIGGER") == "1":\n    raise ValueError("triggered")\n')
        return ['diff', 'good.env', 'bad.env', '--env', '--', PY, s]
    cases.append(make_case('malformed_env_nul_byte', 'malformed', s_malformed_env_nul_byte))

    def s_malformed_file_vs_dir_diff(d):
        write_file(d, 'good/foo', b'file version\n')
        write_file(d, 'good/ok.txt', b'1\n')
        write_file(d, 'bad/foo/bar.txt', b'BOOM\n')
        write_file(d, 'bad/ok.txt', b'1\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.path.isfile(os.path.join("foo", "bar.txt")):\n    raise ValueError("dir boom")\n')
        return ['diff', 'good', 'bad', '--', PY, s]
    cases.append(make_case('malformed_file_vs_dir_diff', 'malformed', s_malformed_file_vs_dir_diff))

    def s_malformed_dir_vs_file_diff(d):
        write_file(d, 'good/foo/bar.txt', b'dir version\n')
        write_file(d, 'good/ok.txt', b'1\n')
        write_file(d, 'bad/foo', b'BOOM\n')
        write_file(d, 'bad/ok.txt', b'1\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.path.isfile("foo"):\n    raise ValueError("file boom")\n')
        return ['diff', 'good', 'bad', '--', PY, s]
    cases.append(make_case('malformed_dir_vs_file_diff', 'malformed', s_malformed_dir_vs_file_diff))

    def s_malformed_64kb_error_line(d):
        write_file(d, 'in.txt', _lines_with_boom(12, 5))
        s = write_file(d, 'bigerr.py',
                       'import sys\nif b"BOOM" in open(sys.argv[1],"rb").read():\n'
                       '    sys.stderr.write("ValueError: " + ("\'a/b/123\' " * 6000) + "\\n")\n'
                       '    sys.exit(1)\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('malformed_64kb_error_line', 'malformed', s_malformed_64kb_error_line,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    def s_malformed_only_commas(d):
        write_file(d, 'commas.txt', b',' * 40)
        s = write_file(d, 'chk.py',
                       'import sys\nif b"," in open(sys.argv[1],"rb").read():\n    raise ValueError("has comma")\n')
        return ['shrink', 'commas.txt', '--', PY, s, '{}']
    cases.append(make_case('malformed_only_commas', 'malformed', s_malformed_only_commas,
                           expect(code=0, file_eq=('commas.whittled.txt', b','))))

    def s_malformed_binary_stdout(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 7))
        s = write_file(d, 'binout.py',
                       'import sys\nif b"BOOM" in open(sys.argv[1],"rb").read():\n'
                       '    sys.stdout.buffer.write(b"\\x00\\xff\\xfe\\x80error: raw binary crash\\n")\n'
                       '    sys.exit(1)\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('malformed_binary_stdout', 'malformed', s_malformed_binary_stdout,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    # =========================================================================
    # 3. HUGE
    # =========================================================================
    def s_huge_20mb_text_one_line(d):
        # 200,000 lines * ~100 bytes = ~20 MB; line 137,421 has BOOM.
        pad = ('x' * 86) + '\n'
        path = os.path.join(d, 'big20m.txt')
        with open(path, 'wb') as f:
            chunk = []
            for i in range(200000):
                if i == 137421:
                    chunk.append(b'line_137421_BOOM_' + pad.encode())
                else:
                    chunk.append(f'line_{i:06d}_ok__{pad}'.encode())
                if len(chunk) == 4000:
                    f.write(b''.join(chunk))
                    chunk.clear()
            if chunk:
                f.write(b''.join(chunk))
        return ['shrink', 'big20m.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('huge_20mb_text_one_line', 'huge', s_huge_20mb_text_one_line,
                           expect(code=0, file_eq=('big20m.whittled.txt', b'BOOM'))))

    def s_huge_50k_files_diff(d):
        # 50,000 small files across 100 subdirectories in both good/ and bad/.
        for side in ('good', 'bad'):
            for sub in range(100):
                sub_dir = os.path.join(d, side, f'd{sub:02d}')
                os.makedirs(sub_dir, exist_ok=True)
                for j in range(500):
                    idx = sub * 500 + j
                    data = b'ok file\n'
                    if side == 'bad' and idx == 21037:
                        data = b'BOOM\n'
                    elif side == 'bad' and idx == 3501:
                        data = b'noise\n'
                    with open(os.path.join(sub_dir, f'f{idx:05d}.txt'), 'wb') as f:
                        f.write(data)
        s = write_file(d, 'chk50k.py',
                       'import os\np = os.path.join("d42", "f21037.txt")\n'
                       'if os.path.exists(p) and b"BOOM" in open(p, "rb").read():\n'
                       '    raise ValueError("boom in 50k tree")\n')
        return ['diff', 'good', 'bad', '--', PY, s]
    cases.append(make_case('huge_50k_files_diff', 'huge', s_huge_50k_files_diff,
                           expect(code=0, contains='d42/f21037.txt')))

    def s_huge_50mb_stdout(d):
        write_file(d, 'in.txt', b'a\nb\nBOOM\nc\n')
        s = write_file(d, 'flood50.py',
                       'import sys\n'
                       'if b"BOOM" in open(sys.argv[1], "rb").read():\n'
                       '    block = b"noise 0x1234 /tmp/a/b.py line 99\\n" * 32768  # ~1 MB\n'
                       '    for _ in range(50):\n'
                       '        sys.stdout.buffer.write(block)\n'
                       '    sys.stdout.buffer.flush()\n'
                       '    raise RuntimeError("after fifty mb")\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('huge_50mb_stdout', 'huge', s_huge_50mb_stdout,
                           expect(code=0, contains='RuntimeError: after fifty mb',
                                  file_eq=('in.whittled.txt', b'BOOM'))))

    # =========================================================================
    # 4. AMBIGUOUS
    # =========================================================================
    def s_ambiguous_flaky_50pct(d):
        write_file(d, 'in.txt', b'a\nBOOM\nb\n')
        s = write_file(d, 'flaky50.py',
                       'import os, sys\n'
                       'p = sys.argv[1]\n'
                       'n = int(open(p).read()) if os.path.exists(p) else 0\n'
                       'open(p, "w").write(str(n + 1))\n'
                       'if n % 2 == 0:\n    raise RuntimeError("flaky half")\n')
        return ['shrink', 'in.txt', '-j', '1', '--', PY, s, os.path.join(d, 'cnt.txt'), '{}']
    cases.append(make_case('ambiguous_flaky_50pct', 'ambiguous', s_ambiguous_flaky_50pct,
                           expect(code=3, contains='more than one way')))

    def s_ambiguous_good_also_fails(d):
        write_file(d, 'good.txt', b'BOOM\nalpha\n')
        write_file(d, 'bad.txt', b'BOOM\nbeta\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('ambiguous_good_also_fails', 'ambiguous', s_ambiguous_good_also_fails,
                           expect(code=3, contains='GOOD fails the same way too')))

    def s_ambiguous_bad_passes(d):
        write_file(d, 'good.txt', b'BOOM\n')
        write_file(d, 'bad.txt', b'clean\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('ambiguous_bad_passes', 'ambiguous', s_ambiguous_bad_passes,
                           expect(code=3, contains='passes in all')))

    def s_ambiguous_both_pass(d):
        write_file(d, 'good.txt', b'ok1\n')
        write_file(d, 'bad.txt', b'ok2\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('ambiguous_both_pass', 'ambiguous', s_ambiguous_both_pass,
                           expect(code=3, contains='passes in all')))

    def s_ambiguous_changing_msg(d):
        write_file(d, 'in.txt', _lines_with_boom(20, 9))
        s = write_file(d, 'vol.py',
                       'import os, sys, time\n'
                       'if b"BOOM" in open(sys.argv[1],"rb").read():\n'
                       '    raise ValueError(f"bad at {time.time_ns()} pid={os.getpid()} ptr=0x{os.getpid():x} in {sys.argv[1]}")\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('ambiguous_changing_msg', 'ambiguous', s_ambiguous_changing_msg,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    def s_ambiguous_two_failures(d):
        lines = [f'line {i}\n'.encode() for i in range(30)]
        lines[5] = b'BUG_A\n'
        lines[24] = b'BUG_B\n'
        write_file(d, 'in.txt', b''.join(lines))
        s = write_file(d, 'two.py',
                       'import sys\nd = open(sys.argv[1],"rb").read()\n'
                       'if b"BUG_A" in d:\n    raise ValueError("bug A")\n'
                       'if b"BUG_B" in d:\n    raise KeyError("bug B")\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}']
    cases.append(make_case('ambiguous_two_failures', 'ambiguous', s_ambiguous_two_failures,
                           expect(code=0, file_eq=('in.whittled.txt', b'BUG_A'))))

    def s_ambiguous_pair_needed(d):
        good = [f'k{i}=ok\n' for i in range(40)]
        bad = list(good)
        bad[4] = 'k4=bad\n'
        bad[12] = 'k12=noise\n'
        bad[27] = 'k27=noise\n'
        bad[35] = 'k35=bad\n'
        write_file(d, 'good.txt', ''.join(good))
        write_file(d, 'bad.txt', ''.join(bad))
        s = write_file(d, 'pair.py',
                       'import sys\nt = open(sys.argv[1]).read()\n'
                       'if "k4=bad" in t and "k35=bad" in t:\n    raise ValueError("pair required")\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, s, '{}']
    cases.append(make_case('ambiguous_pair_needed', 'ambiguous', s_ambiguous_pair_needed,
                           expect(code=0, contains=['2 of 4 changes cause it', '+ k4=bad', '+ k35=bad'])))

    def s_ambiguous_good_fails_differently(d):
        write_file(d, 'good.txt', b'BUG_A\nok\n')
        write_file(d, 'bad.txt', b'BUG_A\nBUG_B\n')
        s = write_file(d, 'diffbug.py',
                       'import sys\nd = open(sys.argv[1],"rb").read()\n'
                       'if b"BUG_B" in d:\n    raise ValueError("bug B")\n'
                       'if b"BUG_A" in d:\n    raise KeyError("bug A")\n')
        return ['diff', 'good.txt', 'bad.txt', '--', PY, s, '{}']
    cases.append(make_case('ambiguous_good_fails_differently', 'ambiguous', s_ambiguous_good_fails_differently,
                           expect(code=0, contains=['1 of 1 changes cause it', '+ BUG_B'])))

    def s_ambiguous_unmasked_word(d):
        write_file(d, 'in.txt', b'a\nBOOM\nb\n')
        s = write_file(d, 'unm.py',
                       'import os, sys\n'
                       'p = sys.argv[1]\n'
                       'n = int(open(p).read()) if os.path.exists(p) else 0\n'
                       'open(p, "w").write(str(n + 1))\n'
                       'raise ValueError(f"bad token word_{chr(65 + (n % 26))}")\n')
        return ['shrink', 'in.txt', '-j', '1', '--', PY, s, os.path.join(d, 'cnt.txt'), '{}']
    cases.append(make_case('ambiguous_unmasked_word', 'ambiguous', s_ambiguous_unmasked_word,
                           expect(code=3, contains='more than one way')))

    # =========================================================================
    # 5. OPTIONS
    # =========================================================================
    cases.append(make_case('opt_runs_0', 'options',
                           lambda d: ['check', '--runs', '0', '--', PY, '-c', 'pass'], expect(code=2)))
    cases.append(make_case('opt_runs_neg1', 'options',
                           lambda d: ['check', '--runs', '-1', '--', PY, '-c', 'pass'], expect(code=2)))
    cases.append(make_case('opt_jobs_0', 'options',
                           lambda d: ['check', '-j', '0', '--', PY, '-c', 'pass'], expect(code=2)))

    def s_opt_jobs_1000(d):
        write_file(d, 'in.txt', _lines_with_boom(25, 13))
        return ['shrink', 'in.txt', '-j', '1000', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_jobs_1000', 'options', s_opt_jobs_1000,  # -j is capped at 256
                           expect(code=2, contains='-j must be at least 1 and at most 256, not 1000')))

    cases.append(make_case('opt_timeout_0', 'options',
                           lambda d: ['check', '--timeout', '0', '--', PY, '-c', 'pass'], expect(code=2)))
    cases.append(make_case('opt_timeout_neg1', 'options',
                           lambda d: ['check', '--timeout', '-1', '--', PY, '-c', 'pass'], expect(code=2)))

    def s_opt_timeout_0001(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--timeout', '0.001', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_timeout_0001', 'options', s_opt_timeout_0001))

    def s_opt_max_runs_1(d):
        write_file(d, 'in.txt', _lines_with_boom(50, 27))
        return ['shrink', 'in.txt', '--max-runs', '1', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    # one run cannot even time the original and check an answer: refused up front, saying how many it needs
    cases.append(make_case('opt_max_runs_1', 'options', s_opt_max_runs_1,
                           expect(code=2, contains=['--max-runs counts every run', 'give at least 6'])))

    def s_opt_max_runs_6(d):
        write_file(d, 'in.txt', _lines_with_boom(50, 27))
        return ['shrink', 'in.txt', '--max-runs', '6', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_max_runs_6', 'options', s_opt_max_runs_6,
                           expect(code=0, contains='stopped early', file_contains=('in.whittled.txt', b'BOOM'))))

    def s_opt_match_bad_regex(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--match', '[', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_match_bad_regex', 'options', s_opt_match_bad_regex,
                           expect(code=2)))

    def s_opt_match_empty(d):
        return ['check', '--runs', '2', '--match', '', '--', PY, '-c', 'print("hello")']
    cases.append(make_case('opt_match_empty', 'options', s_opt_match_empty,
                           expect(custom=lambda rc, out, _: (
                               None if (rc == 2 or 'output matches' in out)
                               else 'silently ignored --match "" (reported pass instead of output matches or usage error)'
                           ))))

    def s_opt_match_never(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--match', 'THIS_WILL_NEVER_MATCH_999', '--',
                PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_match_never', 'options', s_opt_match_never,
                           expect(code=3, contains='was not found in the output')))

    def s_opt_any_failure_and_match(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        s = write_file(d, 'exit1.py', 'import sys\nprint("other")\nsys.exit(1)\n')
        return ['check', '--runs', '2', '--any-failure', '--match', 'BOOM', '--', PY, s]
    cases.append(make_case('opt_any_failure_and_match', 'options', s_opt_any_failure_and_match))

    cases.append(make_case('opt_unknown', 'options',
                           lambda d: ['check', '--no-such-option', '--', PY, '-c', 'pass'], expect(code=2)))

    def s_opt_after_dashdash(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 8))
        s = write_file(d, 'echo_opt.py',
                       'import sys\n'
                       'if b"BOOM" in open(sys.argv[-1], "rb").read():\n    raise ValueError("got opts ok")\n')
        return ['shrink', 'in.txt', '--', PY, s, '--runs', '0', '-j', '0', '--unknown', '{}']
    cases.append(make_case('opt_after_dashdash', 'options', s_opt_after_dashdash,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    cases.append(make_case('opt_missing_dashdash', 'options',
                           lambda d: ['shrink', 'in.txt', PY, '-c', 'pass'], expect(code=2)))
    cases.append(make_case('opt_nothing_after_dashdash', 'options',
                           lambda d: ['shrink', 'in.txt', '--'], expect(code=2)))

    def s_opt_timeout_nan(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--timeout', 'nan', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_timeout_nan', 'options', s_opt_timeout_nan,
                           expect(code=2)))

    def s_opt_timeout_inf(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--timeout', 'inf', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_timeout_inf', 'options', s_opt_timeout_inf,
                           expect(code=(0, 2))))

    cases.append(make_case('opt_max_runs_neg1', 'options',
                           lambda d: ['check', '--max-runs', '-1', '--', PY, '-c', 'pass'], expect(code=2)))

    def s_opt_env_with_shrink(d):
        write_file(d, 'in.txt', _lines_with_boom(10, 4))
        return ['shrink', 'in.txt', '--env', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('opt_env_with_shrink', 'options', s_opt_env_with_shrink))

    # =========================================================================
    # 6. COMMAND
    # =========================================================================
    cases.append(make_case('cmd_not_found', 'command',
                           lambda d: ['check', '--', 'nonexistent-whittle-prog-99999'],
                           expect(code=4, contains='nonexistent-whittle-prog-99999')))

    def s_cmd_hangs(d):
        write_file(d, 'hang.txt', _lines_with_boom(10, 5, boom=b'loop\n'))
        s = write_file(d, 'hang_fast.py',
                       'import sys, time\nif b"loop" in open(sys.argv[1],"rb").read():\n    time.sleep(60)\n')
        return ['shrink', 'hang.txt', '--timeout', '2', '--', PY, s, '{}']
    cases.append(make_case('cmd_hangs', 'command', s_cmd_hangs,
                           expect(code=0, contains='target: timeout', file_eq=('hang.whittled.txt', b'loop'))))

    def s_cmd_signal(d):
        write_file(d, 'sig.txt', _lines_with_boom(15, 6))
        s = write_file(d, 'sig_crash.py',
                       'import os, signal, sys\n'
                       'if b"BOOM" in open(sys.argv[1],"rb").read():\n'
                       '    os.kill(os.getpid(), signal.SIGABRT)\n')
        return ['shrink', 'sig.txt', '--', PY, s, '{}']
    cases.append(make_case('cmd_signal', 'command', s_cmd_signal,
                           expect(code=0, contains='signal', file_eq=('sig.whittled.txt', b'BOOM')),
                           posix_only=True))

    def s_cmd_outliving_child(d):
        write_file(d, 'child.txt', _lines_with_boom(8, 3))
        pid_prefix = os.path.join(d, 'childpid')
        s = write_file(d, 'spawn.py',
                       'import os, subprocess, sys\n'
                       'if b"BOOM" in open(sys.argv[2],"rb").read():\n'
                       '    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])\n'
                       '    open(f"{sys.argv[1]}.{os.getpid()}", "w").write(str(p.pid))\n'
                       '    raise RuntimeError("parent crashed with child")\n')
        return ['shrink', 'child.txt', '-j', '1', '--', PY, s, pid_prefix, '{}']

    def check_outliving_child(rc, out, folder):
        if rc != 0:
            return f'expected exit 0, got {rc}'
        time.sleep(0.3)
        pids = []
        for name in os.listdir(folder):
            if name.startswith('childpid.'):
                with contextlib.suppress(ValueError, OSError):
                    pids.append(int(read_bytes(os.path.join(folder, name)).decode().strip()))
        still_alive = [pid for pid in pids if pid_alive(pid)]
        for pid in still_alive:
            kill_pid_silent(pid)
        if not IS_WIN and still_alive:
            return f'orphaned child process(es) outlived whittle on POSIX: {still_alive}'
        return None
    cases.append(make_case('cmd_outliving_child', 'command', s_cmd_outliving_child,
                           expect(file_eq=('child.whittled.txt', b'BOOM'), custom=check_outliving_child)))

    def s_cmd_reads_stdin(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 9))
        s = write_file(d, 'rstdin.py',
                       'import sys\nif b"BOOM" in sys.stdin.buffer.read():\n    raise ValueError("stdin boom")\n')
        return ['shrink', 'in.txt', '--', PY, s]
    cases.append(make_case('cmd_reads_stdin', 'command', s_cmd_reads_stdin,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    def s_cmd_double_placeholder(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 7))
        s = write_file(d, 'dbl.py',
                       'import sys\nassert sys.argv[1] == sys.argv[2], "mismatch"\n'
                       'if b"BOOM" in open(sys.argv[1],"rb").read():\n    raise ValueError("double boom")\n')
        return ['shrink', 'in.txt', '--', PY, s, '{}', '{}']
    cases.append(make_case('cmd_double_placeholder', 'command', s_cmd_double_placeholder,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    def s_cmd_deletes_candidate(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 6))
        s = write_file(d, 'delcand.py',
                       'import os, sys\n'
                       'data = open(sys.argv[1],"rb").read()\n'
                       'os.remove(sys.argv[1])\n'
                       'if b"BOOM" in data:\n    raise ValueError("deleted boom")\n')
        return ['shrink', 'in.txt', '-j', '1', '--', PY, s, '{}']
    cases.append(make_case('cmd_deletes_candidate', 'command', s_cmd_deletes_candidate,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    def s_cmd_rewrites_candidate(d):
        write_file(d, 'in.txt', _lines_with_boom(15, 6))
        s = write_file(d, 'rewcand.py',
                       'import sys\n'
                       'data = open(sys.argv[1],"rb").read()\n'
                       'open(sys.argv[1],"wb").write(b"CORRUPTED_BY_CMD\\n")\n'
                       'if b"BOOM" in data:\n    raise ValueError("rewritten boom")\n')
        return ['shrink', 'in.txt', '-j', '1', '--', PY, s, '{}']
    cases.append(make_case('cmd_rewrites_candidate', 'command', s_cmd_rewrites_candidate,
                           expect(code=0, file_eq=('in.whittled.txt', b'BOOM'))))

    # =========================================================================
    # 7. PATHS
    # =========================================================================
    cases.append(make_case('path_missing', 'paths',
                           lambda d: ['shrink', 'does_not_exist.txt', '--', PY, '-c', 'pass'],
                           expect(code=4, contains='does_not_exist.txt')))

    def s_path_dir_to_shrink(d):
        os.makedirs(os.path.join(d, 'adir'))
        return ['shrink', 'adir', '--', PY, '-c', 'pass']
    cases.append(make_case('path_dir_to_shrink', 'paths', s_path_dir_to_shrink,
                           expect(code=4)))

    def s_path_spaces_unicode(d):
        fname = 'my café тест 日本.txt'
        write_file(d, fname, _lines_with_boom(15, 8))
        return ['shrink', fname, '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('path_spaces_unicode', 'paths', s_path_spaces_unicode,
                           expect(code=0, file_eq=('my café тест 日本.whittled.txt', b'BOOM'))))

    def s_path_readonly_out_dir(d):
        ro = os.path.join(d, 'ro')
        os.makedirs(ro)
        write_file(d, 'ro/in.txt', _lines_with_boom(10, 4))
        os.chmod(ro, 0o555)
        return ['shrink', 'ro/in.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('path_readonly_out_dir', 'paths', s_path_readonly_out_dir,
                           expect(code=4), posix_only=True))

    def s_path_git_bad_rev(d):
        git = lambda *a: subprocess.run(['git', '-C', d, '-c', 'user.name=t', '-c', 'user.email=t@x.invalid', *a],
                                        check=True, capture_output=True)
        git('init', '-q')
        write_file(d, 'a.txt', 'hello\n')
        git('add', 'a.txt')
        git('commit', '-q', '-m', 'init')
        return ['diff', 'HEAD', 'no-such-git-rev-999', '--', PY, '-c', 'pass']
    cases.append(make_case('path_git_bad_rev', 'paths', s_path_git_bad_rev,
                           expect(code=4, contains='not a file, a directory or a git revision'), needs_git=True))

    cases.append(make_case('path_git_outside_repo', 'paths',
                           lambda d: ['diff', 'HEAD~1', 'HEAD', '--', PY, '-c', 'pass'],
                           expect(code=4, contains='not a file, a directory or a git revision'),
                           needs_git=True,
                           extra_env={'GIT_CEILING_DIRECTORIES': os.path.dirname(tempfile.gettempdir())}))

    def s_path_same_good_bad(d):
        write_file(d, 'same.txt', b'a\nBOOM\nb\n')
        return ['diff', 'same.txt', 'same.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('path_same_good_bad', 'paths', s_path_same_good_bad,
                           expect(code=3, contains='GOOD fails the same way too')))

    def s_path_same_good_bad_dir(d):
        write_file(d, 'samedir/a.txt', b'BOOM\n')
        return ['diff', 'samedir', 'samedir', '--', PY, fixture('contains.py'), 'a.txt', 'BOOM']
    cases.append(make_case('path_same_good_bad_dir', 'paths', s_path_same_good_bad_dir,
                           expect(code=3, contains='GOOD fails the same way too')))

    def s_path_diff_file_and_dir(d):
        write_file(d, 'good.txt', b'ok\n')
        write_file(d, 'bad/a.txt', b'BOOM\n')
        s = write_file(d, 'chk.py',
                       'import os\nif os.path.exists("a.txt"):\n    raise ValueError("has a.txt")\n')
        return ['diff', 'good.txt', 'bad', '--', PY, s]
    cases.append(make_case('path_diff_file_and_dir', 'paths', s_path_diff_file_and_dir))

    def s_path_diff_dir_and_file(d):
        write_file(d, 'good/a.txt', b'ok\n')
        write_file(d, 'bad.txt', b'BOOM\n')
        return ['diff', 'good', 'bad.txt', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('path_diff_dir_and_file', 'paths', s_path_diff_dir_and_file))

    def s_path_git_dash_rev(d):
        return ['diff', '--output=evil.tar', 'HEAD', '--', PY, '-c', 'pass']
    cases.append(make_case('path_git_dash_rev', 'paths', s_path_git_dash_rev,
                           expect(code=2)))

    def s_path_dotfile_shrink(d):
        write_file(d, '.myconfig', _lines_with_boom(15, 7))
        return ['shrink', '.myconfig', '--', PY, fixture('contains.py'), '{}', 'BOOM']
    cases.append(make_case('path_dotfile_shrink', 'paths', s_path_dotfile_shrink,
                           expect(code=0, file_eq=('.myconfig.whittled', b'BOOM'))))

    # =========================================================================
    # 8. INTERRUPT (POSIX only)
    # =========================================================================
    def s_interrupt_sigint_shrink(d):
        write_file(d, 'long.txt', _lines_with_boom(80, 53))
        s = write_file(d, 'slow_boom.py',
                       'import sys, time\ntime.sleep(0.06)\n'
                       'if b"BOOM" in open(sys.argv[1],"rb").read():\n    raise ValueError("slow boom")\n')
        return ['shrink', 'long.txt', '--runs', '1', '-j', '1', '--', PY, s, '{}']

    def check_sigint(rc, out, folder):
        whittled = os.path.join(folder, 'long.unverified.txt')  # Ctrl-C: not verified, and so named
        orig = os.path.join(folder, 'long.txt')
        if rc != 130:  # a run that ended before the Ctrl-C tests nothing about Ctrl-C
            return f'exit {rc}, not 130: the Ctrl-C did not land during the search'
        if not os.path.exists(whittled):
            return 'no .unverified file saved after SIGINT'
        data = read_bytes(whittled)
        if b'BOOM' not in data:
            return '.unverified file lost BOOM after SIGINT'
        if len(data) >= os.path.getsize(orig):
            return f'.unverified file did not shrink before SIGINT ({len(data)}B vs {os.path.getsize(orig)}B)'
        return None
    cases.append(make_case('interrupt_sigint_shrink', 'interrupt', s_interrupt_sigint_shrink,
                           expect(custom=check_sigint), posix_only=True, sigint_after=1.0,
                           extra_env={'PYTHONUNBUFFERED': '1'}))  # its target line shows as it is printed

    return cases


def run_case(case, timeout):
    name, category = case['name'], case['category']
    if case['posix_only'] and IS_WIN:
        return {
            'name': name, 'category': category, 'exit': '-', 'seconds': 0.0,
            'verdict': 'SKIPPED', 'last_line': 'POSIX-only case skipped on Windows',
            'argv': None, 'output': '', 'reason': None, 'peak_rss_mb': None,
        }
    if case['needs_git'] and not shutil.which('git'):
        return {
            'name': name, 'category': category, 'exit': '-', 'seconds': 0.0,
            'verdict': 'SKIPPED', 'last_line': 'git not installed',
            'argv': None, 'output': '', 'reason': None, 'peak_rss_mb': None,
        }

    folder = tempfile.mkdtemp(prefix=f'whittle-hostile-{name}-')
    whittle_tmp = os.path.join(folder, '_whittle_tmp')
    os.makedirs(whittle_tmp, exist_ok=True)
    out_path = os.path.join(folder, '_whittle_out.txt')
    try:
        argv = case['setup'](folder)
        cmd = [PY, WHITTLE, *argv]
        env = dict(os.environ, TMP=whittle_tmp, TEMP=whittle_tmp, TMPDIR=whittle_tmp)
        if case['extra_env']:
            env.update(case['extra_env'])
        kw = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if IS_WIN else {'start_new_session': True}
        with open(out_path, 'wb') as out_f:
            proc = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                    stdout=out_f, stderr=subprocess.STDOUT, **kw)
            code, elapsed, peak_mb = wait_proc_with_rusage(  # Ctrl-C a while after the search began
                proc, timeout, send_sigint_after=case['sigint_after'],
                ready=lambda: b'target:' in read_bytes(out_path))
        raw = read_bytes(out_path) if os.path.exists(out_path) else b''
        output = raw.decode('utf-8', 'replace').replace('\r\n', '\n')

        reason = None
        if code is None:
            verdict = 'HUNG'
            exit_str = 'timeout'
            reason = f'timed out after {timeout}s'
        elif 'Traceback (most recent call last)' in output:
            verdict = 'CRASHED'
            exit_str = str(code)
            reason = 'Python traceback in output'
        else:
            exit_str = str(code)
            if case['check'] is not None:
                reason = case['check'](code, output, folder)
            verdict = 'WRONG' if reason else 'SURVIVED'

        non_empty = [line.strip() for line in output.splitlines() if line.strip()]
        last_line = (non_empty[-1] if non_empty else '(no output)').replace('\t', ' ')[:100]
        return {
            'name': name, 'category': category, 'exit': exit_str, 'seconds': elapsed,
            'verdict': verdict, 'last_line': last_line, 'argv': argv, 'output': output,
            'reason': reason, 'peak_rss_mb': peak_mb,
        }
    finally:
        # Ensure read-only directories are restored before cleanup
        ro = os.path.join(folder, 'ro')
        if os.path.isdir(ro):
            with contextlib.suppress(OSError):
                os.chmod(ro, 0o755)
        remove_tree(folder)


def main(argv=None):
    p = argparse.ArgumentParser(description='Hostile-input survey for whittle.py')
    p.add_argument('cases', nargs='*', help='optional case names to run (default: all)')
    p.add_argument('--timeout', type=float, default=300.0, help='per-case hard timeout in seconds (default: 300; 50,000 files took 109 s on Windows)')
    p.add_argument('--details', help='optional JSON path to dump full per-case diagnostics (output, argv, peak RSS)')
    args = p.parse_args(argv)

    all_cases = build_cases()
    by_name = {c['name']: c for c in all_cases}
    if args.cases:
        unknown = [n for n in args.cases if n not in by_name]
        if unknown:
            p.error(f'unknown case(s): {", ".join(unknown)}')
        selected = [by_name[n] for n in args.cases]
    else:
        selected = all_cases

    results = []
    for case in selected:
        res = run_case(case, args.timeout)
        results.append(res)
        # control characters printed as \xNN: two raw NUL bytes made git (and GitHub) show the saved survey as binary
        last = ''.join(c if c >= ' ' or c == '\t' else f'\\x{ord(c):02x}' for c in res['last_line'])
        print(f"{res['name']} | {res['category']} | exit {res['exit']} | {res['seconds']:.2f}s | "
              f"{res['verdict']} | {last}", flush=True)

    counts = {v: sum(r['verdict'] == v for r in results) for v in ('SURVIVED', 'CRASHED', 'HUNG', 'WRONG', 'SKIPPED')}
    ran = len(results) - counts['SKIPPED']
    summary = (f"survived {counts['SURVIVED']} of {ran}; crashed {counts['CRASHED']}; "
               f"hung {counts['HUNG']}; wrong {counts['WRONG']}")
    if counts['SKIPPED']:
        summary += f"; skipped {counts['SKIPPED']}"
    print(summary, flush=True)

    if args.details:
        dump = [{
            'name': r['name'],
            'category': r['category'],
            'exit': r['exit'],
            'seconds': round(r['seconds'], 3),
            'verdict': r['verdict'],
            'reason': r['reason'],
            'peak_rss_mb': r['peak_rss_mb'],
            'argv': r['argv'],
            'last_15_lines': r['output'].splitlines()[-15:],
        } for r in results]
        with open(args.details, 'w', encoding='utf-8') as f:
            json.dump(dump, f, indent=2)
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(errors='backslashreplace')
    sys.exit(main())
