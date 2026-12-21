import sys
routes = [l.strip() for l in open(sys.argv[1], 'r', encoding='utf-8') if l.strip()]
if 'api/v1/payments' in routes:
    raise ValueError('deprecated route api/v1/payments not allowed')
if 'x/y/z' in routes:
    raise ValueError('deprecated route x/y/z not allowed')
print('routes ok')
