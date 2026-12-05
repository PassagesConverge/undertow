"""Permission regression tests that do not open windows or request macOS access."""
import io
import json
import os
import queue
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import gui_app


class MacPermissionTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("UNDERTOW_TEST_AUDIO_HELPER"), "requires a freshly built macOS helper")
    def test_native_discovery_repeatedly_returns_without_capture_access(self):
        for _ in range(3):
            result = subprocess.run(
                [os.environ["UNDERTOW_TEST_AUDIO_HELPER"], "list"],
                capture_output=True, text=True, check=True, timeout=10,
            )
            self.assertIsInstance(json.loads(result.stdout)["apps"], list)
            self.assertEqual(result.stderr, "")

    def test_repeated_source_results_never_open_permission_dialogs(self):
        app = SimpleNamespace(
            hidden_sources=set(), config_data={}, source_combo=MagicMock(),
            _append_log=MagicMock(), _permission_prompt_shown=False,
            _prompt_screen_recording_permission=MagicMock(),
        )
        with patch.object(gui_app.messagebox, "askyesno") as ask, patch.object(gui_app.subprocess, "run") as run:
            # Also tolerate a stale development helper reporting permission denial.
            for denied in (False, True, True):
                gui_app.App._apply_sources(app, [], [("org.example.player", "Player")], denied)
            ask.assert_not_called()
            run.assert_not_called()
        app._prompt_screen_recording_permission.assert_not_called()
        self.assertEqual(app.source_map, {"App: Player": ("app", "org.example.player")})

    def test_unrelated_listing_failure_is_not_permission_denial(self):
        response = SimpleNamespace(returncode=1, stderr='{"error":"app_listing_failed: test"}')
        with patch.object(gui_app, "PLATFORM", "mac"), patch.object(gui_app.subprocess, "run", return_value=response):
            self.assertEqual(gui_app.list_running_apps("helper"), ([], False))

    def test_capture_denial_is_logged_without_another_dialog(self):
        logs = queue.Queue()
        controller = gui_app.BotController(logs, queue.Queue())
        proc = SimpleNamespace(stderr=io.BytesIO(b'{"error":"screen_recording_permission_required"}\n'))
        with patch.object(gui_app.messagebox, "askyesno") as ask:
            controller._pump_helper_stderr(proc)
            ask.assert_not_called()
        self.assertIn("Audio permissions button", logs.get_nowait())

    def test_generic_capture_error_keeps_its_diagnostic(self):
        logs = queue.Queue()
        controller = gui_app.BotController(logs, queue.Queue())
        proc = SimpleNamespace(stderr=io.BytesIO(b'{"error":"capture_failed: display disconnected"}\n'))
        controller._pump_helper_stderr(proc)
        self.assertEqual(logs.get_nowait(), "[audio helper] capture_failed: display disconnected")


if __name__ == "__main__":
    unittest.main()
