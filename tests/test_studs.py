"""Add Studs: where the holes go, their sizes, and the dialog's boxes."""
import copy
import math
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import studs as S


def near(a, b):
    return all(abs(p - q) < 1e-9 for p, q in zip(a, b))


class Holes(unittest.TestCase):
    def test_a_square_of_the_pattern_around_the_center(self):
        for pattern in S.PATTERNS:
            pts = S.corners((1.0, 2.0, 3.0), (0, 0, -1), S.side((1, 0, 0), (0, 0, -1)), pattern)
            self.assertTrue(near([sum(c) / 4 for c in zip(*pts)], (1.0, 2.0, 3.0)))
            for a, b in zip(pts, pts[1:] + pts[:1]):
                self.assertAlmostEqual(math.dist(a, b), int(pattern) / 10.0)

    def test_turn_is_counter_clockwise_looking_at_the_face(self):
        self.assertTrue(near(S.side((1, 0, 0), (0, 0, 1), 90), (0, 1, 0)))
        self.assertTrue(near(S.side((1, 0, 0), (0, 0, -1), 90), (0, -1, 0)))

    def test_a_leaning_edge_is_laid_flat(self):
        self.assertTrue(near(S.side((3, 0, 4), (0, 0, 1)), (1, 0, 0)))
        with self.assertRaises(S.StudError):
            S.side((0, 0, 1), (0, 0, 1))


def box(half, x=0.0, y=0.0):
    p = [(x - half, y - half), (x + half, y - half), (x + half, y + half), (x - half, y + half)]
    return list(zip(p, p[1:] + p[:1]))


class Fits(unittest.TestCase):
    HOLES = [(-2.6, -2.6), (2.6, -2.6), (2.6, 2.6), (-2.6, 2.6)]
    R = 0.67125                                        # Lang's 52: half of 12.025, and the 0.7 chamfer

    def test_the_whole_counterbore_has_to_be_on_the_face(self):
        self.assertIn('2.71 mm past the edge', S.misfit(self.HOLES, self.R, box(3.0)))     # a 60 mm block
        self.assertIn('past the edge', S.misfit(self.HOLES, self.R, box(3.271)))
        self.assertIsNone(S.misfit(self.HOLES, self.R, box(3.272)))
        self.assertIn('off the face', S.misfit(self.HOLES, self.R, box(2.5)))

    def test_lines_in_any_order_and_a_corner_level_with_a_hole(self):
        half = box(4.0)
        self.assertIsNone(S.misfit(self.HOLES, self.R, [half[2], half[0], half[3], half[1]]))
        p = [(-4, -4), (4, -4), (4, -2.6), (4, 2.6), (4, 4), (-4, 4), (-4, 2.6), (-4, -2.6)]
        lines = [((a[0], a[1] + 1e-9), b) for a, b in zip(p, p[1:] + p[:1])]
        self.assertIsNone(S.misfit(self.HOLES, self.R, lines))

    def test_an_opening_is_in_the_way_only_where_a_hole_goes(self):
        self.assertIsNone(S.misfit(self.HOLES, self.R, box(6.0), [box(1.0)]))
        self.assertIn('already an opening', S.misfit(self.HOLES, self.R, box(6.0), [box(1.0, 2.6, 2.6)]))


class Sizes(unittest.TestCase):
    def test_lang_sizes_can_be_cut(self):
        for p in S.PATTERNS:
            self.assertEqual(S.problems(S.sizes({}, p)), [])
        self.assertEqual((S.sizes({}, '52')['cbore_dia'], S.sizes({}, '96')['cbore_dia']), (12.025, 16.025))

    def test_saved_defaults_come_back_and_the_other_pattern_keeps_its_own(self):
        cfg = {'library_path': 'x'}
        mine = dict(S.STANDARD['52'], cbore_dia=12.01, thread='M8x1')
        got = S.save(cfg, '52', mine)
        self.assertEqual((S.sizes(got, '52'), S.sizes(got, '96'), got['library_path']), (mine, S.STANDARD['96'], 'x'))
        big = dict(S.STANDARD['96'], cbore_dia=16.05)
        both = S.save(got, '96', big)
        self.assertEqual((S.sizes(both, '52'), S.sizes(both, '96')), (mine, big))
        self.assertEqual(cfg, {'library_path': 'x'})

    def test_damaged_saved_sizes_fall_back(self):
        bad = {'52': {'cbore_dia': -1, 'chamfer': 'a', 'thread': ' ', 'tap_dia': float('nan'), 'hole_depth': 21, 'junk': 3}}
        self.assertEqual(S.sizes({S.KEY: bad}, '52'), dict(S.STANDARD['52'], hole_depth=21.0))
        for junk in (None, [], {'52': 4}, 'x'):
            self.assertEqual(S.sizes({S.KEY: junk}, '52'), S.STANDARD['52'])
            self.assertIn('96', S.save({S.KEY: junk}, '96', S.STANDARD['96'])[S.KEY])

    def test_sizes_that_cannot_be_cut(self):
        ok = S.STANDARD['52']
        for change in ({'cbore_dia': 6.0}, {'cbore_depth': 0.0}, {'thread_depth': 25.0}, {'thread_depth': 5.0},
                       {'hole_depth': 5.0}, {'tip_angle': 180.0}, {'chamfer': 6.1}, {'thread_chamfer_dia': 6.0},
                       {'thread_chamfer_dia': 13.0}, {'thread': ''}, {'tap_dia': 0.0}):
            self.assertTrue(S.problems(dict(ok, **change)), change)
        self.assertEqual(S.problems(dict(ok, chamfer=0.0, thread_chamfer_dia=0.0)), [])


class Box(types.SimpleNamespace):
    """A number box: Fusion keeps cm and radians, whatever is typed."""
    isValidExpression = True

    @property
    def expression(self):
        return self.typed

    @expression.setter
    def expression(self, text):
        self.typed = text
        n, unit = text.split()
        self.value = math.radians(float(n)) if unit == 'deg' else float(n) / 10.0


class Dialog(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.f = self.load('fusion_studs')
        self.box = {k: Box(name=l, value='') for k, l, _ in S.FIELDS}
        self.box.update(pattern=Box(selectedItem=types.SimpleNamespace(name='52 mm')), keep=Box(value=False),
                        result=Box(text=''), turn=Box(value=0.0))
        self.c = self.f._Controller(mock.MagicMock())
        self.c.inputs = types.SimpleNamespace(itemById=self.box.get)
        self.c.design, self.c.cfg = object(), {}
        self.reg = self.load('fusion_register')
        self.cfg = {'other': 1}
        self.put(mock.patch.object(self.reg, 'load_config', lambda: copy.deepcopy(self.cfg)))
        self.save = self.put(mock.patch.object(self.reg, 'save_config'))
        self.put(mock.patch.object(self.c, '_pick', side_effect=lambda w: 'face' if w == 'face' else None))
        self.put(mock.patch.object(self.f, '_plan', return_value='plan'))
        self.cut = self.put(mock.patch.object(self.f, 'cut', return_value=[]))

    def test_the_boxes_give_back_what_was_typed(self):
        for p in S.PATTERNS:
            self.c._fill(S.STANDARD[p])
            self.assertEqual(self.c._spec(), S.STANDARD[p])

    def test_changing_the_pattern_fills_in_its_saved_sizes(self):
        self.c.cfg = S.save({}, '96', dict(S.STANDARD['96'], cbore_dia=16.01))
        self.box['pattern'].selectedItem.name = '96 mm'
        self.c.changed(types.SimpleNamespace(id='pattern'))
        self.assertEqual(self.c._spec()['cbore_dia'], 16.01)
        self.assertTrue(self.c.valid())
        self.c.changed(types.SimpleNamespace(id='standard'))
        self.assertEqual(self.c._spec(), S.STANDARD['96'])

    def test_sizes_are_saved_only_when_ticked_and_nothing_else_changes(self):
        mine = dict(S.STANDARD['52'], cbore_dia=12.05)
        self.c._fill(mine)
        self.c.execute()
        self.save.assert_not_called()
        self.box['keep'].value = True
        self.c.execute()
        self.save.assert_called_once_with({'other': 1, S.KEY: {'52': mine}})
        self.assertEqual(self.boxes, [])

    def test_says_so_when_the_defaults_were_not_saved(self):
        self.c._fill(S.STANDARD['52'])
        self.box['keep'].value = True
        self.save.side_effect = RuntimeError('unreadable')
        self.c.execute()
        self.assertIn('were not saved', self.boxes[0])

    def test_the_check_knows_the_previews_own_holes(self):
        """Fusion runs the check with the preview's holes still in the face, but cuts into a clean one."""
        self.c._fill(S.STANDARD['52'])
        self.f._plan.return_value = (0, 0, 0, ['a', 'b', 'c', 'd'])
        self.put(mock.patch.object(self.f, '_own', return_value=('face', lambda p: p + "'")))
        self.c.preview()
        self.assertEqual(self.f._plan.call_args[0][-1], ())
        self.c.changed(types.SimpleNamespace(id='standard'))
        self.assertEqual(self.f._plan.call_args[0][-1], ["a'", "b'", "c'", "d'"])
        self.c.execute()
        self.assertEqual(self.f._plan.call_args[0][-1], ())
        self.f._plan.side_effect = S.StudError('no')   # nothing cut this time
        with self.assertRaises(S.StudError):
            self.c.preview()
        self.assertEqual(self.c.cut_at, [])

    def test_a_size_that_cannot_be_cut_blocks_the_button(self):
        self.c._fill(dict(S.STANDARD['52'], cbore_dia=5.0))
        self.c.changed(types.SimpleNamespace(id='cbore_dia'))
        self.assertFalse(self.c.valid())
        self.assertIn('wider', self.box['result'].text)
        self.box['cbore_dia'].isValidExpression = False
        self.c.changed(types.SimpleNamespace(id='cbore_dia'))
        self.assertIn('needs a number', self.box['result'].text)


if __name__ == '__main__':
    unittest.main()
