import sys


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            name, _, raw_amount = line.partition(",")
            amount = float(raw_amount)
            if amount < 0:
                raise ValueError(f"negative amount for {name}: {amount:g}")
            print(f"{name}: {amount:.2f}")


main()
