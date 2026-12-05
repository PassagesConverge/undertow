"""Exercise shutdown on a real background event loop without contacting Discord."""
import asyncio
import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import gui_app


class ShutdownTests(unittest.TestCase):
    def controller(self):
        return gui_app.BotController(queue.Queue(), queue.Queue())

    def test_active_session_stops_audio_disconnects_and_closes_loop(self):
        controller = self.controller()
        started = threading.Event()
        calls = []

        async def start(token):
            started.set()
            await asyncio.Event().wait()

        async def disconnect(**kwargs):
            self.assertTrue(kwargs['force'])
            await asyncio.sleep(0.01)
            calls.append('voice')

        async def close():
            await asyncio.sleep(0.01)
            calls.append('gateway')

        client = MagicMock(start=start, close=AsyncMock(side_effect=close))
        voice = MagicMock(disconnect=AsyncMock(side_effect=disconnect))
        controller.voice_client = voice
        with patch.object(gui_app.discord, 'Client', return_value=client), patch.object(controller, '_stop_audio_helper') as stop:
            controller.start('test-token')
            self.assertTrue(started.wait(2))
            controller.shutdown()
            controller.shutdown()
            stop.assert_called()
        voice.stop.assert_called_once()
        voice.disconnect.assert_awaited_once_with(force=True)
        client.close.assert_awaited_once()
        self.assertEqual(calls, ['voice', 'gateway'])
        self.assertFalse(controller.thread.is_alive())
        self.assertTrue(controller.loop.is_closed())

    def test_close_before_login_initializes_never_connects(self):
        controller = self.controller()
        controller.shutdown()
        client = MagicMock(start=AsyncMock(), close=AsyncMock())
        with patch.object(gui_app.discord, 'Client', return_value=client):
            # Simulate the worker starting after the window has already closed.
            controller._run('test-token')
        client.start.assert_not_awaited()
        client.close.assert_awaited_once()

    def test_voice_disconnect_failure_still_closes_gateway(self):
        controller = self.controller()
        controller.voice_client = MagicMock(disconnect=AsyncMock(side_effect=RuntimeError('offline')))
        controller.client = MagicMock(close=AsyncMock())
        asyncio.run(controller._close_connections())
        controller.client.close.assert_awaited_once()
        self.assertIsNone(controller.voice_client)

    def test_failed_login_cleans_up_and_shutdown_is_safe(self):
        controller = self.controller()
        client = MagicMock(start=AsyncMock(side_effect=gui_app.discord.LoginFailure('bad token')), close=AsyncMock())
        with patch.object(gui_app.discord, 'Client', return_value=client):
            controller.start('test-token')
            controller.thread.join(2)
            controller.shutdown()
        self.assertFalse(controller.thread.is_alive())
        client.close.assert_awaited_once()
        self.assertTrue(controller.loop.is_closed())

    def test_save_failure_does_not_skip_disconnect_or_window_close(self):
        app = SimpleNamespace(_closing_ui=False, _save_current_config=MagicMock(side_effect=OSError('disk full')),
                              controller=MagicMock(), destroy=MagicMock())
        with self.assertRaises(OSError):
            gui_app.App._on_close(app)
        gui_app.App._on_close(app)
        app.controller.shutdown.assert_called_once()
        app.destroy.assert_called_once()


if __name__ == '__main__':
    unittest.main()
