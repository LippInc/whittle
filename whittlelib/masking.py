"""Masking: what changes from run to run, or with the input, is blanked out of a message before two runs are
compared (ids, addresses, paths, numbers, quoted values), while what names the failure stays (keys, short names, exit
statuses). The strict mask of the final check also marks text copied from the input as <in>."""
import re

from .text import cut


# straight quotes (with \' / \" escapes inside): one next to a letter (can't) starts no value; curly quotes, guillemets
# and backticks pair
QUOTED = re.compile(r"(?<!\\)\B(?:'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\")\B|‘[^’\n]*’|“[^”\n]*”|«[^»\n]*»|`[^`\n]*`")
KEPT_QUOTE = re.compile(r'[^\W\d][\w.-]*(?: \w[\w.-]*)*')  # a key or short phrase kept in the fingerprint
# a status keeps its number: `exit status 99` names a failure (a crash, not a usage error), where other numbers are
# sizes, counts or places
STATUS = re.compile(r'\b(?:exit(?:ed)?(?: with)?(?: status| code)?|status|code|errno|signal|rc|returncode)\s*[=:]?\s*-?\d+',
                    re.I)
# compiler detail lines naming the missing symbol or package/class (javac `symbol:`/`location:`, ghc `not in scope:`):
# never masked to <in> or <path>
SYMBOL_DETAIL = re.compile(
    r'\b(?:symbol:\s+\w+\s+[\w.$<>()\[\], ]{1,80}?(?=\s+location:|\n|$)'
    r'|location:\s+\w+\s+[\w.$<>]{1,80}'
    r'|not in scope:\s+[\w.$]{1,80})',
    re.I,
)
WORD = re.compile(r'(?<![<\w])\w+(?![\w>])')  # a word, not the inside of a mask's <tag>
INPUT_WORD = re.compile(r'\w+')  # a word of the input, or of a quoted value looked up in it
BRACKET = re.compile(r'[()\[\]{}]')  # in a quoted value it reads as code, not as a key
REPR_ESCAPE = re.compile(r'\\([nrt\\\'"])')  # repr's escapes: \n \r \t \\ \' \"
RUN_GAP = r'[^\w<>]*'  # what may stand between words copied from the input one after another, which are one copy
KEEPABLE = re.compile(
    rf'{QUOTED.pattern}|(?P<status>{STATUS.pattern})|(?P<symbol>{SYMBOL_DETAIL.pattern})', re.I
)  # what mask() may keep, in one pass
VOLATILE_FIRST = [  # blanked out before kept quoted text is set aside (so a quoted uuid or temp name becomes <str>)
    (r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', '<uuid>'),
    (r'0x[0-9a-f]+', '<hex>'),
    # an id or hash without 0x (`d4c3cd8c91a0`, a git commit): seven or more hex digits, a letter and a digit among
    # them. N, as a random one of digits alone reads
    (r'(?<![0-9a-z])(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,}(?![0-9a-z])', 'N'),
    (r'\btmp[a-z0-9_]{8}\b', '<tmp>'),  # Python's temp names (tempfile): random, yet word-like
    (r"(?<=\bname=)(['\"])(Task|Thread|Worker)-\d+\1", r'\1\2-N\1'),  # asyncio Task-N / Thread-N
    (r'\b(Thread|PoolWorker|ForkPoolWorker|SpawnProcess)-\d+\b', r'\1-N'),  # thread/pool worker ids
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
    rf'(?:(?:[A-Za-z]:[\\/]|(?<![\w./-])\.{{1,2}}/|(?<![\w.\\-])[\w.-]+\\(?!{ESCAPE})|(?<![\w)\]])/|(?<![\w])/(?!\d+(?![\w./\\-]))|\\(?!{ESCAPE}))'
    rf'{PATH_CHAR}+'
    rf'|(?<![\w./-])[\w.-]+/(?:{PATH_SEG}+/{PATH_CHAR}*|{PATH_SEG}+\.[A-Za-z0-9]{{1,8}}(?![\w/])))'
)  # absolute or relative paths (not prose a/b, nor escapes \z, \777, \x81\x82, \u00e9clair, \\, \*); a / glued to a
#    name with a number alone after it starts none: jq's `currency_symbol/0`, Erlang's and Elixir's `fun/2` name a
#    function by its arity (jq's `name/0`)
# keep digits inside escapes (\x81, \u00e9, \777, \033) and a function's arity after its name (`f/0` is not `f/1`),
# the name copied from the input too (then a slot, `<...>`, when this runs)
NUMBER = re.compile(rf'(\\{ESCAPE}|(?<=[A-Za-z_>]/)\d+(?!\w|\.\d))|\d+')
MISSING_KEY_ERROR = re.compile(r'(?:^|\.)(?:KeyError|KeyNotFoundException|MissingKeyError|NoOptionError|NoSectionError)$')
MISSING_KEY_BEFORE = re.compile(
    r'(?:'
    r'(?:key|property|attribute|option|section)\s+not\s+found\s*:\s*'
    r'|The given key\s+'
    r'|\(\s*(?:reading|setting|evaluating)\s+'
    r'|(?:read|set|destructure)\s+property\s+'
    r'|has no (?:attribute|property|key)\s+'
    r'|Undefined (?:array )?(?:key|index|property|variable|name|identifier|symbol)\s*:?\s*'
    r'|(?:No option|No section:?)\s+'
    r'|(?:missing|unknown|undeclared)\s+(?:key|property|attribute|option|identifier|variable|'
    r'name|symbol)\s*:?\s*'
    r'|cannot find (?:value|type|function|struct|macro|module|name|symbol|variable|method|'
    r'field|class)\s+'
    r"|(?:can't|cannot)\s+resolve\s+"
    r'|candidate:\s*'
    r'|use of undeclared identifier\s+'
    r'|no (?:member|method|field|function) named\s+'
    r'|JSONObject\['
    r'|(?P<key>(?<!\w)(?:key|name|the name|symbol)\s+)'
    r')$',
    re.I,
)
MISSING_KEY_AFTER = re.compile(  # matched where a quoted value ends (match() anchors it there)
    r'(?:\s*(?:was not present|not found|is missing|does not exist|is not defined'
    r'|undeclared|not in scope)|\]\s*not found)',
    re.I,
)
VOLATILE_MARK = re.compile(r'<(?:uuid|hex|tmp)>')
SET_ITEM = r'\'(?:\\.|[^\'\\\n])*\'|"(?:\\.|[^"\\\n])*"|-?\d+(?:\.\d+)?'
# a set as Python prints it, in an order that changes with each process's string hashes: two or more quoted strings
# or numbers in braces, no `key: value` (a dict prints in insertion order, the program's)
PRINTED_SET = re.compile(rf'\{{\s*(?:{SET_ITEM})(?:\s*,\s*(?:{SET_ITEM}))+\s*\}}')
# a map as Rust's HashMap prints it ({:?}), in an order that changes with each run's random hash seed: `{"auth":
# Service { port: 8000, healthy: true }, "mail": ...}`, each item a "double-quoted" key, `:`, and any value. Its
# items are read in one order (sorted), each with its value: a map whose values differ still differs. Not Python's
# dict, whose keys repr writes in 'single' quotes: it prints in insertion order, the program's, which stays
# (test_a_set_printed_in_another_order_is_the_same_failure); nor a map with number keys, which both print alike
MAP_KEY = r'"(?:\\.|[^"\\\n])*"'
MAP_START = re.compile(rf'\{{\s*{MAP_KEY}\s*:\s')
MAP_ITEM = re.compile(rf'{MAP_KEY}\s*:\s*\S')
QUOTE_AT = re.compile(r'\'(?:\\.|[^\'\\\n])*\'|"(?:\\.|[^"\\\n])*"')  # quoted text, read past whole: a , { } in it
MAP_SPAN = 2000  # characters a map may span: past that it is read in its order (a hostile `{"a": {"a": ...` stays fast)
MAP_TRIES = 32  # maps looked for in one text, for the same reason
OPENS, CLOSES = '([{', ')]}'


def map_items(text, start):
    """The items of the printed map whose `{` is text[start], and the index just past its `}`; (None, start) when
    what starts there is no such map on one line (an item not `key: value`, one item only, brackets that do not
    close)."""
    items, depth, at, i = [], 0, start + 1, start + 1
    end = min(len(text), start + MAP_SPAN)
    while i < end:
        char = text[i]
        if char in '\'"':
            quoted = QUOTE_AT.match(text, i)
            i = quoted.end() if quoted else i + 1
            continue
        if char == '\n':
            return None, start
        if char in OPENS:
            depth += 1
        elif char in CLOSES:
            if depth == 0:
                if char != '}':
                    return None, start
                items.append(text[at:i].strip())
                ok = len(items) >= 2 and all(MAP_ITEM.match(item) for item in items)
                return (items, i + 1) if ok else (None, start)
            depth -= 1
        elif char == ',' and depth == 0:
            items.append(text[at:i].strip())
            at = i + 1
        i += 1
    return None, start


def sorted_maps(text):
    """`text` with the items of each printed map in it (see MAP_START), and of each map inside one, sorted."""
    if '{' not in text:
        return text
    out, at = [], 0
    for tries, start in enumerate(MAP_START.finditer(text)):
        if tries >= MAP_TRIES:
            break
        if start.start() < at:
            continue  # inside a map already read: its items were sorted with it
        items, end = map_items(text, start.start())
        if items is not None:
            out += [text[at:start.start()], '{' + ', '.join(sorted(sorted_maps(item) for item in items)) + '}']
            at = end
    return ''.join(out) + text[at:]


SEARCHES = 32  # searches of the input's text per message, for text that is no word of it (see Source)
LONG_RUN = re.compile(r'[A-Za-z0-9]{65,}')  # in source code: an opaque blob letters() may split, never an identifier
# in any other input (data, text) shrink's letters() splits every run of more than 16 letters or of digits
SPLIT_RUN = re.compile(r'[A-Za-z]{17,}|[0-9]{17,}')
STEM = re.compile(r'(\w*[^\Ws])s\Z')  # singular form of a word (matches fingerprint.PLURAL)


def word_stem(word):
    """`word` without a trailing plural `-s` (for words of 3+ characters, so `is`/`as` stay themselves)."""
    m = STEM.fullmatch(word) if len(word) >= 3 else None
    return m[1] if m else word


class Whole(str):
    """A strict fingerprint: its text, in which <in> stands for text copied from the input, and `echoes`: that text,
    one per <in>, in order (see whole_alike)."""

    def __new__(cls, text, echoes=()):
        whole = super().__new__(cls, text)
        whole.echoes = tuple(echoes)
        return whole


class Source:
    """The input's text, for the strict fingerprint, which asks of each quoted value and word of a message whether it
    was copied from the input. The input's words are a set, made once, so a word is looked up, not searched for.
    Substrings of a word are searched only inside the runs shrink's letters round can split: in source code
    (`is_source`, the default) opaque runs longer than 64 characters, never ordinary identifiers (`test` inside
    `unittest`, `A` inside `A42`); in any other input every run of more than 16 letters or of digits (a culprit inside
    `xxx...BOOMyyy...` shrinks to `BOOM`, which still reads as the input's). At most SEARCHES times
    per message, and not past that, which only makes the check stricter: on a 20 MB input one search takes about 20 ms,
    and a message of 3,000 words found nowhere took 60 s per run. Searches made are kept (4,096 pieces of up to 200
    characters, as a cache of values up to 64 KB held 240 MB): the same pieces come back run after run."""

    def __init__(self, text, is_source=True):
        self.text = text
        self.words = frozenset(INPUT_WORD.findall(text))
        self.stems = frozenset(word_stem(w) for w in self.words if len(w) >= 2)
        self.blobs = '\n'.join((LONG_RUN if is_source else SPLIT_RUN).findall(text))
        self.searched = {}  # piece -> whether the input holds it

    def _search(self, piece, haystack, budget, cache_key=None):
        if budget[0] <= 0:
            return False
        budget[0] -= 1  # counted whether or not the answer is kept: the same text always reads the same
        key = piece if cache_key is None else cache_key
        held = self.searched.get(key)
        if held is None:
            held = piece in haystack
            if len(piece) <= 200:
                if len(self.searched) >= 4096:
                    self.searched.clear()
                self.searched[key] = held
        return held

    def holds(self, piece, budget):
        """Does the input hold `piece`? `budget` ([searches left]) is the message's own."""
        if piece in self.words:
            return True
        return self._search(piece, self.text, budget)

    def holds_word(self, word, budget, stems=False):
        """Does the input hold `word` as a whole word (or, for 3+ characters, inside a run letters() splits)? With
        `stems`, singular/plural forms (`test`/`tests`) match alike so Lines's PLURAL rule never splits a line."""
        if word in self.words:
            return True
        if stems and len(word) >= 2 and word_stem(word) in self.stems:
            return True
        if not self.blobs or len(word) < 3:
            return False
        probe = word_stem(word) if stems else word
        if len(probe) < 3:
            return False
        return self._search(probe, self.blobs, budget, ('blob', probe))


ONLY_SPACE = re.compile(r'\s*\Z')


def is_missing_key(text, start, end, inner, key_error, after=0):
    """Is the quoted span `text[start:end]` a missing key or property name, which stays intact at any length in both
    the signature and the strict fingerprint (never masked to `<str>` or `<in>`)? `after`: where the quoted value
    before this one ended. The words that name a key (MISSING_KEY_BEFORE) hold no quote, so they are looked for only
    from there: looked for in all the text before each quote, one message of 8,000 quoted values (`{"a": {"a": ...`)
    took 75 s."""
    if '\n' in inner or VOLATILE_MARK.search(inner):
        return False
    m = MISSING_KEY_BEFORE.search(text, after, start)
    if m:
        if m.group('key') and not MISSING_KEY_AFTER.match(text, end):
            return False
        return True
    if key_error and ONLY_SPACE.match(text, end):
        prefix = text[:start].strip()
        if not prefix or MISSING_KEY_ERROR.search(prefix.rstrip(':').strip()):
            return not any(c.isspace() for c in inner) or (not BRACKET.search(inner) and len(inner.split()) <= 5)
    return False


def has_missing_key(text, key_error=False):
    """Does `text` hold a quoted missing key (so summary() should not truncate it at 120 characters)?"""
    after = 0
    for m in QUOTED.finditer(text):
        if is_missing_key(text, m.start(), m.end(), m.group(0)[1:-1], key_error, after):
            return True
        after = m.end()
    return False


def mask(text, source=None, size=None, key_error=False, numbers=False, stems=False):
    """Blank out what changes from run to run or with the input: ids, addresses, quoted values, paths (temp folders
    included) and numbers (which covers times and dates too), and keep what names the failure. With `source` (a
    Source: the input) the mask is the strict one of the final check, and gives a Whole cut to `size` characters.

    What stays: a quote next to a letter (can't) starts no value. A quoted word or short phrase stays (at most 40
    characters of word tokens — a letter (any script: 'žanr' drifted to 'šokk') or _, then letters, digits, _ . - —
    separated by single spaces: a key, a name, a type, a module): `KeyError: 'price'` and `KeyError: 'name'` are two
    bugs, and shrinking drifted from the first to the second while both read `KeyError: <str>`; letters and _ alone
    still let 'tax-rate' drift to 'unit-price'. Kept quoted text keeps its digits too (masking digits inside quotes let
    'col1' drift to 'col2', and masking spaces let 'first name' drift to 'last name'), while Python's own temp names
    (tmp + 8 random characters) are masked as <tmp> first. A missing key or property name stays at any length (and never
    reads `<in>` in strict mode, so shrinking a long missing key to `''` or a prefix is another failure). A bare
    backslash escape (`\\z`, `\\x81`, `\\u00e9`, `\\N{...}`) not followed by another path component stays intact (masked
    as paths, `\\z` and `\\q` read the same). A status (`exit status 99`) keeps its number: a crash and a usage error
    differ only there.

    The strict mask: a quoted value reads <in> only when it was copied from the input (it shrinks with the input);
    any other quoted text stays, of any length. A word copied from the input reads <in> too, and so does a run of
    such words: a message that repeats a long input unquoted differed in full between the original and every answer,
    and the second search found nothing. Each <in> keeps the text it stands for (`echoes`): `KeyError: <in>` alone
    did not tell the input's two keys apart. A printed set's items are read in one order (sorted): the original's
    runs can agree on one order and an answer's print another; so are a printed map's, each with its value (Rust's
    HashMap printed in a new order each run read as many failures)."""
    text = PRINTED_SET.sub(lambda m: '{' + ', '.join(sorted(re.findall(SET_ITEM, m[0]))) + '}', text)
    text = sorted_maps(text)
    for pattern, placeholder in VOLATILE_FIRST:
        text = re.sub(pattern, placeholder, text, flags=re.I)
    kept, tag, slot, pslot = [], '<\x00>', '<\x01>', '<\x02>'  # kept text, quoted/word copies, path-like copies
    while tag in text:
        tag = tag[:-1] + '\x00>'
    while slot in text:
        slot = slot[:-1] + '\x01>'
    while pslot in text:
        pslot = pslot[:-1] + '\x02>'
    quoted, paths, budget, last = [], [], [SEARCHES], [0]  # last: where the quoted value before ended

    def keep(match):
        word = match.group(0)
        if not match['status'] and not match['symbol']:
            inner = word[1:-1]
            after, last[0] = last[0], match.end()
            if is_missing_key(text, match.start(), match.end(), inner, key_error, after):
                kept.append(word)
                return tag
            if source is not None:
                plain = unescaped(inner)
                if not copied(plain, source, budget):
                    # compared to the letter: a key or short phrase, a value too short to be evidence of copying
                    # ('5', '//'), a piece of the input that is no whole token of it ('13' of 20251301), or a value
                    # made of input numbers ('5,2' of x=5 y=2): masked as numbers or paths, '5,2' and '7,8' read the
                    # same
                    parts = INPUT_WORD.findall(plain)
                    if len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner) or len(''.join(plain.split())) < 3 \
                            or source.holds(plain, budget) \
                            or parts and all(n.isdigit() and n in source.words for n in parts):
                        kept.append(word)
                        return tag
                    return word  # left as it is, to be masked like the rest (a value the program computed)
                quoted.append(plain)
                return slot
            if not (len(inner) <= 40 and KEPT_QUOTE.fullmatch(inner)):
                return '<str>'
        kept.append(word)
        return tag

    def mask_path(match):
        # in the strict check, a path-looking token copied from the input (like a slash route `api/v1/payments`)
        # becomes an input copy (<in>) instead of <path>, so two different input copies do not collapse together
        raw = match.group(0)
        if not VOLATILE_MARK.search(raw):
            token, tail = copied_path(raw, source, budget)
            if token is not None:
                paths.append(token)
                return pslot + tail
        return '<path>'

    text = KEEPABLE.sub(keep, text)
    text = PATH.sub('<path>', text) if source is None else PATH.sub(mask_path, text)
    if source is not None:  # an unquoted echo of the input shrinks with it too: its words, and a run of them, read <in>
        text, echoes = copies(text, slot, iter(quoted), source, budget, stems=stems, pslot=pslot, paths=iter(paths))
    # `numbers`: kept as they are
    text = NUMBER.sub(lambda m: m[1] or (m[0] if numbers else 'N'), text)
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


PATH_TAIL = '.,;!?)]}'  # sentence or closing punctuation PATH_CHAR may have pulled onto the end of a path


def copied_path(raw, source, budget):
    """Is `raw` (a token PATH matched) copied from `source`, possibly with trailing punctuation that belongs to the
    message (`cannot open data/a/b.csv.`)? Returns `(token, tail)` when so, else `(None, '')`. Every word segment must
    stand whole in `source.words` before searching `source.text`, so unrelated paths cost no scan and partial words
    (`/etc` inside `foo/etcetera`) never match."""
    trimmed = raw.rstrip(PATH_TAIL)
    candidates = [(raw, '')] + ([(trimmed, raw[len(trimmed):])] if trimmed and trimmed != raw else [])
    for token, tail in candidates:
        if len(token) < 3:
            continue
        words = INPUT_WORD.findall(token)
        if not words or not all(w in source.words for w in words):
            continue
        if source.holds(token, budget):
            return token, tail
        if '\\' in token:
            slashed = token.replace('\\', '/')
            if source.holds(slashed, budget):
                return slashed, tail
    return None, ''


def copies(text, slot, quoted, source, budget, stems=False, pslot=None, paths=()):
    """mask()'s strict part for unquoted words: (`text` with each word copied from the input, and each run of
    copies with only blanks or punctuation between them, as one `slot`; the text of each, in order). `quoted` gives
    the text of the quoted values already made slots; `paths` gives path-looking tokens copied from the input."""
    copied_words = []

    def word(match):
        if match[0] == slot:
            copied_words.append(next(quoted))
        elif pslot and match[0] == pslot:
            copied_words.append(next(paths))
        elif len(match[0]) >= 2 and not match[0].isdigit() and source.holds_word(match[0], budget, stems=stems):
            copied_words.append(match[0])
        else:
            return match[0]
        return slot

    pattern = f'{re.escape(slot)}|{re.escape(pslot)}|{WORD.pattern}' if pslot else f'{re.escape(slot)}|{WORD.pattern}'
    text = re.sub(pattern, word, text)
    echoes, at = [], 0

    def run(match):
        nonlocal at
        between = match[0].split(slot)[1:-1]
        echoes.append(copied_words[at] + ''.join(gap + echo for gap, echo in zip(between, copied_words[at + 1:])))
        at += len(between) + 1
        return slot

    return re.sub(f'{re.escape(slot)}(?:{RUN_GAP}{re.escape(slot)})*', run, text), echoes


def unescaped(value):
    """A quoted value with repr's escapes (\\n, \\') undone."""
    return REPR_ESCAPE.sub(lambda m: {'n': '\n', 'r': '\r', 't': '\t'}.get(m[1], m[1]), value)


def copied(plain, source, budget):
    """Was this quoted text copied from the input? Word by word (whole words in the input, or a piece of a run
    letters() splits), or, with no word in it but numbers (`'$1.50'`, `'3.14'`), whole if at least 3 non-space
    characters. Empty/blank values, one-character tokens (punctuation or a single letter/digit, e.g. `Unexpected ";"`
    vs `"*"`), and 1-2 non-space character pure-punctuation operators (`"=="`, `"! ="`) are never evidence of copying;
    nor are numbers that each stand in the input apart (a computed `'$1.50'` of an input holding 1 and 50), as copies()
    never reads a number alone as copied."""
    solid = ''.join(plain.split())  # what is left without the blanks
    if len(solid) < 2:
        return False
    words = INPUT_WORD.findall(plain)
    if all(word.isdigit() for word in words):
        return len(solid) >= 3 and source.holds(plain, budget)
    return all(source.holds_word(word, budget) for word in words)
