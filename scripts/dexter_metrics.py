"""Process-local, numeric-only hooks for the managed Dexter pin.

Install once after the corresponding upstream imports, before starting workers.
Never import desktop/model dependencies, start a session, or touch permissions.
"""

import os
import sys
from contextlib import suppress
from functools import wraps
from time import perf_counter


def _patch(owner, name, decorate):
    # Missing or changed upstream targets must not disable unrelated hooks.
    with suppress(Exception):
        original = getattr(owner, name)
        if callable(original) and not getattr(original, '_dexter_measured', False):
            wrapper = wraps(original)(decorate(original))
            wrapper._dexter_measured = True
            setattr(owner, name, wrapper)


def _emit(record, name, value):
    with suppress(Exception):
        record(name, value)


def _elapsed(record, name, start):
    _emit(record, name, (perf_counter() - start) * 1000)


def _timed(record, metric):
    def decorate(original):
        def measured(*args, **kwargs):
            start = perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                _elapsed(record, metric, start)
        return measured
    return decorate


def _vision(jpeg):
    import Foundation
    import objc
    objc.loadBundle('Vision', {}, bundle_path='/System/Library/Frameworks/Vision.framework', scan_classes=False)
    with objc.autorelease_pool():
        request = objc.lookUpClass('VNRecognizeTextRequest').alloc().init()
        request.setRecognitionLevel_(1)  # VNRequestTextRecognitionLevelFast
        data = Foundation.NSData.dataWithBytes_length_(jpeg, len(jpeg))
        handler = objc.lookUpClass('VNImageRequestHandler').alloc().initWithData_options_(data, {})
        return handler.performRequests_error_([request], objc.NULL)


def _encoded(record, *, fitted=False, benchmark=False):
    def decorate(original):
        def measured(*args, **kwargs):
            start = perf_counter()
            result = original(*args, **kwargs)
            with suppress(Exception):
                jpeg = result.jpeg if fitted else result
                # fitted passes through the original object unless it resizes.
                if not fitted or jpeg is not (args[0] if args else kwargs['jpeg']):
                    _elapsed(record, 'image_encode_ms', start)
                if fitted:
                    _emit(record, 'image_bytes', len(jpeg))
                if benchmark:
                    start = perf_counter()
                    if _vision(jpeg):
                        _elapsed(record, 'ocr_ms', start)
            return result
        return measured
    return decorate


def _queue_update(original):
    def update(player, *args, **kwargs):
        # The pinned Player uses a reentrant Condition. Keep admission and
        # timestamp publication atomic with respect to the worker's begin().
        cond = getattr(player, 'cond', None)
        if cond is None or kwargs.get('failed') is False:
            return original(player, *args, **kwargs)
        with cond:
            result = original(player, *args, **kwargs)
            with suppress(Exception):
                now = perf_counter()
                previous = getattr(player, '_dexter_enqueued', {})
                # Preserve unchanged steps across edits, drop removed steps,
                # and time replacements/retries anew. Never keep action data.
                player._dexter_enqueued = {
                    id(step): previous.get(id(step), now) for step in player.queue
                }
            return result
    return update


def _dequeue(record):
    def decorate(original):
        def begin(player, step):
            with suppress(Exception):
                start = player._dexter_enqueued.pop(id(step), None)
                if start is not None:
                    _elapsed(record, 'queue_wait_ms', start)
            return original(player, step)
        return begin
    return decorate


def install_client(record):
    """Install after importing dexter_mcp.server, before MCP startup."""
    if not callable(record):
        return
    mac = sys.modules.get('vla_client.mac')
    player = sys.modules.get('dexter_client.player')
    cls = getattr(player, 'Player', None)
    # Parent-side raw frame request (including IPC), before crop/JPEG.
    _patch(getattr(mac, 'ChildCapture', None), 'request', _timed(record, 'screen_capture_ms'))
    _patch(sys.modules.get('vla_client.screen'), 'encode_pixels', _encoded(record))
    benchmark = os.environ.get('ZCODE_DEXTER_OCR_BENCHMARK') == '1'
    _patch(player, 'fitted', _encoded(record, fitted=True, benchmark=benchmark))
    _patch(cls, 'steer', _queue_update)
    _patch(cls, 'finish', _queue_update)
    _patch(cls, 'begin', _dequeue(record))
    _patch(cls, 'run_action', _timed(record, 'action_execution_ms'))


def install_server(record):
    """Install after importing dexter_server.server, before accepting sessions."""
    if not callable(record):
        return

    def decorate(original):
        async def forward(connection, *args, **kwargs):
            # forward awaits runner.fire inside the model lock. Startup fires
            # bypass it; per-connection warmups have no active session.
            start = None
            with suppress(Exception):
                if connection.state.session_id is not None:
                    start = perf_counter()
            try:
                return await original(connection, *args, **kwargs)
            finally:
                if start is not None:
                    _elapsed(record, 'dexter_inference_ms', start)
        return forward

    session = sys.modules.get('dexter_server.session')
    _patch(getattr(session, 'Connection', None), 'forward', decorate)
