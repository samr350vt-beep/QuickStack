"""Bring a stack into a job from its ready-made file, and make or update those files.

The file is inserted and then only the file itself is unlinked. What's inside stays linked to the plate's, vise's
and jaws' own files, so the job ends up just as if each piece had been inserted by itself, Get Latest included.
Soft jaws are in it as copies of their blank, marked with the blank's version.
Anything not right (no file yet, a fixture changed since, other pieces inside): the pieces are inserted one by one
as always, and the file is made or updated after the command has closed."""

import json
import os
import threading
import time
import types

import adsk.core
import adsk.fusion

from . import ready, trail

EVENT_ID = 'QuickStack_ReadyStacks'
COPY_ATTR = 'copy_of'           # on a soft jaw's component: which blank, and its version
EVERY = 3.0                     # seconds between looks while a dialog is open or setups are still being made
SOON = 0.5                      # between files looked up ahead
_handlers = []
_timer = [None]
_files = {}                     # {file id: its DataFile}: looking one up online takes a quarter second
_warm = []                      # ids of files to look up ahead of time, one at a time, while nothing is going on
_queued = {}                    # {signature: (plan, copies)} to make or update
_failed = set()                 # didn't work this time: not tried again until Fusion or QuickStack restarts


def _state_path():
    from .fusion_register import CONFIG_DIR
    return os.path.join(CONFIG_DIR, 'ready-stacks.json')


def _state():
    try:
        with open(_state_path(), 'r', encoding='utf-8') as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(sig, record):
    from .library import atomic_write_json
    state = _state()
    if record is None:
        state.pop(sig, None)
    else:
        state[sig] = record
    atomic_write_json(_state_path(), state)


def _cfg():
    from .fusion_register import load_config
    return load_config()


def _pieces(comp):
    return list(comp.occurrences)


def _copy_of(native):
    """(blank's urn, its version when it was copied) of a soft jaw in a stack file, else (None, None)."""
    a = native.component.attributes.itemByName(_attr(), COPY_ATTR)
    try:
        got = json.loads(a.value)
        return got['urn'], got['version']
    except (AttributeError, KeyError, TypeError, ValueError):
        return None, None


def _attr():
    from .fusion_stack import ATTR
    return ATTR


def _urns(natives):
    return [n.documentReference.dataFile.id if n.isReferencedComponent else _copy_of(n)[0] for n in natives]


def _is_old(native, versions):
    """Has this piece's own file changed since? versions: {blank's urn: its version now}."""
    if native.isReferencedComponent:
        return native.documentReference.isOutOfDate
    urn, version = _copy_of(native)
    return version is None or version != versions.get(urn)


def _versions(plan, copies):
    """Looked up new every time: a copy can't tell by itself that its blank has changed."""
    from .fusion_stack import _find_file
    return {urn: _find_file(urn, label).versionNumber for urn, label, _ in ready.counts(plan) if urn in copies}


def _copy_in(design, comp, urn, label, df):
    """A soft jaw blank copied into a stack file, just as a Build does it."""
    from . import fusion_stack as S
    native = S._insert_copy(design, types.SimpleNamespace(component=comp), urn, label, df)
    native.component.attributes.add(S.ATTR, COPY_ATTR, json.dumps({'urn': urn, 'version': df.versionNumber}))


def bring_in(design, key, plan, copies=()):
    """{role: piece, in the job} from the ready-made file of plan [(role, urn, label)], in its Workholding group.
    copies: the urns that come in as copies (soft jaws).
    None, with nothing left behind, when the pieces have to be inserted one by one."""
    from . import fusion_fixcache, fusion_stack as S
    from .fusion_job import stays_local
    if not ready.worth_it(plan) or not ready.on(_cfg()) or fusion_fixcache.offline() or stays_local(design):
        return None
    if S._group(design, create=False, key=key) is not None:
        return None
    sig, occ = ready.signature(plan, copies), None
    record = _state().get(sig)
    if not record or record.get('folder') != _cfg()[ready.FOLDER]:
        return _later(plan, sig, copies)
    try:
        versions = _versions(plan, copies)
        # Kept from last time: what's inside is checked below, however old the file is.
        df = _files.get(record['id']) or adsk.core.Application.get().data.findFileById(record['id'])
        if df is None:
            _keep(sig, None)
            return _later(plan, sig, copies)
        trail.step('stack {}: inserting the ready-made {}'.format(key, record.get('name')))
        occ = design.rootComponent.occurrences.addByInsert(df, adsk.core.Matrix3D.create(), True)
        if occ.breakLink() is False or occ.isReferencedComponent:
            raise RuntimeError('its link was not broken')
        natives = _pieces(occ.component)
        where = ready.assign(plan, _urns(natives))
        if where is None:
            _keep(sig, None)
            raise RuntimeError('it holds other pieces')
        old = [n.component.name for n in natives if _is_old(n, versions)]
        if old:
            raise RuntimeError('changed since: ' + ', '.join(sorted(set(old))))
        occ.component.name = S.GROUP_NAMES[key]
        occ.attributes.add(S.ATTR, S.GROUP_ATTR, key)
        occ.isGrounded = True
        out = {}
        for role, urn, _ in plan:
            n = natives[where[role]]
            n.attributes.add(S.ATTR, S.ROLE_ATTR, role)
            n.attributes.add(S.ATTR, S.URN_ATTR, urn)
            out[role] = n.createForAssemblyContext(occ)
        _files[record['id']] = df
        trail.step('stack {}: {} pieces came in with it'.format(key, len(out)))
        return out
    except Exception as ex:
        trail.step('stack {}: ready-made file not used ({})'.format(key, ex))
        from .fusion_setup import clear_api_error
        clear_api_error()
        _files.clear()
        if occ is not None and occ.isValid:
            occ.deleteMe()                             # raises when it can't: never two stacks in a job
        return _later(plan, sig, copies)


def _later(plan, sig, copies=()):
    """Make or update the file once the command has closed."""
    if sig not in _queued and sig not in _failed:
        _queued[sig] = (list(plan), frozenset(copies))
        _again()
    return None


def _again(wait=EVERY):
    def go():
        _timer[0] = None
        try:
            adsk.core.Application.get().fireCustomEvent(EVENT_ID, '')
        except Exception:
            pass
    if _timer[0] is None:
        _timer[0] = threading.Timer(wait, go)
        _timer[0].daemon = True
        _timer[0].start()


class _Ready(adsk.core.CustomEventHandler):
    """One file each time, when nothing else is going on."""
    def notify(self, args):
        try:
            from .fusion_setup import _queued as setups_queued
            app = adsk.core.Application.get()
            if not _queued and not _warm:
                return
            if _warm:                                  # only reads, so a dialog can be open: that's when it helps
                _look_up(_warm.pop(0))
                return _again(SOON if _warm else EVERY) if _warm or _queued else None
            if (app.userInterface.activeCommand or 'SelectCommand') != 'SelectCommand' or setups_queued():
                return _again()
            sig = next(iter(_queued))
            _make(_queued[sig][0], sig, _queued[sig][1])
            if _queued or _warm:
                _again()
        except Exception as ex:
            _queued.clear()
            _warm.clear()
            trail.step('ready-made stack: stopped ({})'.format(ex))


def _look_up(fid):
    """Ahead of the Build that needs it."""
    if fid not in _files and ready.on(_cfg()):
        df = adsk.core.Application.get().data.findFileById(fid)
        if df is not None:
            _files[fid] = df


def start():
    app = adsk.core.Application.get()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    h = _Ready()
    app.registerCustomEvent(EVENT_ID).add(h)
    _handlers.append(h)
    cfg = _cfg()
    _warm[:] = [v['id'] for v in _state().values() if ready.on(cfg) and v.get('folder') == cfg[ready.FOLDER]]
    if _warm:
        _again(SOON)


def stop():
    if _timer[0] is not None:
        _timer[0].cancel()
        _timer[0] = None
    _queued.clear()
    _warm.clear()
    try:
        adsk.core.Application.get().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()


def _make(plan, sig, copies=()):
    app = adsk.core.Application.get()
    keep = app.activeDocument
    try:
        cfg = _cfg()
        if not ready.on(cfg):                          # looked at again: it may have been turned off since
            return
        record = _state().get(sig)
        if record and record.get('folder') == cfg[ready.FOLDER] and _update(app, record, plan, copies):
            return
        _create(app, plan, sig, cfg[ready.FOLDER], copies)
    except Exception as ex:
        _failed.add(sig)
        trail.step('ready-made stack: not made ({})'.format(ex))
    finally:
        _queued.pop(sig, None)
        if sig in _state():
            _warm.append(_state()[sig]['id'])
        try:
            if app.activeDocument != keep:
                keep.activate()
        except Exception:
            pass


def _update(app, record, plan, copies=()):
    """Bring the fixtures in a stack file up to date. False when the file is gone."""
    from .fusion_stack import _COPY_CACHE, _find_file, open_document
    df = app.data.findFileById(record['id'])
    if df is None:
        return False
    trail.step('ready-made stack: updating {}'.format(record.get('name')))
    _files.clear()
    doc, ours = open_document(app, df)
    if not ours:
        raise RuntimeError('it is open')               # maybe with changes of the user's own
    try:
        old = [r for r in doc.documentReferences if r.isOutOfDate]
        for r in old:
            r.getLatestVersion()
        if copies:
            _COPY_CACHE.clear()
            design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
            versions, labels = _versions(plan, copies), {urn: label for _, urn, label in plan}
            for n in _pieces(design.rootComponent):
                urn = None if n.isReferencedComponent else _copy_of(n)[0]
                if urn in versions and _is_old(n, versions):
                    n.deleteMe()
                    _copy_in(design, design.rootComponent, urn, labels[urn], _find_file(urn, labels[urn]))
                    old.append(urn)
        if old and doc.save('QuickStack: fixtures updated') is False:
            raise RuntimeError('it could not be saved')
        trail.step('ready-made stack: {} fixtures updated'.format(len(old)))
    finally:
        doc.close(False)
    return True


def _create(app, plan, sig, fid, copies=()):
    from .fusion_stack import _COPY_CACHE, _find_file
    folder = app.data.findFolderById(fid)
    if folder is None:
        raise RuntimeError('the folder chosen in Settings could not be opened')
    name = ready.file_name(plan)
    trail.step('ready-made stack: making {}'.format(name))
    _COPY_CACHE.clear()
    files = [(_find_file(urn, label), urn, label, n) for urn, label, n in ready.counts(plan)]
    doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    try:
        design = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        occs = design.rootComponent.occurrences
        for df, urn, label, n in files:
            if urn in copies:
                for _ in range(n):                     # each its own: Soft Jaws cuts them separately
                    _copy_in(design, design.rootComponent, urn, label, df)
                continue
            first = occs.addByInsert(df, adsk.core.Matrix3D.create(), True)
            for _ in range(n - 1):
                occs.addExistingComponent(first.component, adsk.core.Matrix3D.create())
        if doc.saveAs(name, folder, 'Made by QuickStack', '') is False:
            raise RuntimeError('it could not be saved')
        t = time.monotonic()
        while not doc.dataFile.isComplete and time.monotonic() - t < 20:       # still uploading
            adsk.doEvents()
            time.sleep(0.05)
        _keep(sig, {'id': doc.dataFile.id, 'name': name, 'folder': fid})
        trail.step('ready-made stack: saved')
    finally:
        doc.close(False)
