import sys

def check_amounts(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    total = 0
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        print("item %d/%d: %s" % (i, len(lines), s))
        try:
            v = float(s)
        except ValueError:
            raise ValueError("bad amount %r on input line %d" % (s, i)) from None
        total += v
    if total < 0:
        raise ValueError("negative total %.2f over %d lines" % (total, len(lines)))
    print("total %.2f OK over %d lines" % (total, len(lines)))

check_amounts(sys.argv[1])