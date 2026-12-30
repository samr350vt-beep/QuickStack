"""The Reload button, against the Fusion stand-in."""
import importlib
import sys
import types
import unittest
from unittest import mock

from standin import FusionStandIn


class Reload(FusionStandIn):
    def setUp(self):
        super().setUp()
        sys.modules.pop('quickstack_reload', None)
        self.addCleanup(sys.modules.pop, 'quickstack_reload', None)
        self.mod = importlib.import_module('quickstack_reload')
        self.did, self.on, self.starts = [], True, True
        test = self

        class AddIn(object):
            isAddIn, folder = True, test.mod.HERE
            isRunning = property(lambda s: test.on)

            def stop(self):
                test.did.append('stop')
                test.on = False
                return True

            def run(self, wait):
                test.did.append('run')
                test.on = test.starts
                return test.starts
        self.addin = AddIn()
        self.app.scripts.itemByPath.side_effect = lambda p: self.addin if p == self.mod.HERE else None

    def test_stops_then_runs(self):
        self.assertIsNone(self.mod.reload())
        self.assertEqual((self.did, self.on), (['stop', 'run'], True))
        self.assertTrue(self.mod.just_reloaded())
        self.assertFalse(self.mod.just_reloaded())                  # says so once

    def test_another_copy_is_left_alone(self):
        self.app.scripts.itemByPath.side_effect = lambda p: None
        self.app.scripts.itemsByName.return_value = [types.SimpleNamespace(isAddIn=True, folder='/elsewhere/QuickStack')]
        self.assertIn('left running', self.mod.reload())
        self.assertEqual(self.did, [])

    def test_says_when_it_did_not_start_or_stop(self):
        self.starts = False
        self.assertIn('didn\'t start again', self.mod.reload())
        self.assertFalse(self.mod.just_reloaded())
        self.on, self.did[:] = True, []
        with mock.patch.object(type(self.addin), 'stop', lambda s: None):
            self.assertIn('didn\'t stop', self.mod.reload(wait=0))
        self.assertEqual(self.did, [])

    def test_the_button_waits_for_its_own_command(self):
        self.mod.ask()
        self.assertEqual(self.did, [])                              # Fusion calls the event when it's idle
        self.mod._kept[-1][1].notify(None)
        self.assertEqual((self.did, self.boxes), (['stop', 'run'], []))
        self.app.scripts.itemByPath.side_effect = RuntimeError('no')
        self.mod._kept[-1][1].notify(None)
        self.assertIn('Scripts and Add-Ins', self.boxes[-1])

    def test_works_again_after_a_reload(self):
        """Fusion drops the event when QuickStack stops, and then firing it does nothing."""
        events = {}
        self.app.registerCustomEvent.side_effect = lambda k: events.setdefault(k, mock.MagicMock())
        self.app.unregisterCustomEvent.side_effect = lambda k: bool(events.pop(k, None))
        self.app.fireCustomEvent.side_effect = lambda k, info='': k in events
        for click in (1, 2, 3):
            mod = importlib.reload(self.mod)                        # what the button does
            mod.ask()
            self.assertEqual(self.boxes, [])
            self.assertEqual(len(mod._kept), click)                 # earlier ones are kept too
            events[mod.EVENT_ID].add.call_args[0][0].notify(None)
            events.clear()
            self.assertEqual(self.did, ['stop', 'run'] * click)
            self.assertTrue(mod.just_reloaded())

    def test_no_warning_when_fusion_says_false(self):
        """Fusion's fireCustomEvent answers False even when the reload then runs."""
        self.app.fireCustomEvent.side_effect = lambda *a: False
        self.mod.ask()
        self.assertEqual(self.boxes, [])

    def test_goes_back_to_the_quickstack_tab(self):
        """In the workspace you're in, and only after the button: not each time Fusion starts."""
        sys.modules.pop('QuickStack', None)
        self.addCleanup(sys.modules.pop, 'QuickStack', None)
        qs = importlib.import_module('QuickStack')
        ui = self.app.userInterface
        for ws_id, tab_id in ((qs.WORKSPACE, qs.TAB_ID), ('CAMEnvironment', qs.TAB_ID + '_CAMEnvironment')):
            tabs = {tab_id: mock.MagicMock()}
            ui.activeWorkspace.id = ws_id
            ui.workspaces.itemById.return_value.toolbarTabs.itemById.side_effect = tabs.get
            qs._say_reloaded()
            tabs[tab_id].activate.assert_not_called()
            self.mod._asked[0] = True
            qs._say_reloaded()
            tabs[tab_id].activate.assert_called_once()
            self.assertIn('is running', self.boxes[-1])


if __name__ == '__main__':
    unittest.main()
