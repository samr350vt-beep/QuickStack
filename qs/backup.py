"""When the once-a-day copy of the library in Fusion is due. No Fusion in here (see fusion_backup.py)."""

import datetime
import hashlib
import json
import re

from . import config_file

KEY = 'library_backup'                  # the tick in Settings
FILE_BASE = 'QuickStack library backup'  # never taken for the shared library, which is "QuickStack library"
WARN_DAYS = 7


def file_name(computer):
    """Each computer has its own backup file, so two that use one folder don't save over each other's."""
    name = re.sub(r'[^\w -]+', ' ', (computer or '').split('.')[0]).strip()
    return '{} ({})'.format(FILE_BASE, name or 'this computer')


def read(path):
    """(bytes, fingerprint) of a library file, or None when it isn't one: a damaged library is never backed up."""
    try:
        with open(path, 'rb') as f:
            raw = f.read()
        data = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get('machines'), dict):
        return None
    return raw, hashlib.sha256(raw).hexdigest()


def on(cfg):
    """Backups are ticked, have a folder, the library isn't in Fusion already, and settings allow the cloud."""
    cfg = cfg or {}
    return bool(cfg.get(KEY) and cfg.get('hub_library_folder_id') and not cfg.get('hub_library')
                and config_file.where_jobs_go(cfg)[0] == config_file.CLOUD)


def due(state, fingerprint, folder, today):
    """Changed since the last backup, and none made yet today. A new folder gets one straight away."""
    if state.get('folder') != folder or not state.get('name'):
        return True
    return state.get('sha') != fingerprint and state.get('day') != today


def waiting(state, today):
    """The state while a backup is due and not made: 'since' is the first day it was."""
    return dict(state, since=state.get('since') or today)


def made(fingerprint, folder, today, name, file_id=None, version=None):
    return {'name': name, 'sha': fingerprint, 'folder': folder, 'day': today, 'id': file_id, 'version': version}


def late(state, today):
    """Days a backup has been due without one being made, when that's long enough to say so. Else 0."""
    try:
        days = (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(state['since'])).days
    except (KeyError, TypeError, ValueError):
        return 0
    return days if days >= WARN_DAYS else 0
