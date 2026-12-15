"""Run with unittest; pinned smoke tests also run in the respective Dexter venvs."""

import asyncio
import importlib.util
from pathlib import Path
import sys
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('dexter_metrics', Path(__file__).with_name('dexter_metrics.py'))
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.samples = []

    def record(self, name, value):
        self.assertIn(type(value), (float, int))
        self.samples.append((name, value))

    def test_only_loaded_targets_and_actual_encodes(self):
        class Capture:
            def request(self, child):
                return child

        screen = NS(encode_pixels=lambda pixels, quality: b'abc')
        player = NS(fitted=lambda jpeg: NS(jpeg=jpeg if jpeg else b'xx'))
        modules = {'vla_client.mac': NS(ChildCapture=Capture), 'vla_client.screen': screen,
                   'dexter_client.player': player, 'dexter_server.session': None}
        with patch.dict(sys.modules, modules):
            metrics.install_server(self.record)
            metrics.install_client(self.record)
            metrics.install_client(self.record)
            frame = object()
            self.assertIs(Capture().request(child=frame), frame)
            jpeg = screen.encode_pixels(frame, quality=80)
            self.assertIs(player.fitted(jpeg).jpeg, jpeg)
            player.fitted(jpeg=b'')
        self.assertEqual([name for name, _ in self.samples], [
            'screen_capture_ms', 'image_encode_ms', 'image_bytes', 'image_encode_ms', 'image_bytes'])
        self.assertEqual([v for n, v in self.samples if n == 'image_bytes'], [3, 2])

    def test_ocr_only_when_requested_and_never_changes_frame(self):
        frame = NS(jpeg=b'frame')
        player = NS(fitted=lambda jpeg: frame)
        with patch.dict(sys.modules, {'dexter_client.player': player}), patch.object(metrics, '_vision') as vision:
            with patch.dict(metrics.os.environ, {'ZCODE_DEXTER_OCR_BENCHMARK': '1'}):
                metrics.install_client(self.record)
            vision.return_value = True
            self.assertIs(player.fitted(frame.jpeg), frame)
            vision.side_effect = RuntimeError('unavailable')
            self.assertIs(player.fitted(frame.jpeg), frame)
            self.assertEqual([name for name, _ in self.samples], ['image_bytes', 'ocr_ms', 'image_bytes'])

    def test_queue_rewrite_requeue_and_execution(self):
        class Player:
            def __init__(self):
                self.cond = threading.Condition()
                self.queue = []

            def steer(self, change):
                with self.cond:
                    self.queue[:] = change

            def begin(self, step):
                return step

            def finish(self, step, result, *, failed):
                if failed:
                    self.queue.insert(0, step)

            def run_action(self, action):
                return action()

        p = Player()
        first, old, new = object(), object(), object()
        with patch.dict(sys.modules, {'dexter_client.player': NS(Player=Player)}), \
                patch.object(metrics, 'perf_counter') as clock:
            metrics.install_client(self.record)
            clock.return_value = 1
            p.steer([first, old])
            clock.return_value = 2
            p.steer([first, new])
            clock.return_value = 3
            self.assertIs(p.begin(step=p.queue.pop(0)), first)
            p.finish(first, 'failed', failed=True)
            clock.return_value = 4
            p.begin(p.queue.pop(0))
            p.begin(p.queue.pop(0))
            def run():
                clock.return_value = 5
                return first
            self.assertIs(p.run_action(run), first)
        self.assertEqual(self.samples, [('queue_wait_ms', 2000), ('queue_wait_ms', 1000),
                                        ('queue_wait_ms', 2000), ('action_execution_ms', 1000)])

    def test_callback_failure_does_not_replace_result_or_error(self):
        def broken(*args):
            raise RuntimeError('recorder')

        def encode(data):
            if not data:
                raise ValueError('upstream')
            return data

        screen = NS(encode_pixels=encode)
        with patch.dict(sys.modules, {'vla_client.screen': screen}):
            metrics.install_client(broken)
            self.assertEqual(screen.encode_pixels(b'x'), b'x')
            with self.assertRaisesRegex(ValueError, 'upstream'):
                screen.encode_pixels(None)

    def test_server_excludes_warmup_and_preserves_cancellation(self):
        class Connection:
            state = NS(session_id=None)

            async def forward(self, fire):
                if fire is None:
                    raise asyncio.CancelledError
                return fire

        with patch.dict(sys.modules, {'dexter_server.session': NS(Connection=Connection)}):
            metrics.install_server(self.record)
            metrics.install_server(self.record)
            conn = Connection()
            asyncio.run(conn.forward(object()))
            self.assertEqual(self.samples, [])
            conn.state.session_id = 'private'
            token = object()
            self.assertIs(asyncio.run(conn.forward(fire=token)), token)
            self.assertEqual([n for n, _ in self.samples], ['dexter_inference_ms'])
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(conn.forward(None))

    @unittest.skipUnless(importlib.util.find_spec('dexter_mcp'), 'requires pinned MCP venv')
    def test_pinned_client_synthetic_only(self):
        from dexter_mcp import server  # noqa: F401
        from dexter_client import player
        from vla_client import mac, screen
        import numpy as np

        with patch.object(mac, 'read_record', return_value=NS(kind=mac.RecordKind.SAME)), \
                patch.object(mac.ChildCapture, 'request', mac.ChildCapture.request), \
                patch.object(screen, 'encode_pixels', screen.encode_pixels), \
                patch.object(player, 'fitted', player.fitted), \
                patch.multiple(player.Player, **{k: getattr(player.Player, k) for k in
                                               ('steer', 'begin', 'finish', 'run_action')}):
            metrics.install_client(self.record)
            capture = mac.ChildCapture()
            capture.frame = object()
            child = NS(requests=NS(write=lambda _: None), replies=NS(fileno=lambda: -1), display=None)
            self.assertIs(capture.request(child), capture.frame)
            jpeg = screen.encode_pixels(np.zeros((8, 8, 4), dtype=np.uint8), 85)
            shown = player.fitted(jpeg)
            player.fitted(shown.jpeg)
            p = object.__new__(player.Player)
            p.cond, p.queue, p.ended, p.news, p.playing = threading.Condition(), [], [], [], None
            p.session = p.mouse = None
            p.steer(player.Change((player.Step('a', player.Wait(0)),)))
            p.run_action(p.begin(p.queue.pop()).action)
        self.assertEqual([v for n, v in self.samples if n == 'image_bytes'], [len(shown.jpeg), len(shown.jpeg)])
        self.assertEqual([n for n, _ in self.samples if not n.startswith('image_')],
                         ['screen_capture_ms', 'queue_wait_ms', 'action_execution_ms'])

    @unittest.skipUnless(importlib.util.find_spec('dexter_server'), 'requires pinned server venv')
    def test_pinned_server_stub_runner(self):
        from dexter_server.session import Connection

        async def fire(_):
            return NS(actions=NS(shape=(1, 2)))

        conn = object.__new__(Connection)
        conn.runner = NS(fire=fire, checkpoint=NS(chunk_size=1, action_dim=2))
        conn.state = NS(session_id=None)
        with patch.object(Connection, 'forward', Connection.forward):
            metrics.install_server(self.record)
            asyncio.run(conn.forward(None))
            conn.state.session_id = 'test'
            asyncio.run(conn.forward(None))
        self.assertEqual([n for n, _ in self.samples], ['dexter_inference_ms'])


if __name__ == '__main__':
    unittest.main()
