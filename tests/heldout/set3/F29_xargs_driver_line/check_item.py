import sys

KNOWN = {"alpha", "beta", "gamma", "delta"}

for name in sys.argv[1:]:
    if name not in KNOWN:
        sys.exit(255)
    print(f"checked {name}")
