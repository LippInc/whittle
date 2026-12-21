"""Where the input lives. The folders a run of the user's command may write into (the start folder,
the input's folder) are watched: nothing there is reset between runs, removed or written back by
whittle, and what is not as it was is named at the end (see Watch). The input file itself may be
written over, one candidate at a time, the original kept beside it as FILE.whittle-backup and put
back at the end, on Ctrl-C, when the console window closes, and at the next start after a hard kill
(a lock held while whittle lives tells a live whittle's backup from a dead one's), unless someone
changed FILE while whittle ran: then whittle stops and leaves both. Or candidates are written beside
it under names of their own, removed the same ways."""
import contextlib
import errno
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time

from .files import delete, write_file
from .fingerprint import same_in_full
from .scope import WORK_FOLDER
from .text import plural


# one file per whittle that writes near the user's files: what to put back if it is killed
SESSIONS = os.path.join(tempfile.gettempdir(), 'whittle.sessions')
BACKUP = '.whittle-backup'  # FILE.whittle-backup: the original while candidates are written over it
WATCHED = 20_000  # files a watch lists at the top of a folder
UNSURE = 2_000_000_000  # ns: a file rewritten this soon after whittle wrote it may keep its stamp
# backups a start could not put back (recover): backup -> why, for a whittle started on that file
HELD = {}
# leading path separator required because names_work_folder() slices found.group(0)[1:] and listing() skips work dirs
WORK = re.compile(rf'[\\/]{WORK_FOLDER}(?![a-z0-9_-])', re.I)
LOCK_AT = 1 << 30  # the byte of a session file that is locked: past its text, which others can read
# the bytecode Python writes for a module STEM: __pycache__/STEM.TAG.pyc, TAG being the cache tag
# (cpython-313, pypy39), then pytest's -pytest-8.3.3 or an .opt-1
BYTECODE = r'\.[A-Za-z]+-?\d+(?:[-.][\w.-]*)?\.pyc'
CLOSE_EVENTS = (2, 5, 6)  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_or_none(path):
    """A file's bytes; None when it is not there (OSError for any other reason)."""
    try:
        with open(path, 'rb') as f:
            return f.read()
    except FileNotFoundError:
        return None


def free_name(path):
    """`path`, or `path-2`, `path-3`, ...: the first that is not there."""
    name, n = path, 1
    while os.path.lexists(name):
        n += 1
        name = f'{path}-{n}'
    return name


def lock(f):
    """Lock an open file for as long as this process holds it open; OSError if another process holds
    the lock. The operating system drops the lock when the process ends, however it ends."""
    if os.name == 'nt':
        import msvcrt
        f.seek(LOCK_AT)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def alive(pid):
    """Is a process with this id running? (A killed whittle's lock is dropped a moment after it
    ends on Windows.) True when that cannot be told."""
    if not isinstance(pid, int) or pid <= 0:
        return True
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.GetLastError() == 5  # access denied: it exists
        try:
            code = ctypes.c_ulong()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def names_work_folder(text, own, paths):
    """The whittle work folder a run's output names, if it names one (a test runner that walked into
    the folder of another whittle running at the same time): whittle's doing, never the input's.
    Not its own work folder `own` (a folder diff runs in it), nor a folder of the user's `paths`."""
    theirs = {os.path.normcase(part) for path in paths
              for part in os.path.abspath(path).replace('\\', '/').split('/')}
    theirs.add(os.path.normcase(os.path.basename(own)))
    for found in WORK.finditer(text or ''):
        if os.path.normcase(found.group(0)[1:]) not in theirs:
            return found.group(0)[1:]
    return None


def bytecode(folder, stem):
    """The bytecode files Python wrote for a module named `stem` in `folder` (a set of paths)."""
    pattern = re.compile(re.escape(stem) + BYTECODE, re.I if os.name == 'nt' else 0)
    cache = os.path.join(folder or '.', '__pycache__')
    try:
        names = os.listdir(cache)
    except OSError:
        return set()
    return {os.path.join(cache, name) for name in names if pattern.fullmatch(name)}


def remove_bytecode(made):
    """Delete the bytecode Python wrote for whittle's candidates: `made` is [folder, stem, [the
    files of that name there before whittle made the candidate]]; those are left. The paths
    removed."""
    gone = []
    for folder, stem, before in made:
        for path in sorted(bytecode(folder, stem) - set(before)):
            with contextlib.suppress(OSError):
                delete(path)
                gone.append(path)
    return gone


def shown(path):
    """A path for a message: relative to the start folder, unless it is on another drive."""
    try:
        return os.path.relpath(path)
    except ValueError:
        return path


def told(target, outcome):
    """How the original, run elsewhere (copied alone, beside itself), failed otherwise: its
    outcome, and when that reads as the target's, the line it printed that the original never did
    (else "fails otherwise" would stand next to the same text)."""
    new = same_in_full(target, outcome) and target.lines is not None \
        and target.lines.new([outcome.text or ''])
    if not new:
        return str(outcome)
    return f'{outcome}, but it ' + ' '.join(new.split()).replace('answer: ', 'this run: ', 1)


class Session:
    """A file in SESSIONS, locked while this whittle lives: what to put back if it is killed."""

    def __init__(self):
        for tries in range(3):  # another whittle may remove the folder as it empties it (close)
            os.makedirs(SESSIONS, exist_ok=True)
            try:
                handle, self.path = tempfile.mkstemp(dir=SESSIONS, suffix='.json')
                break
            except FileNotFoundError:
                if tries == 2:
                    raise
        self.file = os.fdopen(handle, 'r+b')
        try:
            lock(self.file)
        except OSError:
            self.close()
            raise

    def note(self, info):
        """Rewrite it in place (the file stays open: no open per candidate)."""
        self.file.seek(0)
        self.file.write(json.dumps(dict(info, pid=os.getpid())).encode())
        self.file.truncate()
        self.file.flush()

    def close(self):
        self.file.close()
        with contextlib.suppress(OSError):
            os.remove(self.path)
            os.rmdir(SESSIONS)  # when it was the last: nothing of whittle's stays in temp


TEST_ENDS = ('_test', '.test', '.spec', '_spec', 'Test')  # what test runners look for in a name
# folders a tool keeps for itself; what a run finds there was written for the same files, so it
# cannot make one run end otherwise than another (Python checks bytecode against its source's
# time and size). Not pytest's cache when the command asks pytest to read it (`--lf`, `--ff`, ...)
TOOL_CACHES = ('__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache')
PYTEST_CACHE_READERS = ('--lf', '--last-failed', '--ff', '--failed-first', '--nf', '--new-first',
                        '--sw', '--stepwise', '--sw-skip', '--stepwise-skip')


def tool_caches(cmd):
    """The cache folders whose changes do not make the command a writer of its folder."""
    if any(word in PYTEST_CACHE_READERS for word in cmd):
        return tuple(name for name in TOOL_CACHES if name != '.pytest_cache')
    return TOOL_CACHES


def test_end(stem):
    """The test-name ending of `stem` (`_test`, `.test`, `.spec`, ...), or ''."""
    return next((end for end in TEST_ENDS if stem.endswith(end) and len(stem) > len(end)), '')


def same_length(stem, tag):
    """`stem` with the last letters before a `_test`, `.test` or `.spec` ending made `tag`, a
    `test_` start kept: as long as `stem` (`test_invoice`, 'w1': `test_invoiw1`); None if too
    short."""
    head = 'test_' if stem.startswith('test_') else ''
    tail = next((end for end in TEST_ENDS
                 if stem.endswith(end) and len(stem) > len(head) + len(end)), '')
    core = stem[len(head):len(stem) - len(tail)]
    if len(core) <= len(tag):
        return None
    return head + core[:len(core) - len(tag)] + tag + tail


class Siblings:
    """Candidates written beside the original under names of their own, one per worker thread
    (see name(): `test_invoiw1.py` for `test_invoice.py`), so they
    run side by side with the original's neighbours, the folders above it and the start folder. In
    each run's output the name reads as the original's (Runner.run's alias). Each is listed in a
    session file before it is made, so the next start removes what a killed whittle left; all go at
    the end."""

    def __init__(self, path):
        self.folder = os.path.dirname(path)  # as the user wrote it: a relative path stays relative
        self.stem, self.ext = os.path.splitext(os.path.basename(path))
        self.made = {}  # worker thread -> its sibling's path
        self.making = threading.Lock()
        self.session = None
        self.bytecode = []  # [folder, stem, its bytecode there before]: see remove_bytecode
        self.closed = False  # set by remove(): no sibling is written again
        self.written = {}  # each sibling's path -> digests of the last two candidates written in it

    def own(self, path):
        mine = {os.path.normcase(os.path.abspath(p)) for p in list(self.made.values())}
        return os.path.normcase(path) in mine

    def name(self, n):
        """Worker n's stem: as long as the original's (a test runner cuts its report lines to the
        terminal's width, so a longer name cut a message elsewhere), its last letters before a
        `_test`, `.test` or `.spec` ending made `w{n}`; a `test_` start stays. A stem too short for
        that gets `_whittle{n}` (before a test-name ending: `calc_whittle1.test`)."""
        stem = self.stem
        same = same_length(stem, f'w{n}')
        if same:
            return same
        end = test_end(stem)
        return f'{stem[:len(stem) - len(end)]}_whittle{n}{end}'

    def mine(self):
        """This thread's sibling: (its path, its stem), made the first time."""
        with self.making:
            ident = threading.get_ident()
            if ident not in self.made:
                n = len(self.made) + 1
                while True:
                    path = os.path.join(self.folder, self.name(n) + self.ext)
                    if not os.path.lexists(path) and path not in self.made.values():
                        break
                    n += 1
                if self.session is None:
                    self.session = Session()
                self.made[ident] = path
                folder = os.path.abspath(self.folder or '.')
                stem = self.name(n)
                self.bytecode.append([folder, stem, sorted(bytecode(folder, stem))])
                self.note()
            path = self.made[ident]
        return path, os.path.splitext(os.path.basename(path))[0]

    def run(self, runner, data):
        path, stem = self.mine()
        with self.making:  # never after remove(): a sibling written then would stay
            if self.closed:
                raise OSError(errno.ECANCELED, 'whittle is ending', path)
            # first the note, then the write: a kill between them leaves the sibling holding the
            # candidate before this one, and one inside write_file leaves it empty (opening it
            # empties it): both are whittle's, so the note keeps the last two
            key = os.path.abspath(path)
            self.written[key] = self.written.get(key, [])[-1:] + [digest(data)]
            self.note()
            write_file(path, data)
        return runner.run(path, alias=(stem, self.stem))

    def note(self):
        """What the next start removes if whittle is killed: each sibling, if it still holds one of
        the last two candidates whittle wrote in it, or nothing (else it is someone's since, and is
        kept)."""
        self.session.note({'siblings': [os.path.abspath(p) for p in self.made.values()],
                           'written': self.written, 'bytecode': self.bytecode})

    def remove(self):
        """Delete every sibling, and the bytecode Python wrote for their names: [], or what to
        tell the user about one that stayed. No sibling is written after this."""
        with self.making:
            self.closed = True
            stayed = []
            for path in self.made.values():
                try:
                    delete(path)
                except OSError:
                    stayed.append(path)
            remove_bytecode(self.bytecode)
            if self.session is not None:
                self.session.close()
                self.session = None
            self.made, self.bytecode = {}, []
        if stayed:
            return [f'whittle: could not remove {", ".join(stayed)}, a copy of the input it made; '
                    'remove it by hand']
        return []


class Original:
    """The input file, when whittle must write at FILE: the original is kept as FILE.whittle-backup
    and put back at the end. A session file, locked while whittle lives, says where the backup is
    and what whittle and the command's runs left at FILE last, so the next whittle puts a killed
    one's input back and tells that from what someone wrote there since.

    Two reasons to write at FILE. Candidates that run only in the input's place (`take`, with
    --in-place): the original is renamed to the backup (its bytes, times and permissions stay as
    they are) and each candidate is written at FILE. And a command that changes its own input when
    it runs (a formatter, a script that deletes what it read): seen after the original's first run
    (`first_ran`), the original's bytes go to the backup, and each later run of the original where
    it is gets them at FILE again (`before_run`, `after_run`), so every run sees the same input.

    A FILE that is a link stands for the file it points to: that file is what a run reads and rewrites, and what
    gets the original back, beside it its backup (renaming the link, whittle put a plain file in its place, and the
    file it pointed to kept the command's output)."""

    def __init__(self, path):
        self.path = os.path.realpath(path) if os.path.islink(path) else os.path.abspath(path)
        self.backup = self.path + BACKUP
        self.session = None  # the open, locked Session while the original is in its backup
        self.written = []  # digests of the last two candidates written, newest last
        self.mode = None
        self.lock = threading.Lock()  # a candidate's write, or the put-back: never both at once
        self.closed = False  # set by put_back(): no candidate is written again
        self.last = None  # what whittle wrote at FILE last: (its stamp, its digest, when)
        self.changed = False  # set once FILE held what whittle did not write there
        self.candidates = False  # candidates are written at FILE (take)
        self.original = None  # the input's bytes, while the command changes FILE when it runs
        self.first = None  # (path, bytes): the first run's leftover, aside until a run tells whose
        self.left = None  # what the command's runs leave at FILE (bytes, None: they delete it)
        self.kept = []  # what runs left at FILE that whittle could not tell from an edit, kept
        self.saved = []  # free names whittle wrote the original's bytes to, not putting them back
        self.whole = None  # the input's bytes as whittle read them: at the end, did FILE change?
        self.times = None  # its (atime, mtime) in ns then: the original goes back with them
        self.wrote = None  # what whittle wrote at FILE last (a candidate, the answer, the original)
        self.told = set()  # the kept files named already
        self.parked = False  # FILE holds a change that is not the command's: the backup goes beside
        self.whole_digest = None  # digest of the backup written from the original's bytes
        self.first_aside = None  # where what FILE held after the first run went, if it changed
        self.copy = None  # the input's bytes in temp, while the original's first run goes
        self.start_mode = None  # the input's mode at the start: an input brought back gets it
        self.handled = False  # whittle wrote at FILE (or said it changed): the watch leaves it out

    @property
    def taken(self):
        """Do candidates run in the input's place?"""
        return self.candidates and self.session is not None

    @property
    def guarded(self):
        """Is FILE whittle's to put back: the original in the backup, for candidates or runs?"""
        return self.session is not None

    def take(self):
        """Move the original to its backup; OSError (nothing changed) when that cannot be done. When
        it is there already (the command changes FILE when it runs) FILE holds the original as
        whittle wrote it, and candidates are written over that."""
        if self.parked:  # FILE holds someone's change: nothing of whittle's goes over it
            raise OSError(errno.EBUSY, 'it holds a change whittle did not make', self.path)
        if self.session is not None:
            self.candidates = True
            return
        if os.path.lexists(self.backup):
            raise OSError(errno.EEXIST, 'a file is in the way', self.backup)
        session = Session()
        try:
            self.session = session
            self.note()  # first: a kill from here on leaves a session the next start finds
            self.mode = os.stat(self.path).st_mode
            os.replace(self.path, self.backup)
            self.candidates = self.handled = True
        except OSError:
            self.session = None
            session.close()
            raise

    def note(self):
        info = {'input': self.path, 'backup': self.backup, 'written': self.written[-2:]}
        if self.parked:  # FILE holds someone's change: the backup goes beside it, never over it
            info['parked'] = True
        if self.whole_digest is not None:  # what a whole backup holds (a half-written one does not)
            info['original'] = self.whole_digest
        if self.copy is not None:  # the input's bytes in temp, while its first run goes
            info['copy'], info['times'], info['mode'] = self.copy, self.times, self.start_mode
        if self.original is not None:  # what the runs leave at FILE is the runs', not an edit
            info['written'] = info['written'] + (
                [digest(self.left)] if self.left is not None else [])
            info['kept'] = self.kept + ([self.first[0]] if self.first else [])
        self.session.note(info)

    def first_ran(self, original, mode):
        """After the original's first run where it is: when FILE no longer holds `original` (the
        command deleted or rewrote what it read, or someone saved it as it ran), the original goes
        to the backup, what the run left is set aside as FILE.whittle-left, and FILE gets the
        original again. True when so. OSError when that cannot be done: FILE is as the run left it,
        and the end keeps the original's bytes beside it (unguarded)."""
        held = read_or_none(self.path)
        if held == original:
            self.drop_copy()
            return False
        if os.path.lexists(self.backup):
            self.drop_copy()
            raise OSError(errno.EEXIST, 'a file is in the way', self.backup)
        if self.session is None:
            self.session = Session()
        self.original, self.mode, self.handled = original, mode, True
        self.whole_digest = digest(original)
        partial = None
        try:
            self.note()  # first: a kill from here on leaves a session the next start finds
            # written whole under another name, then renamed: a kill mid-write never leaves a
            # half backup that the next start would put at FILE as the original
            partial = free_name(self.backup + '.partial')
            write_file(partial, original)
            with contextlib.suppress(OSError):
                os.chmod(partial, mode)
            with contextlib.suppress(OSError, TypeError):  # put back at the end with its own times
                os.utime(partial, ns=self.times)
            os.replace(partial, self.backup)
            self.drop_copy(keep_session=True)  # the backup holds the original now
            if held is not None:
                self.first = (free_name(self.path + '.whittle-left'), held)
                self.first_aside = self.first[0]
                self.note()
                os.replace(self.path, self.first[0])
            self.put_original()
        except OSError:  # FILE as the run left it; the end keeps the original beside it
            if self.first is not None and not os.path.lexists(self.path):
                with contextlib.suppress(OSError):
                    os.replace(self.first[0], self.path)
                    self.first = None
            self.drop_copy(keep_session=True)
            self.session.close()
            self.session = self.original = None
            for whole in (self.backup, partial):
                with contextlib.suppress(OSError, TypeError):
                    if read_or_none(whole) == original:
                        delete(whole)
            raise
        return True

    def keep_copy(self, original):
        """Before the original's first run at FILE: its bytes go to a file of whittle's session in
        the temp folder (nothing beside the input), so a hard kill during that run, of a command
        that rewrites or deletes what it reads, loses nothing: the next start puts them back.
        Dropped once the run left FILE as it was, or once the backup holds them. Best effort."""
        try:
            self.session = Session()
        except OSError:
            return
        self.copy = self.session.path[:-len('.json')] + '.original'
        self.whole_digest = digest(original)
        try:
            self.note()  # first: a kill from here on leaves a session the next start finds
            write_file(self.copy, original)
        except OSError:
            self.drop_copy()

    def drop_copy(self, keep_session=False):
        """Delete the first run's copy in temp (and its session, unless guarding goes on)."""
        if self.copy is None:
            return
        with contextlib.suppress(OSError):
            delete(self.copy)
        self.copy = None
        if keep_session:
            self.note()
        elif self.session is not None:
            self.session.close()
            self.session = None

    def put_original(self):
        """Write the original at FILE for the next run, as a candidate is written."""
        self.written = self.written[-1:] + [digest(self.original)]
        self.note()
        self.wrote = self.original
        write_file(self.path, self.original)
        with contextlib.suppress(OSError):
            os.chmod(self.path, self.mode | stat.S_IWUSR)
        info = os.stat(self.path)
        self.last = ((info.st_mtime_ns, info.st_size), self.written[-1], time.time_ns())

    def before_run(self):
        """Before a run of the original where it is, while the command changes FILE: FILE holds the
        original as whittle wrote it, or someone changed it since the last run; then whittle stops
        (SystemExit) and leaves it as it is."""
        with self.lock:
            if self.original is None or self.closed:
                return
            if not self.holds_last():
                self.changed = True
                raise SystemExit(self.left_said())

    def after_run(self, at_file=True):
        """After a run of the original where it is, while the command changes FILE: what it left is
        the run's when it is what the command's runs leave (after the first, the second run tells:
        a run that leaves FILE as whittle wrote it shows the first run's change was not the
        command's, so that goes back at FILE and whittle writes there no more); what else it left
        is kept beside it (FILE.whittle-left) and named at the end. Then FILE gets the original."""
        with self.lock:
            if self.original is None or self.closed:
                return
            untouched = self.holds_last()
            if untouched and not at_file:  # a run elsewhere (a copy) tells nothing of FILE
                return
            held = None if untouched else read_or_none(self.path)
            if self.first is not None:
                aside, first = self.first
                self.first = None
                if untouched:  # someone else's change, made while the first run went: theirs again
                    # at FILE; the original stays in the backup to the end (or the next start),
                    # which puts it beside FILE under a free name: a guess never costs the original
                    os.replace(aside, self.path)
                    self.original, self.parked = None, True
                    self.note()
                    return
                self.left = first
                if held == first:
                    delete(aside)
                else:  # the two runs left FILE unlike each other: whose is which, whittle cannot
                    # tell, so it stops and leaves FILE as it is (the first run's leftover kept)
                    self.kept.append(aside)
                    self.changed = True
                    self.note()
                    raise SystemExit('\n'.join(line for line in (
                        self.left_said(), self.kept_said(),
                        f'whittle: if the command writes something new at {shown(self.path)} on '
                        f'each run, that is its doing: rename {shown(self.backup)} back to '
                        f'{shown(self.path)}') if line))
            elif not untouched and held != self.left:
                if held is not None:
                    aside = free_name(self.path + '.whittle-left')
                    write_file(aside, held)
                    self.kept.append(aside)
            if untouched:
                return
            self.put_original()

    def write(self, data):
        """Write a candidate in the input's place (noted first: a kill mid-write is no edit).
        Never once put_back() has begun (the console window closed: see on_console_close), and
        never over what someone else wrote there: then whittle stops at once (SystemExit)."""
        with self.lock:
            if self.closed or not self.taken:
                raise OSError(errno.ECANCELED, 'whittle is ending', self.path)
            if not self.holds_last():
                self.changed = True
                raise SystemExit(self.left_said())
            self.written = self.written[-1:] + [digest(data)]
            self.note()
            self.wrote = data
            created = not os.path.exists(self.path)
            write_file(self.path, data)
            if created:  # a script run as itself (`{}` as the command) stays executable, writable
                with contextlib.suppress(OSError):
                    os.chmod(self.path, self.mode | stat.S_IWUSR)
            info = os.stat(self.path)
            self.last = ((info.st_mtime_ns, info.st_size), self.written[-1], time.time_ns())

    def probing(self, run):
        """`run`, a run of the answer while whittle checks whether the command reads FILE from disk
        (shrink.reads_original writes the answer at FILE, then the original), made safe when the
        command changes FILE itself when it runs (`first_ran`): what such a run leaves at FILE is
        the command's, but whittle cannot tell it from an edit made while it ran, so it is kept
        beside FILE (FILE.whittle-left, named at the end), and FILE gets what whittle wrote there
        before the run again: the answer, or the original with its own times once put back. So
        neither the next write nor the end takes the run's change for someone's edit, and the
        original ends at FILE byte for byte. Otherwise `run` as it is."""
        def probed():
            try:
                return run()
            finally:
                with self.lock:
                    self.after_probe()
        return probed

    def after_probe(self):
        if self.original is None:
            return
        expected = self.original if self.closed else self.wrote
        held = read_or_none(self.path)
        if held == expected or expected is None or self.changed:
            return
        if held is not None:
            aside = free_name(self.path + '.whittle-left')
            write_file(aside, held)
            self.kept.append(aside)
            if self.session is not None:
                self.note()
        if self.closed:  # put back already: the original again, with its own times
            write_file(self.path, expected)
            with contextlib.suppress(OSError, TypeError):
                os.chmod(self.path, self.mode)
                os.utime(self.path, ns=self.times)
            return
        self.written = self.written[-1:] + [digest(expected)]
        self.note()
        write_file(self.path, expected)
        info = os.stat(self.path)
        self.last = ((info.st_mtime_ns, info.st_size), self.written[-1], time.time_ns())

    def holds_last(self):
        """Does FILE hold what whittle wrote there last (nothing, before its first write)? By its
        stamp; by its bytes too when that is so soon after whittle's write that a rewrite could
        have kept the stamp. False: someone else wrote it (you, an editor, the command itself)."""
        try:
            info = os.stat(self.path)
        except FileNotFoundError:
            return self.last is None
        except OSError:
            return False
        if self.last is None:
            return False
        stamp, written, when = self.last
        if (info.st_mtime_ns, info.st_size) != stamp:
            return False
        if time.time_ns() - when > UNSURE:
            return True
        try:
            with open(self.path, 'rb') as f:
                return digest(f.read()) == written
        except OSError:
            return False

    def left_said(self):
        """What to say when FILE changed while whittle wrote there."""
        what = 'candidates in its place' if self.candidates else 'the runs that change it'
        return (f'whittle: {shown(self.path)} changed while whittle ran {what} (by you, another '
                'program, or the command itself), so whittle stopped and left it as it is; the '
                f'original is in {shown(self.backup)}')

    def kept_said(self):
        """What to say of what the command's runs left at FILE that whittle kept beside it."""
        firsts = [path for path in [self.first_aside] if path and os.path.lexists(path)
                  and path not in self.told]
        kept = [path for path in self.kept
                if os.path.lexists(path) and path not in self.told and path not in firsts]
        self.told.update(firsts + kept)  # each named once (put_back runs again at exit)
        said = [f'whittle: what {shown(self.path)} held after the command first ran (its change, '
                f'or yours) is kept in {shown(path)}' for path in firsts]
        if kept:
            said.append(f'whittle: a run of the command left {shown(self.path)} unlike its other '
                        f'runs; what it held then is kept in {", ".join(shown(p) for p in kept)}')
        return '\n'.join(said)

    def put_back(self):
        """Rename the backup over the input again: '' when done, else what to tell the user. No
        candidate is written after this begins. When FILE holds what whittle did not write there,
        it is left as it is and the original stays in the backup (`changed`)."""
        with self.lock:
            self.closed = True
            if self.copy is not None:  # stopped during the first run, or it could not be guarded: nothing guarded
                said = '\n'.join(line for line in (self.kept_said(), self.unguarded()) if line)
                if self.copy not in self.saved:  # the copy in temp goes once the original bytes are safe
                    self.drop_copy()
                return said
            if self.session is None:
                return '\n'.join(line for line in (self.kept_said(), self.unguarded()) if line)
            said = self.kept_said()
            if self.parked:  # FILE holds a change that was not the command's: the original beside
                parked, aside = park(self.path, self.backup)
                said = '\n'.join(line for line in (said, parked) if line)
                self.saved.append(aside)
                self.session.close()
                self.session = None
                return said
            if not os.path.lexists(self.path) and not self.changed:
                pass  # gone (the command deleted it, or you did): nothing there to keep, put back
            elif self.changed or not self.holds_last():
                said = '\n'.join(line for line in (said, '' if self.changed else self.left_said())
                                 if line)  # the change said once, when it was found
                self.changed = True
                if not os.path.lexists(self.path):  # gone since: the original goes back after all
                    with contextlib.suppress(OSError):
                        os.replace(self.backup, self.path)
                        said = '\n'.join(line for line in (said, (
                            f'whittle: {shown(self.path)} was gone by the end, so the original is '
                            f'back there, not in {shown(self.backup)}')) if line)
                self.session.close()
                self.session = None
                return said
            for _ in range(40):  # Windows: a virus scanner or a dying run may hold it a moment
                try:
                    os.replace(self.backup, self.path)
                    break
                except OSError as error:
                    last = error
                    time.sleep(0.1)
            else:
                return '\n'.join(line for line in (said, (
                    f'whittle: could not put {self.path} back ({last.strerror or last}): the '
                    f'original is in {self.backup}; rename it back by hand')) if line)
            self.session.close()
            self.session = None
            return said

    def unguarded(self):
        """At the end, when the original is not in the backup: FILE should hold the input's bytes as
        whittle read them (`whole`). When something changed it (a later run that writes it by its
        name, you, another program), whittle cannot tell whose change it is: FILE is left as it is,
        the original bytes go to a free name beside it, and the line says where."""
        if self.whole is None or self.changed or self.saved:  # said once (put_back runs again at exit)
            return ''
        try:
            held = read_or_none(self.path)
        except OSError:  # a folder now (the command made one there), or unreadable: the bytes go beside it
            held = False
        if held == self.whole:
            return ''
        if held is None and not os.path.lexists(self.path):  # gone: no edit there to keep
            try:
                with open(self.path, 'xb') as f:
                    f.write(self.whole)
                with contextlib.suppress(OSError, TypeError):  # its own mode, not the umask's
                    os.chmod(self.path, self.start_mode)
                with contextlib.suppress(OSError, TypeError):
                    os.utime(self.path, ns=self.times)
                self.handled = True
                self.saved.append(self.path)
                return (f'whittle: {shown(self.path)} was gone when whittle ended (a run of the '
                        'command deleted it, or you or another program did): its original bytes '
                        'are back there')
            except OSError:
                pass
        self.handled = True
        try:
            aside = free_name(self.path + '.whittle-original')
            write_file(aside, self.whole)
        except OSError as error:
            if self.copy is not None:  # the first run's copy in temp holds them: it stays
                self.saved.append(self.copy)
                return (f'whittle: {shown(self.path)} changed while whittle ran, and whittle could not '
                        f'keep its original bytes beside it ({error.strerror or error}); they are in '
                        f'{self.copy}')
            return (f'whittle: {shown(self.path)} changed while whittle ran, and whittle could not '
                    f'keep its original bytes beside it ({error.strerror or error})')
        self.saved.append(aside)
        return (f'whittle: {shown(self.path)} changed while whittle ran (by a run of the command, '
                'by you or by another program); it is left as it is, and its original bytes are in '
                f'{shown(aside)}')


HANDLERS = []  # the console handlers set: ctypes must keep each alive while it is set


def on_console_close(stop):
    """Windows: when the console window closes (or the user logs off, or the machine shuts down),
    `stop()` runs in the thread Windows starts for it, before the handler returns: Windows ends the
    process once it returns, or after about 5 s. Python's own handler only sets a flag for the main
    thread and returns at once, so nothing whittle meant to do at its end ran: an input written
    over stayed a candidate until the next whittle start. Ctrl-C and Ctrl-Break go on to Python's
    handler. False when no handler could be set (not Windows, or no console)."""
    if os.name != 'nt':
        return False
    import ctypes
    from ctypes import wintypes

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event):
        if event not in CLOSE_EVENTS:
            return False
        with contextlib.suppress(BaseException):  # nothing may escape into Windows' thread
            stop()
        return True
    if not ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True):
        return False
    HANDLERS.append(handler)
    return True


def recover():
    """At the start: what whittles killed before they could clean up (a hard kill) left behind.
    An input left holding a candidate is put back from FILE.whittle-backup (what it held is kept as
    FILE.whittle-killed unless whittle wrote it); copies left beside an input are removed. Each
    session stays locked while it is put back, so a second start cannot do it too. One that cannot
    be put back (its input held open by another program) is said and kept for the next start; the
    others go on. Returns what to tell the user, one line each."""
    said = []
    try:
        # sessions only: a FILE.original beside one is that whittle's copy of its input (keep_copy), not a session
        names = sorted(name for name in os.listdir(SESSIONS) if name.endswith('.json'))
    except OSError:
        return said
    for name in names:
        session = os.path.join(SESSIONS, name)
        try:
            f = open(session, 'r+b')
        except OSError:
            continue
        with f:
            if not yours(f):
                continue  # another user's (the shared /tmp): neither acted on nor removed
            try:
                text = f.read()
                if not text and just_made(f):
                    continue  # a whittle starting now made it and has not locked it yet (Session)
                info = session_fields(json.loads(text.decode() or '{}'), session)
            except (ValueError, OSError):
                info = {}
            if not taken_over(f, info.get('pid')):
                continue  # its whittle still runs
            if info.get('copy') and not holds(info.get('backup'), info.get('original')):
                # the copy is this whittle's own record of its original: a backup that does not hold
                # it (another whittle's, started on FILE during this one's first run) is not this one's
                text, done = restore_copy(info.get('input'), info['copy'], info.get('original'),
                                          info.get('times'), info.get('mode'))
            else:
                text, done = restore(info.get('input'), info.get('backup'),
                                     info.get('written') or [], info.get('parked'),
                                     info.get('original'))
                if done and info.get('copy'):
                    with contextlib.suppress(OSError):
                        delete(info['copy'])
            kept = [path for path in info.get('kept') or [] if os.path.lexists(path)]
            lines = (text, remove_siblings(info.get('siblings') or [], info.get('bytecode') or [],
                                           info.get('written') if 'siblings' in info else {}),
                     kept and (f'whittle: what the command of a whittle killed earlier left at '
                               f'{info.get("input")} is kept in {", ".join(kept)}'))
            said += [line for line in lines if line]
        if done:
            with contextlib.suppress(OSError):
                os.remove(session)
    with contextlib.suppress(OSError):
        os.rmdir(SESSIONS)  # when that was the last: nothing of whittle's stays in the temp folder
    return said


def yours(f):
    """Is this open session file the current user's? Always on Windows, where each user has a temp
    folder of their own; in a shared /tmp another user could leave one naming your files."""
    if os.name == 'nt':
        return True
    try:
        return os.fstat(f.fileno()).st_uid == os.geteuid()
    except OSError:
        return False


JUST_MADE = 60  # seconds: an empty session file younger than this is a starting whittle's, not a killed one's


def just_made(f):
    """Was this open (empty) session file made in the last JUST_MADE seconds? A whittle starting at the same
    moment has made it (mkstemp) and not locked it yet: on Linux and macOS another start took it for a killed
    whittle's and deleted it, so a hard kill of the first left nothing for the next start to put back. An empty
    one that stays (its whittle was killed before writing it) holds nothing to put back and goes later."""
    try:
        return time.time() - os.fstat(f.fileno()).st_mtime < JUST_MADE
    except OSError:
        return False


def session_fields(info, session):
    """A session file's fields as whittle writes them, or {} for anything else (another program's
    file, a hand edit): recover() then only removes it. Each field must have its type, a backup is
    its input's FILE.whittle-backup and a copy is the session's own FILE.original beside it, so a
    session file cannot make a start delete, rename or write over a file whittle does not make."""
    if not isinstance(info, dict):  # a list, a string, null: not a session of whittle's
        return {}
    if not all(isinstance(info.get(key, ''), str) for key in ('input', 'backup', 'copy', 'original')):
        return {}
    if not all(isinstance(info.get(key, []), list) and all(isinstance(path, str) for path in info.get(key, []))
               for key in ('kept', 'siblings')):
        return {}
    written = info.get('written', [])  # an input's: the last digests; siblings': path -> those
    if not isinstance(written, (list, dict)) or isinstance(written, list) and not all(
            isinstance(one, str) for one in written):
        return {}
    if 'backup' in info and info['backup'] != info.get('input', '') + BACKUP:
        return {}
    if 'copy' in info:
        own = session[:-len('.json')] + '.original'
        if os.path.basename(info['copy']) != os.path.basename(own):
            return {}
        info = dict(info, copy=own)  # where it is now (the temp folder may be named another way)
    return info


def holds(path, expected):
    """Is `path` there, holding the bytes whose digest is `expected` (any bytes when None)?"""
    if not path or not os.path.lexists(path):
        return False
    if expected is None:
        return True
    try:
        with open(path, 'rb') as f:
            return digest(f.read()) == expected
    except OSError:
        return False


def running_on(path):
    """Is a running whittle (its session still locked) in the first run of its command at `path`?
    During that run FILE may hold what the command wrote, and the original is only in that
    whittle's copy in temp, so a second whittle would read the command's output as the input."""
    path = os.path.normcase(os.path.abspath(path))
    try:
        names = sorted(name for name in os.listdir(SESSIONS) if name.endswith('.json'))
    except OSError:
        return False
    for name in names:
        session = os.path.join(SESSIONS, name)
        try:
            with open(session, 'r+b') as f:
                if not f.read(1):
                    continue  # empty: no copy in it, and a whittle starting now may be about to lock it
                try:
                    lock(f)
                    continue  # no whittle holds it: ended, or killed (recover's)
                except OSError:
                    pass
                f.seek(0)  # lock() moved to the locked byte, past the text
                info = session_fields(json.loads(f.read().decode() or '{}'), session)
        except (OSError, ValueError):
            continue
        if info.get('copy') and os.path.normcase(info.get('input') or '') == path \
                and alive(info.get('pid')):
            return True
    return False


def taken_over(f, pid):
    """Lock a session file for recover(): True once locked, False while its whittle still runs. A
    whittle that has ended may hold the lock a moment longer (Windows drops it a little later)."""
    for _ in range(20):
        try:
            lock(f)
            return True
        except OSError:
            if alive(pid):
                return False
            time.sleep(0.1)
    return False


def restore_copy(path, copy, original, times=None, mode=None):
    """recover() for a whittle killed during the original's first run, before it knew whether the
    command changes FILE: (what to say, or ''; whether the session is done). FILE gets the copy's
    bytes back unless it holds them; what it held (not empty) is kept as FILE.whittle-killed. A copy
    a kill cut short (not the noted digest) is dropped: FILE was not run on yet."""
    try:
        with open(copy, 'rb') as f:
            data = f.read()
    except OSError:
        return '', True
    if not path or (original is not None and digest(data) != original):
        delete_quietly(copy)
        return '', True
    try:
        held = read_or_none(path)
    except OSError as error:  # held open by another program, or a folder now: said, kept for the next start
        return (f'whittle: a whittle killed during its first run of the command left the original '
                f'of {path} in {copy}, which could not be put back ({error.strerror or error}); '
                'the next whittle start tries again'), False
    if held == data:
        delete_quietly(copy)
        return '', True
    kept = ''
    try:
        if held:
            aside = free_name(path + '.whittle-killed')
            os.replace(path, aside)
            kept = f'; what it held then is kept in {aside}'
        write_file(path, data)
        with contextlib.suppress(OSError, TypeError):
            os.chmod(path, mode)
        with contextlib.suppress(OSError, TypeError):
            os.utime(path, ns=tuple(times))
    except OSError as error:
        return (f'whittle: a whittle killed during its first run of the command left the original '
                f'of {path} in {copy}, which could not be put back ({error.strerror or error}); '
                'the next whittle start tries again'), False
    delete_quietly(copy)
    return (f'whittle: a whittle killed during its first run of the command had left {path} '
            f'changed or gone: it is back as it was{kept}'), True


def delete_quietly(path):
    with contextlib.suppress(OSError):
        delete(path)


def park(path, backup):
    """The original, in `backup`, goes beside `path` under a free name (FILE.whittle-original),
    when FILE holds a change that was not whittle's nor the command's: (what to say, where)."""
    aside = free_name(path + '.whittle-original')
    try:
        os.replace(backup, aside)
    except OSError as error:
        return (f'whittle: {shown(path)} holds a change that was not the command\'s, so it is left '
                f'as it is; its original stays in {shown(backup)} '
                f'({error.strerror or error})'), backup
    return (f'whittle: {shown(path)} changed during the first run of the command, and its next run '
            'left it as it was, so that change was not the command\'s: it is left as it is, and '
            f'the original is in {shown(aside)}'), aside


def restore(path, backup, written, parked=False, original=None):
    """recover() for an input written over: (what to say, or ''; whether the session is done). One
    that cannot be put back (FILE or its folder held by another program) is said and stays for the
    next start; why is kept in HELD for a whittle started on that file. `parked`: FILE holds
    someone's change, and the original goes beside it. `original`: the digest a whole backup has;
    one that does not (a kill while it was written) is named, never put at FILE."""
    if backup and not os.path.lexists(backup) and original is not None \
            and os.path.lexists(backup + '.partial'):  # killed before its rename: whole, or not?
        with contextlib.suppress(OSError):
            with open(backup + '.partial', 'rb') as f:
                whole = digest(f.read()) == original
            if whole:  # it is the backup (closed first: Windows renames no open file)
                os.replace(backup + '.partial', backup)
    if not path or not backup or not os.path.lexists(backup):
        if backup and os.path.lexists(backup + '.partial'):  # killed while it was written
            return (f'whittle: a whittle killed while it kept the original of {path} left '
                    f'{backup}.partial, which may hold only part of it; {path} is left as it is'), True
        return '', True
    if parked:
        return park(path, backup)[0], True
    if original is not None:
        try:
            with open(backup, 'rb') as f:
                whole = digest(f.read()) == original
        except OSError:
            whole = False
        if not whole:
            return (f'whittle: a whittle killed earlier left {backup}, which does not hold all of '
                    f'the original of {path} (it was killed while writing it): both are left as '
                    'they are'), True
    try:
        try:
            with open(path, 'rb') as f:
                held = f.read()
        except FileNotFoundError:
            held = None
        with open(backup, 'rb') as f:
            same = held == f.read()
        kept = ''
        # an empty file is what a kill between write_file's open('wb') and its close leaves of
        # whittle's own write (as for copies beside the input, below), and keeping one would save
        # nothing: only content someone wrote is kept
        if held and not same and digest(held) not in written:
            kept = path + '.whittle-killed'
            n = 1
            while os.path.lexists(kept):
                n += 1
                kept = f'{path}.whittle-killed-{n}'
            os.replace(path, kept)
            kept = f'; what it held since is kept in {kept}'
        os.replace(backup, path)
    except OSError as error:
        why = f'{error.strerror or error}{holders(path)}'
        HELD[os.path.normcase(backup)] = why
        return (f'whittle: a whittle killed earlier left the original of {path} in {backup}, which '
                f'could not be put back ({why}); it stays there, and the next whittle start tries '
                'again'), False
    return (f'whittle: a whittle killed earlier had left {path} holding a candidate or what its '
            f'command wrote there: it is back as it was{kept}'), True


def holders(path):
    """Windows: ': held by NAME (process N), ...', the programs that have `path` open (Restart
    Manager); '' when none is found, or elsewhere."""
    if os.name != 'nt':
        return ''
    try:
        import ctypes
        from ctypes import wintypes

        class Unique(ctypes.Structure):  # RM_UNIQUE_PROCESS
            _fields_ = [('pid', wintypes.DWORD), ('started', wintypes.FILETIME)]

        class Info(ctypes.Structure):  # RM_PROCESS_INFO
            _fields_ = [('process', Unique), ('name', ctypes.c_wchar * 256),
                        ('service', ctypes.c_wchar * 64), ('kind', ctypes.c_int),
                        ('status', wintypes.ULONG), ('session', wintypes.DWORD),
                        ('restartable', wintypes.BOOL)]
        rm = ctypes.WinDLL('rstrtmgr')
        handle, key = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        if rm.RmStartSession(ctypes.byref(handle), 0, key):
            return ''
        try:
            files = (ctypes.c_wchar_p * 1)(path)
            if rm.RmRegisterResources(handle, 1, files, 0, None, 0, None):
                return ''
            needed, count, reasons = wintypes.UINT(), wintypes.UINT(8), wintypes.DWORD()
            found = (Info * 8)()
            if rm.RmGetList(handle, ctypes.byref(needed), ctypes.byref(count), found,
                            ctypes.byref(reasons)):
                return ''
            names = [f'{found[i].name} (process {found[i].process.pid})'
                     for i in range(min(count.value, 8))]
        finally:
            rm.RmEndSession(handle)
    except Exception:  # best effort: the message stands without it
        return ''
    return ': held by ' + ', '.join(names) if names else ''


def first_run_said(path):
    """Why whittle does not start on `path` while another whittle's first run goes on there."""
    return (f'whittle: another whittle is running its first run of the command on {path}, so it may '
            'hold what that command wrote, not the input; wait for that whittle to end')


def in_the_way(path, backup):
    """Why whittle cannot write candidates in the place of `path`: FILE.whittle-backup is there."""
    why = HELD.get(os.path.normcase(backup))
    if why:
        return (f'whittle: the original of {path} is in {backup}, which a whittle killed earlier '
                f'could not put back ({why}); close what holds it and start whittle again')
    return (f'whittle: {backup} is there: another whittle is running candidates in place of '
            f'{path}, or an earlier one left the original there (it said so), or a file of that '
            'name is in the way; wait for it to end, or compare the two and move one')


def remove_siblings(siblings, made=(), written=None):
    """recover() for copies of an input made beside it: removed, with the bytecode Python wrote for
    their names (see remove_bytecode), only while each holds one of the last two candidates whittle
    wrote in it, or nothing when whittle had written in it (`written`: path -> those digests; an
    older whittle's session holds one digest); one that holds anything else (edited, or made again
    since) is kept and named."""
    gone, kept = [], []
    written = written if isinstance(written, dict) else {}
    for sibling in siblings:
        with contextlib.suppress(OSError):
            if not os.path.lexists(sibling):
                continue
            with open(sibling, 'rb') as f:
                held = f.read()
            mine = written.get(sibling) or []
            mine = [mine] if isinstance(mine, str) else mine
            if not (digest(held) in mine or (not held and mine)):
                kept.append(sibling)
                continue
            delete(sibling)
            gone.append(sibling)
    if gone:
        with contextlib.suppress(OSError, TypeError, ValueError):  # an older whittle's session
            remove_bytecode(made)
    lines = []
    if gone:
        lines.append(f'whittle: removed {len(gone)} copy(ies) of an input that a whittle killed '
                     f'earlier had left beside it: {", ".join(gone[:3])}'
                     + ', ...' * (len(gone) > 3))
    if kept:
        lines.append(f'whittle: a whittle killed earlier had made {", ".join(kept[:3])}'
                     + ', ...' * (len(kept) > 3) + ' beside its input; each holds something else '
                     'now (edited or made again since), so it is kept')
    return '\n'.join(lines)


def listing(roots, skip):
    """The files ({path: (mtime ns, size)}) and folders at the top of each of `roots`, WATCHED files
    at most. Git's own folder, whittle's work folders and what `skip(path)` names (whittle's own
    files) are left out; links are not followed."""
    files, folders = {}, set()
    for root in roots:
        try:
            entries = os.scandir(root)
        except OSError:
            continue
        with entries:
            for entry in entries:
                if len(files) >= WATCHED:
                    break
                if skip(entry.path):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name != '.git' and not WORK.search(os.sep + entry.name):
                            folders.add(entry.path)
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                files[entry.path] = (info.st_mtime_ns, info.st_size)
    return files, folders


class Watch:
    """The folders a run may write into: the top of the start folder and of the input's folder,
    where a build's output goes (`gcc -o prog`, `javac -d .`, a log, a cache folder), listed before
    whittle's first run. When that run changed something there, the command `writes` its folder
    and whittle runs it one at a time (parallel runs would read each other's output).

    Nothing there is reset between runs, removed or written back: each run sees what the runs
    before it left, as the user's own repeated runs do (a counter, a lock, a cache), so a command
    whose leftovers change its next run reads as it is. whittle cannot tell the command's writes
    from yours or another program's (a save during a run, another whittle's candidates), so at the
    end (finish) it names, in one line, what is not as it was, and leaves it as it is. whittle's
    own files (`skip`) and its own output, redirected into a file there, are left out."""

    def __init__(self, roots, skip):
        # one folder named two ways is listed once, by its first name: the start folder reads back as its real path,
        # while the input's folder can be named through a link (macOS: /tmp is /private/tmp). whittle's own files
        # there carry the name the user gave, so mine() also tries each other name of the folder
        self.roots, reals, aliases = [], [], {}
        for root in roots:
            root = os.path.abspath(root)
            real = os.path.normcase(os.path.realpath(root))
            if real not in reals:
                self.roots.append(root)
                reals.append(real)
                continue
            first = self.roots[reals.index(real)]
            if os.path.normcase(root) != os.path.normcase(first):
                aliases.setdefault(first, []).append(root)
        # whittle's own output, redirected into a file there (`> whittle.out`), is not the runs'
        streams = []
        for fd in (1, 2):
            with contextlib.suppress(OSError, ValueError):
                info = os.fstat(fd)
                if stat.S_ISREG(info.st_mode):
                    streams.append(info)

        # whittle's own sessions folder: run inside the temp folder, it was named as the command's (-j 1). Compared
        # by real path: the temp folder can be reached through a link (macOS: /var is /private/var), and the folder
        # the command runs in then reads back as the real one
        own_name = os.path.normcase(os.path.basename(SESSIONS))
        own = os.path.normcase(os.path.realpath(SESSIONS))

        def mine(path):
            if skip(path):
                return True
            if aliases and any(skip(os.path.join(other, os.path.basename(path)))
                               for other in aliases.get(os.path.dirname(path), ())):
                return True
            if os.path.normcase(os.path.basename(path)) == own_name and os.path.normcase(os.path.realpath(path)) == own:
                return True
            if not streams:
                return False
            try:
                info = os.stat(path)
            except OSError:
                return False
            return any(os.path.samestat(info, stream) for stream in streams)
        self.skip = mine
        self.files, self.folders = listing(self.roots, mine)  # before whittle's first run
        self.writes = False  # whether the first run wrote here: one run at a time from then on
        self.lock = threading.Lock()
        self.done = False

    def changes(self):
        """What is not as it was before whittle's first run: paths added, changed or gone."""
        files, folders = listing(self.roots, self.skip)
        added = [path for path in list(files) + list(folders)
                 if path not in self.files and path not in self.folders]
        changed = [path for path, stamp in self.files.items()
                   if files.get(path) != stamp and not self.skip(path)]
        return added + changed

    def first_run(self, caches=TOOL_CACHES):
        """After the first run of the original: what it added or changed, as paths for a message,
        but a tool's own cache folders (`caches`, see TOOL_CACHES): those alone leave the runs side
        by side."""
        wrote = sorted(shown(path) for path in self.changes()
                       if os.path.basename(path) not in caches)
        self.writes = bool(wrote)
        return wrote

    def finish(self):
        """At the end, however whittle ends (once): what to tell the user, one line."""
        with self.lock:
            if self.done:
                return []
            self.done = True
            changed = self.changes()
        if not changed:
            return []
        return [f'whittle: {said(changed)} changed while whittle ran (by its runs, by you or by '
                'another program); whittle left each as it is']


def said(paths):
    """Some paths for a message: how many, and the first three."""
    paths = sorted(shown(path) for path in paths)
    return f'{plural(len(paths), "file")}: ' + ', '.join(paths[:3]) + ', ...' * (len(paths) > 3)
