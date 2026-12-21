"""Running the user's command: one run per candidate, on a pool of threads, each reduced to its fingerprint;
the progress line; and the helper process in which --match searches the output."""
import codecs
import concurrent.futures
import re
import contextlib
import faulthandler
import locale
import multiprocessing
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import NamedTuple

from .masking import Whole
from .refusals import Usage
from .scope import work_folder_error
from .traces import ERRORISH
from .fingerprint import (Outcome, as_printed, extra_error_lines, failing_tests, failure, line_said, pointed_at,
                          render, render_in_full)
from .processes import JOBS, NEW_GROUP, RUN_MARK, children, kill_tree, mark_of, subreaper
from .workspace import Workspace


KEEP = 65536  # bytes read from each end of a run's stdout and of its stderr (all of a stream up to twice this)
MIDDLE = 16 * 1024 * 1024  # bytes of a long output's middle searched for lines that look like an error
ERROR_WORD = re.compile(ERRORISH.pattern.encode(), re.I)  # traces.ERRORISH in bytes: the middle is searched undecoded
MATCH_LIMIT = 10  # seconds one --match search may take: past it the pattern is taken to backtrack without end
CONTROL = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f]')  # every control character but the tab and the line feed
NOTICE = 10  # seconds a run may go on with no timeout set before whittle says that it is waiting, and why
# a check run that went past the timeout whittle set itself runs once more with this many times as long: under load
# (a suite on a busy WSL) a 0.05 s script took over its 1.2 s, and an answer that fails every time read as flaky
PATIENCE = 10
# a search run past that timeout: the original, run again (the yardstick), must now take this many times as long as
# when trust() timed it for whittle to call the machine slower; under that, the candidate hangs (see Runner.again)
SLOWER = 1.5
REUSE = 5  # seconds one yardstick's result stands for every search run that went past the timeout meanwhile


QUIET = None  # in the helper process: where faulthandler writes (nowhere)


class Ran(NamedTuple):
    """One run of the command: how it ended, and how long it took."""
    outcome: Outcome
    seconds: float


class Late(Ran):
    """A run killed at its timeout: `limit`, that timeout. A search that knows how the run was staged may ask whether
    the machine got slower (`again`: only when whittle set the timeout itself)."""

    def again(self, attempt, candidate):
        """This run, or a second one of `candidate` through `attempt` with a longer timeout (see Runner.again)."""
        return self.runner.again(attempt, candidate, self)


class Stop(Exception):
    """--max-runs is spent: the search ends and reports the best answer found so far."""


def head_and_tail(file):
    """A run's stdout or stderr as text: all of it up to 128 KB, past that its first and its last 64
    KB, and between them the lines of the middle that look like an error (see error_lines_in). The
    last part holds a traceback printed at the end; the first one an error printed before a long
    dump on the same stream, and the start of a long line (an exception that echoes a big input)."""
    size = os.fstat(file.fileno()).st_size
    file.seek(0)
    if size <= 2 * KEEP:
        return decoded(file.read())
    head = file.read(KEEP)
    middle = error_lines_in(file.read(min(size - 2 * KEEP, MIDDLE)))
    file.seek(size - KEEP)
    tail = decoded(file.read(), cut_before=True)
    return decoded(head, cut_after=True) + '\n...\n' + middle + tail


def error_lines_in(data):
    """The lines of a long output's middle that look like an error (100 at most, 2,000 bytes each),
    each followed by `...`: an error printed between a long banner and a long dump was cut out with
    the middle."""
    found, end = [], 0
    for word in ERROR_WORD.finditer(data):
        if word.start() < end:
            continue
        start, end = data.rfind(b'\n', 0, word.start()) + 1, data.find(b'\n', word.end())
        end = len(data) if end < 0 else end
        found.append(decoded(data[start:min(end, start + 2000)]) + '\n...\n')
        if len(found) == 100:
            break
    return ''.join(found)


def decoded(data, cut_before=False, cut_after=False):
    """Bytes a program wrote, as text: UTF-8, or else the system's code page. Python on Windows writes to a pipe in
    cp1252, so a curly quote in a message came out as U+FFFD and no longer paired. A part cut from a longer output
    may start or end inside a UTF-8 character: those bytes go first, else the whole part read as the code page, and
    one failure printed after 140 KB of Cyrillic got two fingerprints, as the cut moved with the output's length."""
    text = data
    if cut_before:  # at most 3 bytes of a character begun before the cut (UTF-8's continuation bytes: 0x80-0xBF)
        skip = 0
        while skip < min(3, len(text)) and 0x80 <= text[skip] <= 0xBF:
            skip += 1
        text = text[skip:]
    try:
        return codecs.getincrementaldecoder('utf-8')().decode(text, final=not cut_after)  # leaves a cut character out
    except UnicodeDecodeError:  # a byte the code page has no character for reads \xNN: as U+FFFD, `caf\xe9` and
        return data.decode(locale.getpreferredencoding(False), 'backslashreplace')  # `caf\xe8` were one failure


def printable(text):
    """`text` as the terminal may be shown it: a line end (CRLF as LF, for print writes LF as CRLF on Windows) and a tab
    stay; any other control character, which a terminal would act on (a title, a cursor move, a backspace over
    what was printed), is written as its code, `\\x1b`. The answer's file keeps its bytes exactly."""
    return CONTROL.sub(lambda found: f'\\x{ord(found.group()):02x}', text.replace('\r\n', '\n'))


class Runner:
    """Runs the user's command and reduces each run to a fingerprint.

    No shell: the words after `--` are passed as they are, `{}` becomes the candidate's path, and when there is no
    `{}` a candidate file is fed on stdin. stdout and stderr go to two temp files, of which at most the first and the
    last 64 KB of each are read (`head_and_tail`): a run that floods the terminal cannot fill memory, nor hide an
    error by printing more after it. Every run's process is kept in `processes` (list.append is atomic, so worker
    threads need no lock); `run_count` is their number. On POSIX each run leads its own process group, and the whole
    group is killed when the run ends, so a `server &` it left behind cannot pile up over a thousand runs; on Linux
    what left the group too (see reap); on Windows each run has a Job Object (see windows_jobs).
    """

    def __init__(self, cmd, args, as_program=False):
        self.typed = list(cmd)  # the command as the user typed it (for the hints that tell it back)
        self.cmd = [shutil.which(cmd[0]) or cmd[0]] + cmd[1:]  # resolves pytest.exe / npm.cmd on Windows
        self.args = args
        self.timeout = args.timeout
        self.processes = []  # every run's process, in the order they started
        self.pool = concurrent.futures.ThreadPoolExecutor(args.jobs)
        self.matcher = args.match and multiprocessing.get_context('spawn').Pool(1, helper_start)  # see matches()
        self.workspace = Workspace()
        self.progress = ProgressLine(self.processes)
        self.waiting_said = False  # whether the 'no timeout, still waiting' line was shown
        self.closing = False  # set by close(): no new run may start
        self.stopped = False  # set when Ctrl-C or --max-runs ended the search: nothing more is searched
        self.interrupted = False  # set when Ctrl-C ended the search: exit 130 at once, no verification runs
        self.source = None  # the input (a Source), for the strict fingerprint; None: none is made (check)
        self.keep_text = False  # check's: each failure keeps its output, to tell weak-basis runs apart by their lines
        self.why = 'Ctrl-C'  # what stopped whittle, when something did (a signal's name: see main)
        self.signalled = 0  # the number of the signal (SIGTERM, SIGHUP) that stopped whittle, if one did
        self.spawning = threading.Lock()  # a run starts, or reap() looks at whittle's children: one at a time
        self.alive = set()  # the runs started and not yet ended
        self.reaping = as_program and subreaper()  # Linux, as a program only (see reap)
        if as_program and JOBS:
            JOBS.home()  # Windows: a run ends with whittle even if both are killed before it has a job of its own
        self.own = children() if self.reaping else set()  # whittle's own helpers (--match's), never reaped
        self.inputs = None  # InputScope: files belonging to the input whose stack frame line numbers stay masked
        self.limit = None  # the run count a search may reach besides --max-runs (see limit_search)
        self.slipped = 0  # candidates of this search that failed another way than the target (see count_slip)
        self.slip_seen = set()  # the keys of those already counted: a remembered candidate asked about again is one
        self.slipping = threading.Lock()  # runs are judged on worker threads
        self.timed = None  # (the slowest of trust()'s runs, the timeout it set), when it set one (no --timeout)
        self.yardstick = None  # (attempt, original): how the search runs the original (see again)
        self.measuring = threading.Lock()  # one yardstick at a time; the others wait for its result
        self.measured = None  # (when, how many times as slow as in trust()) the last yardstick
        self.promised = 0  # runs again() allowed under --max-runs that have not ended yet
        self.local = threading.local()  # `timeout`: a yardstick run's own

    @property
    def run_count(self):
        """How many runs have started: what --max-runs caps."""
        return len(self.processes)

    def set_input(self, scope, source=None):
        """What the fingerprints know of the input: `scope` (InputScope), the files whose stack frame line numbers
        stay masked; `source` (Source), its text, for the strict fingerprint (None: none is made, as in check)."""
        self.inputs, self.source = scope, source

    def limit_search(self, more):
        """Let a search make at most `more` runs from here (None: no such limit; --max-runs still holds). A search
        with every line in its check takes this on top of --max-runs (see search_cap)."""
        self.limit = None if more is None else self.run_count + more

    def start_search(self):
        """A search begins: it counts the candidates that failed another way from none."""
        self.slipped = 0
        self.slip_seen = set()

    def count_slip(self, outcome, alike, key=None):
        """The search's verdict on a candidate (`alike`: it ended as the target did): a candidate that failed, but not as
        the target did, is counted: it was a different failure, and the search did not take it. One that passed (or,
        with --match, did not match) is not. `key`: the candidate, when its outcome is remembered and the search may
        ask about it again: counted once. Returns `alike`."""
        if not alike and outcome not in ('pass', 'no match'):
            with self.slipping:
                if key is None or key not in self.slip_seen:
                    self.slipped += 1
                    if key is not None:
                        self.slip_seen.add(key)
        return alike

    def slip_line(self):
        """What the answer's report says of the candidates that failed another way: a line, or '' when none did."""
        if not self.slipped:
            return ''
        many = self.slipped != 1
        return f'{self.slipped:,} candidate{"s" * many} failed another way and {"were" if many else "was"} not taken'

    def run(self, arg=None, cwd=None, env=None, alias=None):
        """Run the command once: a Ran. `alias`: (the candidate file's name, the original's): the
        first is read as the second in the output (a candidate beside the original, named apart)."""
        feed = arg and os.path.isfile(arg) and not any('{}' in word for word in self.cmd)
        mark = str(uuid.uuid4())  # a uuid: masked in any message that prints the environment
        # a stale .pyc must never hide a candidate's edit; an empty environment (diff --env) stays empty
        env = dict(os.environ if env is None else env, PYTHONDONTWRITEBYTECODE='1', **{RUN_MARK: mark})
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, \
                open(arg if feed else os.devnull, 'rb') as stdin:
            if self.closing:
                raise Stop
            start = time.monotonic()
            with self.spawning:
                proc = subprocess.Popen([word.replace('{}', arg or '{}') for word in self.cmd], stdin=stdin,
                                        stdout=out, stderr=err, cwd=cwd, env=env,
                                        **({'creationflags': JOBS.flags} if JOBS else NEW_GROUP))
                job = JOBS and JOBS.adopt(proc)
                if job:
                    proc.job = job
                proc.started, proc.mark = start, mark  # for the notice in map(); for reap()
                self.alive.add(proc)
                self.processes.append(proc)
            if self.closing:  # close() began while it started: it may have missed this run, so it ends here
                kill_tree(proc)
            self.progress.show()
            limit = getattr(self.local, 'timeout', None) or self.timeout
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(limit)
            code = proc.poll()  # None: still running when the timeout came
            if code is None or os.name != 'nt' or 'job' in proc.__dict__:  # on Windows without a job only a hung
                kill_tree(proc)                                                # run: taskkill per run would be slow
            self.alive.discard(proc)
            self.reap()
            text = head_and_tail(out) + '\n' + head_and_tail(err)
            if alias:
                text = text.replace(*alias)
            ran = Ran(self.fingerprint(code, text, arg), time.monotonic() - start)
            if code is None and not self.closing:  # killed at the timeout
                ran = Late(*ran)
                ran.runner, ran.limit = self, limit
            return ran

    def reap(self, every=False):
        """Linux: end what ended runs left behind. Whittle is their subreaper (see subreaper), so a process a run left
        outside its process group comes back to whittle as a child: killed when it carries the RUN_MARK of a run that
        has ended, or none while no run is going (a run that emptied its environment), or at the end (`every`); one
        that has exited is reaped. In rounds, as what they started comes back in turn. Only in whittle run as a program:
        a process that imports whittle has children of its own."""
        if not self.reaping:
            return
        with self.spawning:
            for _ in range(100):
                # --match's helper: multiprocessing.Pool lists its worker processes only in its private `_pool`
                own = self.own | {worker.pid for worker in getattr(self.matcher, '_pool', None) or ()}
                stray = children() - own - {proc.pid for proc in self.alive}
                marks = {proc.mark.encode() for proc in self.alive}
                killed = False
                for pid in stray:
                    mark = mark_of(pid)
                    left_behind = mark is not None and (every or (mark not in marks if mark else not marks))
                    if left_behind:
                        with contextlib.suppress(OSError):
                            os.killpg(pid, signal.SIGKILL)  # its own group, if it made one (setsid)
                        with contextlib.suppress(OSError):
                            os.kill(pid, signal.SIGKILL)
                        killed = True
                    if mark is None or left_behind:
                        with contextlib.suppress(OSError):
                            os.waitpid(pid, os.WNOHANG)
                if not killed:
                    return
                time.sleep(0.005)  # then reap them, and take what they started, which comes back to whittle now

    def fingerprint(self, code, text, arg=None):
        """pass, timeout, or exit/signal + the failure's signature; --match and --any-failure replace the last part.
        Once shrink or diff has set `source` (the input), a failure carries its strict fingerprint too, and the words
        of the line of `arg` (the file run) its message points at (pointed_at)."""
        if self.args.match:
            if not self.matches(text):
                return Outcome('no match')
            return self.with_text(Outcome('output matches'), text)  # kept: Lines, as for a failure whittle read
        if code is None:  # any hang reads as this one: a weak basis, said on `target:` and `verified:`
            outcome = Outcome('timeout')
            outcome.basis = 'timeout only'
            return outcome
        if code == 0:
            return self.with_text(Outcome('pass'), text)
        if self.args.any_failure:
            return Outcome('failure')
        how = f"{'exit' if code > 0 else 'signal'} {abs(code)}: "  # a negative code: the signal that ended it (POSIX)
        own = work_folder_error(text, self.inputs)
        parsed = failure(text, self.inputs)
        if own:
            outcome = Outcome(f'whittle work folder error ({own}): ' + render(parsed))
            outcome.own_folder = own
            outcome.printed = how + as_printed(parsed)
            return outcome
        outcome = Outcome(how + render(parsed))
        tests = failing_tests(parsed, self.source)
        outcome.tests = tests and (how, tests)
        kind = 'exit code' if code > 0 else 'signal'
        outcome.basis = {'code': f'{kind} only', 'summary': f'{kind} and summary line only',
                         'last': f'{kind} and last line only'}.get(parsed.form)
        if self.source is not None:
            full = render_in_full(parsed, self.source)
            outcome.full, outcome.printed = Whole(how + full, full.echoes), how + as_printed(parsed)
            if parsed.form != 'tests':  # a test runner's `said` holds (test, failure) pairs, not lines
                outcome.pointed = pointed_at(parsed.said, arg, self.inputs)
                outcome.said_line = line_said(parsed.said)
        if self.keep_text and self.source is None and not outcome.basis:
            extra = extra_error_lines(text, parsed)
            if extra:
                outcome.text = extra
        return self.with_text(outcome, text)

    def with_text(self, outcome, text):
        """Once shrink or diff has set `source`, an outcome keeps its output, for the check of every
        line (Lines); in check (`keep_text`), to tell runs apart that were compared on a weak basis: only those keep
        it, so `check --runs 5000` of a chatty command holds no output it never reads."""
        if self.source is not None or (self.keep_text and outcome.basis):
            outcome.text = text
        return outcome

    def matches(self, text):
        """--match searches in a helper process: a pattern that backtracks without end (`(a+)+b` on a long run of a's)
        holds Python's lock, so in this process nothing could stop it, Ctrl-C included. Windows CRLF becomes LF first so
        `$` matches line ends as on Linux (`--match '^ERROR_42$'` missed `ERROR_42\\r\\n`). After MATCH_LIMIT seconds
        whittle says so and ends; it looks every 0.2 s whether Ctrl-C or the end of the search came first."""
        job = self.matcher.apply_async(pattern_found, (self.args.match, text.replace('\r\n', '\n')))
        start = time.monotonic()
        while True:
            try:
                return job.get(0.2)
            except multiprocessing.TimeoutError:
                if self.closing:
                    raise Stop from None
                if time.monotonic() - start > MATCH_LIMIT:
                    raise Usage(f'whittle: --match {self.args.match.pattern!r} searched one output for over '
                                     f'{MATCH_LIMIT} s: a pattern with a repeat inside a repeat, like (a+)+, can take '
                                     'forever on a long line; write it without one') from None

    def repeat(self, attempt, candidate):
        """Run one candidate --runs times in parallel: a list of Ran. Every caller checks (the original, an answer, a
        revert), none searches: so a run that went past the timeout whittle set itself (no --timeout: see trust) runs
        once more with PATIENCE times as long before it counts as the failure 'timeout'. The search keeps the short
        one, so a candidate that hangs stays cheap."""
        results = self.map(lambda _: attempt(candidate), range(self.args.runs))
        late = [i for i, ran in enumerate(results) if ran.outcome == 'timeout']
        if late and self.args.timeout is None and self.timeout is not None and not self.interrupted \
                and (not self.args.max_runs or self.run_count + len(late) <= self.args.max_runs):
            own, self.timeout = self.timeout, self.timeout * PATIENCE
            try:
                again = self.map(lambda _: attempt(candidate), late)
            finally:
                self.timeout = own
            for i, ran in zip(late, again):
                results[i] = ran
        return results

    def again(self, attempt, candidate, late):
        """A search run of `candidate` killed at the timeout whittle set itself (`late`, a Late): a slower machine
        (a build in the background), or a candidate that hangs? The original, timed again (slowdown), tells. Now
        SLOWER times as slow as in trust() or more: the timeout grows as much (to PATIENCE times trust()'s at most),
        says so once, and `candidate` runs once more through `attempt`, as the search staged it (never in the folder
        the killed run may have changed); that run counts. Else the candidate hangs: `late` stands, at its old cost.
        A run that began before another raised the timeout runs again at once. Every run here counts under
        --max-runs, and none is remembered as a candidate's outcome but the one returned."""
        if self.timed is None or self.yardstick is None or self.stopped or self.closing:
            return late
        with self.measuring:
            if self.timeout <= late.limit:  # no other run raised it since this one began
                slow = self.slowdown()
                trusted = self.timed[1]
                wanted = min(trusted * slow, PATIENCE * trusted) if slow >= SLOWER else 0
                if wanted <= late.limit:
                    return late
                self.timeout = wanted
                status = self.progress.status
                self.progress.show('')
                print(f'the machine is slower than when whittle timed your command: timeout raised to '
                      f'{wanted:.3g} s', flush=True)
                self.progress.show(status)
            if not self.fits(1):
                return late
            self.promised += 1
        try:
            return attempt(candidate)
        finally:
            with self.measuring:
                self.promised -= 1

    def slowdown(self):
        """How many times as long the original takes now as the slowest of trust()'s runs: the last yardstick's
        answer when it is at most REUSE s old, else a new yardstick's, run through the search's own attempt, with
        PATIENCE times trust()'s timeout (inf: past that too). 1 when --max-runs has no room for it and the
        candidate's run after it. Called with `measuring` held."""
        if self.measured is not None and time.monotonic() - self.measured[0] <= REUSE:
            return self.measured[1]
        if not self.fits(2):
            return 1
        attempt, original = self.yardstick
        slowest, trusted = self.timed
        self.local.timeout = PATIENCE * trusted
        try:
            ran = attempt(original)
        finally:
            self.local.timeout = None
        slow = float('inf') if isinstance(ran, Late) else ran.seconds / max(slowest, 0.001)
        self.measured = (time.monotonic(), slow)
        return slow

    def fits(self, runs):
        """May `runs` more runs start under the search's cap (search_cap), counting those again() allowed?"""
        from .search import search_cap  # search.py imports this module
        cap = search_cap(self)
        return cap is None or self.run_count + self.promised + runs <= cap

    def map(self, fn, items):
        """fn over items on the pool, results in order. It waits a second at a time, not in one call: on Windows,
        before Python 3.14, Ctrl-C cannot break a single long wait. While no timeout is set (the first runs, or
        check without --timeout), a run still going after NOTICE seconds gets one line saying so, so a command that
        hangs is never a silent wait."""
        futures = [self.pool.submit(fn, item) for item in items]
        try:
            while concurrent.futures.wait(futures, timeout=1).not_done:
                if self.timeout is None and not self.waiting_said and self.oldest_run() > NOTICE:
                    self.waiting_said = True
                    sys.stderr.write(f'whittle: a run has gone on for {NOTICE} s and there is no --timeout, so '
                                     'whittle waits for it; if the command hangs, stop whittle (Ctrl-C) and give '
                                     '--timeout SECONDS: a run that goes past it then counts as the failure '
                                     '"timeout"\n')
                    sys.stderr.flush()
        except BaseException:  # Ctrl-C: what has not started yet never starts
            for future in futures:
                future.cancel()
            raise
        return [future.result() for future in futures]

    def fewer_jobs(self, jobs):
        """Run at most `jobs` at a time from here on; True if that is fewer than before. Only before the first run."""
        if jobs >= self.args.jobs:
            return False
        self.pool.shutdown()
        self.pool = concurrent.futures.ThreadPoolExecutor(jobs)
        self.args.jobs = jobs
        return True

    def oldest_run(self):
        """How many seconds the longest-running run still going has run (0 when none is): many short runs one
        after another add up to no hang."""
        return max((time.monotonic() - proc.started for proc in self.processes if proc.poll() is None), default=0)

    def stop_search(self, interrupted):
        """Ctrl-C (`interrupted`) or --max-runs ended the search: nothing more is searched, and what still runs is
        killed."""
        self.stopped = True
        if interrupted:
            self.interrupted = True
        self.stop_all()

    def stop_all(self):
        """Ctrl-C or --max-runs: kill every run still alive, so no orphan keeps the machine busy."""
        for proc in [p for p in self.processes if p.poll() is None]:
            kill_tree(proc)

    def close(self):
        """Cancel what is queued, kill what still runs, wait for its threads, delete the work folders.

        Waiting first matters on Windows, which will not delete a file a thread still has open; and a run may have
        left read-only files (git's objects are), which rmtree will not delete there as they are."""
        self.closing = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.stop_all()
        self.pool.shutdown()  # quick: every run it waits for is dead, every search looks at `closing` every 0.2 s
        if self.matcher:
            self.matcher.terminate()  # and with it a search that would never end
            self.matcher.join()
        self.reap(every=True)
        self.workspace.remove()


HINT_AFTER = 60  # seconds into the search after which the progress line says, once, what Ctrl-C does
HINT = '  a long search: Ctrl-C stops it and keeps the smallest failing case found so far (not checked)'


class ProgressLine:
    """One line on the terminal that says what the search is doing and how many runs it has made, so a long search
    is visibly alive. A search still going after HINT_AFTER seconds says once, on a line of its own, that Ctrl-C
    keeps what it has: with a slow test runner (Jest: about a second a run) a search can take minutes, and the
    smallest case so far is already saved. Only on a terminal (`live`): a log, a pipe or a test sees nothing."""

    def __init__(self, processes):
        self.processes = processes  # the runner's runs, as processes: their number is the count shown
        self.live = bool(sys.stderr) and sys.stderr.isatty()
        self.status = ''  # what the search is doing
        self.drawn_at = 0.0  # when the line was last drawn
        self.width = 0  # its length then, so a shorter line can cover it
        self.began = None  # when the first status was drawn (the search's start), for the Ctrl-C line
        self.hinted = False  # whether the Ctrl-C line was shown
        self.lock = threading.Lock()

    def show(self, status=None):
        """Draw the line again, at most once a second; a new status draws at once, and '' clears the line."""
        if not self.live:
            return
        with self.lock:
            if status is not None:
                self.status = status
            elif time.monotonic() - self.drawn_at < 1:
                return
            now = self.drawn_at = time.monotonic()
            if self.status and self.began is None:
                self.began = now
            if self.status and not self.hinted and now - self.began >= HINT_AFTER:
                self.hinted = True  # once: the line stays above the progress line
                sys.stderr.write('\r' + ' ' * self.width + '\r' + HINT + '\n')
                self.width = 0
            count = len(self.processes)
            line = f'  {self.status}, {count:,} run{"" if count == 1 else "s"} so far' if self.status else ''
            if line or self.width:
                sys.stderr.write('\r' + line.ljust(self.width) + ('' if line else '\r'))
                sys.stderr.flush()
            self.width = len(line)


def helper_start():
    """In the helper process, once: Ctrl-C is whittle's to handle, and faulthandler gets a file to write to."""
    global QUIET
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    QUIET = open(os.devnull, 'w')


def pattern_found(pattern, text):
    """In the helper process: whether a run's output holds --match's pattern. A search still going MATCH_LIMIT + 5 s
    later ends the helper itself (faulthandler's own thread needs no Python lock), so a runaway search cannot outlive
    a whittle that was killed before it could end it: one went on for 12 minutes, holding a test's pipes open."""
    faulthandler.dump_traceback_later(MATCH_LIMIT + 5, exit=True, file=QUIET)
    try:
        return pattern.search(text) is not None
    finally:
        faulthandler.cancel_dump_traceback_later()
