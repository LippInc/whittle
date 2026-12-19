"""Rounds: each regroups what the last round kept into (units, removable?) groups, finer each time, so a whole
block can go in one step before single lines are tried."""
import collections
import re

from .text import indent


CLOSER = re.compile(rb'[)\]}][)\]},;]*')  # a line of closers alone (`}`, `},`, `});`): it ends a block


def each(units):
    """A round in which every unit is a removable group of its own."""
    return [([unit], True) for unit in units]


def blocks(units, level, line=lambda unit: unit):
    """Groups of `units` (lines, or diff edits with `line` giving each one's line) where each multi-line block at
    this indentation level is one removable piece.

    Grammar-free hierarchical delta debugging: a block is a line, every deeper-indented line after it, and a closing
    line at its own indent that starts with ) ] or } (JSON, C and JS close that way; Python and YAML do not; so
    `} else {` keeps an if and its else together). A closing line of closers alone (`}`, `},`) ends the block, so in
    a JSON array whose items are not indented the last item does not take the array's `]`. A `{` alone on the next
    line belongs to the block too (C in the Allman or GNU style), unless the line before it ends open or complete
    (`[`, `(`, `,`, `;`). Removing a block removes its whole subtree, so a 300-line function or JSON object goes in one
    step and the input stays well-formed far more often than when lines are cut at random. Works on any indented
    text, no parser needed. Single lines are left to the line pass. Diffs use it too, so an added `if` and its body
    can go in one step (without it, the README's pytest regression, issue 15412, kept `if ...:` `raise TypeError(`
    `)` skeletons: each line alone was needed).
    """
    lines = [line(unit) for unit in units]
    groups = []
    i = 0
    while i < len(lines):
        j = i + 1
        if indent(lines[i]) == level and lines[i].lstrip()[:1] not in b')]}':
            if (j < len(lines) and indent(lines[j]) == level and lines[j].lstrip()[:1] == b'{'
                    and lines[i].rstrip()[-1:] not in b'[{(,;'):
                j += 1  # a brace alone on the next line opens this line's body
            while j < len(lines) and (indent(lines[j]) is None or indent(lines[j]) > level
                                      or indent(lines[j]) == level and lines[j].lstrip()[:1] in b')]}'):
                j += 1
                if indent(lines[j - 1]) == level and CLOSER.fullmatch(lines[j - 1].strip()):
                    break  # its own closing line ends it; `} else {` goes on
        groups.append((units[i:j], j - i > 1))
        i = j
    return groups


def nested(units, line=lambda unit: unit):
    """One round per indentation level found in `units`, shallow to deep: the block rounds of shrink and diff."""
    levels = sorted({indent(line(unit)) for unit in units} - {None})
    return [lambda kept, level=level: blocks(kept, level, line) for level in levels]


def bracket_spans(data):
    """Balanced `{...}`, `[...]`, `(...)` spans in `data` (bytes), grouped by nesting depth, skipping brackets inside
    quoted strings (`"..."`, `'...'` with `\\` escapes; reset on newline). Returns `{depth: [(start, end), ...]}`."""
    pairs = {ord('{'): ord('}'), ord('['): ord(']'), ord('('): ord(')')}
    closers, stack, spans = set(pairs.values()), [], collections.defaultdict(list)
    quote, escape = 0, False
    for i, b in enumerate(data):
        if quote:
            if escape:
                escape = False
            elif b == 92:
                escape = True
            elif b == quote or b == 10:
                quote = 0
        elif b in (34, 39):
            quote = b
        elif b in pairs:
            stack.append((i, pairs[b]))
        elif b in closers and stack and stack[-1][1] == b:
            start, _ = stack.pop()
            spans[len(stack)].append((start, i + 1))
    return spans


def bracket_rounds(data):
    """One round per nesting depth holding removable balanced spans (strictly inside `data`, at least 2 spans or a
    span of 16+ bytes, capped at 12 depths), shallow to deep: lets single-line JSON/code shrink in O(log n) runs."""
    if not any(c in data for c in b'{[('):
        return []
    spans = bracket_spans(data)
    depths = [d for d in sorted(spans)
              if any((s > 0 or e < len(data)) and e - s > 2 for s, e in spans[d])
              and (len(spans[d]) >= 2 or max(e - s for s, e in spans[d]) >= 16)][:12]

    def group(kept, depth):
        raw = b''.join(kept)
        mine = [(s, e) for s, e in bracket_spans(raw).get(depth, ()) if (s > 0 or e < len(raw)) and e - s > 2]
        if not mine:
            return [(kept, False)]
        groups, pos = [], 0
        for s, e in mine:
            if s > pos:
                groups.append(([raw[pos:s]], False))
            groups.append(([raw[s:e]], True))
            pos = e
        if pos < len(raw):
            groups.append(([raw[pos:]], False))
        return groups

    return [lambda kept, d=d: group(kept, d) for d in depths]
