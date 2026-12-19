"""Where the input lives. The folders a run of the user's command may write into (the start folder,
the input's folder) are watched for what the runs write there, and put back as they were. The input
file itself may be written over, one candidate at a time, the original kept beside it as
FILE.whittle-backup and put back at the end, on Ctrl-C, and at the next start after a hard kill (a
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

from .files import delete, rmtree, write_file


# one file per whittle that writes near the user's files: what to put back if it is killed
SESSIONS = os.path.join(tempfile.gettempdir(), 'whittle.sessions')
BACKUP = '.whittle-backup'  # FILE.whittle-backup: the original while candidates are written over it
WATCHED = 20_000  # files a watch lists at the top of a folder
KEPT = 256 * 1024  # files at the top of a watched folder up to this size are copied
KEPT_FILES = 100  # and at most this many of them
# a whittle work folder (tempfile.mkdtemp's 8 characters after the prefix)
WORK = re.compile(r'[\\/]whittle-[a-z0-9_]{8}(?![a-z0-9_-])', re.I)
LOCK_AT = 1 << 30  # the byte of a session file that is locked: past its text, which others can read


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


def shown(path):
    """A path for a message: relative to the start folder, unless it is on another drive."""
    try:
        return os.path.relpath(path)
    except ValueError:
        return path


class Session:
    """A file in SESSIONS, locked while this whittle lives: what to put back if it is killed."""

    def __init__(self):
        os.makedirs(SESSIONS, exist_ok=True)
        handle, self.path = tempfile.mkstemp(dir=SESSIONS, suffix='.json')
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
                self.session.note({'siblings': [os.path.abspath(p) for p in self.made.values()]})
            path = self.made[ident]
        return path, os.path.splitext(os.path.basename(path))[0]

    def run(self, runner, data):
        path, stem = self.mine()
        write_file(path, data)
        return runner.run(path, alias=(stem, self.stem))

    def remove(self):
        """Delete every sibling: [], or what to tell the user about one that stayed."""
        stayed = []
        for path in self.made.values():
            try:
                delete(path)
            except OSError:
                stayed.append(path)
        if self.session is not None:
            self.session.close()
            self.session = None
        self.made = {}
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
        """Write a candidate in the input's place (noted first: a kill mid-write is no edit)."""
        self.written = self.written[-1:] + [digest(data)]
        self.note()
        created = not os.path.exists(self.path)
        write_file(self.path, data)
        if created:  # a script run as itself (`{}` as the command) stays executable, and writable
            with contextlib.suppress(OSError):
                os.chmod(self.path, self.mode | stat.S_IWUSR)

    def put_back(self):
        """Rename the backup over the input again: '' when done, else what to tell the user."""
        if not self.taken:
            return ''
        for _ in range(50):  # Windows: a virus scanner or a dying run may hold the file a moment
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
                     remove_siblings(info.get('siblings') or []),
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
    if held is not None and not same and digest(held) not in written:  # someone wrote it since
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


def remove_siblings(siblings):
    """recover() for copies of an input made beside it: removed (their names are whittle's)."""
    gone = []
    for sibling in siblings:
        with contextlib.suppress(OSError):
            if os.path.lexists(sibling):
                delete(sibling)
                gone.append(sibling)
    if not gone:
        return ''
    return (f'whittle: removed {len(gone)} copy(ies) of an input that a whittle killed earlier had '
            f'left beside it: {", ".join(gone[:3])}' + ', ...' * (len(gone) > 3))


def name_outputs(outputs, changed):
    """recover() for a command that writes into its folder: name what its runs may have left."""
    left = [path for path in outputs if os.path.lexists(path)]
    if not left and not changed:
        return ''
    parts = []
    if left:
        parts.append(f'what its runs write may be left there: {", ".join(left[:3])}'
                     + ', ...' * (len(left) > 3) + ' (remove it if it is not yours)')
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
    """The folders a run may write into, as they were before whittle's first run: the top of the
    start folder and of the input's folder, where a build's output goes (`gcc -o prog`, `javac -d
    .`, a log, a cache folder). Their files up to KEPT bytes are copied (KEPT_FILES at most).

    When the first run of the original changed something there, the command `writes`: from then on
    whittle runs one at a time and, after each run, undo() puts back what the command writes, so no
    run's leftover decides the next (the stale `prog` of a failed compile). What the first run made
    (files, folders) goes after every run, the first too. As another program may write there too
    (an editor, a build, another whittle), a file that was there before goes back to its bytes and
    time only once the second run rewrote it as well. The inputs
    (`inputs`: a command that rewrites its input, a formatter) are put back after every run, the
    first too. Nothing else is touched: what else changed is named at the end."""

    def __init__(self, roots, skip, inputs=(), derived=lambda path: False):
        self.roots = []
        for root in roots:
            root = os.path.abspath(root)
            if not any(os.path.normcase(root) == os.path.normcase(r) for r in self.roots):
                self.roots.append(root)
        self.skip = skip
        self.files, self.folders = listing(self.roots, skip)
        self.kept = {}  # path -> (bytes, mtime ns) to put back
        for path, (mtime, size) in self.files.items():
            if len(self.kept) < KEPT_FILES and size <= KEPT:
                with contextlib.suppress(OSError), open(path, 'rb') as f:
                    self.kept[path] = (f.read(), mtime)
        self.inputs = {os.path.abspath(path) for path in inputs}
        self.derived = derived  # a new file named after whittle's own (`answer.txt.bak`): removed
        self.writes = False  # whether the command writes here: each run is undone before the next
        self.first = None  # (files, changed) after the first run, till the second says what it does
        self.made = set()  # files and folders the command makes: removed after each run
        self.rewritten = set()  # files there before that it rewrites: put back after each run
        self.uncopied = set()  # of those, the ones too big to have been copied
        self.session = None  # while it writes: a Session naming what it writes, for a hard kill

    def changes(self):
        """What is not as it was before whittle's first run: (paths added, files changed or gone)
        and the files now."""
        files, folders = listing(self.roots, self.skip)
        added = [path for path in list(files) + list(folders)
                 if path not in self.files and path not in self.folders]
        changed = [path for path, stamp in self.files.items() if files.get(path) != stamp]
        return added, changed, files

    def first_run(self):
        """After the first run of the original: what it added or changed, as paths for a message."""
        added, changed, files = self.changes()
        self.put_back([path for path in changed if path in self.inputs])
        if not (added or changed):
            return []
        self.writes = True
        self.made = set(added)
        self.first = (files, [path for path in changed if path not in self.inputs])
        self.note()
        self.remove_made()
        return sorted(shown(path) for path in added + changed)

    def note(self):
        with contextlib.suppress(OSError):  # what a hard kill mid-run may leave: named next start
            if self.session is None:
                self.session = Session()
            self.session.note({'outputs': sorted(self.made), 'changed': sorted(self.rewritten)})

    def undo(self):
        """After a run: remove what the command makes, put back what it rewrites and the inputs."""
        if self.first is not None:  # the second run: a file both runs rewrote is the command's
            before, changed = self.first
            files, _ = listing(self.roots, self.skip)
            self.rewritten = {path for path in changed if files.get(path) != before.get(path)}
            self.uncopied = {path for path in self.rewritten if path not in self.kept}
            self.first = None
            self.note()
        self.remove_made()
        self.put_back(self.rewritten | self.inputs)

    def remove_made(self):
        added, _, _ = self.changes()
        for path in self.made | {path for path in added if self.derived(path)}:
            with contextlib.suppress(OSError):
                if os.path.isdir(path) and not os.path.islink(path):
                    rmtree(path)
                elif os.path.lexists(path):
                    delete(path)

    def put_back(self, paths):
        """Give each of `paths` that changed its bytes and time from before whittle's first run."""
        for path in paths:
            if path not in self.kept or self.skip(path):  # an input whittle writes candidates over
                continue
            data, mtime = self.kept[path]
            with contextlib.suppress(OSError):
                info = os.stat(path)
                if (info.st_mtime_ns, info.st_size) == (mtime, len(data)):
                    continue
            with contextlib.suppress(OSError):
                write_file(path, data)
                os.utime(path, ns=(mtime, mtime))

    def finish(self):
        """At the end, however whittle ends: undo what the command wrote, and what to tell the user,
        one line each: what is not as it was and was not whittle's to put back (named only)."""
        lines = []
        if self.writes:
            self.undo()
            if self.session is not None:
                self.session.close()
                self.session = None
        if self.uncopied:
            lines.append(f'whittle: the runs rewrote {said(self.uncopied)}, too big for whittle to '
                         'have copied before its first run: each is as the last run left it')
        added, changed, _ = self.changes()
        other = [path for path in added + changed if path not in self.uncopied]
        if other:
            lines.append(f'whittle: {said(other)} changed while whittle ran, by its runs or by '
                         'another program (left as they are)')
        return lines


def said(paths):
    """Some paths for a message: how many, and the first three."""
    paths = sorted(shown(path) for path in paths)
    return f'{len(paths):,} file(s): ' + ', '.join(paths[:3]) + ', ...' * (len(paths) > 3)
