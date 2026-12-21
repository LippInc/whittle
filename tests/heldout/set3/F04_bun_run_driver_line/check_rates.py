import sys

LIMIT = 1.0


def main():
    path = sys.argv[1]
    with open(path, encoding="utf-8") as fh:
        lines = [l.strip() for l in fh if l.strip()]
    print(f"checking {len(lines)} entries")
    total = 0.0
    for line in lines:
        name, _, raw = line.partition("=")
        print(f"  entry {name}")
        value = float(raw)
        if value > LIMIT:
            raise ValueError(f"rate {value} for {name} exceeds limit {LIMIT}")
        total += value
    print(f"all good, total {total:.2f}")


main()
