"""Jaw choices for one job: which jaws, their position, reversed, the step and how many, picked in
Build Job under each op's stack. No Fusion dependency (tested).

A stack is the machine, plate and vise or chuck, with the jaw setup it starts at. A job can use the
same stack another way. Only what differs from the stack is saved with the job, so a later edit to the
stack still reaches everything the job didn't change, and the library's stack is never changed."""

from . import names as nm
from .library import is_job_stack

KEYS = ('urn', 'position', 'reversed', 'seat', 'count')


def _positions(lib, holder):
    """Position R is the A seats with the jaws turned around, so it's offered as Reversed jaws."""
    every = lib.jaw_positions(holder)
    return [p for p in every if p != 'R'] or every


def _holder(lib, stack):
    h = lib.item((stack or {}).get('fixture'))
    return h if h and h['kind'] in nm.JAWED and stack.get('jaws') else None


def _jaws(lib, holder):
    return [j for j in lib.jaws_for(holder['urn']) if holder['kind'] != nm.CHUCK or j['kind'] != nm.SOFT_JAW]


def settle(lib, stack, want):
    """`want` (the KEYS) made possible on this stack's vise or chuck: anything it can't do goes to the
    stack's own setup, else to the first choice. None when the stack has no jaws."""
    holder = _holder(lib, stack)
    if holder is None:
        return None
    own, want = stack['jaws'], dict(want or {})
    out = {}
    urns = [j['urn'] for j in _jaws(lib, holder)]
    out['urn'] = next((u for u in (want.get('urn'), own.get('urn')) if u in urns), own.get('urn'))
    keys = (lib.item(out['urn']) or {}).get('joint_origins', [])
    positions = _positions(lib, holder)
    pos, turned = want.get('position'), bool(want.get('reversed'))
    if pos == 'R' and 'R' not in positions:
        pos, turned = 'A', True
    out['position'] = pos if pos in positions else own.get('position') if own.get('position') in positions \
        else positions[0] if positions else own.get('position')
    out['reversed'] = turned and nm.is_reversible(keys)
    seats = [s for s, _ in _seats(holder, keys, out['reversed'])]
    out['seat'] = want.get('seat') if want.get('seat') in seats else seats[0]
    if holder['kind'] == nm.CHUCK:
        counts = holder.get('jaw_counts') or []
        out['count'] = want.get('count') if want.get('count') in counts else own.get('count')
    return out


def _seats(holder, jaw_keys, turned):
    labels = nm.seat_labels(holder['kind'])
    seats = list(nm.jaw_seat_options(jaw_keys, turned and holder['kind'] == nm.CHUCK))
    if holder['kind'] == nm.VISE and nm.has(holder['joint_origins'], nm.BASE_TOP):
        seats.append(nm.SEAT_BASE_TOP)
    return [(s, labels[s]) for s in seats]


def options(lib, stack, now):
    """What the op's rows offer with `now` picked: {key: [(value, label)]}. A key with fewer than two
    has nothing to choose, so its row is hidden. {} when the stack has no jaws."""
    holder = _holder(lib, stack)
    if holder is None or not now:
        return {}
    jaws = sorted(_jaws(lib, holder), key=lambda j: j['name'].lower())
    names = [j['name'] for j in jaws]
    keys = (lib.item(now['urn']) or {}).get('joint_origins', [])
    return {
        # Two files can have the same name: number them, so each can be picked.
        'urn': [(j['urn'], j['name'] if names.count(j['name']) == 1 else
                 '{} ({})'.format(j['name'], names[:k + 1].count(j['name']))) for k, j in enumerate(jaws)],
        'position': [(p, p) for p in _positions(lib, holder)],
        'reversed': [(False, 'No'), (True, 'Yes')] if nm.is_reversible(keys) else [(False, 'No')],
        'seat': _seats(holder, keys, now['reversed']),
        'count': [(c, str(c)) for c in holder.get('jaw_counts') or []] if holder['kind'] == nm.CHUCK else [],
    }


def shown(opts, every_stack, job_only, changed):
    """The keys whose rows show, of `options`. every_stack: the Settings choice to have them under saved
    stacks too. Build for this job (job_only) always has them, and which jaws even when only one fits: no
    stack name or picture says so. So does a job saved with its own jaws (changed), or nobody would see it."""
    if not (every_stack or job_only or changed):
        return set()
    return {k for k, rows in opts.items() if len(rows) >= (1 if k == 'urn' and job_only else 2)}


def changes(lib, stack, now):
    """What the job changes from the stack's own jaw setup, or None."""
    own = settle(lib, stack, (stack or {}).get('jaws'))
    if own is None or not now:
        return None
    if is_job_stack(stack):              # nothing saved to compare with later: the job keeps all of it
        return {k: now[k] for k in KEYS if k in now}
    out = {k: now[k] for k in KEYS if k in now and now[k] != own.get(k)}
    if out and stack['jaws'].get('position') == 'R':
        out.update(position=now['position'], reversed=now['reversed'])     # R says both at once
    return out or None


def with_jaws(stack, change):
    """The stack as one job uses it. A copy: the change is never saved in the library."""
    if not stack or not change or not stack.get('jaws'):
        return stack
    return dict(stack, jaws=dict(stack['jaws'], **{k: change[k] for k in KEYS if k in change}))


def saved(rec, key, stack):
    """The change saved with a job for op `key`, or None. Only for the stack it was picked on."""
    rec = rec or {}
    got = rec.get(key + '_jaws')
    if not isinstance(got, dict) or not stack or rec.get('stack' if key == 'op1' else 'stack_' + key) != stack.get('id'):
        return None
    return {k: got[k] for k in KEYS if k in got} or None


def text(lib, stack, change):
    """'reversed, Jaw step 1' for the Result list, or ''."""
    holder = _holder(lib, stack)
    if holder is None or not change:
        return ''
    out = []
    if 'urn' in change:
        out.append((lib.item(change['urn']) or {}).get('name', 'other jaws'))
    if 'count' in change:
        out.append('{} jaws'.format(change['count']))
    if 'position' in change and change['position'] != stack['jaws'].get('position'):
        out.append('position {}'.format(change['position']))
    if change.get('reversed') or ('reversed' in change and not is_job_stack(stack)):
        out.append('jaws reversed' if change['reversed'] else 'jaws not reversed')
    if 'seat' in change:
        out.append(nm.seat_labels(holder['kind']).get(change['seat'], change['seat']))
    return ', '.join(out)
