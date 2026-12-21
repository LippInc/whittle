"""The edits between GOOD and BAD, a candidate built from some of them, and the answer shown as a diff."""
import collections
import difflib
import itertools
from typing import NamedTuple


# lines: up to this, files are diffed line for line; past it, difflib leaves lines that recur all over (blank lines,
# `},`) out of its search for anchors, which matched every pair of them: two 160,000-line JSON files took minutes, now
# 0.13 s, with the same two edits found
PRECISE_DIFF = 2_000


class Slot(NamedTuple):
    """One changed file: its path in GOOD and in BAD (None where it is absent; two paths for a rename), and whether
    it changes as a whole (added, deleted or binary) rather than line by line."""
    old: str
    new: str
    whole_file: bool


class Edit(NamedTuple):
    """One change in a slot: `kind` 'lines' replaces GOOD's lines [start, end) with `added` (counting from 0 in
    GOOD's file); 'move' is a rename; 'mode' is a permission change; 'whole' the whole file. `at`: where the added
    lines start in BAD, only to show the answer."""
    slot: int
    kind: str
    start: int
    end: int
    added: tuple
    at: int


def plan(good, bad, good_modes=None, bad_modes=None):
    """The Slots (one per changed file) and the Edits of each slot.

    Text files get one edit per changed block of lines; added, deleted and binary files get one whole-file edit.
    A file whose permission bits differ between GOOD and BAD (on Linux and macOS) also gets a 'mode' edit so mode
    changes can be isolated and shown without dropping them. A deleted and an added text file that are at least 50 %
    alike are a rename (git's own rule): one 'move' edit plus line edits against the old content, so the culprit lines
    can be found without dragging in the rename and every import that follows it.
    """
    good_modes = good_modes or {}
    bad_modes = bad_modes or {}

    def mode_differs(old, new):
        return old in good_modes and new in bad_modes and good_modes[old] != bad_modes[new]

    def is_text(data):
        return data is not None and b'\0' not in data[:8192]  # a NUL byte early on means binary

    def likeness(a, b):
        """How alike two files are, given as counts of their lines: the share of lines they have in common, in any
        order, as git counts it. Counting lines, not diffing each pair, keeps a folder rename quick: 50 files of 300
        lines took 67 s as one diff per pair (measured 2026-12-19)."""
        return 2 * sum((a & b).values()) / max(1, sum(a.values()) + sum(b.values()))

    gone = [p for p in sorted(good) if p not in bad]
    pairs = [(p, p) for p in sorted(good) if p in bad and (good[p] != bad[p] or mode_differs(p, p))]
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
        slots.append(Slot(old, new, not (is_text(good.get(old)) and is_text(bad.get(new)))))

    def edits(number, slot):
        if slot.whole_file:
            slot_edits = []
            if slot.old != slot.new or good.get(slot.old) != bad.get(slot.new):
                slot_edits.append(Edit(number, 'whole', 0, 0, (), 0))
            if mode_differs(slot.old, slot.new):
                slot_edits.append(Edit(number, 'mode', 0, 0, (), 0))
            return slot_edits
        slot_edits = []
        if slot.old != slot.new:
            slot_edits.append(Edit(number, 'move', 0, 0, (), 0))
        if mode_differs(slot.old, slot.new):
            slot_edits.append(Edit(number, 'mode', 0, 0, (), 0))
        before = good[slot.old].splitlines(True)
        after = bad[slot.new].splitlines(True)
        if before != after:
            long = min(len(before), len(after)) > PRECISE_DIFF
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=long).get_opcodes():
                if tag != 'equal':
                    slot_edits.append(Edit(number, 'lines', i1, i2, tuple(after[j1:j2]), j1))
        return slot_edits

    return slots, [edits(number, slot) for number, slot in enumerate(slots)]


def _line_similarity(old_line, new_line):
    """How well two lines in a replacement hunk pair as an in-place edit (0.0 to 1.0): matching
    config/JSON keys before `:` or `=` score high even when the value changed completely."""
    a, b = old_line.strip(), new_line.strip()
    if not a or not b:
        return 0.0
    for sep in (b':', b'='):
        if sep in a and sep in b:
            ka, kb = a.split(sep, 1)[0].strip(), b.split(sep, 1)[0].strip()
            if len(ka) >= 2 and ka == kb:
                return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


# what the best pairing of old_lines[i:] with new_lines[j:] does first (see _pair_lines)
SKIP_OLD, SKIP_NEW, PAIR = 1, 2, 3  # leave old line i unpaired; leave new line j unpaired; pair the two


def _pair_lines(old_lines, new_lines):
    """Order-preserving maximum-score pairing [(old_idx, new_idx), ...] of similar lines."""
    m, n = len(old_lines), len(new_lines)
    if m * n > 2500:
        return []
    # best_score[i][j]: the highest total similarity of a pairing of old_lines[i:] with new_lines[j:];
    # first_step[i][j]: what that pairing does first
    best_score = [[0.0] * (n + 1) for _ in range(m + 1)]
    first_step = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            best, step = best_score[i + 1][j], SKIP_OLD
            if best_score[i][j + 1] > best:
                best, step = best_score[i][j + 1], SKIP_NEW
            sim = _line_similarity(old_lines[i], new_lines[j])
            if sim >= 0.45 and sim + best_score[i + 1][j + 1] > best:
                best, step = sim + best_score[i + 1][j + 1], PAIR
            best_score[i][j], first_step[i][j] = best, step
    pairs, i, j = [], 0, 0
    while i < m and j < n:
        if first_step[i][j] == PAIR:
            pairs.append((i, j))
            i += 1
            j += 1
        elif first_step[i][j] == SKIP_OLD:
            i += 1
        else:
            j += 1
    return pairs


def refine(edit, before=None):
    """Split a block edit into single-line edits, so the answer is 1-minimal line by line (the README's pytest
    regression, issue 15412: the 15 lines of one new method, out of 186 one-line changes in its commit). Equal-sized
    blocks pair old and new line by line; unequal blocks pair similar lines in order when `before`
    (GOOD's lines) is given, so adding one line to a JSON object does not turn every earlier line's
    edit into a delete plus a bottom insert. Each piece keeps its line's place in BAD."""
    slot, kind, start, end, added, at = edit
    if kind != 'lines':  # a rename or a whole-file change cannot be split
        return [edit]
    if len(added) == end - start:  # replaced line by line (a one-line edit comes back as it was)
        return [Edit(slot, kind, start + k, start + k + 1, (line,), at + k) for k, line in enumerate(added)]
    if before is not None and end > start and added:
        pairs = _pair_lines(before[start:end], added)
        if pairs:
            # old_at, new_at: a paired line's place in the block's old and new lines; next_old, next_new: the first
            # line on each side not yet given an edit. Lines between two pairs go (old) or come (new) one by one.
            out, next_old, next_new = [], 0, 0
            for old_at, new_at in pairs:
                for k in range(next_old, old_at):
                    out.append(Edit(slot, kind, start + k, start + k + 1, (), at + next_new))
                for k in range(next_new, new_at):
                    out.append(Edit(slot, kind, start + old_at, start + old_at, (added[k],), at + k))
                out.append(Edit(slot, kind, start + old_at, start + old_at + 1, (added[new_at],), at + new_at))
                next_old, next_new = old_at + 1, new_at + 1
            for k in range(next_old, end - start):
                out.append(Edit(slot, kind, start + k, start + k + 1, (), at + next_new))
            for k in range(next_new, len(added)):
                out.append(Edit(slot, kind, end, end, (added[k],), at + k))
            return out
    gone = [Edit(slot, kind, j, j + 1, (), at) for j in range(start, end)]
    return gone + [Edit(slot, kind, end, end, (line,), at + k) for k, line in enumerate(added)]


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
    for number, (old, new, whole_file) in enumerate(slots):
        # this slot's edits in GOOD's line order; lines inserted at one place keep their order in BAD
        mine = sorted((edit for edit in chosen if edit.slot == number),
                      key=lambda edit: (edit.start, edit.end, edit.at))
        for path in (old, new):
            if path:
                files[path] = None  # absent, unless written below
        if whole_file:
            has_whole = any(edit.kind == 'whole' for edit in mine)
            if has_whole and new:  # BAD's version, unless BAD deleted the file
                files[new] = bad[new]
            elif not has_whole and old:  # GOOD's version, unless the file is new in BAD
                files[old] = good[old]
            continue
        lines = good[old].splitlines(True)
        out = []
        pos = 0  # how far into GOOD's lines the candidate has got
        for edit in mine:
            if edit.kind == 'lines':
                out += lines[pos:edit.start] + list(edit.added)
                pos = max(pos, edit.end)
        moved = any(edit.kind == 'move' for edit in mine)
        files[new if moved else old] = b''.join(out + lines[pos:])
    return files


def materialize_modes(slots, chosen, good_modes, bad_modes):
    """The permission bits of one candidate ({relative path: mode}), starting from GOOD's modes, or None when no
    modes were recorded (Windows)."""
    if not good_modes and not bad_modes:
        return None
    modes = dict(good_modes)
    for number, (old, new, whole_file) in enumerate(slots):
        mine = [edit for edit in chosen if edit.slot == number]
        if whole_file:
            has_whole = any(edit.kind == 'whole' for edit in mine)
            has_mode = any(edit.kind == 'mode' for edit in mine)
            if old:
                modes.pop(old, None)
            if has_whole and new:
                if new in bad_modes:
                    modes[new] = bad_modes[new] if (has_mode or old not in good_modes) else good_modes[old]
            elif not has_whole and old:
                if old in good_modes:
                    modes[old] = bad_modes[new] if (has_mode and new in bad_modes) else good_modes[old]
            continue
        moved = any(edit.kind == 'move' for edit in mine)
        has_mode = any(edit.kind == 'mode' for edit in mine)
        path = new if moved else old
        if moved and old != new:
            modes.pop(old, None)
        if has_mode and new in bad_modes:
            modes[path] = bad_modes[new]
        elif old in good_modes:
            modes[path] = good_modes[old]
    return modes


def clashes(good, bad, fold):
    """Pairs of paths that no one tree can hold together: a file in one tree that is a folder in the other (GOOD's
    file conf, BAD's conf/main.ini), and, where `fold` says the file system ignores case, two names that differ only
    in case (GOOD's notes.txt, BAD's NOTES.txt). Almost always none."""
    paths = sorted(set(good) | set(bad))
    by_name = collections.defaultdict(list)  # a name as the file system reads it -> the paths that have it
    for path in paths:
        by_name[fold(path)].append(path)
    folders = set()
    for name in by_name:
        folder = name.rpartition('/')[0]
        while folder and folder not in folders:
            folders.add(folder)
            folder = folder.rpartition('/')[0]
    pairs = [pair for group in by_name.values() for pair in itertools.combinations(group, 2)]
    for name in by_name.keys() & folders:
        pairs += [(path, inside) for path in by_name[name] for inside in paths if fold(inside).startswith(name + '/')]
    return pairs


def unbuildable(files, good, pairs):
    """Would this candidate hold both paths of a clashing pair (GOOD's conf kept, BAD's conf/main.ini added)? No tree
    can, so it counts as not failing without a run: ddmin's 'unresolved' outcome. The answer is then 1-minimal among
    the candidates that can be built (here: conf/main.ini added AND conf deleted)."""
    def present(path):
        return files[path] is not None if path in files else path in good
    return any(present(one) and present(other) for one, other in pairs)


def describe(edit, slots, good, before=None, good_modes=None, bad_modes=None):
    """One edit as a person reads a diff: where in BAD, what went, what came. An edit that goes on where `before`
    (the one shown just above it) ended gets no heading of its own, so neighbouring lines read as one hunk."""
    slot, kind, start, end, added, at = edit
    old, path, _ = slots[slot]
    if kind == 'mode':
        return f'  {path}: {good_modes[old]:03o} in GOOD, {bad_modes[path]:03o} in BAD\n'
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

    if before and (before.slot, before.kind) == (slot, kind) and before.end == start:  # goes on from the edit above
        where = ''
    else:
        where = f'  {path}:{at + 1}\n'
    gone = good[old].splitlines(True)[start:end]
    # only line ends or trailing blanks differ (CRLF for LF, a final newline): quoted, or - and + would read the same
    exact = [line.rstrip() for line in gone] == [line.rstrip() for line in added]
    return where + show(gone, '-', exact) + show(added, '+', exact)
