"""Small helpers for lines of text, shared across modules."""


def cut(text, size):
    """`text` up to `size` characters; a cut one ends in ... so it does not read as the whole message."""
    return text if len(text) <= size else text[:size] + '...'


def indent(line):
    """How far a line is indented; None for a blank line, which belongs to whatever block surrounds it."""
    return len(line) - len(line.lstrip()) if line.strip() else None


def noun(count, singular, many=None):
    """`singular` when `count == 1`, else `many` (or `singular + 's'`)."""
    return singular if count == 1 else (many or singular + 's')


def plural(count, singular, many=None):
    """'1 byte', '2 bytes', '1,234 bytes'."""
    return f'{count:,} {noun(count, singular, many)}'
