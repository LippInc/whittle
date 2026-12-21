with open('config.ini', 'r', encoding='utf-8') as f:
    assert 'host=' in f.read()
print('ok')
