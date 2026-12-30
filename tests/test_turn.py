"""OP 2 and later: the Turn picked in Orient Part reaches the stack and the jaw gap."""
import importlib
import json
import types
import unittest
from unittest import mock

import test_offline as offline


class TurnReachesTheStack(offline.StandIn):
    stacks = offline.OldStackStays.stacks

    def controller(self, turn):
        """Orient Part with one later op, its Turn list showing this many quarter turns."""
        job = importlib.import_module('qs.fusion_job')
        c = object.__new__(job.OrientController)
        c.lib, c.retired, c._last_o, c.last_rec, c.built = offline.library(), [], None, {}, False
        c._last_extents = ((0, 0, 0), (7, 4, 1.5))
        c._later = lambda: [(2, 'op2')]
        c._op_pose, c._op_x_dir = lambda k: job.qo.POSE_TOP, lambda k: None
        c._op_value, c._op_shift = (lambda k, suffix: 0.0), (lambda k: None)
        c._extra_stack = lambda k: offline.VISE_STACK if k == 'op2' else None
        c.inputs = mock.MagicMock()
        c.inputs.itemById.return_value.selectedItem.name = job.qo.turn_label(turn)
        return job, c

    def test_the_stack_is_placed_turned(self):
        for turn, x, width in ((0, [-1, 0, 0], 4), (1, [0, 1, 0], 7), (2, [1, 0, 0], 4), (3, [0, -1, 0], 7)):
            self.fusion(True)
            self.stacks(None, place_stack=None)
            job, c = self.controller(turn)
            saved, design = {}, mock.MagicMock()
            design.attributes.itemByName.side_effect = lambda g, n: types.SimpleNamespace(value='{}')
            design.attributes.add.side_effect = lambda g, n, value: saved.__setitem__(n, json.loads(value))
            with mock.patch.object(self.fs, '_group', return_value=None), mock.patch.object(job, '_save'), \
                    mock.patch('qs.fusion_setup.has_setups', return_value=True):
                c._place_extra_stacks(design, types.SimpleNamespace(size=(8, 5, 2), part_offset=(0, 0, 0)), None)
            held = saved['held_frames']['op2']
            self.assertEqual([round(held[r][0]) for r in range(3)], x, turn)
            self.assertAlmostEqual(saved['extra_widths']['op2'], width, msg=turn)

    def test_the_jaw_gap_is_for_the_side_the_jaws_grip(self):
        got = []
        for turn in range(4):
            self.fusion(True)
            job, c = self.controller(turn)
            c.lib = mock.MagicMock()
            c.um = mock.MagicMock(defaultLengthUnits='mm')
            c._manual, c._filled = set(), {}
            with mock.patch.object(job, '_soft_stack', return_value=True), \
                    mock.patch.object(job.sjaw, 'auto_gap', side_effect=lambda w, *_: got.append(w) or 2.0):
                try:
                    c._check_gaps(None, (0, 0, 0), (7, 4, 1.5))
                except TypeError:
                    pass                       # no gap from the stand-in: only the width matters here
        self.assertEqual(got, [4, 7, 4, 7])


if __name__ == '__main__':
    unittest.main()
