"""The README's edge-case table names a test for every case it claims whittle handles. This checks that each named
test exists in this suite, so a claim cannot outlive its test (a renamed or deleted test fails here)."""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, '..', 'README.md')


def test_names(suite):
    """Every test method name in a loaded suite."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_names(item)
        else:
            yield item.id().rsplit('.', 1)[-1]


class ReadmeTest(unittest.TestCase):
    def test_every_test_the_readme_names_exists(self):
        with open(README, encoding='utf-8') as f:
            named = set(re.findall(r'`(test_\w+)`', f.read()))
        self.assertGreater(len(named), 20, 'the README edge-case table names too few tests: was it cut?')
        existing = set(test_names(unittest.defaultTestLoader.discover(HERE, top_level_dir=HERE)))
        self.assertEqual(sorted(named - existing), [], 'the README names tests that do not exist')


if __name__ == '__main__':
    unittest.main()
