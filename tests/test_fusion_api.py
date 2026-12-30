"""Starting a job from another add-in. fusion_job and fusion_register need Fusion, so they are stood in for."""

import importlib
import inspect
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import own_log  # noqa: E402,F401
import qs  # noqa: E402
from qs import newfrom as N, ops, orient as om, pictures  # noqa: E402

STACK = {'id': 'v562x', 'name': 'V562X Single', 'machine': 'dvf1'}
MACHINE = {'id': 'dvf1', 'name': 'DVF1'}


class StartSeed(unittest.TestCase):
    def test_nothing_picked_is_a_plain_new_job(self):
        self.assertIsNone(N.start_seed())

    def test_stack_and_machine(self):
        s = N.start_seed(STACK, MACHINE, seed_id='abc')
        self.assertEqual((s['machine'], s['machine_name'], s['stack'], s['stack_name']),
                         ('dvf1', 'DVF1', 'v562x', 'V562X Single'))
        self.assertEqual(s['id'], 'abc')
        self.assertNotIn('stock_spec', s)       # the machine's own stock rule

    def test_starts_like_a_new_job(self):
        s = N.start_seed(STACK, MACHINE, (1, 2, 3))
        self.assertEqual(ops.start_count(s, False), ops.NEW_JOB_OPS)
        self.assertEqual((s['ops'], N.repick_notes(s, 'op1')), ({}, []))
        self.assertNotIn('orientation', s)

    def test_stock_is_a_fixed_box_orient_can_read(self):
        s = N.start_seed(stock_cm=(6.096, 3.175, 0.635))
        self.assertEqual(s['stock_spec'], {'mode': 'fixbox', 'values': {'fx': 6.096, 'fy': 3.175, 'fz': 0.635}})
        self.assertIn(s['stock_spec']['mode'], dict(om.MODE_LABELS))
        self.assertNotIn('machine', s)

    def test_bad_stock_is_refused(self):
        for bad in ((1, 2), (1, 2, 0), (1, 2, -3), (1, 2, float('nan')), ()):
            with self.assertRaises(ValueError, msg=bad):
                N.start_seed(stock_cm=bad)


class Api(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        lib = mock.Mock(path=os.path.join(folder.name, 'library.json'), stacks={'v562x': STACK},
                        machines={'dvf1': MACHINE})
        lib.machine_list.return_value = [MACHINE]
        lib.stacks_for.side_effect = lambda m: [s for s in (STACK,) if s['machine'] == m]
        self.lib = lib
        self.job = types.SimpleNamespace(LOCAL_CAD=('.step', '.stp'), SRC_FILE='file', _new_job=mock.Mock(return_value=True))
        register = types.SimpleNamespace(open_library=lambda: lib)
        for name, module in (('fusion_job', self.job), ('fusion_register', register)):
            for patch in (mock.patch.dict(sys.modules, {'qs.' + name: module}),
                          mock.patch.object(qs, name, module, create=True)):
                patch.start()
                self.addCleanup(patch.stop)
        from qs import fusion_api
        self.api = fusion_api

    def test_stacks(self):
        want = {'id': 'v562x', 'name': 'V562X Single', 'machine': 'dvf1', 'machine_name': 'DVF1', 'picture': None}
        self.assertEqual(self.api.stacks(), [want])
        path = pictures.new_path(self.lib.path, STACK)
        open(path, 'wb').close()
        self.assertEqual(self.api.stacks()[0]['picture'], path)

    def test_new_job(self):
        note = [('OTHER', 'job', '{}')]
        self.assertIs(self.api.new_job('/x/Part.STEP', 'Part-100', 'v562x', (1, 2, 3), note), True)
        (source, panel_file), kw = self.job._new_job.call_args
        self.assertEqual((source, panel_file), ('file', None))
        self.assertEqual((kw['part_path'], kw['job_name'], kw['attributes']), ('/x/Part.STEP', 'Part-100', note))
        self.assertEqual((kw['seed']['stack'], kw['seed']['stock_spec']['values']['fz']), ('v562x', 3.0))
        self.assertIsNone(kw['folder_id'])

    def test_folder(self):
        self.api.new_job('/x/p.stp', 'P', folder_id='urn:f1')
        self.assertEqual(self.job._new_job.call_args[1]['folder_id'], 'urn:f1')

    def test_the_arguments_other_addins_use_stay(self):
        # HEB ERP looks for folder_id by name, and shows its folder choice only when it's there.
        self.assertEqual(list(inspect.signature(self.api.new_job).parameters),
                         ['part_path', 'name', 'stack_id', 'stock_cm', 'attributes', 'folder_id'])

    def test_not_started(self):
        self.job._new_job.return_value = None
        self.assertIs(self.api.new_job('/x/p.stp', 'P'), False)
        self.assertIsNone(self.job._new_job.call_args[1]['seed'])

    def test_refused_before_anything_is_made(self):
        for args in (('/x/p.sldprt', 'P'), ('/x/p', 'P'), ('/x/p.stp', 'P', 'gone'), ('/x/p.stp', 'P', None, (1, 2))):
            with self.assertRaises(ValueError, msg=args):
                self.api.new_job(*args)
        self.job._new_job.assert_not_called()


class _AnyClass(types.ModuleType):
    """adsk.core / adsk.fusion: every class name exists."""
    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return mock.MagicMock() if name[0].islower() or name == 'Design' else type(name, (), {})


class _Attributes(dict):
    def add(self, group, name, text):
        self[(group, name)] = types.SimpleNamespace(value=text)

    def itemByName(self, group, name):
        return self.get((group, name))


class SaveFolder(unittest.TestCase):
    """The real _new_job and _save of fusion_job, with a stand-in for Fusion."""
    def setUp(self):
        adsk = types.ModuleType('adsk')
        mods = {'adsk': adsk}
        for name in ('core', 'fusion', 'cam'):
            mods['adsk.' + name] = _AnyClass('adsk.' + name)
            setattr(adsk, name, mods['adsk.' + name])
        self.app = mock.MagicMock()
        adsk.core.Application = types.SimpleNamespace(get=lambda: self.app)
        adsk.core.Matrix3D = adsk.core.DefaultModelingOrientations = adsk.core.DocumentTypes = mock.MagicMock()
        adsk.fusion.DesignTypes = mock.MagicMock()
        adsk.fusion.Design = types.SimpleNamespace(cast=lambda d: d)
        before = set(sys.modules)
        self.addCleanup(self._forget, before)
        self.put(mock.patch.dict(sys.modules, mods))
        self.fj = importlib.import_module('qs.fusion_job')
        self.register = importlib.import_module('qs.fusion_register')
        self.put(mock.patch.object(self.fj, 'open_library'))
        self.put(mock.patch.object(self.fj, '_import_file'))
        self.put(mock.patch.object(self.fj.trail, 'start'))
        self.put(mock.patch.object(self.fj.trail, 'step'))
        self.config = {'jobs_folder_id': 'jobs'}
        self.put(mock.patch.object(self.register, 'load_config', lambda: self.config))

        self.folders = {'jobs': types.SimpleNamespace(name='Jobs'), 'f1': types.SimpleNamespace(name='Customer A')}
        self.app.data.findFolderById.side_effect = self.folders.get
        self.doc = mock.MagicMock(dataFile=None)
        self.design = mock.MagicMock(attributes=_Attributes(), parentDocument=self.doc)
        self.doc.products.itemByProductType.return_value = self.design
        self.app.documents.add.return_value = self.doc

    def put(self, patch):
        got = patch.start()
        self.addCleanup(patch.stop)
        return got

    @staticmethod
    def _forget(before):
        for name in [m for m in sys.modules if m.startswith('qs.fusion_') and m not in before]:
            del sys.modules[name]
            if hasattr(qs, name[3:]):
                delattr(qs, name[3:])

    def start(self, **kw):
        kw = dict({'job_name': 'Part-100', 'part_path': '/x/p.stp'}, **kw)
        self.assertIs(self.fj._new_job(self.fj.SRC_FILE, None, **kw), True,
                      self.app.userInterface.messageBox.call_args)

    def saved_in(self):
        self.doc.saveAs.assert_called_once()
        return self.doc.saveAs.call_args[0][1].name

    def test_kept_on_the_job_before_orient_opens(self):
        seen = []
        self.app.userInterface.commandDefinitions.itemById.return_value.execute.side_effect = \
            lambda: seen.append(self.design.attributes.itemByName('QuickStack', 'save_folder_id').value)
        self.start(folder_id='f1')
        self.assertEqual(seen, ['f1'])

    def test_saved_in_the_chosen_folder(self):
        self.start(folder_id='f1')
        self.assertEqual(self.fj._save(self.design, 'x'), '\nSaved as "Part-100" in Customer A.')
        self.assertEqual(self.saved_in(), 'Customer A')

    def test_only_the_first_save_picks_a_folder(self):
        self.start(folder_id='f1')
        self.doc.dataFile = object()
        self.assertEqual(self.fj._save(self.design, 'x'), '\nSaved.')
        self.doc.saveAs.assert_not_called()
        self.app.data.findFolderById.assert_not_called()

    def test_without_a_folder_nothing_changes(self):
        self.start()
        self.assertIsNone(self.design.attributes.itemByName('QuickStack', 'save_folder_id'))
        self.assertEqual(self.fj._save(self.design, 'x'), '\nSaved as "Part-100" in Jobs.')
        self.assertEqual(self.saved_in(), 'Jobs')

    def test_folder_not_found_goes_to_the_jobs_folder_and_says_so(self):
        self.start(folder_id='gone')
        text = self.fj._save(self.design, 'x')
        self.assertTrue(text.startswith('\nSaved as "Part-100" in Jobs.\n⚠ The Fusion folder chosen'), text)
        self.assertEqual(self.saved_in(), 'Jobs')

    def test_an_error_looking_for_it_does_not_spoil_the_jobs_folder(self):
        # Fusion raises a failed call's error again on the next API call, whatever that is.
        left = []

        def find(fid):
            if left or fid == 'gone':
                left[:] = [] if left else [1]
                raise RuntimeError('3 : no such folder')
            return self.folders[fid]

        def active_document(_):
            if left:
                left.clear()
                raise RuntimeError('3 : no such folder')
            return self.doc
        self.start(folder_id='gone')
        self.app.data.findFolderById.side_effect = find
        self.put(mock.patch.object(type(self.app), 'activeDocument', property(active_document), create=True))
        self.assertIn('could not be found', self.fj._save(self.design, 'x'))
        self.assertEqual(self.saved_in(), 'Jobs')

    def test_a_local_job_in_a_synced_folder_says_so(self):
        with tempfile.TemporaryDirectory() as top:
            folder = os.path.join(top, 'OneDrive - Shop')
            self.config.update(local_jobs=True, local_folder=folder)
            with mock.patch.object(self.fj, '_save_block_missing', return_value=None):
                self.start(folder_id='f1')
            manager = self.design.exportManager
            manager.createFusionArchiveExportOptions.side_effect = lambda path: path
            manager.execute.side_effect = lambda path: open(path, 'wb').close()
            said = self.fj._save(self.design, 'x')
            self.assertIn('⚠ This folder is in OneDrive', said)
            self.assertNotIn('not saved to the cloud', said)
            self.assertEqual(os.listdir(folder), ['Part-100.f3d'])

    def test_keep_jobs_local_wins(self):
        with tempfile.TemporaryDirectory() as folder:
            self.config.update(local_jobs=True, local_folder=folder)
            with mock.patch.object(self.fj, '_save_block_missing', return_value=None):  # the save block is on
                self.start(folder_id='f1')
            manager = self.design.exportManager
            manager.createFusionArchiveExportOptions.side_effect = lambda path: path
            manager.execute.side_effect = lambda path: open(path, 'wb').close()
            self.assertIn('not saved to the cloud', self.fj._save(self.design, 'x'))
            self.assertEqual(os.listdir(folder), ['Part-100.f3d'])
        self.doc.saveAs.assert_not_called()
        self.app.data.findFolderById.assert_not_called()

    def test_new_from_job_does_not_carry_it(self):
        # New From Job hands _new_job the seed made from the parent's job record.
        parent = {'machine': 'dvf1', 'stack': 'v562x', 'save_folder_id': 'f1'}
        seed = N.build_seed(parent, 'Parent', True, {})
        self.assertNotIn('save_folder_id', seed)
        self.start(seed=seed)
        self.assertIsNone(self.design.attributes.itemByName('QuickStack', 'save_folder_id'))
        self.fj._save(self.design, 'x')
        self.assertEqual(self.saved_in(), 'Jobs')


if __name__ == '__main__':
    unittest.main()
