"""Clamping range per jaw.

What really limits a vise is how far its carriers (or its moving jaw) travel, i.e. how far apart the
two jaws' bolts can be. The vendor's clamping range is that travel seen at the gripping face of one
particular jaw. Another jaw, whose gripping face sits closer to or further from its bolt, opens to a
different range on the same travel:

    opening = bolt to bolt - 2 x (bolt to gripping face)

So the vise keeps the vendor's numbers plus which jaw they are for, each jaw keeps its own
distances ('reach_cm', measured by Register), and shifted() turns one into the other.

reach_cm = {'grips': {'FM_Grip': cm, 'FM_GripRev': cm, ...}, 'front': cm, 'back': cm,
            'heights': {'FM_Grip': cm, ...}}
  grips: bolt to each gripping face, + toward the vise centre as that grip is used (so FM_GripRev
         is measured with the jaw turned 180 deg about its bolt).
  front / back: bolt to the end of the jaw's body on the FM_Grip side / the other side. The front
         can stick out past the gripping face (a stepped jaw); jaws touch there first.
  heights: how far each gripping face goes up from where the stock sits, i.e. how much of the
         stock is down in the jaws. Left out for a grip with nothing above it (a soft jaw blank),
         and for jaws registered before 0.43.27.
"""

from . import names as nm
from . import xform as X


# A jaw's points count as its gripping face from this far in front of it (cm, serrations) to this far
# behind it (a broken top edge). A higher step further back doesn't touch the stock.
FACE_FRONT, FACE_BACK = 0.1, 0.3
SIDEWAYS = 0.5         # cm: FM_Grip further to the side of FM_Bolt than this, and than it's forward, is a turned X


def _height(at, turned, points):
    """How far the gripping face at `at` goes up, or None. at and points in FM_Bolt's frame."""
    s = -1.0 if turned else 1.0
    up = [p[2] - at[2] for p in points if -FACE_FRONT <= s * (at[0] - p[0]) <= FACE_BACK]
    top = max(up) if up else 0.0
    return round(top, 6) if top > 0.01 else None


def measure(frames, ends=None, points=()):
    """reach_cm from a jaw's joint-origin frames, or None without FM_Bolt and FM_Grip.
    ends: (lowest, highest) cm of the jaw's bodies along FM_Bolt's X, measured from FM_Bolt.
    points: the corners (vertices) of the jaw's bodies, in the file's coordinates."""
    names = list(frames)
    bolt = nm.find(names, nm.BOLT)
    if bolt is None or nm.find(names, nm.GRIP) is None:
        return None
    to_bolt = X.inv(frames[bolt])
    points = [X.apply(to_bolt, p) for p in points]
    grips, heights = {}, {}
    for turned in (False, True):
        for seat in (nm.SEAT_STEP, nm.SEAT_STEP2, nm.SEAT_STEP3):
            name = nm.grip_name(turned, seat)
            key = nm.find(names, name)
            if key is not None:
                at = X.apply(to_bolt, X.origin(frames[key]))
                grips[name] = round(-at[0] if turned else at[0], 6)
                high = _height(at, turned, points)
                if high is not None:
                    heights[name] = high
    out = {'grips': grips}
    if ends:
        out['front'], out['back'] = round(ends[1], 6), round(-ends[0], 6)
    if heights:
        out['heights'] = heights
    return out


def facing_problem(frames):
    """What's wrong with the way a vise jaw faces, or None. A vise puts FM_Bolt's X toward the middle, so X
    has to run from the bolt to the gripping face. (A chuck doesn't use X: see xform._chuck.)"""
    bolt, grip = (nm.find(list(frames), n) for n in (nm.BOLT, nm.GRIP))
    if bolt is None or grip is None:
        return None
    x, y, _ = X.apply(X.inv(frames[bolt]), X.origin(frames[grip]))
    if abs(y) > max(abs(x), SIDEWAYS):
        return ('FM_Bolt\'s X runs along the jaw, not toward FM_Grip, so a stack may put this jaw in sideways. Turn '
                'FM_Bolt so its X points at the part, or run Rig again and pick X along the jaw\'s length.')
    if x < -0.01:
        return ('FM_Bolt\'s X points away from FM_Grip, so a stack may put this jaw in backwards. Ignore this if the '
                'step that holds the part is behind the bolt. If not, turn FM_Bolt so its X points at the part, or '
                'run Rig again.')
    return None


def grip_reach(reach, turned, seat=nm.SEAT_STEP):
    """Bolt to the gripping face used (cm), or None if it wasn't measured."""
    if seat == nm.SEAT_BASE_TOP:                  # the part sits lower, but on the same gripping face
        seat = nm.SEAT_STEP
    return ((reach or {}).get('grips') or {}).get(nm.grip_name(turned, seat))


def grip_height(reach, turned, seat=nm.SEAT_STEP):
    """How far up the stock the gripping face used goes (cm), or None if it wasn't measured. On the
    top of the jaw base the stock sits lower than the step, so there it is at least this."""
    if seat == nm.SEAT_BASE_TOP:
        seat = nm.SEAT_STEP
    return ((reach or {}).get('heights') or {}).get(nm.grip_name(turned, seat))


def touching(reach, turned, seat=nm.SEAT_STEP):
    """The opening (cm) at which the two jaws run into each other. 0 when they meet at the gripping
    faces (a plain soft jaw), more when the jaw sticks out past them (a stepped jaw)."""
    g = grip_reach(reach, turned, seat)
    end = (reach or {}).get('back' if turned else 'front')
    return max(0.0, 2.0 * (end - g)) if g is not None and end is not None else 0.0


def shifted(rng, ref, reach, turned, seat=nm.SEAT_STEP):
    """The clamping range rng (lo, hi), given for the jaw measured as ref, as it is for the jaw
    measured as reach. None when either isn't measured. hi can come out at or under lo: the jaws
    touch before the vise gets that far closed, so they can't be used there."""
    a, b = grip_reach(ref, turned), grip_reach(reach, turned, seat)
    if a is None or b is None:
        return None
    by = 2.0 * (a - b)
    return (max(rng[0] + by, touching(reach, turned, seat)), rng[1] + by)
