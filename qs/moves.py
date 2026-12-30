"""Each op's Adjust position as parameters of the job: names, joint formulas, and catching the job's
records up after a parameter was changed in Fusion. No Fusion dependency (tested).

OP 1's stock hangs on a joint whose offsets are OP1_X / OP1_Y / OP1_Z. Prep and OP 2 and later hold a
part that is already in place, so there the stack's pieces are one rigid group on one joint and moves the other way; it
also follows OP 1's parameters, since those move the part."""

import json
import math

AXES = 'XYZ'
COMMENT = 'QuickStack: '
_IDENT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def param_names(key):
    """('OP2_X', 'OP2_Y', 'OP2_Z') for 'op2'; Prep_X ... for 'prep'."""
    head = 'Prep' if key == 'prep' else key.upper()
    return tuple('{}_{}'.format(head, a) for a in AXES)


def comment(key, axis):
    label = 'Prep' if key == 'prep' else 'OP ' + key[2:]
    return '{}moves what {} holds along the machine\'s {} (Adjust position)'.format(COMMENT, label, axis)


def stock_terms():
    """World X, Y and Z of OP 1's stock."""
    return [[(1.0, name)] for name in param_names('op1')]


def along(terms, frame_rot):
    """World terms as a joint's own offsets: along the X, Y and Z of its frame (the columns of frame_rot)."""
    out = []
    for i in range(3):
        total = {}
        for r in range(3):
            for c, name in terms[r]:
                total[name] = total.get(name, 0.0) + frame_rot[r][i] * c
        out.append([(c, name) for name, c in total.items()])
    return out


def stack_terms(key, base_rot, follow_op1):
    """World X, Y and Z of a later op's (or Prep's) stack. base_rot turns that op's machine axes into the
    job's: the stack goes the other way, so the part ends up moved by the op's parameters.
    follow_op1: False, True, or which of OP 1's axes have parameters ('XY' on a dovetail fixture)."""
    follow = AXES if follow_op1 is True else follow_op1 or ''
    names, op1 = param_names(key), param_names('op1')
    return [([(1.0, op1[i])] if AXES[i] in follow else []) + [(-base_rot[i][j], names[j]) for j in range(3)]
            for i in range(3)]


# The block on a dovetail fixture: OP1_X and OP1_Y move the block and the part, and the dovetail stays with
# the fixture. These are the sketch dimensions, all from the middle of the fixture, that place the block.
BLOCK_DIMS = {'x+': 'StockX / 2 + ({x})', 'y+': 'StockY / 2 + ({y})',
              'line x+': 'StockX / 2 + {past} + ({x})', 'line x-': 'StockX / 2 + {past} - ({x})'}


def block_formula(tag, along_block=None, past=0.3):
    """The formula for one of BLOCK_DIMS. along_block: the shift's terms along the block's X and Y (moves.along),
    or None for a block in the middle. past: how far (cm) the guide lines run past the block."""
    x, y = [formula(t) for t in along_block[:2]] if along_block else ('0 mm', '0 mm')
    return BLOCK_DIMS[tag].format(x=x, y=y, past='{:g} mm'.format(round(past * 10, 6)))


def turned_back(shift, degrees):
    """The machine's (x, y) shift along a block that sits turned by `degrees`."""
    a = math.radians(degrees)
    x, y = (shift or (0.0, 0.0))[:2]
    return x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a)


def jaws_param(key):
    """'OP1_Jaws': how far apart this op's jaws are."""
    return ('Prep' if key == 'prep' else key.upper()) + '_Jaws'


def jaws_comment(key, soft):
    label = 'Prep' if key == 'prep' else 'OP ' + key[2:]
    return '{}{} (Build Job)'.format(COMMENT, label + '\'s soft jaw gap' if soft else 'what {}\'s jaws close on'.format(label))


def is_soft_gap(comment, key):
    """Is this an op's soft jaw gap parameter? Without the command's name at the end: jobs built before 0.58.7
    say (Orient Part)."""
    return (comment or '').rsplit(' (', 1)[0] == jaws_comment(key, True).rsplit(' (', 1)[0]


def slide(at, wider, w):
    """How a jaw's joint to its vise or chuck moves with the opening: (start, per cm of opening, degrees).
    at / wider: the jaw's bolt point from the middle of the vise (4x4) at opening w and at w + 1 cm.
    ValueError when a joint's offsets and angle can't do it."""
    if abs(at[2][2] - 1.0) > 1e-6 or any(abs(at[r][c] - wider[r][c]) > 1e-6 for r in range(3) for c in range(3)):
        raise ValueError('the jaw tips or turns as it opens')
    per = [wider[r][3] - at[r][3] for r in range(3)]
    return [at[r][3] - per[r] * w for r in range(3)], per, math.degrees(math.atan2(at[1][0], at[0][0]))


def slide_formula(start, per, name):
    """'1.25 cm - 0.5 * OP1_Jaws'."""
    return plus(start, [(per, name)])


def plus(cm, terms):
    """The formula for terms, plus a fixed distance."""
    text = formula(terms)
    if abs(cm) < 1e-7:
        return text
    fixed = '{:.7f} cm'.format(cm)
    return fixed if not _clean(terms) else '{} + ({})'.format(fixed, text)


def jaws_caught_up(job, widths, now):
    """(job, extra_widths) as they'd be had the jaw openings been typed in Build Job. now: {op key: (cm, soft)}.
    Prep's and OP 1's jaws always close on the stock, so only later ops have one to type."""
    job, widths = dict(job or {}), dict(widths or {})
    for k, (w, soft) in now.items():
        if k in ('op1', 'prep') or widths.get(k) is None or abs(widths[k] - w) < 1e-5:
            continue
        widths[k] = w
        if soft:
            job[k + '_gap'], job[k + '_gap_set'] = w, True
        else:
            job[k + '_grip'] = w
    return job, widths


def _clean(terms):
    out = []
    for c, name in terms:
        c = round(c, 9)
        if abs(c) > 1e-6:
            out.append((c, name))
    return out


def formula(terms):
    """'OP1_X - OP2_X', '0.5 * OP2_X - 0.8660254 * OP2_Y', or '0 mm'."""
    text = ''
    for c, name in _clean(terms):
        size = name if abs(abs(c) - 1.0) < 1e-6 else '{:.9f}'.format(abs(c)).rstrip('0').rstrip('.') + ' * ' + name
        text += (' - ' if c < 0 else ' + ') + size if text else ('-1 * ' + size if c < 0 else size)
    return text or '0 mm'


def value(terms, values):
    """The formula's value in cm; values: {parameter name: cm}."""
    return sum(c * values.get(name, 0.0) for c, name in _clean(terms))


def values(shifts):
    """{parameter name: cm} from {op key: (x, y, z) or None}."""
    return {n: float(v) for k, s in shifts.items() for n, v in zip(param_names(k), s or (0.0, 0.0, 0.0))}


def same(a, b):
    a, b = a or (0.0, 0.0, 0.0), b or (0.0, 0.0, 0.0)
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def caught_up(job, held, sigs, now, saved_shift):
    """(job, held_frames, extra_sigs) as they'd be had the parameters' values been typed in Adjust position.

    now: {op key: (x, y, z) cm} for the ops linked to parameters. Copies: nothing given is changed."""
    job, held, sigs = dict(job or {}), dict(held or {}), dict(sigs or {})
    if 'op1' in now:
        was = saved_shift(job, 'op1') or (0.0, 0.0, 0.0)
        by = [a - b for a, b in zip(now['op1'], was)]
        if any(abs(v) > 1e-9 for v in by):             # the part moved, and every later stack with it
            for k, m in held.items():
                if m:
                    held[k] = [[row[0], row[1], row[2], row[3] + (by[r] if r < 3 else 0.0)] for r, row in enumerate(m)]
    for k, s in now.items():
        if same(s, saved_shift(job, k)):
            continue
        job[k + '_shift'] = [float(v) for v in s] if any(abs(v) > 1e-9 for v in s) else None
        job.pop(k + '_raise', None)
        if sigs.get(k):
            try:
                sig = json.loads(sigs[k])
            except ValueError:
                continue
            if job[k + '_shift']:
                sig['shift'] = [round(v, 6) for v in job[k + '_shift']]
            else:
                sig.pop('shift', None)
            sigs[k] = json.dumps(sig, sort_keys=True)
    return job, held, sigs


def recut(softjaw, shift, gap=None):
    """Were the soft jaws cut with OP 2's part somewhere else, or at another jaw gap? (Unknown for jaws cut
    before 0.52.0: no.)"""
    if not softjaw or 'cut_shift' not in softjaw:
        return False
    cut_at = softjaw.get('opening_cm')
    return not same(softjaw['cut_shift'], shift) or bool(gap and cut_at and abs(gap - cut_at) > 1e-4)
