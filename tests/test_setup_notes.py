"""The workholding lines in a setup's notes."""

import json
import types
import unittest
from unittest import mock

from qs import names as nm
from qs import setup_notes as N
from standin import FusionStandIn

ITEMS = {'pl': {'name': 'Combo Plate (table)', 'kind': 'plate'}, 'v': {'name': 'Makro 77-160', 'kind': nm.VISE},
         'c': {'name': '8" Haas Chuck', 'kind': nm.CHUCK}, 'f': {'name': 'DTS-16', 'kind': nm.FIXTURE},
         'hj': {'name': 'Hard Jaw 77', 'kind': 'hard_jaw'}, 'sj': {'name': 'Blank 80', 'kind': nm.SOFT_JAW},
         'long': {'name': 'J' * 90, 'kind': 'hard_jaw'}}
LIB = types.SimpleNamespace(item=ITEMS.get)
PLATE = {'urn': 'pl', 'pattern': '52', 'position': 'Center', 'rotation': 0}
VISE = {'name': 'Makro Grip', 'fixture': 'v', 'plate': PLATE,
        'jaws': {'urn': 'hj', 'position': 'A', 'reversed': False, 'seat': 'step'}}


class Lines(unittest.TestCase):
    def test_vise(self):
        self.assertEqual(N.lines(LIB, VISE), ['FIXTURE: Makro Grip', 'PLATE:   Combo Plate table, 52 pattern, Center',
                                              'VISE:    Makro 77-160', 'JAWS:    Hard Jaw 77, position A, jaw step'])

    def test_chuck_reversed(self):
        got = N.lines(LIB, {'name': '3 Jaw', 'fixture': 'c',
                            'jaws': {'urn': 'hj', 'position': 'A', 'reversed': True, 'seat': 'step2', 'count': 3}})
        self.assertEqual(got[1:], ['CHUCK:   8" Haas Chuck, 3 jaws', 'JAWS:    Hard Jaw 77, reversed, position A, jaw step 1'])

    def test_fixture_soft_jaws_and_none(self):
        self.assertEqual(N.lines(LIB, {'name': 'Dovetail', 'fixture': 'f'}), ['FIXTURE: Dovetail', 'HELD IN: DTS-16'])
        self.assertTrue(N.lines(LIB, dict(VISE, jaws={'urn': 'sj', 'position': 'A'}))[-1].endswith('position A, soft'))
        self.assertEqual((N.lines(LIB, None), N.lines(LIB, {'id': 'gone'})), ([], []))

    def test_fits_and_keeps_reversed(self):
        got = N.lines(LIB, dict(VISE, name='Größe ° ' + 'x' * 90, jaws={'urn': 'long', 'reversed': True, 'position': 'A'}))
        self.assertTrue(all(len(t) <= 78 and t.isascii() for t in got), got)
        self.assertIn('reversed', got[-1])


class Merge(unittest.TestCase):
    OLD, NEW = ['FIXTURE: Old', 'VISE:    V'], ['FIXTURE: New', 'CHUCK:   C']

    def test_empty_notes(self):
        self.assertEqual(N.merge('', self.NEW, None), 'FIXTURE: New\nCHUCK:   C')
        self.assertIsNone(N.merge('', [], None))

    def test_keeps_what_the_user_typed(self):
        first = N.merge('Use shims\n\nTorque 60', self.OLD, None)
        self.assertEqual(first, 'FIXTURE: Old\nVISE:    V\n\nUse shims\n\nTorque 60')
        self.assertIsNone(N.merge(first, self.OLD, self.OLD))
        self.assertIsNone(N.merge(first.replace('\n', '\r\n'), self.OLD, self.OLD))
        self.assertEqual(N.merge(first, self.NEW, self.OLD), 'FIXTURE: New\nCHUCK:   C\n\nUse shims\n\nTorque 60')
        self.assertEqual(N.merge(first, [], self.OLD), 'Use shims\n\nTorque 60')

    def test_an_edited_line_never_leaves_an_old_fixture(self):
        self.assertEqual(N.merge('FIXTURE: Old, see Bob\nVISE:    V\nMine', self.NEW, self.OLD),
                         'FIXTURE: New\nCHUCK:   C\n\nMine')

    def test_the_users_own_fixture_line_stays(self):
        self.assertIsNone(N.merge('FIXTURE: clamps on the table', [], None))


class Setups(FusionStandIn):
    def test_only_the_ops_given_and_off_takes_them_out(self):
        fs, saved = self.load('fusion_setup'), {}
        setups = [types.SimpleNamespace(name=n, notes='mine') for n in ('OP 1', 'OP 2', 'By hand')]
        design = mock.MagicMock()
        design.attributes.itemByName.side_effect = lambda g, n: saved.get(n)
        design.attributes.add.side_effect = lambda g, n, v: saved.update({n: types.SimpleNamespace(value=v)})
        cfg = {'defaults': {'setup_notes': 'yes'}}
        with mock.patch.object(fs, '_cam_product', return_value=types.SimpleNamespace(setups=setups)), \
                mock.patch.object(self.load('fusion_register'), 'load_config', lambda: cfg):
            self.assertEqual(fs.write_workholding(design, LIB, {'op1': VISE, 'op2': None}), [])
            self.assertTrue(setups[0].notes.startswith('FIXTURE: Makro Grip\n'))
            self.assertEqual([s.notes for s in setups[1:]], ['mine', 'mine'])
            self.assertEqual(list(json.loads(saved['setup_notes'].value)), ['op1'])
            cfg.clear()
            fs.write_workholding(design, LIB, {'op1': VISE, 'op2': None})
        self.assertEqual(setups[0].notes, 'mine')


if __name__ == '__main__':
    unittest.main()
