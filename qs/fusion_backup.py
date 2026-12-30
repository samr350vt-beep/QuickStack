"""Once a day: a copy of this computer's library in a Fusion folder, where Fusion keeps the older versions.

One way only. QuickStack always works from the library on this computer. The upload runs in the background
after a command has closed: nothing waits for it, a timer looks if it has finished."""

import datetime
import os
import platform
import tempfile
import threading
import time
import traceback

import adsk.core

from . import backup, trail

EVENT_ID = 'QuickStack_LibraryBackup'
EVERY = 3.0             # seconds between looks (a dialog still open, or an upload still running)
GIVE_UP = 300           # seconds for one upload
_handlers = []
_timer = [None]
_job = {}               # the upload that's running
_report = [False]       # tell the user what comes of the next one (Settings)
_said = [False]         # the "no backup for days" message, once each time Fusion is open


def _app():
    return adsk.core.Application.get()


def _state_path():
    from .fusion_register import CONFIG_DIR
    return os.path.join(CONFIG_DIR, 'library-backup-state.json')


def _state():
    import json
    try:
        with open(_state_path(), 'r', encoding='utf-8') as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(state):
    from .library import atomic_write_json
    try:
        atomic_write_json(_state_path(), state)
    except OSError:
        trail.step('library backup: its state could not be saved')


def _today():
    return datetime.date.today().isoformat()


def last_line():
    s = _state()
    return 'Last backup: {}.'.format(s['day']) if s.get('day') else 'No backup made yet.'


def queue(cfg, report=False):
    """Look whether a backup is due once Fusion is idle. Cheap: it's called each time the library is opened."""
    if report:
        _report[0] = True
    if _job or _timer[0] is not None or not backup.on(cfg):
        return
    _fire()


def _fire():
    try:
        _app().fireCustomEvent(EVENT_ID, '')
    except Exception:
        pass


def _again():
    def go():
        _timer[0] = None
        _fire()
    if _timer[0] is None:
        _timer[0] = threading.Timer(EVERY, go)
        _timer[0].daemon = True
        _timer[0].start()


def _say(text):
    _app().userInterface.messageBox(text, 'QuickStack library backup')


def _failed(why):
    """Not made: it's tried again the next time QuickStack is used. Said out loud after a week."""
    _job.clear()
    trail.step('library backup: not made: ' + why)
    state = backup.waiting(_state(), _today())
    _keep(state)
    days = backup.late(state, _today())
    if _report[0] or (days and not _said[0]):
        _report[0], _said[0] = False, True
        _say('The library could not be backed up to Fusion{}.\n{}\n\nYour library on this computer is fine. '
             'QuickStack will try again.'.format(' for {} days'.format(days) if days else '', why))


def _begin():
    from .fusion_register import load_config, library_path
    from .fusion_fixcache import offline
    cfg = load_config()
    if not backup.on(cfg):                     # looked at again here: it may have been turned off since
        _report[0] = False
        return
    path, fid, state = library_path(), cfg['hub_library_folder_id'], _state()
    if not os.path.exists(path):
        return
    got = backup.read(path)
    if got is None:
        return _failed('The library file could not be read: ' + path)
    raw, sha = got
    if not _report[0] and not backup.due(state, sha, fid, _today()):
        return
    if offline():
        return _failed('Fusion is offline.')
    fold = _app().data.findFolderById(fid)
    if fold is None:
        return _failed('The hub folder chosen in Settings could not be opened.')
    # The name it had last time: a Mac's network name can change from day to day.
    base = state.get('name') or backup.file_name(platform.node())
    copy = os.path.join(tempfile.mkdtemp(prefix='qs_backup_'), base + '.json')
    with open(copy, 'wb') as f:
        f.write(raw)
    trail.step('library backup: uploading')
    _job.update(future=fold.uploadFile(copy), copy=copy, sha=sha, folder=fid, name=fold.name, base=base, at=time.monotonic())
    _again()


def _look():
    """Has the running upload finished?"""
    state, S = _job['future'].uploadState, adsk.core.UploadStates
    if state == S.UploadFailed:
        _tidy()
        return _failed('Fusion reported that the upload failed.')
    if state != S.UploadFinished:
        if time.monotonic() - _job['at'] > GIVE_UP:
            _tidy()
            return _failed('The upload did not finish in {} minutes.'.format(GIVE_UP // 60))
        return _again()
    fid = version = None
    try:
        df = _job['future'].dataFile
        fid, version = df.id, df.versionNumber
    except Exception:
        pass
    _keep(backup.made(_job['sha'], _job['folder'], _today(), _job['base'], fid, version))
    trail.step('library backup: made (version {})'.format(version))
    name, base = _job['name'], _job['base']
    _tidy()
    _job.clear()
    if _report[0]:
        _report[0] = False
        _say('Your library is backed up to Fusion, in "{}", as "{}".\n\nThis happens once a day from now on, on '
             'days it has changed. You keep working from the library on this computer.'.format(name, base))


def _tidy():
    try:
        os.remove(_job['copy'])
        os.rmdir(os.path.dirname(_job['copy']))
    except OSError:
        pass


class _Backup(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            if _job:
                return _look()
            if (_app().userInterface.activeCommand or 'SelectCommand') != 'SelectCommand':
                return _again()                # a dialog is open: Fusion refuses folders until it closes
            _begin()
        except Exception as ex:
            trail.step('library backup failed:\n' + traceback.format_exc())
            _failed(str(ex).splitlines()[0] if str(ex) else type(ex).__name__)


def start():
    app = _app()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    h = _Backup()
    app.registerCustomEvent(EVENT_ID).add(h)
    _handlers.append(h)
    from .fusion_register import load_config
    queue(load_config())


def stop():
    if _timer[0] is not None:
        _timer[0].cancel()
        _timer[0] = None
    if _job:
        _tidy()
        _job.clear()
    try:
        _app().unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
    _handlers.clear()
