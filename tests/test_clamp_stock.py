"""The clamp stock lines in Orient Part's Result (with a stand-in for Fusion)."""

import types
import unittest

from standin import FusionStandIn
from qs import names as nm
from qs import orient as om


class ClampLines(FusionStandIn):
    def lines(self, under, got, kind=nm.HARD_JAW, mode=om.MODE_FIX_BOX, clear=0.0):
        job = self.load('fusion_job')
        ctl = job.OrientController.__new__(job.OrientController)
        ctl.lib = types.SimpleNamespace(clamp_stock=lambda st: got,
                                        item=lambda urn: {'name': 'Serrated', 'kind': kind})
        ctl.qs_cfg = {'defaults': {'op1_clear_cm': clear}}
        ctl._op_shift = lambda key: None
        ctl._stack = lambda: {'jaws': {'urn': 'urn:jaw'}}
        ctl._mode, ctl._axis = (lambda: mode), (lambda: om.AXIS_X)
        ctl._fmt = lambda cm: '{:g} mm'.format(round(cm * 10, 3))
        return ctl._clamp_lines(types.SimpleNamespace(face_top=0.05, face_bottom=under))

    def test_measured_and_enough(self):
        self.assertEqual(self.lines(0.9, (0.8, True)), ['Top stock 0.5 mm   Under the part 9 mm (jaws grip 8 mm)'])

    def test_measured_and_too_little(self):
        got = self.lines(0.4, (0.8, True))
        self.assertEqual(len(got), 2)
        self.assertTrue(got[1].startswith('⚠ Only 4 mm of stock under the part'))

    def test_the_machines_number_says_so(self):
        got = self.lines(0.9, (0.508, False))
        self.assertIn('open Serrated and click Register again', got[1])
        self.assertNotIn('Register', self.lines(0.9, (0.508, False), kind=nm.SOFT_JAW)[1])

    def test_clearance_from_settings(self):
        # Jaws grip 8 mm and .020" (0.508 mm) of room is wanted: 8.508 mm under the part is enough.
        first = 'Top stock 0.5 mm   Under the part {} mm (jaws grip 8 mm + 0.508 mm clearance)'
        self.assertEqual(self.lines(0.8508, (0.8, True), clear=0.0508), [first.format('8.508')])
        self.assertEqual(self.lines(0.82, (0.8, True), clear=0.0508), [
            first.format('8.2'), '⚠ Only 0.2 mm between the part and the OP 1 jaws. Settings asks for at least '
            '0.508 mm. Make Stock Z bigger or Top smaller. You can still Build.'])
        self.assertIn('0 mm between', self.lines(0.8, (0.8, True), clear=0.0508)[1])
        self.assertIn('the tool could hit the jaws', self.lines(0.4, (0.8, True), clear=0.0508)[1])
        self.assertEqual(len(self.lines(0.52, (0.508, False), clear=0.0508)), 3)       # the machine's number too

    def test_does_not_apply(self):
        for got in (None, (0.0, False)):
            for clear in (0.0, 0.0508):
                self.assertEqual(self.lines(0.0, got, clear=clear), ['Top stock 0.5 mm   Under the part 0 mm'])


if __name__ == '__main__':
    unittest.main()
