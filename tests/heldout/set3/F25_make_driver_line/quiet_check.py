import sys


def main():
    ok = True
    with open(sys.argv[1], encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            name, sep, raw_n = line.partition(":")
            if not sep or not raw_n.strip().isdigit() or int(raw_n) <= 0:
                ok = False
    sys.exit(0 if ok else 1)


main()
