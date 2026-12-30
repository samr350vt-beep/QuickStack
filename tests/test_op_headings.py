"""Each op's heading in Orient Part shows and hides with that op."""
import unittest
from unittest import mock

from standin import FusionStandIn


class OpHeadings(FusionStandIn):
    def test_heading_is_bold_and_follows_the_op(self):
        job = self.load('fusion_job')
        made = {}

        def add(id_, *_):
            made[id_] = mock.MagicMock()
            return made[id_]
        inputs = mock.MagicMock()
        inputs.addSeparatorCommandInput.side_effect = add
        inputs.addTextBoxCommandInput.side_effect = add
        inputs.itemById.side_effect = made.get
        job.add_op_heading(inputs, 'op2', 'OP 2')
        self.assertEqual(list(made), ['line_op2', 'head_op2'])
        self.assertEqual(inputs.addTextBoxCommandInput.call_args[0][2], '<b>OP 2</b>')
        job.show_op_heading(inputs, 'op2', False)
        self.assertEqual([made[k].isVisible for k in made], [False, False])
        job.show_op_heading(inputs, 'op2', True)
        self.assertEqual([made[k].isVisible for k in made], [True, True])
        job.show_op_heading(inputs, 'op3', True)               # not in this dialog: nothing to do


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
