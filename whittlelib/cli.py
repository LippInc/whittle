"""The command line: whittle's own options (the user's command after -- is never parsed), the mode, signals, and
the exit code."""
import argparse
import contextlib
import errno
import os
import re
import signal
import sys
import tempfile
import threading
import traceback

from .places import on_console_close, recover
from .refusals import CODES, FILE_PROBLEM, REFUSED, FileProblem
from .runner import Runner
from .search import FEWEST
from .shrink import shrink
from .diff import diff
from .check import check


HELP = """whittle: find the smallest thing that still breaks it.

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

An answer is saved as FILE.whittled.EXT when its check confirmed it and as FILE.unverified.EXT when it did not, or
when whittle was stopped; the printed `saved to` line names the file.

Exit codes: 0 a verified answer (check: every run ended the same way); 1 an answer that is not verified (check: more
than one way); 2 a usage error; 3 refused because of what the command does; 4 a file or folder problem; 70 a bug in
whittle; 130 Ctrl-C. The README's table "Exit codes" says each in a line.

The code is in whittlelib/, one module per job; whittlelib/__init__.py lists them from the bottom up, each with what
it does.
"""  # what --help prints above the options
MAX_RUNS = 100_000  # --runs: a check of a rare flake needs many, but not without end
MAX_JOBS = 256  # -j: each run at once is a process and a candidate held in memory; 1e5 would swamp the machine
MAX_TIMEOUT = 11 * 24 * 3600  # seconds: 11 days; past about 1e22, Windows saw a passing 0.06 s run as a timeout


def parse(argv):
    """Split at `--` (the user's command is never parsed by us), then parse whittle's own options."""
    parser = argparse.ArgumentParser('whittle', description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=['shrink', 'diff', 'check'])
    parser.add_argument('inputs', nargs='*',
                        help='shrink: FILE; diff: GOOD BAD (files, folders, git revisions, env dumps)')
    parser.add_argument('--runs', type=int, default=3,
                        help='runs for each check of an answer, and for check (default 3)')
    parser.add_argument('--timeout', type=float,
                        help='seconds per run (default: 3x the slowest first run + 1; check: none)')
    parser.add_argument('-j', '--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2), help='parallel runs')
    parser.add_argument('--match', help='a run counts as the failure iff its output matches this regex')
    parser.add_argument('--any-failure', action='store_true', help='every non-zero exit counts as the same failure')
    parser.add_argument('--max-runs', type=int, default=0,
                        help='at most N runs in all, the first runs and the check of the answer included '
                        f'(shrink: {FEWEST["shrink"]}x --runs or more, diff: {FEWEST["diff"]}x); the search stops '
                        'where the check still fits and reports the best so far (0: no limit)')
    parser.add_argument('--env', action='store_true', help='diff: GOOD and BAD are environment dumps (env > good.env)')
    parser.add_argument('--in-place', action='store_true',
                        help='shrink, or diff of two files: when the input fails otherwise copied '
                        'alone and beside itself, write each candidate at FILE (BAD), the original '
                        'kept as FILE.whittle-backup and put back at the end; without it whittle '
                        'stops there')
    split = argv.index('--') if '--' in argv else len(argv)
    args = parser.parse_intermixed_args(argv[:split])
    wanted = {'check': '', 'shrink': 'FILE', 'diff': 'GOOD BAD'}[args.mode]
    if len(args.inputs) != len(wanted.split()):
        parser.error(f'{args.mode} takes {wanted or "no inputs"} before the --')
    if not argv[split + 1:]:
        parser.error('put the command to run after `--`, e.g. whittle shrink crash.json -- python3 parse.py {}')
    if not 1 <= args.runs <= MAX_RUNS:  # 1e24 runs would never end, and their futures alone would fill memory
        parser.error(f'--runs must be at least 1 and at most {MAX_RUNS:,}, not {args.runs}')
    if args.env and args.mode != 'diff':
        parser.error('--env works with diff only: GOOD and BAD are then environment dumps')
    if args.in_place and (args.mode == 'check' or args.env):
        parser.error('--in-place is for shrink and for diff of two files')
    if args.max_runs > 0 and args.mode == 'check':
        parser.error('--max-runs is for shrink and diff; check runs the command --runs times')
    if not 1 <= args.jobs <= MAX_JOBS:
        parser.error(f'-j must be at least 1 and at most {MAX_JOBS}, not {args.jobs}')
    if args.max_runs < 0:
        parser.error(f'--max-runs must be 0 (no limit) or more, not {args.max_runs}')
    least = FEWEST.get(args.mode, 0) * args.runs  # the first runs and the answer's check
    if 0 < args.max_runs < least:
        parser.error(f'--max-runs counts every run: {args.mode} needs {least} for its first runs and the check of its '
                     f'answer (--runs {args.runs}), so give at least {least}, or fewer --runs')
    if args.timeout is not None and not 0 < args.timeout <= MAX_TIMEOUT:  # also nan and inf
        parser.error(f'--timeout must be a number of seconds above 0 and at most {MAX_TIMEOUT:,}, not {args.timeout}')
    if args.match is not None:  # compiled here, so a bad pattern is one sentence before any run, not a traceback
        if args.any_failure:
            parser.error('use --match or --any-failure, not both')
        if not args.match:
            parser.error('--match needs a pattern: an empty one matches every output, passing runs too')
        try:
            args.match = re.compile(args.match, re.M)  # ^ and $ match each line (stdout and stderr are joined with \n)
        except (re.error, OverflowError, RecursionError) as error:  # a{5000000000}, ((((... 2,000 deep
            parser.error(f'--match {args.match!r} is not a valid regular expression: {error}')
    return args, argv[split + 1:]


INTERNAL_ERROR = 70  # sysexits.h EX_SOFTWARE: whittle itself failed, not the user's command or input


class InternalError(SystemExit):
    """whittle's own bug, as one sentence for the user; main() ends with INTERNAL_ERROR (see exit_code)."""


def exit_code(stop):
    """The code main() ends with for a SystemExit that carries a sentence: INTERNAL_ERROR for a bug in whittle, the code
    of its class for a refusal (refusals.py), and REFUSED for a sentence of no class: never 1, which says that there is
    an answer and it is not verified."""
    if isinstance(stop, InternalError):
        return INTERNAL_ERROR
    return next((code for kind, code in CODES if isinstance(stop, kind)), REFUSED)


def internal_error(error, argv):
    """The one-sentence stop for a bug in whittle. The traceback, whittle's arguments and the Python version go to
    a file of their own, so a bug report has them and the terminal has no traceback."""
    first = (str(error).splitlines() or [''])[0][:200]
    try:
        handle, path = tempfile.mkstemp(prefix='whittle-error-', suffix='.txt')
        with os.fdopen(handle, 'w', encoding='utf-8', errors='backslashreplace') as report:
            report.write(f'{traceback.format_exc()}\nwhittle arguments: {argv!r}\nPython: {sys.version}\n')
        saved = f'details in {path}'
    except OSError:
        saved = 'the details could not be saved'
    return InternalError(f'whittle: internal error ({type(error).__name__}: {first}); '
                         f'this is a bug in whittle, not in your command; {saved}')


def main(argv=None, as_program=False):
    """Run whittle with these arguments; the exit code. `as_program`: whittle.py was run, not imported (see
    Runner.reap)."""
    given = sys.argv[1:] if argv is None else argv
    try:  # before any run: the same one sentence as below, for a bug in the setup too (a usage error is SystemExit)
        args, cmd = parse(given)
        for line in recover():  # first, what a whittle killed earlier left (an input as a candidate)
            print(line, file=sys.stderr)
        runner = Runner(cmd, args, as_program)
        handled = on_signals(runner)
        on_console_close(lambda: closed(runner))
    except OSError as error:  # a folder whittle cannot read or write: the user's to fix, not a bug
        print(f'whittle: {error.strerror or error}: {error.filename or ""}'.rstrip(': '), file=sys.stderr)
        return FILE_PROBLEM
    except Exception as error:
        print(internal_error(error, given).code, file=sys.stderr)
        return INTERNAL_ERROR
    modes = {'shrink': shrink, 'diff': diff, 'check': check}
    try:
        try:
            code = modes[args.mode](args, runner)
        except OSError as error:  # a missing or unwritable file, or a command that cannot start
            long = os.name == 'nt' and len(str(error.filename or '')) >= 260  # Windows then says it cannot find a path
            raise FileProblem(f'whittle: {error.strerror or error}: {error.filename or cmd[0]}' + (
                f'\nthat path is {len(str(error.filename)):,} characters, past the 260 Windows allows unless long '
                'paths are turned on (LongPathsEnabled); work from a shorter folder, or turn them on' if long else ''))
        except KeyboardInterrupt:
            code = 130
        except Exception as error:  # a bug in whittle: one sentence, the traceback in a file
            raise internal_error(error, given)
    except SystemExit as stop:  # its sentence before what the end says of the user's folders
        if isinstance(stop.code, str):  # a sentence, not a code (argparse's errors and --help carry their own)
            sys.stdout.flush()
            print(stop.code, file=sys.stderr)
            stop.code = exit_code(stop)
        raise
    finally:
        for number in handled:  # a second signal must not stop the cleanup halfway (SIGINT too: see on_signals)
            signal.signal(number, signal.SIG_IGN)
        broke = None
        try:
            runner.close()
        except Exception as error:  # a bug in whittle, as in the body: one sentence (made here, for the traceback)
            broke = internal_error(error, given)
        finally:
            for number, before in handled.items():
                signal.signal(number, before)
            sys.stdout.flush()  # the answer first, then what the end says of the user's folders
            for line in runner.workspace.not_put_back:  # what could not be put back in the user's folders
                print(line, file=sys.stderr)
        if broke is not None:  # replaces what the body ended with: the answer it printed stays printed
            print(broke.code, file=sys.stderr)
            raise SystemExit(INTERNAL_ERROR)
    return 128 + runner.signalled if runner.signalled else code


class Output:
    """whittle.py's sys.stdout. A reader may leave before whittle ends (`| head -n 2`, `| true`, quitting `less`):
    then what is left to print goes nowhere, and the search, the putting back and the exit code go on as if it had
    been read. Without this the next write or flush raised (BrokenPipeError; on Windows OSError EINVAL), which ended
    whittle with a traceback and exit 120, or mid-search, where an OSError reads as a file problem."""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        try:
            return self.stream.write(text)
        except OSError as error:
            self.gone(error)
            return len(text)

    def flush(self):
        try:
            self.stream.flush()
        except OSError as error:
            self.gone(error)

    def gone(self, error):
        """Point the stream's descriptor at the null device when its reader has gone; anything else is raised."""
        if not (isinstance(error, BrokenPipeError) or os.name == 'nt' and error.errno == errno.EINVAL):
            raise error
        nowhere = os.open(os.devnull, os.O_WRONLY)
        os.dup2(nowhere, self.stream.fileno())
        os.close(nowhere)
        self.stream.flush()  # what was still buffered goes to the null device, so the exit's flush finds nothing

    def __getattr__(self, name):
        return getattr(self.stream, name)


def closed(runner):
    """The console window closed (Windows; see places.on_console_close): no new run or candidate,
    every run killed, then what whittle put in the user's folders is put back (an input written
    over first), all before Windows ends whittle."""
    runner.closing = True
    runner.why = 'the console window closing'
    runner.stop_all()
    runner.workspace.put_back_now()
    for line in runner.workspace.not_put_back + ['whittle: the console window closed: what whittle '
                                         'wrote in your folders is put back']:
        with contextlib.suppress(Exception):
            print(line, file=sys.stderr, flush=True)


def on_signals(runner):
    """SIGTERM, SIGHUP (a terminal closed) and Windows' SIGBREAK stop whittle as Ctrl-C does: the search stops, every
    run is killed, the work folders go, and whittle exits 128 + the signal's number (with Ctrl-C alone handled,
    SIGTERM left the work folder in /tmp, and runs that hung went on with no one to end them). Returns
    {signal: its handler before}, to be put back; nothing outside the main thread, where Python allows no handler."""
    def stop(number, _):
        if not runner.signalled:
            runner.signalled, runner.why = number, signal.Signals(number).name
            raise KeyboardInterrupt
    handled = {}
    if threading.current_thread() is threading.main_thread():
        for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK', 'SIGINT'):
            number = getattr(signal, name, None)
            if number is not None and (name != 'SIGINT' or signal.getsignal(number) is not None):
                # SIGINT keeps the handler it has (Python's, which raises KeyboardInterrupt); it is listed so that
                # main()'s finally can ignore a second Ctrl-C during cleanup, not because this line changes it
                handled[number] = signal.signal(number, stop if name != 'SIGINT' else signal.getsignal(number))
    return handled
