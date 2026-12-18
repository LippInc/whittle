#!/usr/bin/env python3
"""whittle: find the smallest thing that still breaks it.

Give whittle something that fails, plus the command that shows the failure. It hands back the smallest piece that
still fails *the same way*, and checks the answer both ways:

    whittle shrink crash.json -- python3 parse.py {}        the few bytes of a big input that still crash a program
    whittle diff good.toml bad.toml -- app --config {}      the changed lines of a config that break it
    whittle diff good.env bad.env --env -- pytest -x         the environment variable that breaks it
    whittle diff v1.4 v1.5 -- python3 -m pytest tests/x.py   the changed lines of the code that break the tests
    whittle check --runs 20 -- pytest -x                     whether a failure is stable, and every way it fails

One algorithm does all of it: delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing
Input", 2002). Each mode only turns its input into units and knows how to build a candidate from some of them;
running, fingerprinting, searching, caching and checking are shared. Standard library only, Python 3.9+.

The file reads top to bottom: running a command and naming its failure, the search, the work folders, the shrink
mode, the diff modes, then the command line.
"""
import argparse
import difflib
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

TAIL = 65536  # bytes of a run's output we read: enough for any traceback, safe against a program that floods
EXCEPTION = re.compile(r'\b([A-Z]\w*(?:Error|Exception|Exit|Interrupt|Failure|Fault))\b')
PY_FRAME = re.compile(r'File "[^"]*", line \d+, in (\S+)')  # Python prints the innermost frame last
AT_FRAME = re.compile(r'^\s+at (?:async )?([\w.$<>]+)[ (]', re.M)  # JavaScript and Java print it first
FAILED_TEST = re.compile(r'^(?:FAILED|ERROR|FAIL:|ERROR:)\s+(\S+)', re.M)  # pytest and unittest summaries
ERRORISH = re.compile(r'error|exception|panic|fatal|assert|abort|fail', re.I)
VOLATILE = [(re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.I), '<uuid>'),
            (re.compile(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.,\d]*'), '<time>'), (re.compile(r'0x[0-9a-f]+', re.I), '<hex>'),
            (re.compile(r'(?:[A-Za-z]:)?[\\/][^\s:"\'<>|]+'), '<path>'), (re.compile(r'\d+'), 'N')]


class Stop(Exception):
    """--max-runs is spent: the search ends and reports the best answer found so far."""


def mask(text):
    """Blank out what changes from run to run (temp paths, ids, times, addresses, numbers) and keep the words."""
    for form in {tempfile.gettempdir(), tempfile.gettempdir().replace('\\', '/')}:
        text = text.replace(form, '<tmp>')
    for pattern, placeholder in VOLATILE:
        text = pattern.sub(placeholder, text)
    return text


def signature(text):
    """Name a failure by what survives any change to the input: exception type, innermost function, failed tests.

    Without this, plain delta debugging drifts: shrinking a crash in a JSON parser happily ends at an empty file,
    which also exits 1, but with a syntax error, a different and much easier bug. Programs that print none of these
    get their last error-looking line instead, masked, so a path or a number in it cannot split one failure in two.
    """
    frames = PY_FRAME.findall(text)[-1:] or AT_FRAME.findall(text)[:1]
    parts = EXCEPTION.findall(text)[-1:] + ['in ' + f for f in frames] + sorted(set(FAILED_TEST.findall(text)))
    lines = [line.strip() for line in mask(text).splitlines() if line.strip()] or ['(no output)']
    return ' '.join(parts) or next((line for line in reversed(lines) if ERRORISH.search(line)), lines[-1])[:200]


def kill_tree(proc):
    """Kill a run and everything it started; killing only the parent would leave e.g. `pytest -n 4` workers alive."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # each run leads its own process group (start_new_session)
        except OSError:
            pass
    proc.wait()


class Runner:
    """Runs the user's command and reduces each run to a fingerprint.

    No shell: the words after `--` are passed as they are, `{}` becomes the candidate's path, and when there is no
    `{}` a candidate file is fed on stdin. Output goes to a temp file of which only the last 64 KB are read.
    """

    def __init__(self, cmd, args):
        self.cmd = [shutil.which(cmd[0]) or cmd[0]] + cmd[1:]  # resolves pytest.exe / npm.cmd on Windows
        self.args, self.timeout, self.count, self.live, self.lock = args, args.timeout, 0, set(), threading.Lock()
        self.pool = ThreadPoolExecutor(args.jobs)

    def run(self, arg=None, cwd=None, env=None):
        """Run the command once; return (fingerprint, seconds)."""
        feed = arg and os.path.isfile(arg) and not any('{}' in word for word in self.cmd)
        group = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
        with tempfile.TemporaryFile() as out, open(arg if feed else os.devnull, 'rb') as stdin:
            start = time.monotonic()
            try:
                proc = subprocess.Popen([w.replace('{}', arg or '{}') for w in self.cmd], stdin=stdin, stdout=out,
                                        stderr=out, cwd=cwd, env=dict(env or os.environ, PYTHONDONTWRITEBYTECODE='1'), **group)
            except OSError as error:
                raise SystemExit(f'whittle: cannot run {self.cmd[0]!r}: {error.strerror or error}')
            with self.lock:
                self.count += 1
                self.live.add(proc)
            try:
                code = proc.wait(self.timeout)
            except subprocess.TimeoutExpired:
                kill_tree(proc)
                code = None
            with self.lock:
                self.live.discard(proc)
            out.seek(max(0, os.fstat(out.fileno()).st_size - TAIL))
            return self.fingerprint(code, out.read().decode('utf-8', 'replace')), time.monotonic() - start

    def fingerprint(self, code, text):
        """pass, timeout, or exit/signal plus the failure's signature; --match and --any-failure replace the last part."""
        if self.args.match:
            return 'output matches' if re.search(self.args.match, text) else 'no match'
        if code is None or code == 0:
            return 'timeout' if code is None else 'pass'
        kind = f'signal {-code}' if code < 0 else f'exit {code}'
        return 'failure' if self.args.any_failure else f'{kind}: {signature(text)}'

    def stop_all(self):
        """Ctrl-C or --max-runs: kill every run still alive, so no orphan keeps the machine busy."""
        with self.lock:
            live = list(self.live)
        for proc in live:
            kill_tree(proc)


class Search:
    """Delta debugging (ddmin) over a list of units, with a cache and parallel runs.

    ddmin splits the units into n chunks and tests each chunk, then each complement. The first candidate that still
    fails becomes the new set; when none fails it splits twice as fine, and it stops when no single unit can go, so
    the answer is 1-minimal: removing any one unit makes the failure disappear. Candidates are tuples of the units'
    original indices, so the cache knows a subset however ddmin reached it. A round's candidates run in parallel, but
    the winner is always the first failing one in list order: the answer never depends on -j or on timing.
    """

    def __init__(self, fails, pool, on_better):
        self.fails, self.pool, self.on_better, self.cache, self.best = fails, pool, on_better, {}, None

    def first_failing(self, candidates):
        """Return the first candidate in list order that still fails, running only as many as that takes."""
        while True:
            for candidate in candidates:
                if candidate not in self.cache:
                    break
                if self.cache[candidate]:
                    if self.best is None or len(candidate) < len(self.best):
                        self.best = candidate
                        self.on_better(candidate)
                    return candidate
            else:
                return None
            batch = [c for c in dict.fromkeys(candidates) if c not in self.cache][:self.pool._max_workers]
            self.cache.update(zip(batch, self.pool.map(self.fails, batch)))

    def ddmin(self, units):
        """Return a 1-minimal failing subset of `units` (which must fail as a whole)."""
        units, n = tuple(units), 2
        if self.first_failing([()]) is not None:
            return ()
        while len(units) >= 2:
            size = len(units)
            chunks = [units[i * size // n:(i + 1) * size // n] for i in range(n)]
            rests = [tuple(u for chunk in chunks[:i] + chunks[i + 1:] for u in chunk) for i in range(n)] if n > 2 else []
            hit = self.first_failing(chunks + rests)
            if hit is not None:
                units, n = hit, 2 if hit in chunks else max(n - 1, 2)  # after a complement, keep the granularity
            elif n < size:
                n = min(2 * n, size)
            else:
                break
        return units


def reduce(args, runner, rounds, fails_on, save):
    """Run ddmin once per round. Each round regroups what the last one kept into (group, removable) pairs, finer
    each time (shrink: blocks, lines, tokens, bytes; diff: files, hunks, lines). Fixed groups are always kept.
    Every smaller failing candidate is saved at once, so Ctrl-C or --max-runs still leaves the best answer so far."""
    best = [None]

    def better(kept):
        best[0] = kept
        save(kept)

    try:
        for regroup in rounds:
            groups = regroup(best[0])
            pick = lambda keep, g=groups: [u for i, (group, removable) in enumerate(g) if not removable or i in keep for u in group]
            test = lambda keep, pick=pick: budget(runner, args) or fails_on(pick(set(keep)))
            search = Search(test, runner.pool, lambda keep, pick=pick: better(pick(set(keep))))
            better(pick(set(search.ddmin(i for i, (_, removable) in enumerate(groups) if removable))))
    except (Stop, KeyboardInterrupt):
        runner.stop_all()
        print('stopped early: reporting the smallest failing case found so far')
    return best[0]


def budget(runner, args):
    if args.max_runs and runner.count >= args.max_runs:
        raise Stop
    return False


def table(results):
    """Print each distinct outcome once: how often, and how long the runs took."""
    for fp in sorted({fp for fp, _ in results}, key=lambda f: -sum(r[0] == f for r in results)):
        secs = sorted(s for f, s in results if f == fp)
        print(f'  {len(secs):3}x  {fp}  ({secs[0]:.2f}-{secs[-1]:.2f} s)')


def repeat(runner, args, attempt, candidate):
    return list(runner.pool.map(lambda _: attempt(candidate), range(args.runs)))


def trust(runner, args, what, attempt, candidate):
    """Run the failing case --runs times and return its fingerprint; refuse to start on a flaky or passing case."""
    results = repeat(runner, args, attempt, candidate)
    outcomes = {fp for fp, _ in results}
    if outcomes <= {'pass', 'no match'}:
        raise SystemExit(f'whittle: {what} does not fail ({args.runs}/{args.runs} runs pass), so there is nothing to find')
    if len(outcomes) > 1:
        table(results)
        raise SystemExit(f'whittle: {what} does not fail the same way every time; try `whittle check`, --match or --any-failure')
    if runner.timeout is None and outcomes != {'timeout'}:  # later runs get 3x the slowest first run, plus a second
        runner.timeout = 3 * max(s for _, s in results) + 1
    return outcomes.pop()


class Workspace:
    """One private temp folder per worker thread, so parallel runs never see each other's candidates.

    Tree modes copy GOOD into each folder once; after that a candidate only rewrites the files the diff touches.
    """

    def __init__(self, seed=None):
        self.local, self.dirs, self.seed = threading.local(), [], seed or {}

    def dir(self):
        if not hasattr(self.local, 'dir'):
            self.local.dir = tempfile.mkdtemp(prefix='whittle-')
            self.dirs.append(self.local.dir)
            self.write(self.seed)
        return self.local.dir

    def write(self, files):
        """Write {relative path: bytes}; None deletes. Files are closed before the run (Windows locks open files)."""
        for path, data in files.items():
            full = os.path.join(self.dir(), *path.split('/'))
            if data is None:
                os.path.exists(full) and os.remove(full)
            else:
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, 'wb') as f:
                    f.write(data)
        return self.dir()

    def clean(self):
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)


def indent(line):
    return len(line) - len(line.lstrip()) if line.strip() else None


def blocks(data, level):
    """Pieces where each block at this indentation level is one removable piece.

    Grammar-free hierarchical delta debugging: a block is a line, every deeper-indented line after it, and a closing
    line at its own indent that starts with ) ] or } (JSON, C and JS close that way; Python and YAML do not). Removing
    a block removes its whole subtree, so a 300-line function or JSON object goes in one step and the input stays
    well-formed far more often than when lines are cut at random. Works on any indented text, no parser needed.
    """
    lines, pieces, i = data.splitlines(keepends=True), [], 0
    while i < len(lines):
        j = i + 1
        if indent(lines[i]) == level and lines[i].lstrip()[:1] not in b')]}':
            while j < len(lines) and (indent(lines[j]) is None or indent(lines[j]) > level):
                j += 1
            j += j < len(lines) and indent(lines[j]) == level and lines[j].lstrip()[:1] in b')]}'
        pieces.append(([b''.join(lines[i:j])], j - i > 1))
        i = j
    return pieces


def shrink(args, runner):
    """Shrink one input file. Passes go from coarse to fine (blocks by level, lines, tokens, bytes below a size),
    each working on what the last one kept; the candidate keeps the original file name, extension included."""
    name, ws = os.path.basename(args.file), Workspace()
    with open(args.file, 'rb') as f:
        original = f.read()
    attempt = lambda data: runner.run(ws.write({name: data}) and os.path.join(ws.dir(), name))
    target = trust(runner, args, args.file, attempt, original)
    print(f'target: {target}  (the same in {args.runs}/{args.runs} runs)')
    out = args.output or '{0}.min{1}'.format(*os.path.splitext(args.file))
    levels = sorted({indent(line) for line in original.splitlines()} - {None})
    rounds = [lambda kept, lv=lv: blocks(b''.join(kept or [original]), lv) for lv in levels] + [
        lambda kept: [([line], True) for line in b''.join(kept).splitlines(keepends=True)],
        lambda kept: [([token], True) for token in re.findall(rb'\w+|\s+|[^\w\s]', b''.join(kept))],
        lambda kept: [([b''.join(kept)[i:i + 1]], True) for i in range(len(b''.join(kept)) * (len(b''.join(kept)) <= args.byte_limit))]]
    data = b''.join(reduce(args, runner, rounds, lambda kept: attempt(b''.join(kept))[0] == target,
                           lambda kept: save(out, b''.join(kept))) or [original])
    save(out, data)
    confirmed = [fp for fp, _ in repeat(runner, args, attempt, data)].count(target)
    print(f'{len(original):,} bytes -> {len(data):,} bytes ({100 * len(data) / max(1, len(original)):.2g} %) in '
          f'{runner.count} runs; saved to {out}\nverified: fails as the target in {confirmed}/{args.runs} runs')
    print('---\n' + data.decode('utf-8', 'replace') if len(data) <= 400 else '')
    return 0 if confirmed == args.runs else 1


def save(path, data):
    try:
        with open(path, 'wb') as f:
            f.write(data)
    except OSError as error:
        raise SystemExit(f'whittle: cannot write {path}: {error.strerror}')


def load(spec):
    """One side of a diff as {path: bytes}: a file, a directory, or a git revision of the current repository.

    Revisions are read with `git archive` into memory, so no checkout is touched; member names that would land
    outside the work folder (absolute, or with ..) are refused, so a hostile tree cannot write anywhere else.
    """
    if os.path.isfile(spec):
        with open(spec, 'rb') as f:
            return {os.path.basename(spec): f.read()}
    if os.path.isdir(spec):
        return {os.path.relpath(os.path.join(d, f), spec).replace(os.sep, '/'): open(os.path.join(d, f), 'rb').read()
                for d, dirs, files in os.walk(spec) if not dirs.__setitem__(slice(None), [x for x in dirs if x != '.git'])
                for f in files}
    tar = subprocess.run(['git', 'archive', '--format=tar', spec], capture_output=True) if spec[:1] != '-' else None
    if not tar or tar.returncode:
        raise SystemExit(f'whittle: {spec} is not a file, a directory or a git revision of the repository here')
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
        if any(m.name.startswith('/') or '..' in m.name.split('/') for m in t.getmembers()):
            raise SystemExit(f'whittle: {spec} holds paths outside its own tree; refusing to write them')
        return {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}


def is_text(data):
    return data is not None and b'\0' not in data[:8192]


def similar(a, b):
    return difflib.SequenceMatcher(None, a.splitlines(), b.splitlines(), autojunk=False).ratio()


def plan(good, bad):
    """Slots (one per changed file: old path, new path, whole-file?) and the edits of each slot.

    Text files get one edit per changed block of lines; added, deleted and binary files get one whole-file edit.
    A deleted and an added text file that are at least 50 % alike are a rename (git's own rule): one 'move' edit
    plus line edits against the old content, so the culprit lines can be found without dragging in the rename and
    every import that follows it. An edit is (slot, kind, first line, end line, new lines), in GOOD's numbering.
    """
    gone, slots = [p for p in sorted(good) if p not in bad], [(p, p) for p in sorted(good) if p in bad and good[p] != bad[p]]
    for path in sorted(p for p in bad if p not in good):
        old = max((g for g in gone if is_text(good[g]) and is_text(bad[path])), key=lambda g: similar(good[g], bad[path]), default=None)
        if old and similar(good[old], bad[path]) >= 0.5:
            gone.remove(old)
        slots.append((old if old and similar(good[old], bad[path]) >= 0.5 else None, path))
    slots = [(old, new, not (is_text(good.get(old)) and is_text(bad.get(new)))) for old, new in slots + [(p, None) for p in gone]]
    groups = []
    for s, (old, new, whole) in enumerate(slots):
        matcher = None if whole else difflib.SequenceMatcher(None, good[old].splitlines(True), bad[new].splitlines(True), autojunk=False)
        groups.append([(s, 'whole', 0, 0, ())] if whole else [(s, 'move', 0, 0, ())] * (old != new) + [
            (s, 'lines', i1, i2, tuple(bad[new].splitlines(True)[j1:j2])) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != 'equal'])
    return slots, groups


def refine(edit):
    """Split a block edit into single-line edits, so the answer is 1-minimal line by line (the 5 lines that matter,
    not the 28-line block around them). Equal-sized blocks pair old and new line by line; others delete and insert."""
    s, kind, i1, i2, new = edit
    if kind != 'lines' or len(new) + i2 - i1 <= 2 and len(new) == i2 - i1:
        return [edit]
    if len(new) == i2 - i1:
        return [(s, kind, i1 + k, i1 + k + 1, (line,)) for k, line in enumerate(new)]
    return [(s, kind, j, j + 1, ()) for j in range(i1, i2)] + [(s, kind, i2, i2, (line,)) for line in new]


def materialize(slots, chosen, good, bad):
    """The files of one candidate: every changed slot written as GOOD plus the chosen edits (None = absent)."""
    files = {}
    for s, (old, new, whole) in enumerate(slots):
        mine = sorted((e for e in chosen if e[0] == s), key=lambda e: e[2:4])
        files.update({p: None for p in (old, new) if p})
        if whole and (mine and new or not mine and old):
            files[new if mine else old] = bad[new] if mine else good[old]
        elif not whole:
            lines, out, pos = good[old].splitlines(True), [], 0
            for _, kind, i1, i2, added in (e for e in mine if e[1] == 'lines'):
                out, pos = out + lines[pos:i1] + list(added), max(pos, i2)
            files[new if any(e[1] == 'move' for e in mine) else old] = b''.join(out + lines[pos:])
    return files


def describe(edit, slots, good):
    """One edit as a person reads a diff: where, what went, what came."""
    s, kind, i1, i2, new = edit
    old, path, _ = slots[s]
    if kind != 'lines':
        return f'{old} -> {path} (renamed)' if kind == 'move' else f'{path or old}: ' + (
            'added' if not old else 'deleted' if not path else 'binary content changed')
    text = lambda lines, sign: ''.join(f'    {sign} {line.decode("utf-8", "replace").rstrip()}\n' for line in lines)
    return f'{path}:{i1 + 1}\n' + text(good[old].splitlines(True)[i1:i2], '-') + text(new, '+').rstrip()


def read_env(path):
    """KEY=VALUE lines as `env` or Windows `set` print them (blank lines, # comments and `export ` are skipped).
    Keys are case-insensitive on Windows, like the environment itself (Path and PATH are one variable there)."""
    pairs = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f.read().splitlines():
            if line.strip() and not line.lstrip().startswith('#') and '=' in line:
                key, value = re.sub(r'^\s*export\s+', '', line).split('=', 1)
                pairs[key.upper() if os.name == 'nt' else key] = value
    return pairs


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways."""
    if args.env:
        good, bad = read_env(args.good), read_env(args.bad)
        edits = [k for k in sorted(set(good) | set(bad)) if good.get(k) != bad.get(k)]
        base = dict(os.environ, **good)
        attempt = lambda keys: runner.run(env={k: v for k, v in dict(base, **{k: bad.get(k) for k in keys}).items() if v is not None})
        rounds, show = [lambda _: [([k], True) for k in edits]], lambda k: f'{k}: {good.get(k, "(unset)")} -> {bad.get(k, "(unset)")}'
    else:
        good, bad = load(args.good), load(args.bad)
        if (len(good) == 1 == len(bad)) and os.path.isfile(args.good) and os.path.isfile(args.bad):
            good = {os.path.basename(args.bad): good.popitem()[1]}  # one file: the candidate keeps BAD's name
        slots, groups = plan(good, bad)
        edits, ws = [r for group in groups for e in group for r in refine(e)], Workspace(good)
        single = os.path.isfile(args.bad) and next(iter(good))
        attempt = lambda chosen: runner.run(os.path.join(ws.write(materialize(slots, chosen, good, bad)), single or ''),
                                            cwd=None if single else ws.dir())
        rounds = [lambda _: [(group, True) for group in groups], lambda kept: [([e], True) for e in kept],
                  lambda kept: [([r], True) for e in kept for r in refine(e)]]
        show = lambda e: describe(e, slots, good)
    if not edits:
        raise SystemExit('whittle: GOOD and BAD are the same, so no change can cause the failure')
    target = trust(runner, args, args.bad, attempt, edits)
    clean = [fp for fp, _ in repeat(runner, args, attempt, [])]
    print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))})')
    if target in clean:
        raise SystemExit('whittle: GOOD fails the same way too, so the difference is not what causes it')
    found = reduce(args, runner, rounds, lambda chosen: attempt(chosen)[0] == target, lambda chosen: None) or edits
    print(f'{len(found)} of {len(edits)} changes cause it ({runner.count} runs):')
    print('\n'.join('  ' + show(e) for e in found))
    yes = [fp for fp, _ in repeat(runner, args, attempt, found)].count(target)
    back = [fp for fp, _ in repeat(runner, args, attempt, [e for e in edits if e not in found])].count(target)
    print(f'verified: GOOD + these fails as the target {yes}/{args.runs}; BAD - these fails that way {back}/{args.runs}'
          + ('\nso reverting just these fixes it' if not back else '\nother changes also cause it on their own'))
    return 0 if yes == args.runs else 1


def check(args, runner):
    """Run the command --runs times and show every distinct way it ended (exit 1 when there is more than one)."""
    results = repeat(runner, args, lambda _: runner.run(), None)
    table(results)
    return 0 if len({fp for fp, _ in results}) == 1 else 1


def parse(argv):
    """Split at `--` (the user's command is never parsed by us), then parse whittle's own options."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--runs', type=int, default=3, help='runs for each check of an answer, and for check (default 3)')
    common.add_argument('--timeout', type=float, help='seconds per run (default: 3x the slowest first run + 1)')
    common.add_argument('-j', '--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2), help='parallel runs')
    common.add_argument('--match', help='a run counts as the failure iff its output matches this regex')
    common.add_argument('--any-failure', action='store_true', help='every non-zero exit counts as the same failure')
    common.add_argument('--max-runs', type=int, help='stop after this many runs and report the best so far')
    p = argparse.ArgumentParser(prog='whittle', description=__doc__.split('\n\n')[0])
    sub = p.add_subparsers(dest='mode', required=True)
    s = sub.add_parser('shrink', parents=[common], help='shrink a failing input to the smallest that fails the same way')
    s.add_argument('file')
    s.add_argument('-o', '--output', help='where to write the result (default FILE.min.EXT)')
    s.add_argument('--byte-limit', type=int, default=2048, help='run the byte pass only below this size')
    d = sub.add_parser('diff', parents=[common], help='find which changes between GOOD and BAD cause the failure')
    d.add_argument('good', help='a file, a directory, or a git revision')
    d.add_argument('bad')
    d.add_argument('--env', action='store_true', help='GOOD and BAD are environment dumps (env > good.env)')
    sub.add_parser('check', parents=[common], help='run a command --runs times and list every outcome')
    cut = argv.index('--') if '--' in argv else len(argv)
    args = p.parse_args(argv[:cut])
    if not argv[cut + 1:]:
        p.error('put the command to run after `--`, e.g. whittle shrink crash.json -- python3 parse.py {}')
    if args.runs < 1 or args.jobs < 1:
        p.error('--runs and -j must be at least 1')
    for path in [getattr(args, 'file', None)] + ([args.good, args.bad] if args.mode == 'diff' and args.env else []):
        if path and not os.path.isfile(path):
            p.error(f'no such file: {path}')
    return args, argv[cut + 1:]


def main(argv=None):
    args, cmd = parse(sys.argv[1:] if argv is None else argv)
    runner = Runner(cmd, args)
    try:
        return {'shrink': shrink, 'diff': diff, 'check': check}[args.mode](args, runner)
    except KeyboardInterrupt:
        runner.stop_all()
        return 130
    finally:
        runner.pool.shutdown(wait=False)


if __name__ == '__main__':
    sys.exit(main())
