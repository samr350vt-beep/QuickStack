"""Stopping QuickStack lets go of every Fusion body. One freed after Fusion's modeler has shut down crashes Fusion."""
import importlib
import sys
import unittest
import weakref
from unittest import mock

import own_log  # noqa: F401
from standin import FusionStandIn


class Body(object):
    """Stands in for a temporary body."""


class Stop(FusionStandIn):
    def setUp(self):
        super().setUp()
        sys.modules.pop('QuickStack', None)
        self.addCleanup(sys.modules.pop, 'QuickStack', None)
        self.mod = importlib.import_module('QuickStack')

    def held(self):
        """A body in the fixture copies, and one in a dialog that holds its own handler."""
        stack, jaw = (importlib.import_module('qs.' + n) for n in ('fusion_stack', 'fusion_softjaw'))
        copy, part = Body(), Body()
        stack._COPY_CACHE['urn'] = ([('Body1', copy)], {})

        class Dialog(object):
            pass
        dialog = Dialog()
        dialog.part, dialog.handler = part, lambda: dialog
        jaw._handlers.append(dialog.handler)
        return weakref.ref(copy), weakref.ref(part)

    def test_every_body_is_freed(self):
        refs = self.held()
        self.assertTrue(all(r() is not None for r in refs))
        self.mod.stop(None)
        self.assertEqual([r() for r in refs], [None, None])

    def test_also_when_the_toolbar_is_already_gone(self):
        refs = self.held()
        with mock.patch.object(self.mod, '_panel', side_effect=RuntimeError('no toolbar')):
            self.mod.stop(None)
        self.assertEqual([r() for r in refs], [None, None])


if __name__ == '__main__':
    unittest.main()
