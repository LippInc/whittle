"""Where the input lives. The folders a run of the user's command may write into (the start folder,
the input's folder) are watched for what the runs write there: nothing is reset between runs, what
the command makes stays (named at the end), and a file there before that the runs rewrote is put
back at the end unless someone changed it since (see Watch). The input file itself may be written
over, one candidate at a time, the original kept beside it as FILE.whittle-backup and put back at
the end, on Ctrl-C, when the console window closes, and at the next start after a hard kill (a
lock held while whittle lives tells a live whittle's backup from a dead one's). Or candidates are
written beside it under names of their own, removed the same ways."""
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
from .scope import WORK_FOLDER
from .text import plural


# one file per whittle that writes near the user's files: what to put back if it is killed
SESSIONS = os.path.join(tempfile.gettempdir(), 'whittle.sessions')
BACKUP = '.whittle-backup'  # FILE.whittle-backup: the original while candidates are written over it
WATCHED = 20_000  # files a watch lists at the top of a folder
KEPT = 256 * 1024  # files at the top of a watched folder up to this size are copied
KEPT_FILES = 100  # and at most this many of them
# leading path separator required because names_work_folder() slices found.group(0)[1:] and listing() skips work dirs
WORK = re.compile(rf'[\\/]{WORK_FOLDER}(?![a-z0-9_-])', re.I)
LOCK_AT = 1 << 30  # the byte of a session file that is locked: past its text, which others can read
# the bytecode Python writes for a module STEM: __pycache__/STEM.TAG.pyc, TAG being the cache tag
# (cpython-313, pypy39), then pytest's -pytest-8.3.3 or an .opt-1
BYTECODE = r'\.[A-Za-z]+-?\d+(?:[-.][\w.-]*)?\.pyc'
CLOSE_EVENTS = (2, 5, 6)  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT


def digest(data):
    return hashlib.sha256(data).hexdigest()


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
            os.rmdir(SESSIONS)  # when it was the last: nothing of whittle's stays in the temp folder


def same_length(stem, tag):
    """`stem` with the last letters before a `_test`, `.test` or `.spec` ending made `tag`, a
    `test_` start kept: as long as `stem` (`test_invoice`, 'w1': `test_invoiw1`); None if too
    short."""
    head = 'test_' if stem.startswith('test_') else ''
    tail = next((end for end in ('_test', '.test', '.spec', '_spec', 'Test')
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
        that gets `_whittle{n}` (before a `_test` ending)."""
        stem = self.stem
        same = same_length(stem, f'w{n}')
        if same:
            return same
        if stem.endswith('_test') and stem != '_test':
            return f'{stem[:-5]}_whittle{n}_test'
        return f'{stem}_whittle{n}'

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
    """The input file, when candidates must run in its place: the original is renamed to
    FILE.whittle-backup first (its bytes, times and permissions stay as they are), each candidate is
    written at FILE, and the backup is renamed back at the end. A session file, locked while whittle
    lives, says where the backup is and which candidates were written last, so the next whittle puts
    a killed one's input back and tells a candidate from what someone wrote there since."""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.backup = self.path + BACKUP
        self.session = None  # the open, locked Session while the original is in its backup
        self.written = []  # digests of the last two candidates written, newest last
        self.mode = None
        self.lock = threading.Lock()  # a candidate's write, or the put-back: never both at once
        self.closed = False  # set by put_back(): no candidate is written again

    @property
    def taken(self):
        return self.session is not None

    def take(self):
        """Move the original to its backup; OSError (nothing changed) when that cannot be done."""
        if os.path.lexists(self.backup):
            raise OSError(errno.EEXIST, 'a file is in the way', self.backup)
        session = Session()
        try:
            self.session = session
            self.note()  # first: a kill from here on leaves a session the next start finds
            self.mode = os.stat(self.path).st_mode
            os.replace(self.path, self.backup)
        except OSError:
            self.session = None
            session.close()
            raise

    def note(self):
        self.session.note({'input': self.path, 'backup': self.backup, 'written': self.written[-2:]})

    def write(self, data):
        """Write a candidate in the input's place (noted first: a kill mid-write is no edit).
        Never once put_back() has begun (the console window closed: see on_console_close)."""
        with self.lock:
            if self.closed or not self.taken:
                raise OSError(errno.ECANCELED, 'whittle is ending', self.path)
            self.written = self.written[-1:] + [digest(data)]
            self.note()
            created = not os.path.exists(self.path)
            write_file(self.path, data)
            if created:  # a script run as itself (`{}` as the command) stays executable, writable
                with contextlib.suppress(OSError):
                    os.chmod(self.path, self.mode | stat.S_IWUSR)

    def put_back(self):
        """Rename the backup over the input again: '' when done, else what to tell the user. No
        candidate is written after this begins."""
        with self.lock:
            self.closed = True
            if not self.taken:
                return ''
            for _ in range(40):  # Windows: a virus scanner or a dying run may hold it a moment
                try:
                    os.replace(self.backup, self.path)
                    break
                except OSError as error:
                    last = error
                    time.sleep(0.1)
            else:
                return (f'whittle: could not put {self.path} back ({last.strerror or last}): the '
                        f'original is in {self.backup}; rename it back by hand')
            self.session.close()
            self.session = None
            return ''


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
    FILE.whittle-killed unless whittle wrote it); copies left beside an input are removed; what the
    runs of a command that writes into its folder may have left there is named. Returns what to tell
    the user, one line each."""
    said = []
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(SESSIONS)):
            session = os.path.join(SESSIONS, name)
            try:
                f = open(session, 'r+b')
            except OSError:
                continue
            with f:
                try:
                    info = json.loads(f.read().decode() or '{}')
                except (ValueError, OSError):
                    info = {}
                if not taken_over(f, info.get('pid')):
                    continue  # its whittle still runs
            lines = (restore(info.get('input'), info.get('backup'), info.get('written') or []),
                     remove_siblings(info.get('siblings') or [], info.get('bytecode') or [],
                                     info.get('written') if 'siblings' in info else {}),
                     name_outputs(info.get('outputs') or [], info.get('changed') or []))
            said += [line for line in lines if line]
            with contextlib.suppress(OSError):
                os.remove(session)
    return said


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


def restore(path, backup, written):
    """recover() for an input written over: what to say, or '' when there was nothing to do."""
    if not path or not backup or not os.path.lexists(backup):
        return ''
    try:
        with open(path, 'rb') as f:
            held = f.read()
    except FileNotFoundError:
        held = None
    except OSError as error:
        return (f'whittle: a whittle killed earlier left {path} holding a candidate, which cannot '
                f'be read now ({error.strerror or error}): its original is in {backup}')
    try:
        with open(backup, 'rb') as f:
            same = held == f.read()
    except OSError:
        same = False
    kept = ''
    # an empty file is what a kill between write_file's open('wb') and its close leaves of whittle's own write (as
    # for copies beside the input, below), and keeping one would save nothing: only content someone wrote is kept
    if held and not same and digest(held) not in written:
        kept = path + '.whittle-killed'
        n = 1
        while os.path.lexists(kept):
            n += 1
            kept = f'{path}.whittle-killed-{n}'
        os.replace(path, kept)
        kept = f'; what it held since is kept in {kept}'
    try:
        os.replace(backup, path)
    except OSError as error:
        return (f'whittle: a whittle killed earlier left {path} holding a candidate; its original '
                f'is in {backup}, which could not be put back ({error.strerror or error}): rename '
                'it back by hand')
    return (f'whittle: a whittle killed earlier had left {path} holding a candidate: it is back as '
            f'it was{kept}')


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


def name_outputs(outputs, changed):
    """recover() for a command that writes into its folder: name what its runs may have left."""
    left = [path for path in outputs if os.path.lexists(path)]
    if not left and not changed:
        return ''
    parts = []
    if left:
        parts.append(f'its command made {", ".join(left[:3])}' + ', ...' * (len(left) > 3)
                     + ', left as its runs left them')
    if changed:
        parts.append(f'its runs changed {", ".join(changed[:3])}' + ', ...' * (len(changed) > 3)
                     + ', which may not be as it was')
    return 'whittle: a whittle killed earlier ran a command that writes into its folder; ' \
        + '; '.join(parts)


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
    where a build's output goes (`gcc -o prog`, `javac -d .`, a log, a cache folder). Their files
    up to KEPT bytes are copied before whittle's first run (KEPT_FILES at most).

    Nothing is reset between runs: each run sees what the runs before it left, as the user's own
    repeated runs do (a counter, a lock, a cache), so a command whose leftovers change its next run
    reads as it is. When the first run of the original changes something there, the command
    `writes`, and whittle runs it one at a time (parallel runs would read each other's output).

    whittle removes nothing here and rewrites only what it can prove the runs did: the folders are
    listed right before and right after each run (begin(), end()). A change seen while a run was
    going is the runs'; one seen while none was, someone else's. At the end (finish) what the
    command made stays and is named; a file that was there before and that the runs rewrote (or
    removed) gets its bytes and time from before whittle back, only while it is as the run that last
    wrote it left it; if it changed after that, it is left as it is and named."""

    def __init__(self, roots, skip):
        self.roots = []
        for root in roots:
            root = os.path.abspath(root)
            if not any(os.path.normcase(root) == os.path.normcase(r) for r in self.roots):
                self.roots.append(root)
        # whittle's own output, redirected into a file there (`> whittle.out`), is not the runs'
        streams = []
        for fd in (1, 2):
            with contextlib.suppress(OSError, ValueError):
                info = os.fstat(fd)
                if stat.S_ISREG(info.st_mode):
                    streams.append(info)

        def mine(path):
            if skip(path):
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
        self.kept = {}  # path -> (bytes, mtime ns) to put back
        for path, (mtime, size) in self.files.items():
            if len(self.kept) < KEPT_FILES and size <= KEPT:
                with contextlib.suppress(OSError), open(path, 'rb') as f:
                    self.kept[path] = (f.read(), mtime)
        self.lock = threading.Lock()
        self.seen = (dict(self.files), set(self.folders))  # as the last listing saw them
        self.active = 0  # runs going
        self.wrote = {}  # a file there before -> its stamp as the run that last wrote it left it
        self.made = set()  # files and folders that appeared while a run was going
        self.others = set()  # changed while no run was going: someone else's, never put back
        self.unproved = set()  # changed while a run was going, but not by each run since the first
        self.last = set()  # the files there before that the last run to end rewrote
        self.held = {path: data for path, (data, _) in self.kept.items()}  # as last listed
        self.kinds = {}  # path -> how the runs rewrite it: ('append', bytes), ('whole', digest)
        self.ended = 0  # runs ended
        self.writes = False  # whether the first run wrote here: one run at a time from then on
        self.session = None  # while the command writes: a Session naming it, for a hard kill
        self.done = False

    def begin(self):
        """Right before a run: what changed since the last listing was done by the runs going then,
        or, with none going, by someone else."""
        with self.lock:
            self.look(by_runs=self.active > 0)
            self.active += 1

    def end(self):
        """Right after a run: what changed since the last listing, the runs did."""
        with self.lock:
            self.active -= 1
            self.look(by_runs=True, ending=True)

    def look(self, by_runs, ending=False):
        """A listing, and who changed what since the last. A file there before counts as the
        runs' to put back while the runs rewrite it one after another from the first on (a log, a
        build's output), or when it changes as a run changed it before (the same bytes added, or
        the same bytes written whole): one the runs had stopped writing that changes in another
        way is far more likely your edit, made while a run was going (runs go back to back): it
        is left, and named."""
        files, folders = listing(self.roots, self.skip)
        old_files, old_folders = self.seen
        changed = [path for path, stamp in files.items() if old_files.get(path) != stamp]
        changed += [path for path in old_files if path not in files and not self.skip(path)]
        changed += [path for path in folders if path not in old_folders]
        self.seen = (files, folders)
        noted = len(self.made), len(self.wrote)
        rewritten = set()
        for path in changed:
            kind = self.kind(path) if path in self.files else None
            if not by_runs:
                self.others.add(path)
            elif path in self.files:
                if self.ended == 0 or path in self.last \
                        or (kind is not None and kind in self.kinds.get(path, ())):
                    self.wrote[path] = files.get(path)
                    rewritten.add(path)
                    if kind is not None:
                        self.kinds.setdefault(path, set()).add(kind)
                else:
                    self.unproved.add(path)
            elif path not in self.folders and path not in self.others:
                self.made.add(path)
        if ending:
            self.last = rewritten
            self.ended += 1
        if (len(self.made), len(self.wrote)) != noted:
            self.note()

    def kind(self, path):
        """How a file there before changed since it was last listed: ('append', what was added),
        ('whole', a digest of what it holds now), ('gone', ''); None for one not copied."""
        if path not in self.held:
            return None
        try:
            with open(path, 'rb') as f:
                data = f.read(KEPT + 1)
        except FileNotFoundError:
            self.held[path] = b''
            return ('gone', '')
        except OSError:
            return None
        before, self.held[path] = self.held[path], data
        if len(data) > KEPT:
            self.held.pop(path)
            return None
        if data.startswith(before) and before:
            return ('append', data[len(before):])
        return ('whole', digest(data))

    @contextlib.contextmanager
    def run(self):
        """Around one run: begin() before it, end() after it, however it ends."""
        self.begin()
        try:
            yield
        finally:
            self.end()

    def first_run(self):
        """After the first run of the original: what it added or changed, as paths for a message."""
        with self.lock:
            wrote = sorted(shown(path) for path in self.made | set(self.wrote))
        self.writes = bool(wrote)
        return wrote

    def note(self):
        with contextlib.suppress(OSError):  # what a hard kill mid-run may leave: named next start
            if self.session is None:
                self.session = Session()
            self.session.note({'outputs': sorted(self.made), 'changed': sorted(self.wrote)})

    def finish(self):
        """At the end, however whittle ends (once): put back what the runs rewrote and no one
        changed since, and what to tell the user, one line each."""
        with self.lock:
            if self.done:
                return []
            self.done = True
            files, _ = listing(self.roots, self.skip)
            left, uncopied = [], []
            for path in sorted(self.unproved | set(self.wrote)):
                now, stamp = files.get(path), self.wrote.get(path, ())
                if now == self.files.get(path):
                    continue  # as it was before whittle
                if path in self.others or path in self.unproved or now != stamp:
                    left.append(path)  # changed after the run that last wrote it: not whittle's
                elif path not in self.kept:
                    uncopied.append(path)
                elif not self.put_back(path, now):
                    left.append(path)
            made = [path for path in sorted(self.made) if os.path.lexists(path)]
            if self.session is not None:
                self.session.close()
                self.session = None
        lines = []
        if made:
            lines.append('whittle: your command made: '
                         + ', '.join(shown(p) + os.sep * os.path.isdir(p) for p in made[:5])
                         + f', ... ({len(made):,} in all)' * (len(made) > 5)
                         + '; left as its runs left them')
        if uncopied:
            lines.append(f'whittle: the runs rewrote {said(uncopied)}, too big for whittle to '
                         'have copied before its first run: each is as the last run left it')
        if left:
            lines.append(f'whittle: {said(left)} changed while whittle ran, not only as its runs '
                         'change it, so whittle left it as it is (not put back as it was before '
                         'whittle)')
        return lines

    def put_back(self, path, stamp):
        """Give `path` its bytes and time from before whittle's first run, if it is still as
        `stamp` says (looked at again right before writing). False when it could not be."""
        data, mtime = self.kept[path]
        try:
            info = os.stat(path)
            if (info.st_mtime_ns, info.st_size) != stamp:
                return False
        except FileNotFoundError:
            if stamp is not None:
                return False
        except OSError:
            return False
        try:
            write_file(path, data)
            os.utime(path, ns=(mtime, mtime))
        except OSError:
            return False
        return True


def said(paths):
    """Some paths for a message: how many, and the first three."""
    paths = sorted(shown(path) for path in paths)
    return f'{plural(len(paths), "file")}: ' + ', '.join(paths[:3]) + ', ...' * (len(paths) > 3)
