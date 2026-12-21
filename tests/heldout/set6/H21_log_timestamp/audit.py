import hashlib
import os
import sys
import time


def main():
    path = sys.argv[1]
    with open(path, "rb") as f:
        lines = f.read().splitlines()
    ts = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    pid = os.getpid()
    for n, raw in enumerate(lines, 1):
        line = raw.decode("utf-8", "replace")
        if not line or line.startswith("#"):
            continue
        parts = line.split(",")
        if len(parts) < 3:
            print(f"{ts} pid={pid} {path}: ERROR malformed record at line {n}", file=sys.stderr)
            return 1
        key, amount, checksum = parts[0], parts[1], parts[2]
        want = hashlib.sha1((key + amount).encode()).hexdigest()[:8]
        if checksum != want:
            print(f"{ts} pid={pid} {path}: ERROR checksum mismatch at row {n}", file=sys.stderr)
            return 1
    print(f"{ts} pid={pid} OK {len(lines)} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
