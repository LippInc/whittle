"""Reading the inputs of a diff: a file, a folder, a git revision (from git's own objects, no checkout), or an
environment dump; refusing names a tree cannot hold here."""
import codecs
import concurrent.futures
import os
import pathlib
import re
import subprocess

from .files import linked, regular
from .refusals import FileProblem


READERS = 16  # files of a folder read at a time: a cold folder of 20,000 files on Windows took 167 s one by one and
#               68 s this way, as antivirus scans every file on its first read


DEVICES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$',
           *(f'{port}{n}' for port in ('COM', 'LPT') for n in range(1, 10))}
NOT_IN_NAMES = re.compile(r'[<>:"|?*\x00-\x1f]')  # characters Windows does not allow in a file name
ENV_LINE = re.compile(r'^\s*(?:export\s+)?([^#\s=][^=\n]*)=(.*)$', re.M)  # `KEY=value` in a dump, `export ` or not


def load(spec, name=None, skipped=None, modes=None):
    """One side of a diff as {path: bytes}: a file (stored under `name` if given), a directory, or a git revision.
    What a tree holds that is not copied (a link to a folder or to nowhere, a pipe, a device; in a revision a link or
    a submodule) is added to `skipped`, by its path, so whittle can say so: a GOOD and a BAD that differed only there
    read "BAD passes", with no word why. When `modes` is a dict on Linux or macOS, each file's rwx permission bits
    (never setuid, setgid or sticky) are stored there by relative path.

    A revision is read by revision(), from git's own objects.
    """
    if not spec:
        raise FileProblem('whittle: the file name is empty')
    skipped = [] if skipped is None else skipped
    keep_modes = modes is not None and os.name != 'nt'
    if os.path.isfile(spec):
        key = name or os.path.basename(spec)
        if keep_modes:
            modes[key] = os.stat(spec).st_mode & 0o777
        return {key: pathlib.Path(spec).read_bytes()}
    if os.path.isdir(spec):
        paths = []
        for top, _, entries in walk(spec, skipped):
            for entry in entries:
                if entry != '.git':
                    (paths if os.path.isfile(os.path.join(top, entry)) else skipped).append(pathlib.Path(top, entry))
        paths.sort()
        skipped[:] = [pathlib.Path(path).relative_to(spec).as_posix() for path in skipped]

        def read_one(path):
            data = path.read_bytes()
            return data, (os.stat(path).st_mode & 0o777) if keep_modes else None

        with concurrent.futures.ThreadPoolExecutor(READERS) as readers:
            loaded = list(readers.map(read_one, paths))
        files = {}
        for path, (data, mode) in zip(paths, loaded):
            rel = path.relative_to(spec).as_posix()
            files[rel] = data
            if mode is not None:
                modes[rel] = mode
        return files
    return revision(spec, skipped, modes)


def same_kind(good, bad):
    """Refuse a file against a tree (folder or revision), and a file or folder named like a git revision when the other
    side is a revision: `diff main~1 main` with a file `main` here read BAD as that file and ran the command in the
    user's own folder."""
    kinds = ['a file' if os.path.isfile(spec) else 'a folder' if os.path.isdir(spec) else 'a git revision'
             for spec in (good, bad)]
    if kinds[0] == kinds[1]:
        return
    for spec, kind in zip((good, bad), kinds):  # one side is a revision only if git is here: load() read it with git
        if 'a git revision' in kinds and kind != 'a git revision' and not spec.startswith('-') and subprocess.run(
                ['git', 'rev-parse', '--verify', '--quiet', spec + '^{tree}'], capture_output=True).returncode == 0:
            raise FileProblem(f'whittle: {spec} is {kind} here and also a git revision; whittle reads it as the '
                             f'{kind[2:]}: rename that, or name the revision another way (its commit id, '
                             'refs/heads/...)')
    if 'a file' in kinds:
        raise FileProblem(f'whittle: GOOD is {kinds[0]} and BAD is {kinds[1]}; diff compares two files, or two trees '
                         '(folders or git revisions)')


def git(spec, *args, data=None):
    """Run git to read the revision `spec`: its output, or one sentence saying why not, with what git said."""
    try:
        done = subprocess.run(['git', *args], input=data, capture_output=True)
    except FileNotFoundError:
        raise FileProblem(f'whittle: {spec} is not a file or a directory, and git is not installed to read it as '
                         'a revision') from None
    if done.returncode:
        git_says = (done.stderr.decode('utf-8', 'replace').strip().splitlines() or [''])[-1]
        raise FileProblem(f'whittle: {spec} is not a file, a directory or a git revision of the repository here'
                         + (f'\ngit says: {git_says}' if git_says else ''))
    return done.stdout


def revision(spec, skipped=None, modes=None):
    """A git revision as {path: bytes}: the folder whittle runs in, as the revision holds it, read from git's objects
    byte for byte (`git ls-tree`, then `git cat-file --batch`), so no checkout is touched. `git archive` would leave
    out files marked export-ignore and rewrite export-subst ones. Links and submodules are skipped. Names that would
    land outside the work folder (absolute, or with ..) are refused, so a hostile tree cannot write anywhere else."""
    if spec.startswith('-'):  # git would read it as an option
        raise FileProblem(f'whittle: {spec} is not a file, a directory or a git revision of the repository here')
    skipped = [] if skipped is None else skipped
    keep_modes = modes is not None and os.name != 'nt'
    blobs = []  # (object id, name)
    blob_modes = {}
    for entry in git(spec, 'ls-tree', '-r', '-z', spec).split(b'\0'):
        if entry:
            info, name = entry.split(b'\t', 1)
            mode, kind, oid = info.split()
            if kind == b'blob' and mode != b'120000':  # 120000 is a link; a submodule is a commit, not a blob
                decoded_name = name.decode('utf-8', 'surrogateescape')
                blobs.append((oid, decoded_name))
                if keep_modes:
                    blob_modes[decoded_name] = int(mode, 8) & 0o777
            elif kind != b'tree':
                skipped.append(name.decode('utf-8', 'surrogateescape'))
    if any(escapes(name) for _, name in blobs):
        raise FileProblem(f'whittle: {spec} holds paths outside its own tree; refusing to write them')
    held = [(name, why) for _, name in blobs for why in [unwritable(name)] if why] if os.name == 'nt' else []
    if held:  # such a name is fine on Linux; Windows would write another file, a stream or a device instead
        raise FileProblem(f'whittle: {spec} holds {held[0][0]}, a name with {held[0][1]}; git refuses it on Windows '
                         'too: run whittle on Linux or WSL for it')
    out, at, files = git(spec, 'cat-file', '--batch', data=b''.join(oid + b'\n' for oid, _ in blobs)), 0, {}
    for _, name in blobs:  # each object comes back as "<id> blob <size>\n<bytes>\n"
        start = out.index(b'\n', at) + 1
        head = out[at:start].split()
        if head[1:2] != [b'blob']:  # "<id> missing": a partial clone that is offline does not hold it
            git_says = b' '.join(head).decode('utf-8', 'replace')
            raise FileProblem(f'whittle: git could not read {name} in {spec}: {git_says}')
        size = int(head[2])
        files[name] = out[start:start + size]
        at = start + size + 1
    if keep_modes:
        modes.update(blob_modes)
    return files


def walk(folder, skipped):
    """os.walk, entering neither .git nor a link to a folder: a symlink, or on Windows a junction (mklink /J), which
    is no symlink to Python and may point back up; two of them made a tree that never ended. Such a link goes into
    `skipped`. A folder that cannot be read is an error, not a silent gap."""
    def raise_it(error):
        raise error
    for top, folders, names in os.walk(folder, onerror=raise_it):
        skipped += [os.path.join(top, f) for f in folders if f != '.git' and linked(os.path.join(top, f))]
        folders[:] = [f for f in folders if f != '.git' and not linked(os.path.join(top, f))]
        yield top, folders, names


def unwritable(name):
    """Why Windows cannot write a file of a revision under this name, or '' if it can. The rules of git's own
    core.protectNTFS, which refuses these paths in a checkout on Windows; whittle reads git's objects, not a checkout,
    so it applies them itself. Written as they are, `a.txt:x` goes into a hidden stream of a.txt, `a.txt::$DATA`
    overwrites a.txt itself, `COM1` may reach a device, `trail.` is written as `trail`, and `.GIT/file.txt` (or its
    8.3 short name `GIT~1`) turns a run's folder into a git repository."""
    for part in name.split('/'):
        if '\\' in part:
            return '\\ in it, which Windows reads as a folder'
        if NOT_IN_NAMES.search(part):
            return 'a character Windows does not allow in a file name (: would name a hidden stream)'
        if part.endswith(('.', ' ')):
            return 'a dot or a space at its end, which Windows drops'
        if part.split('.')[0].rstrip(' ').upper() in DEVICES:
            return 'a device name (CON, NUL, COM1, ...) in it'
        if part.lower() in ('.git', 'git~1'):
            return 'a .git component (.git or its short name GIT~1)'
    return ''


def escapes(name):
    """Would a file of a tree, named `name`, land outside the folder it is written into? Read as a path of this
    system, as stage() writes it: on Windows `a\\..\\..\\x` gets out too, and a part naming a drive (`C:x`) may."""
    parts = name.split('/')
    if name.startswith('/') or any(os.path.splitdrive(part)[0] for part in parts):  # no drives on POSIX
        return True
    root = os.path.abspath('whittle-tree')
    target = os.path.abspath(os.path.join(root, *parts))
    try:
        return os.path.commonpath([root, target]) != root
    except ValueError:  # on another drive
        return True


def read_env(path):
    """KEY=VALUE lines as `env` or Windows `set` print them (blank lines, # comments and `export ` are skipped). A file
    that ends in a NUL byte is read as `env -0` and /proc/<pid>/environ write it: one variable per NUL, so a value can
    hold newlines. No environment variable can hold a NUL byte, so one anywhere else is refused. Keys are
    case-insensitive on Windows, like the environment itself (Path and PATH are one variable there)."""
    if os.path.isdir(path):
        raise FileProblem(f'whittle: {path} is a folder; diff --env compares two environment dumps (env > good.env)')
    regular(path)
    raw = pathlib.Path(path).read_bytes()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):  # what `set > good.env` writes in PowerShell 5
        text = raw.decode('utf-16', errors='replace')
    else:  # a UTF-8 BOM (Notepad) is not part of the first name
        text = raw.decode('utf-8-sig', errors='replace')
    if text.endswith('\0'):  # a value is kept as it is, CR LF too: turned into LF, a value `a\r\nBAD` lost its CR
        pairs = [entry.split('=', 1) for entry in text.split('\0') if entry[:1] not in ('', '=') and '=' in entry]
    else:
        text = text.replace('\r\n', '\n').replace('\r', '\n')  # as read_text() reads lines
        pairs = ENV_LINE.findall(text)
    for key, value in pairs:
        if '\0' in key + value:
            name = key.replace('\0', '\\0')
            raise FileProblem(f'whittle: {path}: {name} holds a NUL byte, which no environment variable can carry\n'
                             'a dump from `env -0` must end in one, as env -0 writes it')
    if not pairs:  # PowerShell's own `set` is Set-Variable: `set > good.env` there writes an empty file
        raise FileProblem(f'whittle: {path} holds no KEY=VALUE lines, so it is no environment dump; write one with '
                         '`env > good.env` (cmd: `set > good.env`, PowerShell: `cmd /c set > good.env`)')
    return {key.upper() if os.name == 'nt' else key: value for key, value in pairs}
