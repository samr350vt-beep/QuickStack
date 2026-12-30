"""Orient Part's rows: each op's line and stack, and Turn."""
import unittest
from unittest import mock

from standin import FusionStandIn


class OpStackRow(FusionStandIn):
    def test_the_op_and_its_stack_share_one_row(self):
        job = self.load('fusion_job')
        made = {}

        def add(id_, *_):
            made[id_] = mock.MagicMock()
            return made[id_]
        inputs = mock.MagicMock()
        inputs.addSeparatorCommandInput.side_effect = add
        inputs.addDropDownCommandInput.side_effect = add
        inputs.itemById.side_effect = made.get
        job.add_op_stack(inputs, 'op1', 'OP 1', None)
        self.assertEqual(inputs.addDropDownCommandInput.call_args[0][:2], ('stack', 'OP 1 stack'))
        job.add_op_stack(inputs, 'op2', 'OP 2', None)
        self.assertEqual(inputs.addDropDownCommandInput.call_args[0][:2], ('stack_op2', 'OP 2 stack'))
        self.assertEqual(list(made), ['line_op1', 'stack', 'line_op2', 'stack_op2'])
        for on in (False, True):
            job.show_op_line(inputs, 'op2', on)
            self.assertIs(made['line_op2'].isVisible, on)
        job.show_op_line(inputs, 'op3', True)                  # not in this dialog: nothing to do


class Op1Turn(FusionStandIn):
    def picks(self, turn, saved=None, saved_turn=0):
        """The part's orientation with nothing picked and OP 1's Turn list on this many quarter turns."""
        job = self.load('fusion_job')
        c = job.OrientController.__new__(job.OrientController)
        c.saved_o, c.saved_turn = saved, saved_turn
        c._to_part_space = lambda: None
        turn_list = mock.MagicMock()
        turn_list.selectedItem.name = job.qo.turn_label(turn)
        empty = mock.MagicMock(selectionCount=0)
        c.inputs = mock.MagicMock()
        c.inputs.itemById.side_effect = {'op1_turn': turn_list, 'face': empty, 'xedge': empty}.get
        return c._picks()[0].rows

    def test_a_new_part_turns_counter_clockwise(self):
        from qs import orient as om
        for q in range(4):
            self.assertEqual(self.picks(q), om.IDENTITY.turned(q).rows)

    def test_a_job_opens_as_it_sits_and_its_turn_can_go_back(self):
        from qs import orient as om
        base = om.from_picks(down=(0, 1, 0), x_dir=(0, 0, 1))
        for q in range(4):
            self.assertEqual(self.picks(q, base.turned(q), q), base.turned(q).rows)
            self.assertEqual(self.picks(0, base.turned(q), q), base.rows)
        # A job from before Turn was saved: 0 is how it sits now.
        self.assertEqual(self.picks(0, base.turned(1)), base.turned(1).rows)


class SizeDuringBuild(FusionStandIn):
    def test_the_part_is_not_measured_again_while_building(self):
        job = self.load('fusion_job')
        ctl = job.OrientController.__new__(job.OrientController)
        ctl.compute, ctl._readout = mock.Mock(), mock.Mock()
        ctl.refresh()
        self.assertEqual(ctl.compute.call_count, 1)
        ctl._building = True
        ctl.refresh()
        self.assertEqual(ctl.compute.call_count, 1)


class TurnTurnsTheStack(FusionStandIn):
    def test_each_turn_reaches_the_placed_stack(self):
        """The Turn list's own text, through the dialog's reader, to where the stack goes."""
        job = self.load('fusion_job')
        from qs import ops as qo
        ctl = job.OrientController.__new__(job.OrientController)
        ctl.lib = mock.MagicMock()
        ctl.um = mock.MagicMock(defaultLengthUnits='mm')
        ctl._manual, ctl._filled = set(), {}
        ctl._later, ctl._extra_stack = lambda: [(2, 'op2')], lambda k: {'jaws': {'urn': 'j'}}
        ctl._op_pose, ctl._op_x_dir = lambda k: qo.POSE_TOP, lambda k: None
        got = []
        for q in range(4):
            ctl.inputs = mock.MagicMock()
            ctl.inputs.itemById.return_value.selectedItem.name = qo.turn_label(q)
            self.assertEqual(ctl._op_turn('op2'), q)
            with mock.patch.object(job, '_soft_stack', return_value=True), \
                    mock.patch.object(job.sjaw, 'auto_gap', side_effect=lambda w, *_: got.append(w) or 2.0):
                try:
                    ctl._check_gaps(None, (0, 0, 0), (7, 4, 1.5))
                except TypeError:
                    pass                       # no gap from the stand-in: only the width matters here
        self.assertEqual(got, [4, 7, 4, 7])


if __name__ == '__main__':
    unittest.main()
