import sys
import tomllib

path = sys.argv[1]
with open(path, "rb") as f:
    cfg = tomllib.load(f)
print("loaded", len(cfg), "top-level keys")
