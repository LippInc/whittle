import sys


def parse(lines):
    errors = []
    good = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parts = line.split(",")
        name = parts[0]
        try:
            price = float(parts[1])
            rate = float(parts[2])
        except (IndexError, ValueError) as exc:
            errors.append(ValueError(f"malformed row for {name}: {exc}"))
            continue
        if price < 0:
            errors.append(ValueError(f"bad price in row {name}: {parts[1]}"))
        if rate <= 0 or rate > 1:
            errors.append(ValueError(f"bad rate in row {name}: {parts[2]}"))
        if price >= 0 and 0 < rate <= 1:
            good.append((name, price, rate))
    if errors:
        raise ExceptionGroup("import failed", errors)
    return good


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        good = parse(fh.readlines())
    for name, price, rate in good:
        print(f"ok {name}: {price * rate:.2f}")


main()
