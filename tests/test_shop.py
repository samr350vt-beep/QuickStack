"""Shop settings: one file for the whole team, on top of each computer's own settings."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import config_file as C
from qs import defaults as D
from qs import shop as S


def write(path, data):
    with open(path, 'w') as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


SHOP = {'version': 1, 'work_orders': True, 'local_jobs': True, 'posts': {'vf3': 'cloud://haas'},
        'defaults': {'setups': 2, 'op1_template': 'cloud://rough'}}


class Overlay(unittest.TestCase):
    OWN = {'local_folder': '/jobs', 'work_orders': False, 'posts': {'vf3': 'user://mine', 'dvf': 'x'},
           'defaults': {'setups': 1, 'milling_buttons': ['QuickStack_Help']}}

    def test_the_shop_wins_and_the_rest_is_the_computers(self):
        cfg = S.apply(self.OWN, S.clean(SHOP))
        self.assertTrue(cfg['work_orders'] and cfg['local_jobs'])
        self.assertEqual(cfg['posts'], {'vf3': 'cloud://haas', 'dvf': 'x'})
        self.assertEqual((D.get(cfg)['setups'], D.get(cfg)['milling_buttons']), (2, ['QuickStack_Help']))
        self.assertEqual(cfg['local_folder'], '/jobs')
        self.assertTrue(S.sets(cfg, 'setups', 'defaults') and not S.sets(cfg, 'face_is', 'defaults'))

    def test_saving_keeps_the_computers_own_underneath(self):
        cfg = S.apply(self.OWN, S.clean(SHOP), 'note')
        self.assertEqual(S.strip(cfg), self.OWN)
        cfg['templates'] = {'op1': 'u'}                        # changed while in use
        cfg['posts']['dvf'] = 'y'
        cfg['posts']['vf3'] = 'other'                          # picked for one job: the shop's stays
        self.assertEqual(S.strip(cfg), dict(self.OWN, templates={'op1': 'u'}, posts={'vf3': 'user://mine', 'dvf': 'y'}))
        self.assertEqual(S.strip(S.apply({}, S.clean(SHOP))), {'defaults': {}, 'posts': {}})
        self.assertEqual(S.strip(self.OWN), self.OWN)

    def test_what_is_shared(self):
        cfg = {'local_jobs': True, 'work_orders': True, 'local_folder': 'S:/Jobs', 'library_path': 'x', 'shop_file': 'y',
               'posts': {'vf3': 'cloud://a', 'dvf': 'user://b'}, 'defaults': {'op1_template': 'user://c', 'setups': 3}}
        data, left = S.make(cfg, D.get(cfg))
        self.assertEqual((data['local_jobs'], data['work_orders'], data['posts']), (True, True, {'vf3': 'cloud://a'}))
        self.assertEqual(data['defaults']['setups'], 3)
        self.assertNotIn('op1_template', data['defaults'])
        self.assertEqual(left, ['op1_template', 'posts'])
        self.assertNotIn('S:/Jobs', json.dumps(data))
        self.assertEqual(S.clean(data), {k: v for k, v in data.items() if k != 'version'})

    def test_never_the_cloud_can_only_be_turned_on(self):
        self.assertNotIn('local_jobs', S.make({'local_jobs': False}, {})[0])
        for v in (False, None, 0, 'no'):
            self.assertNotIn('local_jobs', S.clean({'defaults': {}, 'local_jobs': v}))
        self.assertTrue(S.apply({'local_jobs': True}, S.clean({'defaults': {}, 'local_jobs': False}))['local_jobs'])

    def test_not_a_shop_file(self):
        for bad in ([], {}, {'defaults': 3}, 'x'):
            with self.assertRaises(ValueError):
                S.clean(bad)
        self.assertEqual(S.clean({'defaults': {'setups': [1], 'junk': 1}, 'posts': 7}), {'defaults': {}, 'posts': {}})

    def test_every_shared_default_exists(self):
        self.assertEqual(set(S.DEFAULT_KEYS) - set(D.BUILT_IN), set())


class InUse(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.home, self.server = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.file = os.path.join(self.server, S.FILE_NAME)
        self.reg = self.load('fusion_register')
        self.conf = os.path.join(self.home, 'config.json')
        for k, v in (('CONFIG_DIR', self.home), ('CONFIG_PATH', self.conf),
                     ('_OLD_CONFIG', os.path.join(self.home, 'none'))):
            self.put(mock.patch.object(self.reg, k, v))
        self.put(mock.patch.object(C, 'READ_WAIT', 0))
        write(self.conf, {'shop_file': self.file})

    def read(self):
        self.reg.forget_shop()
        return self.reg.load_config()

    def own(self):
        with open(self.conf) as f:
            return json.load(f)

    def test_server_off_uses_the_last_copy(self):
        write(self.file, SHOP)
        self.assertEqual(D.get(self.read())['setups'], 2)
        os.remove(self.file)
        cfg = self.read()
        self.assertEqual(D.get(cfg)['setups'], 2)
        self.assertIn('last copy', self.boxes[-1])
        self.read()
        self.assertEqual(len(self.boxes), 1)                   # said once
        write(self.file, '{"defaults": ')                      # damaged: the same
        self.assertEqual(D.get(self.read())['setups'], 2)
        self.assertIn('damaged', self.boxes[-1])

    def test_never_read_never_goes_to_the_cloud(self):
        cfg = self.read()
        self.assertEqual(C.where_jobs_go(cfg)[0], C.BLOCKED)
        write(self.conf, {'shop_file': self.file, 'local_jobs': True, 'local_folder': '/jobs'})
        self.assertEqual(C.where_jobs_go(self.read())[0], C.LOCAL)

    def test_one_edit_of_the_shop_file_cant_turn_the_cloud_on(self):
        write(self.file, SHOP)
        self.assertEqual(C.where_jobs_go(self.read())[0], C.BLOCKED)       # no folder on this computer yet
        for later in ({'defaults': {}, 'local_jobs': False}, {'defaults': {}}):
            write(self.file, later)
            self.assertNotEqual(C.where_jobs_go(self.read())[0], C.CLOUD)
        self.assertTrue(self.own()['local_jobs'])

    def test_saving_settings_never_writes_the_shops_into_this_computers(self):
        write(self.file, SHOP)
        cfg = self.read()
        cfg['templates'] = {'op1': 'u'}
        self.reg.save_config(cfg)
        self.assertEqual(self.own(), {'shop_file': self.file, 'local_jobs': True, 'templates': {'op1': 'u'},
                                      'defaults': {}, 'posts': {}})

    # ------------------------------------------------------------ the Settings dialog

    def dialog(self, pick=None):
        from test_wcs_dialogs import _Input
        self.adsk.core.DropDownStyles = mock.MagicMock()
        self.adsk.core.ValueInput = types.SimpleNamespace(createByReal=lambda v: v)
        self.adsk.core.DialogResults.DialogOK = 1
        fs = self.load('fusion_settings')
        self.put(mock.patch.object(self.load('fusion_machines'), '_length_units', return_value='in'))
        self.put(mock.patch.object(self.load('fusion_templates'), 'list_templates',
                                   return_value=[('Cloud / Rough', 'cloud://rough'), ('Local / Mine', 'user://mine')]))
        self.put(mock.patch.object(self.load('fusion_milling'), 'queue_refresh'))
        self.app.userInterface.createFolderDialog.return_value = types.SimpleNamespace(
            title='', folder=pick, showDialog=lambda: 1)
        self.reg.forget_shop()
        c = fs._Controller(_Input({}))
        c.build()
        return c

    def shop_file(self):
        with open(self.file) as f:
            return json.load(f)

    def test_make_it_then_follow_it_then_change_it(self):
        write(self.conf, {'local_jobs': True, 'local_folder': '/jobs', 'posts': {'vf3': 'cloud://haas'}})
        c = self.dialog(self.server)
        c.inputs.itemById('work_orders').value = True
        c.changed(c.inputs.itemById('work_orders'))
        c.inputs.itemById('def_op1_template').pick('Local / Mine')
        c.changed(c.inputs.itemById('shop_browse'))
        self.assertIn('No shop settings there yet', c.inputs.itemById('shop_note').text)
        c.execute()
        self.assertTrue(self.shop_file()['work_orders'] and self.shop_file()['local_jobs'])
        self.assertIn('Not shared: OP 1 template', self.boxes[-1])
        self.assertNotIn('/jobs', json.dumps(self.shop_file()))

        # Another computer points at it.
        write(self.conf, {'local_folder': 'S:/Jobs'})
        c = self.dialog(self.server)
        c.changed(c.inputs.itemById('shop_browse'))
        c.execute()
        self.assertIn('exported to S:/Jobs', self.boxes[-1])                  # never the cloud came with it
        c = self.dialog()
        self.assertFalse(c.inputs.itemById('def_setups').isEnabled)
        self.assertFalse(c.inputs.itemById('local_jobs').isEnabled)
        c.execute()                                                           # OK without a change
        self.assertEqual(self.shop_file()['defaults']['setups'], 1)

        c = self.dialog()
        edit = c.inputs.itemById('shop_edit')
        edit.value = True
        c.changed(edit)
        self.assertTrue(c.inputs.itemById('def_setups').isEnabled)
        c.inputs.itemById('def_setups').pick('2')
        c.inputs.itemById('def_op1_clear_cm').value = 0.0508
        c.execute()
        self.assertEqual(D.get(self.read())['op1_clear_cm'], 0.0508)       # the clearance is shared too
        self.assertEqual(self.shop_file()['defaults']['setups'], 2)
        self.assertEqual(D.get(self.read())['setups'], 2)

    def test_two_people_changing_it(self):
        write(self.file, SHOP)
        c = self.dialog()
        c.inputs.itemById('shop_edit').value = True
        write(self.file, dict(SHOP, work_orders=False))
        c.execute()
        self.assertFalse(self.shop_file()['work_orders'])
        self.assertIn('Shop settings NOT saved: someone else', self.boxes[-1])

    def test_stop_using_it(self):
        write(self.file, SHOP)
        c = self.dialog()
        c.changed(c.inputs.itemById('shop_stop'))
        c.execute()
        self.assertNotIn('shop_file', self.own())
        self.assertEqual(D.get(self.read())['setups'], 1)
        self.assertTrue(self.own()['local_jobs'])                             # still never the cloud


if __name__ == '__main__':
    unittest.main()
