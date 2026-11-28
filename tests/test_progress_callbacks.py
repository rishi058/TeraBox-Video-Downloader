import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram_logic import progress_callbacks


MIB = 1024 * 1024


class DownloadProgressTests(unittest.TestCase):
    def setUp(self):
        self.status = SimpleNamespace(edit=AsyncMock())
        self.loop = object()
        self.clock = self.enterContext(patch.object(progress_callbacks.time, "time", return_value=100))
        self.enterContext(patch.object(progress_callbacks.random, "uniform", return_value=0))
        self.enterContext(patch.object(progress_callbacks, "_next_progress_delay", return_value=5))
        # Run scheduled edits synchronously so assertions see their final text.
        self.schedule = self.enterContext(patch.object(
            progress_callbacks.asyncio, "run_coroutine_threadsafe",
            side_effect=lambda coroutine, loop: asyncio.run(coroutine),
        ))

    def test_hls_percentage_advances_with_known_metadata_size(self):
        callback = progress_callbacks.make_download_progress_cb(
            self.status, "video.mp4", "25.0 MB", self.loop, expected_total=25 * MIB,
        )

        callback(4 * MIB, 0)
        self.clock.return_value = 105
        callback(10 * MIB, 0)
        self.clock.return_value = 110
        callback(25 * MIB, 0)

        texts = [call.args[0] for call in self.status.edit.await_args_list]
        self.assertIn("**16%** (4.0 MB / 25.0 MB)", texts[0])
        self.assertIn("**40%** (10.0 MB / 25.0 MB)", texts[1])
        self.assertIn("**100%** (25.0 MB / 25.0 MB)", texts[2])
        self.assertIs(self.schedule.call_args.args[1], self.loop)

    def test_downloader_total_overrides_metadata_size(self):
        callback = progress_callbacks.make_download_progress_cb(
            self.status, "video.mp4", "25.0 MB", self.loop, expected_total=25 * MIB,
        )

        callback(4 * MIB, 20 * MIB)

        self.assertIn("**20%** (4.0 MB / 20.0 MB)", self.status.edit.await_args.args[0])

    def test_hls_updates_remain_throttled(self):
        callback = progress_callbacks.make_download_progress_cb(
            self.status, "video.mp4", "25.0 MB", self.loop, expected_total=25 * MIB,
        )

        callback(4 * MIB, 0)
        self.clock.return_value = 101
        callback(5 * MIB, 0)

        self.status.edit.assert_awaited_once()
        # Completion must still be reported during the throttle window.
        callback(25 * MIB, 0)
        self.assertEqual(self.status.edit.await_count, 2)
        self.assertIn("**100%**", self.status.edit.await_args.args[0])

    def test_estimated_total_does_not_display_more_than_100_percent(self):
        callback = progress_callbacks.make_download_progress_cb(
            self.status, "video.mp4", "25.0 MB", self.loop, expected_total=25 * MIB,
        )

        callback(26 * MIB, 0)

        self.assertIn("**100%** (26.0 MB / 25.0 MB)", self.status.edit.await_args.args[0])

    def test_unknown_total_keeps_byte_progress_without_division_error(self):
        callback = progress_callbacks.make_download_progress_cb(
            self.status, "video.mp4", "Unknown", self.loop,
        )

        callback(4 * MIB, 0)

        self.assertIn("(4.0 MB / Unknown)", self.status.edit.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
