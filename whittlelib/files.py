"""Files and folders where Windows and POSIX differ: deleting what a run left read-only, writing over a hidden
file, telling a link to a folder from a folder."""
import contextlib
import os
import shutil
import stat
import sys

from .refusals import FileProblem

def writable_then_retry(func, path, _):
    """For rmtree, and for stage(): make way for a removal and try it again; give up quietly if that fails. On
    Windows a file's read-only mark goes; on Linux and macOS its folder gets back the owner's rwx (a run's chmod 555:
    removing a file takes its folder's w and x). Setting the file to S_IWRITE (0200) left a file write-only, and a
    folder without r-x, so the next run read an unreadable file and the work folder stayed."""
    with contextlib.suppress(OSError):
        if os.name == 'nt':
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        else:
            parent = os.path.dirname(path) or '.'
            os.chmod(parent, stat.S_IMODE(os.stat(parent).st_mode) | stat.S_IRWXU)
        if func in (os.remove, os.unlink, os.rmdir):  # not a folder's listing (os.open, os.scandir): rmtree opens
            func(path)                                  # such a folder and tries again


def rmtree(folder):
    """Delete a folder and all it holds, read-only files too; a link in it goes, never what it points to. On Linux
    and macOS a folder a run left without the owner's rwx (chmod 555, 000) is opened first, from the top down, if the
    first try leaves anything."""
    how = {'onexc' if sys.version_info >= (3, 12) else 'onerror': writable_then_retry}
    shutil.rmtree(folder, **how)
    if os.name != 'nt' and os.path.lexists(folder) and not os.path.islink(folder):
        opened(folder)
        shutil.rmtree(folder, **how)


def opened(folder):
    """Give every folder under `folder` (itself too) the owner's rwx, never through a link."""
    with contextlib.suppress(OSError):
        os.chmod(folder, stat.S_IMODE(os.lstat(folder).st_mode) | stat.S_IRWXU)
    for top, folders, _ in os.walk(folder):
        for name in folders:
            path = os.path.join(top, name)
            with contextlib.suppress(OSError):
                if not os.path.islink(path):
                    os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IRWXU)


def delete(path):
    """Remove a file, or a link (to a folder too: never what it points to), read-only or not; OSError if it stays."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return
    except OSError:
        writable_then_retry(os.remove, path, None)
        if os.path.lexists(path):
            raise


def write_file(path, data):
    """Write `data` to `path`; on Windows opening an existing Hidden or System file with 'wb' (CREATE_ALWAYS) fails
    with PermissionError (attrib +H hid.whittled.txt), so open the existing file with 'r+b' and truncate it instead."""
    try:
        f = open(path, 'wb')
    except PermissionError:
        if not os.path.isfile(path):
            raise
        f = open(path, 'r+b')
    with f:
        f.write(data)
        f.truncate()


def linked(path):
    """Is this folder a link to another one (a symlink, or a junction on Windows)?"""
    info = os.lstat(path)
    tag = getattr(info, 'st_reparse_tag', 0)  # Windows only, as are the IO_REPARSE_TAG_* names: read them only then
    return stat.S_ISLNK(info.st_mode) or (
        bool(tag) and tag in (stat.IO_REPARSE_TAG_MOUNT_POINT, stat.IO_REPARSE_TAG_SYMLINK))


def ignores_case(folder):
    """Does the file system under `folder` read README and readme as one name? (Windows and macOS do by default.)"""
    probe = os.path.join(folder, 'case-probe')
    with open(probe, 'w'):
        pass
    try:
        return os.path.exists(os.path.join(folder, 'CASE-PROBE'))
    finally:
        os.remove(probe)


def regular(path):
    """Refuse an input that is not a regular file before reading it: an empty name, or a device or pipe (CON on
    Windows, /dev/stdin), whose read would wait for input forever."""
    if not path:
        raise FileProblem('whittle: the file name is empty')
    if os.path.exists(path) and not os.path.isfile(path):
        raise FileProblem(f'whittle: {path} is not a regular file (a device or a pipe); give whittle a file')
