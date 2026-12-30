import unittest
from qs.names import job_file_name, safe_file_name as f


class SafeName(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(f('Bracket 123-4'), 'Bracket 123-4')
        self.assertEqual(f('a/b:c*d?"e<f>g|h'), 'a_b_c_d__e_f_g_h')
        self.assertEqual(f('Part.  '), 'Part')
        self.assertEqual(f('line1\nline2\t'), 'line1 line2')
        self.assertEqual(f(''), 'QuickStack Job')
        self.assertEqual(f(None), 'QuickStack Job')
        self.assertEqual(f('...'), 'QuickStack Job')
        self.assertEqual(f('CON'), '_CON')
        self.assertEqual(len(f('x' * 300)), 80)


class JobFileName(unittest.TestCase):
    def test_ending_goes_on_the_part_name(self):
        self.assertEqual(job_file_name('Bracket', 'Machining'), 'Bracket Machining')

    def test_no_ending_keeps_the_part_name(self):
        for none in ('', '  ', None, 5):
            self.assertEqual(job_file_name('Bracket', none), 'Bracket')

    def test_not_added_twice(self):
        self.assertEqual(job_file_name('Bracket machining', 'Machining'), 'Bracket machining')
        self.assertEqual(job_file_name('Micromachining', 'Machining'), 'Micromachining Machining')

    def test_spaces_and_no_name(self):
        self.assertEqual(job_file_name(' Bracket ', ' Machining '), 'Bracket Machining')
        self.assertEqual(job_file_name('', 'Machining'), 'QuickStack Job Machining')


if __name__ == '__main__':
    unittest.main()
