import unittest

import own_log
from qs import trail


class OwnLog(unittest.TestCase):
    def test_the_tests_never_write_to_the_real_log(self):
        self.assertNotEqual(trail.PATH, own_log.REAL)


if __name__ == '__main__':
    unittest.main()
