"""Jaw choices for one job: Build Job's rows, what is saved, and the library left alone."""
import copy
import json
import types
import unittest

from qs import jaw_choice as jc
from qs import names as nm
from qs import newfrom
from qs.library import Library, stack_signature
from standin import FusionStandIn

STEP, STEP2, STEP3, BASE = nm.SEAT_STEP, nm.SEAT_STEP2, nm.SEAT_STEP3, nm.SEAT_BASE_TOP


def library():
    lib = Library('/nowhere/library.json')
    jaw = lambda urn, name, kind, iface, keys: {'urn': urn, 'name': name, 'kind': kind, 'jaw_interface': iface,
                                                'joint_origins': ['FM_Bolt', 'FM_Grip'] + keys}
    for e in (
            {'urn': 'c3', 'name': 'Chuck', 'kind': nm.CHUCK, 'jaw_interface': '8', 'jaw_counts': [3],
             'joint_origins': ['FM_Center', 'FM_JawSeat_A1']},
            {'urn': 'c6', 'name': 'Six', 'kind': nm.CHUCK, 'jaw_interface': '8', 'jaw_counts': [2, 3, 6],
             'joint_origins': ['FM_Center', 'FM_JawSeat_A1']},
            {'urn': 'v', 'name': 'Vise', 'kind': nm.VISE, 'jaw_interface': '77',
             'joint_origins': ['FM_JawSeat_A1', 'FM_JawSeat_A2', 'FM_JawSeat_R1', 'FM_JawSeat_R2', 'FM_BaseTop']},
            {'urn': 'f', 'name': 'Plate', 'kind': nm.FIXTURE, 'joint_origins': ['FM_Mount']},
            jaw('h8', 'Hard 8', nm.HARD_JAW, '8', ['FM_GripRev', 'FM_GripRev2', 'FM_GripRev3']),
            jaw('s8', 'Soft 8', nm.SOFT_JAW, '8', []),
            jaw('h77', 'Hard 77', nm.HARD_JAW, '77', ['FM_GripRev']),
            jaw('s77', 'Soft 77', nm.SOFT_JAW, '77', [])):
        lib.workholding[e['urn']] = e
    return lib


def stack(fixture, urn, **jaws):
    j = dict({'urn': urn, 'position': 'A', 'reversed': False, 'seat': STEP}, **jaws)
    return {'id': 's', 'name': 'S', 'machine': 'm', 'fixture': fixture, 'jaws': j, 'plate': None}


CHUCK3, SIX, VISE = stack('c3', 'h8', count=3), stack('c6', 'h8', count=6), stack('v', 'h77')


class Choices(unittest.TestCase):
    def setUp(self):
        self.lib = library()

    def offered(self, st, **want):
        now = jc.settle(self.lib, st, dict(st['jaws'], **want))
        return {k: [v for v, _ in vs] for k, vs in jc.options(self.lib, st, now).items() if len(vs) > 1}

    def test_three_jaw_chuck_offers_reversed_then_its_steps(self):
        self.assertEqual(self.offered(CHUCK3), {'reversed': [False, True]})       # nothing else to choose
        self.assertEqual(self.offered(CHUCK3, reversed=True), {'reversed': [False, True], 'seat': [STEP, STEP2, STEP3]})
        self.assertEqual(self.offered(SIX)['count'], [2, 3, 6])

    def test_vise(self):
        got = self.offered(VISE)
        self.assertEqual(got, {'urn': ['h77', 's77'], 'reversed': [False, True], 'seat': [STEP, BASE]})

    def test_nothing_to_choose_without_jaws(self):
        for st in (None, {'id': 'x', 'fixture': 'f', 'jaws': None}, {'id': 'x', 'fixture': 'gone', 'jaws': {'urn': 'h8'}}):
            self.assertIsNone(jc.settle(self.lib, st, None))
            self.assertEqual(jc.options(self.lib, st, None), {})
            self.assertIsNone(jc.changes(self.lib, st, None))

    def test_a_pick_that_stops_being_possible_falls_back(self):
        now = jc.settle(self.lib, CHUCK3, {'urn': 'h8', 'position': 'A', 'reversed': False, 'seat': STEP3, 'count': 4})
        self.assertEqual((now['seat'], now['count']), (STEP, 3))                  # that step needs reversed jaws
        now = jc.settle(self.lib, VISE, {'urn': 's77', 'position': 'A', 'reversed': True, 'seat': BASE})
        self.assertEqual((now['urn'], now['reversed'], now['seat']), ('s77', False, BASE))
        self.assertEqual(jc.settle(self.lib, CHUCK3, {'urn': 's8'})['urn'], 'h8')   # no soft jaws on a chuck

    def test_only_what_differs_is_kept_and_the_library_is_untouched(self):
        before = copy.deepcopy(CHUCK3)
        now = jc.settle(self.lib, CHUCK3, dict(CHUCK3['jaws'], reversed=True, seat=STEP2))
        got = jc.changes(self.lib, CHUCK3, now)
        self.assertEqual(got, {'reversed': True, 'seat': STEP2})
        used = jc.with_jaws(CHUCK3, got)
        self.assertEqual((used['jaws']['reversed'], used['jaws']['seat'], used['jaws']['count']), (True, STEP2, 3))
        self.assertEqual(CHUCK3, before)
        self.assertNotEqual(stack_signature(used), stack_signature(CHUCK3))       # so the job lays it out again
        self.assertEqual(jc.text(self.lib, CHUCK3, got), 'jaws reversed, Jaw step 1')

    def test_a_stack_built_for_the_job_keeps_every_choice(self):
        st = dict(CHUCK3, id='job|m|c')                  # nothing in the library holds its jaws
        now = jc.settle(self.lib, st, st['jaws'])
        got = jc.changes(self.lib, st, now)
        self.assertEqual(got, now)
        later = dict(st, jaws=dict(st['jaws'], reversed=True, seat=STEP2))     # its starting jaws changed since
        self.assertEqual(jc.settle(self.lib, later, jc.with_jaws(later, got)['jaws']), now)
        self.assertNotIn('not reversed', jc.text(self.lib, st, got))

    def test_a_job_that_changes_nothing_is_as_before(self):
        for st in (CHUCK3, SIX, VISE, stack('v', 'h77', position='R'), stack('v', 'h77', seat=BASE)):
            now = jc.settle(self.lib, st, st['jaws'])
            self.assertIsNone(jc.changes(self.lib, st, now))
            self.assertIs(jc.with_jaws(st, None), st)

    def test_old_position_r_can_be_turned_back(self):
        st = stack('v', 'h77', position='R')
        now = jc.settle(self.lib, st, st['jaws'])
        self.assertEqual((now['position'], now['reversed']), ('A', True))
        used = jc.with_jaws(st, jc.changes(self.lib, st, dict(now, reversed=False)))
        self.assertEqual((used['jaws']['position'], used['jaws']['reversed']), ('A', False))

    def test_saved_only_counts_for_the_stack_it_was_picked_on(self):
        rec = {'stack': 's', 'op1_jaws': {'reversed': True}, 'stack_op2': 'other', 'op2_jaws': {'reversed': True}}
        self.assertEqual(jc.saved(rec, 'op1', CHUCK3), {'reversed': True})
        self.assertIsNone(jc.saved(rec, 'op2', CHUCK3))
        for r in (None, {}, {'stack': 's'}, {'stack': 's', 'op1_jaws': None}, {'stack': 's', 'op1_jaws': 'x'}):
            self.assertIsNone(jc.saved(r, 'op1', CHUCK3))

    def test_new_from_job_carries_them(self):
        seed = newfrom.build_seed({'stack': 's', 'op1_jaws': {'reversed': True}, 'op3_jaws': {'count': 2}}, 'P', False, {})
        self.assertEqual((seed['op1_jaws'], seed['op3_jaws']), ({'reversed': True}, {'count': 2}))


class Box(object):
    """A list or tick box of the dialog."""
    def __init__(self):
        self.isVisible, self.value, self.names, self.sel, self.listItems = True, False, [], None, self
        self.cleared, self.stale = 0, False

    def clear(self):
        self.names, self.sel, self.cleared = [], None, self.cleared + 1

    def item(self, k):
        box = self

        class Item(object):
            isSelected = property(lambda s: box.sel == box.names[k], lambda s, on: setattr(box, 'sel', box.names[k]))
        return Item()

    def add(self, name, selected):
        self.names.append(name)
        self.sel = name if selected else self.sel

    @property
    def selectedItem(self):
        if self.stale:                                 # what Fusion does with an item of a rebuilt list
            class Gone(object):
                @property
                def name(self):
                    raise RuntimeError('2 : InternalValidationError : item')
            return Gone()
        return types.SimpleNamespace(name=self.sel) if self.sel else None


class CylinderAxis(FusionStandIn):
    def axis_after(self, spec):
        fj = self.load('fusion_job')
        c = fj.OrientController.__new__(fj.OrientController)
        c._manual = set()

        class Items(list):
            count = property(len)
            item = list.__getitem__
        item = lambda name, on: types.SimpleNamespace(name=name, isSelected=on)
        axis = Items([item(fj.AXIS_LABELS['z'], True), item(fj.AXIS_LABELS['x'], False)])
        modes = Items([item(label, False) for _, label in fj.om.MODE_LABELS])
        box = {'cyl_axis': types.SimpleNamespace(listItems=axis), 'stock_mode': types.SimpleNamespace(listItems=modes)}
        c.inputs = types.SimpleNamespace(itemById=box.get)
        c._load_job_stock(types.SimpleNamespace(value=json.dumps({'stock_spec': spec})))
        return [a.name for a in axis if a.isSelected]

    def test_a_cylinder_job_keeps_its_axis_and_others_start_standing(self):
        self.assertEqual(self.axis_after({'mode': 'relcyl', 'axis': 'x'}), ['Lying along X (across the jaws)'])
        self.assertEqual(self.axis_after({'mode': 'relbox', 'axis': 'x'}), ['Standing on Z'])


class Rows(FusionStandIn):
    def dialog(self, rec=None, jaw_rows='yes'):
        fj = self.load('fusion_job')
        c = fj.OrientController.__new__(fj.OrientController)
        c.lib, c.last_rec, c._manual = library(), rec or {}, {'op1_gap'}
        c.qs_cfg = {'defaults': {'jaw_rows': jaw_rows}}
        box = {k: Box() for k in ('stack', 'op1_jw', 'op1_jp', 'op1_jr', 'op1_js', 'op1_jn')}
        c.inputs = types.SimpleNamespace(itemById=box.get)
        c.stacks = {'Chuck': CHUCK3, 'Six': dict(SIX, id='s6')}
        box['stack'].sel = 'Chuck'
        c._start_jaws('op1')
        c._jaw_rows('op1', True)
        return c, box

    def shown(self, box):
        return sorted(k for k, b in box.items() if b.isVisible and k != 'stack')

    def test_reversed_brings_up_the_steps_and_changes_only_this_job(self):
        c, box = self.dialog()
        self.assertEqual(self.shown(box), ['op1_jr'])
        self.assertIs(c._stack(), CHUCK3)                              # untouched until something is picked
        box['op1_jr'].value = True
        c._jaws_picked('op1')
        c._jaw_rows('op1', True)
        self.assertEqual(self.shown(box), ['op1_jr', 'op1_js'])
        self.assertEqual((box['op1_js'].names, box['op1_js'].sel), (['Chuck face', 'Jaw step 1', 'Jaw step 2'], 'Chuck face'))
        box['op1_js'].sel = 'Jaw step 2'
        c._jaws_picked('op1')
        self.assertEqual(c._stack()['jaws'], dict(CHUCK3['jaws'], reversed=True, seat=STEP3))
        self.assertFalse(CHUCK3['jaws']['reversed'])
        self.assertNotIn('op1_gap', c._manual)
        saved = json.loads(json.dumps({'stack': 's', 'op1_jaws': c._jaw_change('op1', CHUCK3)}))
        again, box = self.dialog(saved)                                # opening the job again
        self.assertEqual((box['op1_jr'].value, box['op1_js'].sel), (True, 'Jaw step 2'))
        self.assertEqual(again._stack()['jaws'], c._stack()['jaws'])

    def test_the_list_picked_in_is_never_rebuilt(self):
        c, box = self.dialog()
        box['op1_jr'].value = True
        c._jaws_picked('op1')                          # new steps: this list is rebuilt
        cleared = box['op1_js'].cleared
        box['op1_js'].sel = 'Jaw step 1'
        c._jaws_picked('op1')
        self.assertEqual((box['op1_js'].cleared, box['op1_js'].sel), (cleared, 'Jaw step 1'))
        self.assertEqual(c._stack()['jaws']['seat'], STEP2)

    def test_an_item_fusion_no_longer_has_keeps_the_last_pick(self):
        c, box = self.dialog({'stack': 's', 'op1_jaws': {'reversed': True, 'seat': STEP2}})
        box['op1_js'].stale = True
        c._jaws_picked('op1')
        self.assertEqual(c._stack()['jaws']['seat'], STEP2)

    def test_back_to_the_same_choices_shows_the_right_one(self):
        c, box = self.dialog({'stack': 's', 'op1_jaws': {'reversed': True, 'seat': STEP3}})
        c.last_rec = {}
        c._start_jaws('op1')                           # as the stack has it: chuck face
        self.assertEqual((box['op1_jr'].value, box['op1_js'].sel), (False, 'Chuck face'))
        self.assertIs(c._stack(), CHUCK3)

    def test_another_stack_starts_at_its_own_jaws(self):
        c, box = self.dialog({'stack': 's', 'op1_jaws': {'reversed': True}})
        box['stack'].sel = 'Six'
        self.assertFalse(c._stack()['jaws']['reversed'])               # even before the rows are filled again
        c._start_jaws('op1')
        self.assertEqual((box['op1_jr'].value, box['op1_jn'].sel), (False, '6'))

    def test_build_for_this_job_always_says_which_jaws(self):
        c, box = self.dialog()
        self.assertFalse(box['op1_jw'].isVisible)                      # one jaw fits, and the stack names it
        c._stack_item = lambda key: 'Build for this job…'
        c._jaw_rows('op1', True)
        self.assertTrue(box['op1_jw'].isVisible)
        self.assertEqual(len(box['op1_jw'].names), 1)

    def test_settings_can_keep_them_off_saved_stacks(self):
        c, box = self.dialog(jaw_rows='no')
        self.assertEqual(self.shown(box), [])
        self.assertIs(c._stack(), CHUCK3)

    def test_they_show_until_settings_says_otherwise(self):
        c, box = self.dialog()
        before = self.shown(box)
        self.assertTrue(before)
        c.qs_cfg = {}                                  # Settings never saved
        c._jaw_rows('op1', True)
        self.assertEqual(self.shown(box), before)

    def test_a_job_with_its_own_jaws_always_shows_them(self):
        c, box = self.dialog({'stack': 's', 'op1_jaws': {'reversed': True}}, jaw_rows='no')
        self.assertEqual(self.shown(box), ['op1_jr', 'op1_js'])
        box['op1_jr'].value = False                    # back to the stack's own: the row stays to change again
        c._jaws_picked('op1')
        c._jaw_rows('op1', True)
        self.assertEqual(self.shown(box), ['op1_jr'])
        box['stack'].sel = 'Six'                       # another stack is used as it is
        c._start_jaws('op1')
        c._jaw_rows('op1', True)
        self.assertEqual(self.shown(box), [])

    def test_build_for_this_job_has_them_with_the_setting_off(self):
        c, box = self.dialog(jaw_rows='no')
        c._stack_item = lambda key: 'Build for this job…'
        c._jaw_rows('op1', True)
        self.assertEqual(self.shown(box), ['op1_jr', 'op1_jw'])

    def test_hidden_with_the_op(self):
        c, box = self.dialog()
        c._jaw_rows('op1', False)
        self.assertEqual(self.shown(box), [])


if __name__ == '__main__':
    unittest.main()
