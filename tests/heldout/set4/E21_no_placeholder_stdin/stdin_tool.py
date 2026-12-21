import sys

for line in sys.stdin.read().splitlines():
    if line.strip() == "bad":
        raise ValueError("bad token")

print("ok")
