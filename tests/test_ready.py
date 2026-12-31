"""Ready-made stack files: which file a stack needs, and never a wrong or old one in a job."""

import shutil
import tempfile
import types
import unittest
from unittest import mock

from qs import ready as R
from standin import FusionStandIn

PLAN = [('plate', 'P', 'Plate "A"'), ('holder', 'V', 'Vise 77/160'), ('jaw1', 'J', 'Jaw'), ('jaw2', 'J', 'Jaw')]
ON = {'ready_stacks': True, 'ready_stacks_folder_id': 'f'}


class Plans(unittest.TestCase):
    def test_same_pieces_share_a_file(self):
        self.assertEqual(R.signature(PLAN), R.signature([(r, u, 'renamed') for r, u, _ in reversed(PLAN)]))
        self.assertNotEqual(R.signature(PLAN), R.signature(PLAN[:-1]))
        self.assertTrue(R.worth_it(PLAN))
        self.assertFalse(R.worth_it(PLAN[2:]))                                 # one file, used twice
        self.assertNotEqual(R.signature(PLAN), R.signature(PLAN, {'J'}))       # copied, not linked

    def test_only_exactly_the_right_pieces(self):
        self.assertEqual(R.assign(PLAN, ['J', 'P', 'J', 'V']), {'plate': 1, 'holder': 3, 'jaw1': 0, 'jaw2': 2})
        for have in (['P', 'V', 'J'], ['P', 'V', 'J', 'J', 'J'], ['P', 'V', 'J', None], ['P', 'V', 'J', 'X']):
            self.assertIsNone(R.assign(PLAN, have))

    def test_name(self):
        self.assertEqual(R.file_name(PLAN), 'QS Vise 77 160 + Jaw on Plate A')

    def test_off_unless_asked_and_never_when_jobs_stay_here(self):
        self.assertTrue(R.on(ON))
        for cfg in (None, {}, {'ready_stacks': True}, {'ready_stacks_folder_id': 'f'}, dict(ON, local_jobs=True),
                    dict(ON, local_jobs=True, local_folder='/x')):
            self.assertFalse(R.on(cfg))


class BringIn(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.fr, reg, self.S = self.load('fusion_ready'), self.load('fusion_register'), self.load('fusion_stack')
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.cfg, self.local = dict(ON), False
        self.adsk.core.Matrix3D.create = staticmethod(lambda: 'identity')
        for o, n, v in ((reg, 'CONFIG_DIR', self.dir), (reg, 'load_config', lambda: self.cfg),
                        (self.load('fusion_fixcache'), 'offline', lambda: False),
                        (self.load('fusion_job'), 'stays_local', lambda d: self.local),
                        (self.load('fusion_setup'), 'clear_api_error', lambda *a: None),
                        (self.S, '_group', lambda *a, **k: None)):
            self.put(mock.patch.object(o, n, v))
        self.again = self.put(mock.patch.object(self.fr, '_again'))
        self.addCleanup(self.fr._queued.clear)
        self.addCleanup(self.fr._files.clear)
        self.addCleanup(self.fr._warm.clear)
        self.design = mock.MagicMock()
        self.design.rootComponent.occurrences.addByInsert.side_effect = lambda *a: self.occ
        self.file(['P', 'V', 'J', 'J'])

    def file(self, urns, old=(), copied=None):
        def piece(u):
            n = mock.MagicMock(isReferencedComponent=u is not None and not (copied and u == 'J'))
            n.component.attributes.itemByName.return_value = copied and types.SimpleNamespace(value=copied)
            n.documentReference = types.SimpleNamespace(dataFile=types.SimpleNamespace(id=u), isOutOfDate=u in old)
            n.component.name = str(u)
            return n
        self.pieces = [piece(u) for u in urns]
        self.occ = mock.MagicMock(isReferencedComponent=False, isValid=True)
        self.occ.component.occurrences = self.pieces

    def known(self):
        self.fr._keep(R.signature(PLAN), {'id': 'x', 'name': 'QS', 'folder': 'f'})

    def go(self):
        return self.fr.bring_in(self.design, 'op1', PLAN)

    def test_first_time_the_pieces_come_in_as_always_and_a_file_is_made_later(self):
        self.assertIsNone(self.go())
        self.design.rootComponent.occurrences.addByInsert.assert_not_called()
        self.assertEqual(list(self.fr._queued.values()), [(PLAN, frozenset())])

    def test_every_piece_gets_its_role_and_file(self):
        self.known()
        got = self.go()
        self.assertEqual(set(got), {'plate', 'holder', 'jaw1', 'jaw2'})
        self.occ.breakLink.assert_called_once()
        self.assertIsNot(got['jaw1'], got['jaw2'])
        self.pieces[1].attributes.add.assert_any_call(self.S.ATTR, self.S.ROLE_ATTR, 'holder')
        self.pieces[1].attributes.add.assert_any_call(self.S.ATTR, self.S.URN_ATTR, 'V')
        self.occ.attributes.add.assert_called_with(self.S.ATTR, self.S.GROUP_ATTR, 'op1')
        self.assertFalse(self.fr._queued)
        self.occ.deleteMe.assert_not_called()

    def test_a_changed_vise_is_never_brought_in_old(self):
        self.known()
        self.file(['P', 'V', 'J', 'J'], old=('V',))
        self.assertIsNone(self.go())
        self.occ.deleteMe.assert_called_once()
        self.assertTrue(self.fr._queued)                                       # updated once the command has closed
        self.assertTrue(self.fr._state())

    def test_soft_jaws_come_in_as_copies_of_the_blank_as_it_is_now(self):
        now = self.put(mock.patch.object(self.S, '_find_file', return_value=types.SimpleNamespace(versionNumber=4)))
        self.fr._keep(R.signature(PLAN, {'J'}), {'id': 'x', 'name': 'QS', 'folder': 'f'})
        go = lambda: self.fr.bring_in(self.design, 'op2', PLAN, {'J'})
        self.file(['P', 'V', 'J', 'J'], copied='{"urn": "J", "version": 4}')
        self.assertEqual(set(go()), {'plate', 'holder', 'jaw1', 'jaw2'})
        self.assertFalse(self.fr._queued)
        now.assert_called_once()
        for stale in ('{"urn": "J", "version": 3}', '{"urn": "J", "version": null}', '{"urn": "J"}', 'x', None):
            self.file(['P', 'V', 'J', 'J'], copied=stale or '')
            self.fr._keep(R.signature(PLAN, {'J'}), {'id': 'x', 'name': 'QS', 'folder': 'f'})
            if stale is None:
                self.file(['P', 'V', None, None])
            self.assertIsNone(go(), stale)
            self.occ.deleteMe.assert_called_once()

    def test_files_are_looked_up_ahead_one_at_a_time(self):
        self.known()
        self.fr._keep('other', {'id': 'y', 'name': 'QS', 'folder': 'elsewhere'})
        self.fr.start()
        self.assertEqual(self.fr._warm, ['x'])
        self.app.userInterface.activeCommand = 'QuickStack_Orient'             # only reads: fine with a dialog open
        self.fr._Ready().notify(None)
        self.assertEqual((set(self.fr._files), self.fr._warm), ({'x'}, []))
        self.app.data.findFileById.assert_called_once_with('x')
        self.go()
        self.app.data.findFileById.assert_called_once()

    def test_wrong_pieces_or_a_link_that_stays(self):
        for spoil in (lambda: self.file(['P', 'V', 'J']), lambda: setattr(self.occ, 'isReferencedComponent', True)):
            self.known()
            self.file(['P', 'V', 'J', 'J'])
            spoil()
            self.assertIsNone(self.go())
            self.occ.deleteMe.assert_called_once()

    def test_not_used_when_off_or_the_job_stays_here(self):
        self.known()
        self.local = True
        self.assertIsNone(self.go())
        self.local, self.cfg = False, {}
        self.assertIsNone(self.go())
        self.design.rootComponent.occurrences.addByInsert.assert_not_called()
        self.assertFalse(self.fr._queued)

    def test_nothing_is_made_while_a_dialog_is_open_or_once_turned_off(self):
        make = self.put(mock.patch.object(self.fr, '_create'))
        self.fr._queued['s'] = (PLAN, frozenset())
        self.app.userInterface.activeCommand = 'QuickStack_Orient'
        self.fr._Ready().notify(None)
        self.assertTrue(self.fr._queued)
        self.app.userInterface.activeCommand = 'SelectCommand'
        self.cfg = {}
        self.fr._Ready().notify(None)
        make.assert_not_called()
        self.assertFalse(self.fr._queued)

    def test_a_file_that_cannot_be_made_is_not_tried_over_and_over(self):
        self.put(mock.patch.object(self.fr, '_create', side_effect=RuntimeError('no')))
        self.addCleanup(self.fr._failed.clear)
        self.go()
        self.fr._Ready().notify(None)
        self.go()
        self.assertFalse(self.fr._queued)
        self.assertEqual(self.boxes, [])


class PieceSize(FusionStandIn):
    def test_the_view_never_uses_fusions_quick_size(self):
        """After a move or a cut it's empty, or where the piece was before."""
        fp = self.load('fusion_pictures')
        P = lambda *v: types.SimpleNamespace(asArray=lambda: v)
        box = lambda lo, hi: types.SimpleNamespace(minPoint=P(*lo), maxPoint=P(*hi))
        occ = types.SimpleNamespace(isLightBulbOn=True, boundingBox=box((-9, -9, -9), (9, 9, 9)),
                                    preciseBoundingBox=box((-1, -2, 8), (1, 2, 23)))
        root = types.SimpleNamespace(occurrences=[occ], bRepBodies=[])
        self.assertEqual(fp._box(types.SimpleNamespace(rootComponent=root)), ([-1, -2, 8], [1, 2, 23]))


if __name__ == '__main__':
    unittest.main()
