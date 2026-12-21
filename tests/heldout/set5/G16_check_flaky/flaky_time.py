import random
import sys
import time

seed = int(time.time() * 1000) % 1000
rng = random.Random(seed)
print("seed", seed)
if rng.random() < 0.4:
    sys.exit("boom: cache evicted")
if rng.random() < 0.3:
    raise TimeoutError("upstream took too long")
print("ok")