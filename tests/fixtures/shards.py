"""Reads KEY=VALUE lines and splits TOTAL into SHARDS like a batch script: when that fails it prints the shell's own
line, then the script's summary, as cmd.exe's `set /a` does (`Divide by zero error.` or `Missing operand.` above
`ERROR: could not ...`). With `--name` it also notes a file name with two dots (the answer's x.whittled.cfg)."""
import os
import sys

text = open(sys.argv[-1], encoding='utf-8').read()
values = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
print('Loading batch configuration')
if '--name' in sys.argv and os.path.basename(sys.argv[-1]).count('.') > 1:
    print('note: the configuration file name has two dots')
shards = values.get('SHARDS', '').strip()
if not shards:
    print('Missing operand.')
elif shards == '0':
    print('Divide by zero error.')
else:
    sys.exit(0)
print('ERROR: could not calculate the shard allocation for batch job')
sys.exit(1)
