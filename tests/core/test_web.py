import json
import tempfile
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from helpdesk.web import SALHandler


class WebTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.output = Path(directory) / "runs" / "buoi1.txt"
        self.enterContext(patch("helpdesk.web.RUN_PATH", self.output))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), SALHandler))
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def post(self, path, payload):
        request = Request(
            self.base + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
        )
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_home_exposes_both_modes_and_only_serves_public_routes(self):
        with urlopen(self.base, timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertIn('id="run-samples"', page)
        self.assertIn('id="open-chat"', page)
        with self.assertRaises(HTTPError) as error:
            urlopen(self.base + "/.env", timeout=5)
        self.assertEqual(error.exception.code, 404)

    def test_three_samples_are_saved_and_download_matches_the_file(self):
        result = self.post("/api/samples", {"mode": "offline"})
        runs = result["runs"]
        self.assertEqual(result["output"], "runs/buoi1.txt")
        self.assertEqual([run["stop_reason"] for run in runs], ["answered", "answered", "needs_input"])
        self.assertEqual([run["tool_calls"] for run in runs], [1, 1, 0])
        self.assertEqual([run["api_calls"] for run in runs], [0, 0, 0])
        self.assertEqual(runs[0]["intent"]["phone"], "0000000000")
        text = self.output.read_text(encoding="utf-8")
        for run in runs:
            self.assertIn(run["question"], text)
            self.assertIn(run["answer"], text)
        with urlopen(self.base + "/runs/buoi1.txt", timeout=5) as response:
            self.assertEqual(response.read(), self.output.read_bytes())

    def test_overwrites_existing_run_when_windows_refuses_rename(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b"old output " * 300)
        with patch.object(Path, "replace", side_effect=PermissionError("open file denies renaming")):
            result = self.post("/api/samples", {"mode": "offline"})
        self.assertEqual(result["output"], "runs/buoi1.txt")
        self.assertEqual(len(result["runs"]), 3)
        text = self.output.read_text(encoding="utf-8")
        self.assertIn("Câu 3.", text)
        self.assertNotIn("old output", text)

    def test_keeps_results_available_when_the_file_cannot_be_written(self):
        self.output.parent.mkdir()
        self.output.write_text("previous run", encoding="utf-8")
        with patch("helpdesk.samples._save_output", side_effect=PermissionError("file denies writing")):
            result = self.post("/api/samples", {"mode": "offline"})
        self.assertIsNone(result["output"])
        self.assertEqual(len(result["runs"]), 3)
        self.assertIn("Câu 3.", result["download_text"])
        self.assertTrue(result["warning"])
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous run")

    def test_chat_can_continue_from_the_lookup_kind_returned_by_the_api(self):
        pending_lookup = None
        for question, reason in (
            ("bạn là ai", "answered"),
            ("tra đơn abc1222 giúp", "invalid_code"),
            ("đã nói là tra rồi mà", "needs_input"),
            ("mã là abc1222", "invalid_code"),
            ("tm1001", "answered"),
        ):
            payload = {"mode": "offline", "question": question, "pending_lookup": pending_lookup}
            result = self.post("/api/chat", payload)["run"]
            self.assertEqual(result["stop_reason"], reason)
            pending_lookup = result["pending_lookup"]
        self.assertEqual(result["tool_calls"], 1)
        self.assertIn("đang giao", result["answer"])
        self.assertIsNone(pending_lookup)

    def test_chat_toggle_controls_execution_and_tracks_model_usage(self):
        request = {"mode": "offline", "question": "Laptop LT02 còn hàng không?"}
        with_tools = self.post("/api/chat", {**request, "use_tools": True})["run"]
        self.assertEqual((with_tools["api_calls"], with_tools["model_calls"], with_tools["tool_calls"]), (0, 3, 1))
        self.assertIn("hết hàng", with_tools["answer"])

        without_tools = self.post("/api/chat", {**request, "use_tools": False})["run"]
        self.assertEqual(without_tools["stop_reason"], "tools_disabled")
        self.assertEqual((without_tools["model_calls"], without_tools["tool_calls"]), (1, 0))
        self.assertFalse(self.output.exists())

    def test_rejects_non_boolean_tool_setting(self):
        with self.assertRaises(HTTPError) as error:
            self.post("/api/chat", {"mode": "offline", "question": "Tra TM1001", "use_tools": "false"})
        self.assertEqual(error.exception.code, 400)
