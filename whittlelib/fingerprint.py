"""Fingerprints: the name of a failure that survives changes to the input. The signature is what the
search compares; the strict fingerprint, the whole error, is what the final check compares too, so
an answer that fails with another message is not called verified; and under both, read by no parser,
every line the original printed (Lines), which an answer's lines must be among."""
import bisect
import collections
import difflib
import functools
import os
import re
import threading

from .text import cut, indent
from .masking import (INPUT_WORD, MISSING_KEY_ERROR, QUOTED, SEARCHES, Source, Whole, has_missing_key, mask,
                      unescaped)
from .scope import COLOUR
from .traces import ASSERT_LINE, ERRORISH, GUTTER, NAMED, SOURCE_LINE, Failure, frame_only, is_log_noise
from .errors import (BANNER_DIAG, CMAKE_ERR, ESBUILD_ERR, LINT_DIAG, SUMMARY, TOOL_ERROR, WEBPACK_ERR,
                     chain_of, ending_panic, single_failure)
from .suites import test_failures


# a place: `x.rs:30`, `File "x.py", line 3`, C#'s `x.cs:line 25`, MSBuild's `x.cs(25,3):`; a dotted name is read whole
# (`prog.whittled.rs` is the input's)
PLACE = re.compile(r'((?:[A-Za-z]:)?[^\s:"\'(),\[\]<>|]*\.[A-Za-z]\w{0,5})'
                   r'(?::(?:line )?|", line |\((?=\d+(?:,\d+)?\)\s*:))(\d+)')
# a runner's progress (`.....E..F`, pytest's `..F [ 50%]`, or unittest's dotless `E` / `FF` alone on a line): one mark
# per test run, so it shrinks with the tests
PROGRESS = re.compile(
    r'(?<!\S)(?:(?=[.EFsSxX]*\.)[.EFsSxX]+|[.EFsSxX]+(?=\s*\[\s*\d+%\])|^[EF]+$)(?!\S)'
)
# a stack frame in a test runner's own code, which changes with how many tests run (node --test's `at Test.run
# (node:internal/test_runner/...)` is `at Test.start (...)` with one test left; Python's `File ".../unittest/case.py",
# line 58, in testPartExecutor` is `line 634, in run`)
RUNNER_FRAME = re.compile(r'\s*(?:at\s|File ")[^\n]*?(?:node:internal/test_runner/|node:async_hooks:'
                          r'|[\\/](?:_pytest|pluggy|jest-circus|jest-runner|vitest|mocha)[\\/]'
                          r'|[\\/]unittest[\\/](?:case|suite|main|runner|loader|async_case)\.py"'
                          r'|\borg\.junit\.|\borg\.testng\.)')
PY_RUNNER_FRAME = re.compile(r'\s*File "')  # Python's: the lines indented under it are its source and marks
# a compiler's suggestion, shown as a diff of the source under a `|` gutter line (rustc's `34 -   1 + q;` and
# `34 +   1 + m;`): a copy of the input, as the source line above its marks is
SUGGESTION = re.compile(r'\s*\d+\s+[-+~]\s')
# Passing-test lines (node --test, bun test, TAP, go test, pytest -v, dotnet test, cargo test): a shrunk input that
# drops a second failing test may let it pass; a passing test is no new failure
PASS_LINE = re.compile(
    r'^\s*(?:[\u2714\u2713]\s|ok\s+\d+\s+-|---\s+PASS:|(?:PASSED|Passed)\s+\S'
    r'|PASS\s+\S+\.(?:[jt]sx?|mjs|cjs)\b|test\s+\S+\s+\.\.\.\s+ok\s*$|\(pass\)\s)'
)
# Compiler explain/help footers (rustc switches `an error ... E0308` -> `this error ... E0425` when a second error is
# removed; the actual error lines themselves stay compared)
EXPLAIN_FOOTER = re.compile(
    r'^\s*(?:Some errors have detailed explanations:'
    r'|For more information about (?:an|this) error, try\b)'
)
WARN_SUMMARY = re.compile(r'^\s*\d+\s+warnings?\s*$', re.I)
PYTEST_SRC = re.compile(r'^(?:    |>   )')
PYTEST_LOCALS = re.compile(r'^[A-Za-z_]\w*\s*=\s*.+(?:,\s+[A-Za-z_]\w*\s*=|\s*$)')
# what closes or opens around a line (node's lone `]`, its `,` after an item that is not the last, its ` {` before an
# error's properties): an object's layout, not what it says
ENDS = re.compile(r'^[\s}\])]+|[\s,;{\[(]+$')
# a number in punctuation, no word: a prefix alone (`==58==`)
BARE = re.compile(r'[\W_]*\d[\W\d_]*')
# a line of ^ and ~ that marks the text of the line above it
# not errors.CARET_LINE (which takes `-` too) nor traces.MARKER (one run of marks): one for all three would change what is read
MARKS = re.compile(r'[\s^~]*[\^~][\s^~]*')
# a warning and the indented lines under it (rustc's `unused variable` with its notes, gcc's, javac's, Python's `x.py:3:
# DeprecationWarning:`): a shrunk input warns of other things, as no failure
WARNING = re.compile(r'(?:\S+:\d+(?::\d+)?:\s*)?(?:warning\b|\w*Warning:)', re.I)
# gcc's lines that say where its next diagnostic is (`x.c: In function 'f':`, `At top level:`, `In file included from
# x.h:2,` and its `from x.c:1:`): above a warning they belong to it (a shrunk C file that failed to link warned under
# `link.c: In function 'f':`, that header read as a line the original never printed, and every such answer was searched
# again until the time ran out)
GCC_CONTEXT = re.compile(r'(?:\S[^:\n]*: )?(?:In (?:static |member )?(?:function|constructor|destructor|lambda function)\b'
                         r'|In instantiation of\b|At (?:top|global) level:|In file included from\b)|\s+from \S+[:,]\s*$')
# a word's plural -s: `1 error` and `3 errors` are one line
PLURAL = re.compile(r'\b(\w*[^\Ws])s\b')
# a line that may begin an error (valgrind's `Invalid read of size 4`, ghc's `Variable not in scope`), for the first
# error an answer must keep; so may one that names a place in the input (INPUT_PLACE: perl's `Global symbol "$total"
# requires explicit package name ... at x.pl line 21.`)
ERROR_START = re.compile(rf'{ERRORISH.pattern}|\binvalid\b|uninitiali[sz]ed|out of bounds|overflow'
                         r'|segmentation|undefined|not in scope|denied|no such', re.I)
INPUT_PLACE = re.compile(r'<input>(?:[:(]\d|",? line \d| line \d)')
# a number that says where in the input (`line 21`, `column 5 (char 4)`, `row 1847`, an item of a list read from it:
# `rows[1].tax`) or how long a run took (`0.2 s`): it moves with the input or the clock, so an answer may
# say another one (see Lines.other_numbers). A subscript after a blank is a value (`index out of range [12]`)
WHERE_OR_WHEN = re.compile(r'\b(?:line|column|col|row|offset|position|pos|char|character|byte)s?\s*[:#]?\s*\d+'
                           r'(?:\s*[,:-]\s*\d+)?|\d+(?:\.\d+)?\s*(?:ms|s|secs?|seconds?|[µu]s|ns|min|minutes?)\b'
                           r'|(?<=[\w\]])\[\d+\]', re.I)
NUMERAL = re.compile(r'\d+(?:\.\d+)?')
# A loop's or a launcher's progress about one input item (`loaded alpha.cfg`, `ok widget`, `[2/5] compiling beta`): a
# verb of these, nouns and small words of these, numbers, and the item, copied from the input (<in>); no other word
PROGRESS_VERBS = frozenset(PLURAL.sub(r'\1', word) for word in (
    'loaded loading ok okay done processing processed reading read checking checked handled handling compiling '
    'compiled building built running ran starting started finished parsing parsed validating validated scanning '
    'scanned visiting visited opening opened importing imported writing wrote saving saved linking linked testing '
    'tested installing installed resolving resolved fetching fetched preparing prepared analyzing analysing analyzed '
    'analysed indexing indexed rendering rendered generating generated copying copied adding added applying applied '
    'registering registered accepted passed good valid succeeded success completed complete ready').split())
PROGRESS_WORDS = PROGRESS_VERBS | frozenset(PLURAL.sub(r'\1', word) for word in (
    'item items file files entry entries record records row rows line lines module modules package packages plugin '
    'plugins target task step test case unit source page document object chunk part section of for from in into to '
    'with as the a an at on by and info debug trace n').split())
MASKED = re.compile(r'<(?!in>)[a-z]+>')  # what mask() put for text it hid that is not the input's (<str>, <path>, ...)


def is_progress(key):
    """Does a line's key (Lines.key) say only that an input item was handled: one copied from the input (<in>), a word
    of PROGRESS_VERBS and only PROGRESS_WORDS else, no masked value of another kind, no word that may begin an error?"""
    if '<in>' not in key or MASKED.search(key) or ERROR_START.search(key.replace('<in>', ' ')):
        return False
    words = [PLURAL.sub(r'\1', word.lower()) for word in re.findall(r'\w+', key.replace('<in>', ' '))]
    return any(word in PROGRESS_VERBS for word in words) and all(word in PROGRESS_WORDS for word in words)


def heads_a_warning(lines, at):
    """Is lines[at], one of gcc's GCC_CONTEXT lines, followed (past more of them) by a warning?"""
    for line in lines[at + 1:]:
        if not GCC_CONTEXT.match(line):
            return bool(WARNING.match(line))
    return False


class Lines:
    """The net under the fingerprints, which reads no error message: every line the original
    printed, as the strict fingerprint masks text (the input's text, paths, numbers, ids), blanks
    and a word's plural -s left out. An answer that prints a line the original never did fails
    another way, however its error was read; and so does one that names a place (`file:line`) in a
    file that is not the input which the original never named, or that loses the original's first
    error (its first line that looks like one and the lines under it, to a blank line). A compiler's
    copy of a source line and the marks under it, a runner's progress and lines that only close
    brackets are left out: they change with the input. Tokens that differ between the original's own
    runs are wildcards. The first error is read from the failure that ended the run on (ends_run): a
    trace the program caught and printed before it is none of it. The original's lines are masked
    once, when first needed; an answer's only when not printed by the original. Where no error message
    was read (a weak basis), only these lines can tell two failures apart, so an answer that loses any
    of them is not verified (`lost`), and the pattern that holds on to one is made for it (`pin`)."""

    def __init__(self, texts, source, inputs):
        self.source, self.inputs = source, inputs
        names = {name for name in getattr(inputs, 'names', ()) if name}
        # a name without its extension too (pylint names the module, `Module billing_lint.whittled`), but not a
        # folder's (`Orders.whittled\Orders.java`)
        stems = {name.rpartition('.')[0] for name in names} - names - {''}
        self.names = names and re.compile('|'.join(
            rf'(?<![\w.-]){re.escape(name)}(?![\w.-]' + ('' if name in names else r'|[\\/]') + ')'
            for name in sorted(names | stems, key=len, reverse=True)), re.I)
        self.texts, self.others, self.seen, self.first, self.every, self.printed = list(texts), [], None, None, [], {}
        self.progress, self.progressive = {}, set()  # a loop's progress lines about input items (learn, lost)
        # what a --match pattern made of a line must not hold on to (see pin): a number of its own, and a path to the
        # input (by its name: the answer runs under another)
        moving = r'(?<![\w.])\d+(?:\.\d+)?(?![\w.])'
        if names:
            moving += r'|\S*(?P<name>(?<![\w.-])(?:' + '|'.join(
                re.escape(name) for name in sorted(names, key=len, reverse=True)) + r')(?![\w.-]))\S*'
        self.free = re.compile(moving, re.I)
        self.keyed, self.other_keys, self.learning = {}, {}, threading.Lock()
        self.numbered = False  # shrink's: an answer's error must say the original's numbers too (other_numbers)
        self.exact = False  # diff's: the input does not shrink, so a copy of it is the original's, to the letter
        # what learn() reads from the original's runs, once, before the first answer's lines are compared
        self.echoes = {}  # a line's compact key -> what each `<in>` in it stood for in the original's runs (None: any)
        self.in_keys = []  # (compact key, key) of each line of the original's that holds `<in>`
        self.places = set()  # the places (`file:line`) the original named outside the input
        self.wild = []  # patterns of the lines that differed between the original's runs (wildcards)
        self.anagrams = set()  # token bags of those lines that came in more than one order
        self.canon_seen = set()  # the same for a set printed in more than one order (canon_sets)
        self.error_printed = ''  # when numbered: the original's error as printed (other_numbers)
        self.numbers = []  # when numbered: the numbers each of the original's runs said (numbers_said)

    def add(self, texts, original=True):
        """More runs: of the original (their first errors count too), or of another case that does
        not fail as the target (diff's GOOD), whose lines are no new failure either."""
        with self.learning:
            (self.texts if original else self.others).extend(texts)
            self.seen = None

    def lines(self, text, keep=False, kept=None):
        """[(the line as printed, its key)] of what an output says, and the places it names outside
        the input. A key keeps a blank between words, for wildcards(); keys are compared without any
        (compact). `kept`: a list to receive, for each line returned, its number in the output's own
        lines (ends_run() locates a failure the output printed on a line left out here)."""
        text = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
        if self.inputs is not None:
            text = self.inputs.normalize(text)
        as_printed = text.split('\n') if keep else None
        if self.names:
            text = self.names.sub('<input>', text)
        out, places, marks_input, warned = [], set(), False, False
        raw_lines = text.split('\n')
        under = None  # the indent of a runner's Python frame whose source lines are left out with it
        for idx, line in enumerate(raw_lines):
            if under is not None:
                if line.strip() and len(line) - len(line.lstrip()) > under \
                        and not PY_RUNNER_FRAME.match(line):
                    continue
                under = None
            plain = ' '.join(line.split())
            if not plain or BARE.fullmatch(plain):  # blank, or a prefix alone (valgrind's `==58==`)
                out.append(('', ''))
                kept is not None and kept.append(idx)
                warned = False
                continue
            if GCC_CONTEXT.match(line) and heads_a_warning(raw_lines, idx):
                continue
            warned = (bool(WARNING.match(line))
                      or warned and (not line[:1].strip()
                                     or bool(SOURCE_LINE.match(line))
                                     or (idx + 1 < len(raw_lines)
                                         and bool(MARKS.fullmatch(raw_lines[idx + 1])))))
            if RUNNER_FRAME.match(line):
                if PY_RUNNER_FRAME.match(line):
                    under = len(line) - len(line.lstrip())
                continue
            if warned or SOURCE_LINE.match(line) or GUTTER.fullmatch(line) \
                    or SUMMARY.search(plain) or is_log_noise(line) or PASS_LINE.match(line) \
                    or EXPLAIN_FOOTER.match(line) or WARN_SUMMARY.match(line) \
                    or MARKS.fullmatch(line) and marks_input:
                continue
            # bare copied input source line (above ^/~ carets, a compiler's suggestion under its gutter, or a
            # traceback's or pytest's indented copy of the input body/locals). Its words are the input's, or what is
            # left of them once the input shrank (`first` of `first_leg`; a number stays whole, as the tokens round
            # keeps it), past a suggestion's line number: a source line shrinks with the input, no new failure
            if not NAMED.search(plain) and not BANNER_DIAG.match(line) \
                    and not plain.startswith(('E ', 'ERROR', 'FAIL', 'error:', 'Error:')) and (
                (idx + 1 < len(raw_lines) and MARKS.fullmatch(raw_lines[idx + 1]))
                or PYTEST_SRC.match(line)
                or (idx > 0 and PYTEST_LOCALS.match(line)
                    and raw_lines[idx - 1].strip() == ''
                    and any(raw_lines[k].startswith('_ _ _') for k in range(max(0, idx - 3), idx)))
                or (SUGGESTION.match(line) and under_gutter(raw_lines, idx))
            ):
                words, budget = INPUT_WORD.findall(SUGGESTION.sub('', line, 1)), [SEARCHES]
                if words and all(w in self.source.words or not w.isdigit() and self.source.holds(w, budget)
                                 for w in words):
                    marks_input = True
                    continue
            if GCC_CONTEXT.match(line):  # where the next error is: the input's function, as far as it shrank
                budget = [SEARCHES]
                plain_key = QUOTED.sub(lambda m: '<in>' if self.source.holds(m[0][1:-1], budget) else m[0], plain)
                key = self.key(plain_key, keep)
            else:
                key = self.key(plain, keep)
            if keep and key:
                self.printed.setdefault(compact(key), ' '.join(as_printed[idx].split()))
            marks_input = '<in>' in key
            for path, number in PLACE.findall(plain):
                if not self.inputs.is_input(path):
                    places.add(f'{path.replace(chr(92), "/").rsplit("/", 1)[-1]}:{number}')
            out.append((plain, key))
            kept is not None and kept.append(idx)
        return out, places

    def key(self, plain, keep=False):
        """A line as it is compared: masked as the strict fingerprint is, without plural -s. The
        original's are kept (`keep`); an answer's line the original printed as it is is not masked
        again."""
        key = self.keyed.get(plain) or self.other_keys.get(plain)
        if key is None:
            masked = mask(PROGRESS.sub('<progress>', plain), self.source, 2000, stems=True)
            key = ENDS.sub('', ' '.join(PLURAL.sub(r'\1', masked).split()))
            key = Whole(key, masked.echoes)
            if not keep and len(self.other_keys) >= 4096:
                self.other_keys.clear()
            (self.keyed if keep else self.other_keys)[plain] = key
        return key

    def names_the_failure(self, plain, ck):
        """Is this line one whose text copied from the input must be the original's (or what is left of it): a line
        that looks like an error, one of the original's first error, or a program's message about its input
        (`Main.hs: negative balance for account A42`, a runtime's `prog: message`)? Other lines may echo other input
        text (`first record: alpha`, `processing beta`): the input shrank, which is no new failure."""
        return bool(_is_error_start(plain) or ck in self.first
                    or plain.startswith('<input>:') and not GCC_CONTEXT.match(plain))

    def _echoes_ok(self, ck, echoes, kinds=None):
        """Does `echoes` (what each `<in>` in this line stands for) remain of one of the original's for this key?"""
        if not echoes:
            return True
        allowed = self.echoes.get(ck)
        if allowed is None or echoes in allowed:
            return True
        norm = tuple(PLURAL.sub(r'\1', e) for e in echoes)
        if self.exact:
            return any(norm == tuple(PLURAL.sub(r'\1', o) for o in of) for of in allowed)
        kinds = ((True, None),) * len(norm) if kinds is None else kinds
        return any(len(norm) == len(of)
                   and all(remains_of(e, PLURAL.sub(r'\1', o), split_long=sl, literal_word=lw)
                           for e, o, (sl, lw) in zip(norm, of, kinds))
                   for of in allowed)

    def _match_in_key(self, key):
        """When `compact(key)` is not in `self.seen` (a shrunk quoted value was too short or rearranged to count as
        `<in>` on its own), see if `key` matches an original `<in>` line with its echoes remaining of the original's."""
        if not self.in_keys or not QUOTED.search(key):
            return None
        for ck, orig in self.in_keys:
            matched = matched_echoes(orig, key)
            if matched is None:
                continue
            echoes = tuple(e for e, _, _ in matched)
            kinds = tuple((sl, lw) for _, sl, lw in matched)
            if self._echoes_ok(ck, echoes, kinds):
                return ck
        return None

    def learn(self):
        """The original's side, once: its keys (with the line each was printed as), places,
        wildcards, first error."""
        with self.learning:
            if self.seen is not None:
                return
            self.printed = {}
            numbers = [[] for _ in self.texts]  # each run's lines by their number in its output, for ends_run()
            runs = [self.lines(text, True, at) for text, at in zip(self.texts, numbers)]
            seen = {compact(key): plain for lines, _ in runs for plain, key in lines if key}
            per_run = []
            for lines, _ in runs:
                run_echoes = collections.defaultdict(set)
                for _, key in lines:
                    if key:
                        run_echoes[compact(key)].add(key.echoes)
                per_run.append(run_echoes)
            echoes = {}
            for ck in seen:
                sets = [run_map[ck] for run_map in per_run if ck in run_map]
                if len(sets) != len(per_run) or any(s != sets[0] for s in sets[1:]):
                    echoes[ck] = None  # original's own runs disagree on what <in> stood for
                else:
                    merged = set().union(*sets) if sets else set()
                    echoes[ck] = None if len(merged) > 64 else merged
            other_runs = [self.lines(text, True) for text in self.others]
            for lines, _ in other_runs:
                seen.update((compact(key), plain) for plain, key in lines
                            if key and compact(key) not in seen)
                for _, key in lines:
                    if key:
                        ck = compact(key)
                        if ck not in echoes:
                            echoes[ck] = {key.echoes}
                        elif echoes[ck] is not None:
                            echoes[ck].add(key.echoes)
                            if len(echoes[ck]) > 64:
                                echoes[ck] = None
            self.echoes = echoes
            seen_in = set()
            self.in_keys = []
            for lines, _ in runs + other_runs:
                for _, key in lines:
                    if key and key.echoes and '<in>' in key and key not in seen_in:
                        seen_in.add(key)
                        self.in_keys.append((compact(key), key))
            self.places = set().union(*(places for _, places in runs))
            keys = [{key for _, key in lines if key} for lines, _ in runs]
            varying = set().union(*keys) - set.intersection(*keys) if keys else set()
            self.wild = wildcards(varying) if varying else []
            bags = collections.defaultdict(set)
            canons = collections.defaultdict(set)
            for key in varying:
                bags[token_bag(key)].add(key)
                ck = canon_sets(key)
                if ck != key:
                    canons[ck].add(key)
            self.anagrams = {bag for bag, ks in bags.items() if len(ks) >= 2 and len(bag) >= 3}
            self.canon_seen = {ck for ck, ks in canons.items() if len(ks) >= 2}
            all_keys = [{compact(key) for _, key in lines if key} for lines, _ in runs]
            common = set.intersection(*all_keys) if all_keys else set()
            # every line the original printed in each run (a weak basis asks whether an answer lost one, see lost)
            self.every, counted = [], set()
            for plain, key in (runs[0][0] if runs else []):
                ck = compact(key)
                if key and ck in common and ck not in counted:
                    self.every.append((ck, self.printed.get(ck, plain)))
                    counted.add(ck)
            # a loop's progress (is_progress), printed in each run for two input items or more: {its key: what each
            # line of it copied from the input}; lost() lets an answer that dropped such an item lose it
            items = collections.defaultdict(set)
            for plain, key in (runs[0][0] if runs else []):
                if key and compact(key) in counted and is_progress(key):
                    items[compact(key)].add(key.echoes)
            self.progress = {ck: echoes for ck, echoes in items.items() if len(echoes) >= 2}
            self.progressive = {line for ck, line in self.every if ck in items}  # as printed: none to pin (pin_line)
            parsed = [failure(text, self.inputs) if text is not None else None for text in self.texts]
            traced = [text is not None and chain_of(text.split('\n')) for text in self.texts]
            # from the failure that ended each run on: a trace the program caught and printed is no first error
            firsts = [first_error(ends_run(lines, read, was, self.names, text, at))
                      for (lines, _), read, was, text, at in zip(runs, parsed, traced, self.texts, numbers)]
            self.first = [key for key in (firsts[0] if runs else [])
                          if all(key in first for first in firsts)]
            if self.numbered:
                self.error_printed = as_printed(parsed[0]) if parsed else ''
                self.numbers = [numbers_said(one, self.source) for one in parsed if one is not None]
            self.seen = seen

    def new(self, texts):
        """For outputs of an answer: '' when each says only what the original did, else what one
        says that the original did not, beside the original's nearest line, or the original's first
        error that one lost."""
        if self.seen is None:
            self.learn()
        for text in texts:
            lines, places = self.lines(text or '')
            keys = {compact(key) for _, key in lines}
            for plain, key in lines:
                if key and compact(key) not in self.seen \
                        and not any(wild.fullmatch(key) for wild in self.wild) \
                        and token_bag(key) not in self.anagrams \
                        and canon_sets(key) not in self.canon_seen:
                    matched_ck = self._match_in_key(key)
                    if matched_ck is not None:
                        keys.add(matched_ck)
                        continue
                    return f'prints a line the original never did:\n' \
                           f'  answer:   {cut(plain, 200)}\n' \
                           f'  original: {cut(self.nearest(key), 200)} (its nearest line)'
                if key and compact(key) in self.seen and self.names_the_failure(plain, compact(key)) \
                        and not self._echoes_ok(compact(key), key.echoes):
                    return f'prints a line the original never did:\n' \
                           f'  answer:   {cut(plain, 200)}\n' \
                           f'  original: {cut(self.seen[compact(key)], 200)} (its nearest line)'
            for place in sorted(places - self.places):
                line = next((plain for plain, _ in lines if place.rsplit(':', 1)[0] in plain),
                            place)
                return f'names a place the original never did, {place}:\n' \
                       f'  answer:   {cut(line, 200)}'
            lost = [key for key in self.first if key not in keys]
            if lost:
                return f"does not print the original's first error:\n" \
                       f"  original: {cut(self.seen[lost[0]], 200)}"
            if self.numbered:
                other = self.other_numbers(text or '')
                if other:
                    return other
        return ''

    def lost(self, texts, answer=None):
        """For a weak basis: the lines the original printed in every run that an output in `texts` does not
        (masked as `new` masks), as printed, in the original's order; [] when each output prints them all. The
        first output's that lacks any. But not a loop's progress about input items (self.progress, `ok alpha`
        and `ok beta`) when `answer`, the answer's bytes, dropped one of those items: the smallest answer keeps
        the bad item only. Never for an empty answer, nor for one whittle has no bytes of (diff's)."""
        if self.seen is None:
            self.learn()
        dropped = self.dropped(answer)
        for text in texts:
            keys = {compact(key) for _, key in self.lines(text or '')[0]}
            gone = [line for key, line in self.every if key not in keys and key not in dropped]
            if gone:
                return gone
        return []

    def dropped(self, answer):
        """The keys of the original's progress lines (self.progress) about input items `answer` no longer holds, every
        one of them: an answer that still holds one and printed no such line went another way."""
        if not answer or not isinstance(answer, (bytes, str)):
            return set()
        held = (answer.decode('utf-8', 'replace') if isinstance(answer, bytes) else answer).lower()
        return {ck for ck, echoes in self.progress.items()
                if all(not all(echo.lower() in held for echo in item) for item in echoes)}

    def pin_line(self, gone):
        """The line of `gone` (lost's) for a --match pattern to hold on to: the last that is no progress about an input
        item (is_progress), which holding on to would keep a good item, not the cause; None when each one is."""
        if self.seen is None:
            self.learn()
        return next((line for line in reversed(gone) if line not in self.progressive), None)

    def pin(self, line):
        """A --match pattern that holds on to `line`, one of the original's as it printed it, but lets move what
        moves as the input shrinks (`free`): a number of its own (`row 11`, `(11 lines)`) and a path to the input,
        which the answer has under another name."""
        out, at = [], 0
        for found in self.free.finditer(line):
            out += [re.escape(line[at:found.start()]).replace('\\ ', ' '),
                    r'\S+' if found.lastgroup == 'name' else r'\d+(?:\.\d+)?' if '.' in found[0] else r'\d+']
            at = found.end()
        return ''.join(out) + re.escape(line[at:]).replace('\\ ', ' ')

    def other_numbers(self, text):
        """'' when the error in `text` says the numbers the original's did, else both errors as printed. Each
        fingerprint masks numbers (a count or a size moves with the input), so `got 1005` and `got 0` read alike, and
        an empty budget file was verified for one that summed to 1005. A number the original's runs do not agree on
        (a time, an id) may differ, and so may one that says where in the input or how long (WHERE_OR_WHEN), or one
        inside quoted text copied from the input (it shrinks with it, as the strict fingerprint lets it)."""
        parsed = failure(text, self.inputs)
        for key, numbers in numbers_said(parsed, self.source).items():
            runs = [own[key] for own in self.numbers if key in own]
            if len(runs) < len(self.numbers) or not runs or len({len(run) for run in runs}) > 1 \
                    or len(numbers) != len(runs[0]) or any(sorted(numbers) == sorted(run) for run in runs):
                continue  # counted differently (no two to set side by side), or the same numbers in another order
            if any(number != runs[0][at] and all(run[at] == runs[0][at] for run in runs)
                   for at, number in enumerate(numbers)):
                return (f'says other numbers than the original (whittle masks numbers when it compares errors):\n'
                        f'  original: {cut(self.error_printed, 300)}\n'
                        f'  answer:   {as_printed(parsed)}')
        return ''

    def nearest(self, key):
        """The original's line most like this key, as printed."""
        close = difflib.get_close_matches(compact(key), list(self.seen), n=1, cutoff=0)
        return self.seen[close[0]] if close else ''


def compact(key):
    """A key as compared: with no blank at all (Scala prints `|Not found` at the margin, `| Not
    found` elsewhere)."""
    return key.replace(' ', '')


SET_LITERAL = re.compile(r'\{([^{}\[\]()\n]{3,400})\}')


def canon_sets(text):
    """Sort the items inside flat `{a, b, c}` set/dict literals so hash-randomized element order
    does not split one deterministic failure across runs."""
    def sort_items(m):
        parts = [p.strip() for p in m.group(1).split(',')]
        if len(parts) < 2 or any(not p for p in parts):
            return m.group(0)
        return '{' + ', '.join(sorted(parts)) + '}'
    return SET_LITERAL.sub(sort_items, text)


def token_bag(key):
    """Sorted word multiset of `key`: two lines with the same bag differ only in element order."""
    return tuple(sorted(INPUT_WORD.findall(key)))


def volatile_pattern(strings, allow_str=True):
    """Compare distinct failure strings from runs of the same original input. Returns:
    - `('unordered', None, None)` when all strings agree once flat `{...}` set/dict literals are sorted (a Python set
      or a Go map, printed in an order that changes from run to run);
    - `('pattern', loose_re, exact_re)` when all strings share the same framing (exit/exception plus at least 2 fixed
      message words) and differ in at most 2 volatile token positions (a random request token in a fixed message,
      `ValueError: bad payload at tok_3fa9c1e2z`; never a bare `KeyError: '<random>'`);
    - `None` otherwise."""
    if len(strings) < 2:
        return None
    if len({canon_sets(s) for s in strings}) == 1:
        return ('unordered', None, None)
    split = [s.split(' ') for s in strings]
    if len({len(words) for words in split}) != 1:
        return None
    n = len(split[0])
    apart = [i for i in range(n) if len({words[i] for words in split}) > 1]
    # require >= 2 fixed words inside the message (before ` in <frame>`), not in the stack frame
    frame_at = next((i for i in range(3, n) if split[0][i] == 'in'), n)
    fixed_msg = [i for i in range(3, frame_at) if i not in apart and split[0][i] != '<str>']
    if not apart or len(apart) > min(2, n - len(apart)) or len(fixed_msg) < 2:
        return None
    if any(i < 3 for i in apart):  # exit code or exception name itself varied
        return None
    # only a random id or a time may vary (`req_N`, `tok_NaNbz`, a hex run), never a name in the message (a field
    # 'price' or 'qty' is two failures) or the frame after `in`
    if any(i >= frame_at or not all(RANDOM_WORD.search(words[i]) for words in split) for i in apart):
        return None
    exact_parts, loose_parts = [], []
    for i, word in enumerate(split[0]):
        if i in apart:
            exact_parts.append(r'\S+')
            loose_parts.append(r'\S+')
        elif allow_str and '<str>' in word:
            esc = rf'(?:<str>|{QUOTED.pattern})'.join(re.escape(p) for p in word.split('<str>'))
            exact_parts.append(re.escape(word))
            loose_parts.append(esc)
        else:
            exact_parts.append(re.escape(word))
            loose_parts.append(re.escape(word))
    return ('pattern', re.compile(' '.join(loose_parts)), re.compile(' '.join(exact_parts)))


RANDOM_WORD = re.compile(r'\d|(?<=[a-z0-9_-])N|[0-9a-f]{8,}')  # a digit, a masked one (N), or a run of hex


def wildcards(varying):
    """Patterns for keys that differ between the original's own runs: where two of the same shape
    differ in at most 3 words (a random id, a time), and in no more words than they share, any word
    will do there."""
    patterns, shapes = set(), {}
    for key in varying:
        words = key.split(' ')
        shapes.setdefault(len(words), []).append(words)
    for group in shapes.values():
        for i, one in enumerate(group[:200]):
            for other in group[i + 1:200]:
                if token_bag(' '.join(one)) == token_bag(' '.join(other)):
                    continue  # permutations match by anagrams, never free \S+ wildcards
                apart = [n for n, (a, b) in enumerate(zip(one, other)) if a != b]
                if len(apart) <= min(3, len(one) - len(apart)):
                    patterns.add(' '.join(r'\S+' if n in apart else re.escape(word)
                                          for n, word in enumerate(one)))
    return [re.compile(pattern) for pattern in patterns]


def _is_error_start(plain):
    """Does `plain` begin an error block (in any compiler/linter/tool error-report shape)?"""
    if plain.startswith('-->'):  # rustc span line under its error header is part of the same block
        return False
    return bool(ERROR_START.search(plain) or INPUT_PLACE.search(plain)
                or BANNER_DIAG.match(plain) or WEBPACK_ERR.match(plain)
                or ESBUILD_ERR.match(plain) or CMAKE_ERR.match(plain)
                or LINT_DIAG.match(plain) or TOOL_ERROR.match(plain))


# short error tags ERROR_START does not match (`ERR: ...`, `CRITICAL: ...`, `SEVERE: ...`)
EXTRA_ERROR = re.compile(r'\b(?:err|crit(?:ical)?|severe)\b', re.I)


def _said_lines(parsed):
    """Normalized lines already named in `parsed`, so extra_error_lines() leaves them out."""
    if parsed is None:
        return set()
    if parsed.form == 'tests':
        out = set()
        for _, sub in parsed.said:
            if sub is not None:
                out |= _said_lines(sub)
        return out
    blocks = [parsed.said] + list(parsed.causes)
    return {' '.join(line.split()) for block in blocks for line in block if isinstance(line, str) and line.strip()}


def _is_extra_error(plain):
    """Does `plain` look like an error line even after masking paths and quoted values?"""
    if not (_is_error_start(plain) or EXTRA_ERROR.search(plain)):
        return False
    if BANNER_DIAG.match(plain) or LINT_DIAG.match(plain):
        return True
    masked = mask(plain)
    return bool(_is_error_start(masked) or EXTRA_ERROR.search(masked))


def extra_error_lines(text, parsed=None):
    """Error-looking lines in `text` (and indented detail lines under them) that are not already in `parsed`, skipping
    warnings, non-error log noise, summaries, passing tests and stack frames. Used by `check` to tell apart runs that
    end on the same generic error line (`FATAL: worker aborted`) after different earlier errors, without splitting a
    stable failure on ordinary chatter or holding megabytes of output."""
    clean = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    raw_lines = clean.split('\n')
    where = frame_only(raw_lines)
    said = _said_lines(parsed)
    kept, warned, err_indent, err_colon = [], False, None, False
    for idx, line in enumerate(raw_lines):
        plain = ' '.join(line.split())
        if not plain:
            warned, err_indent, err_colon = False, None, False
            continue
        warned = (bool(WARNING.match(line))
                  or warned and (not line[:1].strip()
                                 or bool(SOURCE_LINE.match(line))
                                 or (idx + 1 < len(raw_lines)
                                     and bool(MARKS.fullmatch(raw_lines[idx + 1])))))
        if warned or where[idx] or SUMMARY.search(plain) or is_log_noise(line) \
                or PASS_LINE.match(line) or EXPLAIN_FOOTER.match(line) or WARN_SUMMARY.match(line):
            err_indent, err_colon = None, False
            continue
        if said and (plain in said or any(plain.endswith(': ' + s) for s in said)):
            err_indent, err_colon = None, False
            continue
        if _is_extra_error(plain):
            kept.append(line.rstrip())
            err_indent = indent(line)
            err_colon = plain.endswith(':')
        elif err_indent is not None and (indent(line) > err_indent or err_colon):
            kept.append(line.rstrip())
            err_colon = False
        else:
            err_indent, err_colon = None, False
    return '\n'.join(kept)


def ends_run(lines, parsed, traced, names=None, text=None, kept=None):
    """`lines` (as Lines holds them) from where the failure that ended the run begins: the statement failure() read
    (`parsed`: the exception of the last traceback, the error printed above its frames), with the causes printed
    before it (a worker thread's error under the program's own). What the program printed before it is left out: an
    exception it caught and printed and went on from (`logging.exception()` of a bad row, `printStackTrace()`,
    `console.error(err)`, `traceback.print_exc()`) is not the failure, so its lines are not the first error an
    answer must keep, and the right smallest answer, which drops the row that triggered it, is not set aside for a
    bigger one that keeps it. All of `lines` when the failure was not read from a traceback or a stack (`traced`
    False: valgrind's first error, a compiler's, a bare error line: the first line that looks like one stays), or
    when the statement is nowhere among them (a report its reader rebuilt: a sanitizer's). Where more than one Rust
    thread panicked, from the panic that ended the run on (errors.ending_panic(): main's, else the last). A failure
    read as a line (`Exception in thread "main" X: msg` with no stack of its own) is located as an exception is."""
    panicked = text is not None and kept is not None and ending_panic(text.replace('\r\n', '\n'))
    if panicked:
        at = text.replace('\r\n', '\n').count('\n', 0, panicked[0])  # the panic's line among the output's
        return lines[bisect.bisect_left(kept, at):]
    said, causes, _, _, form = parsed
    if not traced or form not in ('exception', 'line') or not said or not isinstance(said[0], (str, list)):
        return lines

    def head(statement):  # a statement's first line, or its first block's
        line = statement[0]
        return ' '.join((line[0] if isinstance(line, list) else line).split())

    def where(head_line):
        wanted = names.sub('<input>', head_line) if names else head_line
        for test in (lambda plain: plain == wanted, lambda plain: plain.endswith(wanted),  # a prefix: `Uncaught `
                     lambda plain: len(wanted) > 40 and plain[:40] == wanted[:40]):  # a project's folder cut (MSBuild)
            found = [i for i, (plain, _) in enumerate(lines) if test(plain)]
            if found:
                return found[-1]
        return None

    own = where(head(said))
    if own is None and text is not None and kept is not None:
        # the statement's own line is one lines() left out (`RuntimeError: 1 failed worker thread` reads as a
        # runner's summary): where it stood among the output's lines, and so the first of `lines` printed after it
        raw = [' '.join(line.split()) for line in text.replace('\r\n', '\n').split('\n')]
        own = next((bisect.bisect_left(kept, i) for i in range(len(raw) - 1, -1, -1)
                    if raw[i].endswith(head(said))), None)
    before = [at for at in (where(head(statement)) for statement in causes) if at is not None]
    start = min([own if own is not None else 0] + [at for at in before if own is None or at < own])
    return lines[start:] if own is not None or before else lines


def first_error(lines):
    """The keys of an output's first error, compact, in order: its first line that looks like one
    (not a count), and the lines under it up to a blank one (after a banner/CMake header, one blank
    line is crossed so the body is kept) or the next that looks like an error, 4 lines at most.
    Lines.learn() gives it the lines from the failure that ended the run on (ends_run()), so a trace
    the program caught and printed before it is not the first error."""
    keys, cross_blank = [], False
    for plain, key in lines:
        erring = bool(key) and _is_error_start(plain)
        if keys and not key:
            if cross_blank and len(keys) == 1:
                cross_blank = False
                continue
            break
        if keys and (erring or len(keys) == 4):
            break
        if keys or erring:
            if not keys:
                cross_blank = bool(BANNER_DIAG.match(plain) or CMAKE_ERR.match(plain))
            if not plain.startswith('-->'):
                keys.append(compact(key))
    return keys


class Outcome(str):
    """How a run ended, as the search compares runs: `pass`, `timeout`, `output matches`, or a failure's signature
    (`exit 1: KeyError: 'price' in total`). Once shrink or diff has given the runner its input, a failure also has:
    the attributes below, each None (or False) unless the runner, trust() or steady() set it. They are read as plain
    attributes, except in same() and kept_tests(), which also take a plain str (the tests pass some)."""
    full = None  # its strict fingerprint, a Whole, which the final check compares too (None: none to compare)
    printed = None  # the error as printed, cut to 300 characters, for a person to read
    # what was compared when no specific error message was read (`exit code only`, `exit code and last line only`, ...)
    basis = None
    text = None  # the run's output, once shrink or diff has given the runner its input (for Lines)
    tests = None  # a test runner's: (how it ended, failing_tests())
    lines = None  # the target's: every line the original printed (Lines)
    own_folder = None  # whittle work folder named by a failure that is whittle's doing
    sig_re = None  # wildcard signature pattern when 1-2 tokens vary in a fixed message
    sig_exact_re = None  # same without <str> quote expansion (when full is None)
    full_re = None  # wildcard strict pattern keeping <in> echoes intact
    unordered = False  # True when flat `{...}` set/dict order varies between runs
    exact_echoes = False  # diff's target: the input never shrinks, so a copy of it must be the target's to the letter
    pointed = None  # the words of the input's line that a message's bare `line N` points at (pointed_at)
    said_line = None  # that N (line_said)


# a place in what was read, as a message gives it with no file's name before it: `(at line 13, column 10)`, `line 3
# column 5 (char 20)`; not a frame's `File "x.py", line 3` nor `in "<string>", line 3`, nor `line 3 of x.js`
POSITION = re.compile(r'(?<!", )(?<!\', )(?<!",)(?<!\',)\bline (\d+)\b(?! of )', re.I)
WORD = re.compile(r'[^\W\d]\w*')  # a word that starts with a letter (any script) or _
# a file a message names (`x.py`, `rules/a.txt`), whose lines a `line N` in it may count instead of the input's
FILE_NAMED = re.compile(r'(?:[\w.~-]*[/\\])+[\w.-]+|\b[\w-]+\.[a-z][a-z0-9]{0,4}\b(?!\.)')
# pointed_at: the `line N` a message gives is past the end of the file run, so N counts some other text's lines (the
# program's own settings, a line of its script): it pins nothing in the input, and an input-free failure still shrinks
# to nothing
PAST_END = 'past the end'


def pointed_at(said, path, inputs=None):
    """For a message that gives a place in what was read as a bare `line N` (`Cannot overwrite a value (at line 13,
    column 10)`, tomllib's duplicate key, which names no key): the words of that line of the file at `path`, the input
    or a candidate of it, as a frozenset. The masked message reads alike wherever it happened, so the strict check
    compares these too (same_in_full): an answer's line keeps some of the original's words as it shrinks; another
    place, such as a second duplicate key, has others. PAST_END when the file has no line N. None when no such line is
    said, a line of the message names a file that is not the input (`inputs`, an InputScope: N may count that file's
    lines; configparser names it a line above `[line 13]`), `path` is no file, or the line holds no word. The file is
    read a line at a time, so a big input is never held whole."""
    number = line_said(said)
    if number is None or number < 1 or not path or not os.path.isfile(path):
        return None
    if any(inputs is None or not inputs.is_input(name) for line in said for name in FILE_NAMED.findall(line)):
        return None
    count, raw = 0, b''
    try:
        with open(path, 'rb') as handle:
            for count, raw in enumerate(handle, 1):
                if count == number:
                    break
    except OSError:
        return None
    if count != number:  # past the lines read; after a final line end (or in an empty file) one empty line is left
        return None if number == count + 1 and (count == 0 or raw.endswith(b'\n')) else PAST_END
    return frozenset(WORD.findall(raw.rstrip(b'\n').rstrip(b'\r').decode('utf-8', 'replace'))) or None


def line_said(said):
    """The N of the first bare `line N` a message gives (POSITION), or None."""
    found = next((match for line in said for match in [POSITION.search(line)] if match), None)
    return None if found is None else int(found[1])


def pointed_alike(target, outcome):
    """Does an answer point at a line whose words the target's line holds (pointed_at)? True where the target's
    message points at no such line, or the answer's at the same N past its end: a number that stays as the input
    shrinks counts no lines of it. Another N past the end (a default's line 40, where the original said line 7) is
    another place."""
    return (target.pointed in (None, PAST_END)
            or outcome.pointed == PAST_END and outcome.said_line == target.said_line
            or outcome.pointed not in (None, PAST_END) and outcome.pointed <= target.pointed)


def failure(text, inputs=None):
    """What a run's output says went wrong, as raw lines: a Failure (said, causes, frames, tests, form).

    When the output comes from a test runner with per-test failure blocks (`unittest`, `pytest`, `node --test`,
    `cargo test`, `jest`, `vitest`, `mocha`, `go test`, `rspec`, JUnit/Maven/Gradle, `dotnet test`, `PHPUnit`),
    `form` is `'tests'` and `said` is a sorted list of `(test_name, sub_failure)` pairs — every failing test and its
    own failure count. Otherwise `single_failure()` reads the exception (with its message, cause and innermost frame;
    frames outside `inputs` keep their line number), else a compiler's first error (coded or plain `error:`), else
    the line that looks most like an error (`'line'`), or a weak fallback (`'code'`, `'summary'`, `'last'`).
    """
    text = COLOUR.sub('', text).replace('\r\n', '\n').replace('\r', '\n')
    if inputs is not None:
        text = inputs.normalize(text)
    lines = text.split('\n')
    tests = test_failures(lines)
    if tests:
        each_test = [(name, single_failure('\n'.join(body), inputs) if any(line.strip() for line in body) else None)
                     for name, body in tests]
        each_test.sort(key=lambda item: (item[0], render(item[1]) if item[1] else ''))
        return Failure(each_test, [], [], [tests[0][0]], 'tests')
    return single_failure(text, inputs)


def named(statement):
    """A statement's exception name and its whole message: [`pkg.Err [E1]: a`, `  b`] -> ('Err [E1]', 'a b'). With no
    `Name: ` in its first line (a bare `KeyError`, Ruby's `x.rb:3:in 'f': msg (Err)`) the name is None."""
    if not statement:  # nothing was said (an exception cut out of a long output)
        return None, ''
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
    # masked: a quoted uuid or temp name is no key
    limit = 2000 if is_key or (len(masked) > 120 and has_missing_key(masked, is_key)) else 120
    message = cut(masked, limit)
    return f'{name}: {message}' if name and message else name or message


def signature(text, inputs=None):
    """Name a failure by what survives any change to the input: the exception and its message (masked), the
    innermost function, the failed tests.

    Without this, plain delta debugging drifts: shrinking a crash in a JSON parser happily ends at an empty file,
    which also exits 1, but with a syntax error, a different and much easier bug. The message matters where no
    function is printed (pytest's tracebacks): there "TypeError" alone let a diff drift from the real check to
    `__init__() takes 1 positional argument` (measured on the README's pytest regression, issue 15412). Every line of
    a message counts (a validator's `failed:` with the reason on the next line drifted to another reason). With no
    exception, a compiler-style diagnostic (`file:line[:col]: [fatal ]error: msg`, or rustc's `error[E0308]: msg`, or
    plain `error:`) takes its first match without the location, since compilers print the real error first and a
    summary (`1 error generated.`) last, plus the notes under it. Other programs get their last error-looking line
    that is not a count instead, masked, so a path or a number in it cannot split one failure in two. An exception
    raised from another one names that first one too (`RuntimeError: wrapper` from a ValueError and from a KeyError
    are two bugs).
    """
    return render(failure(text, inputs))


def render(parsed):
    """signature() from what failure() read (`parsed`, a Failure)."""
    said, causes, frames, tests, form = parsed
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


def render_in_full(parsed, source):
    """strict() from what failure() read (`parsed`), with `source` a Source."""
    said, causes, frames, tests, form = parsed
    echoes = []

    def masked_in_full(statement):
        name, _ = named(statement) if statement else (None, '')
        is_key = bool(name and MISSING_KEY_ERROR.search(name))
        # what a test runner's assertion got is the failure, so its numbers stay: in a bun test, `Received: 1900` (the
        # bug) and `Received: 10000` (a literal left in the test) read alike, and the answer dropped the function
        asserted = any(ASSERT_LINE.match(line) for line in statement)
        text = mask(' '.join(line.strip() for line in statement if line.strip()), source, 2000,
                    key_error=is_key, numbers=asserted)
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
        return Whole(f'{kind}: {masked_in_full([message])}', echoes)
    if form in ('line', 'code', 'summary', 'last'):
        tail = (' at ' + frames[0]) if frames else ''
        text = masked_in_full(said)
        return Whole(text + tail, text.echoes) if tail else text
    parts = [masked_in_full(said)] if said else []
    return Whole(' '.join(parts + ['in ' + frame for frame in frames]
                          + [f'(from {masked_in_full(cause)})' for cause in causes] + tests), echoes)


def numbers_said(parsed, source):
    """The numbers a failure says (what failure() read, `parsed`): {its test's name, or '': [each number, in order]}.
    Its messages only, not its frames, masked as the strict fingerprint is but with numbers kept: text copied from the
    input reads <in>, a path <path>, and a place, a position or a time (PLACE, WHERE_OR_WHEN) is left out."""
    said, causes, _, _, form = parsed
    if form == 'tests':
        return {name: numbers_said(sub, source).get('', []) for name, sub in said if sub}
    statements = ([[diagnostic(said)[1]]] if form == 'diagnostic' else [said] * bool(said)) + list(causes)
    # places and positions go first: the strict mask reads `line` as <in> where the input has that word
    messages = [WHERE_OR_WHEN.sub(' ', PLACE.sub(' ', ' '.join(line.strip() for line in statement if line.strip())))
                for statement in statements]
    return {'': NUMERAL.findall(' '.join(mask(message, source, 2000, numbers=True) for message in messages))}


def failing_tests(parsed, source=None):
    """A test runner's failure test by test, for kept_tests(): (the first test it reported, every
    test), each as (signature() of it, render_in_full() of it, or None without `source`). None for
    any other failure."""
    said, _, _, tests, form = parsed
    if form != 'tests':
        return None

    def test(name, sub):
        full = sub and render_in_full(sub, source) if source is not None else None
        return (f'{name}: {render(sub)}' if sub else name,
                None if source is None else Whole(f'{name}: {full}' if sub else name,
                                                   full.echoes if sub else ()))
    each = [test(name, sub) for name, sub in said]
    return each[[name for name, _ in said].index(tests[0])], each


def kept_tests(target, outcome, full=False):
    """Does a test runner's answer fail as the target with fewer tests? Each test it fails, it fails
    as the original did, and the test the original reported first is one of them: that one is the
    failure, as a compiler's first error is; the others may go (an answer that kept every failing
    test was big and slow). Order is no matter (parallel runners). `full`: in full too."""
    if not getattr(target, 'tests', None) or not getattr(outcome, 'tests', None):
        return False
    (how, (first, each)), (its_how, (_, kept)) = target.tests, outcome.tests

    def alike(test, answers):
        return test[0] == answers[0] and (not full or whole_alike(test[1], answers[1], exact=getattr(target, 'exact_echoes', False)))
    return how == its_how and any(alike(first, test) for test in kept) \
        and all(any(alike(test, answers) for test in each) for answers in kept)


def as_printed(parsed):
    """What failure() read (`parsed`) as the program printed it, on one line, cut to 300 characters: for a person
    comparing two errors, which masked could read the same (`KeyError: <in>` for each of two keys)."""
    said, causes, frames, tests, form = parsed
    if form == 'tests':
        return cut(' | '.join(f'{name}: {as_printed(sub)}' if sub else name for name, sub in said), 300)

    def line(statement):
        return ' '.join(part.strip() for part in statement if part.strip())
    return cut(' '.join([line(said)] * bool(said) + ['in ' + f for f in frames] + [f'(from {line(c)})' for c in causes]
                        + tests), 300)


# Where target has `<in>`, a candidate whose shrunk quoted value was too short (`','` of `'1,50'`) or rearranged
# (`'1,3'` of `'1,2,3'`) to count as copied on its own keeps it quoted literally; match `<in>` against `<in>`, a
# non-blank quoted value, or a run of them separated by punctuation/spaces (no quotes in the gap: disjoint, linear).
SLOT_UNIT = re.compile(rf'<in>|{QUOTED.pattern}')
SLOT_GAP = r'[^\w<>\'"`‘’“”«»]*'
SLOT_RUN = rf'(?:<in>|{QUOTED.pattern})(?:{SLOT_GAP}(?:<in>|{QUOTED.pattern}))*'


def matched_echoes(target, whole):
    """If `whole` matches `target` with one or more `<in>` slots filled by a non-blank literal quoted value (or a run
    of `<in>` and quoted values), return `[(echo, split_long, literal_word), ...]` (one per `<in>` in `target`,
    `split_long` True only for a bare `<in>`, `literal_word` None, or `(lead, tail)` when a quoted value in it holds a
    word: the text before the first and after the last such value, see remains_of). Else None."""
    if '<in>' not in target or not QUOTED.search(whole):
        return None
    parts = target.split('<in>')
    m = re.fullmatch(f'({SLOT_RUN})'.join(re.escape(part) for part in parts), whole)
    if m is None:
        return None
    echoes, at, result = whole.echoes, 0, []
    for group in m.groups():
        if group == '<in>':
            if at >= len(echoes):
                return None
            result.append((echoes[at], True, None))
            at += 1
            continue
        pieces, pos, with_word = [], 0, []
        for unit in SLOT_UNIT.finditer(group):
            pieces.append(group[pos:unit.start()])
            tok = unit.group(0)
            if tok == '<in>':
                if at >= len(echoes):
                    return None
                pieces.append(echoes[at])
                at += 1
            else:
                plain = unescaped(tok[1:-1])
                if not ''.join(plain.split()):
                    return None
                pieces.append(plain)
                if INPUT_WORD.search(plain):
                    with_word.append(len(pieces) - 1)
            pos = unit.end()
        pieces.append(group[pos:])
        literal_word = (''.join(pieces[:with_word[0]]), ''.join(pieces[with_word[-1] + 1:])) if with_word else None
        result.append((''.join(pieces), False, literal_word))
    return result if at == len(echoes) else None


def whole_alike(target, whole, pattern=None, unordered=False, exact=False):
    """Does a strict fingerprint match the target's? The same text, and at each <in> the answer's copy of the input is
    the target's, or what is left of it once the input shrank: its characters in order, some left out ('BAD' of
    'aaaBADbbb', 'n1 BAD' of 'n1 n2 BAD', ',' of '1,50', '1,3' of '1,2,3'). A value found anywhere in the input would
    not do: when the input names both keys, an answer failing on the other key would read as verified, and in a diff of
    code, which names every key it looks up, always. `exact` (diff: the input never shrinks, a candidate's line is
    GOOD's or BAD's whole): what each <in> stands for is the target's to the letter, '-150' is no '150'."""
    if whole is None:
        return False
    left = (lambda echo, of, **_: echo == of) if exact else remains_of
    text_ok = (whole == target or (unordered and canon_sets(whole) == canon_sets(target))
               or (pattern is not None and pattern.fullmatch(whole) is not None))
    if text_ok:
        return len(whole.echoes) == len(target.echoes) and all(
            left(echo, of) for echo, of in zip(whole.echoes, target.echoes))
    if pattern is None:
        if unordered:  # canon_sets gives a plain str: the echoes go with it
            target, whole = Whole(canon_sets(target), target.echoes), Whole(canon_sets(whole), whole.echoes)
        matched = matched_echoes(target, whole)
        if matched is not None and len(matched) == len(target.echoes):
            return all(left(echo, of, split_long=split_long, literal_word=literal_word)
                       for (echo, split_long, literal_word), of in zip(matched, target.echoes))
    return False


def remains_of(part, whole, split_long=True, literal_word=None):
    """Is `part` what is left of `whole` with some of its parts taken out: its characters in order, and each of its
    words one of `whole`'s, in order ('n1 BAD' of 'n1 n2 BAD'), or (when `split_long`) what is left of a word longer
    than 16 characters, which shrink's letters round splits ('BAD' of 'aaa...BAD...bbb')? A word cut short names
    another thing: 'id: auto' is no remains of 'grid: auto', nor 'A10' of 'A42'.

    So does a name that lost a word ('b.c' of 'a.b.c', 'main' of 'src/app/main', ': on' of 'arrow: on', 'v1' of
    'v1.2', 'users/posts' of 'users/42/posts') or its leading / or ../ ('etc/app/conf' of '/etc/app/conf'): a name is
    words joined by . / - or :: ('a.b.c', 'src/app.py', 'v1.2'), and, when it is all of `whole`, by ': ' too
    ('arrow: on'); see is_name for what is no name ('n/a'). A name may go whole ('BAD' of 'load src/a.py BAD'). Data
    loses words freely: ',' of '1,50', '[BAD]' of '[7, BAD]', '13' of '2025-13' (no word of it starts with a letter).

    But not a short quoted value that is no copy of the input on its own and holds a word (`literal_word`, the text
    around it in `part` as matched_echoes gives it): that value may lose only middle items of a list ('1,3' of
    '1,2,3'; see is_list_remains), so '15' of '-15', '50' of '1,50', '5' of '0.5' and '1.3' of '1.2.3' are other
    values. A value with no word left may go: ',' of '1,50' (and '.' of '1.5', which no rule of this shape can tell
    from it)."""
    if not in_order(part, whole):
        return False
    if literal_word is not None and part != whole and not literal_remains(part, whole, *literal_word):
        return False  # a literal value with a word: '15' of '-15', '50' of '1,50', '1.3' of '1.2.3' are other values
    if NAME.fullmatch(whole.strip()) and is_name(whole):  # all of it one name ('arrow: on')
        return same_name(part, whole)
    units = iter(name_units(whole))
    return all(any(unit_remains(unit, its, split_long) for its in units) for unit in name_units(part))


LIST_ITEM_GAP = re.compile(r'\s*[,;]\s*|\s+')  # what separates the items of a list: 1,2,3  1, 2, 3  1 2 3


def literal_remains(part, whole, lead, tail):
    """Is `part` what is left of `whole` where a short literal value that holds a word stands between `lead` and `tail`
    (copies of the input that run into it: 'row ' and '' in 'row 1,3')? Only that value is looked at."""
    if not (whole.startswith(lead) and whole.endswith(tail) and len(lead) + len(tail) <= len(whole)
            and part.startswith(lead) and part.endswith(tail)):
        return False
    return is_list_remains(part[len(lead):len(part) - len(tail)], whole[len(lead):len(whole) - len(tail)])


def is_list_remains(part, whole):
    """Is `part`, a short literal value that holds a word, `whole` with some middle items of a list taken out ('1,3'
    of '1,2,3')? It keeps the first and the last character, and each of its items (words split at , ; and spaces, so
    '1.2.3' is one item) is one of `whole`'s, in order. A value cut at its start or end ('15' of '-15', '50' of '1,50'),
    or with a word taken out of one item ('1.3' of '1.2.3', '2025-31' of '2025-12-31'), is another value."""
    if part[:1] != whole[:1] or part[-1:] != whole[-1:]:
        return False
    items = iter(item for item in LIST_ITEM_GAP.split(whole) if item)
    return all(any(item == its for its in items) for item in LIST_ITEM_GAP.split(part) if item)


NAME = re.compile(r'[./]*\w+(?:(?:[./-]|::?|: )\w+)+/?')  # a value that is all one name, 'key: value' included
LEAD = re.compile(r'[./]*')  # a name's start: '/' of '/etc/app', '../' of '../lib/util'
UNIT = re.compile(r'(?<!\w)[./]*\w+(?:(?:[./-]|::)\w+)*')  # a word, or words joined into a name ('a.b.c', '/src/app/main')
LETTER_WORD = re.compile(r'(?<!\w)[^\W\d]\w*')  # a word that starts with a letter or _


def is_name(joined):
    """Do these joined words name a thing? One of them starts with a letter or _ ('1.2.3' and '2025-13' are data),
    and there are 3 or more, or one has 2+ characters: two one-letter words are an abbreviation, a value ('n/a',
    'w/o', 'i/o'), and 'n/' is what is left of 'n/a' when a field shrinks."""
    words = INPUT_WORD.findall(joined)
    return LETTER_WORD.search(joined) is not None and (len(words) >= 3 or any(len(word) >= 2 for word in words))


def same_name(part, whole):
    """Is `part`, which is `whole` with some characters left out, the same name? It has all of its words (letter
    words and number words: 'v1' is no remains of 'v1.2', nor '/users/posts' of '/users/42/posts') and its leading
    / or ../ ('etc/app/conf' is no remains of '/etc/app/conf'). Only a joiner may go: 'arrow:on' of 'arrow: on'."""
    return INPUT_WORD.findall(part) == INPUT_WORD.findall(whole) and LEAD.match(part)[0] == LEAD.match(whole)[0]


def name_units(text):
    """The words of `text`, with words joined into a name (one of them starting with a letter or _) as one unit."""
    units = []
    for m in UNIT.finditer(text):
        if len(INPUT_WORD.findall(m[0])) > 1 and is_name(m[0]):
            units.append(m[0])
        else:
            units.extend(INPUT_WORD.findall(m[0]))
    return units


def unit_remains(unit, its, split_long):
    """Is the answer's word or name `unit` what is left of the original's `its`? A word is the same word, or a piece
    of a long one (`split_long`); a name keeps all of its words, the number words too, and its leading / or ../."""
    if unit == its:
        return True
    if INPUT_WORD.fullmatch(its):
        return split_long and len(its) > SPLIT_LONGER and INPUT_WORD.fullmatch(unit) is not None \
            and in_order(unit, its)
    return same_name(unit, its)


SPLIT_LONGER = 16  # shrink's letters round splits a run of letters or of digits longer than this (shrink.letters)


def in_order(part, whole):
    """Are `part`'s characters in `whole`, in order?"""
    rest = iter(whole)
    return all(char in rest for char in part)


def under_gutter(lines, at):
    """Is lines[at] (a SUGGESTION) one of a block of them right under a compiler's `|` gutter line?"""
    while at > 0 and SUGGESTION.match(lines[at - 1]):
        at -= 1
    return at > 0 and GUTTER.fullmatch(lines[at - 1]) is not None


@functools.lru_cache(maxsize=64)
def with_any_quote(target):
    """The target as a pattern in which each <str> matches any quoted text (or <str>)."""
    return re.compile(rf'(?:<str>|{QUOTED.pattern})'.join(re.escape(part) for part in target.split('<str>')))


def same(target, outcome):
    """Does a run end as the target did, by its signature? Where the target reads <str> (quoted text too long to be a
    key), any quoted text will do: a message that quotes its input shrinks with it (an input quoted in 40 characters
    read as a key, and the answer stopped at 41 bytes around the 3 that mattered)."""
    return (outcome == target or kept_tests(target, outcome)
            or (getattr(target, 'unordered', False) and canon_sets(outcome) == canon_sets(target))
            or (getattr(target, 'sig_re', None) is not None
                and target.sig_re.fullmatch(outcome) is not None)
            or '<str>' in target and with_any_quote(target).fullmatch(outcome) is not None)


def same_in_full(target, outcome):
    """same(), and a strict fingerprint that matches the target's too (whole_alike). Where the target has none (its
    whole error changed from run to run), the very same fingerprint: same()'s wildcard is safe only with the strict
    check behind it. Without it, `KeyError: <str>` (a long message) took a 0-byte answer's `KeyError: 'currency'`."""
    if not pointed_alike(target, outcome):
        return False
    if target.full is None:
        if target.unordered:
            return canon_sets(outcome) == canon_sets(target)
        if target.sig_exact_re is not None:
            return target.sig_exact_re.fullmatch(outcome) is not None
        return outcome == target
    return same(target, outcome) and whole_alike(
        target.full, outcome.full, target.full_re, target.unordered, target.exact_echoes) \
        or kept_tests(target, outcome, full=True)


def in_full(outcome):
    """An outcome's strict fingerprint and what its <in>s stand for: two runs alike to the letter have the same."""
    return outcome.full, () if outcome.full is None else outcome.full.echoes


def fails_otherwise(target, outcomes):
    """The first of an answer's runs that ends as the target by its signature but not in full, when every run ends
    as the target by its signature; else None (a flaky answer is no reason to search again)."""
    if all(same(target, outcome) for outcome in outcomes):
        return next((outcome for outcome in outcomes if not same_in_full(target, outcome)), None)
    return None


def differs(target):
    """How an answer that fails as the target by its fingerprint can still differ, for the NOT verified line."""
    return 'with another whole error' if target.full is not None else 'not exactly'


def two_errors(target, outcome):
    """The original's error and an answer's as printed, one under the other, for a person to compare."""
    def readable(outcome):
        return outcome.printed or cut(outcome.full or outcome, 300)
    both = f'  original: {readable(target)}\n  answer:   {readable(outcome)}'
    if not pointed_alike(target, outcome):  # the masked errors read alike: where each points tells them apart
        both += (f"\n  the original's points at a line with {', '.join(sorted(target.pointed))}; the answer's at "
                 + (f'line {outcome.said_line}, past its end' if outcome.pointed == PAST_END
                    else f"one with {', '.join(sorted(outcome.pointed))}" if outcome.pointed else 'none of those'))
    return both
