import sys


def main() -> int:
    if len(sys.argv) < 2:
        sys.stderr.write("usage: check_theme.py <file>\n")
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        lines = fh.readlines()

    allowed_auto = set()
    saw_rule = False

    for raw in lines:
        line = raw.strip().rstrip(";")
        if not line or line.startswith("/*"):
            continue
        if line.startswith("@allow-auto:"):
            names = line.split(":", 1)[1].split(",")
            for name in names:
                cleaned = name.strip()
                if cleaned:
                    allowed_auto.add(cleaned)
            continue
        if ":" not in line:
            sys.stderr.write("ThemeError: malformed declaration syntax\n")
            return 1

        prop, val = [part.strip() for part in line.split(":", 1)]
        if not prop or not val:
            sys.stderr.write("ThemeError: empty property or value\n")
            return 1
        saw_rule = True
        if val == "auto" and prop not in allowed_auto:
            sys.stderr.write(f'ThemeError: disallowed auto rule "{prop}: auto"\n')
            return 1

    if not saw_rule:
        sys.stderr.write("ThemeError: stylesheet contains no declarations\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
