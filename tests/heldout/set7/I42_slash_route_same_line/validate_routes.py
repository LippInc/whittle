import sys
routes = [l.strip() for l in open(sys.argv[1], 'r', encoding='utf-8') if l.strip()]
for bad in ('api/v1/payments', 'x/y/z'):
    if bad in routes:
        raise ValueError(f'deprecated route {bad} not allowed')
print('routes ok')
