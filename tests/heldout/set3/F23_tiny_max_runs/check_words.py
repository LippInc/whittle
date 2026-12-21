import sys


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            word, _, raw_count = line.partition("=")
            try:
                count = int(raw_count)
            except ValueError:
                raise ValueError(f"invalid count for {word}: {raw_count!r}")
            if count < 0:
                raise ValueError(f"negative count for {word}: {count}")
            print(f"{word}: {count}")

main()
