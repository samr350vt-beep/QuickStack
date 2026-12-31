"""Settings dialog and the Milling > Setup buttons, against the Fusion stand-in."""
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import defaults as D


class Inputs(object):
    """CommandInputs: groups and tabs hold more of them; ids are unique over the whole dialog."""
    def __init__(self, all_=None):
        self.all = {} if all_ is None else all_

    def _add(self, id_, name, **kw):
        assert id_ not in self.all, 'id used twice: ' + id_
        self.all[id_] = inp = types.SimpleNamespace(id=id_, name=name, children=Inputs(self.all), **kw)
        return inp

    def addTabCommandInput(self, id_, name, *_):
        return self._add(id_, name)

    addGroupCommandInput = addTabCommandInput

    def addTextBoxCommandInput(self, id_, name, text, *_):
        return self._add(id_, name, text=text)

    def addBoolValueInput(self, id_, name, box, icon, value):
        return self._add(id_, name, value=value)

    def addStringValueInput(self, id_, name, value):
        return self._add(id_, name, value=value)

    def addValueInput(self, id_, name, units, value):
        return self._add(id_, name, value=value)

    def addDropDownCommandInput(self, id_, name, style):
        inp = self._add(id_, name, selectedItem=None)

        inp.texts = []

        def add(text, on, *_):
            inp.texts.append(text)
            if on:
                inp.selectedItem = types.SimpleNamespace(name=text)
        inp.listItems = types.SimpleNamespace(add=add)
        return inp

    def itemById(self, id_):
        return self.all.get(id_)


class Controls(object):
    """A toolbar panel's controls, in the order they show."""
    def __init__(self, *ids):
        self.ids = list(ids)

    def itemById(self, id_):
        if id_ not in self.ids:
            return None
        return types.SimpleNamespace(deleteMe=lambda: self.ids.remove(id_))

    def addCommand(self, cd, near='', before=True):
        at = self.ids.index(near) + (0 if before else 1) if near else len(self.ids)
        self.ids.insert(at, cd.id)
        return types.SimpleNamespace()


class SettingsDialog(FusionStandIn):
    def open(self, cfg):
        fs = self.load('fusion_settings')
        self.adsk.core.DropDownStyles.TextListDropDownStyle = 0
        self.adsk.core.ValueInput.createByReal = staticmethod(float)
        self.adsk.fusion.Design.cast = staticmethod(lambda _p: None)       # no design open
        self.put(mock.patch.object(fs, 'load_config', lambda: cfg))
        self.put(mock.patch.object(fs, 'library_path', lambda: 'library.json'))
        lib = types.SimpleNamespace(
            machine_list=lambda: [{'id': 'm', 'name': 'VMC'}],
            stacks_for=lambda _m: [{'id': 's1', 'name': 'Vise'}, {'id': 's2', 'name': 'Soft jaws'}])
        self.put(mock.patch('qs.library.Library', lambda _path: lib))
        self.put(mock.patch.object(self.load('fusion_templates'), 'list_templates',
                                   lambda: [('Cloud / Steel', 'u2'), ('Cloud / Aluminum', 'u1')]))
        self.saved = []
        self.put(mock.patch.object(fs, 'save_config', lambda c: self.saved.append(dict(c))))
        cmd = mock.MagicMock()
        cmd.commandInputs = Inputs()
        ctl = fs._Controller(cmd)
        ctl.build()
        return ctl

    def refreshes(self):
        return [c for c in self.app.fireCustomEvent.call_args_list if c[0][0] == 'QuickStack_MillingButtons']

    def test_ok_without_a_change_keeps_every_default(self):
        cfg = {'defaults': {'part_from': 'here', 'newfrom_part_from': 'panel', 'face_is': 'up',
                            'op2_offset': 4, 'generate': 'yes', 'op1_clear_cm': 0.1, 'milling_buttons': ['QuickStack_Help']}}
        want = D.get(cfg)
        cfg['job_ending'] = 'Machining'
        self.open(cfg).execute()
        self.assertEqual(self.saved[-1]['defaults'], want)
        self.assertEqual(self.saved[-1]['job_ending'], 'Machining')
        self.assertEqual(self.refreshes(), [])

    def test_a_synced_local_folder_is_pointed_out(self):
        cfg = {'local_jobs': True, 'local_folder': 'C:/Users/Pat/OneDrive - Shop/Jobs'}
        ctl = self.open(cfg)
        note = ctl.inputs.itemById('local_note')
        self.assertIn('OneDrive', note.text)
        ctl.changed(types.SimpleNamespace(id='local_jobs', value=False))
        self.assertNotIn('OneDrive', note.text)
        self.assertNotIn('⚠', self.open_note('C:/Jobs'))

    def open_note(self, folder):
        return self.open({'local_jobs': True, 'local_folder': folder}).inputs.itemById('local_note').text

    def test_ready_made_stacks(self):
        ctl = self.open({})
        box = ctl.inputs.itemById('ready_stacks')
        self.assertFalse(box.value)                                            # nobody gets it without asking
        box.value = True
        ctl.changed(box)
        ctl.execute()
        self.assertIn('NO FOLDER', self.boxes[-1])
        ctl = self.open({'ready_stacks': True, 'ready_stacks_folder_id': 'f'})
        ctl.execute()
        self.assertNotIn('eady-made', self.boxes[-1])

    def test_daily_backup(self):
        fb = self.load('fusion_backup')
        queued = self.put(mock.patch.object(fb, 'queue'))
        hub = {'hub_library_folder_id': 'f', 'hub_library_folder_name': 'Shop / Library'}
        ctl = self.open(dict(hub))
        self.assertFalse(ctl.inputs.itemById('library_backup').value)          # nobody gets it without asking
        ctl.execute()
        self.assertFalse(self.saved[-1].get('library_backup'))
        queued.assert_not_called()

        def tick(cfg):
            ctl = self.open(dict(cfg))
            box = ctl.inputs.itemById('library_backup')
            box.value = True
            ctl.changed(box)
            ctl.execute()
            return self.boxes[-1]
        self.assertIn('once a day to Shop / Library', tick(hub))
        self.assertTrue(self.saved[-1]['library_backup'])
        self.assertEqual(queued.call_args[1], {'report': True})                # the first one straight away
        queued.reset_mock()
        self.assertIn('once a day', tick(dict(hub, library_backup=True)))      # nothing changed: no extra one
        self.assertIn('NO HUB FOLDER', tick({}))
        self.assertIn('never the cloud', tick(dict(hub, local_jobs=True, local_folder='/x')))
        self.assertIn('not needed', tick(dict(hub, hub_library=True)))
        queued.assert_not_called()

    def test_ticking_a_button_saves_it_and_refreshes_the_toolbar(self):
        ctl = self.open({})
        self.assertTrue(ctl.inputs.itemById('def_mill_QuickStack_NewJob').value)
        ctl.inputs.itemById('def_mill_QuickStack_NewJob').value = False
        ctl.inputs.itemById('def_mill_QuickStack_AdjustStock').value = True
        ctl.inputs.itemById('def_setups').selectedItem = types.SimpleNamespace(name='2')
        ctl.inputs.itemById('def_op1_clear_cm').value = 0.0508
        ctl.execute()
        self.assertEqual(self.saved[-1]['defaults']['milling_buttons'],
                         ['QuickStack_Orient', 'QuickStack_AdjustStock', 'QuickStack_SoftJaws'])
        self.assertEqual(self.saved[-1]['defaults']['setups'], 2)
        self.assertEqual(self.saved[-1]['defaults']['op1_clear_cm'], 0.0508)
        self.assertEqual(len(self.refreshes()), 1)


    def pick(self, ctl, key, text):
        inp = ctl.inputs.itemById('def_' + key)
        self.assertIn(text, inp.texts)
        inp.selectedItem = types.SimpleNamespace(name=text)

    def test_default_stacks_and_templates(self):
        ctl = self.open({})
        self.assertEqual(ctl.inputs.itemById('def_op1_stack').texts,
                         ['First in the list', 'VMC › Vise', 'VMC › Soft jaws'])
        self.assertEqual(ctl.inputs.itemById('def_op1_template').texts,
                         ['Last one I used', '(none)', 'Cloud / Aluminum', 'Cloud / Steel'])
        self.pick(ctl, 'op1_stack', 'VMC › Vise')
        self.pick(ctl, 'op2_stack', 'VMC › Soft jaws')
        self.pick(ctl, 'op1_template', 'Cloud / Steel')
        self.pick(ctl, 'softjaw_template', '(none)')
        ctl.execute()
        got = self.saved[-1]['defaults']
        self.assertEqual([got[k] for k in ('op1_stack', 'op2_stack', 'op1_template', 'op2_template',
                                           'softjaw_template')], ['s1', 's2', 'u2', 'last', ''])

    def test_a_saved_choice_out_of_reach_is_kept(self):
        self.open({'defaults': {'op1_stack': 'gone', 'op1_template': 'cloud://gone'}}).execute()
        got = self.saved[-1]['defaults']
        self.assertEqual((got['op1_stack'], got['op1_template']), ('gone', 'cloud://gone'))


class _Row(object):
    """A dropdown row: selecting one clears the others, as in Fusion."""
    def __init__(self, rows, name, on):
        self.rows, self.name, self.on = rows, name, on

    isSelected = property(lambda self: self.on)

    @isSelected.setter
    def isSelected(self, on):
        for r in self.rows:
            r.on = False
        self.on = on


class _DropDown(object):
    def __init__(self):
        self.rows, self.listItems, self.isVisible = [], self, True

    def add(self, name, on):
        self.rows.append(_Row(self.rows, name, on))

    def clear(self):
        del self.rows[:]

    def __iter__(self):
        return iter(self.rows)

    selectedItem = property(lambda self: next((r for r in self.rows if r.on), None))


class OrientStacks(FusionStandIn):
    """Build Job's OP 1 list: every machine's stacks, and the one picked sets the machine."""
    def open(self, last_id, last_name=None, on='m1', default='b'):
        fj = self.load('fusion_job')
        c = fj.OrientController.__new__(fj.OrientController)
        c.lib = types.SimpleNamespace(
            machines={'m1': {'id': 'm1', 'name': 'M1'}, 'm2': {'id': 'm2', 'name': 'M2'}},
            stacks={'a': {'id': 'a', 'name': 'A', 'machine': 'm1'}, 'b': {'id': 'b', 'name': 'B', 'machine': 'm1'},
                    'c': {'id': 'c', 'name': 'A', 'machine': 'm2'}})        # the same name on two machines
        def job_stack(m, urn):
            return {'id': 'job|{}|{}'.format(m, urn), 'name': urn, 'machine': m, 'fixture': urn}
        c.lib.job_stack = job_stack
        c.lib.stack = lambda i: job_stack(*i.split('|')[1:]) if str(i).startswith('job|') else c.lib.stacks.get(i)
        c.lib.job_fixtures = lambda m: {'m1': [('Vise', 'v'), ('Chuck', 'c')],
                                        'm2': [('Chuck', 'c'), ('Pins', 'p')]}.get(m, [])
        c.machines = {m['name']: m for m in c.lib.machines.values()}
        c.last_stack_id, c.last_stack = last_id, last_name
        c.qs_cfg = {'defaults': {'op1_stack': default}}
        dds = {k: _DropDown() for k in ('machine', 'stack', 'op1_mc', 'op1_fx')}
        for name, m in c.machines.items():
            dds['machine'].add(name, m['id'] == on)
        c.inputs = types.SimpleNamespace(itemById=dds.get)
        for f in ('_start_jaws', '_load_rule', '_follow_wcs', '_follow_offsets', '_dv_visibility', 'refresh'):
            setattr(c, f, mock.MagicMock())
        c._load_stacks()
        return c

    def picked(self, *args, **kw):
        c = self.open(*args, **kw)
        return c.inputs.itemById('stack').selectedItem.name, c._machine()['name']

    def pick(self, c, name):
        next(r for r in c.inputs.itemById('stack') if r.name == name).isSelected = True
        c.changed(types.SimpleNamespace(id='stack'))

    def test_start(self):
        self.assertEqual(self.picked('b'), ('M1 › B', 'M1'))
        self.assertEqual(self.picked('a'), ('M1 › A', 'M1'))                    # the job's own
        self.assertEqual(self.picked('', default=''), ('M1 › A', 'M1'))         # nothing chosen: first, as before
        self.assertEqual(self.picked(None), ('(no stack)', 'M1'))               # built without one
        self.assertEqual(self.picked('gone', 'A'), ('M1 › A', 'M1'))            # by name, on the same machine
        self.assertEqual(self.picked('gone', 'A', on='m2'), ('M2 › A', 'M2'))
        self.assertEqual(self.picked('gone', default='gone'), ('M1 › A', 'M1'))

    def test_every_machines_stacks_are_listed(self):
        c = self.open('b', on='m2')
        self.assertEqual([r.name for r in c.inputs.itemById('stack')],
                         ['Build for this job…', 'M2 › A', 'M1 › A', 'M1 › B', '(no stack)'])
        self.assertEqual(c._machine()['name'], 'M1')                            # the stack wins

    def test_picking_a_stack_sets_the_machine(self):
        c = self.open('b')
        self.assertFalse(c.inputs.itemById('machine').isVisible)
        self.pick(c, 'M1 › A')                                                  # same machine: nothing to redo
        c._load_rule.assert_not_called()
        self.pick(c, 'M2 › A')
        self.assertEqual(c._machine()['name'], 'M2')
        c._load_rule.assert_called_once_with()
        c._follow_wcs.assert_called_once_with()
        c._follow_offsets.assert_called_once_with(machine_changed=True)

    def rows(self, c, k):
        return [r.name for r in c.inputs.itemById(k)], c.inputs.itemById(k).selectedItem.name

    def test_build_for_this_job(self):
        c = self.open('b')
        c._jaw_now = {'op1': ('b', None)}
        self.pick(c, 'Build for this job…')
        self.assertFalse(c.inputs.itemById('machine').isVisible)
        self.assertEqual(self.rows(c, 'op1_fx'), (['Vise', 'Chuck'], 'Vise'))
        self.assertEqual(c._library_stack('op1')['id'], 'job|m1|v')
        next(r for r in c.inputs.itemById('op1_fx') if r.name == 'Chuck').isSelected = True
        c.changed(types.SimpleNamespace(id='op1_fx'))
        c._jaw_now = {'op1': ('job|m1|c', None)}
        next(r for r in c.inputs.itemById('op1_mc') if r.name == 'M2').isSelected = True
        c.changed(types.SimpleNamespace(id='op1_mc'))
        self.assertEqual(self.rows(c, 'op1_fx'), (['Chuck', 'Pins'], 'Chuck'))      # kept: it fits there too
        self.assertEqual((c._library_stack('op1')['id'], c._machine()['name']), ('job|m2|c', 'M2'))
        c._follow_offsets.assert_called_once_with(machine_changed=True)

    def test_a_built_one_opens_as_it_was(self):
        c = self.open('job|m2|p')
        self.assertEqual(self.rows(c, 'stack')[1], 'Build for this job…')
        self.assertEqual((c._library_stack('op1')['id'], c._machine()['name']), ('job|m2|p', 'M2'))

    def test_without_a_stack_the_machine_is_picked(self):
        c = self.open('c')
        self.pick(c, '(no stack)')
        self.assertTrue(c.inputs.itemById('machine').isVisible)
        self.assertEqual(c._machine()['name'], 'M2')                            # stays where it was


class MillingButtons(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.controls = Controls('CreateSetupCmd', 'Other')
        panel = types.SimpleNamespace(controls=self.controls)
        ui = self.app.userInterface
        ui.workspaces.itemById().toolbarTabs.itemById().toolbarPanels.itemById.side_effect = lambda _id: panel
        ui.commandDefinitions.itemById.side_effect = lambda i: types.SimpleNamespace(id=i)
        self.fm = self.load('fusion_milling')

    def show(self, *ids):
        with mock.patch.object(self.fm, 'load_config', lambda: {'defaults': {'milling_buttons': list(ids)}}):
            self.assertTrue(self.fm.refresh())
        return self.controls.ids

    def test_chosen_ones_go_after_new_setup_in_order(self):
        self.assertEqual(self.show('QuickStack_SoftJaws', 'QuickStack_NewJob'),
                         ['CreateSetupCmd', 'QuickStack_NewJob', 'QuickStack_SoftJaws', 'Other'])
        self.assertEqual(self.show('QuickStack_Orient', 'QuickStack_NewJob'),
                         ['CreateSetupCmd', 'QuickStack_NewJob', 'QuickStack_Orient', 'Other'])
        self.assertEqual(self.show(), ['CreateSetupCmd', 'Other'])

    def test_changed_right_away_when_fusion_refuses_the_event(self):
        with mock.patch.object(self.fm, 'load_config', lambda: {'defaults': {'milling_buttons': ['QuickStack_Help']}}):
            self.app.fireCustomEvent.return_value = True
            self.fm.queue_refresh()
            self.assertEqual(self.controls.ids, ['CreateSetupCmd', 'Other'])      # the event does it
            self.app.fireCustomEvent.return_value = False
            self.fm.queue_refresh()
            self.assertEqual(self.controls.ids, ['CreateSetupCmd', 'QuickStack_Help', 'Other'])

    def test_every_button_is_a_real_command_with_that_name(self):
        made = {}
        ui = self.app.userInterface
        ui.commandDefinitions.itemById.side_effect = lambda i: None
        ui.commandDefinitions.addButtonDefinition.side_effect = \
            lambda i, name, *_: made.setdefault(i, name) and mock.MagicMock()
        for m in ('job', 'softjaw', 'post', 'help', 'rig', 'register', 'machines', 'manage', 'settings'):
            self.load('fusion_' + m).start(mock.MagicMock(), '')
        self.assertEqual(made, dict(D.MILLING_JOB + D.MILLING_SET_UP))


if __name__ == '__main__':
    unittest.main()
