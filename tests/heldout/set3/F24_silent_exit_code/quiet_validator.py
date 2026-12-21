import sys


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep:
                sys.exit(4)
            if not value.lstrip("-").isdigit():
                sys.exit(3)


main()
