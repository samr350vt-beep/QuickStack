"""Post: post the job's setups into its work order folder (workorder.py says where each file goes).

Each setup gets one NC program, 'QS <setup>', made the first time and reused after that, so post
properties changed on it by hand stay. Posting runs after the dialog has closed."""

import json
import os
import time
import traceback

import adsk.core
import adsk.cam
import adsk.fusion

from . import trail, workorder as W
from .newfrom import key_for
from .fusion_register import active_design, load_config, save_config, open_library

CMD_ID = 'QuickStack_Post'
ATTR = 'QuickStack'
WO_ATTR = 'work_order'
MACHINE_POST = 'The post set on the Fusion machine'
NO_POST = '(pick a post)'
NO_LIST = '(none)'
KEEP = 'Keep the saved post (not found on this computer)'
_handlers = []


def _app():
    return adsk.core.Application.get()


def _ui():
    return _app().userInterface


def work_order(design):
    a = design.attributes.itemByName(ATTR, WO_ATTR)
    return a.value if a else ''


def list_posts():
    """{label: url} of the posts in this computer's own and the cloud post library."""
    out = []
    try:
        lib = adsk.cam.CAMManager.get().libraryManager.postLibrary
    except Exception as ex:
        trail.step('post: library not available ({})'.format(ex))
        return {}

    def walk(url, prefix, depth=0):
        for u in lib.childAssetURLs(url) or []:
            name = u.leafName
            try:
                name = lib.postConfigurationAtURL(u).description or name
            except Exception:
                pass
            out.append((prefix + name, u.toString(), u.leafName))
        for f in (lib.childFolderURLs(url) or []) if depth < 5 else []:
            walk(f, '{}{} / '.format(prefix, f.leafName), depth + 1)
    for label, loc in (('Local', adsk.cam.LibraryLocations.LocalLibraryLocation),
                       ('Cloud', adsk.cam.LibraryLocations.CloudLibraryLocation)):
        try:
            walk(lib.urlByLocation(loc), label + ' / ')
        except Exception as ex:
            trail.step('post: {} posts not listed ({})'.format(label, ex))
    posts = {}
    for label, url, leaf in out:
        posts[label if label not in posts else '{} ({})'.format(label, leaf)] = url
    return posts


def not_ready(setup):
    """The setup's toolpaths that would be left out of the program or be wrong in it: never generated,
    out of date, still generating or with an error. Fusion skips those without saying so."""
    S = adsk.cam.OperationStates
    out, good = [], 0
    for x in setup.allOperations:
        op = adsk.cam.Operation.cast(x)
        if op is None or op.operationState == S.SuppressedOperationState:
            continue
        if op.isGenerating or op.hasError or op.operationState != S.IsValidOperationState:
            out.append(op.name)
        else:
            good += 1
    return out, good


class _Controller(object):
    def __init__(self, cmd, design, cam):
        self.cmd, self.design, self.cam = cmd, design, cam
        self.inputs = cmd.commandInputs
        self.cfg = load_config()
        self.root = W.root(self.cfg)
        self.lib = open_library()
        self.setups = [s for s in cam.setups if s.allOperations.count]
        self.posts = list_posts()
        self.remember = self.cfg.get('posts') if isinstance(self.cfg.get('posts'), dict) else {}
        try:
            self.last = json.loads(design.attributes.itemByName(ATTR, 'posted').value)
        except Exception:
            self.last = {}
        try:
            self.rec = json.loads(design.attributes.itemByName(ATTR, 'job').value)
        except Exception:
            self.rec = {}
        self.wo = work_order(design)

    def _machine_of(self, setup):
        """The machine the setup's stack is on, else the job's."""
        key = key_for(setup.name)
        field = {'op1': 'stack', 'softjaw': 'stack_op2'}.get(key, 'stack_{}'.format(key))
        st = self.lib.stacks.get(self.rec.get(field)) or {}
        return self.last.get(setup.name, {}).get('machine') or st.get('machine') or self.rec.get('machine')

    def _file_name(self, setup, wo):
        return '{} {}'.format(wo, W.op_folder(setup.name)).strip()

    def build(self):
        i, dd = self.inputs, adsk.core.DropDownStyles.TextListDropDownStyle
        i.addStringValueInput('work_order', 'Work order', self.wo)
        sheet = i.addDropDownCommandInput('sheet_post', 'Tool list post', dd)
        self._fill(sheet, self.remember.get('tool_list'), [(NO_LIST, '')])
        sheet.tooltip = 'The post that makes your tool list. It goes in SETUP SHEETS, one for each setup you post.'
        machines = self.lib.machine_list()
        for n, s in enumerate(self.setups):
            last = self.last.get(s.name, {})
            g = i.addGroupCommandInput('g{}'.format(n), s.name)
            g.isExpanded = True
            c = g.children
            bad, good = not_ready(s)
            c.addBoolValueInput('on{}'.format(n), 'Post this setup', True, '', bool(good) and not bad)
            if bad or not good:
                c.addTextBoxCommandInput('why{}'.format(n), '', self._why(bad), 2, True)
            m = c.addDropDownCommandInput('machine{}'.format(n), 'Machine', dd)
            now = self._machine_of(s)
            for x in machines:
                m.listItems.add(x['name'], x['id'] == now)
            m.tooltip = 'The posted program goes in a folder with this machine\'s name and the work order number.'
            p = c.addDropDownCommandInput('post{}'.format(n), 'Post', dd)
            p.tooltip = 'Remembered for each machine on this computer. A CAMplete post goes in CAMPLETE instead.'
            self._fill_post(n, last.get('post'))
            c.addStringValueInput('file{}'.format(n), 'File name', last.get('file') or self._file_name(s, self.wo))
            pn = c.addStringValueInput('number{}'.format(n), 'Program number', self._number(s))
            pn.tooltip = 'The program name or number at the top of the G-code (Name/number in Fusion).'
        warn = W.number_warning([self._number(s) for s in self.setups])
        if warn:
            i.addTextBoxCommandInput('warn', '', warn, 4, True)
        i.addTextBoxCommandInput('note', '', 'The last post of the same name is moved to an OLD folder.', 2, True)
        self.cmd.setDialogInitialSize(420, 640)
        self.cmd.okButtonText = 'Post'

    @staticmethod
    def _why(bad):
        if not bad:
            return 'No toolpaths to post.'
        return 'Not ready, generate first: ' + ', '.join(bad[:4]) + (' …' if len(bad) > 4 else '')

    @staticmethod
    def _number(setup):
        try:
            return str(setup.parameters.itemByName('job_programName').value.value)
        except Exception:
            return '1001'

    def _fill(self, dd, now, first):
        """first: [(label, value)] shown above the posts. Keeps a saved post this computer can't see."""
        items = first + sorted(self.posts.items(), key=lambda t: t[0].lower())
        if now and now not in [v for _, v in items]:
            items.append((KEEP, now))
        dd.listItems.clear()
        for lab, v in items:
            dd.listItems.add(lab, v == (now or ''))

    def _fill_post(self, n, now=None):
        m = self._machine(n)
        now = now or (self.remember.get(m['id']) if m else None)
        self._keep = getattr(self, '_keep', {})
        self._keep[n] = now
        self._fill(self.inputs.itemById('post{}'.format(n)), now, [(NO_POST, ''), (MACHINE_POST, 'machine')])

    def _machine(self, n):
        item = self.inputs.itemById('machine{}'.format(n)).selectedItem
        return next((m for m in self.lib.machine_list() if item is not None and m['name'] == item.name), None)

    def _post(self, n):
        return self._pick('post{}'.format(n), self._keep.get(n))

    def _pick(self, input_id, saved):
        item = self.inputs.itemById(input_id).selectedItem
        lab = item.name if item else NO_POST
        return {NO_POST: '', NO_LIST: '', MACHINE_POST: 'machine', KEEP: saved}.get(lab, self.posts.get(lab, ''))

    def changed(self, inp):
        if inp.id.startswith('machine'):
            self._fill_post(int(inp.id[len('machine'):]))
        elif inp.id == 'work_order':
            new = inp.value.strip()
            for n, s in enumerate(self.setups):        # a file name you typed yourself stays
                f = self.inputs.itemById('file{}'.format(n))
                if f.value == self._file_name(s, self.wo):
                    f.value = self._file_name(s, new)
            self.wo = new

    def plan(self):
        """([what to post], [problems])."""
        wo = self.inputs.itemById('work_order').value.strip()
        why = W.problem(wo)
        if why:
            return [], [why]
        out, bad = [], []
        for n, s in enumerate(self.setups):
            if not self.inputs.itemById('on{}'.format(n)).value:
                continue
            m, post = self._machine(n), self._post(n)
            if m is None:
                bad.append('{}: pick the machine.'.format(s.name))
            if not post:
                bad.append('{}: pick the post.'.format(s.name))
            if post == 'machine' and s.machine is None:
                bad.append('{}: this setup has no Fusion machine. Pick a post instead.'.format(s.name))
            out.append({'setup': s.name, 'machine': m, 'post': post,
                        'file': self.inputs.itemById('file{}'.format(n)).value.strip(),
                        'number': self.inputs.itemById('number{}'.format(n)).value.strip()})
        if not out and not bad:
            bad.append('Tick a setup to post.')
        bad += W.clashes([(p['setup'], (p['machine'] or {}).get('id', ''), p['file']) for p in out])
        return out, bad

    def execute(self):
        plans, bad = self.plan()
        if bad:
            _ui().messageBox('Nothing was posted.\n\n' + '\n'.join(bad), 'QuickStack')
            return
        wo = self.inputs.itemById('work_order').value.strip()
        sheet = self._pick('sheet_post', self.remember.get('tool_list'))
        try:
            path = W.make(self.root, wo)
        except ValueError as ex:
            _ui().messageBox('Nothing was posted.\n\n{}'.format(ex), 'QuickStack')
            return
        cfg = load_config()
        posts = dict(cfg.get('posts') or {}, tool_list=sheet)
        posts.update({p['machine']['id']: p['post'] for p in plans})
        cfg['posts'] = posts
        try:
            save_config(cfg)
        except Exception as ex:                        # only the remembered picks: post anyway
            trail.step('post: picks not remembered ({})'.format(ex))
        from . import fusion_setup
        design = self.design
        fusion_setup.queue_last(lambda: _run(design, wo, path, plans, sheet))


# ------------------------------------------------------------------ after the dialog

def _set(params, name, value):
    p = params.itemByName(name)
    if p is None:
        return False
    p.value.value = value
    return p.value.value == value


def _program(cam, name, setup):
    """The NC program QuickStack made for this before, or a new one."""
    nc = next((x for x in cam.ncPrograms if x.name == name), None)
    if nc is None:
        inp = cam.ncPrograms.createInput()
        inp.displayName = name
        _set(inp.parameters, 'nc_program_postToFusionTeam', False)
        inp.operations = [setup]
        nc = cam.ncPrograms.add(inp)
    else:
        nc.operations = [setup]
    return nc


def _post_one(cam, setup, name, post, number, stem, folder_for, local):
    """Post one NC program. folder_for(is CAMplete) -> folder. Returns the files; RuntimeError if not."""
    nc = _program(cam, name, setup)
    label = ''
    if post == 'machine':
        nc.machine = setup.machine                     # brings its post and kinematics
        if nc.postConfiguration is None:
            raise RuntimeError('the Fusion machine on this setup has no post.')
    else:
        lib = adsk.cam.CAMManager.get().libraryManager.postLibrary
        url = adsk.core.URL.create(post)
        config = lib.postConfigurationAtURL(url)
        if config is None:
            raise RuntimeError('its post isn\'t in your post library any more. Pick another.')
        label = url.leafName
        _set(nc.parameters, 'nc_program_useMachineConfig', False)      # else the machine's post is used
        nc.postConfiguration = config
        if nc.postConfiguration is None or nc.postConfiguration.description != config.description:
            raise RuntimeError('Fusion did not take the post you picked.')
    folder = folder_for(W.is_camplete(label, nc.postConfiguration.description))
    os.makedirs(folder, exist_ok=True)
    p = nc.parameters
    # Never to the Fusion hub: the program could be for an ITAR part.
    if not _set(p, 'nc_program_postToFusionTeam', False) and (local or p.itemByName('nc_program_postToFusionTeam')):
        raise RuntimeError('QuickStack could not make sure Fusion won\'t send the program to the cloud. Post it '
                           'by hand.')
    if not _set(p, 'nc_program_output_folder', folder.replace('\\', '/')):
        if os.path.normcase(os.path.normpath(p.itemByName('nc_program_output_folder').value.value)) != \
                os.path.normcase(os.path.normpath(folder)):
            raise RuntimeError('Fusion did not take the folder {}.'.format(folder))
    if number:
        _set(p, 'nc_program_name', number)
    comment = setup.parameters.itemByName('job_programComment')
    if comment is not None and str(comment.value.value).strip():
        _set(p, 'nc_program_comment', str(comment.value.value))
    if not _set(p, 'nc_program_filename', stem):
        raise RuntimeError('Fusion did not take the file name {}.'.format(stem))
    _set(p, 'nc_program_openInEditor', False)
    moved = W.set_aside(folder, stem)
    try:
        if not nc.postProcess(adsk.cam.NCProgramPostProcessOptions.create()):
            raise RuntimeError('Fusion could not post it. Post "{}" by hand under NC Programs to see why.'.format(name))
        for _ in range(50):                            # a server can take a moment to show the file
            files = W.posted(folder, stem)
            if files:
                break
            adsk.doEvents()
            time.sleep(0.1)
        if not files:
            raise RuntimeError('no program came out. Post "{}" by hand under NC Programs to see why.'.format(name))
    except Exception:
        W.put_back(moved)
        raise
    return folder, files


def _run(design, wo, path, plans, sheet):
    from . import fusion_setup, fusion_job
    app = _app()
    cam = fusion_setup._cam_product(app.activeDocument)
    done, bad = [], []
    trail.step('post: {} setup(s) into {}'.format(len(plans), path))
    try:
        design.attributes.add(ATTR, WO_ATTR, wo)
        local = fusion_job.stays_local(design)
    except Exception:
        local = True
    try:
        last = json.loads(design.attributes.itemByName(ATTR, 'posted').value)
    except Exception:
        last = {}
    for pl in plans:
        setup = fusion_setup.find_setup(cam, pl['setup'])
        if setup is None:
            bad.append('{}: the setup is gone.'.format(pl['setup']))
            continue
        wrong, good = not_ready(setup)                 # again: Manufacture has just been refreshed
        if wrong or not good:
            bad.append('{}: {}'.format(setup.name, _Controller._why(wrong)))
            continue
        jobs = [('QS ' + setup.name, pl['post'], pl['file'],
                 lambda camplete: W.gcode_folder(path, pl['machine']['name'], wo, camplete, setup.name))]
        if sheet:
            jobs.append(('QS {} tool list'.format(setup.name), sheet, pl['file'] + ' TOOL LIST',
                         lambda camplete: W.sheets_folder(path)))
        for name, post, stem, folder_for in jobs:
            try:
                folder, files = _post_one(cam, setup, name, post, pl['number'], stem, folder_for, local)
                trail.step('post: {} -> {}'.format(name, files))
                done.append('{}  →  {}'.format(', '.join(files), os.path.relpath(folder, path)))
            except Exception as ex:
                fusion_setup.clear_api_error(cam)
                trail.step('post: {} failed\n{}'.format(name, traceback.format_exc()))
                bad.append('{}: {}'.format(name[3:], ex))
                if name == jobs[0][0]:
                    break                              # no tool list for a program that isn't there
        last[setup.name] = {'machine': pl['machine']['id'], 'post': pl['post'], 'file': pl['file']}
    where = ''
    try:
        design.attributes.add(ATTR, 'posted', json.dumps(last))
        where = fusion_job._save(design, 'QuickStack: posted')
    except Exception as ex:
        where = '\n⚠ NOT SAVED: {}'.format(ex)
    text = []
    if bad:
        text.append('✖ NOT POSTED:\n' + '\n'.join(bad))
    if done:
        text.append('Posted to {}:\n{}'.format(path, '\n'.join(done)))
    _ui().messageBox('\n\n'.join(text) + '\n' + where, 'QuickStack: Post')


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            cmd = args.command
            say = None
            design = active_design()
            from . import fusion_setup
            cam = fusion_setup._cam_product(_app().activeDocument)
            if W.root(load_config()) is None:
                say = 'Turn on "A folder for each work order" in Settings > Where jobs are saved, and choose the folder.'
            elif design is None or design.attributes.itemByName(ATTR, 'job') is None:
                say = 'Open a QuickStack job first (New Job, then Orient Part).'
            elif cam is None or not any(s.allOperations.count for s in cam.setups):
                say = 'This job has no toolpaths yet.'
            if say:
                cmd.commandInputs.addTextBoxCommandInput('err', '', say, 3, True)
                cmd.isOKButtonVisible = False
                return
            ctl = _Controller(cmd, design, cam)
            ctl.build()

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack')

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        with fusion_setup.executing():
                            ctl.execute()
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack')

            hs = [Changed(), Execute()]
            cmd.inputChanged.add(hs[0])
            cmd.execute.add(hs[1])
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Post', 'Post the job\'s setups into its work order folder, sorted by machine.',
        os.path.join(resources, 'post'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
