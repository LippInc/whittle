import sys
with open(sys.argv[1], 'r', encoding='utf-16') as f:
    for idx, line in enumerate(f, 1):
        if 'OMEGA' in line:
            raise ValueError(f"forbidden keyword 'OMEGA' on line {idx}")
print('ok')
