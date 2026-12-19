"""The edits between GOOD and BAD, a candidate built from some of them, and the answer shown as a diff."""
import collections
import difflib
import itertools


PRECISE_DIFF = 2_000  # lines: up to this, files are diffed line for line; past it, difflib leaves lines that recur
#                       all over (blank lines, `},`) out of its search for anchors, which matched every pair of them:
#                       two 160,000-line JSON files took minutes, now 0.13 s, with the same two edits found


def plan(good, bad):
    """Slots (one per changed file: old path, new path, whole-file?) and the edits of each slot.

    Text files get one edit per changed block of lines; added, deleted and binary files get one whole-file edit.
    A deleted and an added text file that are at least 50 % alike are a rename (git's own rule): one 'move' edit
    plus line edits against the old content, so the culprit lines can be found without dragging in the rename and
    every import that follows it. An edit is (slot, kind, first line, end line, new lines, where the new lines start
    in BAD): positions count from 0 in GOOD's file, except the last, which is only for showing the answer.
    """
    def is_text(data):
        return data is not None and b'\0' not in data[:8192]  # a NUL byte early on means binary

    def likeness(a, b):
        """How alike two files are, given as counts of their lines: the share of lines they have in common, in any
        order, as git counts it. Counting lines, not diffing each pair, keeps a folder rename quick: 50 files of 300
        lines took 67 s as one diff per pair (measured 2026-12-19)."""
        return 2 * sum((a & b).values()) / max(1, sum(a.values()) + sum(b.values()))

    gone = [p for p in sorted(good) if p not in bad]
    pairs = [(p, p) for p in sorted(good) if p in bad and good[p] != bad[p]]
    lines_of = {p: collections.Counter(good[p].splitlines()) for p in gone if is_text(good[p])}
    for path in sorted(set(bad) - set(good)):
        old = next((g for g in gone if good[g] == bad[path]), None)  # moved as it was: no need to score the rest
        if old is None and is_text(bad[path]):  # else: the file it came from, if one is at least half alike
            new = collections.Counter(bad[path].splitlines())
            scores = {g: likeness(lines_of[g], new) for g in gone if g in lines_of}
            old = max((g for g in scores if scores[g] >= 0.5), key=scores.get, default=None)
        pairs.append((old, path))
        gone = [g for g in gone if g != old]
    slots = []
    for old, new in pairs + [(p, None) for p in gone]:
        whole = not (is_text(good.get(old)) and is_text(bad.get(new)))  # added, deleted or binary
        slots.append((old, new, whole))

    def edits(s, old, new, whole):
        if whole:
            return [(s, 'whole', 0, 0, (), 0)]
        found = []
        if old != new:
            found.append((s, 'move', 0, 0, (), 0))
        before = good[old].splitlines(True)
        after = bad[new].splitlines(True)
        long = min(len(before), len(after)) > PRECISE_DIFF
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=long).get_opcodes():
            if tag != 'equal':
                found.append((s, 'lines', i1, i2, tuple(after[j1:j2]), j1))
        return found

    return slots, [edits(s, *slot) for s, slot in enumerate(slots)]


def refine(edit):
    """Split a block edit into single-line edits, so the answer is 1-minimal line by line (pytest #15412: the 15 lines
    of one new method, out of 186 one-line changes in its commit). Equal-sized blocks pair old and new line by line;
    others delete and insert. Each piece keeps its line's place in BAD, for showing the answer."""
    s, kind, i1, i2, new, at = edit
    if kind != 'lines':  # a rename or a whole-file change cannot be split
        return [edit]
    if len(new) == i2 - i1:  # replaced line by line (a one-line edit comes back as it was)
        return [(s, kind, i1 + k, i1 + k + 1, (line,), at + k) for k, line in enumerate(new)]
    gone = [(s, kind, j, j + 1, (), at) for j in range(i1, i2)]
    return gone + [(s, kind, i2, i2, (line,), at + k) for k, line in enumerate(new)]


def coarse(partition):
    """A diff round whose groups are the parts of `partition` (a file's edits, or one block's), as far as kept."""
    def regroup(kept):
        kept = set(kept)
        groups = []
        for part in partition:
            left = [edit for edit in part if edit in kept]
            if left:
                groups.append((left, True))
        return groups
    return regroup


def materialize(slots, chosen, good, bad):
    """The files of one candidate: every changed slot written as GOOD plus the chosen edits (None = absent)."""
    files = {}
    for s, (old, new, whole) in enumerate(slots):
        # this slot's edits in GOOD's line order; lines inserted at one place keep their order in BAD
        mine = sorted((e for e in chosen if e[0] == s), key=lambda e: (e[2], e[3], e[5]))
        for path in (old, new):
            if path:
                files[path] = None  # absent, unless written below
        if whole:
            if mine and new:  # BAD's version, unless BAD deleted the file
                files[new] = bad[new]
            elif not mine and old:  # GOOD's version, unless the file is new in BAD
                files[old] = good[old]
            continue
        lines = good[old].splitlines(True)
        out = []
        pos = 0  # how far into GOOD's lines the candidate has got
        for _, kind, i1, i2, added, _ in mine:
            if kind == 'lines':
                out += lines[pos:i1] + list(added)
                pos = max(pos, i2)
        moved = any(e[1] == 'move' for e in mine)
        files[new if moved else old] = b''.join(out + lines[pos:])
    return files


def clashes(good, bad, fold):
    """Pairs of paths that no one tree can hold together: a file in one tree that is a folder in the other (GOOD's
    file conf, BAD's conf/main.ini), and, where `fold` says the file system ignores case, two names that differ only
    in case (GOOD's notes.txt, BAD's NOTES.txt). Almost always none."""
    paths = sorted(set(good) | set(bad))
    named = collections.defaultdict(list)  # a name as the file system reads it -> the paths that have it
    for path in paths:
        named[fold(path)].append(path)
    folders = set()
    for name in named:
        folder = name.rpartition('/')[0]
        while folder and folder not in folders:
            folders.add(folder)
            folder = folder.rpartition('/')[0]
    pairs = [pair for same in named.values() for pair in itertools.combinations(same, 2)]
    for name in named.keys() & folders:
        pairs += [(path, inside) for path in named[name] for inside in paths if fold(inside).startswith(name + '/')]
    return pairs


def unbuildable(files, good, pairs):
    """Would this candidate hold both paths of a clashing pair (GOOD's conf kept, BAD's conf/main.ini added)? No tree
    can, so it counts as not failing without a run: ddmin's 'unresolved' outcome. The answer is then 1-minimal among
    the candidates that can be built (here: conf/main.ini added AND conf deleted)."""
    def present(path):
        return files[path] is not None if path in files else path in good
    return any(present(one) and present(other) for one, other in pairs)


def describe(edit, slots, good, before=None):
    """One edit as a person reads a diff: where in BAD, what went, what came. An edit that goes on where `before`
    (the one shown just above it) ended gets no heading of its own, so neighbouring lines read as one hunk."""
    s, kind, i1, i2, new, at = edit
    old, path, _ = slots[s]
    if kind == 'move' or (kind == 'whole' and old and path and old != path):  # a binary file is paired only unchanged
        return f'  {old} -> {path} (renamed)\n'
    if kind == 'whole':
        if not old:
            change = 'added'
        elif not path:
            change = 'deleted'
        else:
            change = 'binary content changed'
        return f'  {path or old}: {change}\n'

    def show(lines, sign, exact):
        texts = (line.decode('utf-8', 'replace') for line in lines)
        return ''.join(f'    {sign} {repr(text) if exact else text.rstrip()}\n' for text in texts)

    if before and before[:2] == (s, kind) and before[3] == i1:  # goes on where the edit above ended
        where = ''
    else:
        where = f'  {path}:{at + 1}\n'
    gone = good[old].splitlines(True)[i1:i2]
    # only line ends or trailing blanks differ (CRLF for LF, a final newline): quoted, or - and + would read the same
    exact = [line.rstrip() for line in gone] == [line.rstrip() for line in new]
    return where + show(gone, '-', exact) + show(new, '+', exact)
