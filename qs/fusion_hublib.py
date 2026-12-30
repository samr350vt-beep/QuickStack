"""Library in Fusion: the library file lives in a hub folder (Data Panel) instead of on disk.

Dialogs open this computer's copy (Fusion won't list a folder's files inside a command); right
after each command a custom event downloads anything newer and uploads local saves, merging when
both changed. Offline, the copy here is used read-only.
"""

import json
import os
import traceback

import adsk.core

from . import trail

FILE_BASE = 'QuickStack library'
EVENT_ID = 'QuickStack_HubLibraryUpload'
CACHE = os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack', 'hub-cache', FILE_BASE + '.json')
_handlers = []
_event = None
_pending = []


def _app():
    return adsk.core.Application.get()


def folder(cfg):
    fid = cfg.get('hub_library_folder_id')
    if not fid:
        return None
    try:
        return _app().data.findFolderById(fid)
    except Exception:
        return None


META = CACHE + '.meta.json'      # which hub version the cache came from
BASE = CACHE + '.base.json'      # the library as downloaded (for merging)
BEFORE_ON = CACHE + '.before-turning-on.json'      # the copy here from when it was last on
BEFORE_JOIN = CACHE + '.before-joining.json'   # this computer's library before it first shared one


def _files(fold):
    """The library's own file(s): exactly "QuickStack library". Copies or backups with other
    names ("QuickStack library backup") are never read or deleted."""
    out = []
    for df in fold.dataFiles.asArray():              # asked for once: every ask goes to Autodesk
        name = (df.name or '').strip()
        # fileExtension can't be trusted: Fusion 2707 answers 'htm' for "QuickStack library.json", and going by it
        # the folder looked empty, so every command uploaded this computer's library over the shared one.
        if name.lower() == FILE_BASE.lower() + '.json' or \
                (name == FILE_BASE and (df.fileExtension or '').lower() == 'json'):
            out.append(df)
    return out


class LostLibrary(RuntimeError):
    """The shared library this computer has used can't be found, so nothing is known about what's in Fusion."""


def _last_shared(fold):
    """The hub file this computer last matched, or None when it never shared one or that one is in another
    folder. The folder's list has missed it before, and taking the folder for empty means uploading over what
    everyone shares: LostLibrary when it can't be told."""
    fid = (_read(META, {}) or {}).get('id')
    if not fid:
        return None
    why = ''
    try:
        df = _app().data.findFileById(fid)
        if df is not None:
            return df if df.parentFolder.id == fold.id else None
    except Exception as ex:
        why = '\n({})'.format(str(ex).splitlines()[0] if str(ex) else type(ex).__name__)
    raise LostLibrary('The shared library in Fusion could not be found just now, so nothing was uploaded. Your '
                      'changes are kept on this computer, and QuickStack will try again after the next command.\n\n'
                      'If someone deleted it on purpose: in Settings > Where the library is kept, untick In Fusion '
                      'and click OK. Then tick it again and click OK, and this computer\'s library is uploaded.' + why)


def _disk(cfg):
    return cfg.get('library_path') or os.path.join(os.path.expanduser('~'), 'Documents', 'QuickStack',
                                                   'library.json')


def start_again(cfg, turned_on):
    """Settings: the library in Fusion was just turned on, or its folder changed. Start as if new to it.
    While it was off the library on disk was the one in use: when that's the newer one, it's used and not
    the copy left from last time (kept as BEFORE_ON)."""
    gone = [META]
    disk = _disk(cfg)
    if turned_on and os.path.exists(CACHE) and os.path.exists(disk) and \
            os.path.getmtime(disk) > os.path.getmtime(CACHE):
        os.replace(CACHE, BEFORE_ON)
        gone.append(BASE)
    for path in gone:
        try:
            os.remove(path)
        except OSError:
            pass


def _shared(fold):
    """_files, and the one remembered when the list doesn't have any."""
    out = _files(fold)
    if not out:
        df = _last_shared(fold)
        if df is not None:
            trail.step('hub library: not in the folder\'s list, found by its id')
            out = [df]
    return out


def _stamp(df):
    try:
        return {'id': df.id, 'version': df.versionNumber}
    except Exception:
        return {}


def _read(path, default=None):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _remember(df, path):
    """Record that the cache matches hub file df (and keep a copy to merge against later)."""
    from .library import atomic_write_json
    atomic_write_json(META, _stamp(df) if df is not None else {})
    data = _read(path)
    if data is not None:
        atomic_write_json(BASE, data)


def _newest(files):
    def stamp(df):
        try:
            return (df.dateModified or 0, df.versionNumber or 0)
        except Exception:
            return (0, 0)
    return max(files, key=stamp) if files else None


def _offline(cfg, why):
    """(path, read-only reason) when the hub can't be reached: the last downloaded copy, or if there
    isn't one yet, the library on disk, never an empty library."""
    if os.path.exists(CACHE):
        return CACHE, why + ' Using the last downloaded copy, read-only.'
    disk = _disk(cfg)
    if os.path.exists(disk):
        trail.step('hub library: offline and no downloaded copy; using the disk library ' + disk)
        return disk, why + ' Using the library on this computer, read-only.'
    return CACHE, why + ' No copy of the library is on this computer yet.'


REFRESH = '__refresh__'
_waits = [0]
_timer = [False]
_report = [False]       # tell the user what the next refresh found
_said_lost = [False]    # LostLibrary is shown once each time Fusion is open


def _busy():
    """A command (dialog) is running."""
    try:
        return (_app().userInterface.activeCommand or 'SelectCommand') != 'SelectCommand'
    except Exception:
        return False


def fetch(cfg):
    """The library to open now: (path, read_only_reason or None).

    Runs while a command is opening, where Fusion refuses to list a folder's files
    ("InternalValidationError: status.isOk() && files"), so it never touches the hub here: it
    opens the copy on this computer and queues a refresh that runs right after the command
    (downloading anything newer, uploading local changes, merging both)."""
    if folder(cfg) is None:
        return _offline(cfg, 'The library folder in Fusion could not be reached (offline?).')
    _first_copy(cfg)
    queue_refresh()
    return CACHE, None


def _first_copy(cfg):
    """First use on this computer: start from the library on disk (the refresh merges it with what's in
    Fusion)."""
    if os.path.exists(CACHE):
        return
    disk = _disk(cfg)
    if os.path.exists(disk):
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(disk, 'r', encoding='utf-8') as f, open(CACHE, 'w', encoding='utf-8') as g:
            g.write(f.read())
        trail.step('hub library: no copy here yet; starting from ' + disk)


def queue_refresh(report=False):
    if report:
        _report[0] = True
    if REFRESH not in _pending:
        _pending.append(REFRESH)
    try:
        _app().fireCustomEvent(EVENT_ID, REFRESH)
    except Exception:
        pass


def _tables(data):
    from .library import TABLES
    return {t: (data or {}).get(t, {}) for t in TABLES}


def _show_report(cfg, err):
    """After Settings: say what the Fusion folder holds and what this computer now has."""
    lines = ['Library folder in Fusion: ' + (cfg.get('hub_library_folder_name') or '?')]
    try:
        fold = folder(cfg)
        if fold is None:
            lines.append('✖ This computer can\'t open that folder (offline, or this account has no '
                         'access to that project).')
        else:
            files = _shared(fold)
            if files:
                df = _newest(files)
                lines.append('Found "{}" (version {}).'.format(df.name, df.versionNumber))
            else:
                lines.append('No QuickStack library in that folder yet.')
    except Exception as ex:
        lines.append('✖ Could not read the folder: {}'.format(ex))
    data = _read(CACHE, {}) or {}
    lines.append('This computer now has {} fixtures, {} machines and {} stacks.'.format(
        len(data.get('workholding', {})), len(data.get('machines', {})), len(data.get('stacks', {}))))
    if err:
        lines.append('✖ The sync failed; the log (QuickStack_orient.log) has the details.')
    try:
        _app().userInterface.messageBox('\n'.join(lines), 'QuickStack library')
    except Exception:
        pass


def _refresh(cfg):
    """After a command: bring this computer's copy and the Fusion folder in line."""
    fold = folder(cfg)
    if fold is None:
        return
    _first_copy(cfg)                          # Settings gets here before any dialog has opened the library
    newest = _newest(_shared(fold))
    if newest is None:
        if os.path.exists(CACHE):
            trail.step('hub library: Fusion folder has no library yet; uploading this computer\'s')
            _upload(cfg, CACHE)
        return
    ours = _read(CACHE)
    local_edits = ours is not None and _tables(ours) != _tables(_read(BASE, {}))
    if _stamp(newest) == (_read(META, {}) or {}):
        if local_edits:                       # saved here but never uploaded (e.g. offline)
            _upload(cfg, CACHE)
        return
    if local_edits:                           # both changed: _upload merges theirs in, then uploads
        _upload(cfg, CACHE)
        return
    tmp = CACHE + '.download'
    if newest.download(tmp, None) and os.path.exists(tmp):
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        os.replace(tmp, CACHE)
        _remember(newest, CACHE)
        trail.step('hub library: downloaded the newer copy from Fusion')


def queue_upload(path):
    """Upload `path` to the hub folder once the current command has finished."""
    _pending.append(path)
    try:
        _app().fireCustomEvent(EVENT_ID, path)
    except Exception:
        pass


class _Upload(adsk.core.CustomEventHandler):
    def notify(self, args):
        from .fusion_register import load_config
        while _pending:
            path = _pending.pop(0)
            if path == REFRESH:
                if _busy() and _waits[0] < 300:
                    # A dialog is still open (Fusion would refuse to list the folder): try again in
                    # 2 s, from a timer thread (fireCustomEvent is safe to call from any thread).
                    _pending.insert(0, REFRESH)
                    if not _timer[0]:                   # one retry timer at a time
                        _timer[0] = True
                        _waits[0] += 1
                        import threading

                        def again():
                            _timer[0] = False
                            _app().fireCustomEvent(EVENT_ID, REFRESH)
                        threading.Timer(2.0, again).start()
                    return
                _waits[0] = 0
                err = None
                try:
                    _refresh(load_config())
                except LostLibrary as ex:
                    err = str(ex)
                    trail.step('hub library: ' + err)
                    if not _report[0] and not _said_lost[0]:
                        _said_lost[0] = True
                        _app().userInterface.messageBox(err, 'QuickStack library')
                except Exception:
                    err = traceback.format_exc()
                    trail.step('hub library refresh failed:\n' + err)
                if _report[0]:
                    _report[0] = False
                    _show_report(load_config(), err)
                continue
            try:
                _upload(load_config(), path)
            except LostLibrary as ex:
                trail.step('hub library: ' + str(ex))
                _said_lost[0] = True
                _app().userInterface.messageBox(str(ex), 'QuickStack library')
            except Exception:
                _app().userInterface.messageBox('The library was saved locally but could not be uploaded to '
                                                'Fusion:\n' + traceback.format_exc(), 'QuickStack')


def _upload(cfg, path):
    fold = folder(cfg)
    if fold is None:
        raise RuntimeError('The library folder in Fusion was not found.')
    old = _shared(fold)
    # Someone else saved to the hub since we downloaded: merge their changes in first.
    newest = _newest(old)
    if newest is not None and _stamp(newest) != (_read(META, {}) or {}):
        from .library import merge_tables, first_join_base, atomic_write_json, SCHEMA
        tmp = CACHE + '.theirs'
        if newest.download(tmp, None) and os.path.exists(tmp):
            theirs, ours = _read(tmp), _read(path)
            if theirs is None or ours is None:
                # Unreadable isn't empty: merging {} would delete everything the other side has.
                raise RuntimeError('The library {} could not be read, so nothing was merged or uploaded. Your '
                                   'changes are saved on this computer.'.format(
                                       'downloaded from Fusion' if theirs is None else 'on this computer'))
            base, joined = _read(BASE), []
            if base is None:
                # First time this computer shares this library: its copy may be old.
                base, joined = first_join_base(_tables(ours), _tables(theirs))
                if joined:
                    atomic_write_json(BEFORE_JOIN, ours)
            merged, clashes = merge_tables(_tables(base), _tables(ours), _tables(theirs))
            merged['schema'] = SCHEMA
            atomic_write_json(path, merged)
            trail.step('hub library: merged a newer copy from Fusion ({} clash(es): {})'.format(
                len(clashes), ', '.join(clashes)))
            try:
                os.remove(tmp)
            except OSError:
                pass
            if joined:
                trail.step('hub library: first join, kept Fusion\'s version of: ' + ', '.join(joined))
                _app().userInterface.messageBox(
                    'This computer now uses the shared library in Fusion.\n\n{} entr{} different here, and the '
                    'shared version was kept. This computer\'s old library was saved as:\n{}'.format(
                        len(joined), 'y was' if len(joined) == 1 else 'ies were', BEFORE_JOIN), 'QuickStack library')
        else:
            raise RuntimeError('A newer library is in Fusion but could not be downloaded to merge with, '
                               'so it was not overwritten. Your changes are saved on this computer; '
                               'save again when online.')
    # Upload under the fixed name so Fusion can version it; keep a single library file.
    named = os.path.join(os.path.dirname(path), FILE_BASE + '.json')
    if os.path.abspath(named) != os.path.abspath(path):
        with open(path, 'r', encoding='utf-8') as f, open(named, 'w', encoding='utf-8') as g:
            g.write(f.read())
    trail.step('hub library: uploading')
    fut = fold.uploadFile(named)
    for _ in range(600):                       # up to ~60 s
        st = fut.uploadState
        if st == adsk.core.UploadStates.UploadFinished:
            break
        if st == adsk.core.UploadStates.UploadFailed:
            raise RuntimeError('Fusion reported the upload failed.')
        adsk.doEvents()
        import time
        time.sleep(0.1)
    new = fut.dataFile
    # If Fusion made a separate file instead of a new version, remove the older ones (same exact
    # name only, and their contents were merged above).
    for df in old:
        if new is not None and df.id != new.id:
            try:
                df.deleteMe()
            except Exception:
                pass
    if new is not None:
        _remember(new, named)
    # Keep the offline copy current: it's what QuickStack opens when Fusion can't be reached.
    if os.path.abspath(named) != os.path.abspath(CACHE):
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(named, 'r', encoding='utf-8') as f, open(CACHE + '.tmp', 'w', encoding='utf-8') as g:
            g.write(f.read())
        os.replace(CACHE + '.tmp', CACHE)


def start():
    global _event
    app = _app()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _event = app.registerCustomEvent(EVENT_ID)
    h = _Upload()
    _event.add(h)
    _handlers.append(h)


def stop():
    try:
        _app().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
