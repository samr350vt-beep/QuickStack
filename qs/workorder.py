"""Work order folders: one folder per work order, with the shop's folders in it, and where posted files go.

    <jobs folder>/<work order>/              the job itself (.f3d)
        POSTED G-CODE/<machine> <work order>/    posted programs
        CAMPLETE/OP1/                            posted with a CAMplete post
        SETUP SHEETS/                            tool lists
        TOOLING/                                 made, not filled by QuickStack

A folder called WORK ORDER TEMPLATE next to the work orders is copied for each new one, so a shop can
add its own folders and blank forms. Nothing that's already there is ever overwritten or deleted.
No Fusion API here."""

import os
import re
import shutil
import time

from .names import safe_file_name

GCODE, CAMPLETE, SHEETS, TOOLING = 'POSTED G-CODE', 'CAMPLETE', 'SETUP SHEETS', 'TOOLING'
FOLDERS = (CAMPLETE, GCODE, SHEETS, TOOLING)
TEMPLATE = 'WORK ORDER TEMPLATE'
OLD = 'OLD'
BAD_ENDINGS = ('.failed', '.log')          # what Fusion leaves behind instead of, or next to, a program


def root(cfg):
    """The folder the work orders are in, or None when Settings > A folder for each work order is off."""
    cfg = cfg or {}
    return cfg.get('local_folder') if cfg.get('work_orders') and cfg.get('local_folder') else None


def problem(number):
    """Why this can't be a work order folder's name, or None."""
    n = (number or '').strip()
    if not n:
        return 'Type the work order number.'
    if safe_file_name(n) != n:
        return 'A work order number can\'t have \\ / : * ? " < > | in it, or end in a dot.'
    if n.lower() == TEMPLATE.lower():
        return 'That\'s the template folder. Type the work order number.'
    return None


def _inside(folder, name):
    """folder/name, using the name as it's already written there (POSTED G-CODE, Posted G-Code ...)."""
    try:
        for have in os.listdir(folder):
            if have.lower() == name.lower() and os.path.isdir(os.path.join(folder, have)):
                return os.path.join(folder, have)
    except OSError:
        pass
    return os.path.join(folder, name)


def _copy_missing(src, dst):
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        a, b = os.path.join(src, name), os.path.join(dst, name)
        if os.path.isdir(a):
            _copy_missing(a, _inside(dst, name))
        elif name not in ('.DS_Store', 'Thumbs.db') and not os.path.exists(b):
            shutil.copy2(a, b)


def check(jobs_folder, number):
    """ValueError with a plain reason when this work order's folder couldn't be made. Makes nothing:
    New Job asks this, and the folder comes with the first Build."""
    why = problem(number)
    if why:
        raise ValueError(why)
    if not os.path.isdir(jobs_folder):
        raise ValueError('The jobs folder can\'t be reached: {}\nCheck the server or drive.'.format(jobs_folder))


def make(jobs_folder, number):
    """Make (or complete) a work order's folder and return its path. ValueError with a plain reason when
    it can't: above all when the jobs folder isn't there (server off), so that no stray folder is made
    on this computer in its place."""
    number = (number or '').strip()
    check(jobs_folder, number)
    path = _inside(jobs_folder, number)
    try:
        template = _inside(jobs_folder, TEMPLATE)
        if os.path.isdir(template):
            _copy_missing(template, path)
        os.makedirs(path, exist_ok=True)
        for name in FOLDERS:
            os.makedirs(_inside(path, name), exist_ok=True)
    except OSError as ex:
        raise ValueError('The work order folder could not be made: {}\n{}'.format(path, ex))
    return path


# The last digit of a program number. 8 (soft jaw or fixture OP 2) and 9 (another one) are for setups made
# by hand: QuickStack makes only one soft jaw setup.
PROGRAM_DIGIT = dict({'prep': 0, 'softjaw': 7}, **{'op{}'.format(n): n for n in range(1, 7)})
PROGRAM_LABEL = {'prep': 'PREP', 'softjaw': 'SOFTJAWS'}
FUSION_NUMBERS = ('', '0', '1', '1001')      # what a setup has before anyone names its program


def program_number(work_order, slot):
    """'26-0555' and 'op1' -> '5551': the last three digits of the work order, then the op. None when the
    work order has no number to use, or this isn't one of QuickStack's setups."""
    wo = work_order or ''
    m = re.match(r'\D*\d{2,4}-(\d{3,})', wo)        # year-number, whatever comes after it
    digits = m.group(1) if m else next(iter(reversed(re.findall(r'\d{3,}', wo))), None)
    if digits is None or slot not in PROGRAM_DIGIT:
        return None
    return '{}{}'.format(digits[-3:], PROGRAM_DIGIT[slot])


def program_comment(part, slot):
    """'Bracket' and 'op1' -> 'Bracket OP1'. ( ) would end the comment early on a control."""
    if slot not in PROGRAM_DIGIT:
        return None
    name = ' '.join(re.sub(r'[()\r\n]', ' ', part or '').split())
    return '{} {}'.format(name, PROGRAM_LABEL.get(slot, slot.upper())).strip()


def fill_in(now, want, last, untouched):
    """What a setup's program number or comment should become, or None to leave it. One typed by hand
    stays: only an untouched one, or the one QuickStack put there (last), is replaced."""
    now = (now or '').strip()
    if want is None or now == want or not (now in untouched or now == last):
        return None
    return want


def number_warning(numbers):
    """9000 to 9999 is where many controls keep macros and probing programs, often locked."""
    bad = sorted(n for n in numbers if re.match(r'9\d{3}$', n or ''))
    return ('⚠ Program {} {} in the 9000s, where many controls keep macros and probing programs. Check before '
            'loading, or type another number in Post.'.format(' and '.join(bad), 'is' if len(bad) == 1 else 'are')
            if bad else None)


def is_camplete(*texts):
    """Is this a CAMplete post? From its name, file name or description."""
    return any('camplete' in (t or '').lower() for t in texts)


def op_folder(setup_name):
    """'OP 1' -> 'OP1', 'OP2 Softjaws' as it is."""
    n = ' '.join((setup_name or '').split())
    head, _, tail = n.partition(' ')
    return safe_file_name(head.upper() + tail if head.lower() == 'op' and tail.isdigit() else n, 'OP')


def gcode_folder(path, machine, number, camplete, setup_name):
    if camplete:
        return _inside(_inside(path, CAMPLETE), op_folder(setup_name))
    return _inside(_inside(path, GCODE), safe_file_name('{} {}'.format(machine, number)))


def sheets_folder(path):
    return _inside(path, SHEETS)


def _same_name(folder, stem):
    """Files in folder called stem.<anything>."""
    try:
        return sorted(f for f in os.listdir(folder)
                      if os.path.splitext(f)[0].lower() == stem.lower() and os.path.isfile(os.path.join(folder, f)))
    except OSError:
        return []


def set_aside(folder, stem, now=None):
    """Move the last post of this program into OLD, dated. Returns [(where it is now, where it was)]."""
    moved = []
    stamp = time.strftime('%Y-%m-%d %H%M%S', now or time.localtime())
    for f in _same_name(folder, stem):
        old = os.path.join(folder, OLD)
        os.makedirs(old, exist_ok=True)
        base, ext = os.path.splitext(f)
        to, n = os.path.join(old, '{} {}{}'.format(base, stamp, ext)), 2
        while os.path.exists(to):
            to = os.path.join(old, '{} {} ({}){}'.format(base, stamp, n, ext))
            n += 1
        try:
            os.rename(os.path.join(folder, f), to)
        except OSError:
            put_back(moved)
            raise
        moved.append((to, os.path.join(folder, f)))
    return moved


def put_back(moved):
    """A post that failed: the program that was there comes back."""
    for now, was in moved:
        if not os.path.exists(was):
            os.rename(now, was)


def posted(folder, stem):
    """The program files a post left (not empty, no failure file), or []."""
    files = _same_name(folder, stem)
    if any(f.lower().endswith('.failed') for f in files):
        return []
    good = [f for f in files if not f.lower().endswith(BAD_ENDINGS)]
    return good if good and all(os.path.getsize(os.path.join(folder, f)) for f in good) else []


def clashes(plans):
    """Problems with a list of (setup name, folder, file name) before posting: two going to one file,
    or a name that can't be a file."""
    out, seen = [], {}
    for setup, folder, stem in plans:
        if not stem.strip() or safe_file_name(stem) != stem:
            out.append('{}: "{}" can\'t be a file name.'.format(setup, stem))
            continue
        key = (os.path.normcase(folder), stem.lower())
        if key in seen:
            out.append('{} and {} would both be {}. Give one another file name.'.format(seen[key], setup, stem))
        seen.setdefault(key, setup)
    return out


def saved_jobs(jobs_folder, limit=40):
    """The newest .f3d files in the jobs folder and in the work order folders in it."""
    dirs = [jobs_folder]
    subs = [e for e in os.scandir(jobs_folder) if e.is_dir()]
    subs.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    files = []
    for d in dirs + [e.path for e in subs[:limit * 2]]:
        try:
            files += [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith('.f3d')]
        except OSError:
            pass
    files.sort(key=os.path.getmtime, reverse=True)
    return files[:limit]
