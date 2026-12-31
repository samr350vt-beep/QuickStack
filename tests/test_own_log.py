import os
import tempfile
import unittest
from unittest import mock

import own_log
from qs import trail


class OwnLog(unittest.TestCase):
    def test_the_tests_never_write_to_the_real_log(self):
        self.assertNotEqual(trail.PATH, own_log.REAL)

    def test_the_last_finished_build_is_kept(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(trail, 'PATH', os.path.join(d, 'a.log')), \
                mock.patch.object(trail, 'KEEP_UNTIL', [None]):
            last = os.path.join(d, 'QuickStack_last_build.log')
            trail.start('Build Job')
            trail.start('Build Job')                    # canceled: nothing was built
            self.assertFalse(os.path.exists(last))
            trail.step(trail.BUILT)
            for _ in range(2):
                trail.start('Soft Jaws')
                with open(last, encoding='utf-8') as f:
                    self.assertIn('Build Job', f.read())


if __name__ == '__main__':
    unittest.main()
