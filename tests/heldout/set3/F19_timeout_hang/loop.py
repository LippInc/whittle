import sys
import time


def main():
    cfg = {}
    with open(sys.argv[1], encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            cfg[key] = value
    total = 0
    for i in range(int(cfg.get("steps", "10"))):
        total += i * i
    print("sum of squares:", total, flush=True)
    if cfg.get("hold") == "1":
        while True:
            time.sleep(0.05)


main()
