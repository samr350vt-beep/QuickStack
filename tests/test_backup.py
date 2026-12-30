"""The once-a-day copy of the library in Fusion."""
import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from qs import backup as B
from qs import config_file
from standin import FusionStandIn

ON = {'library_backup': True, 'hub_library_folder_id': 'f'}


class When(unittest.TestCase):
    def test_only_when_the_cloud_is_allowed(self):
        self.assertTrue(B.on(ON))
        for off in ({}, {'library_backup': True}, dict(ON, library_backup=False), dict(ON, hub_library=True),
                    dict(ON, local_jobs=True), dict(ON, local_jobs=True, local_folder='/x'),
                    dict(ON, **{config_file.UNREADABLE: True}), dict(ON, **{config_file.LOST: True})):
            self.assertFalse(B.on(off), off)

    def test_once_a_day_when_it_changed(self):
        s = B.made('a', 'f', '2027-01-04', 'n')
        self.assertTrue(B.due({}, 'a', 'f', '2027-01-04'))
        self.assertFalse(B.due(s, 'a', 'f', '2027-01-09'))           # nothing changed
        self.assertFalse(B.due(s, 'b', 'f', '2027-01-04'))           # already made one today
        self.assertTrue(B.due(s, 'b', 'f', '2027-01-05'))
        self.assertTrue(B.due(s, 'a', 'g', '2027-01-04'))            # another folder

    def test_each_computer_has_its_own_file(self):
        self.assertEqual([B.file_name(n) for n in ('Shop-Mac.local', 'CAM 2', 'a/b:c', '', None)],
                         ['QuickStack library backup (Shop-Mac)', 'QuickStack library backup (CAM 2)',
                          'QuickStack library backup (a b c)'] + ['QuickStack library backup (this computer)'] * 2)

    def test_late(self):
        s = B.waiting(B.waiting(B.made('a', 'f', '2027-01-01', 'n'), '2027-01-02'), '2027-01-05')
        self.assertEqual([B.late(s, d) for d in ('2027-01-08', '2027-01-09')], [0, 7])
        self.assertEqual(B.late(B.made('a', 'f', '2027-01-01', 'n'), '2027-03-01'), 0)    # not due isn't late


class Upload(FusionStandIn):
    def setUp(self):
        super().setUp()
        self.fb, reg = self.load('fusion_backup'), self.load('fusion_register')
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.lib = os.path.join(self.dir, 'library.json')
        self.write({'machines': {}, 'n': 1})
        self.cfg, self.day = dict(ON), '2027-01-04'
        for o, n, v in ((reg, 'CONFIG_DIR', self.dir), (reg, 'library_path', lambda: self.lib),
                        (reg, 'load_config', lambda: self.cfg), (self.fb, '_today', lambda: self.day),
                        (self.load('fusion_fixcache'), 'offline', lambda: self.off)):
            self.put(mock.patch.object(o, n, v))
        self.node = self.put(mock.patch.object(self.fb.platform, 'node', return_value='Mill-PC'))
        self.again = self.put(mock.patch.object(self.fb, '_again'))
        self.off = False
        S = self.adsk.core.UploadStates
        S.UploadProcessing, S.UploadFinished, S.UploadFailed = 0, 1, 2
        self.S, self.sent = S, []
        self.fold = mock.MagicMock()
        self.fold.name = 'Library'
        self.fold.uploadFile.side_effect = self.upload
        self.app.data.findFolderById.side_effect = lambda k: self.fold if k == 'f' else None

    def write(self, data):
        with open(self.lib, 'w') as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def upload(self, path):
        with open(path) as f:
            self.sent.append((os.path.basename(path), json.load(f)))
        self.path = path
        self.future = types.SimpleNamespace(uploadState=self.S.UploadProcessing,
                                            dataFile=types.SimpleNamespace(id='d', versionNumber=len(self.sent)))
        return self.future

    def event(self, state=None):
        if state is not None:
            self.future.uploadState = state
        self.fb._Backup().notify(None)

    def test_a_backup_a_day(self):
        self.event()
        self.assertEqual(self.sent, [('QuickStack library backup (Mill-PC).json', {'machines': {}, 'n': 1})])
        self.event()                                                  # still running: looked at again later
        self.assertEqual((len(self.sent), self.again.call_count), (1, 2))
        self.event(self.S.UploadFinished)
        self.assertFalse(os.path.exists(os.path.dirname(self.path)))
        self.write({'machines': {}, 'n': 2})
        self.event()
        self.assertEqual(len(self.sent), 1)                           # not twice in a day
        self.day, self.node.return_value = '2027-01-05', 'dhcp-17'
        self.event()
        self.event(self.S.UploadFinished)
        self.assertEqual(self.sent[1][0], self.sent[0][0])            # the same file, whatever the network says
        self.day = '2027-01-06'
        self.event()
        self.assertEqual(len(self.sent), 2)                           # nothing new since
        self.assertEqual(self.boxes, [])                              # and never a message about it
        with open(self.lib) as f:
            self.assertEqual(json.load(f)['n'], 2)                    # the one here is only read

    def test_waits_for_an_open_dialog(self):
        self.app.userInterface.activeCommand = 'QuickStack_Orient'
        self.event()
        self.assertEqual((self.sent, self.again.call_count), ([], 1))

    def test_turned_off_or_never_the_cloud(self):
        for cfg in ({}, dict(ON, local_jobs=True, local_folder='/x')):
            self.cfg = cfg
            self.event()
        self.assertEqual(self.sent, [])

    def test_a_damaged_library_is_not_backed_up(self):
        for bad in ('{"machines": {', '[]', '{}'):
            self.write(bad)
            self.event()
        self.assertEqual(self.sent, [])

    def test_failures_are_tried_again_and_said_after_a_week(self):
        self.event()
        self.event(self.S.UploadFailed)
        self.assertEqual(self.boxes, [])
        self.off = True
        for self.day in ('2027-01-05', '2027-01-11', '2027-01-12'):
            self.event()
        self.assertEqual(len(self.boxes), 1)                          # once, not every command
        self.assertIn('for 7 days', self.boxes[0])
        self.off = False
        self.event()
        self.event(self.S.UploadFinished)
        self.assertNotIn('since', self.fb._state())

    def test_an_upload_that_hangs(self):
        self.event()
        self.fb._job['at'] -= 1000
        self.event()
        self.assertEqual((self.fb._job, 'since' in self.fb._state()), ({}, True))

    def test_settings_hears_what_came_of_it(self):
        self.fb.queue(self.cfg, report=True)
        self.app.fireCustomEvent.assert_called_once()
        self.event()
        self.event(self.S.UploadFinished)
        self.assertIn('backed up to Fusion, in "Library"', self.boxes[-1])
        self.fold = None
        self.fb.queue(self.cfg, report=True)
        self.event()
        self.assertIn('could not be opened', self.boxes[-1])


if __name__ == '__main__':
    unittest.main()
