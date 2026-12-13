"""Exercise UI continuations against the app-owned scheduler without live I/O."""
from unittest.mock import Mock, patch
from test_starfleet_v3_crossplatform import RuntimeFixture

SOURCE = '2026-12-12T05:00:00+00:00'
FILES = '2026-12-12T05:01:00+00:00'
DOWNLOAD = '2026-12-12T05:02:00+00:00'


class SyncPipelineTests(RuntimeFixture):
    def test_manual_chain_and_background_pulse_do_not_duplicate_work(self):
        self.desktop.save({'status': 'success', 'finished_at': SOURCE})
        self.wb.ai_organizer.snapshot = lambda: {
            'enabled': True, 'provider': 'compatible', 'summary_mode': 'auto_announcements'}
        self.wb.ai_organizer.summarize_batch = Mock()
        with patch.object(self.files, 'start', return_value={'ok': True}) as scan, \
                patch.object(self.download, 'start_batch', return_value={'status': 'running'}) as download:
            request = dict(action='sync_files', consent=True, courses=[11, 22],
                           after_stage='desktop', after_sync=SOURCE)
            self.wb.action(request)
            self.pulse()
            scan.assert_called_once_with({'consent': True, 'courses': [11, 22]})
            self.wb.ai_organizer.summarize_batch.assert_called_once_with(scope='announcements', consent=True)
            self.files.save({'status': 'partial', 'finished_at': FILES})
            self.pulse()
            result = self.wb.action(dict(action='download_course_files', consent=True,
                                         after_stage='files', after_sync=FILES))
            self.assertEqual(result['status'], 'already_started')
            download.assert_called_once_with({'consent': True})
            self.download.save({'status': 'success', 'finished_at': DOWNLOAD})
            self.wb.action(dict(action='cloud_sync_run', consent=True,
                                after_stage='download', after_sync=DOWNLOAD))
            self.pulse()
            self.adapter.publish.assert_called_once_with(self.root)

    def test_no_missing_files_uploads_exactly_once(self):
        self.files.save({'status': 'success', 'finished_at': FILES})
        with patch.object(self.download, 'start_batch', return_value={'status': 'available'}) as download:
            result = self.wb.action(dict(action='download_course_files', consent=True,
                                         after_stage='files', after_sync=FILES))
            self.assertEqual(result['status'], 'available')
            self.join_workers()
            self.pulse()
            download.assert_called_once_with({'consent': True})
            self.adapter.publish.assert_called_once_with(self.root)

    def test_stale_cloud_request_cannot_replay_after_download_failure(self):
        self.files.save({'status': 'success', 'finished_at': FILES})
        self.download.save({'status': 'failed', 'finished_at': DOWNLOAD})
        with patch.object(self.download, 'start_batch') as download:
            for stage, when in [('download', SOURCE), ('files', FILES)]:
                result = self.wb.action(dict(action='cloud_sync_run', consent=True,
                                             after_stage=stage, after_sync=when))
                self.assertEqual(result['status'], 'already_started')
            self.pulse()
            download.assert_not_called()
        self.adapter.publish.assert_not_called()

    def test_discovery_does_not_start_a_sync_but_subsequent_live_sync_does(self):
        self.desktop.save({'operation': 'discover', 'status': 'success', 'finished_at': SOURCE})
        with patch.object(self.files, 'start') as scan:
            self.pulse()
            scan.assert_not_called()
            with patch.object(self.desktop, 'run'):
                self.wb.action(dict(action='manual_sync', mode='live', consent=True, courses=[11, 22]))
                self.join_workers()
            run = self.desktop.state()
            self.assertEqual(run['operation'], 'sync')
            self.desktop.save(dict(run, status='success', finished_at=FILES))
            self.pulse()
            scan.assert_called_once_with({'consent': True, 'courses': [11, 22]})

    def test_disabled_auto_upload_honored_even_if_ui_was_open_before_change(self):
        self.wb.store.set_setting('cloud_sync_config',
                                  dict(type='folder', folder=str(self.private / 'mirror'), auto_upload=False))
        self.download.save({'status': 'partial', 'finished_at': DOWNLOAD})
        self.wb.action(dict(action='cloud_sync_run', consent=True,
                            after_stage='download', after_sync=DOWNLOAD))
        self.pulse()
        self.adapter.publish.assert_not_called()
        self.upload()  # Explicit uploads are still allowed.
        self.adapter.publish.assert_called_once_with(self.root)
