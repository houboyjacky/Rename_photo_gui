import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform == "darwin":
    from Foundation import NSDictionary, NSNumber

    from src.rename_media_gui import AppController, JobEvents, folder_path


@unittest.skipUnless(sys.platform == "darwin", "WKWebView bridge requires macOS")
class GUIBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_handles_quoted_filenames_spaces_and_percent_encoded_local_paths(self):
        folder = self.root / "資料 夾 #1"
        folder.mkdir()
        photo = folder / "照片.jpg"
        photo.touch()
        self.assertEqual(folder_path(f"'{photo}'"), folder)
        self.assertEqual(folder_path(str(folder)), folder)
        self.assertEqual(folder_path(photo.as_uri()), folder)

    def test_rejects_ambiguous_empty_remote_and_malformed_paths(self):
        for raw in ("''", '" "', "file://localhost", "file://remote/path", "file:///tmp/%00"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    folder_path(raw)

    def test_invalid_path_or_message_does_not_start_a_worker(self):
        controller = AppController.alloc().init()
        sent = []
        controller.send = sent.extend
        controller.running = False
        controller.cancelled = threading.Event()
        fields = {
            "source": str(self.root), "output": "", "recursive": False, "dryRun": True,
            "convert": False, "resolution": 3840, "quality": 90,
        }
        with patch("src.rename_media_gui.threading.Thread") as worker:
            controller.start(NSDictionary.dictionaryWithDictionary_({**fields, "source": "''"}))
            self.assertEqual(sent[-1]["field"], "source")
            controller.start(NSDictionary.dictionaryWithDictionary_({**fields, "dryRun": "false"}))
            self.assertEqual(sent[-1]["type"], "error")
            controller.start(NSDictionary.dictionaryWithDictionary_({**fields, "resolution": False}))
            self.assertEqual(sent[-1]["type"], "error")
        worker.assert_not_called()
        self.assertFalse(controller.running)

    def test_supported_webkit_options_reach_the_worker(self):
        controller = AppController.alloc().init()
        sent = []
        controller.send = sent.extend
        controller.cancelled = threading.Event()
        fields = {
            "source": str(self.root), "output": "", "recursive": False, "dryRun": True,
            "convert": True, "resolution": NSNumber.numberWithDouble_(1920.0),
            "quality": NSNumber.numberWithInt_(85),
        }
        with patch("src.rename_media_gui.threading.Thread") as worker:
            controller.start(NSDictionary.dictionaryWithDictionary_(fields))
        self.assertEqual(sent[-1]["type"], "started")
        worker.return_value.start.assert_called_once()
        root, options = worker.call_args.kwargs["args"]
        self.assertEqual(root, self.root)
        self.assertEqual(options["max_long_edge"], 1920)
        self.assertTrue(options["dry_run"])

    def test_large_log_queue_coalesces_progress_and_retains_result(self):
        events = JobEvents(log_limit=350)
        for index in range(1000):
            events.put({"type": "log", "text": str(index)})
            events.put({"type": "progress", "current": index})
        events.put({"type": "finished"})
        first = events.drain()
        rest = events.drain()
        self.assertIn("650", first[0]["text"])
        self.assertEqual(first[-1], {"type": "progress", "current": 999})
        logs = [item["text"] for item in [*first[1:], *rest] if item["type"] == "log"]
        self.assertEqual(logs, [str(index) for index in range(650, 1000)])
        self.assertEqual(rest[-1], {"type": "finished"})
        self.assertEqual(events.drain(), [])

    def test_only_local_main_frame_can_start_and_running_job_cannot_restart(self):
        from unittest.mock import Mock

        from Foundation import NSURL

        controller = AppController.alloc().init()
        controller.page = NSURL.fileURLWithPath_(str(self.root / "index.html"))
        controller.start = Mock()
        controller.send = Mock()
        controller.has_exiftool = True
        controller.running = False
        controller.panel = None
        message = Mock()
        message.body.return_value = {"action": "start"}
        frame = message.frameInfo.return_value
        frame.isMainFrame.return_value = False
        frame.request.return_value.URL.return_value = controller.page
        controller.userContentController_didReceiveScriptMessage_(None, message)
        frame.isMainFrame.return_value = True
        frame.request.return_value.URL.return_value = NSURL.fileURLWithPath_(str(self.root / "other.html"))
        controller.userContentController_didReceiveScriptMessage_(None, message)
        controller.start.assert_not_called()
        frame.request.return_value.URL.return_value = controller.page
        controller.userContentController_didReceiveScriptMessage_(None, message)
        controller.running = True
        controller.userContentController_didReceiveScriptMessage_(None, message)
        controller.start.assert_called_once_with({"action": "start"})
        self.assertEqual(controller.send.call_args.args[0][0]["type"], "error")
