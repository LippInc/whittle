def add(a, b):
    return a + b


def sub(a, b):
    return a - b


def test_add_numbers():
    assert add(2, 3) == 6


def test_add_zero():
    assert add(0, 0) == 1


def test_sub_numbers():
    assert sub(5, 2) == 3