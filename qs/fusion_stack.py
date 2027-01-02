"""Insert a stack into a job and joint every piece to its computed position.

Each piece (plate, vise, jaws, stock) gets a target joint origin in the job's root at the world
frame xform.layout() computed, and a rigid joint from its own FM_ origin to that target. Joints
are timeline features, so the positions stick (moving occurrences directly did not).
"""

import adsk.core
import adsk.fusion

from . import moves
from . import names as nm
from . import ops as qo
from . import softjaw as SJ
from . import xform as X
from . import trail
from .fusion_job import (ATTR, STOCK_NAME, _recompute, _health, _unground, _fmt_matrix,
                         _seat_origin, _top_occ)

ROLE_ATTR = 'stack_role'
URN_ATTR = 'stack_urn'          # which library file a placed piece came from
GROUP_ATTR = 'workholding_group'
GROUP_NAME = 'Workholding'
GROUP_NAMES = dict({'op1': 'Workholding', 'prep': 'Workholding Prep'},
                   **{k: 'Workholding Op{}'.format(k[2:]) for k in qo.all_later_keys()})
KEYS = ('op1', 'prep') + tuple(qo.all_later_keys())


def _tname(key, role):
    return TARGET + role if key == 'op1' else '{}{}:{}'.format(TARGET, key, role)


def _jname(key, role):
    return JOINT + role if key == 'op1' else '{}{}:{}'.format(JOINT, key, role)


def _belongs(name, prefix, key):
    """Is a QS target/joint name part of this setup's stack? OP 1 names carry no key."""
    if not name.startswith(prefix):
        return False
    rest = name[len(prefix):]
    if key == 'op1':
        return not any(rest.startswith(k + ':') for k in KEYS if k != 'op1')
    return rest.startswith(key + ':')
TARGET = 'QS target '
JOINT = 'QS stack '


def _m4(mx):
    return [[mx.getCell(r, c) for c in range(4)] for r in range(4)]


def frames_of(occ):
    """{name: 4x4 frame in the occurrence's own file coordinates} for its joint origins."""
    out = {}
    for jo in occ.component.jointOrigins:
        try:
            out[jo.name] = _m4(jo.transform)
        except Exception:
            pass
    return out


def _group(design, create=True, key='op1'):
    """A setup's Workholding component (one lightbulb per setup's stack)."""
    root = design.rootComponent
    for occ in root.occurrences:
        a = occ.attributes.itemByName(ATTR, GROUP_ATTR)
        if a and (a.value == key or (key == 'op1' and a.value == '1')):
            return occ
    if not create:
        return None
    occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    occ.component.name = GROUP_NAMES[key]
    occ.attributes.add(ATTR, GROUP_ATTR, key)
    occ.isGrounded = True
    return occ


def show_first(design, new):
    """Of the stacks just added or swapped (their op keys), leave only the first op's showing: Prep's or OP 1's
    in a new job, OP 2's when only that one was swapped. Returns that op's key, or None when no stack is new."""
    groups = {k: _group(design, create=False, key=k) for k in GROUP_NAMES}
    groups = {k: g for k, g in groups.items() if g is not None}
    first = next((k for k in ['prep', 'op1'] + list(qo.all_later_keys()) if k in groups and k in new), None)
    if first is None:
        return None
    for k, g in groups.items():
        g.isLightBulbOn = k == first
    return first


def show_op(design, key, only=False):
    """Show this op's stack (a Build may have hidden it: jaws that don't show aren't taken into a setup).
    only: hide the other ops' stacks."""
    for k in GROUP_NAMES:
        g = _group(design, create=False, key=k)
        if g is not None and (k == key or only):
            g.isLightBulbOn = k == key


def retired(design, key=''):
    """The old stacks (of this setup, or of all) taken out of use by retire_stack and still in the job."""
    out = []
    for occ in design.rootComponent.occurrences:
        a = occ.attributes.itemByName(ATTR, GROUP_ATTR)
        if a and '_old' in a.value and a.value.startswith(key):
            out.append(occ)
    return out


def has_retired(design, key):
    return bool(retired(design, key + '_old'))


def workholding_occurrences(design, key='op1'):
    """What a setup should treat as fixtures: its Workholding group (or, for OP 1 in jobs made
    before the group existed, the stack pieces at the top level)."""
    g = _group(design, create=False, key=key)
    if g is not None:
        return [g]
    if key != 'op1':
        return []
    return [o for o in design.rootComponent.occurrences if o.attributes.itemByName(ATTR, ROLE_ATTR)]


def remove_stack(design, key=None):
    """Remove one setup's stack (key), or every stack (key None)."""
    keys = KEYS if key is None else (key,)
    trail.step('stack: removing {}'.format(', '.join(keys)))
    root = design.rootComponent
    from . import fusion_move
    for k in keys:
        if fusion_move._joint_of(design, k) is not None:
            fusion_move._drop(design, k)
        for j in list(root.joints):
            if _belongs(j.name, JOINT, k):
                j.deleteMe()
        g = _group(design, create=False, key=k)
        if g is not None:
            g.deleteMe()
        if k == 'op1':
            for occ in list(root.occurrences):       # stack pieces from before the group existed
                if occ.attributes.itemByName(ATTR, ROLE_ATTR):
                    occ.deleteMe()
        for jo in list(root.jointOrigins):
            if _belongs(jo.name, TARGET, k):
                jo.deleteMe()
        for sk in list(root.sketches):
            if _belongs(sk.name, TARGET, k):
                sk.deleteMe()


_COPY_CACHE = {}


def forget_copies():
    """Free the fixture copies kept in memory."""
    _COPY_CACHE.clear()


def _find_file(urn, label):
    """The library file for a fixture, with a plain reason when Fusion can't find it."""
    data = adsk.core.Application.get().data
    try:
        df = data.findFileById(urn)
    except Exception:
        df = None
    if df is not None:
        return df
    try:
        here = data.activeHub.name
    except Exception:
        here = '?'
    # Not in the active hub: look in the other hubs so the message can say where it is.
    found = None
    try:
        keep = data.activeHub
        for k in range(data.dataHubs.count):
            hub = data.dataHubs.item(k)
            if hub.id == keep.id:
                continue
            try:
                data.activeHub = hub
                if data.findFileById(urn) is not None:
                    found = hub.name
                    break
            except Exception:
                pass
        data.activeHub = keep
    except Exception:
        pass
    if found:
        raise RuntimeError('"{}" is in the hub "{}", but Fusion\'s active hub is "{}". Switch to that hub '
                           '(top of the Data Panel) and run Build Job again.'.format(label, found, here))
    raise RuntimeError('Fusion can\'t find the file for "{}" in any of your hubs (active hub: "{}"). It may have '
                       'been moved, deleted or not shared with you. Open the fixture and run Register '
                       'on it again.'.format(label, here))


def _fixture_copy(urn, label, df=None):
    """(bodies [(name, temp body)], joint origins {name: frame}) of a library file: from this
    computer's offline copy when it's current (or Fusion is offline), else by opening the file in
    the background (which also refreshes the offline copy). Cached for the current build."""
    if urn in _COPY_CACHE:
        return _COPY_CACHE[urn]
    from . import fusion_fixcache as fc
    if df is None or fc.is_current(urn, df):
        got = fc.load(urn)
        if got is not None:
            trail.step('stack: {} from the offline copy'.format(label))
            _COPY_CACHE[urn] = got
            return got
        if df is None:
            raise RuntimeError(_not_saved([label]))
    app = adsk.core.Application.get()
    keep = app.activeDocument
    src, ours = open_document(app, df)
    trail.step('stack: {} {} to copy it'.format('opened' if ours else 'using the already open', label))
    try:
        d = adsk.fusion.Design.cast(src.products.itemByProductType('DesignProductType'))
        bodies, frames = fc.snapshot(d.rootComponent)
    finally:
        if ours:                       # never close a document the user had open (unsaved edits)
            src.close(False)
        try:
            keep.activate()
        except Exception:
            pass
    fc.save(urn, label, df, bodies, frames)
    _COPY_CACHE[urn] = (bodies, frames)
    return bodies, frames


def open_document(app, df):
    """(document, opened_here). Reuses the document if the user already has this file open, so
    closing ours can never throw away their unsaved edits."""
    for k in range(app.documents.count):
        doc = app.documents.item(k)
        try:
            if doc.dataFile is not None and doc.dataFile.id == df.id:
                return doc, False
        except Exception:
            continue
    return app.documents.open(df, False), True


def _not_saved(labels):
    one = len(labels) == 1
    return ('{} {} saved on this computer for offline use, and Fusion can\'t reach {} right now.\n'
            'Go online once, open Settings > Advanced, tick Save fixtures for offline and click OK.'.format(
                ', '.join('"{}"'.format(x) for x in labels), 'isn\'t' if one else 'aren\'t',
                'it' if one else 'them'))


def stack_problem(lib, stack):
    """Why this stack can't be placed right now, naming every fixture that can't be had, or None.
    Changes nothing: ask it BEFORE taking the old stack out, so the job isn't left with neither."""
    from . import fusion_fixcache as fc
    files, gone = lib.stack_files(stack)
    lines = ['The stack\'s {} no longer in the library.'.format(
        what + (' are' if what == 'jaws' else ' is')) for what in gone]
    missing = [(urn, name) for urn, name in files if not fc.has_copy(urn)]
    if missing and fc.offline():
        lines.append(_not_saved([name for _, name in missing]))
    else:
        for urn, name in missing:             # a fixture with a copy here can always be placed
            try:
                _find_file(urn, name)
            except RuntimeError as ex:
                lines.append(str(ex))
    if lines:
        trail.step('stack "{}" can\'t be placed: {}'.format(stack.get('name'), ' / '.join(lines)))
    return '\n'.join(lines) or None


def _insert_copy(design, group, urn, label, df=None):
    """A local component holding a copy of the fixture's bodies and its FM_ joint origins."""
    bodies, frames = _fixture_copy(urn, label, df)
    native = group.component.occurrences.addNewComponent(adsk.core.Matrix3D.create())
    comp = native.component
    comp.name = label
    tbm = adsk.fusion.TemporaryBRepManager.get()
    bf = comp.features.baseFeatures.add()
    bf.startEdit()
    for name, tb in bodies:
        nb = comp.bRepBodies.add(tbm.copy(tb), bf)
        try:
            nb.name = name
        except Exception:
            pass
    bf.finishEdit()
    for name, f in frames.items():
        jo, err = _seat_origin(comp, X.origin(f), X.axis(f, 0), X.axis(f, 2),
                               sketch_name='QS copy ' + name, jo_name=name)
        if jo is None:
            raise RuntimeError('{}: could not copy {} ({})'.format(label, name, err))
    for sk in comp.sketches:
        sk.isVisible = False
    return native


def add_uncut(comp, copies):
    """Put these (temporary bodies, in the jaw's own coordinates) in a soft jaw's component as its hidden
    uncut copy: the stock for cutting the jaws. All or nothing: one that isn't named and hidden would be taken
    for a jaw."""
    had = list(comp.bRepBodies)
    bf = comp.features.baseFeatures.add()
    bf.startEdit()
    try:
        for tb in copies:
            comp.bRepBodies.add(tb, bf)
    finally:
        bf.finishEdit()
    bf.name = SJ.UNCUT_FEATURE
    # Named after the edit: with Manufacture open, a name given during it is lost (checked in Fusion).
    new = [b for b in comp.bRepBodies if not any(b == h for h in had)]
    ok = len(new) == len(copies)
    for b in new if ok else ():
        b.name = SJ.UNCUT_BODY
        b.isLightBulbOn = False
        ok = ok and SJ.is_uncut(b.name) and not b.isLightBulbOn
    if not ok:
        bf.deleteMe()
        raise RuntimeError('the uncut copy of {} could not be named and hidden'.format(comp.name))


def uncut_bodies(occ):
    """The uncut copy in a soft jaw's occurrence ([] in a job from before QuickStack kept one)."""
    return [b for b in occ.bRepBodies if SJ.is_uncut(b.name)]


def split_jaw(bodies):
    """A soft jaw's bodies as (the jaw itself, the bolts and pins modelled with it), without its uncut copy."""
    bodies = [b for b in bodies if b.isSolid and not SJ.is_uncut(b.name)]
    jaw = SJ.jaw_parts([b.volume for b in bodies])
    return [bodies[k] for k in jaw], [b for k, b in enumerate(bodies) if k not in jaw]


def _insert_local(design, group, df, urn, label):
    """Fixture made local to the job: a copy of its bodies and FM_ origins (from this computer's
    offline copy when current). Falls back to insert + break link."""
    try:
        return _insert_copy(design, group, urn, label, df)
    except Exception as ex:
        first = ex
    try:
        trail.step('stack: inserting {} and breaking the link'.format(label))
        native = group.component.occurrences.addByInsert(df, adsk.core.Matrix3D.create(), True)
        ok = native.breakLink()
        if ok is not False and native.isValid and not native.isReferencedComponent:
            return native
        try:
            native.deleteMe()
        except Exception:
            pass
        raise RuntimeError('link not broken')
    except Exception as ex:
        raise RuntimeError('Could not bring {} into the job.\nCopy: {}\nInsert + break link: {}'.format(
            label, first, ex))


def _insert(design, urn, role, label, key='op1', copy=False, like=None):
    """like: a piece of this stack from the same file. It's used again instead of reading the file again."""
    trail.step('stack {}: inserting {} ({})'.format(key, role, label))
    from .fusion_job import stays_local
    group = _group(design, key=key)
    if like is not None:
        native = group.component.occurrences.addExistingComponent(like.component, adsk.core.Matrix3D.create())
        native.attributes.add(ATTR, ROLE_ATTR, role)
        native.attributes.add(ATTR, URN_ATTR, urn)
        return native.createForAssemblyContext(group)
    from . import fusion_fixcache as fc
    df = None
    if not fc.offline() and not (copy and urn in _COPY_CACHE):     # a second soft jaw: read a moment ago
        try:
            df = _find_file(urn, label)
        except RuntimeError:
            if fc.meta(urn) is None:
                raise
    if df is None or copy:
        # Offline (or the file can't be reached, or a preview): a copy, never a link.
        native = _insert_copy(design, group, urn, label, df)
        native.attributes.add(ATTR, ROLE_ATTR, role)
        native.attributes.add(ATTR, URN_ATTR, urn)
        return native.createForAssemblyContext(group)
    if stays_local(design):
        native = _insert_local(design, group, df, urn, label)
        native.attributes.add(ATTR, ROLE_ATTR, role)
        native.attributes.add(ATTR, URN_ATTR, urn)
        return native.createForAssemblyContext(group)
    native = group.component.occurrences.addByInsert(df, adsk.core.Matrix3D.create(), True)
    native.attributes.add(ATTR, ROLE_ATTR, role)
    native.attributes.add(ATTR, URN_ATTR, urn)
    return native.createForAssemblyContext(group)   # root-context proxy, for joints and transforms


def _target(design, role, world, key='op1'):
    root = design.rootComponent
    jo, err = _seat_origin(root, X.origin(world), X.axis(world, 0), X.axis(world, 2),
                           sketch_name=_tname(key, role), jo_name=_tname(key, role))
    if jo is None:
        raise RuntimeError('Target for {}: {}'.format(role, err))
    return jo


def _inside(occ):
    """[(name, where it sits inside occ)] for every component in occ, at any level."""
    home, out, todo = X.inv(_m4(occ.transform2)), [], list(occ.childOccurrences)
    while todo:
        o = todo.pop(0)
        out.append((o.name, X.mul(home, _m4(o.transform2))))
        todo.extend(o.childOccurrences)
    return out


def _left_behind(before, after):
    """Names of the components that did not move along with the piece they are in."""
    return [name for (name, a), (_, b) in zip(before, after) if not X.close(a, b, 1e-3)]


def _joint(design, role, occ, fm_name, target, want, key='op1'):
    """Rigid joint occ.fm_name -> target, trying flip/angle until occ lands at `want`."""
    trail.step('stack: jointing {} on {}'.format(role, fm_name))
    root = design.rootComponent
    jos = list(occ.component.jointOrigins)
    hit = nm.find([j.name for j in jos], fm_name)   # same lookup as the layout: any capitalization
    native = next((j for j in jos if j.name == hit), None) if hit else None
    if native is None:
        raise RuntimeError('{} has no joint origin {}.'.format(occ.name, fm_name))
    one = native.createForAssemblyContext(occ)
    inside = _inside(occ)
    _unground(occ)
    tried = []
    for flip in (False, True):
        for ang in (0, 180, 90, 270):
            ji = root.joints.createInput(one, target)
            ji.setAsRigidJointMotion()
            ji.isFlipped = flip
            ji.angle = adsk.core.ValueInput.createByString('{} deg'.format(ang))
            try:
                joint = root.joints.add(ji)
            except Exception as ex:
                tried.append('flip={} angle={} failed: {}'.format(flip, ang, ex))
                continue
            _recompute(design)
            got = _m4(occ.transform2)
            if X.close(got, want, 1e-3):
                joint.name = _jname(key, role)
                left = _left_behind(inside, _inside(occ))
                if left:
                    raise RuntimeError(
                        '{} is not in place: {} stayed behind when it moved.\nOpen the fixture\'s file, '
                        'right-click each one in the browser and choose Ground to Parent, then save it and '
                        'Build again.'.format(occ.component.name, ', '.join(left)))
                return
            tried.append('flip={} angle={} [{}]'.format(flip, ang, _health(joint)))
            joint.deleteMe()
            _recompute(design)
            if 'conflict' in tried[-1].lower():
                break
        else:
            continue
        break
    raise RuntimeError('{}: no joint setting put it in place.\n  '.format(role) + '\n  '.join(tried[:4]))


def _put(design, key, px, want):
    """Ground each piece where it belongs. px: {role: occurrence, in the job}; want: {role: 4x4}. The joints that
    let parameters move them come after (fusion_move)."""
    inside = {role: _inside(px[role]) for role in want}
    # All of them free before any is moved: freeing one (the stock) can make Fusion forget the moves of the others
    # that aren't captured yet, and put them back at their file origin.
    for role in want:
        _unground(px[role])
    for role, m4 in want.items():
        m = adsk.core.Matrix3D.create()
        m.setWithArray([v for row in m4 for v in row])
        occ = px[role]                                # root-context proxy: its transform is in job space
        occ.transform2 = m
        try:
            occ.isGrounded = True
        except Exception:
            pass
    _capture(design)
    check = _check_moved([px[r] for r in want], list(want.values()))
    trail.step('stack {}: pieces in place; check: {}'.format(key, check))
    if check != 'ok':
        raise RuntimeError('the pieces did not stay put ({})'.format(check))
    for role in want:
        left = _left_behind(inside[role], _inside(px[role]))
        if left:
            raise RuntimeError(
                '{} is not in place: {} stayed behind when it moved.\nOpen the fixture\'s file, right-click each '
                'one in the browser and choose Ground to Parent, then save it and Build again.'.format(
                    px[role].component.name, ', '.join(left)))


def _plan(lib, stack, holder, jaw, plate, riser, adapter):
    """[(role, urn, label)]: every piece of a stack, in the order they come in."""
    out, two = [], bool(stack.get('plate2'))

    def add(role, item):
        out.append((role, item['urn'], item['name']))
    if adapter:
        add('adapter', adapter)
    if plate:
        add('plate', plate)
    if riser:
        add('riser', riser)
        if two:
            add('riser_b', riser)
    add('holder', holder)
    for role in nm.jaw_roles(holder, stack):
        add(role, jaw)
    carriage = lib.item(holder.get('carriage')) if holder.get('carriage') else None
    for role in nm.carriage_roles(holder, stack) if carriage is not None else []:
        add(role, carriage)
        if two:
            add(role + '_b', carriage)
    if two:
        add('holder_b', holder)
        add('jaw1_b', jaw)
        add('jaw2_b', jaw)
    return out


def place_stack(design, lib, stack, stock_w, drop=0.0, key='op1', held=None, preview=False):
    """Insert and position the stack. Returns a short summary; raises on failure.
    preview: no Stock to joint (Show in 3D); fixtures are copied, and a marker shows where the
    stock's bottom centre would sit."""
    holder = lib.item(stack['fixture'])
    if holder is None:
        raise RuntimeError('The stack\'s vise/fixture is no longer in the library.')
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    jaw = lib.item(stack['jaws']['urn']) if stack.get('jaws') else None
    if holder['kind'] in nm.JAWED and jaw is None:
        raise RuntimeError('The stack\'s jaws are no longer in the library.')

    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    if stack.get('riser') and riser is None:
        raise RuntimeError('The stack\'s riser is no longer in the library.')
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    if stack.get('adapter') and adapter is None:
        raise RuntimeError('The stack\'s adapter plate is no longer in the library.')

    remove_stack(design, key)
    _COPY_CACHE.clear()          # copies always come from the current library files
    occs, first = {}, {}
    soft = jaw is not None and jaw.get('kind') == nm.SOFT_JAW

    def ins(urn, role, label):
        # Soft jaws always come in as copies (bodies in their own base feature), so Soft Jaws can
        # re-cut the same body in place; linked jaws can't be, and replacing them breaks setups.
        own = soft and role.startswith('jaw')          # each soft jaw is cut on its own
        occ = _insert(design, urn, role, label, key, copy=preview or own, like=None if own else first.get(urn))
        first.setdefault(urn, occ)
        return occ
    plan = _plan(lib, stack, holder, jaw, plate, riser, adapter)
    if not preview:
        from . import fusion_ready
        occs.update(fusion_ready.bring_in(design, key, plan, {jaw['urn']} if soft else ()) or {})
    for role, urn, label in plan:
        if role not in occs:
            occs[role] = ins(urn, role, label)

    res = X.layout_stack(stack, frames_of(occs['plate']) if plate else None, holder,
                   frames_of(occs['holder']), jaw, frames_of(occs['jaw1']) if jaw else None,
                   stock_w, drop, frames_of(occs['riser']) if riser else None,
                   frames_of(occs['carriage2']) if 'carriage2' in occs else None,
                   frames_of(occs['adapter']) if adapter else None)
    if held is not None:
        res = X.place_held(res, held)     # Prep / OP 2: around the block or part where it already is

    if soft and key == 'op2' and not preview:          # the only stack Soft Jaws cuts
        tbm = adsk.fusion.TemporaryBRepManager.get()
        for occ in [o for role, o in occs.items() if role.startswith('jaw') and not uncut_bodies(o)]:
            comp = occ.component
            try:
                add_uncut(comp, [tbm.copy(b) for b in split_jaw(comp.bRepBodies)[0]])
            except Exception as ex:                    # Soft Jaws makes it then
                trail.step('stack: no uncut copy of {} ({})'.format(comp.name, ex))

    want = {role: res['occ'][role] for role in occs}
    if held is None and not preview:                   # OP 1: the stock, with the part in it
        occs['stock'], want['stock'] = _top_occ(design, STOCK_NAME), res['occ']['stock']
    _put(design, key, occs, want)
    if preview:
        jo = _target(design, 'stock', res['targets']['stock'][1])   # marker: stock bottom centre
        try:
            jo.name = 'Stock bottom center'
        except Exception:
            pass
    return res


def shift_stack(design, key, delta):
    """Move a setup's whole stack by `delta` (4x4, job coordinates) instead of rebuilding it: the
    same occurrences and bodies stay, so setups that use them as fixtures or models (and cut soft
    jaws) are untouched. Its joints and targets are removed and the pieces are grounded where
    they land. Returns True when moved."""
    group = _group(design, create=False, key=key)
    if group is None:
        return False
    trail.step('stack: moving {} with the part'.format(key))
    # Where each piece is NOW, read while its joint still holds it there: once the joints are gone
    # Fusion puts a piece back where it was inserted (its file origin), which scattered the stack.
    pieces = [n.createForAssemblyContext(group) for n in list(group.component.occurrences)]
    now = [_m4(o.transform2) for o in pieces]
    _drop_links(design, key)
    for occ in pieces:                                # all free before any moves (see _put)
        _unground(occ)
    for occ, cur in zip(pieces, now):                 # root-context proxies: Fusion only moves these
        m = adsk.core.Matrix3D.create()
        m.setWithArray([v for row in X.mul(delta, cur) for v in row])
        occ.transform2 = m
        try:
            occ.isGrounded = True
        except Exception:
            pass
    _capture(design)
    check = _check_moved(pieces, [X.mul(delta, c) for c in now])
    trail.step('stack: {} moved; check: {}'.format(key, check))
    if check != 'ok':
        raise RuntimeError('the moved pieces did not stay put ({})'.format(check))
    return True


def _capture(design):
    """Keep moved pieces where they were put: capture the position BEFORE anything recomputes,
    or Fusion drops the move and puts unjointed pieces back at their file origin."""
    try:
        if design.snapshots.hasPendingSnapshot:
            design.snapshots.add()
    except Exception as ex:
        trail.step('stack: position capture failed ({})'.format(ex))
    _recompute(design)


def _check_moved(occs, wanted):
    """'ok', or how far the worst piece is from where it should be (cm), after the recompute."""
    worst = 0.0
    for o, w in zip(occs, wanted):
        try:
            g = _m4(o.transform2)
            worst = max(worst, max(abs(g[r][c] - w[r][c]) for r in range(3) for c in range(4)))
        except Exception:
            return 'unreadable'
    return 'ok' if worst < 1e-3 else 'OFF by {:.4f} cm'.format(worst)


def _placed_urn(native):
    """The library URN a placed piece came from, recorded at insert (0.31.1+); None for pieces
    placed by older versions, which are then treated as before (kept and moved)."""
    a = native.attributes.itemByName(ATTR, URN_ATTR)
    return a.value if a else None


def pieces_match(design, lib, stack, key):
    """False when a placed piece came from a different library file than the stack now uses
    (the stack was edited, e.g. another vise): then it must be rebuilt, not moved."""
    group = _group(design, create=False, key=key)
    if group is None:
        return True
    holder = lib.item(stack.get('fixture')) or {}
    one = lambda part: (stack.get(part) or {}).get('urn')
    want = {'holder': stack.get('fixture'), 'adapter': one('adapter'), 'plate': one('plate'), 'riser': one('riser'),
            'riser_b': one('riser')}
    want.update({role: holder.get('carriage') for role in nm.carriage_roles(holder, stack)})
    want.update({role: one('jaws') for role in nm.jaw_roles(holder, stack)})
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        have = _placed_urn(native)
        if a and have and want.get(a.value) and have != want[a.value]:
            trail.step('stack {}: {} is a different file now, rebuilding'.format(key, a.value))
            return False
    return True


def placed_pieces(design, lib, stack, key='op1'):
    """{role: occurrence} of the stack already in the job, when its pieces can simply be moved
    (reposition_stack); None when the stack has to be built again from its library files."""
    group = _group(design, create=False, key=key)
    if group is None:
        return None
    holder = lib.item(stack['fixture'])
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    if holder is None or stack.get('plate2'):
        return None                                   # two-vise stacks: rebuild
    occs = {}
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        if a:
            occs[a.value] = native
    want_roles = {'holder'} | ({'plate'} if plate else set()) | ({'riser'} if riser else set()) \
        | ({'adapter'} if adapter else set())
    want_roles |= set(nm.jaw_roles(holder, stack))
    if lib.item(holder.get('carriage')) is not None:
        want_roles |= set(nm.carriage_roles(holder, stack))
    if set(occs) != want_roles:
        trail.step('stack {}: pieces differ ({} vs {}), rebuilding'.format(key, sorted(occs), sorted(want_roles)))
        return None
    # Same kinds of piece isn't enough: the stack may have been edited to use another vise / plate /
    # jaw. Any piece from a different file means rebuilding (the old stack is retired, not deleted).
    if not pieces_match(design, lib, stack, key):
        return None
    return occs


def _layout_placed(design, lib, stack, stock_w, drop, key, held):
    """(layout, {role: piece}, {role: piece in the job}) for the stack already in the job, moving nothing.
    None when the placed stack doesn't match."""
    occs = placed_pieces(design, lib, stack, key)
    if occs is None:
        return None
    group = _group(design, create=False, key=key)
    holder = lib.item(stack['fixture'])
    plate = lib.item(stack['plate']['urn']) if stack.get('plate') else None
    jaw = lib.item(stack['jaws']['urn']) if stack.get('jaws') else None
    riser = lib.item(stack['riser']['urn']) if stack.get('riser') else None
    adapter = lib.item(stack['adapter']['urn']) if stack.get('adapter') else None
    px = {r: o.createForAssemblyContext(group) for r, o in occs.items()}
    res = X.layout_stack(stack, frames_of(px['plate']) if plate else None, holder,
                         frames_of(px['holder']), jaw, frames_of(px['jaw1']) if jaw else None,
                         stock_w, drop, frames_of(px['riser']) if riser else None,
                         frames_of(px['carriage2']) if 'carriage2' in px else None,
                         frames_of(px['adapter']) if adapter else None)
    return (X.place_held(res, held) if held is not None else res), occs, px


def held_turn(design, lib, stack, stock_w, key, held):
    """3x3 turn of a placed Prep / later stack's machine axes into the job's, or None (two vises)."""
    got = _layout_placed(design, lib, stack, stock_w, 0.0, key, held)
    return [row[:3] for row in got[0]['base'][:3]] if got else None


def jaw_slides(design, lib, stack, stock_w, key):
    """How each jaw and carrier of the placed stack slides on its vise or chuck, for fusion_move:
    {'w': cm, 'soft': bool, 'slides': {role: (joint origin, start, per cm of opening, degrees)}}. None when the
    opening alone doesn't place them (no jaws, two vises, or a fixed jaw, where the stock moves too)."""
    holder = lib.item(stack.get('fixture')) or {}
    jaw = lib.item((stack.get('jaws') or {}).get('urn'))
    if jaw is None or stack.get('plate2') or (holder.get('kind') == nm.VISE and not holder.get('centering', True)):
        return None
    try:
        a, b = [_layout_placed(design, lib, stack, stock_w + more, 0.0, key, None) for more in (0.0, 1.0)]
        if a is None or b is None:
            return None
        center = frames_of(a[2]['holder'])
        center = center[nm.find(list(center), nm.CENTER)]
        def rel(res, role):                            # from where the piece ends up: its target leaves out Reversed
            fm = res['targets'][role][0]
            own = frames_of(a[2][role])
            return X.mul(X.inv(X.mul(res['occ']['holder'], center)),
                         X.mul(res['occ'][role], own[nm.find(list(own), fm)]))
        slides = {}
        for role in a[1]:
            if role.startswith(('jaw', 'carriage')):
                slides[role] = (a[0]['targets'][role][0],) + moves.slide(rel(a[0], role), rel(b[0], role), stock_w)
        return {'w': stock_w, 'soft': jaw.get('kind') == nm.SOFT_JAW, 'slides': slides}
    except Exception as ex:
        trail.step('parameters: {} jaws can\'t slide on a joint ({})'.format(key, ex))
        return None


def reposition_stack(design, lib, stack, stock_w, drop=0.0, key='op1', held=None):
    """Move an already placed stack's pieces to where place_stack would put them for this
    opening, keeping the very same occurrences and bodies (so setups using them stay valid).
    Returns the layout, or None when the placed stack doesn't match (then rebuild instead)."""
    got = _layout_placed(design, lib, stack, stock_w, drop, key, held)
    if got is None:
        return None
    res, occs, px = got
    from . import fusion_move
    if held is None:
        stock = _top_occ(design, STOCK_NAME)
        if stock is not None and 'stock' in res['occ'] and fusion_move.set_op1_jaws(
                design, px, res['occ'], jaw_slides(design, lib, stack, stock_w, key)):
            _unground(stock)
            m = adsk.core.Matrix3D.create()
            m.setWithArray([v for row in res['occ']['stock'] for v in row])
            stock.transform2 = m
            stock.isGrounded = True
            _capture(design)
            if _check_moved([stock], [res['occ']['stock']]) == 'ok':
                return res
    elif fusion_move.hinged(design, key):
        if fusion_move.adjust(design, key, {r: res['occ'][r] for r in occs}, [row[:3] for row in res['base'][:3]],
                              stack.get('shift'), jaw_slides(design, lib, stack, stock_w, key)):
            return res
        fusion_move.release(design, key)
    trail.step('stack {}: moving the placed pieces (no rebuild)'.format(key))
    _drop_links(design, key)
    if held is None:
        # OP 1: the stock rides in these jaws; its joint was just removed with the others.
        stock = _top_occ(design, STOCK_NAME)
        if stock is not None and 'stock' in res['occ']:
            occs['stock'] = stock
            px['stock'] = stock                       # already a root occurrence
    _put(design, key, px, {role: res['occ'][role] for role in occs})
    return res


def _drop_links(design, key):
    """Remove a setup's stack joints and target origins/sketches (op1's include the stock joint)."""
    root = design.rootComponent
    for j in list(root.allJoints):            # Fusion files the jaws' joints under the Workholding group
        if _belongs(j.name, JOINT, key):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if _belongs(jo.name, TARGET, key):
            jo.deleteMe()
    for sk in list(root.sketches):
        if _belongs(sk.name, TARGET, key):
            sk.deleteMe()


def retire_stack(design, key):
    """Take a stack out of use WITHOUT deleting its bodies: CAM setups may still point at them
    (Fusion often ignores requests to clear a setup's fixtures), and a setup pointing at deleted
    bodies takes Fusion down. The group is renamed '(old)', hidden and unlinked;
    fusion_setup.delete_old_stacks deletes it after the command, once no setup is on it. Returns True when something was retired."""
    from . import fusion_move
    fusion_move.release(design, key)
    group = _group(design, create=False, key=key)
    done = False
    # Keep every piece exactly where it is: once its joints are gone Fusion would put it back at
    # its file origin, and setups still using it as a fixture would see it there.
    pieces = []
    if group is not None:
        pieces += [n.createForAssemblyContext(group) for n in group.component.occurrences]
    if key == 'op1':
        pieces += [o for o in design.rootComponent.occurrences if o.attributes.itemByName(ATTR, ROLE_ATTR)]
    now = []
    for o in pieces:
        try:
            now.append(_m4(o.transform2))
        except Exception:
            now.append(None)
    _drop_links(design, key)
    for o, m4 in zip(pieces, now):
        if m4 is None:
            continue
        try:
            _unground(o)
            m = adsk.core.Matrix3D.create()
            m.setWithArray([v for row in m4 for v in row])
            o.transform2 = m
            o.isGrounded = True
        except Exception:
            pass
    if pieces:
        _capture(design)
    if group is not None:
        n = 1
        root = design.rootComponent
        taken = {o.attributes.itemByName(ATTR, GROUP_ATTR).value for o in root.occurrences
                 if o.attributes.itemByName(ATTR, GROUP_ATTR)}
        while '{}_old{}'.format(key, n) in taken:
            n += 1
        group.attributes.add(ATTR, GROUP_ATTR, '{}_old{}'.format(key, n))
        try:
            group.component.name = '{} (old {})'.format(GROUP_NAMES[key], n)
        except Exception:
            pass
        try:
            group.isLightBulbOn = False
        except Exception:
            pass
        done = True
    if key == 'op1':
        # Pieces from before the group existed sit at the top level: unmark and hide them.
        for occ in list(design.rootComponent.occurrences):
            a = occ.attributes.itemByName(ATTR, ROLE_ATTR)
            if a:
                a.deleteMe()
                try:
                    occ.isLightBulbOn = False
                except Exception:
                    pass
                done = True
    if done:
        trail.step('stack {}: old stack hidden until the setups are on the new one'.format(key))
    return done


def unjoint_stock(design):
    """Free the stock from the OP 1 stack and put it back at the origin, so it can be resized in
    place (the same body: setups using it stay valid). The stack places it again afterwards."""
    root = design.rootComponent
    for j in list(root.joints):
        if j.name == _jname('op1', 'stock'):
            j.deleteMe()
    for jo in list(root.jointOrigins):
        if jo.name == _tname('op1', 'stock'):
            jo.deleteMe()
    for sk in list(root.sketches):
        if sk.name == _tname('op1', 'stock'):
            sk.deleteMe()
    stock = _top_occ(design, STOCK_NAME)
    if stock is None:
        return
    _unground(stock)
    stock.transform2 = adsk.core.Matrix3D.create()
    try:
        stock.isGrounded = True
    except Exception:
        pass
    _capture(design)


def jaws_are_copies(design, key):
    """Are this stack's jaws separate copies (each its own component, bodies in a base feature)?
    Only those can be re-cut in place by Soft Jaws."""
    group = _group(design, create=False, key=key)
    if group is None:
        return False
    comps = []
    for native in group.component.occurrences:
        a = native.attributes.itemByName(ATTR, ROLE_ATTR)
        if not (a and a.value.startswith('jaw')):
            continue
        comp = native.component
        comps.append(comp.entityToken)
        bodies = list(comp.bRepBodies)
        in_bf = set()
        for bf in comp.features.baseFeatures:
            try:
                in_bf |= {b.entityToken for b in bf.bodies}
            except Exception:
                pass
        if not bodies or not any(b.entityToken in in_bf for b in bodies):
            return False
    return len(comps) >= 1 and len(set(comps)) == len(comps)
