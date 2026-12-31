"""Add Studs command: cut the four zero-point stud holes into a flat face, and add their FM_ZP_ joint origin."""

import math
import os
import traceback

import adsk.core
import adsk.fusion

from . import orient as om
from . import studs as S

CMD_ID = 'QuickStack_Studs'
THREAD_TYPE, THREAD_CLASS = 'ISO Metric profile', '6H'
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def _vec(p):
    return (p.x, p.y, p.z)


def _mm(v):
    return adsk.core.ValueInput.createByString('{:.6f} mm'.format(v))


def _own(face):
    """(the face in its own component, a function that takes a point or direction there)."""
    occ = face.assemblyContext
    if occ is None:
        return face, lambda v, direction=False: v
    inv = occ.transform2.copy()
    inv.invert()

    def to(v, direction=False):
        q = (adsk.core.Vector3D if direction else adsk.core.Point3D).create(*v)
        q.transformBy(inv)
        return _vec(q)
    return face.nativeObject, to


def _outlines(face, flat, cut_at):
    """(the outer outline, [each opening]) of a face as lists of lines, for studs.misfit. flat: takes a point to the
    face's (x, y). Openings centered on cut_at are left out: they're the preview's own holes."""
    outside, openings = [], []
    for loop in face.loops:
        lines, mine = [], False
        for e in loop.edges:
            g, ev = e.geometry, e.evaluator
            if hasattr(g, 'center') and any(om.length(om.sub(_vec(g.center), p)) < 1e-4 for p in cut_at):
                mine = True
            ok, p0, p1 = ev.getParameterExtents()
            ok, pts = ev.getStrokes(p0, p1, 0.0005)
            pts = [flat(_vec(p)) for p in pts]
            lines += list(zip(pts, pts[1:]))
        if loop.isOuter:
            outside = lines
        elif not mine:
            openings.append(lines)
    return outside, openings


def _plan(face, center, edge, pattern, degrees, spec, cut_at=()):
    """(center, normal, x, four hole centers) in the file's own coordinates. cut_at: hole centers a preview has cut
    into this face already, in its component's coordinates."""
    from .fusion_rig import _location, _normal
    if face.assemblyContext is not None and face.assemblyContext.isReferencedComponent:
        raise S.StudError('This face belongs to a linked file. Open that file and add the studs there.')
    n = om.unit(_normal(face))
    c = _location(center if center is not None else face)
    o = _vec(face.pointOnFace)
    c = om.sub(c, om.scale(n, om.dot(om.sub(c, o), n)))                # onto the face: a pick can be above it
    if edge is not None:
        a, b = edge.startVertex.geometry, edge.endVertex.geometry
        x = om.sub(_vec(b), _vec(a))
    else:
        x = (1.0, 0.0, 0.0) if abs(n[0]) < 0.99 else (0.0, 1.0, 0.0)
    x = S.side(x, n, degrees)
    holes = S.corners(c, n, x, pattern)
    # On the component's own face: for one placed in an assembly, Fusion puts these points off by its position.
    own, to = _own(face)
    at, ax, ay = to(c), to(x, True), to(om.cross(n, x), True)

    def flat(p):
        d = om.sub(p, at)
        return om.dot(d, ax), om.dot(d, ay)
    why = S.misfit([flat(to(p)) for p in holes], spec['cbore_dia'] / 20.0 + spec['chamfer'] / 10.0,
                   *_outlines(own, flat, cut_at))
    if why:
        raise S.StudError('The {} mm pattern doesn\'t fit on this face here: {}. Pick another Center, turn it, '
                          'or use a bigger face.'.format(pattern, why))
    return c, n, x, holes


def _bores(comp, holes, radius=None, below=None):
    """The round walls on the hole centers: of this radius, or every one below a radius (cm)."""
    out = []
    for body in comp.bRepBodies:
        for f in body.faces:
            g = f.geometry
            if not isinstance(g, adsk.core.Cylinder):
                continue
            if abs(g.radius - radius) > 1e-4 if radius is not None else g.radius >= below - 1e-4:
                continue
            a, o = om.unit(_vec(g.axis)), _vec(g.origin)
            for c in holes:
                d = om.sub(c, o)
                if om.length(om.sub(d, om.scale(a, om.dot(d, a)))) < 1e-4:
                    out.append(f)
                    break
    return out


def _rims(faces, point, n):
    """Edges of these walls that lie on the plane through point."""
    out = adsk.core.ObjectCollection.create()
    for f in faces:
        for e in f.edges:
            g = e.geometry
            if hasattr(g, 'center') and abs(om.dot(om.sub(_vec(g.center), point), n)) < 1e-4:
                out.add(e)
    return out


def cut(face, plan, pattern, spec):
    """Cut the holes, chamfers and threads, and add the joint origin. Returns lines about anything left out."""
    from .fusion_job import _seat_origin
    c, n, x, holes = plan
    root = adsk.fusion.Design.cast(face.body.parentComponent.parentDesign).rootComponent
    native, to = _own(face)                            # the holes are made in the component's own coordinates
    comp = native.body.parentComponent
    holes, top, down = [to(p) for p in holes], to(c), to(n, True)
    feats, notes = comp.features, []
    sk = comp.sketches.add(native)
    sk.name = 'QS studs ' + pattern
    pts = adsk.core.ObjectCollection.create()
    for p in holes:
        pts.add(sk.sketchPoints.add(sk.modelToSketchSpace(adsk.core.Point3D.create(*p))))
    sk.isVisible = False
    hi = feats.holeFeatures.createCounterboreInput(_mm(spec['tap_dia']), _mm(spec['cbore_dia']), _mm(spec['cbore_depth']))
    hi.setPositionBySketchPoints(pts)
    hi.setDistanceExtent(_mm(spec['hole_depth']))
    hi.tipAngle = adsk.core.ValueInput.createByString('{:.6f} deg'.format(spec['tip_angle']))
    feats.holeFeatures.add(hi).name = 'QS studs ' + pattern

    def chamfer(edges, size, what):
        if edges.count != 4:
            notes.append('{} left out: only {} of the 4 holes have a full edge.'.format(what, edges.count))
            return
        ci = feats.chamferFeatures.createInput2()
        ci.chamferEdgeSets.addEqualDistanceChamferEdgeSet(edges, adsk.core.ValueInput.createByReal(size), False)
        try:
            feats.chamferFeatures.add(ci).name = 'QS stud {} {}'.format(what.lower(), pattern)
        except Exception as ex:
            notes.append('{} left out: {}'.format(what, ex))

    if spec['chamfer'] > 0:
        chamfer(_rims(_bores(comp, holes, spec['cbore_dia'] / 20.0), top, down), spec['chamfer'] / 10.0, 'Chamfers')
    try:
        bores, tf = _bores(comp, holes, spec['tap_dia'] / 20.0), feats.threadFeatures
        if len(bores) != 4:
            raise RuntimeError('found {} of the 4 drilled holes'.format(len(bores)))
        faces = adsk.core.ObjectCollection.create()
        for f in bores:
            faces.add(f)
        ti = tf.createInput(faces, tf.createThreadInfo(True, THREAD_TYPE, spec['thread'], THREAD_CLASS))
        ti.isModeled = ti.isFullLength = False
        ti.threadLength = _mm(spec['thread_depth'] - spec['cbore_depth'])
        up = om.dot(_vec(bores[0].geometry.axis), down) > 0            # it starts at the counterbore's floor
        ends = adsk.fusion.ThreadLocations
        ti.threadLocation = ends.HighEndThreadLocation if up else ends.LowEndThreadLocation
        tf.add(ti).name = 'QS stud threads ' + pattern
    except Exception as ex:
        notes.append('Threads left out: Fusion has no {} thread like that, or couldn\'t add it. Write it like M8x1.25. '
                     '({})'.format(spec['thread'], ex))
    if spec['thread_chamfer_dia'] > 0:
        # After the thread: it changes the hole's size, so measure the hole as it is now.
        walls = _bores(comp, holes, below=spec['cbore_dia'] / 20.0)
        size = spec['thread_chamfer_dia'] / 20.0 - max([f.geometry.radius for f in walls] or [0.0])
        floor = om.sub(top, om.scale(down, spec['cbore_depth'] / 10.0))
        if size > 0:
            chamfer(_rims(walls, floor, down), size, 'Thread chamfers')
        else:
            notes.append('Thread chamfers left out: the hole is already that wide.')

    # In the root, where Register looks, whatever piece the holes are in.
    name = 'FM_ZP_' + pattern
    for old in [j for j in root.jointOrigins if j.name == name]:
        old.deleteMe()
    for old in [q for q in root.sketches if q.name == 'QS rig ' + name]:
        old.deleteMe()
    jo, err = _seat_origin(root, c, x, om.neg(n), sketch_name='QS rig ' + name, jo_name=name)
    if jo is None:
        notes.append('{} was not added: {}'.format(name, err))
    return notes


class _Controller(object):
    def __init__(self, cmd):
        self.cmd, self.inputs, self.tokens, self.problem = cmd, cmd.commandInputs, {}, 'Pick the face.'
        self.cut_at = []                               # where the preview showing now has cut its holes

    def build(self):
        from .fusion_register import active_design, load_config
        self.design = active_design()
        if self.design is None or self.design.designType != adsk.fusion.DesignTypes.ParametricDesignType:
            self.design = None
            self.inputs.addTextBoxCommandInput('err', '', 'Open a design with its history on (Capture Design History), '
                                                          'then run Add Studs again.', 3, True)
            self.cmd.isOKButtonVisible = False
            return
        self.cfg = load_config()
        i = self.inputs
        self.cmd.okButtonText = 'Cut holes'
        face = i.addSelectionInput('face', 'Face', 'The flat face the studs go into, usually the bottom')
        face.addSelectionFilter('PlanarFaces')
        face.setSelectionLimits(1, 1)
        dd = i.addDropDownCommandInput('pattern', 'Pattern', adsk.core.DropDownStyles.TextListDropDownStyle)
        for k, p in enumerate(S.PATTERNS):
            dd.listItems.add(p + ' mm', k == 0)
        center = i.addSelectionInput('center', 'Center', 'Optional: a point or round edge. Empty = the middle of the face')
        for f in ('Vertices', 'SketchPoints', 'ConstructionPoints', 'CircularEdges'):
            center.addSelectionFilter(f)
        center.setSelectionLimits(0, 1)
        edge = i.addSelectionInput('xedge', 'X along', 'Optional: a straight edge. Empty = the file\'s X')
        edge.addSelectionFilter('LinearEdges')
        edge.setSelectionLimits(0, 1)
        i.addValueInput('turn', 'Turn', 'deg', adsk.core.ValueInput.createByString('0 deg')).tooltip = \
            'Turns the pattern about its center, counter-clockwise looking at the face. 45 makes a diamond.'
        g = i.addGroupCommandInput('sizes', 'Hole sizes (depths are from the face)').children
        for fid, label, unit in S.FIELDS:
            if unit is None:
                g.addStringValueInput(fid, label, '')
            else:
                g.addValueInput(fid, label, unit, adsk.core.ValueInput.createByString('0 ' + unit))
        g.addBoolValueInput('keep', 'Save as my defaults', True, '', False).tooltip = \
            'This pattern starts with these sizes from now on, on this computer.'
        g.addBoolValueInput('standard', 'Fill in the Lang sizes', False, '', False)
        i.addTextBoxCommandInput('result', '', self.problem, 3, True)
        self._fill(S.sizes(self.cfg, self._pattern()))

    def _pattern(self):
        return self.inputs.itemById('pattern').selectedItem.name.split()[0]

    def _fill(self, spec):
        for fid, _, unit in S.FIELDS:
            box = self.inputs.itemById(fid)
            if unit is None:
                box.value = spec[fid]
            else:
                box.expression = '{:g} {}'.format(spec[fid], unit)

    def _spec(self):
        out = {}
        for fid, label, unit in S.FIELDS:
            box = self.inputs.itemById(fid)
            if unit is None:
                out[fid] = box.value.strip()
                continue
            if not box.isValidExpression:
                raise S.StudError('{} needs a number.'.format(label))
            out[fid] = round(math.degrees(box.value) if unit == 'deg' else box.value * 10.0, 6)
        return out

    def _pick(self, which):
        """The pick. Once a preview has cut into the face Fusion can hand it back empty: then by its token."""
        box = self.inputs.itemById(which)
        if not box.selectionCount:
            self.tokens.pop(which, None)
            return None
        ent = box.selection(0).entity
        if ent is not None and ent.isValid:
            self.tokens[which] = ent.entityToken
            return ent
        found = self.design.findEntityByToken(self.tokens[which]) if which in self.tokens else []
        if not found:
            raise S.StudError('Pick {} again.'.format(box.name))
        return found[0]

    def _work(self, cut_at=()):
        """(face, plan, pattern, sizes), or StudError. cut_at: the preview's holes, while they're in the face."""
        spec, face = self._spec(), self._pick('face')
        wrong = S.problems(spec)
        if wrong:
            raise S.StudError('\n'.join(wrong))
        if face is None:
            raise S.StudError('Pick the face.')
        turn = math.degrees(self.inputs.itemById('turn').value)
        plan = _plan(face, self._pick('center'), self._pick('xedge'), self._pattern(), turn, spec, cut_at)
        return face, plan, self._pattern(), spec

    def preview(self):
        """Cut the holes to look at. Fusion has taken the last preview's out by now, and keeps these until the next."""
        self.cut_at = []
        face, plan, pattern, spec = self._work()
        to = _own(face)[1]
        self.cut_at = [to(p) for p in plan[3]]
        cut(face, plan, pattern, spec)

    def changed(self, inp):
        if self.design is None:
            return
        if inp.id == 'pattern':
            self._fill(S.sizes(self.cfg, self._pattern()))
        elif inp.id == 'standard':
            self._fill(S.STANDARD[self._pattern()])
        try:
            self._work(self.cut_at)
            self.problem = None
        except (S.StudError, ValueError) as ex:
            self.problem = str(ex)
        self.inputs.itemById('result').text = '✖ ' + self.problem if self.problem else \
            '✔ 4 holes and FM_ZP_{}, ready to cut.'.format(self._pattern())

    def valid(self):
        return self.design is not None and self.problem is None

    def execute(self):
        face, plan, pattern, spec = self._work()
        notes = cut(face, plan, pattern, spec)
        if self.inputs.itemById('keep').value:
            from .fusion_register import load_config, save_config
            try:
                save_config(S.save(load_config(), pattern, spec))
            except Exception as ex:
                notes.append('The holes are cut, but the sizes were not saved as your defaults: {}'.format(ex))
        if notes:
            _ui().messageBox('⚠ ' + '\n\n⚠ '.join(notes), 'QuickStack Add Studs')


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ctl = _Controller(args.command)
            ctl.build()

            class Changed(adsk.core.InputChangedEventHandler):
                def notify(self, a):
                    try:
                        ctl.changed(a.input)
                    except Exception:
                        _ui().messageBox(traceback.format_exc(), 'QuickStack Add Studs')

            class Validate(adsk.core.ValidateInputsEventHandler):
                def notify(self, a):
                    a.areInputsValid = ctl.valid()

            class Preview(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.preview()
                    except Exception:
                        pass                           # Cut holes says what's wrong
                    a.isValidResult = False            # cut again for real, and say what was left out

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    try:
                        ctl.execute()
                    except S.StudError as ex:
                        a.executeFailed, a.executeFailedMessage = True, str(ex)
                    except Exception:
                        a.executeFailed, a.executeFailedMessage = True, 'No holes were cut.\n\n' + traceback.format_exc()
            hs = [Changed(), Validate(), Preview(), Execute()]
            for ev, h in zip((args.command.inputChanged, args.command.validateInputs, args.command.executePreview,
                              args.command.execute), hs):
                ev.add(h)
            _handlers.extend(hs)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Add Studs', 'Cut four zero-point stud holes (52 or 96 mm) into a fixture you drew, and add their '
        'FM_ZP_ joint origin.', os.path.join(resources, 'studs'))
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
