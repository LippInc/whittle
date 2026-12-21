import json
import sys
from pathlib import Path

rules = json.loads(Path("rules/limits.json").read_text(encoding="utf-8"))
limits = rules["limits"]


def main():
    for raw in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        sensor, value = raw.split(",")
        value = float(value)
        limit = limits[sensor]
        if value > limit:
            raise ValueError(f"sensor {sensor} reading {value:g} exceeds limit {limit:g}")
        print(f"{sensor} ok: {value:g} <= {limit:g}")


main()
