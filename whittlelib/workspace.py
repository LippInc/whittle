"""The run folders: each worker thread has one, and before each run it holds that run's candidate and nothing
an earlier run changed or left there."""
import contextlib
import os
import re
import stat
import tempfile
import threading
import time
from typing import NamedTuple

from .files import delete, linked, rmtree
from .places import alive, lock
from .scope import WORK_FOLDER

OWNER = '.whittle-owner'  # in a work folder: its whittle's process id, locked while that whittle runs (see sweep)
# no boundaries: used with fullmatch() on temp-folder entry names created by tempfile.mkdtemp(prefix='whittle-')
WORK_NAME = re.compile(WORK_FOLDER, re.I)


def sweep():
    """Remove the work folders that killed whittles left in the temp folder. A hard kill (`taskkill /F`, `SIGKILL`)
    leaves no time to clean up, and a work folder holds copies of the input (all of GOOD's tree for diff). One goes
    only when its owner file says whose it is, its lock can be taken (the operating system drops a lock when its
    process ends, however it ends) and that process is gone; a folder with no owner file (an older whittle's, or one
    being made: the owner writes its id only once it holds the lock) is left as it is."""
    with contextlib.suppress(OSError):
        with os.scandir(tempfile.gettempdir()) as entries:
            folders = [entry.path for entry in entries if WORK_NAME.fullmatch(entry.name) and entry.is_dir()]
        for folder in folders:
            try:
                f = open(os.path.join(folder, OWNER), 'r+b')
            except OSError:
                continue
            with f:
                try:
                    lock(f)
                    f.seek(0)
                    pid = int(f.read(20).split(b'\0')[0] or b'0')
                except (OSError, ValueError):
                    continue
                if pid <= 0 or alive(pid):
                    continue
            with contextlib.suppress(OSError):
                rmtree(folder)


def claim(folder):
    """Make `folder` this whittle's: an owner file with its process id, locked until whittle ends (see sweep)."""
    f = open(os.path.join(folder, OWNER), 'w+b')
    for _ in range(20):  # another whittle's sweep may hold it a moment: it finds no id in it yet, and lets go
        try:
            lock(f)
            f.seek(0)
            f.write(str(os.getpid()).encode())
            f.flush()
            return f
        except OSError:
            time.sleep(0.05)
    f.close()
    return None


class Stamp(NamedTuple):
    """A file as one walk of its run folder saw it (see survey), to tell whether a run changed it."""
    modified: int  # modification time, in ns
    size: int
    changed: int  # change time, in ns (on Windows: creation)
    mode: int

    def latest(self):
        """The later of its two times."""
        return max(self.modified, self.changed)


class Workspace:
    """The run folders, all inside one temp folder (`root`) that goes when whittle ends: one per worker thread, as
    parallel runs must never see each other's candidates. What stage() keeps per run folder: `staged`, each file it
    wrote with its stamp right after writing; `modes`, the mode of each folder in it as stage() left it; `latest`,
    the latest file time it saw there. `folders`: each thread's run folder (a new one when a run left the last one
    unusable)."""

    def __init__(self):
        sweep()  # first, the work folders of whittles killed before they could remove them
        self.root = tempfile.mkdtemp(prefix='whittle-')
        self.owner = claim(self.root)
        self.folders = {}
        self.staged = {}
        self.modes = {}
        self.latest = {}
        self.put_back = []  # what remove() puts back first: an input written over, a build's output
        self.not_put_back = []  # lines that tell the user what put_back could not put back
        self.putting = threading.Lock()  # put_back runs once: at the end, or when the window closes

    def stage(self, files, seed=None, modes=None):
        """Write a candidate's files ({relative path: bytes}, None: absent) into this worker thread's own folder, which
        then holds them and nothing else: each run sees only its candidate. On Linux and macOS, `modes`
        ({relative path: mode}) preserves each file's rwx permission bits (never setuid, setgid or sticky).

        Parallel runs never see each other's candidates. In tree modes every file of GOOD (`seed`) that a run changed (a
        test that rewrites its fixture) is written again before the next run, so no run can change a later run's answer.
        A file counts as changed when its modification time, size or mode is not what it was right after whittle wrote
        it (as make decides, plus the size for clocks too coarse to tell two writes apart and the mode for a read-only
        mark), or on Linux and macOS its change time (a run that writes the same size and sets the old modification
        time back). A file whose times are as late as the latest whittle wrote may have been rewritten within the same
        tick of the clock (about 4 ms on Linux: a fast program rewrote one in place, 6 runs in 15 saw it), so its bytes
        are compared, as git does for a racily clean file. Checking 629 files of pytest by stamp takes 0.02 s, writing
        them all before every run took 0.4 s; the stamps come from one walk of the folder (2,000 files on Windows: 2.5
        ms). What a run made goes before the next one: new files and links, new folders, and the mode of a folder it
        changed (chmod 555): a run that left a read-only out.log made the next one fail to append, another failure.
        Where that cannot be done (a folder it made unreadable), the thread takes a new folder and the old one goes at
        the end. Every file is closed before the run starts (Windows will not let a program open a file still open for
        writing).
        """
        wanted = {**(seed or {}), **files}
        ident = threading.get_ident()
        try:
            return self.restage(self.folders.setdefault(ident, os.path.join(self.root, str(ident))), wanted, modes)
        except OSError:
            self.folders[ident] = tempfile.mkdtemp(dir=self.root)
            return self.restage(self.folders[ident], wanted, modes)

    def restage(self, folder, wanted, file_modes=None):
        """stage() in `folder`: put back what the last run there changed, remove what it made."""
        os.makedirs(folder, exist_ok=True)
        staged = self.staged.setdefault(folder, {})  # relative path -> (bytes written, mode wanted, Stamp)
        modes = self.modes.setdefault(folder, {})  # relative folder ('' itself) -> its mode as whittle left it
        stamps, folders, links = survey(folder)
        needed = {''}  # the folders the candidate's files are in
        for path, data in wanted.items():
            if data is not None:
                parent = path.rpartition('/')[0]
                while parent not in needed:
                    needed.add(parent)
                    parent = parent.rpartition('/')[0]
        touched = False
        for relative, mode in folders.items():  # a folder the run made read-only (chmod 555): its files must change
            if relative in needed and modes.get(relative, mode) != mode:
                os.chmod(os.path.join(folder, relative), stat.S_IMODE(modes[relative]))
                touched = True
        if touched:  # and what is in a folder it made unreadable (chmod 000) can be seen now
            stamps, folders, links = survey(folder)
        gone = []
        for relative in sorted(folders, key=len):  # folders the candidate has no file in: made by a run, or emptied
            if relative not in needed and not any(relative.startswith(g + '/') for g in gone):
                rmtree(os.path.join(folder, relative))
                if os.path.lexists(os.path.join(folder, relative)):
                    raise OSError(f'could not remove {relative}')
                gone.append(relative)
        for relative in links + [path for path in stamps if wanted.get(path) is None]:  # files and links it made
            if not any(relative.startswith(g + '/') for g in gone):
                delete(os.path.join(folder, *relative.split('/')))
            staged.pop(relative, None)
        touched = touched or bool(gone or links or any(wanted.get(path) is None for path in stamps))
        since = self.latest.get(folder)

        def want_mode(path):
            # POSIX rwx bits only (owner/group/others); never setuid, setgid or sticky
            if os.name == 'nt' or not file_modes:
                return None
            mode = file_modes.get(path)
            return None if mode is None else mode & 0o777

        def unchanged(path, data):
            if path not in staged:
                return False
            data_written, mode_written, stamp = staged[path]
            if (data_written is not data and data_written != data) or stamp != stamps.get(path):
                return False
            if mode_written != want_mode(path):
                return False
            if since is None or stamp.latest() < since:
                return True
            # as late as whittle's latest write: a rewrite in the same tick of the clock kept every time, so the bytes
            with contextlib.suppress(OSError), open(os.path.join(folder, *path.split('/')), 'rb') as f:
                return f.read() == data
            return False

        changed = [(path, data) for path, data in wanted.items() if data is not None and not unchanged(path, data)]
        for path, data in changed:
            target = os.path.join(folder, *path.split('/'))
            delete(target)  # a link a run put there is removed, never written through; the folders on its way are real
            os.makedirs(os.path.dirname(target), exist_ok=True)  # ones by now (what was in the way went above)
            with open(target, 'wb') as f:
                f.write(data)
            mode = want_mode(path)
            if mode is not None:
                os.chmod(target, mode)
        if changed or touched:
            stamps, folders, _ = survey(folder)  # read back the same way they will be checked
            for path, data in changed:
                staged[path] = data, want_mode(path), stamps.get(path)
            modes.clear()
            modes.update(folders)
            self.latest[folder] = max((stamp.latest() for stamp in stamps.values()), default=None)
        return folder

    def remove(self):
        """Put back what runs in the user's folders changed (an input written over, a build's
        output), then delete every run folder; the runs must have ended. Each step runs even when
        one before it failed."""
        try:
            self.put_back_now()
        finally:
            if self.owner:
                self.owner.close()  # Windows deletes no file still open
            rmtree(self.root)

    def put_back_now(self):
        """Run the put_back steps, once (a second caller waits for the first to finish them, so
        whittle never ends halfway through one: see cli.on_console_close)."""
        with self.putting:
            steps, self.put_back = self.put_back, []
            for put_back in steps:
                with contextlib.suppress(OSError):
                    self.not_put_back.extend(line for line in put_back() if line)


def survey(folder):
    """What a work folder holds, from one walk: ({file: stamp}, {folder: mode}, [link to a folder]), each by its path
    relative to `folder` with /, the folder itself as ''. A file is anything not a folder (a link to a file, a
    pipe), its Stamp read without following it. A link to a folder (a junction too, which Python does not call a
    link) is not entered: a run may have made it."""
    stamps, folders, links = {}, {'': os.stat(folder).st_mode}, []
    pending = ['']
    while pending:
        relative = pending.pop()
        try:
            entries = os.scandir(os.path.join(folder, relative))
        except PermissionError:  # a folder a run made unreadable (chmod 000): known by its mode, opened by stage()
            if not relative:
                raise
            continue
        with entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if linked(entry.path):
                        links.append(relative + entry.name)
                    else:
                        folders[relative + entry.name] = entry.stat(follow_symlinks=False).st_mode
                        pending.append(relative + entry.name + '/')
                else:
                    info = entry.stat(follow_symlinks=False)
                    stamps[relative + entry.name] = Stamp(info.st_mtime_ns, info.st_size, info.st_ctime_ns,
                                                          info.st_mode)
    return stamps, folders, links
