"""Reload: turns QuickStack off and on again, to load an update. The work is in quickstack_reload.py."""

import importlib
import os
import traceback

import adsk.core

CMD_ID = 'QuickStack_Reload'
_handlers = []


def _ui():
    return adsk.core.Application.get().userInterface


class _Created(adsk.core.CommandCreatedEventHandler):
    def notify(self, args):
        class Execute(adsk.core.CommandEventHandler):
            def notify(self, a):
                try:
                    import quickstack_reload
                    importlib.reload(quickstack_reload).ask()      # it stays loaded, so read an updated one
                except Exception:
                    _ui().messageBox(traceback.format_exc(), 'QuickStack')
        h = Execute()
        args.command.execute.add(h)
        _handlers.append(h)


def start(panel, resources):
    ui = _ui()
    from .fusion_ui import clear_command
    clear_command(ui, CMD_ID)
    cd = ui.commandDefinitions.itemById(CMD_ID) or ui.commandDefinitions.addButtonDefinition(
        CMD_ID, 'Reload', 'Turn QuickStack off and on again. Use it after you update QuickStack.',
        os.path.join(resources, 'reload'))
    h = _Created()
    cd.commandCreated.add(h)
    _handlers.append(h)
    ctrl = panel.controls.itemById(CMD_ID) or panel.controls.addCommand(cd)
    ctrl.isPromoted = True


def stop(panel):
    ui = _ui()
    if panel:
        c = panel.controls.itemById(CMD_ID)
        if c:
            c.deleteMe()
    cd = ui.commandDefinitions.itemById(CMD_ID)
    if cd:
        cd.deleteMe()
    _handlers.clear()
