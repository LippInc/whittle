import sys


def main() -> int:
    if len(sys.argv) < 2:
        sys.stderr.write("usage: check_rows.py <rows.dat>\n")
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        raw_lines = fh.readlines()

    total = 0
    bad = 0
    for raw in raw_lines:
        line = raw.strip()
        if not line:
            continue
        total += 1
        parts = line.split(":")
        if len(parts) != 3 or not parts[2].isdigit():
            bad += 1
            continue
        expected_crc = sum(ord(ch) for ch in (parts[0] + "|" + parts[1])) % 97
        if int(parts[2]) != expected_crc:
            bad += 1

    if bad > 0:
        sys.stderr.write(f"BatchError: {bad} of {total} rows bad\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
