import csv
import sys

path = sys.argv[1]
rows = []
with open(path, newline="", encoding="utf-8") as f:
    reader = csv.reader(f, strict=True)
    for i, row in enumerate(reader, 1):
        if len(row) != 3:
            raise SystemExit(f"row {i}: expected 3 columns, got {len(row)}")
        rows.append(row)
print(f"read {len(rows)} rows")
