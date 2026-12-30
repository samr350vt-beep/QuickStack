"""Centering chucks: every jaw closes on the bar, evenly around the chuck's axis."""
import math
import unittest

from qs import names as nm
from qs import orient as om
from qs import xform as X

Zup = lambda o, x: X.frame(o, x, X._cross((0, 0, 1), x), (0, 0, 1))
HOLDER = {'name': 'Chuck', 'kind': nm.CHUCK}
HARD = {'name': 'Jaw', 'kind': nm.HARD_JAW}
# FM_Center is not at the file's origin, and the seat's X is drawn pointing the wrong way on purpose.
CHUCK = {'FM_ZP_96': Zup((1, 2, -3), (1, 0, 0)), 'FM_Center': Zup((1, 2, 7.5), (1, 0, 0)),
         'FM_JawSeat_A1': Zup((1, 8, 7.7), (1, 0, 0))}
# Drawn along Y: the normal grip is on +Y of the bolt, the reversed ones step across to the other side.
JAW = {'FM_Bolt': Zup((0, 0, 0), (1, 0, 0)), 'FM_Grip': Zup((0, 4.1, -.2), (1, 0, 0)),
       'FM_GripRev': Zup((0, -3.9, -.2), (1, 0, 0)), 'FM_GripRev2': Zup((0, -.8, 2.4), (1, 0, 0)),
       'FM_GripRev3': Zup((0, 2.3, 3.45), (1, 0, 0))}


def place(count=3, dia=5.0, jaw=JAW, **jaws):
    j = dict({'urn': 'j', 'position': 'A', 'seat': nm.SEAT_STEP, 'count': count}, **jaws)
    return X.layout({'plate': None, 'fixture': 'c', 'jaws': j, 'offsets': {}}, None, HOLDER, CHUCK, HARD, jaw, dia)


class ChuckTests(unittest.TestCase):
    def check(self, res, count, dia, grip, height):
        c = X.apply(res['occ']['holder'], X.origin(CHUCK['FM_Center']))
        self.assertEqual(sorted(r for r in res['occ'] if r.startswith('jaw')), ['jaw%d' % (k + 1) for k in range(count)])
        angles = []
        for k in range(count):
            m = res['occ']['jaw%d' % (k + 1)]
            g, b = X.apply(m, X.origin(JAW[grip])), X.apply(m, X.origin(JAW['FM_Bolt']))
            self.assertAlmostEqual(math.hypot(g[0] - c[0], g[1] - c[1]), dia / 2)
            self.assertAlmostEqual(g[2] - c[2], height)
            self.assertAlmostEqual(b[2] - c[2], 0.2)                    # every jaw stays down on its seat
            angles.append(math.degrees(math.atan2(b[1] - c[1], b[0] - c[0])))
            self.assertAlmostEqual(X.axis(m, 2)[2], 1.0)
        for k, a in enumerate(angles):
            off = (a - angles[0] - 360.0 * k / count + 180) % 360 - 180
            self.assertAlmostEqual(off, 0.0)
        s = X.origin(res['occ']['stock'])
        for got, want in zip(s, (c[0], c[1], c[2] + height)):
            self.assertAlmostEqual(got, want)

    def test_every_jaw_count_closes_on_the_bar(self):
        for count in (2, 3, 4, 6):
            for dia in (3.0, 10.0):
                self.check(place(count, dia), count, dia, 'FM_Grip', 0.0)

    def test_reversed_and_steps(self):
        self.check(place(reversed=True), 3, 5.0, 'FM_GripRev', 0.0)
        self.check(place(reversed=True, seat=nm.SEAT_STEP2), 3, 5.0, 'FM_GripRev2', 2.6)
        self.check(place(reversed=True, seat=nm.SEAT_STEP3), 3, 5.0, 'FM_GripRev3', 3.65)

    def test_bigger_bar_opens_the_jaws_by_half(self):
        self.assertAlmostEqual(place(dia=5.0)['slide'] - place(dia=8.0)['slide'], 1.5)

    def test_grip_on_the_minus_side_of_the_bolt(self):
        other = {k: X.mul(X.rotz(180), v) for k, v in JAW.items()}
        a, b = place(), place(jaw=other)
        g = X.apply(b['occ']['jaw1'], X.origin(other['FM_Grip']))
        for p, q in zip(X.apply(a['occ']['jaw1'], X.origin(JAW['FM_Grip'])), g):
            self.assertAlmostEqual(p, q)

    def test_base_jaws_slide_with_the_jaws(self):
        car = {'FM_Bolt': Zup((3, 1, 2), (0, 1, 0))}
        holder = dict(HOLDER, carriage='c')
        s = {'plate': None, 'fixture': 'c', 'offsets': {}}
        for count, turned in ((3, False), (3, True), (6, False)):
            s['jaws'] = {'position': 'A', 'seat': nm.SEAT_STEP, 'count': count, 'reversed': turned}
            self.assertEqual(nm.carriage_roles(holder, s), ['carriage%d' % (k + 1) for k in range(count)])
            for dia in (2.0, 8.0):
                res = X.layout(s, None, holder, CHUCK, HARD, JAW, dia, carriage_frames=car)
                c = X.apply(res['occ']['holder'], X.origin(CHUCK['FM_Center']))
                for k in range(count):
                    at = X.apply(res['occ']['jaw%d' % (k + 1)], X.origin(JAW['FM_Bolt']))
                    m = X.mul(res['occ']['carriage%d' % (k + 1)], car['FM_Bolt'])
                    for p, q in zip(at, X.origin(m)):
                        self.assertAlmostEqual(p, q)
                    out = [at[0] - c[0], at[1] - c[1]]            # its X points at the axis, reversed or not
                    self.assertAlmostEqual(X.axis(m, 0)[0] * out[0] + X.axis(m, 0)[1] * out[1], -math.hypot(*out))

    def test_carriers_on_a_vise_are_as_before(self):
        self.assertEqual(nm.carriage_roles({'kind': nm.VISE, 'carriage': 'c'}, {}), ['carriage1', 'carriage2'])
        self.assertEqual(nm.carriage_roles({'kind': nm.VISE, 'carriage': 'c', 'centering': False}, {}), ['carriage2'])
        self.assertEqual(nm.carriage_roles({'kind': nm.VISE}, {}), [])

    def test_seat_on_the_axis_is_refused(self):
        bad = dict(CHUCK, FM_JawSeat_A1=Zup((1, 2, 7.7), (1, 0, 0)))
        s = {'plate': None, 'fixture': 'c', 'offsets': {}, 'jaws': {'position': 'A', 'seat': nm.SEAT_STEP, 'count': 3}}
        with self.assertRaises(X.LayoutError):
            X.layout(s, None, HOLDER, bad, HARD, JAW, 5.0)

    def test_new_stack_starts_with_the_most_jaws(self):
        self.assertEqual(nm.start_jaw_count([2, 3, 6]), 6)
        self.assertEqual(nm.start_jaw_count([3]), 3)
        self.assertEqual(nm.start_jaw_count([2, 3, 6], 2), 2)       # a saved stack keeps its own
        self.assertEqual(nm.start_jaw_count([2, 3], 6), 3)          # the chuck no longer runs 6

    def test_stock_shapes(self):
        lo, hi = (0, 0, 0), (2, 2, 3)
        self.assertIsNone(om.chuck_problem(om.plan_cylinder(lo, hi, om.AXIS_Z)))
        self.assertIn('Standing', om.chuck_problem(om.plan_cylinder(lo, hi, om.AXIS_X)))
        self.assertIsNone(om.chuck_problem(om.plan_solid(lo, hi, lo, hi)))
        self.assertIn('round', om.chuck_problem(om.plan_solid(lo, hi, lo, (2.5, 2, 3))))


if __name__ == '__main__':
    unittest.main()
