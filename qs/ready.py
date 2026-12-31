"""Ready-made stack files: one Fusion file holding a stack's plate, vise, chuck and hard jaws, all still linked to
their own files, and soft jaw blanks as the copies Soft Jaws cuts. A job brings in that one file instead of each piece. No Fusion in here (see fusion_ready.py)."""

import re

from . import config_file

KEY = 'ready_stacks'                    # the tick in Settings
FOLDER = 'ready_stacks_folder_id'
FOLDER_NAME = 'ready_stacks_folder_name'


def on(cfg):
    """Ticked, with a folder, and settings that allow the cloud."""
    cfg = cfg or {}
    return bool(cfg.get(KEY) and cfg.get(FOLDER) and config_file.where_jobs_go(cfg)[0] == config_file.CLOUD)


def counts(plan):
    """[(urn, label, how many)] of a plan [(role, urn, label)], in the order the files first come up."""
    out = {}
    for _, urn, label in plan:
        out.setdefault(urn, [label, 0])[1] += 1
    return [(urn, label, n) for urn, (label, n) in out.items()]


def signature(plan, copies=()):
    """Which stack file this plan needs: the same pieces share one, whatever the stack is called and however far
    its jaws are open. copies: the files that come in as copies, not links. Kept for one Fusion folder."""
    return ' + '.join('{} x{}{}'.format(urn, n, ' copied' if urn in copies else '')
                      for urn, _, n in sorted(counts(plan)))


def worth_it(plan):
    """One file alone comes in just as fast by itself."""
    return len(counts(plan)) > 1


def assign(plan, have):
    """{role: place in `have`} for the pieces found in a stack file (have: their urns), or None when they aren't
    exactly the pieces the plan needs."""
    left, out = list(enumerate(have)), {}
    for role, urn, _ in plan:
        hit = next((x for x in left if x[1] == urn), None)
        if hit is None:
            return None
        left.remove(hit)
        out[role] = hit[0]
    return None if left else out


def file_name(plan):
    """'Makro 77-160 + 77 Hard Jaw on TRT160 Plate', in characters Fusion takes in a file name."""
    under = [lab for role, _, lab in plan if role in ('adapter', 'plate', 'riser')]
    top = [lab for role, _, lab in plan if role not in ('adapter', 'plate', 'riser', 'riser_b')]
    once = lambda labels: list(dict.fromkeys(labels))
    name = ' + '.join(once(top)) + (' on ' + ' + '.join(once(under)) if under else '')
    return 'QS ' + re.sub(r'\s+', ' ', re.sub(r'[^\w .,()+&-]+', ' ', name)).strip()[:150]
