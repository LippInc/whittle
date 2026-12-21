import sys


def main():
    data = sys.stdin.read()
    for raw in data.splitlines():
        line = raw.strip()
        if not line:
            continue
        name, _, raw_price = line.partition(" ")
        price = float(raw_price)
        if price < 0:
            raise ValueError(f"negative price for item {name}: {price:g}")
        print(f"{name}: {price:.2f}")


main()
