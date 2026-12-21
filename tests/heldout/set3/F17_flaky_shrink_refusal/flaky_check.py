import random
import sys

with open(sys.argv[1], encoding="utf-8") as fh:
    jobs = fh.read().split()

roll = random.random()
if roll < 0.40:
    raise ConnectionResetError("broker closed the socket during handshake")
if roll < 0.70:
    raise ValueError("lease checksum mismatch for shard 3")
print(f"processed {len(jobs)} jobs")
