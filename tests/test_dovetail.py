import math
import os
import tempfile
import unittest

from qs import defaults as qd
from qs import dovetail as dt
from qs import names as nm
from qs import orient as om
from qs import xform as X
from qs.library import Library, LibraryError

DTS8 = {'width_cm': 0.8, 'height_cm': 0.25, 'land_cm': 2.4, 'pin_x_cm': 0.5, 'facing_cm': 0.05}


def closed(ring):
    return all(ring[k][1] == ring[(k + 1) % len(ring)][0] for k in range(len(ring)))


class ShapeTests(unittest.TestCase):
    def setUp(self):
        self.dv = dt.FixtureDovetail(7.6, 3.5, DTS8)

    def test_section(self):
        ring = self.dv.section(5.0)
        self.assertTrue(closed(ring))
        pts = [p for p, _, _ in ring]
        for y, z in pts:                                        # same on both sides
            self.assertTrue(any(abs(y + b) < 1e-9 and abs(z - c) < 1e-9 for b, c in pts))
        self.assertAlmostEqual(max(y for y, z in pts if z < 0.01), 0.525)          # 10.5 mm at the bottom
        self.assertAlmostEqual(max(y for y, z in pts if abs(z - 0.25) < 1e-9), 1.2)      # the land
        self.assertIn((1.75, 0.275), [(round(y, 6), round(z, 6)) for y, z in pts])       # cut back outside it
        self.assertEqual(sum(1 for s in ring if s[2]), 2)       # one cutter radius per corner

    def test_flanks_are_60_degrees_and_8_mm_at_the_land(self):
        (y1, z1), (y2, z2), _ = self.dv.section(5.0)[1]
        self.assertAlmostEqual((y1 - y2) * math.tan(math.radians(60)), z2 - z1)
        self.assertAlmostEqual(y1 - (0.25 - z1) / math.tan(math.radians(60)), 0.4)

    def test_corner_arc_runs_smoothly_into_flank_and_wall(self):
        p, q, mid = self.dv.section(5.0)[2]
        centre = (q[0] + dt.CUTTER_R, q[1])                     # the wall is upright at q
        for pt in (p, q, mid):
            self.assertAlmostEqual(math.dist(pt, centre), dt.CUTTER_R)
        flank = (math.cos(math.radians(60)), -math.sin(math.radians(60)))
        self.assertAlmostEqual((p[0] - centre[0]) * flank[0] + (p[1] - centre[1]) * flank[1], 0.0)

    def test_pin_slot_opens_to_the_fixed_side_and_clears_the_pin(self):
        ring = self.dv.slot()
        self.assertTrue(closed(ring))
        pts = [p for p, _, _ in ring]
        self.assertGreater(max(y for _, y in pts), self.dv.top / 2)
        self.assertGreater(min(y for _, y in pts), -self.dv.top / 2)
        self.assertAlmostEqual(sum(x for x, _ in pts) / len(pts), 0.5)
        end = ring[-1][2]
        self.assertLess(end[1], -0.2)                           # past a 4 mm pin at the centre
        self.assertEqual(len(self.dv.slot_corners()), 4)

    def test_corner_lines_run_past_the_stock_where_wall_meets_land(self):
        lines = self.dv.corner_lines(7.6)
        self.assertEqual(len(lines), 2)
        corners = [p for p, _, _ in self.dv.section(5.0)]
        for a, b in lines:
            self.assertAlmostEqual(abs(a[0]), 4.1)              # 3 mm past each end
            self.assertAlmostEqual(b[0], -a[0])
            travel, up = (b[0] - a[0], 0.0, 0.0), (0.0, 0.0, -1.0)      # Prep: the block is upside down
            self.assertGreater(om.cross(up, travel)[1] * a[1], 0)        # cutter on the left = outside
            self.assertEqual(a[1:], b[1:])
            self.assertAlmostEqual(a[2], self.dv.depth)
            self.assertTrue(any(math.dist(a[1:], p) < 1e-9 for p in corners))
        self.assertAlmostEqual(lines[0][0][1], -lines[1][0][1])

    def test_slot_path_plunges_clear_of_the_dovetail_and_stays_in_the_slot(self):
        outline, (start, end) = self.dv.slot_path()
        self.assertTrue(closed(outline))
        r = dt.SLOT_CUTTER / 2
        self.assertAlmostEqual(start[1] - r - self.dv.top / 2, 0.1)      # 1 mm clear when it plunges
        self.assertEqual((start[0], end[0], end[1]), (0.5, 0.5, -dt.SLOT_END))
        self.assertGreater(dt.SLOT_W / 2 - r, 0)                         # leaves the walls some to finish
        wide = dt.FixtureDovetail(7.62, 3.81, dict(DTS8, width_cm=1.6, land_cm=3.4)).slot_path()[1]
        self.assertAlmostEqual(wide[0][1], 1.18375)                      # as first drawn for the 16 mm one
        self.assertIsNone(dt.FixtureDovetail(7.6, 3.5, dict(DTS8, pin_x_cm=0)).slot_path())

    def test_the_shops_own_prep_sizes(self):
        self.assertAlmostEqual(abs(self.dv.corner_lines(7.6, 0.5)[0][0][0]), 4.3)
        outline, (start, _) = self.dv.slot_path(0.3, 0.2)
        self.assertTrue(closed(outline))
        self.assertAlmostEqual(start[1] - 0.15 - self.dv.top / 2, 0.2)
        self.assertAlmostEqual(outline[1][1][0] - outline[1][0][0], 0.3)

    def test_cuts_beside_the_dovetail_leave_the_same_outline(self):
        right, left = self.dv.cut_rings()
        self.assertTrue(closed(right) and closed(left))
        outline = {(round(p[0], 6), round(p[1], 6)) for p, _, _ in self.dv.section(5.0)
                   if abs(p[0]) < self.dv.land / 2 + 1e-6}
        cut = {(round(p[0], 6), round(p[1], 6)) for ring in (right, left) for p, _, _ in ring}
        self.assertTrue(outline <= cut)                          # dovetail, corners, land and its step
        self.assertTrue(all(p[0] > 0 for p, _, _ in right) and all(p[0] < 0 for p, _, _ in left))

    def test_block_shifted_on_the_fixture(self):
        dt.FixtureDovetail(7.6, 3.5, DTS8, (1.0, 0.5))
        for bad in ((0.0, 1.2), (0.0, -1.2), (-3.3, 0.0), (4.4, 0.0)):
            with self.assertRaises(ValueError):
                dt.FixtureDovetail(7.6, 3.5, DTS8, bad)

    def test_narrow_stock_has_no_step(self):
        dv = dt.FixtureDovetail(5.0, 2.0, DTS8)
        self.assertTrue(closed(dv.section(4.0)))
        self.assertFalse(dv.stepped)
        self.assertTrue(dv.warnings)
        self.assertNotEqual(dv.signature(), self.dv.signature())

    def test_same_dovetail_whatever_the_width(self):
        narrow = dt.FixtureDovetail(5.0, 2.0, DTS8)
        self.assertTrue(narrow.same_dovetail(self.dv.signature()))       # only the step differs
        self.assertTrue(self.dv.same_dovetail(narrow.signature()))
        self.assertFalse(narrow.same_dovetail(None))
        other = dt.FixtureDovetail(7.6, 3.5, dict(DTS8, pin_x_cm=0.6))
        self.assertFalse(other.same_dovetail(self.dv.signature()))

    def test_stock_that_cant_take_it(self):
        with self.assertRaises(ValueError):
            dt.FixtureDovetail(7.6, 1.1, DTS8)
        with self.assertRaises(ValueError):
            dt.FixtureDovetail(1.5, 3.5, DTS8)
        self.assertIsNone(dt.FixtureDovetail(1.5, 3.5, dict(DTS8, pin_x_cm=0)).slot())

    def test_sizes_that_make_no_sense(self):
        for bad in ({'width_cm': 0}, {'land_cm': 0.9}, {'pin_x_cm': 0.2}, {'facing_cm': -1}):
            with self.assertRaises(ValueError):
                dt.clean(dict(DTS8, **bad))

    def test_facing_comes_off_and_the_rounding_stays_under_the_part(self):
        rule = om.StockRule(0.127, 0.0508, 0.3 + 0.25 + 0.05, 0.3175)
        plan = om.plan_stock((0, 0, 0), (7.0, 3.0, 4.3), rule)
        raw = plan.size[2]
        dt.leave_facing(plan, 0.05)
        self.assertAlmostEqual(raw / 0.3175, round(raw / 0.3175))
        self.assertAlmostEqual(plan.size[2], raw - 0.05)
        self.assertAlmostEqual(plan.face_top, 0.0508)
        self.assertGreaterEqual(plan.face_bottom - 0.25, 0.3 - 1e-9)
        self.assertAlmostEqual(plan.part_offset[2] + 4.3 + plan.face_top, plan.size[2])


class StackTests(unittest.TestCase):
    def test_stock_reaches_into_the_fixture(self):
        up = lambda z: X.frame((0, 0, z), (1, 0, 0), (0, 1, 0), (0, 0, 1))
        plate = {'FM_PlateMount': up(0), 'FM_ZP_Center_52': up(2.7)}
        res = X.layout({'plate': {'position': 'Center', 'pattern': '52'}}, plate,
                       {'name': 'DTS', 'kind': nm.FIXTURE}, {'FM_ZP_52': up(-6), 'FM_Mount': up(0)}, None, None,
                       3.5, 0.25)
        self.assertAlmostEqual(X.origin(res['occ']['stock'])[2], 2.7 + 6 - 0.25)

    def test_below_the_step_the_jaws_close_on_the_real_width(self):
        z = lambda o, x: X.frame(o, x, X._cross((0, 0, 1), x), (0, 0, 1))
        vise = {'FM_ZP_52': z((0, 0, 0), (1, 0, 0)), 'FM_Center': z((0, 0, 3.8), (1, 0, 0)),
                'FM_BaseTop': z((0, 0, 3.8), (1, 0, 0)), 'FM_JawSeat_A1': z((0, 3, 3.8), (0, -1, 0)),
                'FM_JawSeat_A2': z((0, -3, 3.8), (0, 1, 0))}
        jaw = {'FM_Bolt': z((0, -1.75, 3.8), (0, 1, 0)), 'FM_Grip': z((0, -0.3, 6.2), (0, 1, 0))}
        plate = {'FM_PlateMount': z((0, 0, 0), (1, 0, 0)), 'FM_ZP_Center_52': z((0, 0, 0), (1, 0, 0))}
        st = {'plate': {'position': 'Center', 'pattern': '52'},
              'jaws': {'position': 'A', 'seat': nm.SEAT_BASE_TOP}}
        res = X.layout(st, plate, {'name': 'v', 'kind': nm.VISE}, vise, {'name': 'j', 'low_inset_cm': 0.3}, jaw, 2.48)
        faces = [X.apply(res['occ'][j], (0, 0, 5))[1] for j in ('jaw1', 'jaw2')]    # lower face: y 0 in the jaw
        self.assertAlmostEqual(abs(faces[0] - faces[1]), 2.48)
        self.assertAlmostEqual(X.origin(res['occ']['stock'])[2], 3.8)
        self.assertAlmostEqual(X.origin(res['occ']['stock'])[1], 0.0)

    def test_library(self):
        lib = Library(os.path.join(tempfile.mkdtemp(), 'lib.json'))
        fx = lib.register('f', 'DTS-8', nm.FIXTURE, ['FM_Mount', 'FM_ZP_52'], dovetail=DTS8)
        self.assertEqual(nm.fixture_grip(fx)['depth_cm'], 0.25)
        self.assertIsNone(nm.fixture_grip(lib.register('g', 'Plain', nm.FIXTURE, ['FM_Mount', 'FM_ZP_52'])))
        with self.assertRaises(LibraryError):
            lib.register('h', 'Bad', nm.FIXTURE, ['FM_Mount'], dovetail=dict(DTS8, width_cm=0))
        lib.register('v', 'Vise', nm.VISE, ['FM_Center', 'FM_BaseTop', 'FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_ZP_52'],
                     jaw_interface='m', ranges_cm={'A': (0.6, 11.4)})
        lib.register('j', 'Jaw', nm.HARD_JAW, ['FM_Bolt', 'FM_Grip'], jaw_interface='m', low_inset_cm=0.3)
        st = {'fixture': 'v', 'jaws': {'urn': 'j', 'position': 'A', 'seat': nm.SEAT_STEP}}
        self.assertEqual(lib.clamp_range(st), (0.6, 11.4))
        st['jaws']['seat'] = nm.SEAT_BASE_TOP
        self.assertEqual(tuple(round(v, 6) for v in lib.clamp_range(st)), (0.0, 10.8))


class StudTests(unittest.TestCase):
    def test_stud_point_left_on_top_of_the_post(self):
        up = lambda z: X.frame((0, 0, z), (1, 0, 0), (0, 1, 0), (0, 0, 1))
        self.assertIsNone(dt.stud_problem({'FM_Mount': up(0), 'FM_ZP_52': up(-6)}))
        self.assertIn('FM_ZP_52', dt.stud_problem({'FM_Mount': up(0), 'FM_ZP_52': up(0)}))

    def test_a_wider_fixture(self):
        dv = dt.FixtureDovetail(7.9375, 3.4925, {'width_cm': 1.6, 'land_cm': 3.4, 'pin_x_cm': 0.5625})
        self.assertAlmostEqual(dv.top, 1.85)
        self.assertTrue(closed(dv.section(5.0)) and closed(dv.slot()))


class PrepZeroTests(unittest.TestCase):
    def test_prep_uses_the_plate_and_the_first_ops_offset(self):
        trt = {'id': 't', 'wcs': {'op1': 'plate_top', 'op1_offset': 2}}
        table = {'id': 'v', 'wcs': {'op1': 'plate_top', 'op1_offset': 4}}
        self.assertEqual(qd.prep_zero(trt, trt, 2, {}), ('plate_top', 2))
        self.assertEqual(qd.prep_zero(trt, None, 2, {}), ('plate_top', 2))
        self.assertEqual(qd.prep_zero(trt, table, 2, {}), ('plate_top', 4))
        self.assertIsNone(qd.prep_zero({'id': 'x'}, None, 1, {}))


if __name__ == '__main__':
    unittest.main()
