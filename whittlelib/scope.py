"""Input and path scope: decides which file paths belong to the changing input (whose line numbers move as the input
shrinks or diffs) versus the fixed program under test, normalizes whittle's work/run folder paths and saved answer
names back to the input's own name, and detects failures naming a whittle work folder itself."""
import os
import re


COLOUR = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')  # terminal colours, titles, links
ABSOLUTE = re.compile(r'^[A-Za-z]:[\\/]|^/')  # an absolute path on Windows or POSIX, read on either
# core work-folder name created by tempfile.mkdtemp(prefix='whittle-') (8 chars of [a-z0-9_]); each site wraps it with
# the boundaries its own context needs (see places.WORK and workspace.WORK_NAME)
WORK_FOLDER = r'whittle-[a-z0-9_]{8}'
# whittle temp work folder (`whittle-` + 8 chars, or test harness's `whittle-test-`); word-like boundaries prevent
# matching inside a longer identifier or file name
WHITTLE_DIR = re.compile(
    rf'(?<![\w.-]){WORK_FOLDER.replace("whittle-", "whittle-(?:test-)?", 1)}(?![\w.-])',
    re.I,
)
# path tail that ends right at a work folder or its run subfolder (not a candidate file inside it)
WORK_DIR_END = re.compile(r'(?:[/\\]+[^/\\:\s"\'<>|()\[\]{}]+)?[/\\]*(?:$|\s|["\'\)\],;:])')
# lines in raw output that report an error or exception (not benign logs or normal stack frames)
WORK_ERR_LINE = re.compile(
    r'(?:^E\s+|^ERROR\s+|FileNotFoundError|PermissionError|NotADirectoryError|IsADirectoryError'
    r'|OSError|No such file|cannot find the (?:file|path)|Access is denied)',
    re.I,
)


# one folder of a path in front of a name, as an output prints it unquoted: no blank, quote, bracket or colon in it.
# It ends in ONE separator, so a run of them (`tests//x.py`, a `////` banner) is read one way only: with `[\\/]+` here,
# repeated, 40 slashes took 2^40 steps (driver's review of fix/alike)
FOLDER_PART = r'[^\s"\'`<>|()\[\]{}:,;=*?\\/]*[\\/]'
# a pytest report line whose test id has an empty file part (`FAILED ::test_a - KeyError`, `::test_a FAILED`): pytest
# writes it so for a test file on another drive than the folder it runs in (a project on D:, the copy in C:\...\Temp)
EMPTY_FILE_PART = re.compile(r'^(\s*(?:FAILED|ERROR|PASSED|SKIPPED|XFAIL|XPASS)\s+)(?=::[^\s:])'
                             r'|^()(?=::[^\s:]\S*\s+(?:PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b)', re.M)
WHITTLED = re.compile(r'[._]whittled', re.I)  # the saved answer's name (`x.whittled.py`, `x_whittled.py`)


def folders_up(folder):
    """A folder and each folder above it, nearest first: a test runner names a file from its root, which may be above
    the folder it runs in (pytest's rootdir, where its pyproject.toml is)."""
    out = []
    while True:
        out.append(folder)
        up = os.path.dirname(folder)
        if up == folder:
            return out
        folder = up


def _match_case(sample, replacement):
    """Apply `sample`'s letter case (lower / upper / as-is) to `replacement`."""
    if sample.islower():
        return replacement.lower()
    if sample.isupper():
        return replacement.upper()
    return replacement


def forms(path):
    """A path as given and with its links resolved: a program names its own file by the resolved path (macOS: the temp
    folder /var/... is /private/var/...; a project reached through a link)."""
    return {os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.realpath(path))}


class InputScope:
    """Which file paths belong to the input being changed during a search (their line numbers move as the input
    shrinks or diffs and stay masked); stack frames in any other file belong to the fixed program under test and keep
    their line numbers. Also normalizes whittle's work/run folder paths and saved answer names in
    every output whittle compares."""

    def __init__(self, temp, paths=(), names=(), relative_is_input=False):
        self.temp = os.path.normcase(os.path.abspath(temp))
        self.real_temp = os.path.normcase(os.path.realpath(temp))
        self.root_name = os.path.basename(self.temp.rstrip('\\/'))
        self.paths = {form for p in paths if p for form in forms(p)}
        self.names = {os.path.normcase(n) for n in names if n}
        self.raw_names = [n for n in names if n]
        self.relative_is_input = relative_is_input
        self.kept_dirs = set()
        self.ancestors = set()
        self.bases = folders_up(os.path.abspath(os.getcwd()))  # where a relative path in an output may start
        self.leads = {}  # (a folder as printed, a name) -> does it lead to the input? (see leads_to_input)
        self._add_ancestors(os.getcwd())
        for p in paths:
            if p:
                self._add_ancestors(p)
        self._build_normalizers()

    def _add_ancestors(self, path):
        parts = os.path.abspath(path).replace('\\', '/').split('/')
        for part in parts:
            if part:
                self.ancestors.add(part.lower())

    def add_path(self, path):
        if path:
            self.paths |= forms(path)
            base = os.path.basename(path)
            self.names.add(os.path.normcase(base))
            if base not in self.raw_names:
                self.raw_names.append(base)
            parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
            if '.whittled' in parent.lower():
                self.kept_dirs.add(parent)
            self._add_ancestors(path)
            self.leads = {}
            self._build_normalizers()

    def _build_normalizers(self):
        """Compile regexes that strip this whittle's work/run folder prefixes (in absolute,
        relative, slash, backslash, and dotted module spellings) and map saved answer name
        spellings back to the original input's name."""
        roots = []
        for root in [self.temp, self.real_temp]:
            if root and root not in roots:
                roots.append(root)
        # 1. Exact absolute temp root (may hold spaces in user profile path), + optional run subdir
        abs_pats = []
        seg = r'[^/\\:\s"\'<>|()\[\]{}]+'
        kept = (r'(?:(?:' + '|'.join(re.escape(d) for d in sorted(self.kept_dirs, key=len,
                reverse=True)) + r')[/\\]+)?') if self.kept_dirs else ''
        for root in roots:
            parts = [re.escape(p) for p in re.split(r'[\\/]+', root.rstrip('\\/')) if p]
            if not parts:
                continue
            # a POSIX root may also be reached by climbing from the working folder (`../../../tmp/whittle-x/...`,
            # how pytest names a test file outside its rootdir): the climb goes with the folder. Its slashes start only
            # where a run of them begins: tried inside the run as well, 64 KB of slashes took 12 s on Linux, whose work
            # folder starts with / (a later start can only fail where the run's start failed). A climb counts at most
            # 33 levels, so one tried at every `..` of a long run of `../` stays linear too
            lead = r'(?:(?:\.\.[/\\]+){0,32}\.\.)?(?<![/\\])[/\\]+' if root.startswith(('/', '\\')) else ''
            esc = lead + r'[/\\]+'.join(parts)
            # a URL's spelling too (`file:///C:/...`, `file:///tmp/...`): its scheme goes with the folder
            abs_pats.append(rf'(?:\bfile:/*(?=[/\\]|[A-Za-z]:))?{esc}[/\\]+(?:{seg}[/\\]+)?{kept}')
        self._abs_re = re.compile('|'.join(abs_pats), re.I) if abs_pats else None
        # 2. Relative or short/aliased path containing our work root basename + run subdir
        rnames = sorted({os.path.basename(r.rstrip('\\/')) for r in roots if r}, key=len,
                        reverse=True)
        rnames = [r for r in rnames if r]
        rel_pats, dot_pats = [], []
        for rn in rnames:
            ern = re.escape(rn)
            rel_pats.append(
                # a run of slashes or `./` starts a prefix only where it begins: tried inside the run as well, 16,000
                # slashes took 6 s (a later start can only fail where the run's start failed)
                rf'(?:[A-Za-z]:[/\\]+|file://+|(?<![./\\])[/\\]+|(?<![./\\])(?:\.\.?[/\\]+)+|'
                # a word's folders: runs of other characters, each closed by its slashes (one way to split them; `[^..]+[/]+`
                # with the slash in both split a run of slashes in n^2 ways)
                rf'(?<![^\s:"\'<>|()\[\]{{}}])(?:[/\\]*(?:[^\s:"\'<>|()\[\]{{}}/\\]+[/\\]+)+))?{ern}[/\\]+{seg}[/\\]+{kept}'
            )
            r_alts = {ern, re.escape(rn.replace('-', '_'))}
            kept_dot = (r'(?:(?:' + '|'.join(re.escape(d) for d in sorted(self.kept_dirs, key=len,
                        reverse=True)) + r')\.)?') if self.kept_dirs else ''
            for alt in sorted(r_alts, key=len, reverse=True):
                dot_pats.append(
                    rf'(?:(?<![^\s:"\'<>|()\[\]{{}}/\\])[^\s:"\'<>|()\[\]{{}}/\\]*\.)?{alt}\.[^.\s:"\'<>|()\[\]{{}}/\\]+\.'
                    rf'{kept_dot}'
                )
        self._rel_re = re.compile('|'.join(rel_pats), re.I) if rel_pats else None
        self._dot_re = re.compile('|'.join(dot_pats), re.I) if dot_pats else None
        # 3. Saved answer name spellings -> original input name (pylint's `Module prog.whittled` is `Module prog`)
        origs = [n for n in self.raw_names if '.whittled' not in n.lower()]
        saveds = [n for n in self.raw_names if '.whittled' in n.lower()]
        pairs = []  # (pattern_str, replacement, is_stem)
        for saved in saveds:
            guess = re.sub(r'\.whittled(?=\.[^.]+$|$)', '', saved, flags=re.I)
            orig = next((o for o in origs if o.lower() == guess.lower()),
                        origs[0] if origs else guess)
            if saved.lower() == orig.lower():
                continue
            pairs.append((saved, orig, False))
            s_stem, s_ext = os.path.splitext(saved)
            o_stem, _ = os.path.splitext(orig)
            if o_stem and s_stem and s_stem.lower() != o_stem.lower():
                # kept-name dotted module `prog.whittled.prog` -> `prog`
                pairs.append((f'{s_stem}.{o_stem}', o_stem, True))
                pairs.append((s_stem, o_stem, True))
                if '.whittled' in s_stem.lower():
                    under = re.sub(r'\.whittled', '_whittled', s_stem, flags=re.I)
                    pairs.append((under, o_stem, True))
        # Longest patterns first so `prog.whittled.py` matches before `prog.whittled`
        seen_pat = set()
        self._saved_subs = []
        for d in sorted(self.kept_dirs, key=len, reverse=True):
            for o in origs:
                pat = re.compile(rf'(?<![\w-]){re.escape(d)}[/\\]+(?={re.escape(o)}(?![\w.-]))',
                                 re.I)
                self._saved_subs.append((pat, ''))
        for pat, repl, is_stem in sorted(pairs, key=lambda x: len(x[0]), reverse=True):
            key = pat.lower()
            if key in seen_pat:
                continue
            seen_pat.add(key)
            right = r'(?![\w.-]|[\\/])' if is_stem else r'(?![\w.-])'
            self._saved_subs.append((re.compile(rf'(?<![\w-]){re.escape(pat)}{right}', re.I),
                                     repl))
        # 4. The folder in front of the input's own name, where that folder leads to the input: the original runs
        # where it is (`File "C:\proj\stats.py"`, `tests\test_x.py:13:`, `tests/test_x.py::test_a`), a copy runs in
        # the work folder, whose path the steps above took out (`File "stats.py"`); one failure, read one way. A
        # folder that leads elsewhere stays (`pkg_b/test_x.py` is another file of the same name). First the input's
        # own folders as they are (a blank in them too: `C:\Users\Jo Smith\...`), then any other spelling, relative
        # to where whittle runs or a folder above it, checked against the input's paths (leads_to_input).
        flags = re.I if os.name == 'nt' else 0
        names = '|'.join(re.escape(n) for n in sorted(set(self.raw_names), key=len, reverse=True))
        start = r'(?<![^\s"\'`(\[<>=,;])'
        own = []
        for path in sorted(self.paths, key=len, reverse=True):
            parts = [re.escape(p) for p in re.split(r'[\\/]+', os.path.dirname(path)) if p]
            if parts:
                lead = r'[/\\]+' if path.startswith(('/', '\\')) else ''
                own.append(lead + r'[/\\]+'.join(parts))
        # a URL's scheme takes its slashes only before a drive (`file:///C:/...`); before a POSIX folder they are the
        # folder's (`file:///srv/...`): split between the two, `file:` and 64 KB of slashes took 2.6 s
        self._own_folder_re = re.compile(
            rf'{start}(?:file:(?:/*(?=[A-Za-z]:)|(?=[/\\])))?(?:{"|".join(own)})[/\\]+(?=(?:{names})(?![\w.-]))',
            flags) if own and names else None
        self._folder_re = re.compile(
            rf'{start}((?:file:)?(?:[A-Za-z]:)?(?:{FOLDER_PART})+)({names})(?![\w.-])', flags) if names else None
        # a pytest test id whose file part pytest wrote with `::` for each folder (GitHub's Windows runner:
        # `::::Users::runneradmin::...::whittle-x::3380::test_x.py::test_a`): its last segment that is the input's
        # name ends the file part
        self._id_re = re.compile(rf'{start}((?:[^\s"\'():]*::)+)({names})(?=::[^\s:])', flags) if names else None
        # the one name a single input has (not a tree, nor two files of other names), for pytest's empty file part
        bare = {os.path.normcase(n) for n in self.raw_names if not WHITTLED.search(n)}
        self.only_name = None if self.relative_is_input or len(bare) != 1 else next(
            n for n in self.raw_names if not WHITTLED.search(n))

    def leads_to_input(self, folder, name):
        """Does `folder` as an output printed it (`tests/`, `..\\proj\\`, `C:/proj/`, `file:///srv/app/`), with
        `name` after it, name the input, or whittle's work folder (which holds only copies of it)?"""
        key = (folder, name)
        found = self.leads.get(key)
        if found is None:
            parts = [p for p in re.split(r'[\\/]+', folder) if p]
            scheme = re.match(r'file:/*', folder)
            if scheme:
                rest = folder[scheme.end():]
                folder = rest if re.match(r'[A-Za-z]:', rest) else '/' + rest
            whole = folder + name
            tries = [whole] if os.path.isabs(whole) or ABSOLUTE.match(whole) else \
                [os.path.join(base, whole) for base in self.bases]
            found = bool(self.root_name) and any(p.lower() == self.root_name.lower() for p in parts) \
                or any(os.path.normcase(os.path.abspath(t)) in self.paths for t in tries)
            if len(self.leads) >= 4096:
                self.leads.clear()
            self.leads[key] = found
        return found

    def _input_folder(self, match):
        return match[2] if self.leads_to_input(match[1], match[2]) else match[0]

    def _input_test_id(self, match):
        return match[2] if self.leads_to_input(match[1].replace('::', '/'), match[2]) else match[0]

    def normalize(self, text):
        """Rewrite whittle's own work/run folder paths to the input's place and saved answer
        spellings (with/without extension, dotted, quoted, class stem, lower-cased) to the
        original name, without touching real folders or genuinely different module/file names."""
        if not text:
            return text
        if self._abs_re is not None:
            text = self._abs_re.sub('', text)
        if self._rel_re is not None:
            text = self._rel_re.sub('', text)
        if self._dot_re is not None:
            text = self._dot_re.sub('', text)
        for pattern, repl in self._saved_subs:
            text = pattern.sub(lambda m, r=repl: _match_case(m.group(0), r), text)
        if self._own_folder_re is not None:
            text = self._own_folder_re.sub('', text)
        if self._folder_re is not None:
            text = self._folder_re.sub(self._input_folder, text)
        if '::' in text:
            if self._id_re is not None:
                text = self._id_re.sub(self._input_test_id, text)
            if self.only_name:
                text = EMPTY_FILE_PART.sub(lambda m: (m[1] or '') + self.only_name, text)
        return text

    def is_input(self, file_path):
        if not file_path:
            return True
        path = file_path.strip()
        if not path or path.startswith('<') or path in ('[eval]', '(file)', '(eval)', '-e', 'stdin'):
            return True
        if self.root_name:
            parts = path.replace('\\', '/').split('/')
            if any(p.lower() == self.root_name.lower() for p in parts):
                return True
        is_abs = os.path.isabs(path) or bool(ABSOLUTE.match(path))
        if self.relative_is_input and not is_abs:
            return True
        norm = os.path.normcase(os.path.abspath(path)) if is_abs else None
        if norm:
            for root in (self.temp, self.real_temp):
                try:
                    if os.path.commonpath([root, norm]) == root:
                        return True
                except ValueError:
                    pass
            if norm in self.paths:
                return True
        base = os.path.normcase(os.path.basename(path.replace('\\', '/')))
        if base in self.names and (not is_abs or (norm and norm in self.paths)):
            return True
        return False


def work_folder_error(text, inputs=None):
    """If `text` reports a failure about a whittle work folder (another whittle's vanished folder,
    or this whittle's own work/run folder itself — never a normal candidate file inside it or an
    ancestor folder of the user's input), return that folder's name; else None."""
    if not text:
        return None
    clean = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    own = (inputs.root_name or '').lower() if inputs is not None else ''
    ancestors = inputs.ancestors if inputs is not None else set()
    extra = re.compile(rf'(?<![\w.-]){re.escape(own)}(?![\w.-])', re.I) \
        if own and not WHITTLE_DIR.fullmatch(own) else None
    for line in clean.split('\n'):
        if not WORK_ERR_LINE.search(line):
            continue
        for pat in (WHITTLE_DIR, extra):
            if pat is None:
                continue
            for m in pat.finditer(line):
                name = m.group(0)
                low = name.lower()
                if low != own:
                    if low not in ancestors:
                        return name
                elif WORK_DIR_END.match(line[m.end():]):
                    return name
    return None


def base_of(file_path):
    """Display filename for a stack frame location (basename only, so directory changes never split a failure)."""
    return os.path.basename(file_path.strip().replace('\\', '/')) or file_path.strip()
