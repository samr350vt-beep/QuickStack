"""Work order folders, and Post run against a stand-in that writes real files."""
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from standin import FusionStandIn
from qs import workorder as W


def write(path, text='x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(text)
    return path


def read(path):
    with open(path) as f:
        return f.read()


class Folders(unittest.TestCase):
    def setUp(self):
        self.jobs = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.jobs)

    def test_a_new_work_order(self):
        p = W.make(self.jobs, ' 12345 ')
        self.assertEqual(p, os.path.join(self.jobs, '12345'))
        self.assertEqual(sorted(os.listdir(p)), ['CAMPLETE', 'POSTED G-CODE', 'SETUP SHEETS', 'TOOLING'])

    def test_new_job_only_checks(self):
        W.check(self.jobs, '12345')
        self.assertEqual(os.listdir(self.jobs), [])
        for folder, number in ((self.jobs, '12/3'), (os.path.join(self.jobs, 'gone'), '12345')):
            with self.assertRaises(ValueError):
                W.check(folder, number)

    def test_the_shops_template_is_copied(self):
        t = os.path.join(self.jobs, 'Work Order Template')
        write(os.path.join(t, 'Setup Sheets', 'blank.xlsx'), 'form')
        os.makedirs(os.path.join(t, 'INSPECTION'))
        p = W.make(self.jobs, '777')
        self.assertEqual(sorted(os.listdir(p)), ['CAMPLETE', 'INSPECTION', 'POSTED G-CODE', 'Setup Sheets', 'TOOLING'])
        self.assertEqual(read(os.path.join(p, 'Setup Sheets', 'blank.xlsx')), 'form')

    def test_nothing_there_is_overwritten(self):
        write(os.path.join(self.jobs, 'WORK ORDER TEMPLATE', 'notes.txt'), 'blank')
        mine = write(os.path.join(self.jobs, '12345', 'notes.txt'), 'filled in')
        W.make(self.jobs, '12345')
        self.assertEqual(read(mine), 'filled in')

    def test_server_off_makes_no_folder_here(self):
        gone = os.path.join(self.jobs, 'server')
        with self.assertRaisesRegex(ValueError, 'can\'t be reached'):
            W.make(gone, '12345')
        self.assertFalse(os.path.exists(gone))

    def test_names_that_cant_be_folders(self):
        for bad in ('', '  ', None, '12/34', '..', 'a:b', 'WORK ORDER TEMPLATE', '12.', 'CON'):
            self.assertIsNotNone(W.problem(bad), bad)
            with self.assertRaises(ValueError):
                W.make(self.jobs, bad)
        self.assertEqual(os.listdir(self.jobs), [])
        for ok in ('12345', 'WO-12345', '12345 R2', '12345-01'):
            self.assertIsNone(W.problem(ok), ok)

    def test_where_posts_go(self):
        p = W.make(self.jobs, '12345')
        rel = lambda *a: os.path.relpath(W.gcode_folder(p, *a), p).replace(os.sep, '/')
        self.assertEqual(rel('VF3', '12345', False, 'OP 1'), 'POSTED G-CODE/VF3 12345')
        self.assertEqual(rel('DVF #2', '12345', False, 'OP 2'), 'POSTED G-CODE/DVF #2 12345')
        self.assertEqual(rel('VF3', '12345', True, 'OP 1'), 'CAMPLETE/OP1')
        self.assertEqual(rel('VF3', '12345', True, 'Op 2'), 'CAMPLETE/OP2')
        self.assertTrue(W.is_camplete('Cloud', 'CAMplete TruePath'))
        self.assertFalse(W.is_camplete('Haas NGC', None))

    def test_the_last_post_is_kept(self):
        d = tempfile.mkdtemp(dir=self.jobs)
        write(os.path.join(d, 'A.nc'), 'one')
        write(os.path.join(d, 'B.nc'), 'other')
        moved = W.set_aside(d, 'A')
        self.assertEqual(sorted(os.listdir(d)), ['B.nc', 'OLD'])
        W.put_back(moved)
        self.assertEqual(read(os.path.join(d, 'A.nc')), 'one')
        for _ in range(3):                                  # three in the same second: none lost
            W.set_aside(d, 'A', (2026, 12, 29, 8, 0, 0, 0, 0, 0))
            write(os.path.join(d, 'A.nc'), 'again')
        self.assertEqual(len(os.listdir(os.path.join(d, 'OLD'))), 3)

    def test_what_counts_as_posted(self):
        d = tempfile.mkdtemp(dir=self.jobs)
        self.assertEqual(W.posted(d, 'A'), [])
        write(os.path.join(d, 'A.nc'), '')
        self.assertEqual(W.posted(d, 'A'), [])              # empty
        write(os.path.join(d, 'A.nc'), 'G0')
        self.assertEqual(W.posted(d, 'A'), ['A.nc'])
        write(os.path.join(d, 'A.failed'), 'error')
        self.assertEqual(W.posted(d, 'A'), [])

    def test_program_numbers(self):
        slots = ('prep', 'op1', 'op2', 'op3', 'op4', 'op5', 'op6', 'softjaw')
        self.assertEqual([W.program_number('26-0555', s) for s in slots],
                         ['5550', '5551', '5552', '5553', '5554', '5555', '5556', '5557'])
        for wo, want in (('26-0042', '0421'), ('26-1555', '5551'), ('WO 26-0555-01', '5551'), ('26-0555 R2', '5551'),
                         ('2026-0555', '5551'), ('12345', '3451'), ('26-12', None), ('TEST', None), ('', None), (None, None)):
            self.assertEqual(W.program_number(wo, 'op1'), want, wo)
        self.assertIsNone(W.program_number('26-0555', None))

    def test_program_comments(self):
        self.assertEqual(W.program_comment('Bracket', 'op2'), 'Bracket OP2')
        self.assertEqual(W.program_comment(' Bracket (REV B) ', 'prep'), 'Bracket REV B PREP')
        self.assertEqual(W.program_comment('Bracket', 'softjaw'), 'Bracket SOFTJAWS')

    def test_one_typed_by_hand_stays(self):
        self.assertEqual(W.fill_in('1001', '5551', None, W.FUSION_NUMBERS), '5551')
        self.assertEqual(W.fill_in('5551', '6661', '5551', W.FUSION_NUMBERS), '6661')      # ours: new work order
        self.assertIsNone(W.fill_in('77', '5551', None, W.FUSION_NUMBERS))
        self.assertIsNone(W.fill_in('1001', None, None, W.FUSION_NUMBERS))
        self.assertIsNone(W.fill_in('5551', '5551', None, W.FUSION_NUMBERS))

    def test_numbers_where_macros_live(self):
        self.assertIsNone(W.number_warning(['5551', '0901', '']))
        self.assertIn('9001', W.number_warning(['9001', '9002']))

    def test_two_ops_to_one_file(self):
        self.assertEqual(W.clashes([('OP 1', 'vf3', 'a'), ('OP 2', 'vf3', 'b'), ('OP 3', 'dvf', 'a')]), [])
        self.assertIn('would both be', W.clashes([('OP 1', 'vf3', 'a'), ('OP 2', 'vf3', 'A')])[0])
        self.assertTrue(W.clashes([('OP 1', 'vf3', 'a/b')]))

    def test_saved_jobs_in_work_orders(self):
        a = write(os.path.join(self.jobs, 'old.f3d'))
        b = write(os.path.join(self.jobs, '12345', 'bracket.f3d'))
        write(os.path.join(self.jobs, '12345', 'x.nc'))
        os.utime(a, (1, 1))
        self.assertEqual(W.saved_jobs(self.jobs), [b, a])


class Params(dict):
    def itemByName(self, name):
        return self.get(name)


def params():
    return Params({n: types.SimpleNamespace(value=types.SimpleNamespace(value=v)) for n, v in (
        ('nc_program_postToFusionTeam', True), ('nc_program_output_folder', ''), ('nc_program_name', ''),
        ('nc_program_filename', ''), ('nc_program_comment', ''), ('nc_program_openInEditor', True), ('nc_program_useMachineConfig', True))})


class Program(object):
    text, ok, sent = 'G0 X0', True, []

    def __init__(self, name):
        self.name, self.parameters, self.postConfiguration = name, params(), None

    def postProcess(self, options):
        p = {k: v.value.value for k, v in self.parameters.items()}
        Program.sent.append(p['nc_program_postToFusionTeam'])
        if self.ok:
            write(os.path.join(p['nc_program_output_folder'], p['nc_program_filename'] + '.nc'), self.text)
        return self.ok


class Programs(list):
    def createInput(self):
        return types.SimpleNamespace(parameters=params())

    def add(self, inp):
        self.append(Program(inp.displayName))
        return self[-1]


class Post(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.jobs = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.jobs)
        self.fp, self.fs, self.fj = self.load('fusion_post'), self.load('fusion_setup'), self.load('fusion_job')
        Program.ok, Program.sent = True, []
        S = self.adsk.cam.OperationStates
        S.IsValidOperationState, S.IsInvalidOperationState, S.SuppressedOperationState, S.NoToolpathOperationState = range(4)
        self.adsk.cam.Operation.cast = staticmethod(lambda x: x)
        self.adsk.cam.NCProgramPostProcessOptions.create = staticmethod(lambda: None)
        self.adsk.core.URL.create = staticmethod(lambda u: types.SimpleNamespace(leafName=u))
        lib = types.SimpleNamespace(postConfigurationAtURL=lambda u: types.SimpleNamespace(description=u.leafName))
        self.adsk.cam.CAMManager.get = staticmethod(
            lambda: types.SimpleNamespace(libraryManager=types.SimpleNamespace(postLibrary=lib)))
        self.ops = {'OP 1': [self.op()], 'OP 2': [self.op()]}
        self.cam = types.SimpleNamespace(ncPrograms=Programs(), setups=[
            types.SimpleNamespace(name=n, allOperations=o, machine=None, parameters=Params(
                job_programComment=types.SimpleNamespace(value=types.SimpleNamespace(value='Bracket ' + n)))) for n, o in self.ops.items()])
        self.put(mock.patch.object(self.fs, '_cam_product', lambda _d: self.cam))
        self.put(mock.patch.object(self.fj, 'stays_local', return_value=True))
        self.put(mock.patch.object(self.fj, '_save', return_value=''))
        self.put(mock.patch.object(self.fp.time, 'sleep'))
        self.design = mock.MagicMock()
        self.design.attributes.itemByName.return_value = None
        self.path = W.make(self.jobs, '12345')

    @staticmethod
    def op(state=0, name='Rough', error=False):
        return types.SimpleNamespace(name=name, operationState=state, isGenerating=False, hasError=error)

    def post(self, post='Haas.cps', setups=('OP 1',), sheet=''):
        plans = [{'setup': s, 'machine': {'id': 'vf3', 'name': 'VF3'}, 'post': post, 'number': '1001',
                  'file': '12345 ' + s.replace(' ', '')} for s in setups]
        self.fp._run(self.design, '12345', self.path, plans, sheet)
        return self.boxes[-1]

    def files(self):
        out = []
        for d, _, fs in os.walk(self.path):
            out += [os.path.relpath(os.path.join(d, f), self.path).replace(os.sep, '/') for f in fs]
        return sorted(out)

    def test_sorted_by_machine_with_a_tool_list(self):
        self.post(setups=('OP 1', 'OP 2'), sheet='Tool list.cps')
        self.assertEqual(self.files(), [
            'POSTED G-CODE/VF3 12345/12345 OP1.nc', 'POSTED G-CODE/VF3 12345/12345 OP2.nc',
            'SETUP SHEETS/12345 OP1 TOOL LIST.nc', 'SETUP SHEETS/12345 OP2 TOOL LIST.nc'])
        self.assertEqual(self.cam.ncPrograms[0].parameters['nc_program_comment'].value.value, 'Bracket OP 1')
        self.assertEqual(Program.sent, [False] * 4)         # never to the Fusion hub

    def test_camplete_goes_by_op(self):
        self.post('CAMplete.cps', ('OP 1', 'OP 2'))
        self.assertEqual(self.files(), ['CAMPLETE/OP1/12345 OP1.nc', 'CAMPLETE/OP2/12345 OP2.nc'])

    def test_not_posted_with_a_toolpath_that_isnt_ready(self):
        for bad in (self.op(1), self.op(3), self.op(0, error=True)):
            self.ops['OP 1'][1:] = [bad]
            self.assertIn('NOT POSTED', self.post())
        self.assertEqual(self.files(), [])
        self.ops['OP 1'][1:] = [self.op(2)]                 # suppressed on purpose
        self.post()
        self.assertEqual(len(self.files()), 1)

    def test_a_failed_post_puts_the_last_program_back(self):
        self.post()
        Program.ok = False
        self.assertIn('NOT POSTED', self.post())
        self.assertEqual(self.files(), ['POSTED G-CODE/VF3 12345/12345 OP1.nc'])
        Program.ok = True
        self.post()
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(len(self.cam.ncPrograms), 1)       # the same NC program, its properties kept

    def test_refuses_when_the_hub_cant_be_turned_off(self):
        with mock.patch.object(Programs, 'createInput', lambda s: types.SimpleNamespace(parameters=params())), \
                mock.patch.object(self.fp, '_set', side_effect=lambda p, n, v: n != 'nc_program_postToFusionTeam'):
            self.assertIn('cloud', self.post())
        self.assertEqual((self.files(), Program.sent), ([], []))


class PostDialog(Post):
    def dialog(self, cfg=None, posts=(('Cloud / Haas', 'u1'), ('Cloud / CAMplete', 'u2'))):
        from test_wcs_dialogs import _Input
        self.adsk.core.DropDownStyles = mock.MagicMock()
        lib = mock.MagicMock()
        lib.machine_list.return_value = [{'id': 'dvf', 'name': 'DVF'}, {'id': 'vf3', 'name': 'VF3'}]
        lib.stacks = {'s1': {'machine': 'vf3'}, 's2': {'machine': 'dvf'}}
        lib.stack = lib.stacks.get
        self.cfg = dict({'work_orders': True, 'local_folder': self.jobs}, **(cfg or {}))
        have = {'job': '{"stack": "s1", "stack_op2": "s2", "machine": "vf3"}', 'work_order': '12345'}
        self.design.attributes.itemByName.side_effect = \
            lambda g, n: types.SimpleNamespace(value=have[n]) if n in have else None
        self.put(mock.patch.object(self.fp, 'load_config', lambda: self.cfg))
        self.put(mock.patch.object(self.fp, 'save_config', self.cfg.update))
        self.put(mock.patch.object(self.fp, 'open_library', lambda: lib))
        self.put(mock.patch.object(self.fp, 'list_posts', lambda: dict(posts)))
        self.queued = []
        self.put(mock.patch.object(self.fs, 'queue_last', self.queued.append))
        c = self.fp._Controller(_Input({}), self.design, self.cam)
        c.build()
        return c

    def test_each_setup_starts_on_its_stacks_machine(self):
        c = self.dialog({'posts': {'vf3': 'u1', 'dvf': 'gone', 'tool_list': 'u2'}})
        plans, bad = c.plan()
        self.assertEqual(bad, [])
        self.assertEqual([(p['setup'], p['machine']['name'], p['post'], p['file']) for p in plans],
                         [('OP 1', 'VF3', 'u1', '12345 OP1'), ('OP 2', 'DVF', 'gone', '12345 OP2')])
        c.execute()
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(self.cfg['posts'], {'vf3': 'u1', 'dvf': 'gone', 'tool_list': 'u2'})

    def test_no_post_picked(self):
        c = self.dialog()
        c.execute()
        self.assertEqual(self.queued, [])
        self.assertIn('OP 1: pick the post.', self.boxes[-1])

    def test_new_work_order_renames_the_files_you_didnt_type(self):
        c = self.dialog()
        c.inputs.itemById('file1').value = 'MINE'
        wo = c.inputs.itemById('work_order')
        wo.value = '999'
        c.changed(wo)
        self.assertEqual([c.inputs.itemById('file{}'.format(n)).value for n in (0, 1)], ['999 OP1', 'MINE'])

    def test_not_ready_starts_unticked(self):
        self.ops['OP 2'][:] = [self.op(1, 'Finish wall')]
        c = self.dialog({'posts': {'vf3': 'u1'}})
        self.assertFalse(c.inputs.itemById('on1').value)
        self.assertEqual([p['setup'] for p in c.plan()[0]], ['OP 1'])


class Programs_(FusionStandIn):
    def test_filled_in_on_each_setup(self):
        fs = self.load('fusion_setup')
        self.load('fusion_job')
        val = lambda v: types.SimpleNamespace(value=types.SimpleNamespace(value=v))
        setups = [types.SimpleNamespace(name=n, parameters=Params(job_programName=val(num), job_programComment=val('')))
                  for n, num in (('Prep', '1001'), ('OP 1', '1001'), ('Op 2', '77'), ('OP2 Softjaws', '1001'),
                                 ('Deburr', '1001'))]
        self.put(mock.patch.object(fs, '_cam_product', lambda _d: types.SimpleNamespace(setups=setups)))
        have = {'work_order': '26-0555', 'source_name': 'Bracket'}
        design = mock.MagicMock()
        design.attributes.itemByName.side_effect = \
            lambda g, n: types.SimpleNamespace(value=have[n]) if n in have else None
        design.attributes.add.side_effect = lambda g, n, v: have.__setitem__(n, v)
        got = lambda: [(s.parameters['job_programName'].value.value, s.parameters['job_programComment'].value.value)
                       for s in setups]
        self.assertEqual(fs.name_programs(design), [])
        self.assertEqual(got(), [('5550', 'Bracket PREP'), ('5551', 'Bracket OP1'), ('77', 'Bracket OP2'),
                                 ('5557', 'Bracket SOFTJAWS'), ('1001', '')])
        setups[1].parameters['job_programComment'].value.value = 'MINE'
        have['work_order'] = '26-0900'
        self.assertIn('9000s', fs.name_programs(design)[0])
        self.assertEqual(got()[:3], [('9000', 'Bracket PREP'), ('9001', 'MINE'), ('77', 'Bracket OP2')])


class SavedInItsFolder(FusionStandIn):
    def save(self, jobs, local=True):
        fj, fr = self.load('fusion_job'), self.load('fusion_register')
        cfg = {'local_jobs': local, 'local_folder': jobs, 'work_orders': True}
        self.put(mock.patch.object(fr, 'load_config', lambda: cfg))
        have = {'work_order': '12345', 'source_name': 'Bracket',
                'save_folder_id': 'cloud-folder'}          # another add-in's choice: never beats staying local
        design = mock.MagicMock()
        design.attributes.itemByName.side_effect = \
            lambda g, n: types.SimpleNamespace(value=have[n]) if n in have else None
        design.exportManager.createFusionArchiveExportOptions.side_effect = lambda p: p
        design.exportManager.execute.side_effect = lambda p: bool(write(p))
        return fj._save(design, ''), design

    def test_job_is_exported_into_the_work_order(self):
        jobs = tempfile.mkdtemp()
        _, design = self.save(jobs)
        self.assertTrue(os.path.isfile(os.path.join(jobs, '12345', 'Bracket.f3d')))
        design.parentDocument.saveAs.assert_not_called()

    def test_cloud_job_gets_the_folder_too(self):
        jobs = tempfile.mkdtemp()
        said, _ = self.save(jobs, local=False)
        self.assertTrue(os.path.isdir(os.path.join(jobs, '12345', 'POSTED G-CODE')))
        self.assertNotIn('⚠', said)

    def test_server_off(self):
        jobs = os.path.join(tempfile.mkdtemp(), 'gone')
        said, design = self.save(jobs)
        self.assertIn('NOT SAVED', said)
        self.assertFalse(os.path.exists(jobs))
        design.parentDocument.saveAs.assert_not_called()


if __name__ == '__main__':
    unittest.main()
