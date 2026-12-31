"""The uncut copy of each soft jaw: the stock of the OP2 Softjaws setup, and nothing else."""

import inspect
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import own_log  # noqa: F401
from standin import FusionStandIn
from qs import softjaw as SJ

SOLID, BOX, PREVIOUS = 6, 1, 7


def body(name):
    return NS(name=name, isSolid=True, isVisible=not SJ.is_uncut(name))


def jaw(*names):
    return NS(bRepBodies=[body(n) for n in names], childOccurrences=[])


class Names(unittest.TestCase):
    def test_known_by_name(self):
        self.assertTrue(SJ.is_uncut(SJ.UNCUT_BODY))
        self.assertTrue(SJ.is_uncut(SJ.UNCUT_BODY + ' (1)'))         # a jaw file with two bodies
        for name in ('Normal', 'Body1', '', None):
            self.assertFalse(SJ.is_uncut(name))


class JawStock(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.adsk.cam.SetupStockModes = NS(SolidStock=SOLID, RelativeBoxStock=BOX)
        self.fs = self.load('fusion_setup')

    def setup_with(self, mode, stock=(), offsets=(0.0, 0.0, 0.0)):
        vals = dict(zip(('job_stockOffsetSides', 'job_stockOffsetTop', 'job_stockOffsetBottom'), offsets))
        return NS(name='OP2 Softjaws', stockMode=mode, stockSolids=[body(n) for n in stock], parameters=NS(
            itemByName=lambda n: NS(value=NS(value=vals[n])) if n in vals else None))

    def test_not_a_model_or_a_fixture(self):
        self.assertEqual([b.name for b in self.fs._bodies(jaw('Normal', SJ.UNCUT_BODY))], ['Normal'])

    def stock(self, *jaws):
        setup, notes = self.setup_with(BOX), []
        with mock.patch.object(self.fs, '_assign', return_value=None) as put, \
                mock.patch.object(self.fs, '_box_stock') as box:
            self.fs._jaw_stock(setup, jaws, notes)
        return setup.stockMode, [b.name for b in put.call_args[0][3]] if put.called else None, box.called, notes

    def test_stock_is_every_uncut_jaw(self):
        both = jaw('Normal', SJ.UNCUT_BODY), jaw('Normal', SJ.UNCUT_BODY)
        self.assertEqual(self.stock(*both), (SOLID, [SJ.UNCUT_BODY] * 2, False, []))

    def test_one_jaw_without_a_copy_is_a_box_for_both(self):
        mode, put, box, notes = self.stock(jaw('Normal', SJ.UNCUT_BODY), jaw('Normal'))
        self.assertEqual((mode, put, box, notes), (BOX, None, True, [self.fs.BOX_JAWS]))

    def test_stock_the_user_picked_is_left_alone(self):
        ours = self.fs._our_jaw_stock
        self.assertTrue(ours(self.setup_with(BOX)))
        self.assertTrue(ours(self.setup_with(SOLID, [SJ.UNCUT_BODY] * 2)))
        self.assertFalse(ours(self.setup_with(BOX, offsets=(0.1, 0.0, 0.0))))
        self.assertFalse(ours(self.setup_with(SOLID, ['My blank'])))
        self.assertFalse(ours(self.setup_with(PREVIOUS)))

    def later(self, setup, *jaws):
        with mock.patch.object(self.fs, '_jaws_and_rest', return_value=(jaws, [])), \
                mock.patch.object(self.fs, 'queue_call') as queue:
            return queue.called, self.fs._jaw_stock_later(None, setup, None), queue.called

    def test_an_older_job_changes_over_after_the_dialog(self):
        cut, old = jaw('Normal', SJ.UNCUT_BODY), jaw('Normal')
        before, notes, queued = self.later(self.setup_with(BOX), cut, cut)
        self.assertEqual((before, len(notes), queued), (False, 1, True))
        self.assertEqual(self.later(self.setup_with(BOX), cut, old)[1:], ([self.fs.BOX_JAWS], False))
        self.assertEqual(self.later(self.setup_with(SOLID, [SJ.UNCUT_BODY]), cut, cut)[1:], ([], False))
        self.assertEqual(self.later(self.setup_with(BOX, offsets=(0, 0.1, 0)), cut, cut)[1:], ([], False))

    def test_a_swapped_out_stack_still_used_as_stock_is_kept(self):
        """Deleting jaws a setup still has as its stock leaves it pointing at deleted bodies."""
        old = NS(assemblyContext=NS(fullPathName='Workholding Op2 (old 1):1+Jaw:1'))
        setup = NS(name='OP2 Softjaws', models=[], fixtures=[], stockSolids=[old],
                   parameters=NS(itemByName=lambda n: None))
        self.assertEqual(self.fs._still_on(setup, NS(name='Workholding Op2 (old 1):1')), 'stock')
        self.assertIsNone(self.fs._still_on(setup, NS(name='Workholding Op2:1')))


class KeptBeforeTheCut(FusionStandIn):
    def keep(self, bodies, blank, cut_before):
        """bodies: the jaw's own (all the blank's size). What goes in as its uncut copy, or None."""
        fj, fst = self.load('fusion_softjaw'), self.load('fusion_stack')
        self.adsk.fusion.TemporaryBRepManager = NS(get=lambda: NS(copy=lambda b: 'copy of ' + b.name))
        occ = NS(fullPathName='Op2:1+Jaw:1', bRepBodies=bodies)
        jaws = [NS(assemblyContext=occ, nativeObject=NS(name=b.name, parentComponent='comp'))
                for b in bodies if not SJ.is_uncut(b.name)]
        with mock.patch.object(fst, 'add_uncut') as add, \
                mock.patch.object(fj, '_same_box', side_effect=lambda a, b: b.name == 'Normal'):
            fj._keep_uncut(jaws, blank, cut_before)
        return add.call_args[0] if add.called else None

    def test_from_the_library_blank(self):
        self.assertEqual(self.keep([body('Normal'), body('Pin')], NS(name='Blank'), True),
                         ('comp', ['copy of Blank', 'copy of Pin']))

    def test_first_cut_without_the_blank_copies_the_jaw(self):
        self.assertEqual(self.keep([body('Normal')], None, False), ('comp', ['copy of Normal']))

    def test_a_pocket_is_never_kept_as_uncut(self):
        self.assertIsNone(self.keep([body('Normal')], None, True))

    def test_one_already_there_stays(self):
        self.assertIsNone(self.keep([body('Normal'), body(SJ.UNCUT_BODY)], NS(name='Blank'), False))

    def test_build_makes_it_once_every_piece_is_in(self):
        """However the jaws came in: one by one, or together from a file."""
        src = inspect.getsource(self.load('fusion_stack').place_stack)
        self.assertGreater(src.index('add_uncut('), src.rindex('= ins('))
        self.assertLess(src.index('add_uncut('), src.index('_put(design'))

    def test_made_before_cutting(self):
        src = inspect.getsource(self.load('fusion_softjaw')._Controller.execute)
        self.assertLess(src.index('_keep_uncut('), src.index('cut_jaws('))
        self.assertIn('if not SJ.is_uncut(b.name)', src)             # the copy itself is never cut


if __name__ == '__main__':
    unittest.main()
