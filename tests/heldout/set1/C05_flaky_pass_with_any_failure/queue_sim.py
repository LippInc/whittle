import json
import os
import sys


def main() -> int:
    if len(sys.argv) < 2:
        sys.stderr.write("usage: queue_sim.py <jobs.json>\n")
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        data = json.load(fh)

    seq_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".sim_tick")
    tick = 0
    if os.path.exists(seq_file):
        with open(seq_file, "r", encoding="utf-8") as sf:
            raw = sf.read().strip()
            if raw.isdigit():
                tick = int(raw)
    tick += 1
    with open(seq_file, "w", encoding="utf-8") as sf:
        sf.write(str(tick))

    jobs = data.get("jobs", [])
    if not jobs:
        return 0

    # Flaky: passes on every even run, fails on odd runs
    if tick % 2 == 0:
        return 0

    sys.stderr.write("QueueError: worker pool saturated\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
