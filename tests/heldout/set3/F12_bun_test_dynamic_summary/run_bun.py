import os
import subprocess
import sys

env = dict(os.environ)
env["RATES"] = sys.argv[1]
raise SystemExit(subprocess.call(["bun", "test", "ratecheck.test.js"], env=env))
