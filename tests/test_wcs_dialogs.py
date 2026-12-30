"""The WCS defaults in Machine, and what Orient Part starts at, run against the stand-in. Nothing saved by
an older version changes until someone picks."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import library as L
from qs.library import Library


class _Items(list):
    def add(self, name, selected, *rest):
        self.append(types.SimpleNamespace(name=name, isSelected=selected))

    def clear(self):
        del self[:]

    count = property(len)

    def item(self, n):
        return self[n]


class _Input(object):
    """One dialog input: any property can be set, any add...CommandInput makes another."""
    def __init__(self, all_inputs, id='', value=None):
        self.__dict__.update(all=all_inputs, id=id, value=value, listItems=_Items(), text='')

    children = property(lambda self: self)
    commandInputs = property(lambda self: self)
    selectedItem = property(lambda self: next((i for i in self.listItems if i.isSelected), None))

    def itemById(self, id):
        return self.all.get(id)

    def pick(self, name):
        assert name in [i.name for i in self.listItems], (name, [i.name for i in self.listItems])
        for i in self.listItems:
            i.isSelected = i.name == name

    def __getattr__(self, name):
        if name.startswith('add'):
            def add(id, *args):
                value = next((a for a in reversed(args) if isinstance(a, bool)), False) \
                    if name == 'addBoolValueInput' else (args[-1] if args else None)
                self.all[id] = _Input(self.all, id, value)
                return self.all[id]
            return add
        if name.startswith('__'):
            raise AttributeError(name)
        return mock.MagicMock()


class WcsDialogs(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.adsk.core.DropDownStyles = mock.MagicMock()
        self.adsk.core.ValueInput = mock.MagicMock()
        self.home = tempfile.mkdtemp()
        self.reg = self.load('fusion_register')
        self.put(mock.patch.object(self.reg, 'CONFIG_DIR', self.home))
        self.put(mock.patch.object(self.reg, 'CONFIG_PATH', os.path.join(self.home, 'config.json')))
        self.put(mock.patch.object(self.reg, '_OLD_CONFIG', os.path.join(self.home, 'none.json')))
        self.lib_path = os.path.join(self.home, 'library.json')

    def config(self, **cfg):
        with open(os.path.join(self.home, 'config.json'), 'w') as f:
            json.dump(dict(cfg, library_path=self.lib_path), f)

    def saved(self):
        with open(os.path.join(self.home, 'config.json')) as f:
            return json.load(f)['defaults']

    def machine(self, wcs):
        lib = Library(self.lib_path)
        lib.save_machine('DVF', wcs={'op1': wcs})
        lib.save()

    def settings(self, templates=()):
        fs = self.load('fusion_settings')
        self.put(mock.patch.object(self.load('fusion_machines'), '_length_units', return_value='in'))
        self.put(mock.patch.object(self.load('fusion_templates'), 'list_templates', return_value=list(templates)))
        self.put(mock.patch.object(self.load('fusion_milling'), 'queue_refresh'))
        c = fs._Controller(_Input({}))
        c.build()
        return c

    def names(self, c, id):
        dd = c.inputs.itemById(id)
        return [i.name for i in dd.listItems], dd.selectedItem.name

    def machine_dialog(self, name=None):
        fm = self.load('fusion_machines')
        self.put(mock.patch.object(fm, '_length_units', return_value='in'))
        self.put(mock.patch.object(self.load('fusion_machinelib'), 'list_machines', return_value=[]))
        c = fm.MachineController(_Input({}))
        c.build()
        if name:
            c.inputs.itemById('machine').pick(name)
            c._load()
        return c

    def on_disk(self):
        lib = Library(self.lib_path)
        lib.load()
        return {m['name']: m['wcs'] for m in lib.machines.values()}

    LATER = ['Table Top Center', 'Zero Point Top Center', 'Model Top Center']
    OP1 = LATER + ['Model Bottom Center', 'Stock Top Center', 'Stock Bottom Center']

    def test_each_machine_has_its_own_defaults(self):
        self.config()
        self.machine(None)
        c = self.machine_dialog('DVF')
        self.assertEqual(self.names(c, 'wcs_op1'), (self.OP1, 'Model Top Center'))
        self.assertEqual(self.names(c, 'wcs_op2'), (self.LATER, 'Table Top Center'))
        c.inputs.itemById('wcs_op1').pick('Table Top Center')
        c.inputs.itemById('wcs_op2').pick('Model Top Center')
        c.execute()
        c = self.machine_dialog('(new)')
        c.inputs.itemById('name').value = 'HMC'
        c.execute()
        self.assertEqual(self.on_disk(), {'DVF': {'op1': L.WCS_PALLET, 'op2': L.WCS_MODEL_TOP},
                                          'HMC': {'op1': L.WCS_MODEL_TOP, 'op2': L.WCS_PALLET}})

    def test_op1_on_the_stock_or_the_parts_bottom(self):
        self.config()
        self.machine(None)
        for k in (L.WCS_STOCK_TOP, L.WCS_STOCK_BOTTOM, L.WCS_MODEL_BOTTOM):
            c = self.machine_dialog('DVF')
            c.inputs.itemById('wcs_op1').pick(L.WCS_LABELS[k])
            c.execute()
            self.assertEqual(self.on_disk()['DVF']['op1'], k)
            self.assertEqual(self.names(self.machine_dialog('DVF'), 'wcs_op1'), (self.OP1, L.WCS_LABELS[k]))

    def test_an_older_op2_choice_stays_until_changed(self):
        self.config()
        self.machine(None)
        lib = Library(self.lib_path)
        lib.load()
        lib.save_machine('DVF', machine_id=lib.machine_list()[0]['id'], wcs={'op2': L.WCS_MODEL_BOTTOM})
        lib.save()
        c = self.machine_dialog('DVF')
        self.assertEqual(self.names(c, 'wcs_op2'), (self.LATER + ['Model Bottom Center'], 'Model Bottom Center'))
        c.execute()
        self.assertEqual(self.on_disk()['DVF']['op2'], L.WCS_MODEL_BOTTOM)

    def test_settings_has_none_but_keeps_what_was_saved(self):
        self.config(defaults={'op1_wcs': L.WCS_PALLET, 'op2_wcs': L.WCS_MODEL_BOTTOM})
        c = self.settings()
        self.assertIsNone(c.inputs.itemById('def_op1_wcs'))
        self.assertIsNone(c.inputs.itemById('def_op2_wcs'))
        c.execute()
        self.assertEqual((self.saved()['op1_wcs'], self.saved()['op2_wcs']), (L.WCS_PALLET, L.WCS_MODEL_BOTTOM))

    def test_prep_template_from_the_library(self):
        self.config(prep_template='C:/prep.f3dhsm-template')
        c = self.settings([('Cloud / Dovetail prep', 'u1'), ('Local / Rough', 'u2')])
        names, now = self.names(c, 'def_prep_from')
        self.assertEqual(now, 'Template file (below)')         # what was set before still counts
        self.assertEqual(names, ['(none)', 'Template file (below)', 'Cloud / Dovetail prep', 'Local / Rough'])
        c.inputs.itemById('def_prep_from').pick('Cloud / Dovetail prep')
        c.execute()
        self.assertEqual(self.saved()['prep_from'], 'u1')
        self.assertIn('Prep template: Cloud / Dovetail prep', self.boxes[-1])
        # Offline or on another computer the template may not be listed: it stays.
        c = self.settings()
        self.assertEqual(self.names(c, 'def_prep_from')[1], 'Keep the saved template (not found on this computer)')
        c.execute()
        self.assertEqual(self.saved()['prep_from'], 'u1')

    def test_orient_follows_the_machine_until_someone_picks(self):
        job = self.load('fusion_job')
        lib = Library(self.lib_path)
        table = lib.save_machine('A', wcs={'op2': L.WCS_PALLET})
        part = lib.save_machine('B', wcs={'op2': L.WCS_MODEL_TOP})
        c = object.__new__(job.OrientController)
        c.lib, c.qs_cfg, c.inputs, c._own_wcs = lib, {}, _Input({}), {'op4'}
        for k in job.qo.all_later_keys():
            c.inputs.addDropDownCommandInput(k + '_wcs').listItems.add('Table Top Center', True)
        stacks, now = {'op2': {'machine': part['id']}}, [table]
        c._extra_stack, c._machine = stacks.get, lambda: now[0]
        c.refresh = lambda: None
        c._follow_wcs()
        # OP 2 is on B, OP 3 has no stack (the OP 1 machine), OP 4's is saved with the job.
        self.assertEqual([c._op_wcs(k) for k in ('op2', 'op3', 'op4')], [L.WCS_MODEL_TOP, L.WCS_PALLET, L.WCS_PALLET])
        dd = c.inputs.itemById('op2_wcs')
        c.changed(dd)                                  # Fusion reports QuickStack's own change
        self.assertNotIn('op2', c._own_wcs)
        dd.pick('Table Top Center')
        c.changed(dd)
        now[0] = part
        c._follow_wcs()
        self.assertEqual([c._op_wcs(k) for k in ('op2', 'op3', 'op4')], [L.WCS_PALLET, L.WCS_MODEL_TOP, L.WCS_PALLET])


if __name__ == '__main__':
    unittest.main()
