import os
if os.path.exists('MAINTENANCE.lock'):
    raise RuntimeError('blocked by empty MAINTENANCE.lock')
print('ok')
