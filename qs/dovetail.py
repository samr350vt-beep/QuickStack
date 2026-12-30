"""Dovetail fixtures: a post the part bolts down to by a small 60 degree dovetail with a pin slot. No Fusion
dependency; lengths in cm.

Not the same thing as orient.Dovetail, which is the wide 45 degree dovetail that dovetail vise jaws hold.
Here Prep cuts the dovetail into the raw block and OP 1 holds the block by it on the fixture.

Everything is in OP 1's stock frame: X along the dovetail, Z up, Z 0 at the bottom of the dovetail.
The fixture's FM_Mount is the middle of its top (the land), so the stock's bottom sits `depth` below it.

    0 .. depth                  the dovetail, `top` wide at the bottom and `width` at the land
    depth                       the land: `land` wide, sits on the fixture's top
    depth + RELIEF              outside the land, the block is cut back this much so it can't touch
    .. the part, then the stock on top

The raw block is `facing` longer than that at the dovetail end: Prep faces it off first.

Each corner where the dovetail meets the land is drawn as the cutter leaves it: a short wall up from
the land, then an arc of the cutter's corner radius into the flank. The land and the flanks stay clean
faces to pick. The pin slot comes in from +Y, the fixture's fixed side: the block goes on towards the
clamp and slides over to the fixed side, so the pin runs into the slot from there."""

import math

from . import names as nm
from . import xform as X

ANGLE = math.radians(60)
RELIEF = 0.025
CUTTER_R = 0.025
SLOT_W = 0.4025                 # for a 4 mm pin
SLOT_END = 0.075                # the slot's half round is centred this far past the centre line
FLARE_DEPTH = 0.15
FLARE_ANGLE = math.radians(60)
SLOT_R = 0.1                    # slot corners: wall to flare, flare to dovetail
MIN_WALL = 0.1                  # least stock beside the dovetail and past the slot
SLOT_CUTTER = 0.3175            # the end mill that roughs the pin slot (1/8")
PLUNGE_CLEAR = 0.1              # it plunges this far clear of the dovetail's widest edge
CUT_PAST = 30.0                 # the cut beside the dovetail runs this far out, past any block
LINE_PAST = 0.3                 # the corner lines for picking run this far past the stock
MAX_SLOT_CUTTER = 0.4           # a bigger end mill doesn't fit the pin slot

# The shop's own sizes for the sketches Prep's toolpaths are picked from (Settings > Defaults).
PREP_SIZES = {'slot_cutter_cm': SLOT_CUTTER, 'plunge_clear_cm': PLUNGE_CLEAR, 'line_past_cm': LINE_PAST}


def prep_sizes(saved):
    """PREP_SIZES with the saved ones in place, leaving out any that can't be used."""
    out = dict(PREP_SIZES)
    for k in out:
        v = (saved or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            if k != 'slot_cutter_cm' or 0 < v <= MAX_SLOT_CUTTER + 1e-9:
                out[k] = float(v)
    return out

# What Register asks for: key, label, start value, tooltip.
FIELDS = (
    ('width_cm', 'Dovetail width', 0.8, 'Width of the dovetail where it meets the top of the fixture (its '
                                        'narrowest).'),
    ('height_cm', 'Dovetail height', 0.25, 'How tall the dovetail on the stock is. A little less than the depth of '
                                           'the pocket in the fixture.'),
    ('land_cm', 'Top of fixture', 2.4, 'Width of the flat top the stock sits on.'),
    ('pin_x_cm', 'Pin from center', 0.5, 'How far the locating pin is from the middle of the fixture, along the '
                                         'dovetail (+X). 0 if there is no pin.'),
    ('facing_cm', 'Facing over the dovetail', 0.05, 'Extra raw stock that Prep faces off before cutting the '
                                                    'dovetail.'),
)


def clean(d):
    """Sizes for the library: every field, as numbers. ValueError when they can't make a dovetail."""
    out = {k: float((d or {}).get(k, start)) for k, _, start, _ in FIELDS}
    if out['width_cm'] <= 0 or out['height_cm'] <= 0:
        raise ValueError('Enter the dovetail\'s width and height.')
    if out['pin_x_cm'] < 0 or out['facing_cm'] < 0:
        raise ValueError('The dovetail\'s sizes can\'t be negative.')
    if out['land_cm'] < out['width_cm'] + out['height_cm'] + 2 * CUTTER_R:
        raise ValueError('The top of the fixture must be wider than the dovetail.')
    if _corner()[1] >= _flank(out['height_cm']):
        raise ValueError('That dovetail is too short for the cutter\'s corner radius.')
    if out['pin_x_cm'] and out['pin_x_cm'] - SLOT_W / 2.0 - _flare() <= 0:
        raise ValueError('The pin is too close to the middle of the fixture for its slot.')
    return out


def _flank(height):
    """How high the flanks reach: the dovetail is `height` wider at its big end (both sides together)."""
    return height / 2.0 * math.tan(ANGLE)


def _flare():
    return FLARE_DEPTH / math.tan(FLARE_ANGLE)


def _corner():
    """(out, up): the short wall is `out` outside the point where flank and land would meet; wall and flank
    would cross `up` from the land."""
    out = CUTTER_R / math.tan(ANGLE / 2.0) - CUTTER_R
    return out, out * math.tan(ANGLE)


class FixtureDovetail(object):
    """The dovetail on one job's stock. Same names as orient.Dovetail where they mean the same."""

    on_fixture = True

    def __init__(self, stock_x, stock_y, sizes, shift=(0.0, 0.0)):
        """shift: (x, y) the block sits off the middle of the fixture (OP 1's Adjust position)."""
        s = clean(sizes)
        self.sizes = s
        self.stock_w = stock_y
        self.width, self.depth, self.land = s['width_cm'], s['height_cm'], s['land_cm']
        self.pin_x, self.facing = s['pin_x_cm'], s['facing_cm']
        self.top = self.width + self.depth
        self.flat = (stock_y - self.width) / 2.0
        self.warnings = []
        if stock_y < self.top + 2 * MIN_WALL:
            raise ValueError('This stock is {:.1f} mm wide, too narrow for a {:.1f} mm dovetail.'.format(
                stock_y * 10, self.width * 10))
        if self.pin_x:
            need = 2 * (self.pin_x + SLOT_W / 2.0 + _flare() + MIN_WALL)
            if stock_x < need:
                raise ValueError('This stock is {:.1f} mm long; the pin slot needs {:.1f} mm.'.format(
                    stock_x * 10, need * 10))
        self.shift = (float(shift[0]), float(shift[1]))
        if stock_y / 2.0 - abs(self.shift[1]) < self.top / 2.0 + MIN_WALL - 1e-9:
            raise ValueError('OP 1 is shifted too far across: the dovetail would run out of the side of the block.')
        if self.pin_x:
            slot = SLOT_W / 2.0 + _flare() + MIN_WALL
            if self.pin_x + slot > stock_x / 2.0 + self.shift[0] + 1e-9 or \
                    self.pin_x - slot < -stock_x / 2.0 + self.shift[0] - 1e-9:
                raise ValueError('OP 1 is shifted too far along: the pin slot would run out of the end of the block.')
        elif abs(self.shift[0]) > stock_x / 2.0 - MIN_WALL:
            raise ValueError('OP 1 is shifted too far along: the block would not be on the fixture.')
        if min(stock_x, stock_y) < self.land:
            self.warnings.append('The stock is smaller than the top of the fixture ({:.1f} mm): keep tools clear '
                                 'of it.'.format(self.land * 10))

    @property
    def stepped(self):
        """Is the stock wider than the land, so its bottom is cut back outside it?"""
        return self.stock_w > self.land + 1e-6

    def signature(self):
        """What the stock's shape depends on besides its size. A change means a new stock body."""
        return [round(v, 6) for v in (self.width, self.depth, self.land, self.pin_x)] + [self.stepped]

    def same_dovetail(self, saved):
        """Is `saved` (a signature, or None) this same dovetail? The step beside the land may differ: it
        comes and goes with the stock's width, and the same stock body can be reshaped for that."""
        return bool(saved) and list(saved[:-1]) == self.signature()[:-1]

    @property
    def step_top(self):
        """How high the stock's bottom is outside the land when it is stepped."""
        return self.depth + RELIEF

    def section(self, height):
        """Closed cross-section of the stock as [(p, q, mid)]: a line p to q, or an arc through mid.
        Points are (y, z)."""
        a, h, t = self.stock_w / 2.0, self.depth, self.top / 2.0
        out, _ = _corner()
        wall = self.width / 2.0 + out
        cy, cz = wall + CUTTER_R, h - CUTTER_R                       # the cutter's corner
        on_arc = lambda deg: (cy + CUTTER_R * math.cos(math.radians(deg)),
                              cz - CUTTER_R * math.sin(math.radians(deg)))
        end = 90.0 + math.degrees(ANGLE)                             # where the arc meets the flank
        pts = [(t, 0.0), (t, h - _flank(h)), on_arc(end), (wall, cz), (wall, h)]
        if self.stepped:
            pts += [(self.land / 2.0, h), (self.land / 2.0, h + RELIEF), (a, h + RELIEF)]
        else:
            pts += [(a, h)]
        pts.append((a, height))
        half = [(pts[k], pts[k + 1], on_arc((180.0 + end) / 2.0) if k == 2 else None) for k in range(len(pts) - 1)]
        flip = lambda p: None if p is None else (-p[0], p[1])
        other = [(flip(q), flip(p), flip(m)) for p, q, m in reversed(half)]
        return half + [(pts[-1], flip(pts[-1]), None)] + other + [(flip(pts[0]), pts[0], None)]

    def cut_rings(self):
        """What Prep cuts away beside the dovetail, as two closed outlines [(p, q, mid)] in (y, z), one for
        each side. They run far past the block, so the block can sit anywhere on the fixture."""
        side = self.section(1.0)[:4]                                 # bottom of the dovetail up to the land
        h, half, low = self.depth, self.land / 2.0, -1.0
        pts = [side[-1][1], (half, h), (half, h + RELIEF), (CUT_PAST, h + RELIEF), (CUT_PAST, low),
               (self.top / 2.0, low), side[0][0]]
        right = side + [(pts[k], pts[k + 1], None) for k in range(len(pts) - 1)]
        flip = lambda p: None if p is None else (-p[0], p[1])
        return [right, [(flip(q), flip(p), flip(m)) for p, q, m in reversed(right)]]

    def corner_lines(self, stock_x, past=LINE_PAST):
        """[(start, end)] in (x, y, z): where each side of the dovetail meets the land, `past` beyond both
        ends of the stock. The pin slot breaks up the model's own edge, so these are for picking.
        A toolpath follows a sketch line the way it is drawn, with the cutter on its left (climb). Prep has
        the block upside down, so each line is drawn to put the cutter outside the dovetail there."""
        y, x = self.width / 2.0 + _corner()[0], stock_x / 2.0 + past
        return [((s * x, s * y, self.depth), (-s * x, s * y, self.depth)) for s in (-1, 1)]

    def slot(self):
        """The pin slot's outline as [(p, q, mid)] in (x, y), or None without a pin. It is cut over the
        dovetail's height only."""
        if not self.pin_x:
            return None
        r, dx, x, edge = SLOT_W / 2.0, _flare(), self.pin_x, self.top / 2.0
        right = [(x + r, -SLOT_END), (x + r, edge - FLARE_DEPTH), (x + r + dx, edge), (x + r + dx, edge + 0.1)]
        left = [(2 * x - px, py) for px, py in reversed(right)]
        ring = right + left
        return [(ring[k], ring[k + 1], None) for k in range(len(ring) - 1)] + \
               [(ring[-1], ring[0], (x, -SLOT_END - r))]

    def slot_path(self, cutter=SLOT_CUTTER, clear=PLUNGE_CLEAR):
        """For roughing the pin slot, or None without a pin: (outline, centre line). The outline is what a
        `cutter` end mill sweeps, as [(p, q, mid)] in (x, y); the centre line is (start, end). It starts
        `clear` of the dovetail, where the end mill plunges, and stops where the slot's half round is centred.
        Both belong at the slot's floor, which is level with the land."""
        if not self.pin_x:
            return None
        x, r = self.pin_x, cutter / 2.0
        far, near = self.top / 2.0 + clear + r, -SLOT_END
        outline = [((x - r, near), (x - r, far), None), ((x - r, far), (x + r, far), (x, far + r)),
                   ((x + r, far), (x + r, near), None), ((x + r, near), (x - r, near), (x, near - r))]
        return outline, ((x, far), (x, near))

    def slot_corners(self):
        """(x, y) of the slot's upright corners, which are rounded SLOT_R."""
        ring = [p for p, _, _ in self.slot() or []]
        return [ring[k] for k in (1, 2, 5, 6)] if ring else []


def stud_problem(frames):
    """Why a dovetail fixture's joint origins can't be right, or None. frames: {name: 4x4}. The studs are under
    the post, so a stud point level with its top would sink the whole fixture into the plate."""
    top = next((f for n, f in frames.items() if n.lower() == nm.MOUNT.lower()), None)
    studs = [(n, f) for n, f in frames.items() if n.upper().startswith('FM_ZP_')]
    if top is None:
        return None
    for name, f in studs:
        below = sum((X.origin(top)[k] - X.origin(f)[k]) * X.axis(top, 2)[k] for k in range(3))
        if below < 0.5:
            return ('{} is not below FM_Mount: it belongs on the bottom of the fixture, where it sits on the plate. '
                    'As it is, jobs would sink the fixture into the plate. Run Rig on this file again.'.format(name))
    return None


def leave_facing(plan, facing):
    """Take the facing off a stock plan sized for the raw block: the stock Prep leaves is that much
    shorter at the bottom. The part doesn't move in the block, so any rounding extra stays between the
    part and the land."""
    if plan.face_bottom < facing:
        raise ValueError('Not enough stock under the part to face off.')
    plan.size = (plan.size[0], plan.size[1], plan.size[2] - facing)
    plan.part_offset = (plan.part_offset[0], plan.part_offset[1], plan.part_offset[2] - facing)
    plan.face_bottom -= facing
    return plan
