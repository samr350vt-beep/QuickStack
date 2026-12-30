"""New Job fills in Part name, and never writes over what the user typed. Rig can take X from the file."""
import types
import unittest

from standin import FusionStandIn
from qs import names as nm

NS = types.SimpleNamespace


class Names(unittest.TestCase):
    def test_design_names(self):
        for given, want in (('Bracket v12', 'Bracket'), ('Rev v2 Plate', 'Rev v2 Plate'), ('Untitled', ''),
                            ('Untitled(3)', ''), ('Untitled v1', ''), (None, '')):
            self.assertEqual(nm.part_name(given), want)


class NewJob(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.job = self.load('fusion_job')
        self.app.activeDocument.name = 'Bracket v3'
        self.box = NS(value='')
        self.source, self.panel = NS(selectedItem=None), NS(selectedItem=NS(name='Plate'))
        self.inputs = NS(itemById={'part_name': self.box, 'source': self.source, 'panel_file': self.panel}.get)
        self.state = {'files': {'Plate': object()}, 'filled': ''}

    def fill(self, source):
        self.source.selectedItem = NS(name=source)
        self.job.fill_part_name(self.inputs, self.state)
        return self.box.value

    def test_follows_the_part(self):
        J = self.job
        self.assertEqual([self.fill(s) for s in (J.SRC_HERE, J.SRC_PANEL, J.SRC_FILE, J.SRC_OPEN)],
                         ['Bracket', 'Plate', '', 'Bracket'])

    def test_keeps_what_was_typed_or_cleared(self):
        for typed in ('My part', ''):
            self.box.value = self.state['filled'] = ''
            self.fill(self.job.SRC_OPEN)
            self.box.value = typed
            self.assertEqual(self.fill(self.job.SRC_PANEL), typed)

    def test_no_designs_in_the_panel(self):
        self.panel.selectedItem, self.state['files'] = NS(name='(no designs in the open Data Panel folder)'), {}
        self.assertEqual(self.fill(self.job.SRC_PANEL), '')


class RigFileX(FusionStandIn):
    def test_the_tick_stands_in_for_an_edge(self):
        rig = self.load('fusion_rig')
        ctl = rig._Controller.__new__(rig._Controller)
        ctl._kind = lambda: nm.FIXTURE
        for ticked, edges, want in ((False, 0, False), (True, 0, True), (False, 1, True)):
            count = {'xdir': edges}
            ctl.inputs = NS(itemById=lambda k: NS(value=ticked, selectionCount=count.get(k, 1), selectedItem=NS(name='')))
            self.assertEqual(ctl.valid(), want)
        ctl._kind = lambda: nm.CARRIAGE                       # a carrier takes X from its jaw face
        self.assertFalse(ctl._file_x())


if __name__ == '__main__':
    unittest.main()
