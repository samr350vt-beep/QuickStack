"""Keeps Fusion's own Save from uploading a job that stays on this computer: the save is cancelled and
the job is exported to the local jobs folder instead. Other designs save as usual.
A save that can't be checked is stopped too.

The property that cancels a save is `isOperationCancelled`. Fusion's help for documentSaving says
`isSaveCanceled`, which doesn't exist: setting it does nothing and the file uploads."""

import traceback

import adsk.core
import adsk.fusion

from . import config_file, trail

EVENT_ID = 'QuickStack_LocalSave'
REASON = 'This QuickStack job stays on this computer, so it was not saved to the cloud.'
REASON_UNREAD = 'QuickStack could not check this design, so it was not saved to the cloud.'
_handlers = []
_waiting = []                    # documents whose save was cancelled, still to export


def _design(doc):
    return adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType')) if doc else None


def keep_off_cloud(design):
    """True when this design is a job made to stay on this computer and must not be saved to the cloud."""
    from . import fusion_job as J
    marked = any(design.attributes.itemByName(J.ATTR, n) is not None
                 for n in (J.LOCAL_ATTR, J.UNSURE_ATTR, 'export_name'))
    if not marked:
        return False
    try:
        return J.where_to_save(design)[0] != config_file.CLOUD
    except Exception:
        trail.step('Save: could not tell where the job goes, so not to the cloud\n' + traceback.format_exc())
        return True


def _clear():
    """After a Fusion call fails, the next one raises the same error, even the cancel or a message box."""
    try:
        from .fusion_setup import clear_api_error
        clear_api_error()
    except Exception:
        trail.step('Save: could not clear the last error\n' + traceback.format_exc())


def _cancel(args, reason):
    """Stop this save. True when Fusion took it; otherwise the user is told it may be uploading."""
    _clear()
    try:
        # Python lets you set a name that isn't there and read it back, so look for the real one first.
        if not hasattr(args, 'isOperationCancelled'):
            raise RuntimeError('this Fusion has no isOperationCancelled')
        args.isOperationCancelled = True
        if not args.isOperationCancelled:
            raise RuntimeError('Fusion did not accept the cancel')
    except Exception:
        trail.step('Save: could NOT be stopped\n' + traceback.format_exc())
        _tell('⚠ QuickStack could not stop this save. It may be a job that has to stay on this computer, '
              'and Fusion may be uploading it now.')
        return False
    try:
        args.cancelReason = reason
    except Exception:
        _clear()
    return True


def _tell(text):
    _clear()
    adsk.core.Application.get().userInterface.messageBox(text, 'QuickStack')


def _unread(args):
    """The design couldn't be read, so it isn't known whether it's a job that stays on this computer. Not
    sure means not saved, whatever the settings say."""
    if _cancel(args, REASON_UNREAD):
        trail.step('Save: stopped, the design could not be checked')
        _tell('⚠ This design was NOT saved. QuickStack could not check whether it has to stay on this computer, '
              'so it stopped the save.\n\nTry again. If it keeps happening, export it yourself (File > Export, '
              '.f3d). Only if you are sure it may go to the cloud: stop QuickStack (Utilities > Add-Ins), then save.')


class _Saving(adsk.core.DocumentEventHandler):
    def notify(self, args):
        app = adsk.core.Application.get()
        try:
            doc = args.document or app.activeDocument
            if doc is None:
                raise RuntimeError('no document to check')
            design = _design(doc)
            if design is None or not keep_off_cloud(design):
                return
        except Exception:
            trail.step('Save: could not check this design\n' + traceback.format_exc())
            _unread(args)
            return
        if not _cancel(args, REASON):
            return
        trail.step('Save: kept off the cloud')
        # Export once Fusion has finished with the cancelled save, not from inside it.
        if not any(d == doc for d in _waiting):
            _waiting.append(doc)
        try:
            # Its answer means nothing: Fusion 2707 says False and still calls _Export.
            app.fireCustomEvent(EVENT_ID, '')
        except Exception:
            trail.step('Save: export could not be started\n' + traceback.format_exc())
            _waiting[:] = [d for d in _waiting if d != doc]
            _tell('⚠ The job was kept off the cloud, but it was NOT exported either. Before you close it, export it '
                  'yourself (File > Export, .f3d) or save again.')


def export_waiting():
    """Export every job whose save was cancelled. Returns what to tell the user, one text per job."""
    from .fusion_job import _save
    out = []
    while _waiting:
        doc = _waiting.pop(0)
        try:
            design = _design(doc) if doc.isValid else None
            # Asked again: the settings could have changed, and _save may only export here.
            if design is None or not keep_off_cloud(design):
                out.append('⚠ The job was not exported. Export it yourself (File > Export, .f3d).')
            else:
                out.append(_save(design, 'QuickStack: local save').strip())
        except Exception:
            trail.step('Save: export failed\n' + traceback.format_exc())
            out.append('⚠ The job was not exported. Export it yourself (File > Export, .f3d).')
    return out


class _Export(adsk.core.CustomEventHandler):
    def notify(self, args):
        said = export_waiting()
        if said:
            adsk.core.Application.get().userInterface.messageBox(
                'This job stays on this computer, so Fusion\'s Save did not send it to the cloud.\n\n{}\n\n'
                'When you close it, choose Don\'t Save.'.format('\n\n'.join(said)), 'QuickStack')


def is_on():
    """True while Fusion's saves are being checked."""
    return bool(_handlers)


def start():
    stop()
    if not hasattr(adsk.core.DocumentEventArgs, 'isOperationCancelled'):
        raise RuntimeError('this Fusion has no isOperationCancelled, so a save can\'t be stopped')
    app = adsk.core.Application.get()
    try:
        event = app.registerCustomEvent(EVENT_ID)
        for ev, h in ((event, _Export()), (app.documentSaving, _Saving())):
            if ev.add(h) is False:
                raise RuntimeError('Fusion did not accept the save check')
            _handlers.append((ev, h))
    except Exception:
        _clear()
        stop()                                       # is_on() must not say yes with only half of it on
        raise


def stop():
    app = adsk.core.Application.get()
    for ev, h in _handlers:
        try:
            ev.remove(h)
        except Exception:
            pass
    _handlers.clear()
    _waiting.clear()
    try:
        app.unregisterCustomEvent(EVENT_ID)
    except Exception:
        pass
