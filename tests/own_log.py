"""Import this in any test that runs the add-in's Fusion code: the tests write a log of their own, so they
never wipe the one QuickStack keeps on this computer."""
import os
import tempfile

from qs import trail

REAL = trail.PATH
trail.PATH = os.path.join(tempfile.gettempdir(), 'QuickStack_tests.log')
