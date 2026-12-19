"""Two small helpers for lines of text, shared by the fingerprint and the search."""


def cut(text, size):
    """`text` up to `size` characters; a cut one ends in ... so it does not read as the whole message."""
    return text if len(text) <= size else text[:size] + '...'


def indent(line):
    """How far a line is indented; None for a blank line, which belongs to whatever block surrounds it."""
    return len(line) - len(line.lstrip()) if line.strip() else None
