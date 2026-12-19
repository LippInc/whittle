#!/usr/bin/env python3
"""whittle: find the smallest thing that still breaks it.

Give whittle something that fails, plus the command that shows the failure. It hands back the smallest piece that
still fails *the same way*, and checks the answer both ways:

    whittle shrink crash.json -- python3 parse.py {}        the few bytes of a big input that still crash a program
    whittle diff good.toml bad.toml -- app --config {}      the changed lines of a config that break it
    whittle diff good.env bad.env --env -- pytest -x         the environment variable that breaks it
    whittle diff v1.4 v1.5 -- python3 -m pytest tests/x.py   the changed lines of the code that break the tests
    whittle check --runs 20 -- pytest -x                     whether a failure is stable, and every way it fails

One algorithm does all of it: delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating Failure-Inducing
Input", 2002). Each mode only turns its input into units and knows how to build a candidate from some of them;
running, fingerprinting, searching, caching and checking are shared. Standard library only, Python 3.9+.

The file reads top to bottom: running a command and naming its failure, the search, the shrink mode, the diff
modes, then the command line.
"""
import argparse
import array
import bisect
import codecs
import collections
import concurrent.futures
import contextlib
import difflib
import faulthandler
import functools
import hashlib
import itertools
import locale
import multiprocessing
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

if os.name == 'nt':
    NEW_GROUP = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    NEW_GROUP = {'start_new_session': True}

NAME = r'[A-Z]\w*(?:Error|Exception|Exit|Interrupt|Failure|Fault)'  # a usual exception name, looked for on any line
EXCEPTION = re.compile(rf'\b{NAME}\b')
SAID = re.compile(rf'(?:(?:^E\s+|^\*\*\s+\()(?:\w+\.)*(?P<any>[A-Z]\w*)|(?<![\w.])(?:\w+\.)*(?P<usual>{NAME}))'
                  r'(?:: |\) )(?P<said>.*\S)', re.M)  # `Name: message` in a line (PHP's `Uncaught X: ...`),
#   Elixir's `** (Name) message` (any name), and in pytest's `E   pkg.Name: message` lines a name of any form. The
#   message ends at the line's last non-blank (`.+?\s*$` rescanned the blanks at every step: 130,000 spaces took 80 s)
NAMED = re.compile(r'(?<![\w$.])(?:[\w$]+\.)*((?:(?<=\.)[a-z]|[A-Z_$])[\w$]*(?: \[[\w.-]+\])?):(?=\s|$)'
                   r'|^\*\*\s+\((?:[\w.]+\.)*([A-Z]\w*)\)(?=\s|$)')  # `pkg.Name [CODE]: ` or Elixir `** (Name)`
#   a name in lower case only after its module (`struct.error: ...`, not `Caused by: ...`)
PY_FRAME = re.compile(r'File "[^"]*", line \d+, in (\S+)')  # Python prints the innermost frame last
PY_FRAME_LOC = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
AT_FRAME = re.compile(r'^\s+at (?:async )?([\w.$<>]+)[ (]', re.M)  # JavaScript and Java print it first
AT_FRAME_LOC = re.compile(
    r'^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?([\w.$<>]+)(?: \[as [^\]]+\])? ?\(([^()\n]+?):(\d+)(?::\d+)?\)'
    r'|^\s+at (?:(?:async|new) )?(?:[\w.-]+/)?([\w.$<>]+)(?: \[as [^\]]+\])? ?\(([^():\n]+)\)'
    r'|^\s+at ([\w.$<>`+]+)(?:\([^)\n]*\))? in ([^\n]+):line (\d+)'
    r'|^\s+at ([^\s():\n][^()\n]*?):(\d+)(?::\d+)?\s*$',
    re.M,
)
ELIXIR_FRAME = r'(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+\S'
EX_FRAME = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?[^\s:()]+\.[A-Za-z]\w*:\d+:\s+([A-Z][\w.]*/\d+)', re.M)
EX_FRAME_LOC = re.compile(r'^\s+(?:\([^)\n]+\)\s+)?([^\s:()]+\.[A-Za-z]\w*):(\d+):\s+([A-Z][\w.]*/\d+|\(file\))', re.M)
RUBY_FRAME_LOC = re.compile(r'^\s*(?:from )?([^\s:\n][^:\n]*):(\d+):in [`\']([^\'\n]+)\'', re.M)
GO_FRAME_LOC = re.compile(r'^\t([^\s:\n][^:\n]*\.go):(\d+)', re.M)
RUST_PANIC_LOC = re.compile(r"^thread '[^']+'(?:\s+\(\d+\))? panicked at ([^\s:\n][^:\n]*):(\d+)(?::\d+)?:", re.M)
PYTEST_LOC = re.compile(r'^([^\s:\n][^:\n]*\.py):(\d+): (?:in (\S+)|[A-Z]\w*)', re.M)
FRAME_LINE = re.compile(rf'\s+(?:at (?:(?:async|new) )?[^\s()]+(?: \[as \S+\])? ?\(|at \S+:\d|from \S+:\d+:in |{ELIXIR_FRAME})')  # a
#   frame printed under its error (JavaScript, Java, C#: `at f (x.js:3:9)`, `at A.f(A.java:3)`, `at x.js:3:9`; Ruby:
#   `from x.rb:3:in`; Elixir: `balances.exs:8: Mod.fun/1`; not a source line `at = f(x)`)
BETWEEN_FRAMES = re.compile(r'\s+(?:\.\.\. |--- )')  # Java's `... 3 more`, Node's `... 5 lines matching ...`, C#'s
#   `--- End of inner exception ...`: part of a stack only right under a frame (a log's `  --- checking ---` is not)
CAUSE_MARK = re.compile(r'\s*(?:Caused by:|\[cause\]:|Suppressed:)')  # Java's and Node's causes, printed after the error
TRACEBACK = 'Traceback (most recent call last):'
CHAINED = re.compile(r'^(?:The above exception was the direct cause of the following exception|During handling of the '
                     r'above exception, another exception occurred):$', re.M)  # Python's line between two tracebacks
FAILED_TEST = re.compile(r'^(?:FAILED|ERROR|FAIL:|ERROR:)\s+(?!\()(\S+)', re.M)  # pytest and unittest summaries (not `FAILED (failures=...)`)
ERRORISH = re.compile(r'error|exception|panic|fatal|assert|abort|fail', re.I)
SUMMARY = re.compile(
    r'(?<![\d:.])\d+\s+(?:\w+\s+)?(?:error|fail|problem)'
    r'|(?:errors|failures|failed)\s*[=:]\s*\d'
    r'|^\s*error:\s+test failed\b'
    r'|^\s*(?:build|tests?|check|run|command|suite)\s+failed\b(?:\s+in\b|\s+with\b|\s*$)',
    re.I,
)  # a count of errors (`1 error generated.`, `Found 2 errors`) or runner summary (`error: test failed`), not a place (`21:1  error  eval ...`)
DIAGNOSTIC = re.compile(
    r'^(?:(?:(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?:\s+((?:fatal )?error(?:\[[\w-]+\])?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*:\d+(?::\d+)?\s+-\s+(error(?:\s+[\w-]+)?)'
    r'|(?:[A-Za-z]:[\\/])?[^\s:\r\n][^:\r\n]*\(\d+(?:,\d+)?\):\s+((?:fatal )?error(?:\s+[\w-]+)?)'
    r'|((?:fatal )?error(?:\[[\w-]+\])?)):'
    r'|\s+\d+:\d+\s+(error))\s+(\S(?:.*\S)?)',
    re.M,
)  # gcc, clang, mypy, javac (`file:line[:col]: [fatal ]error: msg`), tsc (`file:line:col - error TS...: msg`, `file(l,c): error TS...: msg`),
#    csc/MSBuild (`file(l,c): error CS...: msg`), rustc/cargo (`error[E0308]: msg`, plain `error: msg`), ESLint (`  2:1  error  msg`).
#    The message ends at its last non-blank (`(\S.*?)\s*$` took 75 s on 130,000 spaces)
LINT_LINE = re.compile(r'\s+\d+:\d+\s+(?:error|warning)\s')  # next ESLint entry ends notes() under an error
LOCATED = re.compile(r'(?:[A-Za-z]:[\\/])?[^\s:][^:]*:\d+(?::\d+)?:\s*\w+:\s+\S')  # `file:line[:col]: kind: message`
SOURCE_LINE = re.compile(r'\s*\d+\s*\|')  # a compiler's copy of the source line under its error: `12 |   let x = 3.14;`
GUTTER = re.compile(r'\s*\|[\s^~-]*')  # the marker line under that (`   |   ^^^^ expected i32`): the label after it stays
COLOUR = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')  # terminal colours, titles, links
COPIED_FILES = 100_000  # at most about this many files copied into work folders: a big tree gets fewer parallel runs
MAX_RUNS = 100_000  # --runs: a check of a rare flake needs many, but not without end
MAX_JOBS = 256  # -j: each run at once is a process and a candidate held in memory; 1e5 would swamp the machine
MAX_TIMEOUT = 11 * 24 * 3600  # seconds: 11 days; past about 1e22, Windows saw a passing 0.06 s run as a timeout
KEEP = 65536  # bytes read from each end of a run's stdout and of its stderr (all of a stream up to twice this)
MATCH_LIMIT = 10  # seconds one --match search may take: past it the pattern is taken to backtrack without end
NOTICE = 10  # seconds a run may go on with no timeout set before whittle says that it is waiting, and why
PRECISE_DIFF = 2_000  # lines: up to this, files are diffed line for line; past it, difflib leaves lines that recur
#                       all over (blank lines, `},`) out of its search for anchors, which matched every pair of them:
#                       two 160,000-line JSON files took minutes, now 0.13 s, with the same two edits found
READERS = 16  # files of a folder read at a time: a cold folder of 20,000 files on Windows took 167 s one by one and
#               68 s this way, as antivirus scans every file on its first read
CLOSER = re.compile(rb'[)\]}][)\]},;]*')  # a line of closers alone (`}`, `},`, `});`): it ends a block
DANGLING = re.compile(rb'(?<=[(\[{])(\s*)(?:,\s*)+|,(?=\s*[,)\]}])')  # commas after an opener, or before a closer/comma
QUOTED = re.compile(r"(?<!\\)\B(?:'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\")\B|‘[^’\n]*’|“[^”\n]*”|«[^»\n]*»|`[^`\n]*`")  # straight
#   quotes (with \' / \" escapes inside): one next to a letter (can't) starts no value; curly/guillemets/backticks pair
KEPT_QUOTE = re.compile(r'[^\W\d][\w.-]*(?: \w[\w.-]*)*')  # a key or short phrase kept in the fingerprint
STATUS = re.compile(r'\b(?:exit(?:ed)?(?: with)?(?: status| code)?|status|code|errno|signal|rc|returncode)\s*[=:]?\s*-?\d+',
                    re.I)  # `exit status 99` names a failure (a crash, not a usage error), where other numbers are
#                            sizes, counts or places: it is kept
WORD = re.compile(r'(?<![<\w])\w+(?![\w>])')  # a word, not the inside of a mask's <tag>
RUN_GAP = r'[^\w<>]*'  # what may stand between words copied from the input one after another, which are one copy
KEEPABLE = re.compile(rf'{QUOTED.pattern}|(?P<status>{STATUS.pattern})', re.I)  # what mask() may keep, in one pass
VOLATILE_FIRST = [  # blanked out before kept quoted text is set aside (so a quoted uuid or temp name becomes <str>)
    (r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', '<uuid>'),
    (r'0x[0-9a-f]+', '<hex>'),
    (r'(?<![0-9a-z])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9a-z])', 'N'),  # an id or hash without 0x (`d4c3cd8c91a0`, a git
    #   commit): seven or more hex digits, a letter and a digit among them. N, as a random one of digits alone reads
    (r'\btmp[a-z0-9_]{8}\b', '<tmp>'),  # Python's temp names (tempfile): random, yet word-like
]
STRONG_ESCAPE = r'(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|N\{[^}\r\n]+\})'
OCTAL_ESCAPE = rf'[0-7]{{1,3}}(?![/\w]|[.-]\w|\\(?!{STRONG_ESCAPE}|[0-7]{{1,3}}(?![\\/\w]|[.-]\w)))'
ESCAPE = (
    rf'(?:{STRONG_ESCAPE}(?!/)'
    rf'|{OCTAL_ESCAPE}'
    r'|(?:x[0-9a-fA-F]|u[0-9a-fA-F]{1,3}|U[0-9a-fA-F]{1,7}|[A-Za-z]|[^\w\s\\/])(?![\\/\w]|[.-]\w)'
    r'|\\(?![/\w]|[.-]\w))'
)
PATH_CHAR = r'(?:<(?:uuid|hex|tmp)>|[^\s:"\'<>|])'
PATH_SEG = r'(?:<(?:uuid|hex|tmp)>|[^\s:"\'<>|/])'
PATH = re.compile(
    rf'(?:(?:[A-Za-z]:[\\/]|(?<![\w./-])\.{{1,2}}/|(?<![\w.\\-])[\w.-]+\\(?!{ESCAPE})|/|\\(?!{ESCAPE})){PATH_CHAR}+'
    rf'|(?<![\w./-])[\w.-]+/(?:{PATH_SEG}+/{PATH_CHAR}*|{PATH_SEG}+\.[A-Za-z0-9]{{1,8}}(?![\w/])))'
)  # absolute or relative paths (not prose a/b, nor escapes \z, \777, \x81\x82, \u00e9clair, \\, \*)
NUMBER = re.compile(rf'(\\{ESCAPE})|\d+')  # keep digits inside escapes (\x81, \u00e9, \777, \033)
MISSING_KEY_ERROR = re.compile(r'(?:^|\.)(?:KeyError|KeyNotFoundException|MissingKeyError|NoOptionError|NoSectionError)$')
MISSING_KEY_BEFORE = re.compile(
    r'(?:'
    r'(?:key|property|attribute|option|section)\s+not\s+found\s*:\s*'
    r'|The given key\s+'
    r'|\(\s*(?:reading|setting|evaluating)\s+'
    r'|(?:read|set|destructure)\s+property\s+'
    r'|has no (?:attribute|property|key)\s+'
    r'|Undefined (?:array )?(?:key|index|property)\s*:?\s*'
    r'|(?:No option|No section:?)\s+'
    r'|(?:missing|unknown)\s+(?:key|property|attribute|option)\s*:?\s*'
    r'|JSONObject\['
    r'|(?P<key>(?<!\w)key\s+)'
    r')$',
    re.I,
)
MISSING_KEY_AFTER = re.compile(r'^(?:\s*(?:was not present|not found|is missing|does not exist)|\]\s*not found)', re.I)
VOLATILE_MARK = re.compile(r'<(?:uuid|hex|tmp)>')


class Stop(Exception):
    """--max-runs is spent: the search ends and reports the best answer found so far."""


class Outcome(str):
    """How a failing run ended, as the search compares runs (`exit 1: KeyError: 'price' in total`); `full`: its
    strict fingerprint, a Whole, which the final check compares too (None when there is none to compare); `told`:
    the error as printed, cut to 300 characters, for a person to read; `basis`: when whittle read no specific error
    message, what it actually compared (`exit code only`, `exit code and last line only`, etc.), else None."""
    full = None
    told = None
    basis = None


class InputScope:
    """Which file paths belong to the input being changed during a search (their line numbers move as the input
    shrinks or diffs and stay masked); stack frames in any other file belong to the fixed program under test and keep
    their line numbers."""

    def __init__(self, temp, paths=(), names=(), relative_is_input=False):
        self.temp = os.path.normcase(os.path.abspath(temp))
        self.paths = {os.path.normcase(os.path.abspath(p)) for p in paths if p}
        self.names = {os.path.normcase(n) for n in names if n}
        self.relative_is_input = relative_is_input

    def add_path(self, path):
        if path:
            self.paths.add(os.path.normcase(os.path.abspath(path)))
            self.names.add(os.path.normcase(os.path.basename(path)))

    def is_input(self, file_path):
        if not file_path:
            return True
        low = file_path.strip()
        if not low or low.startswith('<') or low in ('[eval]', '(file)', '(eval)', '-e', 'stdin'):
            return True
        is_abs = os.path.isabs(low) or bool(re.match(r'^[A-Za-z]:[\\/]|^/', low))
        if self.relative_is_input and not is_abs:
            return True
        norm = os.path.normcase(os.path.abspath(low)) if is_abs else None
        if norm:
            try:
                if os.path.commonpath([self.temp, norm]) == self.temp:
                    return True
            except ValueError:
                pass
            if norm in self.paths:
                return True
        base = os.path.normcase(os.path.basename(low.replace('\\', '/')))
        if base in self.names and (not is_abs or (norm and norm in self.paths)):
            return True
        return False


class Whole(str):
    """A strict fingerprint: its text, in which <in> stands for text copied from the input, and `echoes`: that text,
    one per <in>, in order (see whole_alike)."""

    def __new__(cls, text, echoes=()):
        whole = super().__new__(cls, text)
        whole.echoes = tuple(echoes)
        return whole


class Source:
    """The input's text, for the strict fingerprint, which asks of each quoted value and word of a message whether it
    was copied from the input. The input's words are a set, made once, so a word is looked up, not searched for. Other
    text (a piece of a word: an echo that shrank inside it) is searched for, at most SEARCHES times per message, and
    is not copied past that, which only makes the check stricter: on a 20 MB input one search takes about 20 ms, and
    a message of 3,000 words found nowhere took 60 s per run. Searches made are kept (4,096 pieces of up to 200
    characters): the same pieces come back run after run. Before, a cache of up to 64 KB values held 240 MB."""

    def __init__(self, text):
        self.text = text
        self.words = frozenset(re.findall(r'\w+', text))
        self.searched = {}  # piece -> whether the input holds it

    def holds(self, piece, budget):
        """Does the input hold `piece`? `budget` ([searches left]) is the message's own."""
        if piece in self.words:
            return True
        if budget[0] <= 0:
            return False
        budget[0] -= 1  # counted whether or not the answer is kept: the same text always reads the same
        found = self.searched.get(piece)
        if found is None:
            found = piece in self.text
            if len(piece) <= 200:
                if len(self.searched) >= 4096:
                    self.searched.clear()
                self.searched[piece] = found
        return found


SEARCHES = 32  # searches of the input's text per message, for text that is no word of it (see Source)


def is_missing_key(text, start, end, inner, key_error):
    """Is the quoted span `text[start:end]` a missing key or property name, which stays intact at any length in both
    the signature and the strict fingerprint (never masked to `<str>` or `<in>`)?"""
    if '\n' in inner or VOLATILE_MARK.search(inner):
        return False
    before = text[:start]
    m = MISSING_KEY_BEFORE.search(before)
    if m:
        if m.group('key') and not MISSING_KEY_AFTER.match(text[end:]):
            return False
        return True
    if key_error and not text[end:].strip():
        prefix = before.strip()
        if not prefix or MISSING_KEY_ERROR.search(prefix.rstrip(':').strip()):
            return not any(c.isspace() for c in inner) or (not re.search(r'[()\[\]{}]', inner) and len(inner.split()) <= 5)
    return False


def has_missing_key(text, key_error=False):
    """Does `text` hold a quoted missing key (so summary() should not truncate it at 120 characters)?"""
    for m in QUOTED.finditer(text):
        if is_missing_key(text, m.start(), m.end(), m.group(0)[1:-1], key_error):
            return True
    return False


def mask(text, source=None, size=None, key_error=False):
    """Blank out what changes from run to run or with the input: ids, addresses, quoted values, paths (temp folders
    included) and numbers (which covers times and dates too). A quote next to a letter (can't) starts no value.
    A quoted word or short phrase stays (at most 40 characters of word tokens — a letter (any script: 'žanr' drifted
    to 'šokk') or _, then letters, digits, _ . - — separated by single spaces: a key, a name, a type, a module): `KeyError: 'price'` and `KeyError: 'name'`
    are two bugs, and shrinking drifted from the first to the second while both read `KeyError: <str>`; letters and _
    alone still let 'tax-rate' drift to 'unit-price'. Kept quoted text keeps its digits too (masking digits inside
    quotes let 'col1' drift to 'col2', and masking spaces let 'first name' drift to 'last name'), while Python's own
    temp names (tmp + 8 random characters) are masked as <tmp> first. A missing key or property name stays at any
    length (and never reads `<in>` in strict mode, so shrinking a long missing key to `''` or a prefix is another
    failure). A bare backslash escape (`\\z`, `\\x81`, `\\u00e9`, `\\N{...}`) not followed by another path component
    stays intact (`\\z` and `\\q` both read `<path>` before). A status (`exit status 99`) keeps its number: a crash
    and a usage error differ only there.

    With `source` (a Source: the input), the mask is the strict one of the final check, and gives a Whole, cut to
    `size` characters: a quoted value reads <in> only when it was copied from the input (it shrinks with the input);
    any other quoted text stays, of any length. A word copied from the input reads <in> too, and so does a run of
    such words: a message that repeats a long input unquoted differed in full between the original and every answer,
    and the second search found nothing. Each <in> keeps the text it stands for (`echoes`): `KeyError: <in>` alone
    did not tell the input's two keys apart."""
    for pattern, placeholder in VOLATILE_FIRST:
        text = re.sub(pattern, placeholder, text, flags=re.I)
    kept, tag, slot = [], '<\x00>', '<\x01>'  # where kept text goes back, and where a copy of the input was
    while tag in text:
        tag = tag[:-1] + '\x00>'
    while slot in text:
        slot = slot[:-1] + '\x01>'
    quoted, budget = [], [SEARCHES]

    def keep(match):
        word = match.group(0)
        if not match['status']:
            inner = word[1:-1]
            if is_missing_key(text, match.start(), match.end(), inner, key_error):
                kept.append(word)
                return tag
            if source is not None:
                plain = unescaped(inner)
                if not copied(plain, source, budget):
                    if len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner):
                        kept.append(word)
                        return tag
                    return word  # left as it is, to be masked like the rest
                quoted.append(plain)
                return slot
            if not (len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner)):
                return '<str>'
        kept.append(word)
        return tag

    text = KEEPABLE.sub(keep, text)
    text = PATH.sub('<path>', text)
    if source is not None:  # an unquoted echo of the input shrinks with it too: its words, and a run of them, read <in>
        text, echoes = copies(text, slot, iter(quoted), source, budget)
    text = NUMBER.sub(lambda m: m[1] or 'N', text)
    if kept:
        it = iter(kept)
        text = re.sub(tag, lambda _: next(it), text)
    if source is None:
        return text
    pieces = text.split(slot)  # only the copies whose <in> is left after the cut are compared
    text = pieces[0]
    for n, piece in enumerate(pieces[1:]):
        if size is not None and len(text) > size:
            echoes = echoes[:n]
            break
        text += '<in>' + piece
    return Whole(text if size is None else cut(text, size), echoes)


def copies(text, slot, quoted, source, budget):
    """mask()'s strict part for unquoted words: (`text` with each word copied from the input, and each run of
    copies with only blanks or punctuation between them, as one `slot`; the text of each, in order). `quoted` gives
    the text of the quoted values already made slots."""
    found = []

    def word(match):
        if match[0] == slot:
            found.append(next(quoted))
        elif not match[0].isdigit() and source.holds(match[0], budget):
            found.append(match[0])
        else:
            return match[0]
        return slot

    text = re.sub(f'{re.escape(slot)}|{WORD.pattern}', word, text)
    echoes, at = [], 0

    def run(match):
        nonlocal at
        between = match[0].split(slot)[1:-1]
        echoes.append(found[at] + ''.join(gap + echo for gap, echo in zip(between, found[at + 1:])))
        at += len(between) + 1
        return slot

    return re.sub(f'{re.escape(slot)}(?:{RUN_GAP}{re.escape(slot)})*', run, text), echoes


def unescaped(value):
    """A quoted value with repr's escapes (\\n, \\') undone."""
    return re.sub(r'\\([nrt\\\'"])', lambda m: {'n': '\n', 'r': '\r', 't': '\t'}.get(m[1], m[1]), value)


def copied(plain, source, budget):
    """Was this quoted text copied from the input? Word by word (a value cut short or joined anew), or, with no word
    in it, whole."""
    words = re.findall(r'\w+', plain)
    return all(source.holds(word, budget) for word in words) if words else source.holds(plain, budget)


def whole_alike(target, whole):
    """Does a strict fingerprint match the target's? The same text, and at each <in> the answer's copy of the input is
    the target's, or what is left of it once the input shrank: its characters in order, some left out ('BAD' of
    'aaaBADbbb', 'n1 BAD' of 'n1 n2 BAD'). Before, a value found anywhere in the input would do: an answer failing on
    the input's other key (case 8, the input naming both keys) was verified, and in a diff of code, which names every
    key it looks up, always."""
    if whole is None or whole != target:
        return False
    ours, theirs = getattr(whole, 'echoes', ()), getattr(target, 'echoes', ())
    return len(ours) == len(theirs) and all(left_of(echo, of) for echo, of in zip(ours, theirs))


def left_of(part, whole):
    """Is `part` what is left of `whole` with some of its characters taken out?"""
    rest = iter(whole)
    return all(char in rest for char in part)


RUNTIME_PATH = re.compile(
    r'(?:^node:|^internal/|[/\\](?:node_modules|site-packages|dist-packages|lib[/\\]python[\d.]*|lib[/\\]ruby|gems)[/\\]|[/\\]Lib[/\\]|<frozen )',
    re.I,
)
RUNTIME_FUNC = re.compile(r'^(?:java\.|javax\.|sun\.|jdk\.|System\.|Microsoft\.)')


def base_of(file_path):
    """Display filename for a stack frame location (basename only, so directory changes never split a failure)."""
    return os.path.basename(file_path.strip().replace('\\', '/')) or file_path.strip()


def is_runtime_frame(func, file_path):
    """Is this frame inside a language standard library / runtime / third-party package, so its caller in user code
    should also be recorded?"""
    return bool((file_path and RUNTIME_PATH.search(file_path)) or (func and RUNTIME_FUNC.match(func)))


def at_frames_with_loc(text):
    """Extract JS/Java/C# `at ...` stack frames as [(func, file_path, line), ...] in innermost-first order."""
    out = []
    for m in AT_FRAME_LOC.finditer(text):
        if m[1]:
            out.append((m[1], m[2], m[3]))
        elif m[4]:
            out.append((m[4], None, None))
        elif m[6]:
            out.append((m[6], m[7], m[8]))
        elif m[9]:
            out.append((None, m[9], m[10]))
    return out


def extract_frames(text, inputs=None):
    """Innermost stack frame (function name, and when `inputs` is given, `file:line` for frames outside the input).
    When the innermost frame has no file (`JSON.parse (<anonymous>)`) or is inside stdlib/packages (`json/decoder.py`),
    also record the innermost user-program frame's `file:line` so two calls from different lines stay distinct."""
    if inputs is None:
        return PY_FRAME.findall(text)[-1:] or AT_FRAME.findall(text)[:1] or EX_FRAME.findall(text)[:1]
    py = [(fn, fp, ln) for fp, ln, fn in reversed(PY_FRAME_LOC.findall(text))]
    all_frames = (py or at_frames_with_loc(text)
                  or [(fn, fp, ln) for fp, ln, fn in EX_FRAME_LOC.findall(text)]
                  or [(fn, fp, ln) for fp, ln, fn in RUBY_FRAME_LOC.findall(text)]
                  or [(None, fp, ln) for fp, ln in GO_FRAME_LOC.findall(text)])
    if not all_frames:
        pt = PYTEST_LOC.findall(text)
        if pt:
            fp, ln, fn = pt[-1]
            all_frames = [(fn or None, fp, ln)]
    if not all_frames:
        return []
    first_func, first_file, first_line = all_frames[0]
    locs = []
    if first_file and first_line and not inputs.is_input(first_file):
        locs.append(f'{base_of(first_file)}:{first_line}')
    if not first_file or is_runtime_frame(first_func, first_file):
        for fn, fp, ln in all_frames[1:]:
            if fp and ln and not is_runtime_frame(fn, fp):
                if not inputs.is_input(fp):
                    loc = f'{base_of(fp)}:{ln}'
                    if loc not in locs:
                        locs.append(loc)
                break
    if first_func:
        return [f'{first_func} ({", ".join(locs)})' if locs else first_func]
    return [locs[0]] if locs else []


TEST_DURATION = re.compile(r'\s*(?:\(\d+(?:\.\d+)?\s*(?:ms|s|µs|us|ns)\)|\[<?\s*\d+(?:\.\d+)?\s*(?:ms|s)\])\s*$')


def clean_test_name(name):
    """Strip run-to-run timing noise `(0.6405ms)`, `[12 ms]` from a test runner's test title."""
    return TEST_DURATION.sub('', name).strip()


def unittest_failures(lines):
    """Python unittest `FAIL:` / `ERROR:` sections (each headed by `===` and `---`)."""
    out, i, n = [], 0, len(lines)
    head_re = re.compile(r'^(?:FAIL|ERROR):\s+(\S+)(?:\s+\([^)]+\))?(.*)$')
    while i < n:
        m = head_re.match(lines[i])
        if m and i + 1 < n:
            j = i + 1
            while j < n and not re.match(r'^-{10,}\s*$', lines[j]) and j - i <= 4:
                j += 1
            if j < n and re.match(r'^-{10,}\s*$', lines[j]):
                sub = m[2].strip()
                name = f'{m[1]} {sub}' if sub else m[1]
                k = j + 1
                while k < n and not re.match(r'^(?:={10,}|-{10,})\s*$', lines[k]):
                    k += 1
                out.append((name, lines[j + 1:k]))
                i = k
                continue
        i += 1
    return out


def cargo_test_failures(lines):
    """Rust `cargo test`: `---- name stdout ----` sections plus any `test name ... FAILED` without one."""
    hdr = re.compile(r'^---- (.+?) (?:stdout|stderr) ----\s*$')
    out, seen, i, n = [], set(), 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m:
            name = m[1].strip()
            k = i + 1
            while k < n and not hdr.match(lines[k]) and not re.match(r'^(?:failures:\s*$|test result:)', lines[k]):
                k += 1
            body = [l for l in lines[i + 1:k] if not l.startswith('note: run with `RUST_BACKTRACE=')]
            out.append((name, body))
            seen.add(name)
            i = k
            continue
        i += 1
    if out or any(re.match(r'^running \d+ tests?\s*$', l) for l in lines):
        for l in lines:
            m = re.match(r'^test (\S+) \.\.\. FAILED\s*$', l)
            if m and m[1] not in seen:
                seen.add(m[1])
                out.append((m[1], []))
    return out


def node_test_failures(lines):
    """Node `node --test` (`✖ failing tests:` spec reporter and TAP `not ok N - name` reporter)."""
    fail_sec = next((i for i, l in enumerate(lines) if re.match(r'^\s*[\u2716\u00d7]\s*failing tests:\s*$', l)), None)
    if fail_sec is not None:
        out, i, n = [], fail_sec + 1, len(lines)
        item_re = re.compile(r'^(\s*)[\u2716\u00d7]\s+(.+?)\s*$')
        while i < n:
            m = item_re.match(lines[i])
            if m:
                lvl = len(m[1])
                name = clean_test_name(m[2])
                k = i + 1
                while k < n:
                    if re.match(r'^\s*test at \S+:\d+:\d+\s*$', lines[k]):
                        break
                    nm = re.match(r'^(\s*)[\u2716\u00d7\u25b6\u2139\u2714]\s', lines[k])
                    if nm and len(nm[1]) <= lvl:
                        break
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    if any(re.match(r'^(?:TAP version \d|1\.\.\d+\s*$)', l) for l in lines):
        out, i, n = [], 0, len(lines)
        while i < n:
            m = re.match(r'^\s*not ok \d+\s*(?:-\s*)?(.*?)\s*$', lines[i])
            if m:
                name = re.sub(r'\s*#.*$', '', m[1]).strip() or f'test {len(out) + 1}'
                k = i + 1
                body = []
                if k < n and re.match(r'^\s+---\s*$', lines[k]):
                    k += 1
                    while k < n and not re.match(r'^\s+\.\.\.\s*$', lines[k]):
                        if not re.match(r'^\s*(?:duration_ms|time)\s*:', lines[k]):
                            body.append(lines[k])
                        k += 1
                    if k < n:
                        k += 1
                out.append((name, body))
                i = k
                continue
            i += 1
        if out:
            return out
    return []


def pytest_failures(lines):
    """pytest `=== FAILURES ===` / `=== ERRORS ===` `___ name ___` sections, or 2+ summary `FAILED`/`ERROR` lines."""
    has_banner = any(re.match(r'^={3,}\s*(?:FAILURES|ERRORS)\s*={3,}\s*$', l) for l in lines)
    sec_re = re.compile(r'^_{3,}\s+(.+?)\s+_{3,}\s*$')
    sum_re = re.compile(r'^(?:FAILED|ERROR)\s+(?!\()(\S+?)(?:\s+-\s+(.*))?\s*$')
    summaries = []
    for l in lines:
        m = sum_re.match(l)
        if m and not SUMMARY.search(l):
            summaries.append((m[1], (m[2] or '').strip()))
    sections, i, n = [], 0, len(lines)
    while i < n:
        m = sec_re.match(lines[i])
        if m:
            k = i + 1
            while k < n and not sec_re.match(lines[k]) and not re.match(r'^(?:={3,}|!{3,})', lines[k]):
                k += 1
            body = lines[i + 1:k]
            if any(l.strip() for l in body):
                sections.append((m[1].strip(), body))
            i = k
            continue
        i += 1
    if sections and (has_banner or len(sections) >= 2):
        # Match short section headings (`test_fib[fib-20]`, `TestA.test_x`) to full nodeids from summary lines
        used, out = set(), []
        for heading, body in sections:
            full_name = heading
            norm_h = heading.replace('.', '::')
            for idx, (nodeid, _) in enumerate(summaries):
                if idx not in used and (nodeid == heading or nodeid.endswith('::' + heading) or nodeid.endswith('::' + norm_h)):
                    full_name = nodeid
                    used.add(idx)
                    break
            out.append((full_name, body))
        for idx, (nodeid, reason) in enumerate(summaries):
            if idx not in used:
                out.append((nodeid, [reason] if reason else []))
        return out
    if len({nodeid for nodeid, _ in summaries}) >= 2:
        by_id = {}
        for nodeid, reason in summaries:
            if nodeid not in by_id or reason and not by_id[nodeid]:
                by_id[nodeid] = reason
        return [(nodeid, [reason] if reason else []) for nodeid, reason in by_id.items()]
    return []


def jest_vitest_failures(lines):
    """Jest (`  ● suite › test`) and Vitest (` FAIL  file > suite > test`) failure blocks."""
    has_jest = any(re.match(r'^\s*(?:Test Suites:|FAIL\s+\S|expect\()', l) for l in lines)
    if has_jest:
        bul = re.compile(r'^\s*\u25cf\s+(.+?)\s*$')
        out, i, n = [], 0, len(lines)
        while i < n:
            m = bul.match(lines[i])
            if m:
                name = clean_test_name(m[1])
                k = i + 1
                while k < n and not bul.match(lines[k]) and not re.match(
                        r'^\s*(?:Test Suites:|(?:PASS|FAIL)\s+\S|Ran all test suites)', lines[k]):
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    if any(re.match(r'^\s*(?:Test Files\s+|⎯{3,})', l) for l in lines):
        vt = re.compile(r'^\s*FAIL\s+(\S.*? > .+?)\s*$')
        out, i, n = [], 0, len(lines)
        while i < n:
            m = vt.match(lines[i])
            if m:
                name = clean_test_name(m[1])
                k = i + 1
                while k < n and not vt.match(lines[k]) and not re.match(r'^\s*(?:⎯{3,}|Test Files\s+)', lines[k]):
                    k += 1
                out.append((name, lines[i + 1:k]))
                i = k
                continue
            i += 1
        if out:
            return out
    return []


def mocha_failures(lines):
    """Mocha: `N failing` followed by numbered `  1) Suite\n       test:` blocks."""
    start = next((i for i, l in enumerate(lines) if re.match(r'^\s*\d+ failing\s*$', l)), None)
    if start is None:
        return []
    num_re = re.compile(r'^(\s+)\d+\)\s+(.+?)\s*$')
    out, i, n = [], start + 1, len(lines)
    while i < n:
        m = num_re.match(lines[i])
        if m:
            title = [m[2]]
            j = i + 1
            while j < n and not title[-1].endswith(':') and lines[j].strip() and not num_re.match(lines[j]) and j - i <= 3:
                title.append(lines[j].strip())
                j += 1
            name = clean_test_name(' '.join(title).rstrip(':'))
            k = j
            while k < n and not num_re.match(lines[k]):
                k += 1
            out.append((name, lines[j:k]))
            i = k
            continue
        i += 1
    return out


def go_test_failures(lines):
    """Go `go test`: `--- FAIL: TestName (0.00s)` blocks; empty parent tests above failing subtests are skipped."""
    hdr = re.compile(r'^(\s*)--- FAIL:\s+(\S+)\s*\([\d.]+s\)\s*$')
    stop = re.compile(r'^(?:\s*--- (?:FAIL|PASS|SKIP):|\s*=== (?:RUN|PAUSE|CONT)\b|FAIL(?:\s|$)|PASS\s*$|ok\s)')
    raw, i, n = [], 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m:
            k = i + 1
            while k < n and not stop.match(lines[k]):
                k += 1
            raw.append((len(m[1]), m[2], lines[i + 1:k]))
            i = k
            continue
        i += 1
    if not raw:
        return []
    out = []
    for idx, (lvl, name, body) in enumerate(raw):
        has_child = idx + 1 < len(raw) and raw[idx + 1][0] > lvl and raw[idx + 1][1].startswith(name + '/')
        if has_child and not any(l.strip() for l in body):
            continue
        out.append((name, body))
    return out


def rspec_failures(lines):
    """Ruby RSpec: `Failures:` followed by numbered `  1) Example` blocks."""
    start = next((i for i, l in enumerate(lines) if l.strip() == 'Failures:'), None)
    if start is None or not any(re.match(r'^\s*(?:Failure/Error:|Finished in )', l) for l in lines[start + 1:]):
        return []
    num_re = re.compile(r'^\s+\d+\)\s+(.+?)\s*$')
    out, i, n = [], start + 1, len(lines)
    while i < n:
        if re.match(r'^(?:Finished in |Pending:|Failed examples:)', lines[i]):
            break
        m = num_re.match(lines[i])
        if m:
            k = i + 1
            while k < n and not num_re.match(lines[k]) and not re.match(r'^(?:Finished in |Pending:|Failed examples:)', lines[k]):
                k += 1
            body = [l for l in lines[i + 1:k] if l.strip() and not re.match(r'^\s*#\s+\S+:\d+', l)]
            out.append((m[1], [' '.join(l.strip() for l in body)] if body else []))
            i = k
            continue
        i += 1
    return out


def dotnet_test_failures(lines):
    """C# / .NET `dotnet test`: `  Failed TestName [12 ms]` + `Error Message:` / `Stack Trace:`."""
    hdr = re.compile(r'^\s*Failed\s+(\S.*?)(?:\s+\[[^\]]+\])?\s*$')
    out, i, n = [], 0, len(lines)
    while i < n:
        m = hdr.match(lines[i])
        if m and any(re.match(r'^\s*(?:Error Message|Stack Trace):\s*$', lines[j]) for j in range(i + 1, min(n, i + 4))):
            name = clean_test_name(m[1])
            k = i + 1
            while k < n and not hdr.match(lines[k]) and not re.match(r'^\s*(?:Passed\s+\S|Failed!\s+-|Total tests:)', lines[k]):
                k += 1
            body = []
            for l in lines[i + 1:k]:
                if re.match(r'^\s*(?:Error Message|Stack Trace):\s*$', l):
                    continue
                body.append(re.sub(r'([A-Za-z0-9_$.`]+)\s+:\s+', r'\1: ', l, count=1))
            out.append((name, body))
            i = k
            continue
        i += 1
    return out


def junit_maven_gradle_failures(lines):
    """JUnit Console, Maven Surefire, and Gradle test failure summaries."""
    # Gradle: `Class > method() FAILED` + indented exception/message
    gr = re.compile(r'^(\S.*? > \S.*?)\s+FAILED\s*$')
    out, i, n = [], 0, len(lines)
    while i < n:
        m = gr.match(lines[i])
        if m:
            k = i + 1
            while k < n and (lines[k][:1].isspace() or not lines[k].strip()):
                if not lines[k].strip() and (k + 1 >= n or not lines[k + 1][:1].isspace()):
                    break
                k += 1
            body = []
            for l in lines[i + 1:k]:
                gm = re.match(r'^\s*((?:[\w.$]+\.)*[A-Z]\w*)\s+at\s+([^:\s]+):(\d+)\s*$', l)
                if gm:
                    body.append(f'{gm[1]}: ')
                    body.append(f'\tat {gm[1]}({gm[2]}:{gm[3]})')
                elif l.strip():
                    if body and body[-1].startswith('\tat ') and len(body) >= 2 and body[-2].endswith(': '):
                        body[-2] += l.strip()
                    else:
                        body.append(l)
            out.append((m[1].strip(), body))
            i = k
            continue
        i += 1
    if out:
        return out
    # Maven Surefire `[ERROR] Failures:` / `[ERROR] Errors:` or `Failed tests:` / `Tests in error:`
    mv_out, i = [], 0
    while i < n:
        if re.match(r'^\[ERROR\]\s+(?:Failures|Errors):\s*$', lines[i]):
            k = i + 1
            while k < n and lines[k].startswith('[ERROR]   ') and not re.match(r'^\[ERROR\]\s+Tests run:', lines[k]):
                rest = lines[k][len('[ERROR]'):].strip()
                mm = re.match(r'^(\S+?)(?::\d+)?\s+(.*)$', rest)
                if mm:
                    mv_out.append((mm[1], [mm[2]]))
                k += 1
            i = k
            continue
        fm = re.match(r'^(?:Failed tests|Tests in error):\s*(.*)$', lines[i])
        if fm:
            first = fm[1].strip()
            k = i + 1
            items = ([first] if first else [])
            while k < n and lines[k].strip() and not re.match(r'^(?:Tests run:|Tests in error:|Failed tests:)', lines[k]):
                items.append(lines[k].strip())
                k += 1
            for it in items:
                mm = re.match(r'^(\S+\([^)]+\)):\s*(.*)$', it)
                if mm:
                    mv_out.append((mm[1], [mm[2]]))
            i = k
            continue
        i += 1
    if mv_out:
        return mv_out
    # JUnit Console Launcher `Failures (N):` + `JUnit ...:Class:method()`
    if any(re.match(r'^Failures \(\d+\):\s*$', l) for l in lines):
        jc = re.compile(r'^\s+JUnit [^:]+:(.+?)\s*$')
        ju_out, i = [], 0
        while i < n:
            m = jc.match(lines[i])
            if m:
                k = i + 1
                while k < n and not jc.match(lines[k]) and not re.match(r'^Test run finished', lines[k]):
                    k += 1
                body = [re.sub(r'^\s*=>\s*', '', l) for l in lines[i + 1:k] if '=>' in l or FRAME_LINE.match(l)]
                ju_out.append((m[1], body or lines[i + 1:k]))
                i = k
                continue
            i += 1
        if ju_out:
            return ju_out
    return []


def phpunit_failures(lines):
    """PHPUnit: `There was/were N failure(s)/error(s):` followed by `1) Class::method` blocks."""
    out, i, n = [], 0, len(lines)
    sec = re.compile(r'^There (?:was|were) \d+ (?:failure|error)s?:\s*$')
    num = re.compile(r'^\d+\)\s+(\S.*?)\s*$')
    in_sec = False
    while i < n:
        if sec.match(lines[i]):
            in_sec = True
            i += 1
            continue
        if in_sec and re.match(r'^(?:FAILURES|ERRORS)!$|^--$', lines[i]):
            in_sec = False
            i += 1
            continue
        if in_sec:
            m = num.match(lines[i])
            if m:
                k = i + 1
                while k < n and not num.match(lines[k]) and not sec.match(lines[k]) and not re.match(r'^(?:FAILURES|ERRORS)!$|^--$', lines[k]):
                    k += 1
                msg = [l.strip() for l in lines[i + 1:k] if l.strip() and not re.match(r'^(?:[A-Za-z]:[\\/]|/)[^\s:]+:\d+\s*$', l)]
                out.append((m[1], [' '.join(msg)] if msg else lines[i + 1:k]))
                i = k
                continue
        i += 1
    return out


def test_failures(lines):
    """Extract per-test failure blocks [(test_name, body_lines), ...] for known test runners, else []."""
    for extractor in (unittest_failures, cargo_test_failures, node_test_failures, pytest_failures,
                      jest_vitest_failures, mocha_failures, go_test_failures, rspec_failures,
                      dotnet_test_failures, junit_maven_gradle_failures, phpunit_failures):
        found = extractor(lines)
        if found:
            return found
    return []


def pytest_e_block(lines):
    """Last contiguous block of pytest `E   ...` lines (e.g. `E   assert 6765 == 100`), stripped of the `E` prefix."""
    blocks, cur = [], []
    for line in lines:
        if PYTEST_E.match(line):
            cur.append(line[1:].strip())
        elif cur:
            blocks.append([l for l in cur if l])
            cur = []
    if cur:
        blocks.append([l for l in cur if l])
    return blocks[-1] if blocks else []


def failure(text, inputs=None):
    """What a run's output says went wrong, as raw lines: (said, causes, frames, tests, form).

    When the output comes from a test runner with per-test failure blocks (`unittest`, `pytest`, `node --test`,
    `cargo test`, `jest`, `vitest`, `mocha`, `go test`, `rspec`, JUnit/Maven/Gradle, `dotnet test`, `PHPUnit`),
    `form` is `'tests'` and `said` is a sorted list of `(test_name, sub_failure)` pairs — every failing test and its
    own failure count. Otherwise `single_failure()` reads the exception (with its message, cause and innermost frame;
    frames outside `inputs` keep their line number), else a compiler's first error (coded or plain `error:`), else
    `error_lines()` (which distinguishes a real error line `'line'` from weak fallbacks `'code'`, `'summary'`, `'last'`).
    """
    text = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    runners = test_failures(lines)
    if runners:
        items = [(name, single_failure('\n'.join(body), inputs) if any(l.strip() for l in body) else None)
                 for name, body in runners]
        items.sort(key=lambda item: (item[0], render(item[1]) if item[1] else ''))
        return items, [], [], [], 'tests'
    return single_failure(text, inputs)


def single_failure(text, inputs=None):
    """Parse one failure (a whole non-runner run, or one failing test's body)."""
    lines = text.split('\n')
    frames = extract_frames(text, inputs)
    tests = sorted(set(FAILED_TEST.findall(text)))
    chain = python_chain(lines) or stacked_chain(lines)
    if not chain:  # no traceback: the last `Name: message`, else pytest E assert lines, else the last name alone
        found = list(SAID.finditer(text))
        first = [m for m in found if m.start() == 0 or text[m.start() - 1] == '\n']  # pytest's E line, not the summary
        if found:
            chain = [said_lines(text, lines, first, (first or found)[-1])]
        else:
            e_lines = pytest_e_block(lines)
            exc = EXCEPTION.findall(text)[-1:]
            if e_lines:
                chain = [[f'{exc[0]}: {e_lines[0]}'] + e_lines[1:]] if exc else [e_lines]
            else:
                chain = [exc]
    said, causes = chain[0], chain[1:]
    if said or frames or tests:
        return said, causes, frames, tests, 'exception'
    for i, line in enumerate(lines):
        diag = DIAGNOSTIC.match(line)
        if diag and not SUMMARY.search(line):
            kind = diag[1] or diag[2] or diag[3] or diag[4] or diag[5]
            return [f'{kind}: {diag[6]}'] + notes(lines[i + 1:]), [], [], [], 'diagnostic'
    err, kind = error_lines_kind(lines)
    extra = []
    if inputs is not None:
        rp = RUST_PANIC_LOC.findall(text)
        if rp and not inputs.is_input(rp[-1][0]):
            extra = [f'{base_of(rp[-1][0])}:{rp[-1][1]}']
    return err, [], extra, [], kind


PYTEST_E = re.compile(r'E(?:\s|$)')  # pytest's lines of an exception, `E` alone on a blank one


def said_lines(text, lines, first, said):
    """A `Name: message` found with no traceback (`said`, a SAID match in `text`; `first`: those at a line's start),
    with the lines of its message after it. In pytest's `E` lines, the block's first `Name: ` and every E line under
    it: a message over a blank line (`E` alone) or under a line of its own; before PHP's `Stack trace:`, the lines up
    to it (`Uncaught Exception: a`, a blank line, `b in /x.php:3`). Only the first line was taken, so two errors that
    differ below it were one."""
    starts = [0] + [m.end() for m in re.finditer('\n', text)]
    at = bisect.bisect_right(starts, said.start()) - 1
    if PYTEST_E.match(lines[at]):
        top = bottom = at
        while top and PYTEST_E.match(lines[top - 1]):
            top -= 1
        while bottom + 1 < len(lines) and PYTEST_E.match(lines[bottom + 1]):
            bottom += 1
        said = next((m for m in first if top <= bisect.bisect_right(starts, m.start()) - 1 <= at), said)
        at = bisect.bisect_right(starts, said.start()) - 1
        more = [line[1:] for line in lines[at + 1:bottom + 1]]
    else:
        end = next((n for n in range(at + 1, min(len(lines), at + 50)) if lines[n].strip() == 'Stack trace:'), at + 1)
        more = lines[at + 1:end]
    return [f"{said['any'] or said['usual']}: {said['said']}"] + more


def python_chain(lines):
    """Python's last chain of tracebacks, outermost exception first: [statement lines, ...]. An exception is the
    first line at the margin after its traceback's indented frames, and the lines of its message after it: indented
    ones, a line after one ending in a colon, or a line heading indented ones (pydantic's field name). A line at the
    margin right under it is what the program printed next (an atexit handler's `cleanup: released lock of job kbcebq`,
    make's `*** Error 1`): taken in, a random word there made a stable failure look flaky. A blank line inside the
    message is different: the program's own output does not begin so, a message may (`Invalid configuration`, a blank
    line, `port: must be positive`), so all that follows a blank line is the message's, in any wording, up to the next
    traceback, a test runner's rule or heading (`-----`, `==== short test summary info ====`) or FAILED line, or
    MESSAGE_TAIL characters. It was taken only when indented or under a colon, and two bugs that differ below the
    blank line read as one: a shrink answered 0 bytes failing with another reason, "verified". Taking in too much can
    only make whittle stricter. A traceback after Python's chain line (`The above exception was...`) goes on the chain
    before it."""
    chains, linked, i = [], False, 0
    while i < len(lines):
        if lines[i].rstrip() != TRACEBACK:
            linked = linked or bool(CHAINED.match(lines[i]))
            i += 1
            continue
        i += 1
        while i < len(lines) and lines[i][:1].isspace():  # frames, the source lines under them, ^^^ markers
            i += 1
        start = i
        while i < len(lines):
            if lines[i].strip():
                if lines[i].rstrip() == TRACEBACK:
                    break
                if i > start and not (lines[i][:1].isspace() or lines[i - 1].rstrip().endswith(':')
                                      or i + 1 < len(lines) and lines[i + 1][:1].isspace() and lines[i + 1].strip()):
                    break
                i += 1
            elif i > start:  # a blank line inside the message: the rest is the message's, up to what ends it
                size = 0
                while i < len(lines) and size <= MESSAGE_TAIL and not (lines[i].strip() and after_message(lines[i])):
                    size += len(lines[i])
                    i += 1
                break
            else:
                break
        if linked and chains:
            chains[-1].insert(0, lines[start:i])
        else:
            chains.append([lines[start:i]])
        linked = False
    return chains[-1] if chains else []


MESSAGE_TAIL = 4000  # characters of a message taken past a blank line: more than strict() keeps (2,000)
RULE = re.compile(r'\s*[-=_*#~]{3,}')  # a test runner's rule or heading (`------`, `==== short test summary info ====`)
TEST_LINE = re.compile(r'(?:FAILED|ERROR)\s+\S*::|(?:FAIL|ERROR): \S+ \(')  # pytest's and unittest's lines per test


def after_message(line):
    """Does this line begin what comes after an exception's message, not more of it: a new traceback, Python's chain
    line, a test runner's rule, heading or FAILED/ERROR line (not a message's own `ERROR in field port`)?"""
    return line.rstrip() == TRACEBACK or bool(CHAINED.match(line) or TEST_LINE.match(line) or RULE.match(line))


def stacked_chain(lines):
    """Errors printed above their frames (JavaScript, Java, C#, Ruby), outermost first: [statement lines, ...].
    A statement is the lines just above a block of frames, back to a blank line or another frame, from its first
    line that names something (`Name: `), so log lines printed just before it stay out. The last one not marked
    as a cause (`Caused by:`, Node's `[cause]:`) is the failure; the cause blocks after it are its causes. A block
    starts at a frame: an indented `... done` or `--- checking ---` in a log read as one, so the log line above it was
    taken for the error, and the real one below was never looked at."""
    stack = []  # is each line part of a stack: a frame, or a line between frames right under one
    for i, line in enumerate(lines):
        stack.append(bool(FRAME_LINE.match(line) or i and stack[i - 1] and BETWEEN_FRAMES.match(line)))
    statements = []
    for i in range(1, len(lines)):
        if stack[i] and not stack[i - 1]:
            start = i
            while start and lines[start - 1].strip() and not stack[start - 1]:
                start -= 1
            statement = lines[start:i]
            named_at = [n for n, line in enumerate(statement) if NAMED.search(line)]
            first = named_at[0] if named_at else 0
            if not (named_at and names_error(statement[first])):  # the message may begin above a blank line
                above = head_above(lines, stack, start)
                if above is not None and (above[1] or not named_at):
                    statement, first = lines[above[0]:i], 0
            if statement:
                statements.append(statement[first:])
    errors = [n for n, statement in enumerate(statements) if not CAUSE_MARK.match(statement[0])]
    return statements[errors[-1]:] if errors else []


ERROR_NAME = re.compile(rf'(?:{NAME}|Error|Exception)(?: \[[\w.-]+\])?')  # `TypeError`, `Error`, `AssertionError [E]`
RUBY_HEAD = re.compile(r":in [`'][^'\n]*': .*\((?:[A-Z]\w*::)*[A-Z]\w*\)\s*$")  # x.rb:2:in 'f': message (RuntimeError)
MARKER = re.compile(r'\s*[\^~]+\s*')  # Node's ^ under the source line it copies, above the error


def names_error(line):
    """Does this line begin an error's message by its name: `Name: ` with an error's name (`TypeError: `, Java's
    `java.lang.IllegalStateException: `), Elixir's `** (Name)`, Ruby's `x.rb:2:in 'f': message (Name)`?"""
    named = NAMED.search(line)
    return bool(named and (named[2] or ERROR_NAME.fullmatch(named[1])) or RUBY_HEAD.search(line))


def head_above(lines, stack, start):
    """Where the message of an error printed above its frames begins, when the lines next to the frames (from `start`)
    name no error: in one of the 3 paragraphs above them, across blank lines (`Error: Invalid configuration`, a blank
    line, `port: must be positive`, then the frames), not past another stack or Node's copy of the source line.
    (its line, whether it names an error): the nearest that names an error, else the nearest `Name: `; None if none.
    Without it the paragraph next to the frames was the whole message, and two errors that differ above a blank line
    were one."""
    nearest = None
    for _ in range(3):
        end = start
        while start and not lines[start - 1].strip():
            start -= 1
        if start == end or not start or stack[start - 1] or MARKER.fullmatch(lines[start - 1]):
            break
        end = start
        while start and lines[start - 1].strip() and not stack[start - 1]:
            start -= 1
        if start and stack[start - 1]:  # the end of an earlier stack
            break
        for n in range(start, end):
            if names_error(lines[n]):
                return n, True
            if nearest is None and NAMED.search(lines[n]):
                nearest = n, False
    return nearest


def notes(lines):
    """What a compiler prints under its error to say more (rustc's `^^^^ expected i32, found ...`, `= note: ...`), up to
    the first line at the margin or the next diagnostic/linter entry. The source line it copies and its `-->` location
    change as the input shrinks, so they are left out."""
    said = []
    for line in lines:
        if not (line[:1].isspace() or SOURCE_LINE.match(line)) or DIAGNOSTIC.match(line) or LINT_LINE.match(line):
            break
        if SOURCE_LINE.match(line) or line.lstrip().startswith('-->'):
            continue
        gutter = GUTTER.match(line)
        note = line[gutter.end():] if gutter else line
        if note.strip():
            said.append(note.strip())
    return said


def error_lines(lines):
    """Lines selected by error_lines_kind(), without the kind tag."""
    return error_lines_kind(lines)[0]


def error_lines_kind(lines):
    """For output with no exception and no compiler diagnostic: (lines, kind) where `kind` is `'line'` for a telling
    error line or localized diagnostic, `'code'` for `(no output)`, `'summary'` for only a count/bare error line, or
    `'last'` when whittle read no error-looking line at all and fell back to the last line."""
    lines = [line.rstrip() for line in lines]
    written = [i for i, line in enumerate(lines) if line.strip()]
    if not written:
        return ['(no output)'], 'code'
    masked = {i: mask(lines[i]) for i in written if ERRORISH.search(lines[i])}  # once per line: mask is the slow part
    erring = [i for i in masked if ERRORISH.search(masked[i])]
    telling = [i for i in erring if not SUMMARY.search(lines[i]) and not bare(masked[i])]
    located = [i for i in written if LOCATED.match(lines[i])][:1]
    at = (telling or erring or located or written)[-1]
    kind = 'line' if (telling or located) else 'summary' if erring else 'last'
    end = at + 1
    goes_on = lines[at].endswith(':')
    while end < len(lines) and lines[end].strip() and (goes_on or indent(lines[end]) > indent(lines[at])):
        end += 1
    return lines[at:end], kind


def bare(line):
    """Does an error-looking line say only that (`==N==ABORTING`, `FAILED`): no word of three letters or more besides?"""
    return all(ERRORISH.search(word) for word in re.findall(r'[^\W\d_]{3,}', line))


def named(statement):
    """A statement's exception name and its whole message: [`pkg.Err [E1]: a`, `  b`] -> ('Err [E1]', 'a b'). With no
    `Name: ` in its first line (a bare `KeyError`, Ruby's `x.rb:3:in 'f': msg (Err)`) the name is None."""
    first = NAMED.search(statement[0])
    rest = statement[0][first.end():] if first else statement[0]
    return first and (first[1] or first[2]), ' '.join(line.strip() for line in [rest] + statement[1:] if line.strip())


def diagnostic(said):
    """A compiler diagnostic's kind, as printed (`error[E0308]`, `fatal error`), and the rest it says, on one line."""
    kind, _, message = said[0].partition(': ')
    return kind, ' '.join([message] + [line.strip() for line in said[1:]])


def summary(statement):
    """One statement as the signature shows it: the name, and the message masked and cut to 120 characters (missing
    keys keep their full key up to 2,000 characters)."""
    name, message = named(statement)
    is_key = bool(name and MISSING_KEY_ERROR.search(name))
    masked = mask(message, key_error=is_key)
    limit = 2000 if is_key or (len(masked) > 120 and has_missing_key(message, is_key)) else 120
    message = cut(masked, limit)
    return f'{name}: {message}' if name and message else name or message


def signature(text, inputs=None):
    """Name a failure by what survives any change to the input: the exception and its message (masked), the
    innermost function, the failed tests.

    Without this, plain delta debugging drifts: shrinking a crash in a JSON parser happily ends at an empty file,
    which also exits 1, but with a syntax error, a different and much easier bug. The message matters where no
    function is printed (pytest's tracebacks): there "TypeError" alone let a diff drift from the real check to
    `__init__() takes 1 positional argument` (measured on pytest #15412). Every line of a message counts (a
    validator's `failed:` with the reason on the next line drifted to another reason). With no exception, a
    compiler-style diagnostic (`file:line[:col]: [fatal ]error: msg`, or rustc's `error[E0308]: msg`, or plain `error:`)
    takes its first match without the location, since compilers print the real error first and a summary
    (`1 error generated.`) last, plus the notes under it. Other programs get their last error-looking line that is not
    a count instead, masked, so a path or a number in it cannot split one failure in two. An exception raised from
    another one names that first one too (`RuntimeError: wrapper` from a ValueError and from a KeyError are two bugs).
    """
    return render(failure(text, inputs))


def render(found):
    """signature() from what failure() found."""
    said, causes, frames, tests, form = found
    if form == 'tests':
        return cut(' | '.join(f'{name}: {render(sub)}' if sub else name for name, sub in said), 600)
    if form == 'diagnostic':
        kind, message = diagnostic(said)
        return cut(f'{kind}: {mask(message)}', 200)
    if form in ('line', 'code', 'summary', 'last'):
        tail = (' at ' + frames[0]) if frames else ''
        return cut(mask(' '.join(line.strip() for line in said)), 200) + tail
    parts = [summary(said)] if said else []
    return ' '.join(parts + ['in ' + f for f in frames] + [f'(from {summary(c)})' for c in causes[-1:]] + tests)


def strict(text, source, inputs=None):
    """The fingerprint of the final check, which must match too before an answer is called verified: what signature()
    names, in full. Every line of each message, every exception of a chain, no cut at 120 characters, and quoted
    text of any length kept unless it was copied from the input (`source`): only paths, ids, numbers (but statuses),
    and that copied text are masked, each message cut at 2,000 characters. Missing keys stay verbatim (never `<in>`).
    A Whole: what each <in> stands for goes with it. `source`: the input's text, or a Source made of it."""
    return render_in_full(failure(text, inputs), source if isinstance(source, Source) else prepared(source))


@functools.lru_cache(maxsize=4)
def prepared(text):
    """A Source of the input's text, made once per text."""
    return Source(text)


def render_in_full(found, source):
    """strict() from what failure() found, with `source` a Source."""
    said, causes, frames, tests, form = found
    echoes = []

    def whole(statement):
        name, _ = named(statement) if statement else (None, '')
        is_key = bool(name and MISSING_KEY_ERROR.search(name))
        text = mask(' '.join(line.strip() for line in statement if line.strip()), source, 2000, key_error=is_key)
        echoes.extend(text.echoes)
        return text
    if form == 'tests':
        parts = []
        for name, sub in said:
            if sub:
                full = render_in_full(sub, source)
                echoes.extend(full.echoes)
                parts.append(f'{name}: {full}')
            else:
                parts.append(name)
        return Whole(' | '.join(parts), echoes)
    if form == 'diagnostic':
        kind, message = diagnostic(said)
        return Whole(f'{kind}: {whole([message])}', echoes)
    if form in ('line', 'code', 'summary', 'last'):
        tail = (' at ' + frames[0]) if frames else ''
        w = whole(said)
        return Whole(w + tail, w.echoes) if tail else w
    parts = [whole(said)] if said else []
    return Whole(' '.join(parts + ['in ' + f for f in frames] + [f'(from {whole(c)})' for c in causes] + tests), echoes)


def told(found):
    """What failure() found as the program printed it, on one line, cut to 300 characters: for a person comparing two
    errors, which masked could read the same (`KeyError: <in>` for each of two keys)."""
    said, causes, frames, tests, form = found
    if form == 'tests':
        return cut(' | '.join(f'{name}: {told(sub)}' if sub else name for name, sub in said), 300)

    def line(statement):
        return ' '.join(part.strip() for part in statement if part.strip())
    return cut(' '.join([line(said)] * bool(said) + ['in ' + f for f in frames] + [f'(from {line(c)})' for c in causes]
                        + tests), 300)


def cut(text, size):
    """`text` up to `size` characters; a cut one ends in ... so it does not read as the whole message."""
    return text if len(text) <= size else text[:size] + '...'


@functools.lru_cache(maxsize=64)
def with_any_quote(target):
    """The target as a pattern in which each <str> matches any quoted text (or <str>)."""
    return re.compile(rf'(?:<str>|{QUOTED.pattern})'.join(re.escape(part) for part in target.split('<str>')))


def same(target, outcome):
    """Does a run end as the target did, by its signature? Where the target reads <str> (quoted text too long to be a
    key), any quoted text will do: a message that quotes its input shrinks with it. Before, at 40 characters the
    input read as a key, and the answer stopped at 41 bytes around the 3 that mattered."""
    return outcome == target or '<str>' in target and with_any_quote(target).fullmatch(outcome) is not None


def same_in_full(target, outcome):
    """same(), and a strict fingerprint that matches the target's too (whole_alike). Where the target has none (its
    whole error changed from run to run), the very same fingerprint: same()'s wildcard is safe only with the strict
    check behind it. Without it, `KeyError: <str>` (a long message) took a 0-byte answer's `KeyError: 'currency'`."""
    full = getattr(target, 'full', None)
    if full is None:
        return outcome == target
    return same(target, outcome) and whole_alike(full, getattr(outcome, 'full', None))


def in_full(outcome):
    """An outcome's strict fingerprint and what its <in>s stand for: two runs alike to the letter have the same."""
    full = getattr(outcome, 'full', None)
    return full, getattr(full, 'echoes', ())


def fails_otherwise(target, outcomes):
    """The first of an answer's runs that ends as the target by its signature but not in full, when every run ends
    as the target by its signature; else None (a flaky answer is no reason to search again)."""
    if all(same(target, outcome) for outcome in outcomes):
        return next((outcome for outcome in outcomes if not same_in_full(target, outcome)), None)
    return None


def differs(target):
    """How an answer that fails as the target by its fingerprint can still differ, for the NOT verified line."""
    return 'with another whole error' if getattr(target, 'full', None) is not None else 'not exactly'


def two_errors(target, outcome):
    """The original's error and an answer's as printed, one under the other, for a person to compare."""
    def shown(outcome):
        return getattr(outcome, 'told', None) or cut(getattr(outcome, 'full', None) or outcome, 300)
    return f'  original: {shown(target)}\n  answer:   {shown(outcome)}'


def ends(file):
    """A run's stdout or stderr as text: all of it up to 128 KB, past that its first and its last 64 KB. The last part
    holds a traceback printed at the end; the first one an error printed before a long dump on the same stream, and the
    start of a long line (an exception that echoes a big input)."""
    size = os.fstat(file.fileno()).st_size
    file.seek(0)
    if size <= 2 * KEEP:
        return decoded(file.read())
    head = file.read(KEEP)
    file.seek(size - KEEP)
    return decoded(head, cut_after=True) + '\n...\n' + decoded(file.read(), cut_before=True)


def decoded(data, cut_before=False, cut_after=False):
    """Bytes a program wrote, as text: UTF-8, or else the system's code page. Python on Windows writes to a pipe in
    cp1252, so a curly quote in a message came out as U+FFFD and no longer paired. A part cut from a longer output
    may start or end inside a UTF-8 character: those bytes go first, else the whole part read as the code page, and
    one failure printed after 140 KB of Cyrillic got two fingerprints, as the cut moved with the output's length."""
    text = data
    if cut_before:  # at most 3 bytes of a character begun before the cut (UTF-8's continuation bytes: 0x80-0xBF)
        skip = 0
        while skip < min(3, len(text)) and 0x80 <= text[skip] <= 0xBF:
            skip += 1
        text = text[skip:]
    try:
        return codecs.getincrementaldecoder('utf-8')().decode(text, final=not cut_after)  # leaves a cut character out
    except UnicodeDecodeError:  # a byte the code page has no character for reads \xNN: as U+FFFD, `caf\xe9` and
        return data.decode(locale.getpreferredencoding(False), 'backslashreplace')  # `caf\xe8` were one failure


def kill_tree(proc):
    """Kill a run and everything it started; killing only the parent would leave e.g. `pytest -n 4` workers alive. On
    Windows a run in a Job Object (see windows_jobs) ends with its job, else taskkill ends its tree; on Linux and macOS
    its process group goes, and on Linux what left the group comes back to whittle (see Runner.reap)."""
    job = proc.__dict__.pop('job', None)  # taken once: stop_all() and the run's own thread may both end it
    if job is not None:
        JOBS.end(job)
    elif os.name == 'nt':
        try:
            done = subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            done = None
        if done is None or done.returncode:
            with contextlib.suppress(OSError):
                proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            with contextlib.suppress(OSError):
                proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(5)


def windows_jobs():
    """Windows: a run starts suspended, goes into a Job Object of its own, and only then runs, so all it starts is in
    the job too, and ending the job ends it all at once: a `cmd /c start /b` child outlived its run before (taskkill /T
    found no tree once its parent had ended), and a folder it held stayed. The job is closed with whittle too
    (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE), so a whittle that is killed takes its runs with it. None where Windows has
    no jobs to give: runs then start as before."""
    import ctypes
    from ctypes import wintypes
    k32, ntdll = ctypes.WinDLL('kernel32', use_last_error=True), ctypes.WinDLL('ntdll')
    for name, args in (('CreateJobObjectW', [ctypes.c_void_p, wintypes.LPCWSTR]),
                       ('SetInformationJobObject', [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]),
                       ('AssignProcessToJobObject', [wintypes.HANDLE, wintypes.HANDLE]),
                       ('TerminateJobObject', [wintypes.HANDLE, wintypes.UINT]),
                       ('QueryInformationJobObject', [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                      ctypes.c_void_p]),
                       ('CloseHandle', [wintypes.HANDLE])):
        getattr(k32, name).argtypes = args
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    ntdll.NtResumeProcess.argtypes, ntdll.NtResumeProcess.restype = [wintypes.HANDLE], ctypes.c_long

    class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [('times', ctypes.c_int64 * 2), ('LimitFlags', wintypes.DWORD), ('working_set', ctypes.c_size_t * 2),
                    ('ActiveProcessLimit', wintypes.DWORD), ('Affinity', ctypes.c_size_t), ('classes', wintypes.DWORD * 2),
                    ('io', ctypes.c_uint64 * 6), ('memory', ctypes.c_size_t * 4)]

    class Counts(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [('times', ctypes.c_int64 * 4), ('faults', wintypes.DWORD), ('TotalProcesses', wintypes.DWORD),
                    ('ActiveProcesses', wintypes.DWORD), ('terminated', wintypes.DWORD)]

    class Jobs:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x4  # CREATE_SUSPENDED

        @staticmethod
        def adopt(proc):
            """Put a run started suspended into a new job, then let it run; the job, or None if Windows refused it."""
            job = k32.CreateJobObjectW(None, None)
            limits = Limits(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if job and not (k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                            and k32.AssignProcessToJobObject(job, int(proc._handle))):
                k32.CloseHandle(job)
                job = None
            if ntdll.NtResumeProcess(int(proc._handle)):
                if job:
                    k32.TerminateJobObject(job, 1)
                    k32.CloseHandle(job)
                proc.kill()
                raise OSError(f'Windows did not let {proc.args[0]} start')
            return job or None

        @staticmethod
        def end(job):
            """End every process of a job, wait (up to 5 s) until they have exited and let go of their files."""
            k32.TerminateJobObject(job, 1)
            counts = Counts()
            for _ in range(500):
                if not k32.QueryInformationJobObject(job, 1, ctypes.byref(counts), ctypes.sizeof(counts), None) \
                        or not counts.ActiveProcesses:
                    break
                time.sleep(0.01)
            k32.CloseHandle(job)

    job = k32.CreateJobObjectW(None, None)  # can this process make jobs at all?
    if not job:
        return None
    k32.CloseHandle(job)
    return Jobs


PROGRAM = False  # True when whittle runs as a program, not imported (see Runner.reap)
JOBS = None
if os.name == 'nt':
    with contextlib.suppress(OSError, AttributeError):
        JOBS = windows_jobs()
RUN_MARK = 'WHITTLE_RUN'  # an environment variable each run gets (a uuid, masked in any message): what a run left
#                           behind carries it, so whittle knows whose it is (Linux, see Runner.reap)


def subreaper():
    """Linux: make whittle the child subreaper of all it starts (prctl PR_SET_CHILD_SUBREAPER), so a process a run
    left outside its process group (`setsid x &`, a daemon's double fork) comes back to whittle as its child when its
    parent ends, instead of to init, where nothing could find it: 26 of 26 such processes outlived the search. False
    where that cannot be done (macOS has no subreaper: see the README's Limits)."""
    if not sys.platform.startswith('linux'):
        return False
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


def children():
    """The pids of this process's children (Linux: /proc, of each of its threads)."""
    pids = set()
    with contextlib.suppress(OSError):
        for task in os.listdir('/proc/self/task'):
            with contextlib.suppress(OSError), open(f'/proc/self/task/{task}/children') as f:
                pids.update(int(pid) for pid in f.read().split())
    return pids


def mark_of(pid):
    """The RUN_MARK a process was started with, b'' if none; None if it has exited (a zombie, to be reaped)."""
    try:
        with open(f'/proc/{pid}/stat', 'rb') as f:
            if f.read().rpartition(b')')[2].split()[:1] == [b'Z']:
                return None
        with open(f'/proc/{pid}/environ', 'rb') as f:
            environ = f.read()
    except OSError:
        return None
    return next((entry[len(RUN_MARK) + 1:] for entry in environ.split(b'\0') if entry.startswith(RUN_MARK.encode() + b'=')),
                b'')


class Runner:
    """Runs the user's command and reduces each run to a fingerprint.

    No shell: the words after `--` are passed as they are, `{}` becomes the candidate's path, and when there is no
    `{}` a candidate file is fed on stdin. stdout and stderr go to two temp files, of which at most the first and the
    last 64 KB of each are read (`ends`): a run that floods the terminal cannot fill memory, nor hide an error by
    printing more after it. Every run is kept in `runs` (list.append is atomic, so worker threads
    need no lock), which is also the run count. On POSIX each run leads its own process group, and the whole group is
    killed when the run ends, so a `server &` it left behind cannot pile up over a thousand runs; on Linux what left
    the group too (see reap); on Windows each run has a Job Object (see windows_jobs).
    """

    def __init__(self, cmd, args):
        self.cmd = [shutil.which(cmd[0]) or cmd[0]] + cmd[1:]  # resolves pytest.exe / npm.cmd on Windows
        self.args = args
        self.timeout = args.timeout
        self.runs = []
        self.staged = {}  # per work folder, per file written by stage(): (its bytes, its stamp right after writing)
        self.folders = {}  # per worker thread, its work folder (a new one when a run left the last one unusable)
        self.modes = {}  # per work folder, the mode of each folder in it as stage() left it
        self.latest = {}  # per work folder, the latest file time stage() saw there (see stage)
        self.pool = concurrent.futures.ThreadPoolExecutor(args.jobs)
        self.matcher = args.match and multiprocessing.get_context('spawn').Pool(1, helper_start)  # see matches()
        self.temp = tempfile.mkdtemp(prefix='whittle-')
        self.live = bool(sys.stderr) and sys.stderr.isatty()  # a progress line only on a terminal
        self.status = ''  # what the search is doing, for the progress line
        self.shown = 0.0  # when the progress line was last drawn
        self.width = 0  # its length then, so a shorter line can cover it
        self.lock = threading.Lock()
        self.told = False  # whether the 'no timeout, still waiting' line was shown
        self.closing = False  # set by close(): no new run may start
        self.stopped = False  # set when Ctrl-C or --max-runs ended the search: nothing more is searched
        self.interrupted = False  # set when Ctrl-C ended the search: exit 130 at once, no verification runs
        self.source = None  # the input (a Source), for the strict fingerprint; None: none is made (check)
        self.why = 'Ctrl-C'  # what stopped whittle, when something did (a signal's name: see main)
        self.signalled = 0  # the number of the signal (SIGTERM, SIGHUP) that stopped whittle, if one did
        self.spawning = threading.Lock()  # a run starts, or reap() looks at whittle's children: one at a time
        self.alive = set()  # the runs started and not yet ended
        self.reaping = PROGRAM and subreaper()  # Linux, as a program only (see reap)
        self.own = children() if self.reaping else set()  # whittle's own helpers (--match's), never reaped
        self.inputs = None  # InputScope: files belonging to the input whose stack frame line numbers stay masked

    def run(self, arg=None, cwd=None, env=None):
        """Run the command once; return (fingerprint, seconds)."""
        feed = arg and os.path.isfile(arg) and not any('{}' in word for word in self.cmd)
        mark = str(uuid.uuid4())  # a uuid: masked in any message that prints the environment
        env = dict(env or os.environ, PYTHONDONTWRITEBYTECODE='1', **{RUN_MARK: mark})  # a stale .pyc must never hide
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, \
                open(arg if feed else os.devnull, 'rb') as stdin:                    # a candidate's edit
            if self.closing:
                raise Stop
            start = time.monotonic()
            with self.spawning:
                proc = subprocess.Popen([word.replace('{}', arg or '{}') for word in self.cmd], stdin=stdin,
                                        stdout=out, stderr=err, cwd=cwd, env=env,
                                        **({'creationflags': JOBS.flags} if JOBS else NEW_GROUP))
                job = JOBS and JOBS.adopt(proc)
                if job:
                    proc.job = job
                proc.started, proc.mark = start, mark  # for the notice in map(); for reap()
                self.alive.add(proc)
                self.runs.append(proc)
            if self.closing:  # close() began while it started: it may have missed this run, so it ends here
                kill_tree(proc)
            self.progress()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(self.timeout)
            code = proc.poll()  # None: still running when the timeout came
            if code is None or os.name != 'nt' or 'job' in proc.__dict__:  # on Windows without a job only a hung
                kill_tree(proc)                                                # run: taskkill per run would be slow
            self.alive.discard(proc)
            self.reap()
            return self.fingerprint(code, ends(out) + '\n' + ends(err)), time.monotonic() - start

    def reap(self, every=False):
        """Linux: end what ended runs left behind. Whittle is their subreaper (see subreaper), so a process a run left
        outside its process group comes back to whittle as a child: killed when it carries the RUN_MARK of a run that
        has ended, or none while no run is going (a run that emptied its environment), or at the end (`every`); one
        that has exited is reaped. In rounds, as what they started comes back in turn. Only in whittle run as a program:
        a process that imports whittle has children of its own."""
        if not self.reaping:
            return
        with self.spawning:
            for _ in range(100):
                own = self.own | {worker.pid for worker in getattr(self.matcher, '_pool', None) or ()}  # --match's
                stray = children() - own - {proc.pid for proc in self.alive}
                marks = {proc.mark.encode() for proc in self.alive}
                killed = False
                for pid in stray:
                    mark = mark_of(pid)
                    ends = mark is not None and (every or (mark not in marks if mark else not marks))
                    if ends:
                        with contextlib.suppress(OSError):
                            os.killpg(pid, signal.SIGKILL)  # its own group, if it made one (setsid)
                        with contextlib.suppress(OSError):
                            os.kill(pid, signal.SIGKILL)
                        killed = True
                    if mark is None or ends:
                        with contextlib.suppress(OSError):
                            os.waitpid(pid, os.WNOHANG)
                if not killed:
                    return
                time.sleep(0.005)  # then reap them, and take what they started, which comes back to whittle now

    def fingerprint(self, code, text):
        """pass, timeout, or exit/signal + the failure's signature; --match and --any-failure replace the last part.
        Once shrink or diff has set `source` (the input), a failure carries its strict fingerprint too."""
        if self.args.match:
            return 'output matches' if self.matches(text) else 'no match'
        if code is None:
            return 'timeout'
        if code == 0:
            return 'pass'
        if self.args.any_failure:
            return 'failure'
        how = f"{'exit' if code > 0 else 'signal'} {abs(code)}: "  # a negative code: the signal that ended it (POSIX)
        found = failure(text, self.inputs)
        outcome = Outcome(how + render(found))
        kind = 'exit code' if code > 0 else 'signal'
        outcome.basis = {'code': f'{kind} only', 'summary': f'{kind} and summary line only',
                         'last': f'{kind} and last line only'}.get(found[4])
        if self.source is not None:
            full = render_in_full(found, self.source)
            outcome.full, outcome.told = Whole(how + full, full.echoes), how + told(found)
        return outcome

    def matches(self, text):
        """--match searches in a helper process: a pattern that backtracks without end (`(a+)+b` on a long run of a's)
        holds Python's lock, so in this process nothing could stop it, Ctrl-C included. Windows CRLF becomes LF first so
        `$` matches line ends as on Linux (`--match '^ERROR_42$'` missed `ERROR_42\\r\\n`). After MATCH_LIMIT seconds
        whittle says so and ends; it looks every 0.2 s whether Ctrl-C or the end of the search came first."""
        job, start = self.matcher.apply_async(found, (self.args.match, text.replace('\r\n', '\n'))), time.monotonic()
        while True:
            try:
                return job.get(0.2)
            except multiprocessing.TimeoutError:
                if self.closing:
                    raise Stop from None
                if time.monotonic() - start > MATCH_LIMIT:
                    raise SystemExit(f'whittle: --match {self.args.match.pattern!r} searched one output for over '
                                     f'{MATCH_LIMIT} s: a pattern with a repeat inside a repeat, like (a+)+, can take '
                                     'forever on a long line; write it without one') from None

    def repeat(self, attempt, candidate):
        """Run one candidate --runs times in parallel: a list of (fingerprint, seconds)."""
        return self.map(lambda _: attempt(candidate), range(self.args.runs))

    def map(self, fn, items):
        """fn over items on the pool, results in order. It waits a second at a time, not in one call: on Windows,
        before Python 3.14, Ctrl-C cannot break a single long wait. While no timeout is set (the first runs, or
        check without --timeout), a run still going after NOTICE seconds gets one line saying so, so a command that
        hangs is never a silent wait."""
        futures = [self.pool.submit(fn, item) for item in items]
        try:
            while concurrent.futures.wait(futures, timeout=1).not_done:
                if self.timeout is None and not self.told and self.oldest_run() > NOTICE:
                    self.told = True
                    sys.stderr.write(f'whittle: a run has gone on for {NOTICE} s and there is no --timeout, so '
                                     'whittle waits for it; if the command hangs, stop whittle (Ctrl-C) and give '
                                     '--timeout SECONDS: a run that goes past it then counts as the failure "timeout"\n')
                    sys.stderr.flush()
        except BaseException:  # Ctrl-C: what has not started yet never starts
            for future in futures:
                future.cancel()
            raise
        return [future.result() for future in futures]

    def progress(self, status=None):
        """Keep one line on the terminal up to date, at most once a second, so a long search is visibly alive; a new
        status draws at once, and '' clears the line. Only on a terminal: a log, a pipe or a test sees nothing."""
        if not self.live:
            return
        with self.lock:
            if status is not None:
                self.status = status
            elif time.monotonic() - self.shown < 1:
                return
            self.shown = time.monotonic()
            line = f'  {self.status}, {len(self.runs):,} runs so far' if self.status else ''
            if line or self.width:
                sys.stderr.write('\r' + line.ljust(self.width) + ('' if line else '\r'))
                sys.stderr.flush()
            self.width = len(line)

    def fewer_jobs(self, jobs):
        """Run at most `jobs` at a time from here on; True if that is fewer than before. Only before the first run."""
        if jobs >= self.args.jobs:
            return False
        self.pool.shutdown()
        self.pool = concurrent.futures.ThreadPoolExecutor(jobs)
        self.args.jobs = jobs
        return True

    def oldest_run(self):
        """How many seconds the longest-running run still going has run (0 when none is): many short runs one
        after another add up to no hang."""
        return max((time.monotonic() - proc.started for proc in self.runs if proc.poll() is None), default=0)

    def stop_all(self):
        """Ctrl-C or --max-runs: kill every run still alive, so no orphan keeps the machine busy."""
        for proc in [p for p in self.runs if p.poll() is None]:
            kill_tree(proc)

    def close(self):
        """Cancel what is queued, kill what still runs, wait for its threads, delete the work folders.

        Waiting first matters on Windows, which will not delete a file a thread still has open; and a run may have
        left read-only files (git's objects are), which rmtree will not delete there as they are."""
        self.closing = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.stop_all()
        self.pool.shutdown()  # quick: every run it waits for is dead, every search looks at `closing` every 0.2 s
        if self.matcher:
            self.matcher.terminate()  # and with it a search that would never end
            self.matcher.join()
        self.reap(every=True)
        rmtree(self.temp)


QUIET = None  # in the helper process: where faulthandler writes (nowhere)


def helper_start():
    """In the helper process, once: Ctrl-C is whittle's to handle, and faulthandler gets a file to write to."""
    global QUIET
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    QUIET = open(os.devnull, 'w')


def found(pattern, text):
    """In the helper process: whether a run's output holds --match's pattern. A search still going MATCH_LIMIT + 5 s
    later ends the helper itself (faulthandler's own thread needs no Python lock), so a runaway search cannot outlive
    a whittle that was killed before it could end it: one went on for 12 minutes, holding a test's pipes open."""
    faulthandler.dump_traceback_later(MATCH_LIMIT + 5, exit=True, file=QUIET)
    try:
        return pattern.search(text) is not None
    finally:
        faulthandler.cancel_dump_traceback_later()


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


CHECKS = {'shrink': 1, 'diff': 3}  # an answer's check, in --runs: shrink runs it; diff runs it, BAD without it, GOOD


def search_cap(runner):
    """How many runs in all the search may have reached when it stops (None: no --max-runs): --max-runs is a cap on
    every run, the first runs and the answer's check included, so the search stops where the check still fits.
    Before, the check, and a second search's run of the original, ran on top: --max-runs 8 made 15 runs."""
    args = runner.args
    if not args.max_runs:
        return None
    return args.max_runs - CHECKS.get(getattr(args, 'mode', None), 0) * getattr(args, 'runs', 0)


def ddmin(units, fails, runner, on_better):
    """Delta debugging: return a 1-minimal subset of `units` (which must fail as a whole) that still fails.

    ddmin splits the units into n chunks and tests each chunk, then each complement. The first candidate that still
    fails becomes the new set; when none fails it splits twice as fine, and it stops when no single unit can go, so
    the answer is 1-minimal: removing any one unit makes the failure disappear. Candidates are tuples of the units'
    original indices, so the cache knows a subset however ddmin reached it. A round's candidates run in parallel, but
    the winner is always the first failing one in list order: the answer never depends on -j or on timing.
    """
    cache = {}  # key(candidate) -> does it fail?

    def key(candidate):
        """A candidate's 16-byte digest. Keeping and re-hashing the tuples themselves cost memory and time that grew
        with the square and the cube of the input (4,000 units no run could shrink: 261 MB, 235 s of search alone)."""
        return hashlib.blake2b(array.array('q', candidate).tobytes(), digest_size=16).digest()

    def first_failing(candidates):
        """The first candidate in order that fails, running only as many as it takes to know which: the next -j
        untested ones at a time. Candidates are read as they are needed, so a round never holds all of them."""
        candidates = iter(candidates)
        ahead = collections.deque()  # (key, candidate) read but not yet known to pass, in order
        while True:
            while len({k for k, _ in ahead if k not in cache}) < runner.args.jobs:
                candidate = next(candidates, None)
                if candidate is None:
                    break
                ahead.append((key(candidate), candidate))
            while ahead and ahead[0][0] in cache:
                k, candidate = ahead.popleft()
                if cache[k]:
                    return candidate
            if not ahead:
                return None
            cap = search_cap(runner)
            if cap is not None and len(runner.runs) >= cap:
                raise Stop
            room = runner.args.jobs if cap is None else cap - len(runner.runs)
            batch = {}
            for k, candidate in ahead:
                if k not in cache and len(batch) < min(room, runner.args.jobs):  # -j never runs past --max-runs
                    batch[k] = candidate
            cache.update(zip(batch, runner.map(fails, batch.values())))

    units = tuple(units)
    n = 2  # how many chunks the units are split into
    while units:  # the empty set goes first in every round: tested once, then answered by the cache
        size = len(units)
        cuts = [i * size // n for i in range(n + 1)]
        chunks = [units[cuts[i]:cuts[i + 1]] for i in range(n)] if size > 1 else []
        rests = (units[:cuts[i]] + units[cuts[i + 1]:] for i in range(n) if n > 2)  # complements, made one at a time
        hit = first_failing(itertools.chain([()], chunks, rests))
        if hit is not None:
            on_better(hit)
            n = 2 if hit in chunks else max(n - 1, 2)  # after a complement, keep the granularity
            units = hit
        elif n < size:
            n = min(2 * n, size)
        else:
            break
    return units


def reduce(runner, rounds, kept, fails_on, save):
    """Run ddmin once per round and return the units kept at the end.

    Each round regroups what the last one kept into (units, removable) groups, finer each time (shrink: blocks,
    lines, tokens; diff: files, hunks, blocks, lines); only removable groups can go. Every smaller failing case is
    saved at once, so Ctrl-C or --max-runs still leaves the best answer found so far.
    """
    def pick(chosen):
        """The units of every fixed group and of the chosen removable ones (a set of group numbers), in order."""
        picked = []
        for i, (units, removable) in enumerate(groups):
            if not removable or i in chosen:
                picked.extend(units)
        return picked

    def fails(chosen):
        return fails_on(pick(set(chosen)))

    def better(chosen):
        """A smaller failing case: it becomes `kept`, and is saved at once."""
        nonlocal kept
        kept = pick(set(chosen))
        save(kept)
        runner.progress(f'round {number} of {len(rounds)}: {len(kept):,} pieces left')

    try:
        for number, regroup in enumerate(rounds, 1):
            runner.progress(f'round {number} of {len(rounds)}: {len(kept):,} pieces left')
            groups = regroup(kept)
            removable = [i for i, (_, can_go) in enumerate(groups) if can_go]
            better(ddmin(removable, fails, runner, better))
    except (Stop, KeyboardInterrupt) as stop:
        runner.stopped = True
        if isinstance(stop, KeyboardInterrupt):
            runner.interrupted = True
        runner.stop_all()
        runner.progress('')
        print('stopped early: reporting the smallest failing case found so far')
    runner.progress('')
    return kept


def each(units):
    """A round in which every unit is a removable group of its own."""
    return [([unit], True) for unit in units]


def hint(runner, target):
    """For a failure that does not depend on the input, what may cause it in how whittle was called, else '': a
    --timeout too short for the program, or a `{}` inside a word (code such as `d={}`) taken for the input's place."""
    text = ''
    if target == 'timeout':
        text += f'\nevery run went past --timeout {runner.timeout:g} s: if the program does not hang, raise --timeout'
    inside = [word for word in runner.cmd if '{}' in word and word != '{}']
    if inside:
        text += (f"\n`{{}}` inside {cut(inside[0], 40)!r} was replaced by the input's path too: if that is code, "
                 'not a path, put the code in a file')
    return text


def trust(runner, args, what, attempt, candidate):
    """Run the failing case --runs times and return its fingerprint; refuse to start on a flaky or passing case.
    Unless --timeout was given, the slowest of these runs sets the timeout for every later run. A strict fingerprint
    that changes from run to run (a random value in a message) cannot judge an answer: it is dropped, and said so."""
    results = runner.repeat(attempt, candidate)
    outcomes = {fp for fp, _ in results}
    if outcomes == {'no match'}:  # --match missed: do not say "passes" when the command exited non-zero
        raise SystemExit(f'whittle: --match {args.match.pattern!r} was not found in the output of {what} in all '
                         f'{args.runs} runs, so there is nothing to find')
    if outcomes == {'pass'}:
        raise SystemExit(f'whittle: {what} passes in all {args.runs} runs, so there is nothing to find')
    if len(outcomes) > 1:
        raise SystemExit(f'whittle: {what} ends in more than one way: {" | ".join(sorted(outcomes))}\n'
                         'see `whittle check` for how often each happens, or use --match or --any-failure')
    if runner.timeout is None:
        runner.timeout = 3 * max(seconds for _, seconds in results) + 1  # later runs: 3x the slowest, plus 1 s
    target = outcomes.pop()
    if len({in_full(fp) for fp, _ in results}) > 1:
        print('the whole error changes from run to run, so only its fingerprint is compared')
        target.full = None
    return target


def steady(runner, attempt, candidate, target):
    """Before a second search: run the original again, --runs times. Its whole error must still be the one trust()
    saw, else it changes from run to run after all (a set in a message is printed in an order that changes with each
    process's string hashes: three runs agree one time in four) and is dropped, as there. False when it is."""
    again = [fp for fp, _ in runner.repeat(attempt, candidate)]
    if all(in_full(fp) == in_full(target) for fp in again if fp == target):
        return True
    print('the whole error changes from run to run, so only its fingerprint is compared')
    target.full = None
    return False


def search_again(runner, attempt, original, target, ended, what):
    """After the check of the first answer (`ended`: its runs), whether to search again comparing whole errors: the
    first run that fails as the target by its fingerprint but not in full, said with both errors, else None. When the
    original's whole error proves to change from run to run (steady), whole errors are not compared, fingerprints are,
    exactly: an answer that matched only through same()'s <str> is searched again too."""
    other = fails_otherwise(target, ended)
    cap = search_cap(runner)  # the original's runs again and one search run must fit under it
    if other is None or runner.stopped or cap is not None and len(runner.runs) + runner.args.runs + 1 > cap:
        return None
    if steady(runner, attempt, original, target):
        print(f'{what} fail as the target by its fingerprint, but with another whole error:\n'
              f'{two_errors(target, other)}\nso whittle searches again from the start, comparing whole errors')
        return other
    other = fails_otherwise(target, ended)
    if other is not None:
        print(f'{what} fail as the target by its fingerprint, but not exactly:\n{two_errors(target, other)}\n'
              'so whittle searches again from the start, comparing fingerprints exactly')
    return other


def stage(runner, files, seed=None):
    """Write a candidate's files ({relative path: bytes}, None: absent) into this worker thread's own folder, which
    then holds them and nothing else: each run sees only its candidate.

    Parallel runs never see each other's candidates. In tree modes every file of GOOD (`seed`) that a run changed (a
    test that rewrites its fixture) is written again before the next run, so no run can change a later run's answer.
    A file counts as changed when its modification time, size or mode is not what it was right after whittle wrote
    it (as make decides, plus the size for clocks too coarse to tell two writes apart and the mode for a read-only
    mark), or on Linux and macOS its change time (a run that writes the same size and sets the old modification time
    back). A file whose times are as late as the latest whittle wrote may have been rewritten within the same tick of
    the clock (about 4 ms on Linux: a fast program rewrote one in place, 6 runs in 15 saw it), so its bytes are
    compared, as git does for a racily clean file. Checking 629 files of pytest by stamp takes 0.02 s, writing them
    all before every run took 0.4 s; the stamps come from one walk of the folder (2,000 files on Windows: 2.5 ms).
    What a run made goes before the next one: new files and links, new folders, and the mode of a folder it changed
    (chmod 555): a run that left a read-only out.log made the next one fail to append, another failure. Where that
    cannot be done (a folder it made unreadable), the thread takes a new folder and the old one goes at the end.
    Every file is closed before the run starts (Windows will not let a program open a file still open for writing).
    """
    wanted = {**(seed or {}), **files}
    ident = threading.get_ident()
    try:
        return restage(runner, runner.folders.setdefault(ident, os.path.join(runner.temp, str(ident))), wanted)
    except OSError:
        runner.folders[ident] = tempfile.mkdtemp(dir=runner.temp)
        return restage(runner, runner.folders[ident], wanted)


def restage(runner, folder, wanted):
    """stage() in `folder`: put back what the last run there changed, remove what it made."""
    os.makedirs(folder, exist_ok=True)
    staged = runner.staged.setdefault(folder, {})  # relative path -> (the bytes whittle wrote; their stamp)
    modes = runner.modes.setdefault(folder, {})  # relative folder ('' itself) -> its mode as whittle left it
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
    since = runner.latest.get(folder)

    def unchanged(path, data):
        written = staged.get(path)
        if written is None or written[0] is not data and written[0] != data or written[1] != stamps.get(path):
            return False
        stamp = written[1]  # as late as whittle's latest write: a rewrite in the same tick keeps every time
        if since is None or max(stamp[0], stamp[2]) < since:
            return True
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
    if changed or touched:
        stamps, folders, _ = survey(folder)  # read back the same way they will be checked
        for path, data in changed:
            staged[path] = data, stamps.get(path)
        modes.clear()
        modes.update(folders)
        runner.latest[folder] = max((max(stamp[0], stamp[2]) for stamp in stamps.values()), default=None)
    return folder


def survey(folder):
    """What a work folder holds, from one walk: ({file: stamp}, {folder: mode}, [link to a folder]), each by its path
    relative to `folder` with /, the folder itself as ''. A stamp is (modification time in ns, size, change time in ns
    (Windows: creation), mode); a file is anything not a folder (a link to a file, a pipe), read without following
    it. A link to a folder (a junction too, which Python does not call a link) is not entered: a run may have made it."""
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
                    stamps[relative + entry.name] = info.st_mtime_ns, info.st_size, info.st_ctime_ns, info.st_mode
    return stamps, folders, links


def indent(line):
    """How far a line is indented; None for a blank line, which belongs to whatever block surrounds it."""
    return len(line) - len(line.lstrip()) if line.strip() else None


def blocks(units, level, line=lambda unit: unit):
    """Groups of `units` (lines, or diff edits with `line` giving each one's line) where each multi-line block at
    this indentation level is one removable piece.

    Grammar-free hierarchical delta debugging: a block is a line, every deeper-indented line after it, and a closing
    line at its own indent that starts with ) ] or } (JSON, C and JS close that way; Python and YAML do not; so
    `} else {` keeps an if and its else together). A closing line of closers alone (`}`, `},`) ends the block, so in
    a JSON array whose items are not indented the last item does not take the array's `]`. A `{` alone on the next
    line belongs to the block too (C in the Allman or GNU style), unless the line before it ends open or complete
    (`[`, `(`, `,`, `;`). Removing a block removes its whole subtree, so a 300-line
    function or JSON object goes in one step and the input stays well-formed far more often than when lines are cut
    at random. Works on any indented text, no parser needed.
    Single lines are left to the line pass. Diffs use it too, so an added `if` and its body can go in one step
    (without it, pytest #15412 kept `if ...:` `raise TypeError(` `)` skeletons: each line alone was needed).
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


def shrink(args, runner):
    """Shrink one input file. Rounds go from coarse to fine (blocks by indentation level, shallow to deep, then lines,
    then tokens), each working on what the last one kept; the candidate keeps the file's name, extension included.

    Removing the last item of a list leaves a comma before the closing bracket, which JSON and most formats reject,
    so `glue` drops such dangling commas from every candidate, unless the original file has some of its own (Python
    tuples, CSV), which are left exactly as written. On the JSON fixture: 24 bytes in 356 runs instead of 38 in 941.
    There is no byte round: on the JSON fixture it removed nothing and cost 13 % of the runs (measured 2026-12-18).
    The answer goes to FILE.whittled.EXT: FILE.min.EXT is often a real minified file that must not be overwritten.
    """
    path = args.inputs[0]
    if os.path.isdir(path):
        raise SystemExit(f'whittle: {path} is a folder; shrink takes one file (diff GOOD BAD compares two folders)')
    regular(path)
    original = pathlib.Path(path).read_bytes()
    name = os.path.basename(path)
    keep_commas = bool(DANGLING.search(original))
    stem, ext = os.path.splitext(path)
    out = pathlib.Path(f'{stem}.whittled{ext}')  # crash.json -> crash.whittled.json
    if out.exists() and not (out.is_file() and os.access(out, os.W_OK)):  # found before the search, not after it: a
        raise SystemExit(f'whittle: the answer goes to {out}, which is a folder or read-only, or a pipe or a device; '
                         'move it out of the way')  # a pipe no one reads (mkfifo) hung whittle at its first save

    def glue(units):
        """A candidate's bytes from its units, without the dangling commas a removal left behind."""
        data = b''.join(units)
        return data if keep_commas else DANGLING.sub(rb'\1', data)

    def attempt(data):
        folder = stage(runner, {name: data})
        return runner.run(os.path.join(folder, name))

    def tokens(kept):
        """Every run of letters, of digits or of spaces, and every other byte, is a unit (so `line_137421_BOOM_xx`
        can shrink to `BOOM`; as one word it could only go whole). A run of letters or digits longer than 64 is cut into
        pieces of 64 (a run of blanks is not: on 100 KB of them that made no difference)."""
        return each(re.findall(rb'[A-Za-z]{1,64}|[0-9]{1,64}|\s+|[^A-Za-z0-9\s]', glue(kept)))

    def letters(kept):
        """The last round: a run of more than 16 letters, digits or blanks left (`aaa...BOOM...bbb`, a word the token
        round could only keep whole; a tab inside 100 KB of spaces) is split into its bytes, so a culprit inside it
        shrinks to itself. Other tokens stay units. With no such run left the round has nothing to remove and runs
        nothing."""
        units = re.findall(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]', glue(kept))
        long = [len(unit) > 16 and (unit.isalnum() or unit.isspace()) for unit in units]
        if not any(long):
            return [(units, False)]
        return [([piece], True) for unit, split in zip(units, long)
                for piece in ([unit[i:i + 1] for i in range(len(unit))] if split else [unit])]

    def fails(kept):
        return alike(target, attempt(glue(kept))[0])

    def checkpoint(data):
        with contextlib.suppress(OSError):  # a locked or unwritable answer file never aborts the search
            write_file(out, data)

    def save(kept):
        checkpoint(glue(kept))

    def bare(kept):
        """After the search: only the tokens whose removal leaves a dangling comma (which the tidy took away, so the
        removal was tried as `KEEP}`), each to be tried as it is. Other removals were tried already."""
        return [([unit], bool(DANGLING.search(b''.join(kept[max(0, i - 2):i] + kept[i + 1:i + 3]))))
                for i, unit in enumerate(kept)]

    def fails_bare(kept):
        return alike(target, attempt(b''.join(kept))[0])

    def save_bare(kept):
        checkpoint(b''.join(kept))

    def search():
        """Shrink the original as far as runs that end `alike` the target allow: the rounds, then the comma pass."""
        lines = original.splitlines(True)
        kept = reduce(runner, nested(lines) + [each], lines, fails, save)
        if not runner.stopped:
            b_rounds = bracket_rounds(glue(kept))
            if b_rounds:
                kept = reduce(runner, b_rounds, [glue(kept)], fails, save)
        if not runner.stopped:
            kept = reduce(runner, [tokens, letters], kept, fails, save)
        data = glue(kept)
        if not keep_commas and not runner.stopped:  # a removal the tidy changed may fail as it is: `KEEP,}`, not `KEEP}`
            units = re.findall(rb'[A-Za-z]+|[0-9]+|\s+|[^A-Za-z0-9\s]', data)
            kept = reduce(runner, [bare], units, fails_bare, save_bare)
            if len(kept) < len(units) and not runner.stopped:  # one went as it is: now 1-minimal without the tidy too
                kept = reduce(runner, [each], kept, fails_bare, save_bare)
            data = b''.join(kept)
        return data

    runner.source = Source(decoded(original))
    runner.inputs = InputScope(runner.temp, paths=[path, out], names=[name, out.name])
    target = trust(runner, args, path, attempt, original)
    basis = getattr(target, 'basis', None)
    target_note = f'; compared by {basis}' if basis else ''
    print(f'target: {target}  (the same in {args.runs}/{args.runs} runs{target_note})')
    replaced = ' (replacing the file that was there)' if out.exists() else ''
    alike = same if getattr(target, 'full', None) is not None else same_in_full  # the search compares signatures
    save_error, kept_name = None, False
    while True:  # (exactly when there is no strict fingerprint: --match, a timeout too); the check, strict ones too
        data = search()
        searched = len(runner.runs)  # the runs that found it, as diff counts them; the check's runs are the N/N below
        if runner.interrupted:
            ended = []
            try:
                write_file(out, data)
            except OSError as error:
                save_error = error
            break
        save_error = None
        try:
            write_file(out, data)
        except OSError as error:
            save_error = error
            ended = [fp for fp, _ in runner.repeat(attempt, data)]
            break

        def run_saved(saved_path):
            """The saved answer under its own name, and inside its own `.whittled` folder once it keeps the original
            name (a tool may care: javac, rustc), in a run folder like every other run's: never in the user's folder,
            where what a run makes beside it would stay and reach the next run."""
            relative = f'{saved_path.parent.name}/{saved_path.name}' if kept_name else saved_path.name
            folder = stage(runner, {relative: data})
            return runner.run(os.path.join(folder, *relative.split('/')))

        ended = [fp for fp, _ in runner.repeat(run_saved, out)]
        if sum(same_in_full(target, fp) for fp in ended) == args.runs:
            break
        probe = attempt(data)[0]
        if not kept_name and same_in_full(target, probe):
            # Content fails as target under the original name, only the `.whittled.` filename broke the tool (javac, rustc)
            if not replaced:
                with contextlib.suppress(OSError):
                    out.unlink()
            alt_dir = pathlib.Path(f'{stem}.whittled')
            if alt_dir.exists() and not alt_dir.is_dir():
                alt_dir = pathlib.Path(f'{stem}.whittled.d')
            alt_out = alt_dir / name
            alt_replaced = ' (replacing the file that was there)' if alt_out.exists() else ''
            try:
                alt_dir.mkdir(parents=True, exist_ok=True)
                write_file(alt_out, data)
            except OSError as error:
                save_error = error
                break
            out, replaced, kept_name = alt_out, alt_replaced, True
            runner.inputs.add_path(alt_out)
            ended = [fp for fp, _ in runner.repeat(run_saved, out)]
            break
        if alike is not same_in_full and same(target, probe) and not all(same(target, fp) for fp in ended):
            ended = [probe] + [fp for fp, _ in runner.repeat(attempt, data)][:args.runs - 1]
        if alike is same_in_full or search_again(runner, attempt, original, target, ended, f'{len(data):,} bytes') is None:
            break
        alike = same_in_full  # once: a second answer that fails otherwise is NOT verified
    other = fails_otherwise(target, ended) if not runner.interrupted else None
    confirmed = sum(same_in_full(target, fp) for fp in ended)
    kept_note = ' (kept original name)' if kept_name else ''
    where = '; not saved' if save_error else f'; saved to {out}{kept_note}{replaced}'
    vtag = f'verified (by {basis})' if basis else 'verified'
    print(f'{len(original):,} bytes -> {len(data):,} bytes ({100 * len(data) / max(1, len(original)):.3g} %) in '
          f'{searched} runs{where}\n'
          + (f'not verified: stopped by {runner.why}' if runner.interrupted else
             f'{vtag}: fails as the target in {confirmed}/{args.runs} runs' if confirmed == args.runs else
             f'NOT verified: the answer fails as the target by its fingerprint in {args.runs}/{args.runs} runs, but '
             f'{differs(target)}:\n{two_errors(target, other)}' if other is not None else
             f'NOT verified: the answer fails as the target in {confirmed}/{args.runs} runs, so the failure is flaky '
             '(`whittle check` shows how often) or depends on something outside the input'))
    if not data and confirmed == args.runs:  # say so: an answer of nothing reads like a bug in whittle otherwise
        print('an empty input fails the same way, so this failure does not depend on the input' + hint(runner, target))
    if len(data) <= 400 or save_error:  # never lose the answer when saving failed
        print('---\n' + data.decode('utf-8', 'replace').replace('\r\n', '\n'))  # print writes \n as \r\n on Windows
    if save_error:
        print(f'whittle: could not write {out}: {save_error.strerror or save_error}', file=sys.stderr)
    return 130 if runner.interrupted else 0 if confirmed == args.runs and not save_error else 1


def load(spec, name=None, skipped=None):
    """One side of a diff as {path: bytes}: a file (stored under `name` if given), a directory, or a git revision.
    What a tree holds that is not copied (a link to a folder or to nowhere, a pipe, a device; in a revision a link or
    a submodule) is added to `skipped`, by its path, so whittle can say so: a GOOD and a BAD that differed only there
    read "BAD passes", with no word why.

    A revision is read by revision(), from git's own objects.
    """
    if not spec:
        raise SystemExit('whittle: the file name is empty')
    skipped = [] if skipped is None else skipped
    if os.path.isfile(spec):
        return {name or os.path.basename(spec): pathlib.Path(spec).read_bytes()}
    if os.path.isdir(spec):
        paths = []
        for top, folders, names in walk(spec, skipped):
            for name in names:
                if name != '.git':
                    (paths if os.path.isfile(os.path.join(top, name)) else skipped).append(pathlib.Path(top, name))
        paths.sort()
        skipped[:] = [pathlib.Path(path).relative_to(spec).as_posix() for path in skipped]
        with concurrent.futures.ThreadPoolExecutor(READERS) as readers:
            contents = readers.map(pathlib.Path.read_bytes, paths)
            return {p.relative_to(spec).as_posix(): data for p, data in zip(paths, contents)}
    return revision(spec, skipped)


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
            raise SystemExit(f'whittle: {spec} is {kind} here and also a git revision; whittle reads it as the {kind[2:]}: '
                             'rename that, or name the revision another way (its commit id, refs/heads/...)')
    if 'a file' in kinds:
        raise SystemExit(f'whittle: GOOD is {kinds[0]} and BAD is {kinds[1]}; diff compares two files, or two trees '
                         '(folders or git revisions)')


def git(spec, *args, data=None):
    """Run git to read the revision `spec`: its output, or one sentence saying why not, with what git said."""
    try:
        done = subprocess.run(['git', *args], input=data, capture_output=True)
    except FileNotFoundError:
        raise SystemExit(f'whittle: {spec} is not a file or a directory, and git is not installed to read it as '
                         'a revision') from None
    if done.returncode:
        said = (done.stderr.decode('utf-8', 'replace').strip().splitlines() or [''])[-1]
        raise SystemExit(f'whittle: {spec} is not a file, a directory or a git revision of the repository here'
                         + (f'\ngit says: {said}' if said else ''))
    return done.stdout


def revision(spec, skipped=None):
    """A git revision as {path: bytes}: the folder whittle runs in, as the revision holds it, read from git's objects
    byte for byte (`git ls-tree`, then `git cat-file --batch`), so no checkout is touched. `git archive` would leave
    out files marked export-ignore and rewrite export-subst ones. Links and submodules are skipped. Names that would
    land outside the work folder (absolute, or with ..) are refused, so a hostile tree cannot write anywhere else."""
    if spec.startswith('-'):  # git would read it as an option
        raise SystemExit(f'whittle: {spec} is not a file, a directory or a git revision of the repository here')
    skipped = [] if skipped is None else skipped
    blobs = []  # (object id, name)
    for entry in git(spec, 'ls-tree', '-r', '-z', spec).split(b'\0'):
        if entry:
            info, name = entry.split(b'\t', 1)
            mode, kind, oid = info.split()
            if kind == b'blob' and mode != b'120000':  # 120000 is a link; a submodule is a commit, not a blob
                blobs.append((oid, name.decode('utf-8', 'surrogateescape')))
            elif kind != b'tree':
                skipped.append(name.decode('utf-8', 'surrogateescape'))
    if any(escapes(name) for _, name in blobs):
        raise SystemExit(f'whittle: {spec} holds paths outside its own tree; refusing to write them')
    held = [(name, why) for _, name in blobs for why in [unwritable(name)] if why] if os.name == 'nt' else []
    if held:  # such a name is fine on Linux; Windows would write another file, a stream or a device instead
        raise SystemExit(f'whittle: {spec} holds {held[0][0]}, a name with {held[0][1]}; git refuses it on Windows '
                         'too: run whittle on Linux or WSL for it')
    out, at, files = git(spec, 'cat-file', '--batch', data=b''.join(oid + b'\n' for oid, _ in blobs)), 0, {}
    for _, name in blobs:  # each object comes back as "<id> blob <size>\n<bytes>\n"
        start = out.index(b'\n', at) + 1
        head = out[at:start].split()
        if head[1:2] != [b'blob']:  # "<id> missing": a partial clone that is offline does not hold it
            said = b' '.join(head).decode('utf-8', 'replace')
            raise SystemExit(f'whittle: git could not read {name} in {spec}: {said}')
        size = int(head[2])
        files[name] = out[start:start + size]
        at = start + size + 1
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


def linked(path):
    """Is this folder a link to another one (a symlink, or a junction on Windows)?"""
    info = os.lstat(path)
    tag = getattr(info, 'st_reparse_tag', 0)  # Windows only, as are the IO_REPARSE_TAG_* names: read them only then
    return stat.S_ISLNK(info.st_mode) or bool(tag) and tag in (stat.IO_REPARSE_TAG_MOUNT_POINT, stat.IO_REPARSE_TAG_SYMLINK)


DEVICES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$', *(f'{port}{n}' for port in ('COM', 'LPT') for n in range(1, 10))}


def unwritable(name):
    """Why Windows cannot write a file of a revision under this name, or '' if it can. The rules of git's own
    core.protectNTFS, which refuses these paths in a checkout on Windows; whittle reads git's objects, not a checkout,
    so it applies them itself. Written as they are, `a.txt:x` goes into a hidden stream of a.txt, `a.txt::$DATA`
    overwrites a.txt itself, `COM1` may reach a device, `trail.` is written as `trail`, and `.GIT/file.txt` (or its
    8.3 short name `GIT~1`) turns a run's folder into a git repository."""
    for part in name.split('/'):
        if '\\' in part:
            return '\\ in it, which Windows reads as a folder'
        if re.search(r'[<>:"|?*\x00-\x1f]', part):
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


def ignores_case(folder):
    """Does the file system under `folder` read README and readme as one name? (Windows and macOS do by default.)"""
    probe = os.path.join(folder, 'case-probe')
    with open(probe, 'w'):
        pass
    try:
        return os.path.exists(os.path.join(folder, 'CASE-PROBE'))
    finally:
        os.remove(probe)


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


def regular(path):
    """Refuse an input that is not a regular file before reading it: an empty name, or a device or pipe (CON on
    Windows, /dev/stdin), whose read would wait for input forever."""
    if not path:
        raise SystemExit('whittle: the file name is empty')
    if os.path.exists(path) and not os.path.isfile(path):
        raise SystemExit(f'whittle: {path} is not a regular file (a device or a pipe); give whittle a file')


def read_env(path):
    """KEY=VALUE lines as `env` or Windows `set` print them (blank lines, # comments and `export ` are skipped). A file
    that ends in a NUL byte is read as `env -0` and /proc/<pid>/environ write it: one variable per NUL, so a value can
    hold newlines. No environment variable can hold a NUL byte, so one anywhere else is refused. Keys are
    case-insensitive on Windows, like the environment itself (Path and PATH are one variable there)."""
    if os.path.isdir(path):
        raise SystemExit(f'whittle: {path} is a folder; diff --env compares two environment dumps (env > good.env)')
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
        pairs = re.findall(r'^\s*(?:export\s+)?([^#\s=][^=\n]*)=(.*)$', text, re.M)
    for key, value in pairs:
        if '\0' in key + value:
            name = key.replace('\0', '\\0')
            raise SystemExit(f'whittle: {path}: {name} holds a NUL byte, which no environment variable can carry\n'
                             'a dump from `env -0` must end in one, as env -0 writes it')
    if not pairs:  # PowerShell's own `set` is Set-Variable: `set > good.env` there writes an empty file
        raise SystemExit(f'whittle: {path} holds no KEY=VALUE lines, so it is no environment dump; write one with '
                         '`env > good.env` (cmd: `set > good.env`, PowerShell: `cmd /c set > good.env`)')
    return {key.upper() if os.name == 'nt' else key: value for key, value in pairs}


def shown(value):
    """An environment value as the answer shows it: (unset), as it is, or quoted when it holds a newline or a tab."""
    if value is None:
        return '(unset)'
    return value if value.isprintable() else repr(value)


def diff(args, runner):
    """Find which changes between GOOD and BAD cause BAD's failure, then check the answer both ways."""
    single = None
    if args.env:
        good = read_env(args.inputs[0])
        bad = read_env(args.inputs[1])
        edits = [key for key in sorted(set(good) | set(bad)) if good.get(key) != bad.get(key)]
        rounds = [each]
        base = {**os.environ, **good}

        def show(key, before):
            return f'  {key}: {shown(good.get(key))} -> {shown(bad.get(key))}\n'

        def attempt(keys):  # GOOD's environment with BAD's value of each chosen variable
            env = dict(base)
            for key in edits:
                env[key] = bad.get(key) if key in keys else good.get(key)
            return runner.run(env={key: value for key, value in env.items() if value is not None})  # None: unset

        source = [value for key in edits for value in (good.get(key), bad.get(key)) if value is not None]
    else:
        single = os.path.isfile(args.inputs[1]) and os.path.basename(args.inputs[1])  # the candidate keeps BAD's name
        skipped = {'GOOD': [], 'BAD': []}
        good = load(args.inputs[0], single, skipped['GOOD'])
        bad = load(args.inputs[1], None, skipped['BAD'])
        same_kind(*args.inputs[:2])
        for side, paths in skipped.items():
            if paths:
                print(f'{side}: {len(paths):,} not copied, as whittle copies files only (a link to a folder or to nowhere, '
                      f'a pipe, a device; in a git revision a link or submodule): {", ".join(sorted(paths)[:3])}'
                      + (', ...' if len(paths) > 3 else ''))
        most = len(good.keys() | bad.keys())  # the most files one candidate can hold: GOOD's alone undercounted a
        if not single and runner.fewer_jobs(max(1, COPIED_FILES // max(1, most))):  # small GOOD against a large BAD
            print(f'{most:,} files in GOOD and BAD: {args.jobs} run{"s" * (args.jobs > 1)} at a time, as each needs its '
                  'own copy of the tree')
        slots, groups = plan(good, bad)
        by_file = [[line for e in group for line in refine(e)] for group in groups]
        by_hunk = [refine(e) for group in groups for e in group]
        edits = [e for part in by_file for e in part]
        rounds = [coarse(by_file), coarse(by_hunk)]
        rounds += nested(edits, lambda e: (e[4] or [b''])[0])  # then blocks of the lines put in
        rounds.append(each)  # then single lines

        def show(edit, before):
            return describe(edit, slots, good, before)

        clash = clashes(good, bad, str.lower if ignores_case(runner.temp) else (lambda path: path))
        for side, tree in (('GOOD', good), ('BAD', bad)):
            both = [(one, other) for one, other in clash if one in tree and other in tree]
            if both:
                raise SystemExit(f'whittle: {side} holds {both[0][0]} and {both[0][1]}, which this file system cannot '
                                 'keep apart (it ignores case in names); run whittle where names keep their case '
                                 '(Linux, WSL)')

        def attempt(chosen):  # trees run inside the candidate folder; `{}` is the candidate (file or folder)
            files = materialize(slots, chosen, good, bad)
            if clash and unbuildable(files, good, clash):
                return 'cannot be built: a file and a folder of one name', 0.0
            folder = stage(runner, files, good)
            return runner.run(os.path.join(folder, single or ''), cwd=None if single else folder)

        changed = {path for old, new, _ in slots for path in (old, new) if path}
        source = [decoded(tree[path]) for tree in (good, bad) for path in sorted(changed) if tree.get(path) is not None]

    def good_failed():
        raise SystemExit(f'whittle: GOOD failed as the target during the search, after passing {args.runs}/'
                         f'{args.runs} before it: the failure is flaky (`whittle check` shows how often) or depends '
                         'on something outside GOOD and BAD')

    def search():
        """The changes that make GOOD fail `alike` the target, 1-minimal."""
        found = reduce(runner, rounds, edits, lambda chosen: alike(target, attempt(chosen)[0]), lambda chosen: None)
        if not found:  # only GOOD itself can make the answer empty, and it passed in every run before the search
            good_failed()
        if not runner.stopped and (search_cap(runner) is None or len(runner.runs) < search_cap(runner)):
            if alike(target, attempt([])[0]):
                good_failed()
        return found

    runner.source = Source('\n'.join(source))  # what a message may quote from the input: the changed files, or values
    if args.env:
        runner.inputs = InputScope(runner.temp)
    elif single:
        runner.inputs = InputScope(runner.temp, paths=args.inputs[:2],
                                   names=[os.path.basename(args.inputs[0]), single])
    else:
        runner.inputs = InputScope(runner.temp, paths=[p for p in args.inputs[:2] if os.path.isdir(p)],
                                   relative_is_input=True)
    target = trust(runner, args, 'BAD', attempt, edits)
    clean = [fp for fp, _ in runner.repeat(attempt, [])]
    basis = getattr(target, 'basis', None)
    target_note = f'; compared by {basis}' if basis else ''
    print(f'target: {target}  (BAD fails this way {args.runs}/{args.runs}; GOOD: {", ".join(sorted(set(clean)))}{target_note})')
    if any(same_in_full(target, fp) for fp in clean):
        in_trees = not args.env and not single
        raise SystemExit('whittle: GOOD fails the same way too, so the difference is not what causes it'
                         + ('\nthe command runs inside a copy of each folder: name a file outside it by its full path'
                            if in_trees and target != 'timeout' else '') + hint(runner, target))
    alike = same if getattr(target, 'full', None) is not None else same_in_full  # as in shrink
    if alike is same and any(same(target, fp) for fp in clean):  # only the whole error tells GOOD's failure from BAD's
        print('GOOD fails as the target by its fingerprint, but with another whole error: whittle compares whole '
              'errors')
        alike = same_in_full
    while True:
        found = search()
        searched = len(runner.runs)  # the runs that found it; the check's runs are the N/N below
        if runner.interrupted:
            print(f'{len(found)} of {len(edits)} changes so far ({searched} runs):')
            print(''.join(show(e, before) for before, e in zip([None] + found, found)), end='')
            print(f'not verified: stopped by {runner.why}')
            return 130
        ended = [fp for fp, _ in runner.repeat(attempt, found)]
        if alike is same_in_full or search_again(runner, attempt, edits, target, ended,
                                                 f'{len(found)} of {len(edits)} changes') is None:
            break
        alike = same_in_full  # once: a second answer that fails otherwise is NOT verified
    other = fails_otherwise(target, ended)
    yes = sum(same_in_full(target, fp) for fp in ended)
    back = sum(same_in_full(target, fp) for fp, _ in runner.repeat(attempt, [e for e in edits if e not in found]))
    if yes == args.runs and (back or runner.stopped and len(found) < len(edits)):
        if any(same_in_full(target, fp) for fp, _ in (runner.repeat(attempt, []) if back else [attempt([])])):
            good_failed()
    print(f'{len(found)} of {len(edits)} changes cause it ({searched} runs):')
    print(''.join(show(e, before) for before, e in zip([None] + found, found)), end='')
    ok = yes == args.runs
    vtag = f'verified (by {basis})' if basis else 'verified'
    print(f'{vtag if ok else "NOT verified"}: GOOD + these fails as the target {yes}/{args.runs}; '
          f'BAD - these fails that way {back}/{args.runs}'
          + (('\nso reverting just these ends this failure' if not back else '\nother changes cause it too') if ok else
             f'\nit fails as the target by its fingerprint, but {differs(target)}:\n{two_errors(target, other)}'
             if other is not None else
             '\nthe failure did not come back every time: it is flaky (`whittle check` shows how often) or depends on '
             'something outside GOOD and BAD'))
    return 0 if ok else 1


def check(args, runner):
    """Run the command --runs times and show every distinct way it ended: how often, and how long the runs took.
    Exits 1 when there is more than one, so a flaky test fails the check."""
    runner.inputs = InputScope(runner.temp)
    results = runner.repeat(lambda _: runner.run(), None)
    counts = collections.Counter(fp for fp, _ in results)
    for fp in sorted(counts, key=lambda f: (-counts[f], f)):  # the most common first, ties by name
        secs = sorted(s for f, s in results if f == fp)
        print(f'  {len(secs):3}x  {fp}  ({secs[0]:.2f}-{secs[-1]:.2f} s)')
    return 0 if len(counts) == 1 else 1


def parse(argv):
    """Split at `--` (the user's command is never parsed by us), then parse whittle's own options."""
    p = argparse.ArgumentParser('whittle', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('mode', choices=['shrink', 'diff', 'check'])
    p.add_argument('inputs', nargs='*', help='shrink: FILE; diff: GOOD BAD (files, folders, git revisions, env dumps)')
    p.add_argument('--runs', type=int, default=3, help='runs for each check of an answer, and for check (default 3)')
    p.add_argument('--timeout', type=float, help='seconds per run (default: 3x the slowest first run + 1; check: none)')
    p.add_argument('-j', '--jobs', type=int, default=max(1, (os.cpu_count() or 2) // 2), help='parallel runs')
    p.add_argument('--match', help='a run counts as the failure iff its output matches this regex')
    p.add_argument('--any-failure', action='store_true', help='every non-zero exit counts as the same failure')
    p.add_argument('--max-runs', type=int, default=0, help='at most N runs in all, the first runs and the check of the '
                   'answer included (shrink: 2x --runs or more, diff: 5x); the search stops where the check still fits '
                   'and reports the best so far (0: no limit)')
    p.add_argument('--env', action='store_true', help='diff: GOOD and BAD are environment dumps (env > good.env)')
    cut = argv.index('--') if '--' in argv else len(argv)
    args = p.parse_intermixed_args(argv[:cut])
    wanted = {'check': '', 'shrink': 'FILE', 'diff': 'GOOD BAD'}[args.mode]
    if len(args.inputs) != len(wanted.split()):
        p.error(f'{args.mode} takes {wanted or "no inputs"} before the --')
    if not argv[cut + 1:]:
        p.error('put the command to run after `--`, e.g. whittle shrink crash.json -- python3 parse.py {}')
    if not 1 <= args.runs <= MAX_RUNS:  # 1e24 runs would never end, and their futures alone would fill memory
        p.error(f'--runs must be at least 1 and at most {MAX_RUNS:,}, not {args.runs}')
    if args.env and args.mode != 'diff':
        p.error('--env works with diff only: GOOD and BAD are then environment dumps')
    if args.max_runs > 0 and args.mode == 'check':
        p.error('--max-runs is for shrink and diff; check runs the command --runs times')
    if not 1 <= args.jobs <= MAX_JOBS:
        p.error(f'-j must be at least 1 and at most {MAX_JOBS}, not {args.jobs}')
    if args.max_runs < 0:
        p.error(f'--max-runs must be 0 (no limit) or more, not {args.max_runs}')
    least = {'shrink': 2, 'diff': 5}.get(args.mode, 0) * args.runs  # the first runs and the answer's check
    if 0 < args.max_runs < least:
        p.error(f'--max-runs counts every run: {args.mode} needs {least} for its first runs and the check of its answer '
                f'(--runs {args.runs}), so give at least {least}, or fewer --runs')
    if args.timeout is not None and not 0 < args.timeout <= MAX_TIMEOUT:  # also nan and inf
        p.error(f'--timeout must be a number of seconds above 0 and at most {MAX_TIMEOUT:,}, not {args.timeout}')
    if args.match is not None:  # compiled here, so a bad pattern is one sentence before any run, not a traceback
        if args.any_failure:
            p.error('use --match or --any-failure, not both')
        if not args.match:
            p.error('--match needs a pattern: an empty one matches every output, passing runs too')
        try:
            args.match = re.compile(args.match, re.M)  # ^ and $ match each line (stdout and stderr are joined with \n)
        except (re.error, OverflowError, RecursionError) as error:  # a{5000000000}, ((((... 2,000 deep
            p.error(f'--match {args.match!r} is not a valid regular expression: {error}')
    return args, argv[cut + 1:]


def main(argv=None):
    args, cmd = parse(sys.argv[1:] if argv is None else argv)
    runner = Runner(cmd, args)
    modes = {'shrink': shrink, 'diff': diff, 'check': check}
    handled = on_signals(runner)
    try:
        try:
            code = modes[args.mode](args, runner)
        except OSError as error:  # a missing or unwritable file, or a command that cannot start
            long = os.name == 'nt' and len(str(error.filename or '')) >= 260  # Windows then says it cannot find a path
            raise SystemExit(f'whittle: {error.strerror or error}: {error.filename or cmd[0]}' + (
                f'\nthat path is {len(str(error.filename)):,} characters, past the 260 Windows allows unless long paths '
                'are turned on (LongPathsEnabled); work from a shorter folder, or turn them on' if long else ''))
        except KeyboardInterrupt:
            code = 130
    finally:
        for number in handled:  # a second signal must not stop the cleanup halfway
            signal.signal(number, signal.SIG_IGN)
        try:
            runner.close()
        finally:
            for number, before in handled.items():
                signal.signal(number, before)
    return 128 + runner.signalled if runner.signalled else code


def on_signals(runner):
    """SIGTERM, SIGHUP (a terminal closed) and Windows' SIGBREAK stop whittle as Ctrl-C does: the search stops, every
    run is killed, the work folders go, and whittle exits 128 + the signal's number. Before, only Ctrl-C was
    handled: SIGTERM left the work folder in /tmp, and runs that hung went on with no one to end them. Returns
    {signal: its handler before}, to be put back; nothing outside the main thread, where Python allows no handler."""
    def stop(number, _):
        if not runner.signalled:
            runner.signalled, runner.why = number, signal.Signals(number).name
            raise KeyboardInterrupt
    handled = {}
    if threading.current_thread() is threading.main_thread():
        for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK', 'SIGINT'):
            number = getattr(signal, name, None)
            if number is not None and (name != 'SIGINT' or signal.getsignal(number) is not None):
                handled[number] = signal.signal(number, stop if name != 'SIGINT' else signal.getsignal(number))
    return handled


if __name__ == '__main__':
    PROGRAM = True
    for stream in ('stdout', 'stderr'):  # closed when whittle started (`>&-`): what it says goes nowhere, and
        if getattr(sys, stream) is None:  # no traceback; taking the descriptor also keeps a later file off it
            setattr(sys, stream, open(os.devnull, 'w'))
    sys.stdout.reconfigure(errors='backslashreplace')  # show bytes the terminal cannot print instead of crashing
    sys.exit(main())
