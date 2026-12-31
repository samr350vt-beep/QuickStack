"""Shop settings: one file, in a folder every computer can reach, that sets QuickStack up the same for
the whole team. Each computer's config.json says where it is ('shop_file').

- What the shop file sets wins over this computer's own setting. The computer's own is kept underneath
  (see apply / strip) and comes back when it stops using the shop file.
- The last copy read is kept on this computer, for when the server is off.
- 'Never the cloud' can be turned on from here, not off: once a computer has had it from the shop file,
  it's that computer's own setting too, and is turned off there.
- Folder paths are never in it (Windows and Mac see a server differently), and neither are posts and
  templates from a computer's own Local library: nobody else has those.
No Fusion API here."""

import copy
import json

FILE_NAME = 'shop-settings.json'
KEY = 'shop_file'                       # in config.json
OWN = '_own'                            # in the settings in use, never written: this computer's own values
NOTE = '_shop_note'                     # ditto: why the last copy is being used
MISSING = '_shop_missing'               # ditto: no copy of the shop file at all, so its rules aren't known
MARKS = (OWN, NOTE, MISSING)

DEFAULT_KEYS = ('part_from', 'newfrom_part_from', 'face_is', 'setups', 'op2_offset', 'stock_mode',
                'op1_clear_cm', 'relief_tool_cm', 'relief_style', 'slot_cutter_cm', 'plunge_clear_cm', 'line_past_cm', 'generate', 'setup_notes', 'show_first_op', 'jaw_rows',
                'op1_stack', 'op2_stack', 'prep_from', 'op1_template', 'op2_template', 'softjaw_template')


def is_local_asset(url):
    """A post or template in this computer's own library (Fusion: user://...), not the cloud one."""
    return isinstance(url, str) and url.lower().startswith('user:')


def make(cfg, defaults):
    """(what to write in the shop file, [setting keys left out: they're only on this computer]).
    defaults: the settings from defaults.get(cfg)."""
    left, d = [], {}
    for k in DEFAULT_KEYS:
        v = defaults.get(k)
        if is_local_asset(v):
            left.append(k)
        elif v is not None:
            d[k] = v
    posts = {}
    for k, v in (cfg.get('posts') or {}).items():
        if is_local_asset(v):
            left.append('posts')
        elif v:
            posts[k] = v
    out = {'version': 1, 'work_orders': bool(cfg.get('work_orders')), 'defaults': d, 'posts': posts}
    if cfg.get('local_jobs'):
        out['local_jobs'] = True
    return out, sorted(set(left))


def clean(data):
    """A shop file's contents with anything unknown or of the wrong kind left out. ValueError if it
    isn't one."""
    if not isinstance(data, dict) or not isinstance(data.get('defaults'), dict):
        raise ValueError('not a QuickStack shop settings file')
    out = {'defaults': {k: v for k, v in data['defaults'].items()
                        if k in DEFAULT_KEYS and isinstance(v, (str, int, float)) and not is_local_asset(v)}}
    posts = data.get('posts')
    out['posts'] = {k: v for k, v in posts.items() if isinstance(k, str) and isinstance(v, str) and v
                    and not is_local_asset(v)} if isinstance(posts, dict) else {}
    if isinstance(data.get('work_orders'), bool):
        out['work_orders'] = data['work_orders']
    if data.get('local_jobs') is True:
        out['local_jobs'] = True
    return out


def read(path):
    with open(path, 'r', encoding='utf-8') as f:
        return clean(json.load(f))


def fetch(path, copy_path):
    """(shop settings or None, note or None). The file itself; when it can't be read or is damaged, the
    last copy kept on this computer, with a note saying so."""
    try:
        shop = read(path)
    except (OSError, ValueError) as ex:
        why = 'is damaged' if isinstance(ex, ValueError) else 'can\'t be reached'
        try:
            with open(copy_path, 'r', encoding='utf-8') as f:
                kept = json.load(f)
            if kept.get('from') != path:
                raise ValueError('a copy of another shop file')
            return clean(kept.get('shop')), 'The shop settings file {}, so the last copy is used:\n{}'.format(why, path)
        except (OSError, ValueError, AttributeError):
            return None, 'The shop settings file {}:\n{}'.format(why, path)
    return shop, None


def keep_copy(shop, path, copy_path, write):
    """Remember the shop settings for when the server is off. write: saves JSON whole or not at all."""
    want = {'from': path, 'shop': shop}
    try:
        with open(copy_path, 'r', encoding='utf-8') as f:
            if json.load(f) == want:
                return
    except (OSError, ValueError):
        pass
    try:
        write(copy_path, want)
    except OSError:
        pass


def apply(own, shop, note=None):
    """The settings in use: this computer's own with the shop's on top."""
    cfg = copy.deepcopy(own)
    if note:
        cfg[NOTE] = note
    if shop is None:
        cfg[MISSING] = True
        return cfg
    cfg[OWN] = {'top': {}, 'defaults': {}, 'posts': {}}
    for k in ('work_orders', 'local_jobs'):
        if k in shop:
            _over(cfg, k, shop[k], cfg[OWN]['top'])
    for group in ('defaults', 'posts'):
        if shop[group]:
            inner = cfg.get(group) if isinstance(cfg.get(group), dict) else {}
            cfg[group] = inner
            for k, v in shop[group].items():
                _over(inner, k, v, cfg[OWN][group])
    return cfg


def _over(d, key, value, own):
    own[key] = [d[key]] if key in d else []             # [] = it had none
    d[key] = value


def strip(cfg):
    """The opposite of apply, for saving: this computer's own settings, without the shop's."""
    out = {k: copy.deepcopy(v) for k, v in cfg.items() if k not in MARKS}
    own = cfg.get(OWN) or {}
    for group, target in (('top', out), ('defaults', out.get('defaults')), ('posts', out.get('posts'))):
        for k, had in (own.get(group) or {}).items():
            if target is None:
                continue
            if had:
                target[k] = copy.deepcopy(had[0])
            else:
                target.pop(k, None)
    return out


def sets(cfg, key, group='top'):
    """Does the shop file set this one?"""
    return key in ((cfg.get(OWN) or {}).get(group) or {})


def in_use(cfg):
    """Is this computer following a shop file (even one it can't read)?"""
    return bool(cfg.get(KEY))
