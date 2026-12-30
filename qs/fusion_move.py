"""Hang each op on one joint whose X, Y and Z offsets are parameters of the job (see moves).

A stack's jaws (and sliding carriers) are each on a joint to their own vise or chuck, all on one parameter,
the opening. Build keeps Prep's and the later ops' joints and only changes their numbers (adjust). What numbers
can't do, it does the old way: the joints come out (release), the pieces are laid out and grounded, and link
puts the joints back."""

import json

import adsk.core

from . import moves
from . import names as nm
from . import ops as qo
from . import trail
from . import xform as X
from .library import saved_shift
from .fusion_job import ATTR, SEAT_JOINT, STOCK_NAME, _recompute, _top_occ, _unground, block_dims, has_loose_block, saved_prep_sizes

MOVE = 'move'                  # the role of a later stack's one joint: 'QS stack op2:move'
SLIDE = 'slide '              # a jaw's or carrier's joint to its vise / chuck: 'QS stack op2:slide jaw1'
RIGID = 'rigid'                # the rigid group that keeps its pieces together: 'QS stack op2:rigid'
KEYS = ('op1', 'prep') + tuple(qo.all_later_keys())


def _s():
    from . import fusion_stack
    return fusion_stack


def _joint_of(design, key):
    want = _s()._jname(key, 'stock' if key == 'op1' else MOVE)
    return next((j for j in design.rootComponent.joints if j.name == want), None)


def _offsets(joint):
    return joint.offsetX, joint.offsetY, joint.offset


def _names(design, key):
    """The parameters an op has. On a dovetail fixture OP 1 has no Z: the block sits on the fixture's top."""
    names = moves.param_names(key)
    return names[:2] if key == 'op1' and has_loose_block(design) else names


def _seat(design):
    return next((j for j in design.rootComponent.joints if j.name == SEAT_JOINT), None)


def follow(design, linked):
    """Which way later stacks follow OP 1 (moves.stack_terms)."""
    return ''.join(moves.AXES[:len(_names(design, 'op1'))]) if linked else False


def _linked(design, key):
    joint = _seat(design) if key == 'op1' and has_loose_block(design) else _joint_of(design, key)
    if joint is None:
        return False
    if key != 'op1':
        return True
    names = moves.param_names('op1')                   # OP 1 has this joint without parameters too
    try:
        return any(n in p.expression for p in _offsets(joint) for n in names)
    except Exception:
        return False


def now(design):
    """{op key: (x, y, z) cm} the parameters say, for the ops that hang on them."""
    out = {}
    params = design.userParameters
    for key in KEYS:
        found = [params.itemByName(n) for n in _names(design, key)]
        if all(p is not None for p in found) and _linked(design, key):
            out[key] = (tuple(p.value for p in found) + (0.0,))[:3]
    return out


def _read(design, name):
    a = design.attributes.itemByName(ATTR, name)
    try:
        return json.loads(a.value) if a else {}
    except (ValueError, TypeError):
        return {}


def records(design):
    """(job, held_frames, extra_sigs) with changes made to the parameters since the last build. Reads only."""
    job, held, sigs = _read(design, 'job'), _read(design, 'held_frames'), _read(design, 'extra_sigs')
    try:
        job = moves.jaws_caught_up(job, _read(design, 'extra_widths'), jaws_now(design))[0]
        return moves.caught_up(job, held, sigs, now(design), saved_shift)
    except Exception as ex:
        trail.step('parameters not read ({})'.format(ex))
        return job, held, sigs


def unlink(design, keys=KEYS, keep=False):
    """Save what the parameters say with the job, then leave every later stack grounded where it is.
    keep: leave them on their joints, for adjust or release to deal with."""
    job, held, sigs = records(design)
    widths = moves.jaws_caught_up(job, _read(design, 'extra_widths'), jaws_now(design))[1]
    _BEFORE.clear()
    for name, rec in (('job', job), ('extra_widths', widths), ('held_frames', held), ('extra_sigs', sigs)):
        if design.attributes.itemByName(ATTR, name) is not None:
            design.attributes.add(ATTR, name, json.dumps(rec))
    for key in keys:
        if keep and hinged(design, key):
            _BEFORE[key] = {r: _s()._m4(o.transform2) for r, o in _roles(design, key).items()}
        elif key != 'op1' and _joint_of(design, key) is not None:
            trail.step('parameters: unlinking {}'.format(key))
            _ground_pieces(design, key)


def _matrix(m4):
    m = adsk.core.Matrix3D.create()
    m.setWithArray([v for row in m4 for v in row])
    return m


def _pieces(group):
    return [n.createForAssemblyContext(group) for n in list(group.component.occurrences)]


def _put(design, group, pieces, where):
    """The group at the origin and its pieces grounded at `where`."""
    S = _s()
    if not X.close(S._m4(group.transform2), X.ident(), 1e-6):
        _unground(group)
        group.transform2 = adsk.core.Matrix3D.create()
    for o in pieces:                                   # all free before any moves (see fusion_stack._put)
        _unground(o)
    for o, m4 in zip(pieces, where):
        o.transform2 = _matrix(m4)
        o.isGrounded = True                            # before anything recomputes, or it slips back
    S._capture(design)
    _verify(S, pieces, where)


def _verify(S, pieces, where):
    check = S._check_moved(pieces, where)
    if check != 'ok':
        raise RuntimeError('its pieces did not stay put ({})'.format(check))


def _drop(design, key):
    for g in list(design.rootComponent.allRigidGroups):   # Fusion files it under the Workholding group
        if g.name == _s()._jname(key, RIGID):
            g.deleteMe()
    _s()._drop_links(design, key)


def _ground_pieces(design, key, was=None):
    """was: {role: 4x4}, where they go; else where they are."""
    S = _s()
    group = S._group(design, create=False, key=key)
    if group is None:
        _drop(design, key)
        return
    pieces = _pieces(group)
    where = [S._m4(o.transform2) for o in pieces]
    if was:
        put = {o.fullPathName: was[r] for r, o in _roles(design, key).items() if r in was}
        where = [put.get(o.fullPathName, w) for o, w in zip(pieces, where)]
    _drop(design, key)
    _put(design, group, pieces, where)


_BEFORE = {}                   # {op key: {role: 4x4}}: the stacks unlink(keep=True) left on their joints


def _roles(design, key):
    """{role: piece, in the job} of a placed stack."""
    S = _s()
    group = S._group(design, create=False, key=key)
    out = {}
    for n in (list(group.component.occurrences) if group is not None else []):
        a = n.attributes.itemByName(ATTR, S.ROLE_ATTR)
        if a:
            out[a.value] = n.createForAssemblyContext(group)
    return out


def _slides(design, key):
    """{role: its joint} for the jaws and carriers on the opening."""
    head = _s()._jname(key, SLIDE)
    return {j.name[len(head):]: j for j in design.rootComponent.allJoints if j.name.startswith(head)}   # filed under the Workholding group


def _target_of(design, key):
    want = _s()._tname(key, MOVE)
    return next((t for t in design.rootComponent.jointOrigins if t.name == want), None)


def hinged(design, key):
    """Is this later stack still on its joints, so it can be moved by changing their numbers?"""
    return key != 'op1' and _joint_of(design, key) is not None and _target_of(design, key) is not None


def jaws_now(design):
    """{op key: (opening cm, soft)} the parameters say, for the ops whose jaws hang on them."""
    out = {}
    for key in KEYS:
        p = design.userParameters.itemByName(moves.jaws_param(key))
        if p is not None and _slides(design, key):
            out[key] = (p.value, p.comment == moves.jaws_comment(key, True))
    return out


def release(design, key):
    """Take a stack off its joints and ground it where it was before this Build."""
    was = _BEFORE.pop(key, None)
    if key == 'op1' or _joint_of(design, key) is None:
        return
    trail.step('parameters: unlinking {}'.format(key))
    _ground_pieces(design, key, was)


def _tied(design, key, w):
    """The stock's parameter that Prep's and OP 1's jaws close on, or None."""
    if key not in ('op1', 'prep'):
        return None
    stock = _top_occ(design, STOCK_NAME)
    bar = stock is not None and any(sk.name == 'Stock bar' for sk in stock.component.sketches)
    p = design.userParameters.itemByName('StockDiameter' if bar else 'StockY')
    return p.name if p is not None and abs(p.value - w) < 1e-6 else None


def _set_jaws(design, key, jaws):
    """The opening's parameter: the stock's own size where that's what they close on, else a number to edit."""
    name, params = moves.jaws_param(key), design.userParameters
    p, tie, text = params.itemByName(name), _tied(design, key, jaws['w']), moves.jaws_comment(key, jaws['soft'])
    if p is None:
        V = adsk.core.ValueInput
        p = params.add(name, V.createByString(tie) if tie else V.createByReal(jaws['w']),
                       design.unitsManager.defaultLengthUnits, text)
        p.isFavorite = key not in ('op1', 'prep')      # those follow the stock: nothing to edit
        return
    if not (p.comment or '').startswith(moves.COMMENT):
        raise RuntimeError('this job already has its own parameter called {}. Rename it and Build again'.format(name))
    if tie:
        if p.expression != tie:
            p.expression = tie
    elif abs(p.value - jaws['w']) > 1e-9:
        p.value = jaws['w']
    if p.comment != text:
        p.comment = text


def _set_slides(design, key, jaws, joints):
    _set_jaws(design, key, jaws)
    name = moves.jaws_param(key)
    for role, (_, start, per, deg) in jaws['slides'].items():
        j = joints[role]
        for p, a, b in zip(_offsets(j), start, per):
            p.expression = moves.slide_formula(a, b, name)
        j.angle.expression = '{:.7f} deg'.format(deg)


def _origin_in(occ, name):
    hit = nm.find([j.name for j in occ.component.jointOrigins], name)
    return next(j for j in occ.component.jointOrigins if j.name == hit).createForAssemblyContext(occ)


def _hinge(design, key, px, jaws):
    """Put the jaws and carriers, already where they belong, on joints to their vise or chuck."""
    S, root = _s(), design.rootComponent
    where = {role: S._m4(px[role].transform2) for role in jaws['slides']}
    for role in jaws['slides']:                        # their joints from when the stack was first placed
        for things, name in ((root.joints, S._jname(key, role)), (root.jointOrigins, S._tname(key, role)),
                             (root.sketches, S._tname(key, role))):
            for t in list(things):
                if t.name == name:
                    t.deleteMe()
    joints = {}
    for role, (fm, _, _, deg) in jaws['slides'].items():
        _unground(px[role])
        ji = root.joints.createInput(_origin_in(px[role], fm), _origin_in(px['holder'], nm.CENTER))
        ji.setAsRigidJointMotion()
        ji.angle = adsk.core.ValueInput.createByString('{:.7f} deg'.format(deg))
        joints[role] = root.joints.add(ji)
        joints[role].name = S._jname(key, SLIDE + role)
    _set_slides(design, key, jaws, joints)
    _recompute(design)
    _verify(S, [px[r] for r in where], list(where.values()))


def _try_hinge(design, key, px, jaws):
    """[] when the jaws are on their joints; else they're fixed where they were, and why."""
    S = _s()
    group = S._group(design, create=False, key=key)
    pieces = _pieces(group)
    where = [S._m4(o.transform2) for o in pieces]
    try:
        trail.step('parameters: {} jaws on {}'.format(key, moves.jaws_param(key)))
        _hinge(design, key, px, jaws)
        return []
    except Exception as ex:
        trail.step('parameters: {} jaws not linked ({})'.format(key, ex))
        for j in _slides(design, key).values():
            j.deleteMe()
        _drop_param(design, moves.jaws_param(key))
        movers = [(o, w) for o, w in zip(pieces, where) if any(o.fullPathName == px[r].fullPathName for r in jaws['slides'])]
        _put(design, group, [o for o, _ in movers], [w for _, w in movers])
        return ['⚠ {}\'s jaws can\'t be opened with a parameter: {}. Set them in Orient Part.'.format(
            'Prep' if key == 'prep' else qo.name(qo.number(key)), ex)]


def adjust(design, key, want, turn, shift, jaws=None):
    """Move a stack that is still on its joints by changing their numbers only. want: {role: 4x4} for every
    piece; turn: that op's machine axes in the job (3x3); jaws: fusion_stack.jaw_slides when they were laid out
    again. False, with nothing lost, when it takes more than that: release it and lay it out."""
    S, px = _s(), _roles(design, key)
    if not hinged(design, key) or set(px) != set(want):
        return False
    slides, joint = _slides(design, key), _joint_of(design, key)
    if jaws is not None and set(jaws['slides']) != set(slides):
        return False
    now_h, want_h = X.inv(S._m4(px['holder'].transform2)), X.inv(want['holder'])
    for role in px:
        if (role not in slides or jaws is None) and not X.close(
                X.mul(now_h, S._m4(px[role].transform2)), X.mul(want_h, want[role]), 1e-4):
            return False                               # the pieces sit differently on each other
    held = next((r for r in px if px[r].fullPathName == joint.occurrenceOne.fullPathName), None)
    if held is None or held in slides:
        return False
    at = S._m4(_target_of(design, key).transform)
    rel = X.mul(X.inv(at), X.mul(want[held], S.frames_of(px[held])[joint.geometryOrOriginOne.name]))
    if any(abs(rel[r][c] - (r == c)) > 1e-5 for r in range(3) for c in range(3)):
        return False                                   # turned: the joint needs another target
    try:
        trail.step('parameters: {} moved by its numbers'.format(key))
        _set_params(design, key, shift)
        if jaws is not None and slides:
            _set_slides(design, key, jaws, slides)
        linked = now(design)
        terms = moves.along(moves.stack_terms(key, turn, follow(design, 'op1' in linked)), [row[:3] for row in at[:3]])
        vals = moves.values(linked)
        for p, t, cm in zip(_offsets(joint), terms, [rel[r][3] for r in range(3)]):
            p.expression = moves.plus(cm - moves.value(t, vals), t)
        _recompute(design)
        _verify(S, [px[r] for r in px], [want[r] for r in px])
        return True
    except Exception as ex:
        trail.step('parameters: {} not moved by its numbers ({})'.format(key, ex))
        return False


def shift(design, key, delta, turn, by):
    """adjust for a stack that only moved with the block / part, by delta (4x4) since before this Build."""
    was = _BEFORE.get(key)
    return bool(was and turn) and adjust(design, key, {r: X.mul(delta, m) for r, m in was.items()}, turn, by)


def set_op1_jaws(design, px, want, jaws):
    """OP 1's jaws to another opening, step or way round by their joints' numbers. False when it takes more."""
    S, slides = _s(), _slides(design, 'op1')
    if jaws is None or not slides or set(slides) != set(jaws['slides']):
        return False
    if any(not X.close(S._m4(px[r].transform2), want[r], 1e-4) for r in px if r not in slides and r != 'stock'):
        return False
    try:
        trail.step('parameters: op1 jaws moved by their numbers')
        _set_slides(design, 'op1', jaws, slides)
        _recompute(design)
        _verify(S, [px[r] for r in slides], [want[r] for r in slides])
        return True
    except Exception as ex:
        trail.step('parameters: op1 jaws not moved by their numbers ({})'.format(ex))
        return False


def jaws_right(design, key, jaws):
    """Are this op's jaws on the joints they need (None: none needed), at that opening?"""
    p = design.userParameters.itemByName(moves.jaws_param(key))
    slides = _slides(design, key)
    if jaws is None:
        return not slides
    return set(slides) == set(jaws['slides']) and p is not None and abs(p.value - jaws['w']) < 1e-6


def _linked_right(design, key, base_rot, follow_op1, jaws):
    """Still on the right joints, so there's nothing to put back?"""
    if not hinged(design, key) or (jaws is not None and set(jaws['slides']) != set(_slides(design, key))):
        return False
    text = ' '.join(p.expression for p in _offsets(_joint_of(design, key)))
    want = {n for t in moves.stack_terms(key, base_rot, follow_op1) for c, n in t if abs(c) > 1e-6}
    return all((n in text) == (n in want) for k in ('op1', key) for n in moves.param_names(k))


def _set_params(design, key, shift):
    params, units = design.userParameters, design.unitsManager
    for name, axis, cm in zip(_names(design, key), moves.AXES, shift or (0.0, 0.0, 0.0)):
        p = params.itemByName(name)
        if p is None:
            p = params.add(name, adsk.core.ValueInput.createByReal(cm), units.defaultLengthUnits, moves.comment(key, axis))
            p.isFavorite = True                        # starred: at the top of Change Parameters
        elif not (p.comment or '').startswith(moves.COMMENT):
            raise RuntimeError('this job already has its own parameter called {}. Rename it and Build again'.format(name))
        elif abs(p.value - cm) > 1e-9:                 # else keep what the user typed, e.g. 0.125 in
            p.value = cm


def _drop_param(design, name):
    p = design.userParameters.itemByName(name)
    if p is not None and (p.comment or '').startswith(moves.COMMENT):
        try:
            p.deleteMe()
        except Exception:
            pass                                       # used in something of the user's own


def _drop_params(design, key):
    for name in moves.param_names(key) + (moves.jaws_param(key),):
        _drop_param(design, name)


def forget(design, key):
    """An op left unlinked: no parameters that do nothing. The next Build brings them back."""
    _drop_params(design, key)


def _drive(joint, terms):
    for p, t in zip(_offsets(joint), terms):
        p.expression = moves.formula(t)


def place_block(design, shift):
    """On a dovetail fixture: OP1_X and OP1_Y move the block and the part, and the dovetail, its pin slot and
    the lines to pick stay with the fixture. Call it with the fixture in place and the block in the middle.
    Returns (x, y, z), how far the block now sits off the middle along its own axes. A shift that didn't work
    raises, with the block back in the middle and no parameters."""
    S = _s()
    stock, seat = _top_occ(design, STOCK_NAME), _seat(design)
    part = seat.occurrenceOne
    rot = [row[:3] for row in S._m4(stock.transform2)[:3]]
    along = moves.along(moves.stock_terms()[:2] + [[]], rot)
    vals = moves.values({'op1': shift})
    past = saved_prep_sizes(stock.component)['line_past_cm']
    was = S._m4(part.transform2)
    try:
        trail.step('parameters: block on OP1_X and OP1_Y')
        _set_params(design, 'op1', shift)
        z = design.userParameters.itemByName(moves.param_names('op1')[2])
        for tag, dim in block_dims(stock.component):
            dim.expression = moves.block_formula(tag, along, past)
        for p, t in zip(_offsets(seat)[:2], along):
            p.expression = moves.formula(t)
        _recompute(design)
        want = X.mul(X.trans([moves.value(t, vals) for t in moves.stock_terms()[:2]] + [0.0]), was)
        check = S._check_moved([part], [want])
        if check != 'ok':
            raise RuntimeError('the part did not follow the block ({})'.format(check))
        if z is not None and (z.comment or '').startswith(moves.COMMENT):
            try:
                z.deleteMe()                           # from when this job was on a vise
            except Exception:
                pass
        return tuple(moves.value(t, vals) for t in along)
    except Exception:
        for tag, dim in block_dims(stock.component):
            dim.expression = moves.block_formula(tag, None, past)
        for p in _offsets(seat)[:2]:
            p.expression = '0 mm'
        _recompute(design)
        _drop_params(design, 'op1')
        raise


def _link_stock(design, vals):
    """OP 1: the stock (and the part in it) on parameters, from where it is now."""
    S = _s()
    stock = _top_occ(design, STOCK_NAME)
    was = S._m4(stock.transform2)
    try:
        _hang_stock(design, S, stock, was, vals)
    except Exception:
        S.unjoint_stock(design)                        # as it was before: fixed where it sat
        _unground(stock)
        stock.transform2 = _matrix(was)
        stock.isGrounded = True
        S._capture(design)
        raise


def _hang_stock(design, S, stock, was, vals):
    frame = X.mul(was, S.frames_of(stock)[nm.STOCK])
    terms = moves.stock_terms()
    back = X.trans([-moves.value(t, vals) for t in terms])
    for j in list(design.rootComponent.joints):
        if j.name == S._jname('op1', 'stock'):
            j.deleteMe()
    for things in (design.rootComponent.jointOrigins, design.rootComponent.sketches):
        for t in list(things):
            if t.name == S._tname('op1', 'stock'):
                t.deleteMe()
    S._joint(design, 'stock', stock, nm.STOCK, S._target(design, 'stock', X.mul(back, frame)), X.mul(back, was))
    _drive(_joint_of(design, 'op1'), moves.along(terms, [row[:3] for row in frame[:3]]))
    _recompute(design)
    check = S._check_moved([stock], [was])
    if check != 'ok':
        raise RuntimeError('the stock did not stay put ({})'.format(check))


def _link_stack(design, key, base_rot, follow_op1, vals, jaws=None):
    """Prep, OP 2 and later: the whole stack on one joint, from where it is now, its jaws sliding on it.
    Returns notes."""
    S = _s()
    group = S._group(design, create=False, key=key)
    pieces = _pieces(group)
    where = [S._m4(o.transform2) for o in pieces]
    _drop(design, key)
    _put(design, group, pieces, where)
    notes, fixed = [], pieces
    if jaws is not None:
        px = _roles(design, key)
        notes = _try_hinge(design, key, px, jaws)
        if not notes:                                  # the jaws go with the vise by their own joints
            sliding = {px[r].fullPathName for r in jaws['slides']}
            fixed = [o for o in pieces if o.fullPathName not in sliding]
    if len(fixed) > 1:
        col = adsk.core.ObjectCollection.create()
        for o in fixed:
            col.add(o)
        design.rootComponent.rigidGroups.add(col, False).name = S._jname(key, RIGID)
    for o in fixed:
        o.isGrounded = False
    # Any fixed piece and any of its joint origins will do: the rest go with it.
    held, fm = next((o, j.name) for o in fixed for j in o.component.jointOrigins)
    at = S._m4(held.transform2)
    frame = X.mul(at, S.frames_of(held)[fm])
    terms = moves.stack_terms(key, base_rot, follow_op1)
    back = X.trans([-moves.value(t, vals) for t in terms])
    S._joint(design, MOVE, held, fm, S._target(design, MOVE, X.mul(back, frame), key), X.mul(back, at), key)
    _drive(_joint_of(design, key), moves.along(terms, [row[:3] for row in frame[:3]]))
    _recompute(design)
    _verify(S, pieces, where)
    return notes


def _link(design, key, shift, base, follow, vals, jaws=None):
    label = 'Prep' if key == 'prep' else qo.name(qo.number(key))
    try:
        trail.step('parameters: linking {}'.format(key))
        _set_params(design, key, shift)
        if key == 'op1':
            _link_stock(design, vals)
        elif not _linked_right(design, key, base, follow, jaws):
            return _link_stack(design, key, base, follow, vals, jaws)
        return []
    except Exception as ex:
        trail.step('parameters: {} not linked ({})'.format(key, ex))
        notes = ['⚠ {} can\'t be moved with parameters: {}. Use Adjust position in Orient Part.'.format(label, ex)]
        try:
            if key != 'op1':
                _ground_pieces(design, key)
        except Exception as ex2:
            notes.append('⚠ {} may be out of place ({}): press Undo and Build again.'.format(label, ex2))
        _drop_params(design, key)
        return notes


def link_jaws(design, jaws):
    """OP 1's jaws on their opening, once its stack is in place. Returns notes."""
    if jaws is None:
        if not _slides(design, 'op1'):
            _drop_param(design, moves.jaws_param('op1'))
        return []
    if set(_slides(design, 'op1')) == set(jaws['slides']):
        return []
    return _try_hinge(design, 'op1', _roles(design, 'op1'), jaws)


def link_one(design, key, shift, base, others, jaws=None):
    """Only this later op again (Soft Jaws); others: now() for the ops still linked."""
    return _link(design, key, shift, base, follow(design, 'op1' in others), moves.values(dict(others, **{key: shift})),
                 jaws)


def link(design, shifts, bases, op1=False, jaws=None):
    """Hang the ops on their parameters. shifts: {op key: (x, y, z) cm or None} for each op that can move;
    bases: {key: 3x3 turn of that op's machine axes into the job's} for Prep and OP 2 and later.
    op1: OP 1 is already linked (link_op1, or place_block on a dovetail fixture).
    jaws: {key: fusion_stack.jaw_slides} for the ops whose jaws can go on a parameter.
    An op that can't be linked is left grounded where it is. Returns notes for the message."""
    notes, vals = [], moves.values(dict(now(design) if op1 else {}, **shifts))
    for key in [k for k in KEYS if k in shifts and k != 'op1']:
        notes += _link(design, key, shifts[key], bases.get(key), follow(design, op1), vals, (jaws or {}).get(key))
    for key in KEYS:
        if key not in shifts and not (key == 'op1' and op1):
            _drop_params(design, key)
    return notes


def link_op1(design, shift):
    """OP 1's stock on its parameters, before the later stacks that follow it. Returns notes: none when linked."""
    return _link(design, 'op1', shift, None, False, moves.values({'op1': shift}))
