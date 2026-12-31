"""Soft Jaws: cut OP 2's soft jaw blanks to hold the part.

Zero-clearance pocket from the part's sections through the grip depth, a relief at every sharp
corner of the part that pushes into the jaw, sized for the relief end mill. The jaws are made
local to the job first (the library blanks are never touched).
"""

import json


def _L(design, cm):
    """A length in the document's units, e.g. 0.2 in."""
    try:
        um = design.unitsManager
        txt = um.formatInternalValue(cm, um.defaultLengthUnits, True)
        num, unit = txt.split(' ', 1)
        return '{} {}'.format('{:.4f}'.format(float(num)).rstrip('0').rstrip('.'), unit)
    except Exception:
        return '{:.4f} cm'.format(cm)
import math
import os
import traceback

import adsk.core
import adsk.fusion

from . import names as nm
from . import ops as qo
from . import softjaw as SJ
from . import trail
from . import jaw_choice as jc
from .library import Library, softjaw_zero, with_shift, saved_shift
from .fusion_register import library_path, open_library, active_design, _fit_rows

CMD_ID = 'QuickStack_SoftJaws'
ATTR = 'QuickStack'
SK_PREFIX = 'QS softjaw '
REST_FLOOR = 'On the pocket floor'
REST_PARALLELS = 'On parallels (jaws grip the sides only)'
INFO_CHARS = 44         # characters that fit on a row of the dialog's full-width text (a little under)
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


def _job(design):
    a = design.attributes.itemByName(ATTR, 'job')
    try:
        return json.loads(a.value) if a else {}
    except ValueError:
        return {}


def _widths(design):
    """{setup key: jaw opening (cm)} where Orient or Soft Jaws last put each later stack."""
    try:
        return json.loads(design.attributes.itemByName(ATTR, 'extra_widths').value)
    except Exception:
        return {}


def _part_bodies(design):
    root = design.rootComponent
    part = next((o for o in root.occurrences if o.component.name == 'Part'), None)
    if part is None:
        return []
    out = list(part.bRepBodies)
    stack = list(part.childOccurrences)
    while stack:
        o = stack.pop()
        out.extend(o.bRepBodies)
        stack.extend(o.childOccurrences)
    return [b for b in out if b.isSolid]


def _z_range(bodies):
    """World Z extent of the part, tight (oriented box along world axes), box as a fallback."""
    lo, hi = None, None
    mm = adsk.core.Application.get().measureManager
    for b in bodies:
        try:
            obb = mm.getOrientedBoundingBox(b, adsk.core.Vector3D.create(1, 0, 0),
                                            adsk.core.Vector3D.create(0, 1, 0))
            c, h = obb.centerPoint.z, obb.height / 2.0
            blo, bhi = c - h, c + h
        except Exception:
            bb = b.boundingBox
            blo, bhi = bb.minPoint.z, bb.maxPoint.z
        lo = blo if lo is None else min(lo, blo)
        hi = bhi if hi is None else max(hi, bhi)
    return lo, hi


def _section_into(sk, body, z):
    """Slice a temporary copy of body at world Z and draw the section's edges into sk."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    tb = tbm.copy(body)
    plane = adsk.core.Plane.create(adsk.core.Point3D.create(0, 0, z), adsk.core.Vector3D.create(0, 0, 1))
    wire = tbm.planeIntersection(tb, plane)
    if wire is None:
        return []
    to_sk = sk.transform.copy()
    to_sk.invert()                                         # world -> sketch space
    out = []
    lines = sk.sketchCurves.sketchLines
    for e in wire.edges:
        g = e.geometry.copy()
        g.transformBy(to_sk)
        kind = g.objectType.split('::')[-1]
        if kind == 'Line3D':
            out.append(lines.addByTwoPoints(g.startPoint, g.endPoint))
        elif kind == 'Circle3D':
            out.append(sk.sketchCurves.sketchCircles.addByCenterRadius(g.center, g.radius))
        elif kind == 'Arc3D':
            ok, p0, p1 = g.evaluator.getParameterExtents()
            ok, mid = g.evaluator.getPointAtParameter((p0 + p1) / 2.0)
            out.append(sk.sketchCurves.sketchArcs.addByThreePoints(g.startPoint, mid, g.endPoint))
        else:
            nurbs = g if kind == 'NurbsCurve3D' else g.asNurbsCurve
            out.append(sk.sketchCurves.sketchFixedSplines.addByNurbsCurve(nurbs))
    return out


def _copies(bodies):
    """Temporary copies of the bodies, in the job's coordinates."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    return [tbm.copy(b) for b in bodies]


def _change_heights(copies):
    """World Z of everywhere the part's shape can change: its corners, and the middle of curved
    faces that are widest there (a cylinder on its side, a ball, a ring)."""
    S = adsk.core.SurfaceTypes
    zs = set()
    for b in copies:
        zs.update(round(v.geometry.z, 5) for v in b.vertices)
        for f in b.faces:
            g = f.geometry
            if g.surfaceType in (S.SphereSurfaceType, S.TorusSurfaceType) or (
                    g.surfaceType == S.CylinderSurfaceType and abs(g.axis.z) < 0.999):
                zs.add(round(g.origin.z, 5))
    return sorted(zs)


def _exposed(face, copies, heights, s):
    """The share of a flat face with no part deeper into the jaws (s) below it. What the part covers
    is cut away under the face, so it can't rest there."""
    z = face.pointOnFace.z
    ends = [z] + sorted((h for h in heights if s * (h - z) > 1e-3), key=lambda h: s * h)
    mids = [(p + q) / 2.0 for p, q in zip(ends, ends[1:])]
    if not mids:
        return 1.0
    ev, box, n = face.evaluator, face.evaluator.parametricRange(), 12
    pts = []
    for i in range(n):
        for j in range(n):
            q = adsk.core.Point2D.create(box.minPoint.x + (box.maxPoint.x - box.minPoint.x) * (i + 0.5) / n,
                                         box.minPoint.y + (box.maxPoint.y - box.minPoint.y) * (j + 0.5) / n)
            if ev.isParameterOnFace(q):
                pts.append(ev.getPointAtParameter(q)[1])
    pts = pts or [face.pointOnFace]
    within = adsk.fusion.PointContainment.PointInsidePointContainment
    covered = sum(1 for p in pts if any(
        b.pointContainment(adsk.core.Point3D.create(p.x, p.y, m)) == within for m in mids for b in copies))
    return 1.0 - covered / float(len(pts))


def _main_face_z(bodies, s):
    """World Z of the part's main resting face for OP 2: the flat face with the most area that points
    into the jaws (s = +1 for world +Z, -1 for -Z) and isn't above a deeper piece of the part.
    None if there is no such face."""
    copies = _copies(bodies)
    faces = []
    for b in copies:
        for f in b.faces:
            if f.geometry.surfaceType != adsk.core.SurfaceTypes.PlaneSurfaceType:
                continue
            ok, n = f.evaluator.getNormalAtPoint(f.pointOnFace)
            if n.z * s >= 0.999:
                faces.append(f)
    heights = _change_heights(copies)
    return SJ.resting_face([(f.area, f.pointOnFace.z) for f in faces],
                           lambda k: _exposed(faces[k], copies, heights, s))


def _width_across(design, held):
    """The part's size across the OP 2 jaws (the hold's Y), or None without a part."""
    x, y = ([held[r][c] for r in range(3)] for c in (0, 1))
    mm = adsk.core.Application.get().measureManager
    ends = []
    for b in _part_bodies(design):
        try:
            box = mm.getOrientedBoundingBox(b, adsk.core.Vector3D.create(*y), adsk.core.Vector3D.create(*x))
            c, half = box.centerPoint, box.length / 2.0
        except Exception:                             # as _z_range: the plain box instead
            lo, hi = b.boundingBox.minPoint, b.boundingBox.maxPoint
            c = adsk.core.Point3D.create((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, (lo.z + hi.z) / 2.0)
            half = (abs(y[0]) * (hi.x - lo.x) + abs(y[1]) * (hi.y - lo.y) + abs(y[2]) * (hi.z - lo.z)) / 2.0
        mid = c.x * y[0] + c.y * y[1] + c.z * y[2]
        ends += [mid - half, mid + half]
    return max(ends) - min(ends) if ends else None


def _measured_held(design, held):
    """The recorded OP 2 hold, moved onto the part where it really is: centred on its outline
    and at its top face (OP 2's bottom). Orientation stays as recorded."""
    bodies = _part_bodies(design)
    if not bodies:
        return held
    xs, ys = [], []
    for b in bodies:
        bb = b.boundingBox
        xs += [bb.minPoint.x, bb.maxPoint.x]
        ys += [bb.minPoint.y, bb.maxPoint.y]
    z_lo, z_hi = _z_range(bodies)
    # OP 2 rests on its main bottom face (a boss below it gets its own deeper pocket), so the
    # depth is measured from that face, not from the tip of a boss.
    z_main = _main_face_z(bodies, +1)
    out = [list(row) for row in held]
    out[0][3] = (min(xs) + max(xs)) / 2.0
    out[1][3] = (min(ys) + max(ys)) / 2.0
    out[2][3] = z_main if z_main is not None and z_main > z_lo + 1e-4 else z_hi
    return out


# ------------------------------------------------------------------ sketch geometry

def _segments(curves):
    """(start, end, t_start, t_end) in sketch 2D for each sketch curve, plus sample points."""
    segs, samples = [], []
    for c in curves:
        try:
            ev = c.geometry.evaluator
            ok, p0, p1 = ev.getParameterExtents()
            ok, a = ev.getPointAtParameter(p0)
            ok, b = ev.getPointAtParameter(p1)
            ok, ta = ev.getFirstDerivative(p0)
            ok, tb = ev.getFirstDerivative(p1)
            # Curves need close points: outlines are compared with each other (SJ.covers).
            n = 8 if c.geometry.objectType.endswith('Line3D') else 48
            ok, qs = ev.getPointsAtParameters([p0 + (p1 - p0) * k / float(n) for k in range(n + 1)])
            pts = [(q.x, q.y) for q in qs]
        except Exception:
            continue
        segs.append(((a.x, a.y), (b.x, b.y), (ta.x, ta.y), (tb.x, tb.y), pts))
    return segs


def _loops(segs):
    """Group segments into closed loops: [(chained segments, polygon points)]."""
    pool = list(segs)
    loops = []
    while pool:
        first = pool.pop(0)
        group = [first]
        changed = True
        while changed:
            changed = False
            ends = [g[0] for g in group] + [g[1] for g in group]
            for k, sg in enumerate(pool):
                if any(math.hypot(sg[0][0] - e[0], sg[0][1] - e[1]) < SJ.TOL or
                       math.hypot(sg[1][0] - e[0], sg[1][1] - e[1]) < SJ.TOL for e in ends):
                    group.append(pool.pop(k))
                    changed = True
                    break
        if len(group) == 1 and math.hypot(group[0][0][0] - group[0][1][0],
                                          group[0][0][1] - group[0][1][1]) < SJ.TOL:
            loops.append(([g[:4] for g in group], group[0][4]))     # full circle / closed spline
            continue
        try:
            # Points in the order the outline runs (not sorted around the centre, which scrambles
            # L / U / notched shapes and broke the inside tests).
            chained, poly = SJ.chain_points(group)
        except ValueError:
            continue
        loops.append((chained, poly))
    return loops


_inside = SJ.inside


def _outer(polys):
    """Indexes of the loops not inside any other loop (the pocket follows those; holes are filled)."""
    return [i for i, poly in enumerate(polys)
            if not any(j != i and _inside(poly[0], polys[j]) for j in range(len(polys)))]


def _outlines(copies, z):
    """The part's outer outlines at world Z, as point lists. Nothing is drawn in the job."""
    tbm = adsk.fusion.TemporaryBRepManager.get()
    plane = adsk.core.Plane.create(adsk.core.Point3D.create(0, 0, z), adsk.core.Vector3D.create(0, 0, 1))
    edges = []
    for b in copies:
        wire = tbm.planeIntersection(b, plane)
        if wire is not None:
            edges.extend(wire.edges)
    polys = [poly for _, poly in _loops(_segments(edges))]
    return [polys[i] for i in _outer(polys)]


# ------------------------------------------------------------------ the cut

RELIEF_TIP = ('End mill size: a circle the size of the relief end mill at each sharp corner.\n'
              'Drilled, sized to the corner: a hole just big enough that the end mill never runs into the corner. At a '
              'square corner it\'s smaller, so more of the wall is left to hold the part. Drill the holes first.')


def cut_jaws(design, jaw_bodies, held, depth, rest, tool_d, slices=3, fillet_r=0.0254, corner_cl=0.0254,
             blank=None, relief_style=SJ.RELIEF_MILL):
    """Cut the pocket into the jaw bodies. Returns (reliefs made, notes)."""
    root = design.rootComponent
    notes = []
    for sk in list(root.sketches):
        if sk.name.startswith(SK_PREFIX):
            sk.deleteMe()
    for pl in list(root.constructionPlanes):
        if pl.name.startswith(SK_PREFIX):
            pl.deleteMe()

    bodies = _part_bodies(design)
    if not bodies:
        raise RuntimeError('No Part component found in this job.')
    jaw_list = [jaw_bodies.item(j) for j in range(jaw_bodies.count)]
    pz_lo, pz_hi = _z_range(bodies)
    jz_lo, jz_hi = _z_range(jaw_list)
    # The pocket is wherever the part is inside the jaws: the overlap of their heights. Measured,
    # so it doesn't matter which way up the OP 2 stack sits in the design.
    band_lo, band_hi = max(pz_lo, jz_lo), min(pz_hi, jz_hi)
    if band_hi - band_lo < 1e-4:
        raise RuntimeError('The part does not reach into the jaws (part Z {} to {}, jaws Z {} to {}). '
                           'Check the depth.'.format(*[_L(design, v) for v in (pz_lo, pz_hi, jz_lo, jz_hi)]))
    # Which way is "into the jaws" (OP 2 down) in the job: toward the side the jaws extend to.
    sgn = 1 if (jz_hi - pz_hi) >= (pz_lo - jz_lo) else -1
    jaw_top = jz_lo if sgn > 0 else jz_hi             # jaw face the part enters through
    tip = pz_hi if sgn > 0 else pz_lo                  # deepest point of the part (boss tip)
    z_main = _main_face_z(bodies, sgn)
    if z_main is None or sgn * (z_main - jaw_top) <= 1e-4:
        z_main = tip
    d_main, d_tip = sgn * (z_main - jaw_top), sgn * (tip - jaw_top)
    try:
        copies = _copies(bodies)
        plan = SJ.levels(d_main, d_tip, slices, changes=[sgn * (z - jaw_top) for z in _change_heights(copies)])
    except ValueError as ex:
        raise RuntimeError(str(ex))
    looked = len(plan)
    # On parallels every section is cut right through, whatever its floor.
    keep = SJ.needed([(_outlines(copies, jaw_top + sgn * d), f if rest == REST_FLOOR else 0.0) for d, f in plan])
    plan = [plan[i] for i in keep]
    trail.step('soft jaws: part looked at in {} heights, cutting the outline at {} deep'.format(
        looked, ', '.join('{:.4f}'.format(d) for d, _ in plan)))
    boss = d_tip - d_main > 1e-4
    notes_band = 'Pocket {} deep to the part\'s resting face{}.'.format(
        _L(design, d_main), '; boss pocket {} deeper (+.010" clearance)'.format(_L(design, d_tip - d_main))
        if boss else '')
    small_r = SJ.relief_radius(tool_d)               # the smallest relief cut
    reliefs_made = 0
    cutters = []
    cusps = []
    for coll in (root.features.combineFeatures, root.features.extrudeFeatures):   # a previous run
        for f in [coll.item(i) for i in range(coll.count)]:
            if f.name.startswith(SK_PREFIX):
                try:
                    f.deleteMe()
                except Exception:
                    pass
    vol_before = _volume(jaw_list)
    seen = set()                     # (outline signature, floor) of slices already cut
    for k, (d_sec, d_floor) in enumerate(plan):
        zs = jaw_top + sgn * d_sec
        pin = root.constructionPlanes.createInput()
        pin.setByOffset(root.xYConstructionPlane, adsk.core.ValueInput.createByReal(zs))
        plane = root.constructionPlanes.add(pin)
        plane.name = SK_PREFIX + 'plane {}'.format(k + 1)
        plane.isLightBulbOn = False
        sk = root.sketches.add(plane)
        sk.name = SK_PREFIX + 'section {}'.format(k + 1)
        curves = []
        for b in bodies:
            try:
                ents = sk.projectCutEdges(b)
                curves.extend(ents.item(i) for i in range(ents.count))
            except Exception:
                pass
        if not curves:
            # projectCutEdges finds nothing for bodies in other components (a STEP sub-assembly
            # inside Part): slice temporary copies instead and draw the section ourselves.
            for b in bodies:
                try:
                    curves.extend(_section_into(sk, b, zs))
                except Exception as ex:
                    notes.append('Section {}: {}'.format(k + 1, ex))
        if not curves:
            notes.append('Section {} at Z {} found no part outline; the part spans Z {} to {}.'.format(
                k + 1, _L(design, zs), _L(design, pz_lo), _L(design, pz_hi)))
            sk.deleteMe()
            continue
        loops = _loops(_segments(curves))
        polys = [poly for _, poly in loops]
        outer = _outer(polys)
        holes = [i for i in range(len(polys)) if i not in outer]
        circles = []
        for i in outer:
            for c, r, cps in SJ.corner_reliefs(loops[i][0], tool_d, relief_style, corner_cl):
                sk.sketchCurves.sketchCircles.addByCenterRadius(adsk.core.Point3D.create(c[0], c[1], 0), r)
                circles.append((c, r))
                small_r = min(small_r, r)
                for q in cps:                             # where the bone breaks through: fillet later
                    w = sk.sketchToModelSpace(adsk.core.Point3D.create(q[0], q[1], 0))
                    cusps.append((w.x, w.y))
        reliefs_made += len(circles)

        cut = adsk.core.ObjectCollection.create()
        for pi in range(sk.profiles.count):
            prof = sk.profiles.item(pi)
            try:
                cen = prof.areaProperties().centroid
                pt = (cen.x, cen.y)
            except Exception:
                continue
            # Holes in the part are filled, not left standing as bosses in the jaw.
            in_part = any(_inside(pt, polys[i]) for i in outer)
            in_relief = any(math.hypot(pt[0] - c[0], pt[1] - c[1]) < r for c, r in circles)
            if in_part or in_relief:
                cut.add(prof)
        if cut.count == 0:
            notes.append('Section {}: nothing to cut.'.format(k + 1))
            continue
        # A straight-walled part gives the same outline at every section; cutting it again only
        # stacks identical faces on top of each other, which leaves the jaw geometry fragile.
        sig = []
        for ci in range(cut.count):
            try:
                ap = cut.item(ci).areaProperties()
                sig.append((round(ap.area, 5), round(ap.centroid.x, 4), round(ap.centroid.y, 4)))
            except Exception:
                sig.append(None)
        sig = (tuple(sorted(sig, key=str)), round(d_floor, 5))
        if sig in seen:
            trail.step('soft jaws: section {} same as one already cut, skipped'.format(k + 1))
            sk.isVisible = False
            continue
        seen.add(sig)
        # The pocket as a solid cutter through the band (new body), cut from the jaws by Combine.
        ext_in = root.features.extrudeFeatures.createInput(cut, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
        if rest == REST_FLOOR:
            depth_k = d_floor
        else:
            # Parallels: from the jaw top right through the jaws.
            depth_k = (jz_hi - jz_lo) + 1.0
        # From the jaw top, depth_k into the jaws, whichever way that is in the job.
        z_start = jaw_top if sgn > 0 else jaw_top - depth_k
        ext_in.startExtent = adsk.fusion.OffsetStartDefinition.create(
            adsk.core.ValueInput.createByReal(z_start - zs))
        ext_in.setDistanceExtent(False, adsk.core.ValueInput.createByReal(depth_k))
        try:
            feat = root.features.extrudeFeatures.add(ext_in)
            feat.name = SK_PREFIX + 'cutter {}'.format(k + 1)
            for bi in range(feat.bodies.count):
                cutters.append(feat.bodies.item(bi))
        except Exception as ex:
            notes.append('Section {} cutter failed: {}'.format(k + 1, ex))
        sk.isVisible = False
    # Cut each jaw inside its own component: subtract temporary copies of the cutters (moved into
    # the jaw's coordinates) from a copy of the jaw, then swap the jaw body for the result. Nothing
    # crosses components, which Fusion's Combine refused to do here.
    jaws_cut = 0
    if cutters:
        tbm = adsk.fusion.TemporaryBRepManager.get()
        for jb in jaw_list:
            try:
                _cut_jaw(tbm, jb, cutters, cusps, fillet_r, small_r, notes, blank)
                jaws_cut += 1
            except Exception as ex:
                notes.append('Pocket cut into a jaw failed: {}'.format(ex))
        for i, c in enumerate(cutters):
            try:
                c.name = SK_PREFIX + 'cutter body {}'.format(i + 1)
                c.isLightBulbOn = False
            except Exception:
                pass
        jaw_list = _fresh_jaws(jaw_list)
    vol_after = _volume(jaw_list)
    if blank is None and vol_before is not None and vol_after is not None and vol_before - vol_after < 1e-6:
        notes.append('The jaws did not lose any material (volume {:.4f} before and after). The cutters are '
                     'kept as hidden bodies named "QS softjaw cutter body".'.format(vol_before))
    if reliefs_made == 0 and not notes:
        notes.append('No sharp corners found to relieve.')
    notes.insert(0, notes_band)
    return reliefs_made, notes, jaws_cut, len(jaw_list)


_REPLACED = '__replaced__'


def _cut_jaw(tbm, jaw_proxy, cutters, cusps=(), fillet_r=0.0, bone_r=0.1, notes=None, blank=None):
    """Subtract the cutters from one jaw, working in the jaw's own component."""
    native = jaw_proxy.nativeObject or jaw_proxy
    comp = native.parentComponent
    occ = jaw_proxy.assemblyContext
    to_jaw = occ.transform2.copy() if occ is not None else adsk.core.Matrix3D.create()
    to_jaw.invert()                                   # world -> the jaw component's coordinates
    tool = None
    for c in cutters:
        t = tbm.copy(c)
        tbm.transform(t, to_jaw)
        if tool is None:
            tool = t
        else:
            tbm.booleanOperation(tool, t, adsk.fusion.BooleanTypes.UnionBooleanType)
    # Start from the uncut blank when we have it, so re-cutting doesn't cut into the old pocket.
    if blank is not None and not _same_box(blank, native):
        blank = None                                      # another body in the jaw file (a screw...)
    result = tbm.copy(blank) if blank is not None else tbm.copy(native)
    tbm.booleanOperation(result, tool, adsk.fusion.BooleanTypes.DifferenceBooleanType)
    name = native.name
    # Preferred: swap the geometry inside the base feature the jaw copy already lives in. Same
    # body, one feature, no Remove: the jaw stays a plain body CAM can use as a model.
    owner = _owning_base_feature(comp, native)
    trail.step('soft jaws: {} base feature: {}'.format(native.name, owner.name if owner else 'none found'))
    swapped = False
    if owner is not None:
        for f in list(comp.features.filletFeatures):      # the previous cut's fillets
            if f.name.startswith(SK_PREFIX):
                try:
                    f.deleteMe()
                except Exception:
                    pass
        try:
            owner.startEdit()
            # updateBody wants the base feature's SOURCE body: per the API docs, those are what the
            # feature's `bodies` returns while it is in edit mode (sourceBodies came back empty).
            trail.step('soft jaws: {} open to edit'.format(name))
            src = None
            cands = []
            for coll in ('bodies', 'sourceBodies'):
                try:
                    c = getattr(owner, coll)
                    cands = [c.item(k) for k in range(c.count)]
                except Exception:
                    cands = []
                if cands:
                    break
            src = next((b for b in cands if b.name == native.name), None) or (cands[0] if len(cands) == 1 else None)
            if src is None:
                raise RuntimeError('no matching source body ({} in the feature)'.format(len(cands)))
            if owner.updateBody(src, result) is False:
                raise RuntimeError('Fusion refused the updated body')
            trail.step('soft jaws: {} swapped, closing the edit'.format(name))
            owner.finishEdit()
            swapped = True
            trail.step('soft jaws: {} cut in its own base feature'.format(name))
        except Exception as ex:
            try:
                owner.finishEdit()
            except Exception:
                pass
            trail.step('soft jaws: in-place cut failed ({})'.format(ex))
    if not swapped:
        # No new body + Remove fallback any more: setups point at this body, and replacing it
        # leaves them pointing at a removed body (which takes Fusion down).
        raise RuntimeError('{} could not be cut in place (it isn\'t a copied soft jaw). Run Build Job '
                           'again so the soft jaws are brought in as copies, then Soft Jaws.'.format(name))
    cut_body = native
    if cusps and fillet_r > 0:
        try:
            n = _fillet_cusps(comp, cut_body, to_jaw, cusps,
                              fillet_r, 0.6 * bone_r)
            if n == 0 and notes is not None:
                notes.append('Dog-bone edges not found on one jaw; no fillets there.')
        except Exception as ex:
            if notes is not None:
                notes.append('Dog-bone fillets failed on one jaw: {}'.format(ex))
    try:
        body = cut_body
        areas = [body.faces.item(i).area for i in range(body.faces.count)]
        tiny = sum(1 for a in areas if a < 1e-4)          # under ~0.0016 sq in
        trail.step('soft jaws: {} cut: {} faces, {} edges, smallest face {:.2e} cm2, {} tiny'.format(
            name, body.faces.count, body.edges.count, min(areas) if areas else 0, tiny))
        if tiny and notes is not None:
            notes.append('{}: {} tiny face(s) in the cut jaw; CAM may struggle with it.'.format(name, tiny))
    except Exception:
        pass


def _fillet_cusps(comp, body, to_jaw, cusps, radius, tol):
    """Fillet the straight edges along the pocket depth where the dog-bones meet the walls."""
    zc = adsk.core.Vector3D.create(0, 0, 1)
    zc.transformBy(to_jaw)
    zc.normalize()
    pts = []
    for x, y in cusps:
        p = adsk.core.Point3D.create(x, y, 0)
        p.transformBy(to_jaw)
        pts.append(p)
    edges = adsk.core.ObjectCollection.create()
    for e in body.edges:
        g = e.geometry
        if g.objectType.split('::')[-1] != 'Line3D':
            continue
        d = g.startPoint.vectorTo(g.endPoint)
        if d.length < 1e-6:
            continue
        d.normalize()
        if abs(d.dotProduct(zc)) < 0.999:
            continue                                      # only edges running down the pocket
        m = g.startPoint
        for p in pts:
            v = p.vectorTo(m)
            along = v.dotProduct(zc)
            off = math.sqrt(max(0.0, v.length ** 2 - along ** 2))
            if off < tol:
                edges.add(e)
                break
    if edges.count == 0:
        return 0
    fi = comp.features.filletFeatures.createInput()
    rad = adsk.core.ValueInput.createByReal(radius)
    try:
        fi.edgeSetInputs.addConstantRadiusEdgeSet(edges, rad, False)
    except Exception:
        fi.addConstantRadiusEdgeSet(edges, rad, False)
    f = comp.features.filletFeatures.add(fi)
    f.name = SK_PREFIX + 'bone fillets'
    return edges.count


def _owning_base_feature(comp, body):
    """The base feature a copied jaw's body came from. Fusion doesn't hand back the same object
    for the same body, so match by entity token, then by name, then 'the only base feature'."""
    feats = [f for f in comp.features.baseFeatures if not f.name.startswith(SK_PREFIX)] or \
        list(comp.features.baseFeatures)
    try:
        token = body.entityToken
    except Exception:
        token = None
    for f in feats:
        try:
            for b in f.bodies:
                if b == body or (token and b.entityToken == token):
                    return f
        except Exception:
            pass
    for f in feats:
        try:
            if any(b.name == body.name for b in f.bodies):
                return f
        except Exception:
            pass
    return feats[0] if len(feats) == 1 else None


def _same_box(a, b, tol=1e-3):
    try:
        ba, bb = a.boundingBox, b.boundingBox
        return all(abs(x - y) < tol for x, y in zip(
            (ba.minPoint.x, ba.minPoint.y, ba.minPoint.z, ba.maxPoint.x, ba.maxPoint.y, ba.maxPoint.z),
            (bb.minPoint.x, bb.minPoint.y, bb.minPoint.z, bb.maxPoint.x, bb.maxPoint.y, bb.maxPoint.z)))
    except Exception:
        return False


def _blank_jaw(lib, stack):
    """The uncut soft jaw blank (largest body of the jaw's library file), from this computer's
    offline copy or the file itself; None when it can't be had (then the jaw itself is cut)."""
    from . import fusion_stack, fusion_fixcache as fc
    try:
        urn = stack['jaws']['urn']
        entry = lib.item(urn) or {}
        got = fc.load(urn)
        if got is None:
            df = fusion_stack._find_file(urn, entry.get('name', 'jaw'))
            got = fusion_stack._fixture_copy(urn, entry.get('name', 'jaw'), df)
        bodies = [tb for _, tb in got[0]]
        return max(bodies, key=lambda b: b.volume) if bodies else None
    except Exception as ex:
        trail.step('soft jaws: no blank copy ({}), cutting the jaw as it is'.format(ex))
        return None


def _keep_uncut(jaw_list, blank, cut_before):
    """Give each jaw its hidden uncut copy (the OP2 Softjaws stock) before the pocket is cut. Jaws Build
    placed have one already; this is for jobs built before that. blank: the library's jaw. cut_before: these
    jaws may have a pocket, so without the blank there's nothing uncut to copy."""
    from . import fusion_stack
    tbm = adsk.fusion.TemporaryBRepManager.get()
    by_jaw = {}
    for jb in jaw_list:
        occ = jb.assemblyContext
        if occ is not None and not fusion_stack.uncut_bodies(occ):
            by_jaw.setdefault(occ.fullPathName, []).append(jb.nativeObject or jb)
    for bodies in by_jaw.values():
        from_blank = [blank is not None and _same_box(blank, b) for b in bodies]
        if cut_before and not any(from_blank):
            trail.step('soft jaws: no uncut copy for {} (already cut, no blank)'.format(bodies[0].name))
            continue
        fusion_stack.add_uncut(bodies[0].parentComponent,
                               [tbm.copy(blank if same else b) for b, same in zip(bodies, from_blank)])
        trail.step('soft jaws: uncut copy of {} kept as stock'.format(bodies[0].name))


def _fresh_jaws(jaw_list):
    """Jaw bodies as they are now (the cut replaced each body), for the volume check."""
    out = []
    for jb in jaw_list:
        occ = jb.assemblyContext
        if occ is None:
            continue
        out.extend(b for b in occ.bRepBodies if b.isSolid and b.isVisible and not SJ.is_uncut(b.name))
    return out


def _volume(bodies):
    try:
        return sum(b.physicalProperties.volume for b in bodies)
    except Exception:
        return None


# ------------------------------------------------------------------ command

def cutting_zero(design, lib, stack):
    """(WCS choice, work offset) for the OP2 Softjaws setup, or None for the top of the jaws."""
    from . import fusion_setup
    from . import defaults as qd
    from .fusion_register import load_config
    machine = lib.machines.get(stack.get('machine'))
    return softjaw_zero(_job(design), machine, fusion_setup.op1_offset_now(), qd.op1_wcs(machine, load_config()))


class _Controller(object):
    def __init__(self, cmd):
        self.cmd = cmd
        self.inputs = cmd.commandInputs
        self.design = active_design()
        self.lib = open_library()
        from . import fusion_move
        job, frames, _ = fusion_move.records(self.design) if self.design else ({}, {}, {})   # with the parameters as they are now
        base = self.lib.stack(job.get('stack_op2'))
        # With the jaws picked for this job in Build Job, not just the stack's own.
        self.stack = with_shift(jc.with_jaws(base, jc.saved(job, 'op2', base)), saved_shift(job, 'op2'))
        self.jaw = self.lib.item(self.stack['jaws']['urn']) if self.stack and self.stack.get('jaws') else None
        self.held = frames.get('op2')
        self.saved = job.get('softjaw') or {}
        # Orient's Jaw gap; older jobs: the gap last cut at, then where Orient put the jaws.
        self.gap = job.get('op2_gap') or self.saved.get('opening_cm') or _widths(self.design).get('op2') or 2.54

    def problem(self):
        if self.design is None:
            return 'Open a QuickStack job first.'
        job = _job(self.design)
        if qo.start_count(job, built=True) < 2:
            return 'This job has OP 1 only. In Build Job set Setups to 2 and pick an OP 2 stack first.'
        if qo.pose(job.get('op2_pose')) != qo.POSE_TOP:
            return ('Soft Jaws cuts the pocket for OP 2 sitting "{}" (the usual flip). This job has OP 2 '
                    'on "{}": cut these jaws by hand.'.format(qo.pose_label(qo.POSE_TOP),
                                                              qo.pose_label(job.get('op2_pose'))))
        if not self.stack:
            return 'This job has no OP 2 stack. Pick one in Build Job first.'
        if self.jaw is None or self.jaw['kind'] != nm.SOFT_JAW:
            return ('OP 2 on the stack "{}" does not use soft jaw blanks in this job. Pick them in Build Job '
                    'first.'.format(self.stack['name']))
        if not self.held:
            return 'Run Build Job once with this OP 2 stack, then Soft Jaws.'
        return None

    def build(self):
        i = self.inputs
        err = self.problem()
        if err:
            _fit_rows(i.addTextBoxCommandInput('err', '', err, 3, True), err, INFO_CHARS)
            self.cmd.isOKButtonVisible = False
            return
        units = self.design.unitsManager.defaultLengthUnits
        V = lambda key, label, cm: i.addValueInput(key, label, units, adsk.core.ValueInput.createByReal(cm))
        V('depth', 'Part depth in the jaws', self.saved.get('depth_cm', 0.635))
        rest = i.addDropDownCommandInput('rest', 'Part rests', adsk.core.DropDownStyles.TextListDropDownStyle)
        for lab in (REST_FLOOR, REST_PARALLELS):
            rest.listItems.add(lab, lab == self.saved.get('rest', REST_FLOOR))
        from . import defaults as qd
        from .fusion_register import load_config
        V('tool', 'Corner relief end mill', self.saved.get('tool_cm') or qd.get(load_config())['relief_tool_cm'])
        style = i.addDropDownCommandInput('relief_style', 'Relief style', adsk.core.DropDownStyles.TextListDropDownStyle)
        now = SJ.start_style(self.saved, qd.get(load_config())['relief_style'])
        for key, lab in SJ.RELIEF_LABELS:
            style.listItems.add(lab, key == now)
        style.tooltip = RELIEF_TIP
        V('corner_cl', 'Relief clearance past part corners', self.saved.get('corner_cl_cm', 0.0254))
        V('fillet', 'Fillet where reliefs meet walls', self.saved.get('fillet_cm', 0.0254))
        V('opening', 'Jaw gap when cutting', self.gap).tooltip = (
            'How far apart the jaws sit when the pocket is cut. Starts at Build Job\'s Jaw gap; a change here is '
            'saved there too.')
        i.addIntegerSpinnerCommandInput('slices', 'Sections through the depth', 1, 9, 1, self.saved.get('slices', 3)).tooltip = (
            'QuickStack always looks at the part wherever its shape changes. This adds evenly spaced looks in '
            'between, for a part with curved sides.')
        info = ('Stack: {} · jaws: {}. Zero clearance; reliefs only at the part\'s sharp corners.'
                .format(self.stack['name'], self.jaw['name']))
        _fit_rows(i.addTextBoxCommandInput('info', '', info, 3, True), info, INFO_CHARS)
        self.cmd.setDialogInitialSize(500, 360)

    def _zero(self):
        """(WCS choice, work offset) for the OP2 Softjaws setup, or None for the top of the jaws."""
        return cutting_zero(self.design, self.lib, self.stack)

    def _link(self, opening, held, shift):
        """OP 2 back on its parameters after its jaws were set. Returns notes."""
        from . import fusion_move, fusion_stack
        now = fusion_move.now(self.design)             # the other ops stay linked meanwhile
        try:
            turn = fusion_stack.held_turn(self.design, self.lib, self.stack, opening, 'op2', held)
        except Exception as ex:
            trail.step('parameters: op2 not read ({})'.format(ex))
            turn = None
        if not turn:
            return []
        jaws = fusion_stack.jaw_slides(self.design, self.lib, self.stack, opening, 'op2')
        return fusion_move.link_one(self.design, 'op2', shift, turn, now, jaws)

    def execute(self):
        from . import fusion_stack
        i = self.inputs
        depth, tool = i.itemById('depth').value, i.itemById('tool').value
        opening, slices = i.itemById('opening').value, i.itemById('slices').value
        rest = i.itemById('rest').selectedItem.name
        um = self.design.unitsManager
        err, gap_warning = 'Enter a jaw gap bigger than 0.', None
        if opening > 0:
            range_note = self.lib.range_note(self.stack)
            err, gap_warning = SJ.check_gap(opening, _width_across(self.design, self.held),
                                            self.lib.clamp_range(self.stack), auto=False,
                                            unsure=range_note is not None,
                                            fmt=lambda cm: um.formatInternalValue(cm, um.defaultLengthUnits, True))
        if err:
            _ui().messageBox('Nothing was cut. ' + err[0].upper() + err[1:], 'QuickStack Soft Jaws')
            return
        trail.start('Soft Jaws')
        held = _measured_held(self.design, self.held)
        from . import fusion_setup
        trail.step('soft jaws: placing OP 2 jaws at {:.4f} cm opening, depth {:.4f}'.format(opening, depth))
        # Preferred: move the OP 2 stack that's already there and re-cut the same jaw bodies, so
        # OP 2 (and OP2 Softjaws) keep pointing at bodies that exist. Rebuilding it left OP 2
        # pointing at deleted jaws, which Fusion can't recover from.
        moved, failed = None, False
        from . import fusion_move
        fusion_move.unlink(self.design, ('op2',), keep=True)      # still on its joints: moved by their numbers
        if fusion_stack.jaws_are_copies(self.design, 'op2'):
            try:
                moved = fusion_stack.reposition_stack(self.design, self.lib, self.stack, opening, depth,
                                                      key='op2', held=held)
            except Exception as ex:
                failed = True
                trail.step('soft jaws: moving the stack failed ({}), rebuilding'.format(ex))
        else:
            trail.step('soft jaws: jaws are not separate copies (older job), rebuilding the OP 2 stack')
        if moved is None:
            # It has to be built again: check its fixtures BEFORE the old stack is taken out.
            problem = fusion_stack.stack_problem(self.lib, self.stack)
            if problem:
                fusion_move.release(self.design, 'op2')
                fusion_move.forget(self.design, 'op2')
                _ui().messageBox('The soft jaws were not cut: the OP 2 stack "{}" has to be placed again, and it '
                                 'can\'t be right now. The old one was not taken out.\n\n{}{}'.format(
                                     self.stack['name'], problem,
                                     '\n\nQuickStack tried to move the old one first, so press Undo (Ctrl/Cmd+Z) '
                                     'to be sure it is back in place.' if failed else ''), 'QuickStack Soft Jaws')
                return
        self.rebuilt = moved is None
        self.retired_old = False
        if self.rebuilt:
            if fusion_setup.has_setups(adsk.core.Application.get()):
                # The old stack is hidden, not deleted: OP 2 / OP2 Softjaws may still point at it.
                self.retired_old = fusion_stack.retire_stack(self.design, 'op2')
            else:
                fusion_stack.remove_stack(self.design, 'op2')
            fusion_stack.place_stack(self.design, self.lib, self.stack, opening, depth, key='op2', held=held)
        self.held = held
        shift = saved_shift(_job(self.design), 'op2')

        from . import defaults as qd
        from .fusion_register import load_config
        fusion_stack.show_op(self.design, 'op2', only=qd.show_first_op(load_config()))
        group = fusion_stack._group(self.design, create=False, key='op2')
        jaws = adsk.core.ObjectCollection.create()
        for occ in list(group.component.occurrences):
            a = occ.attributes.itemByName(ATTR, fusion_stack.ROLE_ATTR)
            if a and a.value.startswith('jaw'):
                trail.step('soft jaws: making {} local'.format(a.value))
                try:
                    occ.breakLink()
                except Exception:
                    pass
                proxy = occ.createForAssemblyContext(group)
                for b in proxy.bRepBodies:
                    if not SJ.is_uncut(b.name):
                        jaws.add(b)
        if jaws.count == 0:
            fusion_move.release(self.design, 'op2')
            fusion_move.forget(self.design, 'op2')
            _ui().messageBox('No soft jaws found in the OP 2 stack.', 'QuickStack Soft Jaws')
            return
        by_occ = {}
        for k in range(jaws.count):
            occ = jaws.item(k).assemblyContext
            if occ is not None:
                by_occ[occ.fullPathName] = occ.component.entityToken
        if len(set(by_occ.values())) < len(by_occ):
            # Both jaws share one component: cutting one would cut (or overwrite) the other.
            fusion_move.release(self.design, 'op2')
            fusion_move.forget(self.design, 'op2')
            _ui().messageBox('Both soft jaws are the same component here, so they can\'t be cut separately. '
                             'Run Build Job again (the jaws are then brought in as separate copies), then '
                             'Soft Jaws.', 'QuickStack Soft Jaws')
            return
        trail.step('soft jaws: cutting the pocket')
        fillet = max(0.0, i.itemById('fillet').value)
        corner_cl = max(0.0, i.itemById('corner_cl').value)
        style = {lab: key for key, lab in SJ.RELIEF_LABELS}[i.itemById('relief_style').selectedItem.name]
        blank = _blank_jaw(self.lib, self.stack)
        try:
            _keep_uncut([jaws.item(k) for k in range(jaws.count)], blank,
                        cut_before=bool(self.saved.get('opening_cm')) and not self.rebuilt)
        except Exception as ex:                       # the setup says so: its stock is a box then
            fusion_setup.clear_api_error()
            trail.step('soft jaws: uncut copies not made ({})'.format(ex))
        made, notes, jaws_cut, jaw_total = cut_jaws(self.design, jaws, self.held, depth, rest, tool, slices,
                                                    fillet, corner_cl, blank=blank, relief_style=style)
        link_notes = self._link(opening, held, shift)
        replaced = any(n.startswith(_REPLACED) for n in notes)
        notes = link_notes + [n for n in notes if not n.startswith(_REPLACED)]
        if gap_warning:
            notes.append(gap_warning)
            if range_note:
                notes.append(range_note)

        job = _job(self.design)
        job['softjaw'] = {'depth_cm': depth, 'rest': rest, 'tool_cm': tool, 'opening_cm': opening,
                          'fillet_cm': fillet, 'corner_cl_cm': corner_cl, 'relief_style': style,
                          'slices': slices, 'cut_shift': list(shift or (0.0, 0.0, 0.0))}
        # Orient must see the gap the jaws are really at, or its next run would move them off their cut.
        job['op2_gap'], job['op2_gap_set'] = opening, True
        self.design.attributes.add(ATTR, 'extra_widths', json.dumps(dict(_widths(self.design), op2=opening)))
        self.design.attributes.add(ATTR, 'job', json.dumps(job))
        if fusion_setup.has_setups(adsk.core.Application.get()) and self.rebuilt:
            # New stack (the old one is hidden): OP 2 gets it as its fixtures after this closes.
            fusion_setup.queue_fixtures(fusion_setup.OP2_NAME, 'op2')
            if self.retired_old:
                notes.append('The OP 2 stack had to be rebuilt. The old one is deleted after you close this message.')
        try:
            # A NEW setup, made inside the command like Orient's new setups (which have always
            # worked); generating from the after-close step took Fusion down.
            notes += ['OP2 Softjaws: ' + n for n in fusion_setup.build_softjaw_setup(self.design, self._zero(), cut=jaws_cut > 0)]
        except Exception as ex:
            notes.append('OP2 Softjaws setup not made: {}'.format(ex))
        try:
            notes += fusion_setup.name_programs(self.design, 'softjaw')
        except Exception as ex:
            notes.append('Program number not filled in: {}'.format(ex))
        try:
            notes += fusion_setup.write_workholding(self.design, self.lib, {'op2': self.stack, 'softjaw': self.stack})
        except Exception as ex:
            notes.append('⚠ Workholding not written in the setup notes: {}'.format(ex))
        try:
            from .fusion_job import _save
            try:
                from .fusion_job import _center_view, _hide_rigging
                _hide_rigging(self.design)        # the re-placed OP 2 stack brings its origins back
                fusion_setup.activate_op('softjaw')
                _center_view(self.design)
            except Exception:
                pass
            trail.step('soft jaws: saving')
            where = _save(self.design, 'QuickStack: soft jaws')
            if 'NOT SAVED' in where or 'refused' in where:
                notes.append(where.strip())
        except Exception as ex:
            notes.append('The job was NOT saved: {}. Save it yourself.'.format(ex))
        trail.step('soft jaws: done')
        um = self.design.unitsManager
        f = lambda cm: um.formatInternalValue(cm, um.defaultLengthUnits, True)
        if jaws_cut == 0:
            msg = ('✖ The soft jaws were NOT cut (0 of {} jaws). See below, fix it and run Soft Jaws again.'
                   .format(jaw_total))
        elif jaws_cut < jaw_total:
            msg = ('⚠ Only {} of {} jaws were cut: {} deep, {} relief corner(s) for a {} end mill. See below.'
                   .format(jaws_cut, jaw_total, f(depth), made, f(tool)))
        else:
            msg = 'Soft jaws cut: {} deep, {} relief corner(s) for a {} end mill, jaws at {} opening.'.format(
                f(depth), made, f(tool), f(opening))
            if style == SJ.RELIEF_DRILLED and made:
                msg += ' Drilled reliefs: {} at a square corner.'.format(f(round(SJ.square_drill(tool, corner_cl), 3)))
        if notes:
            msg += '\n\nCheck:\n' + '\n'.join(notes)
        trail.step('soft jaws: message: ' + msg.replace('\n', ' | '))
        _ui().messageBox(msg, 'QuickStack Soft Jaws')


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        try:
            ctl = _Controller(args.command)
            ctl.build()

            class Execute(adsk.core.CommandEventHandler):
                def notify(self, a):
                    from . import fusion_setup
                    try:
                        with fusion_setup.executing():
                            ctl.execute()
                    except Exception:
                        _ui().messageBox('Soft Jaws failed:\n' + traceback.format_exc(), 'QuickStack')

            h = Execute()
            args.command.execute.add(h)
            _handlers.append(h)
        except Exception:
            _ui().messageBox(traceback.format_exc(), 'QuickStack')


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Soft Jaws', 'Cut the OP 2 soft jaws to hold the part: zero clearance, relief corners.',
        os.path.join(resources, 'softjaws'))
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
