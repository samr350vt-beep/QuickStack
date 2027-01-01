"""Soft Jaws checks the typed gap before it moves anything (with a stand-in for Fusion)."""

import types
import unittest
from unittest import mock

from standin import FusionStandIn

FLIPPED = [[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]]


def point(x, y, z):
    return types.SimpleNamespace(x=x, y=y, z=z)


class SoftJawsGap(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.sj = self.load('fusion_softjaw')
        self.adsk.core.Vector3D = types.SimpleNamespace(create=lambda *v: v)
        # A 10 x 4 x 2 cm part in two bodies, side by side across the jaws.
        self.bodies = [types.SimpleNamespace(y=-1.5, w=1.0), types.SimpleNamespace(y=0.5, w=3.0)]
        self.app.measureManager.getOrientedBoundingBox.side_effect = \
            lambda b, along, other: types.SimpleNamespace(centerPoint=point(0, b.y, 0), length=b.w)
        self.put(mock.patch.object(self.sj, '_part_bodies', return_value=self.bodies))
        self.moved = self.put(mock.patch.object(self.load('fusion_stack'), 'jaws_are_copies',
                                                side_effect=RuntimeError('went on to move the jaws')))

    def run_with(self, gap, clamp=(0.83, 7.8), note=None):
        c = object.__new__(self.sj._Controller)
        c.design, c.lib, c.stack, c.held, c.inputs = mock.MagicMock(), mock.MagicMock(), {}, FLIPPED, mock.MagicMock()
        c.design.unitsManager.formatInternalValue.side_effect = lambda cm, *a: '{:.1f} mm'.format(cm * 10)
        c.lib.clamp_range.return_value, c.lib.range_note.return_value = clamp, note
        c.inputs.itemById.return_value.value = gap
        with mock.patch.object(self.sj, '_measured_held', return_value=FLIPPED), \
                mock.patch.object(self.sj.trail, 'start'):
            c.execute()

    def test_width_across_all_bodies(self):
        self.assertAlmostEqual(self.sj._width_across(None, FLIPPED), 4.0)

    def test_as_wide_as_the_part_stops_before_anything_moves(self):
        self.run_with(4.5)
        self.assertIn('Nothing was cut. Jaw gap 45.0 mm is as wide as the part (40.0 mm across the jaws)', self.boxes[0])
        self.assertFalse(self.moved.called)

    def test_outside_the_range_or_0_says_what_to_type(self):
        self.run_with(0.5)
        self.assertIn('Type a gap in that range.', self.boxes[0])
        self.run_with(0.0)
        self.assertEqual(self.boxes[1], 'Nothing was cut. Enter a jaw gap bigger than 0.')

    def test_a_good_gap_goes_on(self):
        with self.assertRaisesRegex(RuntimeError, 'went on'):
            self.run_with(2.0)
        self.assertEqual(self.boxes, [])

    def test_a_range_that_may_be_wrong_does_not_stop_it(self):
        with self.assertRaisesRegex(RuntimeError, 'went on'):
            self.run_with(0.5, note='The clamping range may be wrong for Soft.')
        self.run_with(4.5, note='The clamping range may be wrong for Soft.')
        self.assertIn('as wide as the part', self.boxes[0])


class Box(list):
    """A dropdown's listItems, with the one that's picked."""
    def add(self, name, picked):
        self.append(types.SimpleNamespace(name=name, index=len(self), on=picked))


class LevelDropdown(FusionStandIn):
    """Soft Jaws' Part sits and locates on."""
    def setUp(self):
        super().setUp()
        self.sj = self.load('fusion_softjaw')
        SJ = self.sj.SJ
        plate, block = [(-5, -2), (5, -2), (5, 2), (-5, 2)], [(-2, -1), (2, -1), (2, 1), (-2, 1)]

        def levels_now():
            depth = self.boxes_in['depth'].value
            if depth <= 0:
                raise ValueError('The part does not reach into the jaws.')
            return 0.0, [SJ.Level(depth, 0.0, 1.0, [plate], True), SJ.Level(depth + 0.6, 0.6, -0.5, [block], False)]

        c = self.c = object.__new__(self.sj._Controller)
        c.design, c.held, c._filling = mock.MagicMock(), FLIPPED, False
        c.design.unitsManager.formatInternalValue.side_effect = lambda cm, *a: '{} in'.format(cm)
        c.design.unitsManager.convert.side_effect = lambda cm, *a: cm
        c._levels_now = levels_now
        N = types.SimpleNamespace
        drop = N(id='sits_on', listItems=Box(), isEnabled=True)
        self.boxes_in = {'sits_on': drop, 'depth': N(id='depth', value=0.5), 'rest': N(
            id='rest', selectedItem=N(name=self.sj.REST_FLOOR)), 'radial': N(isEnabled=True), 'axial': N(isEnabled=True)}
        c.inputs = N(itemById=self.boxes_in.get)
        c._fill_levels()

    def names(self):
        return [v.name for v in self.boxes_in['sits_on'].listItems]

    def on(self):
        return [v.index for v in self.boxes_in['sits_on'].listItems if v.on]

    def pick(self, k):
        drop = self.boxes_in['sits_on']
        drop.selectedItem = drop.listItems[k]
        self.c.changed(drop)

    def depth(self, cm):
        self.boxes_in['depth'].value = cm
        self.c.changed(self.boxes_in['depth'])

    def test_lists_automatic_then_each_level(self):
        self.assertEqual(self.names(), ['Automatic: 0.5 in deep', '0.5 in deep (10 x 4)',
                                        '1.1 in deep (4 x 2), not over both jaws'])
        self.assertEqual((self.on(), self.c.pick), ([0], None))

    def test_pick_stays_when_the_depth_changes(self):
        self.pick(2)
        self.assertEqual(self.c.pick, 0.6)
        self.depth(0.9)
        self.assertEqual((self.names()[2][:11], self.on()), ('1.5 in deep', [2]))
        self.depth(0.0)                                     # halfway through typing
        self.assertEqual((self.names(), self.c.pick), (['Automatic'], 0.6))
        self.depth(0.5)
        self.assertEqual(self.on(), [2])
        self.pick(0)
        self.assertIsNone(self.c.pick)

    def test_not_used_on_parallels(self):
        self.boxes_in['rest'].selectedItem.name = self.sj.REST_PARALLELS
        self.c.changed(self.boxes_in['rest'])
        self.assertEqual([self.boxes_in[k].isEnabled for k in ('sits_on', 'radial', 'axial')], [False] * 3)


if __name__ == '__main__':
    unittest.main()
